"""Paper energy sensitivity: each E choice selects electricity and process heat.

E1 and E2 share the German delivery chain to medium voltage. Their generation
technologies differ. E0 electricity and all heat come from local markets.
"""

LEGACY_ENERGY_VERSION = 'paired-energy-2026-10-v2'
ENERGY_SCENARIO_VERSION = 'paired-energy-2026-12-v3'

SCENARIOS = {
    'E0': {
        'label': 'E0 · German medium-voltage grid + natural-gas process heat',
        'name': 'market for electricity, medium voltage',
        'location': 'DE',
        'heat_name': 'market for heat, district or industrial, natural gas',
        'heat_location': 'Europe without Switzerland',
    },
    'E1': {
        'label': 'E1 · German lignite electricity + non-natural-gas process heat',
        'name': 'Derived DE medium-voltage supply from lignite',
        'location': 'DE',
        'generation_code': '899bb71820e2d0014c0f65ded1e46b41',
        'generation_name': 'electricity production, lignite',
        'heat_name': 'market for heat, district or industrial, other than natural gas',
        'heat_location': 'Europe without Switzerland',
    },
    'E2': {
        'label': 'E2 · German onshore wind electricity + future heat',
        'name': 'Derived DE medium-voltage supply from onshore wind',
        'location': 'DE',
        'generation_code': 'a6aa1683b8af35c9bdc4e68c21c59026',
        'generation_name': 'electricity production, wind, 1-3MW turbine, onshore',
        'heat_name': 'market for heat, future',
        'heat_location': 'GLO',
    },
}

HV = '733f68d4aa4798eb1a4e5ae2c71e0de8'
TRANSFORMER = 'cc0b114d5860e380a3df0fcb5892e4d4'
MV = '2bf03d6f26170fb34a9a28a44375518f'
DELIVERY_CODES = {
    HV: 'market for electricity, high voltage',
    TRANSFORMER: 'electricity voltage transformation from high to medium voltage',
    MV: 'market for electricity, medium voltage',
}
