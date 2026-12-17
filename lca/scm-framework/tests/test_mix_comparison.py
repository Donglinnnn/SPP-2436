"""Pairing and change calculations use saved data only, including legacy mixes."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from boundary_helpers import synthetic_background, temporary_database
from src.application import create_app
from src.recipes import service
from src.recipes.comparison import compare_recipes


def saved(uid, gwp, tests=(), **changes):
    result = dict(specimen_class='concrete', method=['EF', 'GWP100'],
                  background_fingerprint='test', preparation={'included': True},
                  scm_transport={'included': False}, gwp_kg_co2e_m3=gwp,
                  performance={'tests': list(tests)})
    result.update(changes)
    return dict(id=uid, result=result)


def strength(value, age=28, **changes):
    row = dict(property='compressive_strength', value=value, unit='MPa',
               test_age_days=age, matches_recipe=True, specimen='Prism halves',
               curing='Water', test_method_conditions='EN 12390-3')
    return dict(row, **changes)


def chloride(value, **changes):
    row = dict(property='chloride_migration_coefficient', unit='m²/s', value=value,
               matches_recipe=True, test_age_days=28, test_method_conditions='LNEC E 463',
               specimen='Discs', curing='Water')
    return dict(row, **changes)


class CompareRecipesTests(unittest.TestCase):
    def test_control_and_scm_at_different_strengths(self):
        a = saved('control', 326.73370289708322, [strength(35.4), chloride(30.2e-12)])
        b = saved('scm', 311.31265164705627, [chloride(32.2e-12), strength(34.4)],
                  scm_carbon_accounting={'mode': 'legacy_release_minus_storage'},
                  scm_transport={'included': True, 'distance_km': 100},
                  scm_replacement_fraction=.05)
        originals = deepcopy((a, b))
        comparison = compare_recipes(a, b)
        self.assertEqual((a, b), originals)
        self.assertTrue(any('legacy' in w for w in comparison['warnings']))
        self.assertTrue(any('delivery' in w for w in comparison['warnings']))
        gwp, fc, index, migration = comparison['rows']
        self.assertAlmostEqual(gwp['change_percent'], -4.71976141833)
        self.assertAlmostEqual(fc['change_percent'], -2.824858757)
        self.assertAlmostEqual(index['change_percent'], -1.949987041)
        self.assertEqual(index['key'], 'strength_index')
        self.assertAlmostEqual(index['alternative'], 311.31265164705627 / 34.4)
        self.assertAlmostEqual(migration['reference_index'], 106.62251656)
        self.assertAlmostEqual(migration['delta'], 2e-12, places=23)
        self.assertEqual(migration['direction'], 'lower')
        self.assertEqual(fc['direction'], 'higher')

    def test_pair_exact_age_and_conditions_regardless_of_order_or_source(self):
        a = saved('a', 200, [strength(30), strength(10, 7), chloride(2), chloride(3, curing='Air')])
        b = saved('b', 180, [strength(20, 7), strength(25, source='Different report'),
                             chloride(2.5, curing='Air'), chloride(4)])
        rows = compare_recipes(a, b)['rows']
        self.assertEqual([r['alternative'] for r in rows], [180, 25, 180/25, 20, 9, 4, 2.5])
        self.assertIn('7 d', rows[3]['label'])
        self.assertTrue(all(not r['reason'] for r in rows))

    def test_mismatch_and_absence_never_create_paired_changes(self):
        for change in (dict(unit='10⁻¹² m²/s'), dict(test_age_days=56), dict(exposure_days=14),
                       dict(test_method_conditions='Modified method'), dict(specimen='Cube'),
                       dict(property='chloride_diffusion_coefficient'), dict(curing=''),
                       dict(matches_recipe=False)):
            with self.subTest(change=change):
                a = saved('a', 100, [chloride(3)])
                b = saved('b', 120, [chloride(2, **change)])
                rows = compare_recipes(a, b)['rows'][1:]
                self.assertEqual([(r['reference'], r['alternative']) for r in rows], [(3, None), (None, 2)])
                for r in rows:
                    self.assertTrue(r['reason'])
                    self.assertIsNone(r['change_percent'])
                    self.assertIsNone(r['delta'])
                    self.assertIsNone(r['reference_index'])

    def test_missing_ages_and_unconfirmed_tests(self):
        for row in (strength(30, None), strength(31, matches_recipe=False),
                    chloride(2, property='carbonation_depth', unit='mm')):
            rows = compare_recipes(saved('a', 100, [row]), saved('b', 90, [row]))['rows']
            self.assertEqual(len(rows), 2)
            self.assertTrue(rows[1]['reason'])
            self.assertIsNone(rows[1]['delta'])

    def test_incompatible_lca_only_suppresses_environmental_deltas(self):
        for updates in (dict(method=['different method']), dict(background_fingerprint='different project'),
                        dict(preparation={'included': False}),
                        dict(warnings=['The SCM item retains its saved background snapshot; the current database has changed.'])):
            with self.subTest(updates=updates):
                a = saved('a', 240, [strength(40)])
                b = saved('b', 220, [strength(39)], **updates)
                gwp, fc, index = compare_recipes(a, b)['rows']
                self.assertIsNone(gwp['delta'])
                self.assertIsNone(index['delta'])
                self.assertEqual(fc['delta'], -1)
                self.assertEqual(index['reference'], 6)
                self.assertTrue(gwp['reason'])

    def test_different_classes_never_rank(self):
        result = compare_recipes(saved('a', 100, [strength(40)]),
                                 saved('b', 200, [strength(41)], specimen_class='mortar'))
        self.assertTrue(result['warnings'])
        for row in result['rows']:
            self.assertIsNone(row['delta'])
            self.assertIsNone(row['change_percent'])
            self.assertIsNotNone(row['alternative'])

    def test_scm_basis_and_carbon_policy(self):
        first = saved('a', 120, scm_boundary_record={'computed': {'output': {'basis': 'dry'}}},
                      scm_carbon_accounting={'mode': 'source_avoided_once'})
        second = saved('b', 130, scm_boundary_record={'computed': {'output': {'basis': 'wet'}}},
                       scm_carbon_accounting={'mode': 'legacy_release_minus_storage'})
        result = compare_recipes(first, second)
        messages = ' '.join(result['warnings'])
        self.assertIn('output bases', messages)
        self.assertIn('carbon accounting', messages)
        self.assertIsNone(result['rows'][0]['delta'])

    def test_nonpositive_reference_and_unrepresentable_ratios(self):
        for start in (0, -2, 1e-310):
            gwp, migration = compare_recipes(saved('a', start, [chloride(0)]),
                                              saved('b', 3, [chloride(2e-12)]))['rows']
            self.assertEqual(gwp['delta'], 3-start)
            self.assertEqual(migration['delta'], 2e-12)
            for row in (gwp, migration):
                self.assertIsNone(row['change_percent'])
                self.assertIsNone(row['reference_index'])
                self.assertTrue(row['reason'])
                json.dumps(row, allow_nan=False)
        self.assertEqual(compare_recipes(saved('a', 12), saved('b', 0))['rows'][0]['reference_index'], 0)

    def test_custom_indicators_and_replicates_are_not_implicitly_paired(self):
        a = saved('a', 100, [chloride(1), chloride(2),
                             chloride(10, property='other', property_name='Custom A')])
        b = saved('b', 90, [chloride(3), chloride(9, property='other', property_name='Custom B')])
        rows = compare_recipes(a, b)['rows'][1:]
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(row['delta'] is None for row in rows))
        self.assertTrue(all('replicate' in row['reason'] for row in rows[:3]))

    def test_legacy_age_and_unconfirmed_durability(self):
        legacy = dict(strength_mpa=40, age_days=28, index_kg_co2e_m3_mpa=10,
                      durability_tests=[dict(property='chloride_migration_coefficient',
                                             value=1e-12, unit='m²/s', test_age_days=28)])
        result = compare_recipes(saved('a', 400, performance=legacy), saved('b', 360, performance=legacy))
        _, fc, index, migration = result['rows']
        self.assertAlmostEqual(index['change_percent'], -10)
        self.assertEqual(fc['delta'], 0)
        self.assertIsNone(migration['delta'])
        self.assertTrue(any('details' in msg for msg in result['warnings']))

    def test_reject_same_or_invalid_record(self):
        for other in (saved('a', 200), saved('b', None), saved('b', float('nan')), None):
            with self.assertRaises(ValueError):
                compare_recipes(saved('a', 100), other)

    def test_endpoint_uses_saved_mixes_with_no_background_access(self):
        with temporary_database():
            client = create_app().test_client()
            with synthetic_background():
                ids = []
                for name, kg in [('Control', 600), ('Alternative', 550)]:
                    recipe = dict(name=name, specimen_class='paste', amounts={'cement': kg, 'water': 400},
                                  basis='per_m3', preparation_mode='none', performance_tests=[strength(40)])
                    ids.append(service.create_recipe(recipe)['id'])
            url = '/api/v1/recipes/compare'
            body = dict(reference_id=ids[0], alternative_id=ids[1])
            with patch.object(service, 'calculate', side_effect=AssertionError('No LCIA allowed')):
                response = client.post(url, json=body)
                self.assertEqual(response.status_code, 200, response.get_json())
                self.assertEqual(response.get_json()['rows'][0]['delta'], -25)
                self.assertEqual(client.post(url, json=dict(body, alternative_id=ids[0])).status_code, 422)
                self.assertEqual(client.post(url, json=dict(body, alternative_id='missing')).status_code, 404)
                self.assertEqual(client.post(url, json=dict(body, result={})).status_code, 422)
            self.assertEqual(len(service.list_recipes()), 2)


if __name__ == '__main__':
    unittest.main()
