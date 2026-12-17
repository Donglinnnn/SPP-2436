"""Install the bundled study inputs and saved results in a new local library."""
from contextlib import closing
from hashlib import sha256

from src import db
from src.contracts import DEFAULT_MATERIAL_TYPE, DEFAULT_REFERENCE_PRODUCT, DEFAULT_SYSTEM_BOUNDARY
from src.repositories.project_repository import create_project_record
from src.services.project_service import validate_project_payload
from . import examples
from .model_contract import require_current_settings
from .service import encoded


def _material(conn, mix):
    doc = examples._read('production', mix['scm_case'])
    inputs = doc['project_input']
    valid, message = validate_project_payload(inputs)
    if not valid:
        raise ValueError(f"{doc['code']}: {message}")
    if (doc['project_id'], doc['scm_item_id']) != (mix['project_id'], mix['scm_item_id']):
        raise ValueError(f"Incorrect SCM link for {doc['code']}")
    project_id = create_project_record(
        conn, inputs, preset_id=doc['project_id'],
        default_material_type=DEFAULT_MATERIAL_TYPE,
        default_reference_product=DEFAULT_REFERENCE_PRODUCT,
        default_system_boundary=DEFAULT_SYSTEM_BOUNDARY,
    )
    project = conn.execute('SELECT id, pathway_name AS name, created_at FROM pathways WHERE id=?',
                           (project_id,)).fetchone()
    # Keep the study result and its scope. No background factor cache or LCIA
    # worker is needed to read the snapshot or compare it with its control.
    name = doc['material_snapshot']['name']
    snapshot = examples.material_snapshot(doc, project)
    raw = encoded(snapshot)
    digest = sha256(raw.encode()).hexdigest()
    conn.execute(
        'INSERT INTO scm_items (id,name,density_kg_m3,snapshot_json,snapshot_hash) VALUES (?,?,?,?,?)',
        (doc['scm_item_id'], name, doc['density_kg_m3'], raw, digest))
    return snapshot, dict(item_id=doc['scm_item_id'], name=name, snapshot_hash=digest)


def _mix(conn, mix, reference):
    doc = examples._read('recipes', mix['code'])
    inputs, result = doc['recipe_input'], doc['result']
    require_current_settings(result, label=doc['code'])
    if (doc['recipe_id'] != mix['recipe_id'] or doc['reference_code'] != reference
            or doc['scm_case'] != mix.get('scm_case')
            or inputs.get('scm_item_id') != mix.get('scm_item_id')):
        raise ValueError(f"Incorrect mix link for {doc['code']}")
    result['method'] = doc['method']
    if doc['scm_case']:
        scm, source = _material(conn, mix)
        if (scm['method'] != result['method']
                or scm['background_fingerprint'] != result['background_fingerprint']):
            raise ValueError(f"Inconsistent study background for {doc['code']}")
        for key in ('boundary_record', 'carbon_accounting', 'carbon_accounting_version',
                    'co2_source', 'co2_source_label'):
            result['scm_' + key] = scm[key]
        ingredient, = [r for r in result['ingredients'] if r['ingredient'] == 'scm']
        ingredient['source'] = source
    conn.execute('INSERT INTO recipe_records (id,name,payload_json,result_json) VALUES (?,?,?,?)',
                 (doc['recipe_id'], inputs['name'], encoded(inputs), encoded(result)))


def install_if_empty():
    """Seed once, without merging into a user's existing or previously used library."""
    if examples._directory() != examples.WEB_EXAMPLES or not examples.WEB_EXAMPLES.is_dir():
        return
    with closing(db.get_connection()) as conn, conn:
        # Serialize first starts. A failed import rolls back the entire set.
        conn.execute('BEGIN IMMEDIATE')
        if any(conn.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone()
               for table in ('sqlite_sequence', 'pathways', 'scm_items', 'recipe_records')):
            return
        for study in examples._index()['studies']:
            reference = study['reference']
            for mix in (reference, *study['alternatives']):
                _mix(conn, mix, reference['code'])
