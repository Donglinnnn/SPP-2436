"""Article CO2-supply inventories, per kilogram of external make-up CO2.

The RER liquid CO2 market supplies the common road and rail quantities.
"""
from decimal import Decimal, ROUND_HALF_UP


SOURCES = {
    "C0": {
        "label": "C0 · Cement-kiln flue-gas capture and conditioning",
        "common_freight": True,
        "entries": [
            ("market group for electricity, low voltage", "RER", 0.0315, "kilowatt hour"),
            ("market group for electricity, low voltage", "RER", 0.0206, "kilowatt hour"),
            ("market group for electricity, low voltage", "RER", 0.0963, "kilowatt hour"),
            ("market for heat, district or industrial, natural gas", "Europe without Switzerland", 3.65, "megajoule"),
            ("market for monoethanolamine", "GLO", 0.00140, "kilogram"),
            ("market for sodium hydroxide, without water, in 50% solution state", "RER", 0.000536, "kilogram"),
            ("market group for tap water", "GLO", 0.473, "kilogram"),
            ("treatment of spent solvent mixture, hazardous waste incineration", "Europe without Switzerland", -0.00136, "kilogram"),
        ],
        "elementary": [
            ("Monoethanolamine", ("air",), 0.0000454, "kilogram"),
            ("Water", ("air",), 0.000473, "cubic meter"),
        ],
    },
    "C1": {
        "label": "C1 · By-product CO₂ (no source burden allocated; shared transport)",
        "common_freight": True,
        "entries": [
            ("market for carbon dioxide, in chemical industry", "GLO", 1.0, "kilogram"),
        ],
        "elementary": [],
    },
    "C2": {
        "label": "C2 · Merchant liquid CO₂",
        "common_freight": False,
        "entries": [
            ("market for carbon dioxide, liquid", "RER", 1.0, "kilogram"),
        ],
        "elementary": [],
    },
}


def read_common_freight(bg):
    # Share the reader with the standalone paper package, only during LCIA.
    from examples.paper_cases.co2_freight import read_common_freight as read
    return read(bg)


def activity_rows(key):
    """Resolve the web inventory per kg of external CO2 without changing the source definitions."""
    from . import background as bg
    source = SOURCES[key]
    rows = [(amount, unit, bg.exact_activity(name, location, unit))
            for name, location, amount, unit in source["entries"]]
    if source["common_freight"]:
        for amount, provider in read_common_freight(bg):
            # The web inventory uses four decimals for each transport mode.
            rounded = Decimal(str(amount)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            rows.append((float(rounded), provider["unit"], provider))
    return rows


def choices():
    return [{"code": code, "label": source["label"]} for code, source in SOURCES.items()]
