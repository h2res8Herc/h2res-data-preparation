import unittest

import pandas as pd

from model_input_bundle import transport_parameters


class RailFleetTests(unittest.TestCase):
    def test_export_repairs_cached_rail_stock_and_keeps_services_separate(self):
        fleet = pd.DataFrame([
            dict(System="HR", zone=zone, sector=sector, unit_name=unit, type=kind,
                 number=0., total_load=load * weight, efficiency_primary=1.)
            for sector, unit, kind, load in (
                ("Rail_transport", "ICE_RAIL_CARGO", "ICE", 100.),
                ("Rail_transport", "EL_RAIL_CARGO", "EL", 100.),
                ("Rail_metro_and_tram", "ICE_RAIL", "ICE", 20.),
                ("Rail_metro_and_tram", "EL_RAIL", "EL", 20.),
            )
            for zone, weight in (("north", .25), ("south", .75))
        ])
        marine = pd.DataFrame(dict(System=["HR", "HR"], zone=["north", "north"],
                                   sector=["Domestic_coastal_shipping", "Inland_waterways"],
                                   unit_name=["ICE_MARINE_SHORT", "ICE_MARINE_MID"],
                                   type="ICE", number=[4., 3.], total_load=[80., 50.], efficiency_primary=1.))
        generated = pd.concat([fleet, marine], ignore_index=True)
        reference = pd.concat([fleet, marine.iloc[:1].assign(sector="Domestic_shipping")], ignore_index=True).assign(zone="HR1")

        result, _ = transport_parameters(generated, reference)

        counts = result.groupby("unit_name").number.sum().to_dict()
        self.assertEqual(counts, {"EL_RAIL": 65., "ICE_RAIL": 113., "EL_RAIL_CARGO": 141.,
                                  "ICE_RAIL_CARGO": 165., "ICE_MARINE_SHORT": 4., "ICE_MARINE_MID": 3.})
        self.assertEqual(result.loc[result.unit_name.eq("ICE_RAIL_CARGO"), "number"].tolist(), [41.25, 123.75])
        self.assertEqual(set(result.sector), set(generated.sector))
        self.assertEqual({row['observation_year'] for row in result.attrs['rail_fleet']}, {2020})

    def test_reported_zeros_and_positive_prepared_stock_are_preserved(self):
        from transport.script.rail_fleet import allocate_rail_fleet

        prepared = pd.DataFrame(dict(System=['HR', 'LT'], unit_name=['ICE_RAIL', 'EL_RAIL_CARGO'],
                                     zone=['HR1', 'LT1'], number=[59., 0.], total_load=[100., 50.]))
        result, notes = allocate_rail_fleet(prepared)
        self.assertEqual(result.number.tolist(), [59., 0.])
        self.assertEqual(notes[0]['prepared_stock'], 59.)
        self.assertEqual(notes[1]['observation_year'], 2020)
