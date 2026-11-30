"""Allocate Eurostat rolling stock to the model's incumbent rail technologies."""
from pathlib import Path

import numpy as np
import pandas as pd


SOURCE = "https://ec.europa.eu/eurostat/databrowser/view/rail_eq_locon/default/table?lang=en"
SNAPSHOT = Path(__file__).with_name("rail_eq_locon_2020.csv")
SOURCE_UPDATE = "2026-10-06"
BASE_YEAR = 2020
RAIL_UNITS = {
    "ICE_RAIL": ("RCA", "diesel"), "EL_RAIL": ("RCA", "electric"),
    "ICE_RAIL_CARGO": ("LOC", "diesel"), "EL_RAIL_CARGO": ("LOC", "electric"),
}


def allocate_rail_fleet(fleet):
    """Use railcars for passenger rail and locomotives as a freight fleet proxy."""
    rail = fleet.loc[fleet.unit_name.isin(RAIL_UNITS)]
    if rail.empty:
        return fleet, []
    snapshot = pd.read_csv(SNAPSHOT, keep_default_na=False).set_index(["country", "vehicle"])
    result = fleet.copy()
    result["number"] = result.number.astype(float)
    notes = []
    for (system, unit), rows in rail.groupby(["System", "unit_name"], sort=True):
        vehicle, traction = RAIL_UNITS[unit]
        country = {"GR": "EL", "GB": "UK"}.get(system, system)
        load = pd.to_numeric(rows.total_load, errors="raise")
        national_load = load.sum()
        prepared = result.loc[rows.index, "number"]
        if not np.isfinite(load).all() or load.lt(0).any():
            raise ValueError(f"Invalid regional rail activity for {system}/{unit}")
        if (country, vehicle) not in snapshot.index:
            if national_load > 0:
                notes.append(dict(System=system, unit_name=unit, basis="no Eurostat observation; prepared stock retained",
                                  prepared_stock=float(prepared.sum())))
            continue
        observation = snapshot.loc[country, vehicle]
        # With no modeled activity the reported fleet is still assigned to its model zones.
        shares = load / national_load if national_load > 0 else pd.Series(1. / len(rows), index=rows.index)
        national = int(observation[traction])
        allocated = shares * national
        if prepared.gt(0).any() and not np.allclose(prepared, allocated):
            notes.append(dict(System=system, unit_name=unit, basis="positive prepared stock retained",
                              prepared_stock=float(prepared.sum())))
            continue
        result.loc[rows.index, "number"] = allocated
        notes.append(dict(System=system, unit_name=unit, eurostat_vehicle=vehicle, motor_energy=traction,
                          model_base_year=BASE_YEAR, observation_year=int(observation.year),
                          fleet_count=national, source=SOURCE, source_update=SOURCE_UPDATE,
                          observation_basis=observation[f"{traction}_basis"],
                          regional_basis="prepared rail activity share" if national_load > 0 else "equal shares with no rail activity"))
    return result, notes
