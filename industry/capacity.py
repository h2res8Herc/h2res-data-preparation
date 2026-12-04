"""Size inferred existing heat-service equipment against the model's hourly demand."""

import numpy as np
import pandas as pd


ZONE = ["System", "zone"]


def service_columns(services):
    columns = services["Industry"].astype(str)
    if "category" in services:
        bands = services["category"].fillna("all").astype(str)
        columns = columns.where(bands.eq("all"), columns + "[" + bands + "]")
    return columns


def service_peaks(equipment, profiles):
    """Useful MW peaks keyed to equipment rows, regardless of fuel efficiency."""
    columns = service_columns(equipment)
    by_zone = profiles.groupby(ZONE, sort=False).max(numeric_only=True)
    result = []
    for zone, column in zip(equipment[ZONE].itertuples(index=False, name=None), columns):
        peak = by_zone.at[zone, column] if zone in by_zone.index and column in by_zone else 0.
        result.append(float(peak))
    return pd.Series(result, index=equipment.index, dtype=float)


def pooled_peaks(excluded, profiles):
    """Peak of the coincident sum consumed by the model's remainder service."""
    peaks = {}
    hourly = {key: block for key, block in profiles.groupby(ZONE, sort=False)}
    for key, equipment in excluded.groupby(ZONE, sort=False):
        block = hourly.get(key)
        if block is None:
            continue
        columns = list(dict.fromkeys(service_columns(equipment)))
        demand = block.reindex(columns=columns, fill_value=0.).sum(axis=1)
        peaks[key] = float(demand.max())
    return peaks


def capacity_floor(equipment, peak):
    """Preserve estimated stock and cover baseline shares in useful-output MW."""
    return pd.Series(peak, index=equipment.index, dtype=float) * equipment["share_fuel_2020"].astype(float)


def apply_floor(equipment, required):
    result = equipment.copy()
    if not np.isfinite(required).all() or required.lt(0.).any():
        raise ValueError("Industrial capacity sizing needs finite nonnegative baseline peak requirements")
    result["cap_mw"] = np.maximum(result["cap_mw"].astype(float), required)
    return result


def size_existing(equipment, profiles):
    return apply_floor(equipment, capacity_floor(equipment, service_peaks(equipment, profiles)))


def complex_floor(equipment, process, products, profiles, year):
    """Use the production branch's normalized hourly activity and process intensity."""
    branch_keys = ZONE + ["Industry", "branch"]
    component_keys = branch_keys + ["component"]
    year_column = next(column for column in products if str(column) == str(year))
    intensity = "energy_intensity_MWh_per_activity" if "energy_intensity_MWh_per_activity" in process else "energy_intensity_MWh_per_t"
    demand = process[component_keys + ["activity_factor", intensity]].merge(
        products[branch_keys + [year_column]], on=branch_keys, validate="many_to_one",
    )
    shapes = {}
    for zone, block in profiles.groupby(ZONE, sort=False):
        for industry in demand.loc[demand.System.eq(zone[0]) & demand.zone.eq(zone[1]), "Industry"].unique():
            sectors = {industry}
            if industry == "Not_elsewhere_specified_(industry)":
                sectors.update(("Construction", "Mining_quarrying"))
            columns = [column for column in block if str(column).split("[")[0].strip() in sectors]
            shape = block[columns].sum(axis=1).clip(lower=0.) if columns else pd.Series(1., index=block.index)
            shapes[(*zone, industry)] = float(shape.max() / shape.sum()) if shape.sum() > 0 else 0.
    fraction = [shapes.get(key, 1. / 8760) for key in demand[ZONE + ["Industry"]].itertuples(index=False, name=None)]
    demand["peak"] = demand[year_column] * demand.activity_factor * demand[intensity] * fraction
    peaks = demand.set_index(component_keys).peak
    return capacity_floor(equipment, peaks.reindex(pd.MultiIndex.from_frame(equipment[component_keys]), fill_value=0.).to_numpy())


def size_complex_workbook(path, profiles, year):
    from model_input_bundle import replace_sheets

    sheets = pd.read_excel(path, sheet_name=["complex_industry", "Process_data", "Product_demand"])
    equipment = sheets["complex_industry"]
    floor = complex_floor(equipment, sheets["Process_data"], sheets["Product_demand"], profiles, year)
    sized = apply_floor(equipment, floor)
    count = int((sized.cap_mw > equipment.cap_mw + 1e-6).sum())
    if count:
        if "source_note" in sized:
            sized["source_note"] = sized.source_note.str.replace(
                "Initial MW equals annual useful MWh / 8760, not measured plant capacity.",
                "Existing MW is inferred from annual useful energy and the base-year hourly peak at the baseline fuel share.",
                regex=False,
            )
        replace_sheets(path, {"complex_industry": sized})
    return count
