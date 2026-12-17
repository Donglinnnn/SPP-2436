"""Append-only material and recipe snapshots; existing projects are never mutated."""
import hashlib
import json
from uuid import uuid4

from src.db import get_connection
from src.calculation.process_settings.carbonation import INPUT_DEFAULTS_VERSION
from src.repositories.project_repository import get_project
from . import examples
from .calculation import calculate_recipe, characterize_scm, number, scm_foreground, require_snapshot_boundary
from .comparison import compare_recipes
from .electricity_scenarios import ENERGY_SCENARIO_VERSION
from .model_contract import IncompatibleModelError, require_current_settings


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def name_from(payload):
    name = payload.get('name', '')
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise ValueError('A name of 1–200 characters is required')
    return name.strip()


def material(row, detail=True, *, study=None):
    if row is None:
        return None
    item = dict(row)
    snapshot = json.loads(item.pop('snapshot_json'))
    if study and snapshot.get('gwp_basis') != 'figure_4':
        # Show the paper result on older installations without migrating the database.
        doc = examples._read('production', study['scm_case'])
        if (doc.get('scm_item_id') == item['id'] and doc.get('project_id') == study['project_id']
                and 'figure_4_gwp_kg_co2e_per_kg' in doc):
            snapshot = examples.material_snapshot(doc, snapshot['source_project'])
            item['snapshot_hash'] = hashlib.sha256(encoded(snapshot).encode()).hexdigest()
    settings = require_current_settings(
        (snapshot.get('pathway') or {}).get('lca_settings'), label=f'Saved SCM material {item["id"]}')
    transport = snapshot.get('transport', [])
    if ((snapshot.get('electricity_source') or {}).get('unit') != 'kilowatt hour'
            or (snapshot.get('heat_source') or {}).get('unit') != 'megajoule'
            or not isinstance(transport, list)
            or any(not isinstance(leg, dict) or leg.get('key') != 'waste_to_process'
                   for leg in transport)):
        raise IncompatibleModelError(f'Incompatible saved scm material {item["id"]}: current paired-energy LCIA resolution is required.')
    item['gwp_kg_co2e_kg'] = snapshot['gwp_kg_co2e_kg']
    item['method'] = snapshot['method']
    item['background_fingerprint'] = snapshot.get('background_fingerprint')
    item['boundary'] = snapshot['boundary']
    # Personal snapshots retain their original boundary and hash.
    item['boundary_record'] = snapshot.get('boundary_record')
    # Read the ledger that belongs to this immutable score, including in history
    # lists. Missing historical metadata stays missing; never apply today's
    # selected accounting mode to an already characterized material.
    item['carbon_accounting'] = snapshot.get('carbon_accounting')
    item['carbon_accounting_version'] = snapshot.get('carbon_accounting_version')
    item['co2_source'] = snapshot.get('co2_source')
    item['co2_source_label'] = snapshot.get('co2_source_label')
    issues = []
    try:
        require_snapshot_boundary(snapshot)
    except ValueError as exc:
        issues.append(str(exc))
    item['ready_for_recipe'] = not issues
    item['issues'] = issues
    item['source_project'] = snapshot.get('source_project')
    item['transport'] = snapshot.get('transport', [])
    item['electricity_source'] = snapshot.get('electricity_source')
    item['heat_source'] = snapshot.get('heat_source')
    item['recipe_transport'] = snapshot.get('pathway',{}).get('lca_settings',{}).get('recipe_transport')
    item['energy_scenario_version'] = settings['energy_scenario_version']
    item['input_defaults_version'] = settings['input_defaults_version']
    if detail:
        item['snapshot'] = snapshot
    return item


def get_material(item_id):
    if not isinstance(item_id, str):
        return None
    with get_connection() as conn:
        study = examples.saved_entries(conn, 'scm_item_id', candidate=item_id).get(item_id)
        return material(conn.execute('SELECT * FROM scm_items WHERE id=?', (item_id,)).fetchone(), study=study)


def list_materials():
    with get_connection() as conn:
        items = []
        studies = examples.saved_entries(conn, 'scm_item_id')
        for row in conn.execute('SELECT * FROM scm_items ORDER BY created_at DESC,rowid DESC'):
            try:
                items.append(material(row, False, study=studies.get(row['id'])))
            except IncompatibleModelError:
                continue
        return items


def create_material(payload, *, source_project=None):
    if 'co2_supply_factor' in payload:
        raise ValueError('External CO2 supply must use C0, C1 or C2; a supplied factor is unsupported.')
    name = name_from(payload)
    density = number(payload.get('density_kg_m3'), 'SCM particle density', positive=True)
    # Ignore any client-provided factor/results. Recompute the normalized route.
    snapshot = characterize_scm(payload.get('pathway'))
    if source_project is not None:
        snapshot['source_project'] = source_project
    raw = encoded(snapshot)
    digest = hashlib.sha256(raw.encode()).hexdigest()
    item_id = str(uuid4())
    with get_connection() as conn:
        conn.execute('INSERT INTO scm_items (id,name,density_kg_m3,snapshot_json,snapshot_hash) VALUES (?,?,?,?,?)',
                     (item_id, name, density, raw, digest))
    return get_material(item_id)


def project_input(conn, project_id):
    pathway, material_input, processes = get_project(conn, project_id)
    if pathway is None or pathway['product_type'] != 'SCM':
        raise ValueError('Saved SCM project not found')
    return dict(**pathway, project_id=project_id, material=material_input,
                processes=[p for p in processes if p.get('is_active', True)])


def scm_history():
    """Current material snapshots and saved input routes, with readiness checks."""
    projects = []
    with get_connection() as conn:
        ids = [row['id'] for row in conn.execute("SELECT id FROM pathways WHERE product_type='SCM' ORDER BY id DESC")]
        for project_id in ids:
            try:
                pathway = project_input(conn, project_id)
            except IncompatibleModelError:
                continue
            issues = []
            try:
                scm_foreground(pathway)
            except (ValueError, OverflowError) as exc:
                issues.append(str(exc))
            projects.append(dict(id=project_id, name=pathway['pathway_name'],
                material_name=(pathway['material'] or {}).get('material_name', ''),
                created_at=pathway['created_at'], process_names=[p['process_name'] for p in pathway['processes']],
                lca_settings=pathway.get('lca_settings', {}),
                energy_scenario_version=pathway['energy_scenario_version'],
                input_defaults_version=pathway['input_defaults_version'],
                ready_to_package=not issues, issues=issues))
    return dict(materials=list_materials(), projects=projects)


def create_material_from_project(project_id, payload):
    if 'co2_supply_factor' in payload:
        raise ValueError('External CO2 supply must use C0, C1 or C2; a supplied factor is unsupported.')
    with get_connection() as conn:
        pathway = project_input(conn, project_id)
    # The server reads the saved inputs; client pathway/factor fields are ignored.
    return create_material(dict(name=payload.get('name') or pathway['pathway_name'],
        density_kg_m3=payload.get('density_kg_m3'),
        pathway=pathway), source_project=dict(id=project_id, name=pathway['pathway_name'], created_at=pathway['created_at']))


def calculate(payload):
    result = calculate_recipe(payload, get_material)
    result['energy_scenario_version'] = ENERGY_SCENARIO_VERSION
    result['input_defaults_version'] = INPUT_DEFAULTS_VERSION
    return result


def create_recipe(payload):
    name = name_from(payload)
    result = calculate(payload)
    recipe_id = str(uuid4())
    with get_connection() as conn:
        conn.execute('INSERT INTO recipe_records (id,name,payload_json,result_json) VALUES (?,?,?,?)',
                     (recipe_id, name, encoded(payload), encoded(result)))
    return get_recipe(recipe_id)


def get_recipe(recipe_id):
    with get_connection() as conn:
        row = conn.execute('SELECT * FROM recipe_records WHERE id=?', (recipe_id,)).fetchone()
        if row is None:
            return None
        study = examples.saved_entries(conn, 'recipe_id', candidate=recipe_id).get(recipe_id)
    result = dict(row)
    result['payload'] = json.loads(result.pop('payload_json'))
    result['result'] = json.loads(result.pop('result_json'))
    # Older installs can contain full component scores. Preserve the stored
    # snapshots and limit the summary view to the original study IDs.
    if study:
        result['result'] = examples.recipe_summary(result['result'], examples.paper_result(study))
        # A legacy study can point to the former full-precision SCM snapshot.
        # Link its read-only view to the same Figure 4 record the user opens.
        if study.get('scm_item_id'):
            scm = get_material(study['scm_item_id'])
            for ingredient in result['result'].get('ingredients', []):
                if ingredient.get('ingredient') == 'scm' and scm:
                    ingredient['source'] = dict(item_id=scm['id'], name=scm['name'],
                                                snapshot_hash=scm['snapshot_hash'])
    versions = require_current_settings(result['result'], label=f'Saved recipe {recipe_id}')
    result['energy_scenario_version'] = versions['energy_scenario_version']
    result['input_defaults_version'] = versions['input_defaults_version']
    result['scm_carbon_accounting'] = result['result'].get('scm_carbon_accounting')
    result['scm_carbon_accounting_version'] = result['result'].get('scm_carbon_accounting_version')
    result['scm_co2_source'] = result['result'].get('scm_co2_source')
    return result


def list_recipes():
    with get_connection() as conn:
        studies = examples.saved_entries(conn, 'recipe_id')
        rows = conn.execute('SELECT id,name,created_at,result_json FROM recipe_records ORDER BY created_at DESC,rowid DESC')
        items = []
        for row in rows:
            item = dict(row)
            result = json.loads(item.pop('result_json'))
            try:
                versions = require_current_settings(result, label=f'Saved recipe {item["id"]}')
            except IncompatibleModelError:
                continue
            item['energy_scenario_version'] = versions['energy_scenario_version']
            item['input_defaults_version'] = versions['input_defaults_version']
            item['scm_carbon_accounting'] = result.get('scm_carbon_accounting')
            item['scm_carbon_accounting_version'] = result.get('scm_carbon_accounting_version')
            item['scm_co2_source'] = result.get('scm_co2_source')
            item['specimen_class'] = result.get('specimen_class')
            study = studies.get(item['id'])
            item['is_example'] = study is not None
            figure = examples.paper_result(study) if study else None
            item['gwp_kg_co2e_m3'] = (figure or result).get('gwp_kg_co2e_m3')
            performance = result.get('performance') or {}
            item['test_count'] = (len(performance['tests']) if 'tests' in performance else
                                  len(performance.get('durability_tests') or []) +
                                  int(performance.get('strength_mpa') is not None))
            items.append(item)
        return items


def _comparison_summary(record):
    """Keep enough context to identify a mix without copying raw provider factors."""
    result = record['result']
    ingredients = [
        dict(ingredient=row.get('ingredient'), name=(row.get('source') or {}).get('name'),
             mass_kg_m3=row.get('mass_kg_m3'))
        for row in result.get('ingredients', [])
    ]
    fields = ('specimen_class', 'water_binder_ratio', 'binder_kg_m3', 'scm_replacement_fraction',
              'scm_boundary_record', 'scm_carbon_accounting', 'scm_co2_source', 'method',
              'background_fingerprint', 'input_defaults_version', 'energy_scenario_version')
    transport = result.get('scm_transport') or {}
    return dict(id=record['id'], name=record['name'], created_at=record['created_at'],
                ingredients=ingredients, mixing=(result.get('preparation') or {}).get('mode'),
                scm_delivery={k: transport.get(k) for k in ('included', 'distance_km')},
                **{k: result.get(k) for k in fields})


def compare_saved_recipes(reference_id, alternative_id):
    """Only compare immutable, version-compatible snapshots. Never re-run LCIA."""
    if any(not isinstance(key, str) or not key.strip() for key in (reference_id, alternative_id)):
        raise ValueError('Select two saved mixes.')
    if reference_id == alternative_id:
        raise ValueError('Choose two different saved mixes.')
    reference, alternative = get_recipe(reference_id), get_recipe(alternative_id)
    if not reference or not alternative:
        return None
    return dict(compare_recipes(reference, alternative),
                reference=_comparison_summary(reference), alternative=_comparison_summary(alternative))
