"""Marine-engine assumptions for generated transport inputs."""
import pandas as pd
import numpy as np

LNG_UNIT = "ICE_MARINE_LNG_LONG"
LONG_PARENT = "ICE_MARINE_LONG"
# Native carrier names; quantities are fractions of delivered fuel energy.
LNG_FUELS = (("Gas", 1., 1., .202, "Y"), ("e_methane", 0., 1., 0., "N"))
LNG_NEWBUILD_MULTIPLIER = 1.10

# Scenario fallback in million tonne-km per vessel-equivalent per year.
# One equivalent carries 1,000 tonnes over 10,000 loaded km annually.
DOMESTIC_VESSELS = {"Domestic_coastal_shipping": "ICE_MARINE_SHORT",
                    "Inland_waterways": "ICE_MARINE_MID"}
DOMESTIC_ACTIVITY_PER_VESSEL = 10.0


def complete_domestic_stock(fleet):
    """Preserve existing stock and supply a divisible incumbent fleet for unstocked demand."""
    fleet = fleet.copy()
    domestic = fleet.loc[fleet.sector.isin(DOMESTIC_VESSELS)]
    if "include_in_the_model" in domestic:
        domestic = domestic.loc[domestic.include_in_the_model.eq("Y")]
    for key, rows in domestic.groupby(["sector", "zone", "System"]):
        stock = pd.to_numeric(rows.number, errors="raise")
        loads = pd.to_numeric(rows.total_load, errors="raise")
        if (not np.isfinite(stock).all() or stock.lt(0).any() or not np.isfinite(loads).all()
                or loads.lt(0).any() or loads.nunique() != 1):
            raise ValueError(f"Invalid domestic shipping stock or annual activity for {key}")
        annual = loads.iloc[0]
        if annual > 0 and stock.sum() == 0:
            parent = rows.index[rows.unit_name.eq(DOMESTIC_VESSELS[key[0]])]
            if len(parent) != 1:
                raise ValueError(f"Missing unique active conventional vessel for {key}")
            fleet["number"] = fleet.number.astype(float)
            fleet.loc[parent, "number"] = annual / DOMESTIC_ACTIVITY_PER_VESSEL
    return fleet


def add_lng_newbuild(fleet):
    parents = fleet.loc[fleet.unit_name.eq(LONG_PARENT) & fleet.sector.eq("international_shipping")]
    if parents.empty:
        return fleet
    new = parents.assign(unit_name=LNG_UNIT, number=0., max_share=1.,
                         compat_schema=1., compat_parent=LONG_PARENT, compat_fuel="Gas",
                         compat_kind="marine_newbuild", compat_affected_fraction=1., compat_cost_factor=0.)
    return pd.concat([fleet.loc[~fleet.unit_name.eq(LNG_UNIT)], new], ignore_index=True)


def marine_fuel_options(unit, options):
    if "MARINE_" not in unit:
        return options
    if unit == LNG_UNIT:
        return pd.DataFrame([dict(sector_prim=unit, fuel_prim=f, share2020prim=b, max_share=m,
                                  CO2prim=c, fossil=v, use="Y") for f,b,m,c,v in LNG_FUELS])
    for alternative in ("methanol", "ammonia"):
        if unit.startswith(("ICE_MARINE_"+alternative.upper()+"_", "RETROFIT_MARINE_"+alternative.upper()+"_")):
            options = options.loc[options.fuel_prim.isin([alternative, "diesel", "e_diesel", "bio_diesel"])].copy()
            selected = options.fuel_prim.eq(alternative)
            options.loc[selected, "max_share"] = options.loc[selected, "max_share"].clip(upper=.95)
            return options
    return options.loc[~options.fuel_prim.isin(["methanol","ammonia","DME","Gas","e_methane","LNG"])]
