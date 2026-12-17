"""Paired energy-provider selection without requiring a licensed local database."""

import pickle
import sqlite3
import unittest
from unittest.mock import patch

from boundary_helpers import grinding_request
from src.recipes import background as bg
from src.recipes.calculation import characterize_scm, scm_foreground
from src.recipes.electricity_scenarios import (
    DELIVERY_CODES, SCENARIOS, HV, MV, TRANSFORMER, LEGACY_ENERGY_VERSION,
)


def _exact(name, location, unit):
    return dict(code=f'{name}@{location}', name=name, location=location, unit=unit,
                reference_product='electricity' if unit == 'kilowatt hour' else 'heat')


def synthetic_grid():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript('''
        CREATE TABLE activitydataset (id INTEGER PRIMARY KEY, database, code, name, location, product, data);
        CREATE TABLE exchangedataset (id INTEGER PRIMARY KEY, output_database, output_code,
                                      input_database, input_code, type, data);
    ''')
    names = {**DELIVERY_CODES, 'grid': 'Synthetic grid', 'local': 'Synthetic local'}
    for key in ('E1', 'E2'):
        names[SCENARIOS[key]['generation_code']] = SCENARIOS[key]['generation_name']
    for code, name in names.items():
        voltage = 'medium' if code in (MV, TRANSFORMER, 'local') else 'high'
        db.execute('INSERT INTO activitydataset VALUES (NULL,?,?,?,?,?,?)',
                   (bg.DATABASE, code, name, 'DE', f'electricity, {voltage} voltage',
                    pickle.dumps(dict(unit='kilowatt hour'))))
    for output, code, amount in [(HV, HV, .1), (HV, 'grid', 1), (TRANSFORMER, HV, 1.04),
                                 (MV, MV, .05), (MV, TRANSFORMER, .75), (MV, 'local', .25),
                                 *[(k, k, 1) for k in DELIVERY_CODES]]:
        kind = 'production' if code == output and amount == 1 else 'technosphere'
        db.execute('INSERT INTO exchangedataset VALUES (NULL,?,?,?,?,?,?)',
                   (bg.DATABASE, output, bg.DATABASE, code, kind, pickle.dumps(
                       dict(unit='kilowatt hour', type=kind, amount=amount))))
    return db


class PairedEnergyScenarioTests(unittest.TestCase):
    def test_e0_uses_original_markets_without_grid_reconstruction(self):
        with patch.object(bg, 'exact_activity', side_effect=_exact) as exact, \
                patch.object(bg, 'activity', side_effect=AssertionError('unexpected derived supply')):
            electricity, factor, heat, heat_factor = bg.sensitivity_energy('E0')
        self.assertIsNone(factor)
        self.assertIsNone(heat_factor)
        self.assertEqual(electricity['name'], 'market for electricity, medium voltage')
        self.assertEqual(electricity['location'], 'DE')
        self.assertEqual(heat['name'], SCENARIOS['E0']['heat_name'])
        self.assertEqual(heat['unit'], 'megajoule')
        self.assertEqual(exact.call_count, 2)

    def test_derived_electricity_keeps_losses_and_grid_burdens_once(self):
        # Synthetic markets have common burdens .09, .02 and .03.
        high = (.45 + .09) / .9
        converted = high * 1.04 + .02
        scores = {HV: high, TRANSFORMER: converted, 'grid': .45, 'local': .11,
                  MV: (.75 * converted + .25 * .11 + .03) / .95,
                  SCENARIOS['E1']['generation_code']: .8, SCENARIOS['E2']['generation_code']: .04}
        lignite = (((.8 + .09) / .9) * 1.04 + .02 + .03) / .95
        expected = {'E1': lignite, 'E2': lignite + (.04 - .8) * round(1.04 / (.9 * .95), 9)}
        for key in ('E1', 'E2'):
            with self.subTest(scenario=key), patch.object(bg, 'connection', side_effect=synthetic_grid), \
                    patch.object(bg, 'exact_activity', side_effect=_exact), \
                    patch.object(bg, 'factors', side_effect=lambda rows: {r['code']: scores[r['code']] for r in rows}):
                electricity, result, heat, heat_factor = bg.sensitivity_energy(key)
                self.assertNotIn('factor', SCENARIOS[key])
                self.assertEqual(electricity['code'], 'paper-' + key)
                self.assertEqual(electricity['location'], 'DE')
                self.assertAlmostEqual(result, expected[key], places=14)
                self.assertIsNone(heat_factor)
                self.assertEqual(heat['unit'], 'megajoule')
                self.assertEqual(heat['name'], SCENARIOS[key]['heat_name'])
                self.assertEqual(heat['location'], 'GLO' if key == 'E2' else 'Europe without Switzerland')
        self.assertIn('wind, 1-3MW turbine, onshore', SCENARIOS['E2']['generation_name'])

    def test_incomplete_delivery_chain_never_uses_a_fallback_factor(self):
        for code in ('grid', 'local', HV):
            def missing_input():
                db = synthetic_grid()
                db.execute("DELETE FROM exchangedataset WHERE input_code=? AND output_code!=?", (code, code))
                return db
            with self.subTest(code=code), patch.object(bg, 'connection', side_effect=missing_input), \
                    patch.object(bg, 'exact_activity', side_effect=_exact), \
                    patch.object(bg, 'factors', side_effect=AssertionError('unexpected factor lookup')):
                with self.assertRaises(bg.BackgroundUnavailable):
                    bg.sensitivity_energy('E2')

    def test_swiss_e2_stays_readable_but_is_not_silently_recalculated_as_wind(self):
        route = grinding_request()
        route['lca_settings'].update(energy_scenario_version=LEGACY_ENERGY_VERSION, electricity_scenario='E2')
        self.assertTrue(scm_foreground(route)[1].ok)
        with self.assertRaisesRegex(ValueError, 'Swiss renewable electricity'):
            characterize_scm(route)

    def test_e1_rejects_a_changed_delivered_electricity_chain(self):
        with patch.object(bg, 'exact_activity', side_effect=_exact), \
                patch.object(bg, 'activity', return_value=dict(name='wrong', location='DE', unit='kilowatt hour')):
            with self.assertRaisesRegex(bg.BackgroundUnavailable, 'delivery chain differs'):
                bg.sensitivity_energy('E1')

    def test_default_heat_is_a_market(self):
        self.assertEqual(bg.DEFAULT_PROVIDERS['heat'],
                         ('market for heat, district or industrial, natural gas',
                          'Europe without Switzerland'))


if __name__ == '__main__':
    unittest.main()
