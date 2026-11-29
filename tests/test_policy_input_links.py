from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
import pandas as pd

from policy_input_links import national_table, generation_checks, synchronize


class PolicyInputTests(unittest.TestCase):
    def fixture(self):
        plants=pd.DataFrame(dict(System=['HR','HR'],Zone=['a','b'],fuel_type=['Gas','Coal']))
        targets={('HR','a'),('HR','b')}
        source=pd.DataFrame(dict(System='HR',Zone='HR1',Year=2025,Fuel=['Gas','Coal','Biomass'],Target_TWh=[2.3,.6,.5]))
        return source,targets,plants

    def test_national_calibration_is_an_aggregate_not_a_demand_allocation(self):
        source,targets,plants=self.fixture()
        result,notes=national_table(source,targets,plants,'generation_targets')
        self.assertEqual(result.Zone.tolist(),['*','*'])
        self.assertEqual(result.Target_TWh.tolist(),[2.3,.6])
        self.assertEqual(generation_checks(result,plants,targets),[])
        absent=[r for r in notes if not r['applied']]
        self.assertEqual([(r['Fuel'],r['supplied_target_TWh']) for r in absent],[('Biomass',.5)])
        self.assertEqual(len(source),3)

    def test_wrong_regional_fuel_calibration_fails_before_model_build(self):
        source,targets,plants=self.fixture()
        wrong=source.iloc[:1].assign(Zone='b')
        self.assertTrue(generation_checks(wrong,plants,targets))

    def test_national_budgets_are_not_duplicated_in_each_region(self):
        _,targets,plants=self.fixture()
        for sheet in ('hydro_caps','biomass_caps'):
            source=pd.DataFrame(dict(System=['HR'],Zone=['HR1'],Year=['*'],Cap_TWh=[6.5]))
            result,_=national_table(source,targets,plants,sheet)
            self.assertEqual(result.Cap_TWh.tolist(),[6.5])
            self.assertEqual(result.Zone.tolist(),['*'])

    def test_both_policy_workbooks_cover_active_zones_with_and_without_system_columns(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            reference, output = root / 'reference', root / 'output'
            (reference / 'data').mkdir(parents=True)
            output.mkdir()
            files = ('policy.xlsx', 'policy_efuel.xlsx')
            for name in files:
                source = reference / 'data' / name
                with pd.ExcelWriter(source) as workbook:
                    pd.DataFrame({'zone': ['HR1', 'SI1'], 2025: [42., 19.]}).to_excel(workbook, sheet_name='Carbon_tax_national', index=False)
                    pd.DataFrame({'zone': ['HR1', 'SI1'], 2020: [2., 1.]}).to_excel(workbook, sheet_name='carbon_intens_hist', index=False)
                    pd.DataFrame({'zone': ['HR1', 'coast', 'SI1'], 'input_base_year': [20., 4., 7.]}).to_excel(workbook, sheet_name='refinery', index=False)
                    pd.DataFrame({'System': ['HR'], 'Zone': ['HR1'], 'Year': ['*'], 'Cap_TWh': [6.5]}).to_excel(workbook, sheet_name='hydro_caps', index=False)
                shutil.copy2(source, output / name)
            pd.DataFrame({'unit_name': ['existing'], 'System': ['HR'], 'Zone': ['coast'], 'fuel_type': ['Hydro']}).to_csv(output / 'generators.csv', index=False)
            pd.DataFrame({'period': [1, 1, 1, 1], 'System': ['HR', 'HR', 'HR', 'SI'],
                          'Zone': ['coast', 'HR_A', 'HR_B', 'SI_A'], 'Power': [6., 1., 3., 2.]}).to_csv(output / 'electricity_demand.csv', index=False)
            targets = {('HR', 'coast'), ('HR', 'HR_A'), ('HR', 'HR_B'), ('SI', 'SI_A')}

            notes = synchronize(output, reference, targets)

            self.assertEqual({row['workbook'] for row in notes}, set(files))
            for name in files:
                with pd.ExcelFile(output / name) as workbook:
                    taxes = workbook.parse('Carbon_tax_national').set_index('zone')[2025]
                    intensity = workbook.parse('carbon_intens_hist').set_index('zone')[2020]
                    self.assertEqual(taxes.loc[['HR_A', 'HR_B', 'SI_A']].tolist(), [42., 42., 19.])
                    self.assertEqual(intensity.loc[['HR_A', 'HR_B', 'SI_A']].tolist(), [2., 2., 1.])
                    refinery = workbook.parse('refinery').set_index('zone').input_base_year
                    self.assertEqual(refinery.loc[['coast', 'HR_A', 'HR_B', 'SI_A']].tolist(), [4., 4., 12., 7.])
                    hydro = workbook.parse('hydro_caps').set_index('System')
                    self.assertEqual(hydro.loc['HR', ['Zone', 'Cap_TWh']].tolist(), ['*', 6.5])


if __name__=='__main__':unittest.main()
