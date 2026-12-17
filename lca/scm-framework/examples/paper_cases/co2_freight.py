"""Common CO2 freight for the standalone paper runner and the local web app.

The caller supplies its own Brightway adapter. Only the two direct freight
exchanges are used, so the liquid CO2 production burden stays in C2 alone.
"""
from contextlib import closing
import math
import pickle
import sqlite3


DATABASE = "ecoinvent-3.12-cutoff"
MARKET = dict(code="a4a33fc8d73f38403ab232ef7c219733", name="market for carbon dioxide, liquid",
              location="RER", unit="kilogram", database=DATABASE)
FREIGHT = {
    "dd736ab7d965646d04b091ae5fa68d97": "market for transport, freight, lorry, unspecified",
    "213c19ca9fd531a2cb7f672d6f4218c1": "market group for transport, freight, train, fleet average",
}

_EXCHANGES = """
    SELECT a.*, e.type AS exchange_type, e.data AS exchange_data
    FROM exchangedataset e
    LEFT JOIN activitydataset a ON a.database = e.input_database AND a.code = e.input_code
    WHERE e.output_database = ? AND e.output_code = ?
      AND (e.type = 'production' OR (e.type = 'technosphere'
           AND (e.input_code IN (?, ?) OR a.name LIKE '%transport, freight,%')))
"""


def _read(bg):
    with closing(bg.connection()) as conn:
        rows = conn.execute(_EXCHANGES, (DATABASE, MARKET["code"], *FREIGHT)).fetchall()
    amounts = {}
    for row in rows:
        # Only the trusted, locally configured Brightway database supplies these blobs.
        if row["code"] is None:
            raise ValueError("Missing linked provider.")
        provider = bg.record(row)
        code = provider["code"]
        if code in amounts:
            raise ValueError(f"Duplicate exchange for {provider['name']}.")
        if row["exchange_type"] == "production":
            expected = MARKET
        elif code in FREIGHT:
            expected = dict(code=code, name=FREIGHT[code], location="RER",
                            unit="ton kilometer", database=DATABASE)
        else:
            raise ValueError("Unexpected freight provider in the liquid CO2 market.")
        if any(provider[k] != v for k, v in expected.items()):
            raise ValueError("The market or freight provider does not match the RER inventory.")
        exchange = pickle.loads(row["exchange_data"])
        if exchange.get("type") != row["exchange_type"] or exchange.get("unit") != provider["unit"]:
            raise ValueError("Inconsistent exchange type or unit.")
        amount = exchange.get("amount")
        if (isinstance(amount, bool) or not isinstance(amount, (float, int))
                or not math.isfinite(amount) or amount <= 0):
            raise ValueError("Expected a finite, positive exchange amount.")
        amounts[code] = (amount, provider)
    if MARKET["code"] not in amounts or amounts[MARKET["code"]][0] != 1:
        raise ValueError("Expected one 1 kg liquid CO2 reference exchange.")
    if not FREIGHT.keys() <= amounts.keys():
        raise ValueError("Expected one road and one rail exchange in the RER liquid CO2 market.")
    # Already in tonne-kilometres per kg of fresh CO2. Keep the original precision.
    return [amounts[code] for code in FREIGHT]


def read_common_freight(bg):
    if bg.DATABASE != DATABASE:
        raise bg.BackgroundUnavailable(f"CO2 freight requires the local {DATABASE} database.")
    try:
        return _read(bg)
    except ValueError as exc:
        raise bg.BackgroundUnavailable(f"CO2 freight unavailable. {exc}") from exc
    except (sqlite3.Error, pickle.PickleError, OSError, EOFError, ImportError, AttributeError,
            TypeError, KeyError, IndexError, OverflowError) as exc:
        raise bg.BackgroundUnavailable("Could not read CO2 freight. Check the local Brightway project.") from exc
