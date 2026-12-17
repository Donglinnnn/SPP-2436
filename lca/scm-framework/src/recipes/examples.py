"""Read the installed paper cases without recalculating their inventories."""
from contextlib import closing
import json
import re
import sqlite3

from src import db
from src.config import ROOT_DIR
from .comparison import compare_recipes
from .performance import indexed_tests


WEB_EXAMPLES = ROOT_DIR / 'examples' / 'web_examples'


def _directory():
    # Preserve the package that belongs to a pre-existing local installation.
    local = db.DATA_DIR / 'paper_examples'
    return local if local.exists() else WEB_EXAMPLES


class ExamplesUnavailable(Exception):
    """The local case package is missing or belongs to another database."""


def recipe_summary(result, figure=None):
    """Derive study totals and strength indices from the Figure 5 result."""
    summary = dict(result)
    if figure:
        gwp = figure['gwp_kg_co2e_m3']
        performance = dict(summary['performance'])
        if (performance['strength_mpa'] != figure['strength_28d_mpa']
                or gwp / performance['strength_mpa'] != figure['index_kg_co2e_m3_mpa']):
            raise ValueError('The Figure 5 result and the 28-day strength do not agree.')
        performance['index_kg_co2e_m3_mpa'] = figure['index_kg_co2e_m3_mpa']
        if 'tests' in performance:
            performance['tests'] = indexed_tests(performance['tests'], gwp)
        summary.update(gwp_kg_co2e_m3=gwp, gwp_kg_co2e_batch=gwp * summary['batch_volume_m3'],
                       performance=performance)
    summary.pop('mixing_gwp_kg_co2e_m3', None)
    if 'ingredients' in result:
        rows = []
        for ingredient in result['ingredients']:
            row = {key: ingredient[key] for key in ('ingredient', 'mass_kg', 'mass_kg_m3') if key in ingredient}
            if row.get('ingredient') == 'scm' and ingredient.get('source'):
                source = ingredient['source']
                row['source'] = {key: source[key] for key in ('item_id', 'name', 'snapshot_hash') if key in source}
            rows.append(row)
        summary['ingredients'] = rows
    prep = result.get('preparation')
    if isinstance(prep, dict):
        summary['preparation'] = {key: prep[key] for key in ('included', 'mode') if key in prep}
    return summary


def _read(group, code):
    if not isinstance(code, str) or not re.fullmatch(r'[A-Z0-9-]+', code):
        raise ExamplesUnavailable
    folder = _directory()
    data = json.loads((folder / group / (code + '.json')).read_text('utf-8'))
    if data['code'] != code:
        raise ExamplesUnavailable
    # Original installations may have a separate, older set of study files.
    # Serve the current record only when it represents the same immutable example.
    current = WEB_EXAMPLES / group / (code + '.json')
    if folder != WEB_EXAMPLES and current.is_file():
        published = json.loads(current.read_text('utf-8'))
        keys = ('recipe_id', 'scm_case') if group == 'recipes' else ('project_id', 'scm_item_id')
        if published['code'] == code and all(data.get(k) == published[k] for k in keys):
            data = published
    if group == 'recipes' and isinstance(data.get('result'), dict):
        data['result'] = recipe_summary(data['result'], data.get('figure_5'))
    if group == 'production' and code == 'BOFS-DRY':
        # Older local packages embedded both transport quantities in this source note.
        freight = data.get('sources', {}).get('COMMON_FREIGHT', {})
        if 'tonne-km per kg supplied CO2' in freight.get('note', ''):
            freight['note'] = ('Road and rail freight per kg supplied CO2 are read from the local '
                               'RER liquid CO2 market and counted once.')
    return data


def _check_links(conn, mix):
    row = conn.execute('SELECT payload_json FROM recipe_records WHERE id=?', (mix['recipe_id'],)).fetchone()
    if not row or json.loads(row[0]).get('scm_item_id') != mix.get('scm_item_id'):
        raise ExamplesUnavailable
    if 'scm_case' in mix:
        row = conn.execute('SELECT snapshot_json FROM scm_items WHERE id=?', (mix['scm_item_id'],)).fetchone()
        if not row or json.loads(row[0])['source_project']['id'] != mix['project_id']:
            raise ExamplesUnavailable
        if not conn.execute('SELECT 1 FROM pathways WHERE id=?', (mix['project_id'],)).fetchone():
            raise ExamplesUnavailable


def _index():
    index = json.loads((_directory() / 'index.json').read_text('utf-8'))
    if index['schema_version'] != 1 or not index['studies']:
        raise ExamplesUnavailable
    return index


def saved_entries(conn, field, *, candidate=None):
    """Mark installed originals only, even when users save copies with the same name."""
    entries = {}
    try:
        for study in _index()['studies']:
            for mix in [study['reference'], *study['alternatives']]:
                if field not in mix or (candidate is not None and mix[field] != candidate):
                    continue
                try:
                    # Check the snapshot link before trusting a project number
                    # that might have been reused in another local database.
                    _check_links(conn, mix)
                except ExamplesUnavailable:
                    continue
                entries[mix[field]] = mix
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, ExamplesUnavailable):
        # A missing or incompatible optional package must not hide users' work.
        return {}
    return entries


def saved_ids(conn, field, *, candidate=None):
    return set(saved_entries(conn, field, candidate=candidate))


def paper_result(mix):
    """Read the publication value only for a verified study ID."""
    doc = _read('recipes', mix['code'])
    if doc['recipe_id'] != mix['recipe_id']:
        raise ExamplesUnavailable
    return doc.get('figure_5')


def material_snapshot(doc, project):
    """Use Figure 4 for inspection. Local calculations use the project inputs."""
    snapshot = dict(doc['material_snapshot'])
    snapshot.pop('name')
    snapshot.update(pathway=doc['project_input'], source_project=dict(project), method=doc['method'],
                    gwp_kg_co2e_kg=doc['figure_4_gwp_kg_co2e_per_kg'], gwp_basis='figure_4',
                    boundary_record=doc['boundary'],
                    carbon_accounting=doc['project_input']['lca_settings']['carbon_accounting'])
    return snapshot


def _comparison(control, recipe):
    def record(doc):
        return dict(id=doc['recipe_id'], payload=doc['recipe_input'],
                    result=dict(doc['result'], method=doc['method']))
    rows = compare_recipes(record(control), record(recipe))['rows']
    keys = ('key', 'unit', 'reference', 'alternative', 'delta', 'change_percent')
    return [{key: row[key] for key in keys} for row in rows]


def reported_note(reference_id, alternative_id):
    """Keep literature-only observations separate from calculated differences."""
    try:
        for study in _index()['studies']:
            if study['reference']['recipe_id'] == reference_id:
                for mix in study['alternatives']:
                    if mix['recipe_id'] == alternative_id:
                        return mix.get('reported_note')
    except (OSError, ValueError, TypeError, KeyError, ExamplesUnavailable):
        # Ordinary saved mixes can be compared without the optional example files.
        return None


def library(code=None):
    """Resolve immutable IDs only. User copies can have identical display names."""
    try:
        index = _index()
        with closing(db.get_connection()) as conn:
            for study in index['studies']:
                ref = study['reference']
                for mix in [ref, *study['alternatives']]:
                    if code is None:
                        _check_links(conn, mix)
                        figure = paper_result(mix)
                        if figure:
                            mix.update(gwp=figure['gwp_kg_co2e_m3'], index=figure['index_kg_co2e_m3_mpa'])
                            if mix.get('scm_case'):
                                prod = _read('production', mix['scm_case'])
                                mix['production_gwp'] = prod['figure_4_gwp_kg_co2e_per_kg']
                    elif mix['code'] == code:
                        _check_links(conn, mix)
                        recipe = _read('recipes', code)
                        if recipe['recipe_id'] != mix['recipe_id'] or recipe['reference_code'] != ref['code']:
                            raise ExamplesUnavailable
                        document = dict(schema_version=1, recipe=recipe)
                        if mix is not ref:
                            _check_links(conn, ref)
                            control = _read('recipes', ref['code'])
                            production = _read('production', mix['scm_case'])
                            if (control['recipe_id'] != ref['recipe_id']
                                    or production['project_id'] != mix['project_id']
                                    or production['scm_item_id'] != mix['scm_item_id']
                                    or recipe['recipe_input']['scm_item_id'] != mix['scm_item_id']):
                                raise ExamplesUnavailable
                            if control.get('figure_5') and recipe.get('figure_5'):
                                recipe['comparison'] = _comparison(control, recipe)
                            document.update(reference=control, production=production)
                        return document
        return index if code is None else None
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        raise ExamplesUnavailable from exc
