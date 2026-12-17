"""Use the distributable presets with temporary databases and no Brightway project."""
import json
import unittest
from unittest.mock import patch

from boundary_helpers import grinding_request, temporary_database
from src import db
from src.application import create_app
from src.recipes import background, examples
from src.recipes.install_examples import install_if_empty


class WebExampleTests(unittest.TestCase):
    def setUp(self):
        context = temporary_database()
        self.addCleanup(context.__exit__, None, None, None)
        context.__enter__()
        offline = patch.object(background, 'PROJECT', None)
        self.addCleanup(offline.stop)
        offline.start()
        self.client = create_app().test_client()

    def get(self, endpoint):
        r = self.client.get('/api/v1/' + endpoint)
        self.assertEqual(r.status_code, 200, r.data[:200])
        return r.get_json()

    def test_examples_are_complete_and_restarts_keep_personal_work(self):
        install_if_empty()
        projects = self.get('projects')
        mixes = self.get('recipes')['items']
        self.assertEqual((len(projects), len(mixes), len(self.get('scm-items')['items'])), (8, 13, 8))
        self.assertTrue(all(x['is_example'] for x in projects + mixes))
        created = self.client.post('/api/v1/projects', json=grinding_request())
        self.assertEqual(created.status_code, 201)
        old_contents = db.DB_PATH.read_bytes()
        db.init_db()
        install_if_empty()
        self.assertEqual(db.DB_PATH.read_bytes(), old_contents)
        self.assertEqual([p['id'] for p in self.get('projects') if not p['is_example']], [created.json['id']])

    def test_existing_library_skips_examples(self):
        self.assertEqual(self.client.post('/api/v1/projects', json=grinding_request()).status_code, 201)
        original = db.DB_PATH.read_bytes()
        install_if_empty()
        self.assertEqual(original, db.DB_PATH.read_bytes())
        self.assertEqual(len(self.get('projects')), 1)
        self.assertEqual(self.get('recipes')['items'], [])

    def test_invalid_last_pair_rolls_back_whole_install(self):
        index = examples._index()
        index['studies'][-1]['alternatives'][-1]['scm_item_id'] = 'mismatched-id'
        with patch.object(examples, '_index', return_value=index), self.assertRaises(ValueError):
            install_if_empty()
        self.assertEqual(self.get('projects'), [])
        self.assertEqual(self.get('recipes')['items'], [])
        self.assertEqual(self.get('scm-items')['items'], [])
        install_if_empty()
        self.assertEqual(len(self.get('projects')), 8)

    def test_foreground_and_saved_comparisons_without_background(self):
        install_if_empty()
        for endpoint in ('lca-schema', 'recipe-schema'):
            self.assertFalse(self.get(endpoint)['background_available'])
        studies = self.get('paper-examples')['studies']
        self.assertEqual(len(studies), 5)
        for study in studies:
            for mix in study['alternatives']:
                with self.subTest(case=mix['code']):
                    pair = self.get('paper-examples/' + mix['code'] + '.json')
                    prod = pair['production']
                    paper = examples.WEB_EXAMPLES.parent / 'paper_cases' / (prod['code'] + '.json')
                    expected = json.loads(paper.read_text('utf-8'))['expected']
                    self.assertEqual(prod['foreground_per_kg_dry_product'], expected['foreground'])
                    self.assertEqual(prod['figure_4_gwp_kg_co2e_per_kg'], expected['gwp_kg_co2e_per_kg'])
                    result = self.client.post('/api/v1/calculate', json=prod['project_input']).json
                    self.assertTrue(result['ok'])
                    self.assertNotIn('lca', result)
                    self.assertEqual(result['records']['C']['lcia_status'], 'not_calculated')
                    totals = result['summary']['allocated_totals']
                    for flow, entry in expected['foreground']['allocated_totals'].items():
                        if flow == 'heat_MJ':
                            amount = totals['heat_kwh'] * 3.6
                        elif flow == 'wastewater_treatment_m3':
                            amount = totals['wastewater_treatment_kg'] / 1000
                        else:
                            amount = totals[flow]
                        self.assertAlmostEqual(amount, entry['value'], delta=max(abs(amount)*1e-10, 1e-18))
                    comparison = self.client.post('/api/v1/recipes/compare', json=dict(
                        reference_id=study['reference']['recipe_id'], alternative_id=mix['recipe_id']))
                    self.assertEqual(comparison.status_code, 200)
                    rows = comparison.json['rows']
                    self.assertEqual([r['key'] for r in rows], [r['key'] for r in pair['recipe']['comparison']])
                    for row, check in zip(rows, pair['recipe']['comparison']):
                        self.assertIsNone(row['reason'])
                        self.assertAlmostEqual(row['change_percent'], check['change_percent'])
        self.assertEqual(self.client.post('/api/v1/lca/calculate', json=prod['project_input']).status_code, 503)
        self.assertEqual(self.client.post('/api/v1/recipes/calculate', json=pair['recipe']['recipe_input']).status_code, 503)
