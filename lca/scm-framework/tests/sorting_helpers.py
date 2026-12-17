"""Synthetic local Brightway project for Sorting unit and integration tests."""
from contextlib import contextmanager
import pickle
import sqlite3
from unittest.mock import patch

from src.recipes import background as bg
from src.recipes.sorting_inventory import ACTIVITY_CODE, DATABASE


def fixture(conn):
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE activitydataset (database, code, name, location, product, data);
        CREATE TABLE exchangedataset (input_database, input_code, output_database, output_code, type, data);
    """)

    def add(code, name, location, product, unit, amount, kind="technosphere", parent=ACTIVITY_CODE):
        conn.execute("INSERT INTO activitydataset VALUES (?,?,?,?,?,?)",
                     (DATABASE, code, name, location, product, pickle.dumps(dict(unit=unit))))
        conn.execute("INSERT INTO exchangedataset VALUES (?,?,?,?,?,?)",
                     (DATABASE, code, DATABASE, parent, kind,
                      pickle.dumps(dict(type=kind, unit=unit, amount=amount))))

    add(ACTIVITY_CODE, "treatment of waste concrete gravel, sorting plant", "RoW",
        "waste concrete gravel", "kilogram", -1, "production")
    for i in range(1, 10):
        prefix = "market group for " if i % 2 else "market for "
        add(f"grid-{i}", prefix + "electricity, low voltage", f"area-{i}",
            "electricity, low voltage", "kilowatt hour", i)
    for code, product, unit, amount in (
        ("diesel", "diesel, burned in building machine", "megajoule", 2),
        ("excavation", "excavation, hydraulic digger", "cubic meter", 3),
        ("facility", "sorting facility, for construction waste", "unit", 4),
    ):
        add(code, "market for " + product, "GLO", product, unit, amount)
    add("waste", "market for inert waste", "RoW", "inert waste", "kilogram", -5)
    add("unrelated", "market for electricity, low voltage", "elsewhere", "electricity, low voltage",
        "kilowatt hour", 100, parent="another-activity")


@contextmanager
def synthetic_sorting():
    def connect():
        conn = sqlite3.connect(":memory:")
        fixture(conn)
        conn.execute("PRAGMA query_only = ON")
        return conn
    with patch.object(bg, "DATABASE", DATABASE), patch.object(bg, "connection", side_effect=connect):
        yield
