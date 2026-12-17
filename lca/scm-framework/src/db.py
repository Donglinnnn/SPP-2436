import json
import sqlite3

from .config import DATA_DIR, DB_PATH


def get_connection() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with get_connection() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(pathways)")}
        if columns and "functional_unit_kg" not in columns:
            # Keep the pre-preview database recoverable before this additive migration.
            backup_path = DB_PATH.with_name("scm_projects.before-ui-v2.sqlite3")
            if not backup_path.exists():
                with sqlite3.connect(backup_path) as backup:
                    conn.backup(backup)
            conn.execute("ALTER TABLE pathways ADD COLUMN functional_unit_kg REAL NOT NULL DEFAULT 1")
        if columns and 'lca_settings_json' not in columns:
            # Additive migration; original project inputs and material snapshots stay intact.
            backup_path = DB_PATH.with_name('scm_projects.before-lca-v2.sqlite3')
            conn.commit()
            if not backup_path.exists():
                with sqlite3.connect(backup_path) as backup:
                    conn.backup(backup)
            conn.execute("ALTER TABLE pathways ADD COLUMN lca_settings_json TEXT NOT NULL DEFAULT '{}'")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS pathways (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_type TEXT NOT NULL,
                pathway_name TEXT NOT NULL,
                reference_product TEXT NOT NULL,
                system_boundary TEXT NOT NULL DEFAULT '',
                location TEXT,
                flow_chart_json TEXT NOT NULL,
                functional_unit_kg REAL NOT NULL DEFAULT 1,
                lca_settings_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS materials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pathway_id INTEGER NOT NULL,
                material_type TEXT NOT NULL,
                material_name TEXT NOT NULL,
                feedstock_burden_rule TEXT,
                entry_state TEXT NOT NULL DEFAULT '',
                pre_entry_processing TEXT NOT NULL DEFAULT '',
                boundary_source TEXT NOT NULL DEFAULT '',
                material_form TEXT NOT NULL DEFAULT '',
                particle_size TEXT NOT NULL DEFAULT '',
                moisture_condition TEXT NOT NULL DEFAULT '',
                characterizations_json TEXT NOT NULL DEFAULT '[]',
                note TEXT,
                FOREIGN KEY (pathway_id) REFERENCES pathways(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS process_instances (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pathway_id INTEGER NOT NULL,
                process_name TEXT NOT NULL,
                process_order INTEGER NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (pathway_id) REFERENCES pathways(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS parameter_values (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                process_instance_id INTEGER NOT NULL,
                parameter_code TEXT NOT NULL,
                parameter_label TEXT,
                value TEXT,
                unit TEXT,
                provenance TEXT,
                source_note TEXT,
                FOREIGN KEY (process_instance_id)
                    REFERENCES process_instances(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS scm_items (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                density_kg_m3 REAL NOT NULL,
                snapshot_json TEXT NOT NULL,
                snapshot_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS recipe_records (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        material_columns = {row["name"] for row in conn.execute("PRAGMA table_info(materials)")}
        boundary_columns = ("entry_state", "pre_entry_processing", "boundary_source")
        if any(name not in material_columns for name in boundary_columns):
            # Existing inputs and result snapshots remain unchanged. An empty
            # field means the user has not yet declared the entry boundary.
            backup_path = DB_PATH.with_name("scm_projects.before-entry-boundary.sqlite3")
            conn.commit()
            if not backup_path.exists():
                with sqlite3.connect(backup_path) as backup:
                    conn.backup(backup)
            for name in boundary_columns:
                if name not in material_columns:
                    conn.execute(f"ALTER TABLE materials ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        description_columns = {
            "material_form": "''", "particle_size": "''",
            "moisture_condition": "''", "characterizations_json": "'[]'",
        }
        if any(name not in material_columns for name in description_columns):
            backup_path = DB_PATH.with_name("scm_projects.before-material-description-v2.sqlite3")
            conn.commit()
            if not backup_path.exists():
                with sqlite3.connect(backup_path) as backup:
                    conn.backup(backup)
            for name, default in description_columns.items():
                if name not in material_columns:
                    conn.execute(f"ALTER TABLE materials ADD COLUMN {name} TEXT NOT NULL DEFAULT {default}")


def row_to_dict(row: sqlite3.Row) -> dict[str, object]:
    return {key: row[key] for key in row.keys()}
