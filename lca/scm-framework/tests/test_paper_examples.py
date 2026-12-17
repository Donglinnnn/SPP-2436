"""Local paper navigation and download tests with disposable snapshots."""
import json
import unittest

from boundary_helpers import current_settings, temporary_database
from src import db
from src.application import create_app
from src.recipes import examples


class PaperExamplesTests(unittest.TestCase):
    def setUp(self):
        context = temporary_database()
        self.addCleanup(context.__exit__, None, None, None)
        self.directory = context.__enter__() / 'paper_examples'
        self.client = create_app().test_client()

    def write(self, name, data):
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding='utf-8')

    def install(self):
        # Deliberately duplicate names so the lookup must use stable IDs.
        with db.get_connection() as conn:
            conn.execute("INSERT INTO pathways (id,product_type,pathway_name,reference_product,flow_chart_json) "
                         "VALUES (9, 'SCM', 'Route', 'Powder', '[]')")
            conn.execute("UPDATE pathways SET lca_settings_json=? WHERE id=9", (json.dumps(current_settings()),))
            conn.execute("INSERT INTO scm_items (id,name,density_kg_m3,snapshot_json,snapshot_hash) "
                         "VALUES ('item','Powder',2400,?,'hash')", (json.dumps({'source_project': {'id': 9}}),))
            for recipe, item in [('original', None), ('alternative', 'item'), ('copy', 'item')]:
                conn.execute("INSERT INTO recipe_records (id,name,payload_json,result_json) VALUES (?, 'Mix', ?, ?)",
                             (recipe, json.dumps({'scm_item_id': item}), json.dumps(current_settings())))
        ref = dict(code='PC', recipe_id='original')
        alt = dict(code='MIX', recipe_id='alternative', scm_case='ROUTE', scm_item_id='item',
                   project_id=9, reported_note='Relative change only.')
        self.write('index.json', dict(schema_version=1, studies=[dict(reference=ref, alternatives=[alt])]))
        self.write('recipes/PC.json', dict(**ref, reference_code='PC'))
        self.write('recipes/MIX.json', dict(**alt, reference_code='PC', recipe_input=dict(scm_item_id='item')))
        self.write('production/ROUTE.json', dict(code='ROUTE', project_id=9, scm_item_id='item'))

    def test_navigation_and_uninstalled_library(self):
        for path in ('/', '/recipes', '/compare'):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(b'href="/examples"', response.data)
            self.assertNotIn(b'Paper examples', response.data)
        old = self.client.get('/examples')
        self.assertEqual(old.status_code, 302)
        self.assertEqual(old.location, '/recipes#savedRecipes')
        self.assertEqual(self.client.get('/api/v1/paper-examples').status_code, 503)
        self.assertIsNone(examples.reported_note('original', 'alternative'))

    def test_examples_are_in_saved_lists_and_same_name_copies_are_unmarked(self):
        self.install()
        with db.get_connection() as conn:
            conn.executemany("INSERT INTO pathways (product_type,pathway_name,reference_product,flow_chart_json,lca_settings_json) "
                             "VALUES ('SCM', 'Route', 'Powder', '[]', ?)", [(json.dumps(current_settings()),)] * 35)
        projects = self.client.get('/api/v1/projects').json
        self.assertEqual([p['id'] for p in projects if p['is_example']], [9])
        self.assertEqual(sum(not p['is_example'] for p in projects), 30)
        mixes = self.client.get('/api/v1/recipes').json['items']
        self.assertEqual({m['id']: m['is_example'] for m in mixes},
                         {'original': True, 'alternative': True, 'copy': False})

    def test_saved_records_are_available_without_example_metadata(self):
        self.install()
        self.write('index.json', {})
        self.assertEqual([p['is_example'] for p in self.client.get('/api/v1/projects').json], [False])
        self.assertEqual([r['is_example'] for r in self.client.get('/api/v1/recipes').json['items']], [False] * 3)

    def test_downloads_only_the_requested_pair(self):
        self.install()
        endpoint = '/api/v1/paper-examples'
        self.assertTrue(self.client.get(endpoint).json['ok'])
        self.assertEqual(set(self.client.get(endpoint + '/PC.json').json), {'schema_version', 'recipe'})
        response = self.client.get(endpoint + '/MIX.json')
        self.assertIn('attachment', response.headers['Content-Disposition'])
        self.assertEqual(response.json['reference']['recipe_id'], 'original')
        self.assertEqual(response.json['recipe']['recipe_id'], 'alternative')
        self.assertEqual(response.json['production']['project_id'], 9)
        self.assertEqual(examples.reported_note('original', 'alternative'), 'Relative change only.')
        self.assertIsNone(examples.reported_note('alternative', 'original'))
        self.assertIsNone(examples.reported_note('original', 'copy'))
        for code in ('copy', 'index', 'ROUTE', 'OTHER', '../index'):
            self.assertEqual(self.client.get(f'{endpoint}/{code}.json').status_code, 404)

    def test_mismatched_download_or_restored_database_is_rejected(self):
        self.install()
        self.write('production/ROUTE.json', dict(code='ROUTE', project_id=10, scm_item_id='item'))
        self.assertEqual(self.client.get('/api/v1/paper-examples/MIX.json').status_code, 503)
        with db.get_connection() as conn:
            conn.execute("DELETE FROM recipe_records WHERE id='alternative'")
        self.assertEqual(self.client.get('/api/v1/paper-examples').status_code, 503)
