"""Bind generated physical generator IDs to the native financial input tables.

Registry assets retain their names. Missing financial observations inherit
explicit reference assumptions; a source annual budget is shared among its
recipient plants, never copied in full to every plant or region.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

VERSION = "physical_generator_financial_links_v1"
MIN_RENEWABLE_CAPACITY_MW = 400.
RENEWABLE_TECHNOLOGIES = {"PHOT": "Solar", "WTON": "Wind", "WTOF": "Wind"}


def generator_parameters(generators):
    result = generators.copy()
    result["fuel_type"] = result.fuel_type.astype("string")
    result["technology"] = result.technology.astype("string")
    fuel = result.fuel_type.str.strip().str.lower()
    technology = result.technology.str.strip().str.upper()
    fuel_names = fuel.map({"solid biomass": "Biomass", "solar": "Solar", "wind": "Wind"})
    result["fuel_type"] = fuel_names.fillna(result.fuel_type)
    result["technology"] = technology.where(technology.isin(RENEWABLE_TECHNOLOGIES), result.technology)
    result.loc[technology.eq("NON"), "technology"] = "STUR"
    renewable = fuel.isin({"solar", "wind"})
    installed = pd.to_numeric(result.cap_mw, errors="coerce")
    result["cap_mw"] = installed
    maximum = pd.to_numeric(result.get("max_cap", installed), errors="coerce")
    maximum = maximum.where(np.isfinite(maximum), installed)
    # Keep higher ceilings and leave 10% headroom when 400 MW would be too low.
    ceiling = np.maximum(maximum, installed * 1.1).clip(lower=MIN_RENEWABLE_CAPACITY_MW)
    result["max_cap"] = maximum.where(~renewable, ceiling)
    return result


def renewable_expansion(generators, availability, targets, reference_generators, reference_availability):
    """Supply missing PV and wind options and record their representative profiles."""
    generators = generator_parameters(generators)
    renewables = generators.loc[generators.technology.map(RENEWABLE_TECHNOLOGIES).eq(generators.fuel_type)]
    present = set(zip(renewables.System, renewables.Zone, renewables.fuel_type))
    missing = [(system, zone, tech, fuel) for system, zone in sorted(targets)
               for tech, fuel in (("PHOT", "Solar"), ("WTON", "Wind"))
               if (system, zone, fuel) not in present]
    if not missing:
        return generators, availability, []

    availability = availability.set_index("period")
    reference_availability = reference_availability.set_index("period")
    if not availability.index.is_unique or not reference_availability.index.is_unique:
        raise ValueError("Renewable availability requires one row per period")
    source = renewables.loc[renewables.cap_mw.gt(0) & renewables.unit_name.isin(availability)]
    source = source.sort_values(["cap_mw", "unit_name"], ascending=[False, True])
    reference = reference_generators.loc[reference_generators.unit_name.isin(reference_availability)]
    used = set(generators.unit_name) | set(availability)
    rows, profiles, notes = [], {}, []
    donors = {}

    def valid_curves(plants, data, *, reference=False):
        for plant in plants.itertuples(index=False):
            curve = pd.to_numeric(data[plant.unit_name], errors="coerce")
            maximum = 1.02 if reference else 1.
            if curve.between(0, maximum).all() and curve.gt(0).any():
                yield plant, curve.clip(upper=1.)

    def select_donor(system, tech):
        templates = reference.loc[reference.technology.eq(tech) & reference.fuel_type.eq(RENEWABLE_TECHNOLOGIES[tech])].copy()
        templates["same_system"] = templates.System.eq(system)
        templates["croatian_default"] = templates.System.eq("HR")
        templates["country_zone"] = templates.Zone.eq(templates.System + "1")
        templates = templates.sort_values(["same_system", "croatian_default", "country_zone", "cap_mw", "unit_name"],
                                          ascending=[False, False, False, False, True])
        reference_donor = next(valid_curves(templates, reference_availability, reference=True), None)
        if reference_donor is None:
            raise ValueError(f"No reference generator with usable availability for new {tech} in {system}")
        template, values = reference_donor
        local = source.loc[source.System.eq(system) & source.technology.eq(tech)]
        prepared_donor = next(valid_curves(local, availability), None)
        if prepared_donor is not None:
            plant, curve = prepared_donor
            return template, plant, curve, "same_system_availability"
        return template, template, values, "reference_availability"

    for system, zone, tech, fuel in missing:
        if (system, tech) not in donors:
            donors[system, tech] = select_donor(system, tech)
        template, donor, values, basis = donors[system, tech]
        name = base = f"{system}_{zone}_{tech}_new"
        suffix = 2
        while name in used:
            name = f"{base}_{suffix}"
            suffix += 1
        used.add(name)
        rows.append(dict(template._asdict(), unit_name=name, System=system, Zone=zone, fuel_type=fuel,
                         cap_mw=0., max_cap=MIN_RENEWABLE_CAPACITY_MW))
        profiles[name] = values.reindex(availability.index)
        notes.append(dict(unit_name=name, System=system, zone=zone, technology=tech,
                          profile_donor=donor.unit_name, profile_donor_system=donor.System, profile_basis=basis))

    return (pd.concat([generators, pd.DataFrame(rows, columns=generators.columns)], ignore_index=True),
            pd.concat([availability, pd.DataFrame(profiles, index=availability.index)], axis=1).reset_index(), notes)


def _normal(value):
    return re.sub('[^a-z0-9]', '', str(value).lower())


def _candidates(plant, reference, columns, system):
    possible = reference.loc[reference.unit_name.isin(columns)].copy()
    if possible.empty:
        return possible
    # Prefer the right machinery/fuel; a CHP or machinery mismatch is recorded
    # as a scenario proxy, not presented as an observed cost of the plant.
    score = (possible.technology.map(_normal).ne(_normal(plant.technology)).astype(int) * 16
             + possible.fuel_type.map(_normal).ne(_normal(plant.fuel_type)).astype(int) * 8
             + possible.CHPType.map(_normal).ne(_normal(plant.CHPType)).astype(int) * 4)
    possible = possible.loc[score.eq(score.min())]
    local = possible.loc[possible.System.eq(system) & possible.Zone.eq(system + '1')]
    if local.empty:
        local = possible.loc[possible.System.eq(system)]
    return (local if not local.empty else possible).drop_duplicates('unit_name')


def _curve(table, column, *, system=None, zone=None):
    block = table
    if zone is not None and 'zone' in block:
        block = block.loc[block.zone.eq(zone)]
    if 'System' in block:
        donor = system if block.System.eq(system).any() else 'HR' if block.System.eq('HR').any() else block.System.dropna().iloc[0]
        block = block.loc[block.System.eq(donor)]
    if block.empty:
        raise ValueError(f'No source trajectory for {column}/{system}/{zone}')
    if block.year.duplicated().any():
        raise ValueError(f'Ambiguous source years for {column}/{system}/{zone}')
    values = pd.to_numeric(block[column], errors='raise')
    if not np.isfinite(values).all() or values.lt(0).any():
        raise ValueError(f'Invalid source financial trajectory for {column}/{system}/{zone}')
    return pd.Series(values.to_numpy(float), index=block.year.astype(int))


def link_tables(generators, reference_generators, costs, limits, current_costs, current_limits, targets, zone_weights,
                heating_weights=None, heating_units=(), expansion_units=()):
    """Return complete cost/limit tables plus an auditable donor for every asset."""
    generated = generators.loc[[tuple(p) in targets for p in generators[['System','Zone']].itertuples(index=False,name=None)]].copy()
    if generated.unit_name.duplicated().any():
        raise ValueError('Generated power plant names must be unique before linking costs')
    capacity=pd.to_numeric(generated.set_index('unit_name').cap_mw,errors='coerce')
    invalid=~np.isfinite(capacity) | capacity.lt(0)
    if invalid.any():
        raise ValueError(f'Invalid electric generator capacity MW for {list(capacity.index[invalid])[:8]}; '
                         'capacity-weighted investment allocation requires finite nonnegative MW. '
                         'Review power_asset_inventory.csv; do not infer power capacity from storage energy.')
    from power_asset_inventory import partition_generator_assets
    _,excluded=partition_generator_assets(generated)
    if not excluded.empty:
        raise ValueError('Non-generator storage reached generator financial linking: '
                         +str(excluded.unit_name.tolist()[:8]))
    if not {'year','zone'}.issubset(limits):
        raise ValueError('The native investment table requires year and zone columns')
    records, trajectories, pools, limit_columns = [], {}, {}, {}
    original_zones = set(limits.zone.dropna())
    new_limits = current_limits.copy()
    additions = []
    for system, zone in sorted(targets):
        if new_limits.zone.eq(zone).any():
            continue
        donor_zone = system + '1' if system + '1' in original_zones else 'HR1' if 'HR1' in original_zones else str(limits.zone.dropna().iloc[0])
        block = limits.loc[limits.zone.eq(donor_zone)].copy()
        block['zone'] = zone
        share = zone_weights.get((system,zone))
        if share is None:
            raise ValueError(f'No regional demand share for investment-limit defaults in {zone}')
        for column in block:
            if column not in {'year','zone','System'}:
                local_share = (heating_weights or {}).get((system,zone),share) if column in heating_units else share
                block[column] = pd.to_numeric(block[column],errors='raise') * local_share
        if 'System' in block:
            block['System'] = system
        additions.append(block)
    if additions:
        new_limits = pd.concat([new_limits,*additions],ignore_index=True)
    # Only modeled zones enter the reader. Donor rows stay in the reference and
    # are identified in the accompanying report.
    new_limits = new_limits.loc[new_limits.zone.isin({z for _,z in targets})].copy().reset_index(drop=True)
    if new_limits.duplicated(['zone','year']).any():
        raise ValueError('Duplicate zone/year investment-limit rows')
    for plant in generated.itertuples(index=False):
        system, name = str(plant.System), str(plant.unit_name)
        cost_donors = _candidates(plant,reference_generators,set(costs),system)
        if name in costs and name not in expansion_units:
            donor, basis = name, 'exact_reference_identifier'
        elif _normal(plant.fuel_type) == 'geothermal' and 'Geothermal.1' in costs:
            donor, basis = 'Geothermal.1', 'legacy_reference_geothermal_power_assumption_3_4_MEUR_per_MW'
        elif not cost_donors.empty:
            donor = str(cost_donors.sort_values('unit_name').iloc[0].unit_name)
            basis = 'reference_equipment_proxy'
        else:
            raise ValueError(f'No explicit reference cost assumption for {name}/{plant.technology}/{plant.fuel_type}')
        trajectories[name] = _curve(costs,donor,system=system)
        matched = cost_donors.loc[cost_donors.unit_name.eq(donor)]
        descriptor = matched.iloc[0].to_dict() if not matched.empty else {}
        record = dict(unit_name=name,System=system,zone=str(plant.Zone),technology=str(plant.technology),fuel_type=str(plant.fuel_type),
                      CHPType=str(plant.CHPType),cost_donor=donor,cost_basis=basis,
                      donor_technology=descriptor.get('technology'),donor_fuel_type=descriptor.get('fuel_type'),donor_CHPType=descriptor.get('CHPType'))
        records.append(record)
        if name in expansion_units:
            build = new_limits.year.gt(limits.year.min()) & new_limits.zone.eq(plant.Zone)
            limit_columns[name] = build.astype(float) * plant.max_cap
            record.update(investment_donor_zone=None, investment_donor_columns=[], investment_ceiling_MW=plant.max_cap,
                          investment_basis='zonal_renewable_ceiling_after_reference_base_year')
            continue
        budget_zone = system + '1' if system + '1' in original_zones else 'HR1' if 'HR1' in original_zones else str(limits.zone.dropna().iloc[0])
        budget_system = budget_zone[:-1] if budget_zone.endswith('1') else 'HR'
        budget_donors = _candidates(plant,reference_generators,set(limits),budget_system)
        # An unmatched geothermal resource has existing stock, but no invented
        # future build allowance. It remains editable as a scenario assumption.
        if _normal(plant.fuel_type) == 'geothermal' and not reference_generators.fuel_type.map(_normal).eq('geothermal').any():
            budget_columns = ()
        else:
            budget_columns = tuple(sorted(set(budget_donors.unit_name)))
        direct = name in limits and plant.Zone in original_zones
        if direct:
            budget_columns, budget_zone = (name,), plant.Zone
        pool = (system,str(budget_zone),budget_columns)
        pools.setdefault(pool,[]).append(name)
        record.update(investment_donor_zone=str(budget_zone),investment_donor_columns=list(budget_columns),
                      investment_basis='exact_reference_allowance' if direct else 'national_reference_budget_shared_by_existing_capacity' if budget_columns else 'explicit_existing_only_zero_build_default')
    by_name = {r['unit_name']:r for r in records}
    for (system,zone,columns), names in pools.items():
        amounts = capacity.reindex(names)
        shares = amounts / amounts.sum() if amounts.sum() > 0 else pd.Series(1. / len(names),index=names)
        budget = sum((_curve(limits,c,zone=zone) for c in columns), start=pd.Series(0.,index=sorted(limits.year.astype(int).unique())))
        for name in names:
            row = by_name[name]
            row['investment_budget_share'] = float(shares[name])
            row['investment_national_budget_MW_by_year'] = {int(y):float(v) for y,v in budget.items()}
            values = new_limits.year.astype(int).map(budget) * float(shares[name])
            values = values.where(new_limits.zone.eq(row['zone']),0.)
            if values.isna().any():
                raise ValueError(f'Missing annual investment trajectory for {name}')
            limit_columns[name] = values
        allocated = sum(float(shares[n]) for n in names)
        if not np.isclose(allocated,1.):
            raise ValueError(f'Plant investment allocation does not conserve {system}/{zone}/{columns}')
    new_cost_columns = {name: current_costs.year.astype(int).map(values) for name,values in trajectories.items()}
    if any(v.isna().any() for v in new_cost_columns.values()):
        raise ValueError('A generator cost trajectory lacks required years')
    new_costs = pd.concat([current_costs.drop(columns=list(new_cost_columns),errors='ignore'),pd.DataFrame(new_cost_columns,index=current_costs.index)],axis=1)
    new_limits = pd.concat([new_limits.drop(columns=list(limit_columns),errors='ignore'),pd.DataFrame(limit_columns,index=new_limits.index)],axis=1)
    return new_costs,new_limits,records


def synchronize(data: Path, reference: Path, targets, workbook_names, expansion_units=()):
    from default_model_inputs import allocation_weights
    from model_input_bundle import replace_sheets, sha256
    generators = pd.read_csv(data/'generators.csv')
    original = pd.read_csv(reference/'data/generators.csv')
    weights = allocation_weights(data,targets)
    maintenance = pd.read_csv(data/'literature_fixed_opex.csv')
    published = {(str(r.workbook),str(r.technology),int(r.year)):r._asdict() for r in maintenance.itertuples(index=False)}
    extra, results = [], []
    for name in dict.fromkeys(workbook_names):
        path = data/name
        with pd.ExcelFile(path) as book,pd.ExcelFile(reference/'data'/name) as source:
            heating_units=set()
            for sheet in ('flex_tech_heat','flex_tech_DH','thermal_tech','thermal_tech_DH','solar_indv','solar_DH'):
                if sheet in source.sheet_names:
                    table=source.parse(sheet)
                    if 'unit_name' in table:
                        heating_units.update(table.unit_name.dropna())
            costs,limits,records = link_tables(generators,original,source.parse('tech_cost_years'),source.parse('cap_inv_lim'),
                                               book.parse('tech_cost_years'),book.parse('cap_inv_lim'),targets,weights['electricity'],weights['heating'],heating_units,expansion_units)
        for record in records:
            plant, donor = record['unit_name'],record['cost_donor']
            for year, block in costs.groupby('year',sort=False):
                key = (path.name,plant,int(year))
                if key in published:
                    continue
                source = published.get((path.name,donor,int(year)))
                row = dict(source) if source else dict.fromkeys(maintenance.columns)
                row.update(workbook=path.name,technology=plant,year=int(year))
                if not source:
                    row.update(value_MEUR_per_capacity_year=float(block[plant].iloc[0])*.01,capacity_unit='MEUR/MW_electric',
                               conversion='Explicit native H2RES fallback: annual fixed OPEX = 1 percent of CAPEX',source_id='NATIVE_REFERENCE_ASSUMPTION',
                               source_url='model_reference_2_11_2026/data/'+name,source_sheets='tech_cost_years',source_cells=donor)
                published[key]=row
                extra.append(row)
        replace_sheets(path,{'tech_cost_years':costs,'cap_inv_lim':limits})
        results.append(dict(workbook=name,method=VERSION,reference_sha256=sha256(reference/'data'/name),
                            assumptions='Financial defaults are inherited scenario assumptions, not observed plant costs. National build budgets are shared among matching generated assets.',
                            generators=records))
        print(f'Linked {len(records)} generator IDs to costs and zonal investment limits: {name}',flush=True)
    if extra:
        pd.concat([maintenance,pd.DataFrame(extra,columns=maintenance.columns)],ignore_index=True).to_csv(data/'literature_fixed_opex.csv',index=False)
    return results
