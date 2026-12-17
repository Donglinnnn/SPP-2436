"""Offline recipe examples retain composition and study totals across all public views."""
import json
import unittest
from unittest.mock import patch

from boundary_helpers import temporary_database
from src import db
from src.application import create_app
from src.recipes import background, examples
from src.recipes.install_examples import install_if_empty


class RecipeExampleBreakdownTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temporary_database())
        self.enterContext(patch.object(background, 'PROJECT', None))
        install_if_empty()
        self.client = create_app().test_client()
        self.studies = self.get('paper-examples')['studies']

    def get(self, path):
        response = self.client.get('/api/v1/' + path)
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def check_composition(self, result, amounts):
        self.assertNotIn('mixing_gwp_kg_co2e_m3', result)
        prep = result['preparation']
        self.assertTrue(prep['included'])
        self.assertEqual(prep['mode'], 'mixing')
        self.assertFalse({'gwp_kg_co2e_m3', 'factor', 'exchanges'} & prep.keys())
        self.assertFalse(result['scm_transport']['included'])
        self.assertEqual(result['scm_transport']['gwp_kg_co2e_m3'], 0)
        self.assertEqual(result['scm_transport']['gwp_kg_co2e_batch'], 0)
        self.assertCountEqual([row['ingredient'] for row in result['ingredients']], amounts)
        for row in result['ingredients']:
            self.assertAlmostEqual(row['mass_kg_m3'], amounts[row['ingredient']])
            self.assertFalse({'gwp_kg_co2e_m3', 'factor_kg_co2e_kg', 'factor'} & row.keys())

    def check_result(self, result, mix, amounts):
        self.check_composition(result, amounts)
        self.assertEqual(result['gwp_kg_co2e_m3'], mix['gwp'])
        self.assertEqual(result['gwp_kg_co2e_batch'], mix['gwp'] * result['batch_volume_m3'])
        self.assertEqual(result['performance']['index_kg_co2e_m3_mpa'], mix['index'])
        for test in result['performance']['tests']:
            if test['property'] == 'compressive_strength' and test['test_age_days'] == 28:
                self.assertEqual(test['index_kg_co2e_m3_mpa'], mix['index'])

    def test_composition_in_files_snapshots_and_downloads(self):
        folder = examples.WEB_EXAMPLES / 'recipes'
        mixes = [m for s in self.studies for m in [s['reference'], *s['alternatives']]]
        self.assertEqual(len(mixes), 13)
        self.assertCountEqual([p.stem for p in folder.glob('*.json')], [m['code'] for m in mixes])
        for mix in mixes:
            with self.subTest(code=mix['code']):
                code = mix['code']
                raw = json.loads((folder / f'{code}.json').read_text('utf-8'))
                inputs = raw['recipe_input']
                volume = raw['result']['batch_volume_m3'] if inputs['basis'] == 'batch' else 1
                amounts = {k: v / volume for k, v in inputs['amounts'].items() if v}
                download = self.get(f'paper-examples/{code}.json')
                saved = self.get('recipes/' + mix['recipe_id'])
                self.check_composition(raw['result'], amounts)
                self.assertNotIn('gwp_kg_co2e_m3', raw['result'])
                self.assertNotIn('gwp_kg_co2e_batch', raw['result'])
                self.assertNotIn('comparison', raw)
                self.assertEqual(raw['figure_5']['gwp_kg_co2e_m3'], mix['gwp'])
                self.assertEqual(raw['figure_5']['index_kg_co2e_m3_mpa'], mix['index'])
                for doc in (download['recipe'], saved):
                    self.check_result(doc['result'], mix, amounts)
                if 'reference' in download:
                    ref = download['reference']
                    original = json.loads((folder / (raw['reference_code'] + '.json')).read_text('utf-8'))
                    self.assertEqual(ref['result'], examples.recipe_summary(original['result'], original['figure_5']))
                    self.assertNotIn('local_gwp_kg_co2e_per_kg', download['production'])
                    self.assertEqual(download['production']['figure_4_gwp_kg_co2e_per_kg'], mix['production_gwp'])
                    material = self.get('scm-items/' + mix['scm_item_id'])
                    scm, = [r for r in saved['result']['ingredients'] if r['ingredient'] == 'scm']
                    self.assertEqual(scm['source']['snapshot_hash'], material['snapshot_hash'])

    def test_paper_scm_needs_local_characterization_only_for_recalculation(self):
        mix = self.studies[2]['alternatives'][0]
        with patch('src.recipes.calculation.characterize_scm',
                   side_effect=background.BackgroundUnavailable('Local calculation required')) as local:
            before = self.get('recipes/' + mix['recipe_id'])
            item = self.get('scm-items/' + mix['scm_item_id'])
            self.assertEqual(item['gwp_kg_co2e_kg'], mix['production_gwp'])
            local.assert_not_called()
            response = self.client.post('/api/v1/recipes/calculate', json=before['payload'])
            self.assertEqual(response.status_code, 503)
            local.assert_called_once_with(item['snapshot']['pathway'])
            self.assertEqual(self.get('recipes/' + mix['recipe_id']), before)

    def test_compare_uses_saved_totals_without_provider_scores(self):
        count = 0
        with patch.object(background, 'factors', side_effect=AssertionError('Unexpected LCIA')):
            for study in self.studies:
                ref = study['reference']
                for mix in study['alternatives']:
                    count += 1
                    with self.subTest(code=mix['code']):
                        response = self.client.post('/api/v1/recipes/compare', json=dict(
                            reference_id=ref['recipe_id'], alternative_id=mix['recipe_id']))
                        self.assertEqual(response.status_code, 200)
                        rows = {r['key']: r for r in response.json['rows']}
                        for key, field in [('gwp', 'gwp'), ('strength_index', 'index')]:
                            self.assertIsNone(rows[key]['reason'])
                            self.assertEqual(rows[key]['reference'], ref[field])
                            self.assertEqual(rows[key]['alternative'], mix[field])
        self.assertEqual(count, 8)

    def test_older_study_and_personal_copy_with_the_same_name(self):
        mix = self.studies[0]['alternatives'][0]
        original = self.get('recipes/' + mix['recipe_id'])
        old = original['result']
        old['gwp_kg_co2e_m3'] += 1
        old['performance']['index_kg_co2e_m3_mpa'] += 1
        for row in old['ingredients']:
            row.update(factor_kg_co2e_kg=2, gwp_kg_co2e_m3=2 * row['mass_kg_m3'])
        old['preparation'].update(gwp_kg_co2e_m3=3, exchanges=[{'factor': 4}])
        old['mixing_gwp_kg_co2e_m3'] = 3
        raw = json.dumps(old)
        with db.get_connection() as conn:
            conn.execute('UPDATE recipe_records SET result_json=? WHERE id=?', (raw, original['id']))
            conn.execute("INSERT INTO recipe_records (id,name,payload_json,result_json) VALUES ('copy',?,?,?)",
                         (original['name'], json.dumps(original['payload']), raw))
        summary = self.get('recipes/' + original['id'])['result']
        self.check_result(summary, mix, {r['ingredient']: r['mass_kg_m3'] for r in old['ingredients']})
        self.assertEqual(self.get('recipes/copy')['result'], old)
        with db.get_connection() as conn:
            persisted = conn.execute('SELECT result_json FROM recipe_records WHERE id=?',
                                     (original['id'],)).fetchone()[0]
        self.assertEqual(persisted, raw)
