"""Map supplied policy assumptions to the exported model geography."""
from pathlib import Path
import pandas as pd

ANNUAL_SHEETS=('generation_targets','hydro_caps','biomass_caps','outside_trade')
ZONE_ONLY_SHEETS = ('Carbon_tax_national', 'carbon_intens_hist', 'refinery')


def national_table(reference,targets,generators,sheet):
    if reference.empty:return reference.copy(),[]
    if not {'System','Zone'}.issubset(reference):
        raise ValueError(f'{sheet} lacks explicit native System/Zone policy scope')
    rows=[];notes=[]
    for system in sorted({s for s,_ in targets}):
        zones={z for s,z in targets if s==system}
        source=reference.loc[reference.System.eq(system)]
        if source.empty:source=reference.loc[reference.System.eq('HR')]
        if source.empty:source=reference.loc[reference.System.eq(reference.System.iloc[0])]
        donor=str(source.System.iloc[0])
        for original in source.to_dict('records'):
            row=original.copy();row['System']=system
            if row['Zone']==donor+'1':
                row['Zone']=next(iter(zones)) if len(zones)==1 else '*'
            elif row['Zone']!='*' and row['Zone'] not in zones:
                continue
            if sheet=='generation_targets' and float(row['Target_TWh'])>0:
                local=generators.loc[generators.System.eq(system)&generators.Zone.isin(zones)]
                if row['Zone']!='*':local=local.loc[local.Zone.eq(row['Zone'])]
                fuel=str(row['Fuel'])
                aliases={'Coal','Lignite'} if fuel=='Coal' else {fuel}
                local=local.loc[local.fuel_type.isin(aliases)]
                if local.empty:
                    notes.append(dict(sheet=sheet,System=system,Zone=row['Zone'],Fuel=fuel,Year=str(row['Year']),
                                      supplied_target_TWh=float(row['Target_TWh']),applied=False,
                                      basis='supplied calibration target cannot be enforced without corresponding active sourced generators; no artificial stock added'))
                    continue
            rows.append(row)
            notes.append(dict(sheet=sheet,System=system,Zone=row['Zone'],donor_system=donor,donor_zone=str(original['Zone']),applied=True,
                              basis='supplied national scenario total kept as a system aggregate; not regional observations'))
    return pd.DataFrame(rows,columns=reference.columns),notes


def zonal_defaults(reference, targets, sheet, demand_weights):
    if reference.empty:
        return reference, []
    by_zone = reference.dropna(subset=['zone']).drop_duplicates('zone', keep='last').set_index('zone')
    if by_zone.empty:
        raise ValueError(f'{sheet} has no zone-keyed policy defaults')
    additions, notes = [], []
    for system in sorted({system for system, _ in targets}):
        zones = {zone for owner, zone in targets if owner == system}
        missing = sorted(zones - set(by_zone.index))
        if not missing:
            continue
        donor = next((zone for zone in (system + '1', system, 'HR1') if zone in by_zone.index), by_zone.index[0])
        inherited = by_zone.loc[donor].to_dict()
        shares = {}
        basis = 'national reference rate or intensity inherited by active zone'
        if sheet == 'refinery':
            # Allocate the remaining national total after accounting for exact regional defaults.
            existing = by_zone.loc[by_zone.index.intersection(zones), 'input_base_year']
            remaining = max(0., float(inherited['input_base_year']) - pd.to_numeric(existing, errors='raise').sum())
            if remaining > 0 and any((system, zone) not in demand_weights for zone in missing):
                raise ValueError(f'Refinery policy defaults require prepared electricity demand shares in {system}')
            shares = {zone: demand_weights.get((system, zone), 0.) for zone in missing}
            total = sum(shares.values())
            shares = {zone: weight / total if total else 1. / len(missing) for zone, weight in shares.items()}
            basis = ('remaining national refinery input allocated by prepared electricity demand shares' if total else
                     'remaining national refinery input allocated equally across zones with no positive demand share')
        for zone in missing:
            row = dict(inherited, zone=zone)
            if sheet == 'refinery':
                row['input_base_year'] = remaining * shares[zone]
            additions.append(row)
            notes.append(dict(sheet=sheet, System=system, Zone=zone, donor_zone=donor, applied=True,
                              basis=basis, allocation_weight=shares.get(zone)))
    if not additions:
        return reference, notes
    return pd.concat([reference, pd.DataFrame(additions, columns=reference.columns)], ignore_index=True), notes


def synchronize(data:Path,reference:Path,targets,expansion_units=()):
    if not targets:
        return []
    from default_model_inputs import allocation_weights
    from model_input_bundle import replace_sheets
    generators=pd.read_csv(data/'generators.csv')
    generators=generators.loc[~generators.unit_name.isin(expansion_units)]
    reports=[]
    demand_weights = None
    for name in ('policy.xlsx','policy_efuel.xlsx'):
        patches={}
        with pd.ExcelFile(reference / 'data' / name) as book, pd.ExcelFile(data / name) as staged:
            for sheet in (*ANNUAL_SHEETS, *ZONE_ONLY_SHEETS):
                if sheet not in book.sheet_names:
                    continue
                table = book.parse(sheet)
                if sheet in ANNUAL_SHEETS:
                    updated, notes = national_table(table, targets, generators, sheet)
                else:
                    if sheet == 'refinery' and demand_weights is None and {z for _, z in targets} - set(table.zone):
                        demand_weights = allocation_weights(data, targets)['electricity']
                    updated, notes = zonal_defaults(table, targets, sheet, demand_weights or {})
                if not updated.equals(staged.parse(sheet)):
                    patches[sheet] = updated
                reports.extend(dict(workbook=name,**r) for r in notes)
        if patches:
            replace_sheets(data / name, patches)
            print(f'Updated policy workbook {name} ({len(patches)} sheets)', flush=True)
    return reports


def generation_checks(table,generators,targets):
    errors=[]
    active=generators.loc[[tuple(r) in targets for r in generators[['System','Zone']].itertuples(index=False,name=None)]]
    for row in table.to_dict('records'):
        if not any(s==row['System'] and (row['Zone']=='*' or z==row['Zone']) for s,z in targets):continue
        if float(row['Target_TWh'])<=0:continue
        local=active.loc[active.System.eq(row['System'])]
        if row['Zone']!='*':local=local.loc[local.Zone.eq(row['Zone'])]
        aliases={'Coal','Lignite'} if row['Fuel']=='Coal' else {row['Fuel']}
        if local.loc[local.fuel_type.isin(aliases)].empty:
            errors.append(f"generation_targets: no active {row['Fuel']} generators for {row['System']}/{row['Zone']}")
    return errors
