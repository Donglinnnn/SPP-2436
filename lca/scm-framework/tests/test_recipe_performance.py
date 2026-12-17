"""Performance inputs, saved results and legacy snapshots on synthetic inventories."""
import copy
import unittest
from unittest.mock import patch

from boundary_helpers import synthetic_background, temporary_database
from src.application import create_app
from src.recipes import background, service
from src.recipes.performance import PERFORMANCE_PROPERTIES, tests_for_record as read_tests


def recipe(**updates):
    return dict(dict(name='Trial', specimen_class='paste', amounts={'cement':600, 'water':400},
                     basis='per_m3', preparation_mode='none'), **updates)


def strength(age=28, value=40, **updates):
    return dict(dict(property='compressive_strength', value=value, unit='MPa',
                     test_age_days=age, matches_recipe=True), **updates)


class RecipePerformanceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temporary_database())
        self.enterContext(synthetic_background())
        self.enterContext(patch.object(background, 'preparation_status', return_value=dict(available=True)))
        self.enterContext(patch.object(background, 'preparation_gwp', return_value=dict(gwp_kg_co2e_m3=7.5)))
        self.enterContext(patch.object(background, 'concrete_references', return_value=[]))
        self.client = create_app().test_client()

    def test_available_indicators_and_custom_label(self):
        schema = self.client.get('/api/v1/recipe-schema').get_json()
        self.assertEqual(schema['performance_properties'], list(PERFORMANCE_PROPERTIES))
        self.assertEqual({p['category'] for p in PERFORMANCE_PROPERTIES},
                         {'Mechanical strength', 'Chloride ingress', 'Carbonation resistance',
                          'Water absorption', 'Other'})
        records = [dict(property=p['value'], unit=p['unit'] or 'mm', property_name='Custom',
                        value=25, matches_recipe=True, test_age_days=28)
                   for p in PERFORMANCE_PROPERTIES]
        result = service.calculate(recipe(performance_tests=records))['performance']
        self.assertEqual(len(result['tests']), len(records))
        self.assertEqual(result['tests'][-1]['property_name'], 'Custom')
        self.assertEqual([r['property'] for r in result['tests'] if r['index_kg_co2e_m3_mpa'] is not None],
                         ['compressive_strength'])

    def test_ages_and_matching_do_not_change_gwp(self):
        records = [strength(7, 20), strength(28, 40), strength(90, 50), strength(None, 30),
                   strength(28, 42, matches_recipe=False)]
        raw = recipe(performance_tests=records)
        old = copy.deepcopy(raw)
        result = service.calculate(raw)
        self.assertEqual(raw, old)
        perf = result.pop('performance')
        baseline = service.calculate(recipe())
        baseline.pop('performance')
        self.assertEqual(result, baseline)
        self.assertEqual([r['index_kg_co2e_m3_mpa'] for r in perf['tests']], [25, 12.5, 10, None, None])
        self.assertEqual(perf['index_kg_co2e_m3_mpa'], 12.5)
        self.assertEqual(perf['strength_mpa'], 40)
        self.assertEqual(perf['age_days'], 28)

    def test_invalid_inputs_report_row_via_api(self):
        for bad in [None, 42, strength(property='unlisted'), strength(property='other'), strength(unit='Pa'),
                    strength(age=-1), strength(value=0), strength(value=True), strength(value='NaN'),
                    strength(value='1e-320', age=7), strength(matches_recipe='true'),
                    strength(specimen=[]), strength(curing='a'*1001), strength(source=1),
                    strength(exposure_days='Infinity'), strength(age='28')]:
            with self.subTest(bad=bad):
                result = self.client.post('/api/v1/recipes', json=recipe(performance_tests=[strength(), bad]))
                self.assertEqual(result.status_code, 422)
                self.assertTrue(result.get_json()['error'])
        self.assertEqual(service.list_recipes(), [])
        with self.assertRaisesRegex(ValueError, 'Performance test 2.*28 days'):
            service.calculate(recipe(performance_tests=[strength(), strength('28')]))
        with self.assertRaisesRegex(ValueError, 'must be a list'):
            service.calculate(recipe(performance_tests={}))

    def test_snapshot_fields_and_derived_values(self):
        records = [strength(28, 40, index_kg_co2e_m3_mpa=9999),
                   dict(property='carbonation_depth', unit='mm', value='1.5', specimen='Cube',
                        test_age_days=28, exposure_days=56, curing='Water', source=' Lab notebook ',
                        test_method_conditions='Exposure at 3% CO₂', matches_recipe=True)]
        response = self.client.post('/api/v1/recipes', json=recipe(performance_tests=records))
        self.assertEqual(response.status_code, 201)
        saved = response.get_json()
        with patch.object(service, 'calculate', side_effect=AssertionError('unexpected recalculation')):
            reopened = self.client.get('/api/v1/recipes/'+saved['id']).get_json()
            self.assertEqual(saved, reopened)
            tests = read_tests(reopened)
            self.assertEqual(tests, saved['result']['performance']['tests'])
            self.assertEqual(tests[0]['index_kg_co2e_m3_mpa'], 12.5)
            self.assertEqual(tests[1], dict(records[1], property_name='', source='Lab notebook',
                                            index_kg_co2e_m3_mpa=None, value=1.5))

    def test_read_legacy_and_remove_stale_values(self):
        old = recipe(strength_mpa=40, strength_age_days=28, strength_matches_recipe=True,
                     durability_tests=[dict(property='chloride_migration_coefficient', unit='m²/s',
                                            value='1.2e-12', test_age_days=28)])
        saved = service.create_recipe(old)
        copy_saved = copy.deepcopy(saved)
        tests = read_tests(saved)
        self.assertEqual(tests[0]['index_kg_co2e_m3_mpa'], 12.5)
        self.assertIsNone(tests[1]['matches_recipe'])
        self.assertEqual(saved, copy_saved)
        self.assertNotIn('tests', saved['result']['performance'])
        for records in [[], [strength(7)], [strength(matches_recipe=False)]]:
            perf = service.calculate(dict(old, performance_tests=records))['performance']
            self.assertIsNone(perf['index_kg_co2e_m3_mpa'])
            self.assertEqual(len(perf['tests']), len(records))

    def test_existing_database_reference_still_requires_matched_28_days(self):
        payload = recipe(specimen_class='concrete', preparation_mode='mixing',
                         amounts=dict(cement=400, water=200, sand=500, aggregate=1000),
                         reference_concrete_code='sample')
        ref = dict(code='sample', strength_mpa=40, age_days=28)
        with patch.object(background, 'concrete_reference', return_value=ref):
            for record in [strength(7), strength(matches_recipe=False), strength(28, 39)]:
                with self.assertRaisesRegex(ValueError, '28-day|same MPa'):
                    service.calculate(dict(payload, performance_tests=[record]))
            actual = service.calculate(dict(payload, performance_tests=[strength(7, 22), strength(28, 40)]))
            self.assertEqual(actual['reference_concrete']['strength_mpa'], 40)


if __name__ == '__main__':
    unittest.main()
