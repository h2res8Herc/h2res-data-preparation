import unittest
from unittest.mock import patch

import pandas as pd

from model_input_bundle import add_inland_transport_costs
from transport.script.marine_inputs import complete_domestic_stock, marine_fuel_options


class MarineInputTests(unittest.TestCase):
    def test_domestic_proxy_preserves_observations_and_is_additive_across_zones(self):
        rows = [(zone, unit, load, number) for zone, load, observed in
                [("a", 30., 0), ("b", 3.225, 0), ("c", 0., 0), ("d", 5., 7)]
                for unit, number in [("ICE_MARINE_SHORT", observed), ("EV_MARINE_SHORT", 0)]]
        fleet = pd.DataFrame(rows, columns=["zone", "unit_name", "total_load", "number"])
        fleet = fleet.assign(System="HR", sector="Domestic_coastal_shipping", include_in_the_model="Y")
        result = complete_domestic_stock(fleet)
        stocks = result.groupby("zone").number.sum()
        self.assertAlmostEqual(stocks.a + stocks.b, 3.3225)
        self.assertEqual((stocks.c, stocks.d), (0., 7.))
        self.assertEqual(result.loc[result.unit_name.eq("EV_MARINE_SHORT"), "number"].sum(), 0.)
        pd.testing.assert_frame_equal(complete_domestic_stock(result), result)

    def test_parent_cost_uses_same_year_and_vessel_class(self):
        c = pd.DataFrame({"ICE_MARINE_SHORT": [10., 20.], "ICE_MARINE_MID": [80., 100.],
                          "RETROFIT_MARINE_METHANOL_SHORT": [1.6, 3.2],
                          "RETROFIT_MARINE_METHANOL_MID": [1.6, 3.2],
                          "ICE_MARINE_AMMONIA_SHORT": [11., 22.], "ICE_MARINE_LONG": [100., 120.]})
        fleet = pd.DataFrame({"sector": ["Inland_waterways"]*2+["international_shipping"],
                              "unit_name": ["RETROFIT_MARINE_METHANOL_MID","ICE_MARINE_AMMONIA_MID","ICE_MARINE_LNG_LONG"]})
        with patch("pandas.read_excel", return_value=c):
            result = {"transport_all": fleet}
            add_inland_transport_costs(result, None)
        t = result["tech_cost_years"]
        for key, expected in [("RETROFIT_MARINE_METHANOL_MID",[12.8,16.]),
                              ("ICE_MARINE_AMMONIA_MID",[88.,110.]), ("ICE_MARINE_LNG_LONG",[110.,132.])]:
            for actual, target in zip(t[key], expected):
                self.assertAlmostEqual(actual, target)

    def test_methane_and_alternative_fuels_require_compatible_equipment(self):
        fuels = pd.DataFrame({"fuel_prim": ["diesel","e_diesel","bio_diesel","DME","methanol","ammonia","Gas","e_methane"],
                              "max_share": 1.})
        pilot = {"diesel","e_diesel","bio_diesel"}
        for length in ("SHORT","MID","LONG"):
            self.assertEqual(set(marine_fuel_options("ICE_MARINE_"+length,fuels).fuel_prim), pilot)
            for kind in ("ICE","RETROFIT"):
                for fuel in ("methanol","ammonia"):
                    t = marine_fuel_options(f"{kind}_MARINE_{fuel.upper()}_{length}", fuels)
                    self.assertEqual(set(t.fuel_prim), pilot | {fuel})
                    self.assertEqual(t.loc[t.fuel_prim.eq(fuel),"max_share"].item(), .95)
