from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import load_workbook
import pandas as pd

from industry.capacity import complex_floor, size_existing
from industry.remainder_formulas import link
from model_input_bundle import pooled_industry
from native_input_checks import industry_checks


class IndustryPeakCapacityTests(unittest.TestCase):
    def test_existing_capacity_covers_each_baseline_share_in_useful_mw(self):
        equipment = pd.DataFrame(dict(System="HR", zone="HR1", Industry="Steel", category="High",
                                      cap_mw=[10., 50., 0.], share_fuel_2020=[.75, .25, 0.], efficiency=[.5, 1., 1.]))
        profiles = pd.DataFrame(dict(System="HR", zone="HR1", period=[1, 2], **{"Steel[High]": [20., 100.]}))
        sized = size_existing(equipment, profiles)
        self.assertEqual(sized.cap_mw.tolist(), [75., 50., 0.])
        self.assertEqual(sized.efficiency.tolist(), equipment.efficiency.tolist())
        self.assertEqual(sized.share_fuel_2020.tolist(), equipment.share_fuel_2020.tolist())

    def test_pooled_peak_accounts_for_coincidence_and_annual_mix(self):
        equipment = pd.DataFrame(dict(System="HR", zone="HR1", Industry=["A", "B"], category="all",
                                      unit_name=["Gas_industry", "Coal_industry"], fuel_type=["Gas", "Coal"],
                                      include_in_the_model="N", cap_mw=[100., 200.], share_fuel_2020=1.,
                                      max_share_fuel=1., efficiency=1., CO2Intensity=0.))
        profiles = pd.DataFrame(dict(System="HR", zone="HR1", period=[1, 2], A=[100., 100.], B=[0., 200.]))
        pooled = pooled_industry(equipment, profiles, equipment, size_for_peak=True)
        self.assertEqual(pooled.cap_mw.tolist(), [150., 200.])
        errors, _ = industry_checks(equipment, pooled, profiles, "regular", check_peak=True)
        self.assertEqual(errors, [])
        errors, _ = industry_checks(equipment, pooled.assign(cap_mw=[100., 200.]), profiles, "regular", check_peak=True)
        self.assertTrue(any("peak sizing" in error for error in errors))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "flex_tech.xlsx"
            with pd.ExcelWriter(path, engine="openpyxl") as writer:
                equipment.to_excel(writer, sheet_name="Industry_data", index=False)
                pooled.to_excel(writer, sheet_name="simple_industry", index=False)
                pd.DataFrame().to_excel(writer, sheet_name="_remainder_calc", index=False)
            link(path, profiles, size_for_peak=True)
            workbook = load_workbook(path)
            self.assertTrue(workbook["simple_industry"].cell(2, pooled.columns.get_loc("cap_mw")+1).value.startswith("=MAX("))
            workbook.close()
            self.assertEqual(pd.read_excel(path, "simple_industry").cap_mw.tolist(), [150., 200.])

    def test_process_uses_first_model_year_output_and_normalized_shape(self):
        key = dict(System="HR", zone="HR1", Industry="Iron_steel", branch="steel")
        process = pd.DataFrame([dict(**key, component="heat", activity_factor=2., energy_intensity_MWh_per_activity=.5)])
        products = pd.DataFrame([{**key, 2020: 100., 2030: 150.}])
        equipment = pd.DataFrame([dict(**key, component="heat", share_fuel_2020=.8)])
        profiles = pd.DataFrame(dict(System="HR", zone="HR1", period=[1, 2], Iron_steel=[1., 3.]))
        self.assertAlmostEqual(complex_floor(equipment, process, products, profiles, 2030).iloc[0], 90.)


if __name__ == "__main__":
    unittest.main()
