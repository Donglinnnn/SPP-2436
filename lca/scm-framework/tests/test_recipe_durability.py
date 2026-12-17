"""Optional durability records cannot alter recipe GWP or strength screening.

Exercise the real service, routes and SQLite persistence with synthetic
background providers and a disposable database, never the user's database.
"""
import copy
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src import db
from src.application import create_app
from src.recipes import background, service
from src.recipes.durability import DURABILITY_PROPERTIES, normalize_durability_tests


def recipe(**overrides):
    payload = dict(name='Synthetic durability test', specimen_class='paste',
                   basis='per_m3', preparation_mode='none',
                   amounts=dict(cement=600, water=400), strength_mpa=40,
                   strength_age_days=28, strength_matches_recipe=True)
    payload.update(overrides)
    return payload


def durability_record(**overrides):
    row = dict(property='chloride_migration_coefficient', value='1.2e-12',
               unit='m²/s', test_age_days=28,
               test_method_conditions='Synthetic test; saturated specimen',
               source='Synthetic example only')
    row.update(overrides)
    return row


class RecipeDurabilityTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        temporary = Path(self.stack.enter_context(TemporaryDirectory(prefix='recipe-durability-tests-')))
        self.stack.enter_context(patch.object(db, 'DATA_DIR', temporary))
        self.stack.enter_context(patch.object(db, 'DB_PATH', temporary / 'recipes.sqlite3'))
        db.init_db()
        providers = {key: dict(code=key, name=f'Synthetic {key}', location='XX', unit='kilogram')
                     for key in ('cement', 'sand', 'aggregate', 'water', 'electricity', 'machine')}
        providers['electricity']['unit'] = 'kilowatt hour'
        for name, value in {
            'catalogue': dict(providers=providers, cements=[providers['cement']]),
            'preparation_status': dict(available=True),
            'preparation_gwp': dict(gwp_kg_co2e_m3=7.5),
            'fingerprint': 'synthetic-durability-test',
            'concrete_references': [],
            'lca_catalogue': dict(transport=[], defaults=dict(transport_code='test')),
        }.items():
            self.stack.enter_context(patch.object(background, name, return_value=value))
        self.stack.enter_context(patch.object(background, 'factors', side_effect=lambda rows: {
            row['code']: .5 for row in rows}))
        self.app = create_app()
        self.client = self.app.test_client()

    def test_omitted_null_and_empty_preserve_original_calculation(self):
        baseline = service.calculate(recipe())
        self.assertEqual(baseline['performance']['durability_tests'], [])
        self.assertEqual(baseline['gwp_kg_co2e_m3'], 500)
        self.assertEqual(baseline['performance']['index_kg_co2e_m3_mpa'], 12.5)
        for empty in (None, []):
            with self.subTest(empty=empty):
                self.assertEqual(service.calculate(recipe(durability_tests=empty)), baseline)

    def test_records_preserve_every_other_calculation_field(self):
        baseline = service.calculate(recipe())
        for metadata in DURABILITY_PROPERTIES:
            row = durability_record(property=metadata['value'], property_name='Synthetic property')
            if row['property'] == 'other':
                row['value'] = -3.2
            with self.subTest(property=row['property']):
                payload = recipe(durability_tests=[row])
                original_payload = copy.deepcopy(payload)
                result = service.calculate(payload)
                records = result['performance'].pop('durability_tests')
                expected = copy.deepcopy(baseline)
                expected['performance'].pop('durability_tests')
                self.assertEqual(result, expected)
                self.assertEqual(payload, original_payload)
                self.assertEqual(records[0]['value'], float(row['value']))
                self.assertEqual(records[0]['unit'], 'm²/s')
                self.assertEqual(records[0]['property_name'],
                                 'Synthetic property' if row['property'] == 'other' else '')

    def test_optional_details_original_units_and_supported_fields_only(self):
        rows = [durability_record(value='0', unit=' ×10⁻¹² m²/s ', test_age_days=' ',
                                  test_method_conditions=None, source=None,
                                  unexpected='not included in result'),
                dict(property='other', property_name=' Measured change ', value='-2.5e-2', unit='%')]
        result = service.calculate(recipe(durability_tests=rows))['performance']['durability_tests']
        self.assertEqual(result[0], dict(
            property='chloride_migration_coefficient', property_name='', value=0.0,
            unit='×10⁻¹² m²/s', test_age_days=None, test_method_conditions='', source=''))
        self.assertEqual(result[1]['value'], -.025)
        self.assertEqual(result[1]['property_name'], 'Measured change')
        self.assertIsNone(result[1]['test_age_days'])
        positive_age = normalize_durability_tests([durability_record(test_age_days='5.6e1')])
        self.assertEqual(positive_age[0]['test_age_days'], 56)

    def test_durability_never_enables_or_disables_strength_index(self):
        for changes, index_expected in (
            (dict(strength_mpa=None), False),
            (dict(strength_age_days=7), False),
            (dict(strength_matches_recipe=False), False),
            ({}, True),
        ):
            with self.subTest(changes=changes):
                baseline = service.calculate(recipe(**changes))
                result = service.calculate(recipe(**changes, durability_tests=[durability_record()]))
                result['performance']['durability_tests'] = []
                self.assertEqual(result, baseline)
                self.assertEqual(result['performance']['index_kg_co2e_m3_mpa'] is not None, index_expected)

    def test_invalid_containers_and_properties_have_useful_errors(self):
        for invalid in ('', {}, True, 2):
            with self.subTest(container=invalid):
                with self.assertRaisesRegex(ValueError, 'Durability tests must be a list'):
                    service.calculate(recipe(durability_tests=invalid))
        for invalid in (None, [], 'row', 4):
            with self.subTest(row=invalid):
                with self.assertRaisesRegex(ValueError, 'Durability test 2 must be an object'):
                    service.calculate(recipe(durability_tests=[durability_record(), invalid]))
        for invalid in ('unknown', '', None, True, []):
            with self.subTest(property=invalid):
                with self.assertRaisesRegex(ValueError, 'Durability test 2 property'):
                    service.calculate(recipe(durability_tests=[durability_record(), durability_record(property=invalid)]))

    def test_invalid_values_rejected_including_bool_nan_and_infinity(self):
        for invalid in (None, '', 'not a number', True, False, [], {}, float('nan'),
                        float('inf'), -float('inf'), 'NaN', 'Infinity', '1e9999', 10**400, -1):
            with self.subTest(value=invalid):
                with self.assertRaisesRegex(ValueError, 'Durability test 2 value'):
                    service.calculate(recipe(durability_tests=[durability_record(), durability_record(value=invalid)]))
        # Other may be negative but still requires a finite numeric value.
        for invalid in (True, float('nan'), float('inf')):
            with self.subTest(other_value=invalid):
                with self.assertRaisesRegex(ValueError, 'Durability test 1 value'):
                    service.calculate(recipe(durability_tests=[durability_record(
                        property='other', property_name='Synthetic property', value=invalid)]))

    def test_invalid_age_and_text_fields_are_identified_by_row(self):
        for invalid in (0, -1, True, False, [], {}, 'bad', float('nan'), float('inf'), '1e9999'):
            with self.subTest(age=invalid):
                with self.assertRaisesRegex(ValueError, 'Durability test 2 test age'):
                    service.calculate(recipe(durability_tests=[durability_record(), durability_record(test_age_days=invalid)]))
        for field in ('unit', 'test_method_conditions', 'source'):
            for invalid in (True, 123, [], {}):
                with self.subTest(field=field, value=invalid):
                    with self.assertRaisesRegex(ValueError, 'Durability test 2 .*must be text'):
                        service.calculate(recipe(durability_tests=[durability_record(), durability_record(**{field: invalid})]))
        for invalid in (None, '', '  '):
            with self.subTest(unit=invalid):
                with self.assertRaisesRegex(ValueError, 'Durability test 1 unit is required'):
                    service.calculate(recipe(durability_tests=[durability_record(unit=invalid)]))
            with self.subTest(other_name=invalid):
                with self.assertRaisesRegex(ValueError, 'Durability test 1 property name is required'):
                    service.calculate(recipe(durability_tests=[durability_record(property='other', property_name=invalid)]))

    def test_api_calculation_and_row_specific_422(self):
        baseline = self.client.post('/api/v1/recipes/calculate', json=recipe()).get_json()
        response = self.client.post('/api/v1/recipes/calculate', json=recipe(durability_tests=[durability_record()]))
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result['performance']['durability_tests'][0]['value'], 1.2e-12)
        result['performance']['durability_tests'] = []
        self.assertEqual(result, baseline)
        response = self.client.post('/api/v1/recipes/calculate', json=recipe(durability_tests=[
            durability_record(), durability_record(value=True)]))
        self.assertEqual(response.status_code, 422)
        self.assertIn('Durability test 2 value', response.get_json()['error'])
        self.assertFalse(response.get_json()['ok'])

    def test_text_length_limits_match_the_form(self):
        for field, limit in (('property_name', 200), ('unit', 80),
                             ('test_method_conditions', 4000), ('source', 4000)):
            with self.subTest(field=field):
                row = durability_record(property='other', property_name='Synthetic property')
                row[field] = 'x' * limit
                self.assertEqual(normalize_durability_tests([row])[0][field], 'x' * limit)
                row[field] += 'x'
                with self.assertRaisesRegex(ValueError, f'Durability test 1 .*at most {limit} characters'):
                    normalize_durability_tests([row])

    def test_schema_lists_durability_options_with_unit_hints(self):
        response = self.client.get('/api/v1/recipe-schema')
        self.assertEqual(response.status_code, 200)
        metadata = response.get_json()['durability_properties']
        self.assertEqual(metadata, list(DURABILITY_PROPERTIES))
        self.assertEqual(len(metadata), 5)
        for row in metadata:
            self.assertEqual(set(row), {'value', 'label', 'unit_hint'})

    def test_saved_records_reopen_with_the_same_inputs_and_results(self):
        payload = recipe(durability_tests=[durability_record(), durability_record(
            property='other', property_name='Synthetic change', value=-.5, unit='%')])
        response = self.client.post('/api/v1/recipes', json=payload)
        self.assertEqual(response.status_code, 201)
        saved = response.get_json()
        self.assertEqual(saved['payload'], payload)
        self.assertEqual(saved['result'], service.calculate(payload))
        reopened_app = create_app()
        reopened = reopened_app.test_client().get('/api/v1/recipes/' + saved['id'])
        self.assertEqual(reopened.status_code, 200)
        self.assertEqual(reopened.get_json(), saved)
        self.assertIn(saved['id'], [row['id'] for row in service.list_recipes()])
        # The persisted result is a snapshot, not recalculated during reads.
        with patch.object(service, 'calculate', side_effect=AssertionError('unexpected recalculation')):
            self.assertEqual(service.get_recipe(saved['id']), saved)

    def test_older_saved_recipe_without_durability_fields_remains_readable(self):
        payload = recipe()
        saved = service.create_recipe(payload)
        legacy_result = copy.deepcopy(saved['result'])
        legacy_result['performance'].pop('durability_tests')
        with db.get_connection() as conn:
            conn.execute('UPDATE recipe_records SET result_json=? WHERE id=?',
                         (json.dumps(legacy_result), saved['id']))
        with patch.object(service, 'calculate', side_effect=AssertionError('unexpected migration')):
            response = self.client.get('/api/v1/recipes/' + saved['id'])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()['result'], legacy_result)
            self.assertNotIn('durability_tests', response.get_json()['payload'])
            self.assertIn(saved['id'], [row['id'] for row in service.list_recipes()])


if __name__ == '__main__':
    unittest.main()
