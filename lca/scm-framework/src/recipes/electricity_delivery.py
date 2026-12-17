"""Rebuild the SI S3 German electricity supply at the medium-voltage delivery point."""
from contextlib import closing
import math
import pickle
import sqlite3

from .electricity_scenarios import DELIVERY_CODES, HV, MV, SCENARIOS, TRANSFORMER


_KWH = 'kilowatt hour'
_HIGH = 'electricity, high voltage'
_MEDIUM = 'electricity, medium voltage'
_EXCHANGES = """
    SELECT a.*, e.output_code, e.type AS exchange_type, e.data AS exchange_data
    FROM exchangedataset e
    LEFT JOIN activitydataset a ON a.database = e.input_database AND a.code = e.input_code
    WHERE e.output_database = ? AND e.output_code IN (?, ?, ?)
      AND e.type IN ('production', 'technosphere')
    ORDER BY e.id
"""


def _chain(bg, scenario):
    """Read the three delivery activities and their electricity inputs, in exchange order."""
    expected = dict(DELIVERY_CODES)
    for key in ('E1', 'E2') if scenario == 'E2' else ('E1',):
        source = SCENARIOS[key]
        expected[source['generation_code']] = source['generation_name']
    providers = {}
    for code, name in expected.items():
        provider = bg.activity(code)
        voltage = _MEDIUM if code in (TRANSFORMER, MV) else _HIGH
        if (provider['name'], provider['location'], provider['unit'], provider.get('reference_product')) != (
                name, 'DE', _KWH, voltage):
            raise ValueError(f'German delivery chain differs from SI S3 at {name}.')
        providers[code] = provider

    with closing(bg.connection()) as conn:
        rows = conn.execute(_EXCHANGES, (bg.DATABASE, HV, TRANSFORMER, MV)).fetchall()
    production = set()
    inputs = {code: [] for code in DELIVERY_CODES}
    for row in rows:
        output, code = row['output_code'], row['code']
        if not code:
            raise ValueError('Missing electricity delivery provider.')
        is_output = row['exchange_type'] == 'production'
        if not is_output and row['product'] != (_MEDIUM if output == MV else _HIGH):
            # Non-electric inputs remain in the common market and transformer burdens.
            continue
        provider = bg.record(row)
        exchange = pickle.loads(row['exchange_data'])  # Trusted local Brightway project only.
        amount = exchange.get('amount')
        if (provider['database'] != bg.DATABASE or provider['unit'] != _KWH
                or exchange.get('unit') != _KWH or exchange.get('type') != row['exchange_type']
                or isinstance(amount, bool) or not isinstance(amount, (int, float))
                or not math.isfinite(amount) or amount < 0):
            raise ValueError('Invalid electricity exchange in the German delivery chain.')
        if is_output:
            if output != code or output in production or amount != 1:
                raise ValueError('Expected one kWh of reference production per delivery activity.')
            production.add(output)
        else:
            inputs[output].append((code, amount))
            providers[code] = provider
    if production != set(DELIVERY_CODES):
        raise ValueError('Missing reference production in the German delivery chain.')
    transformer = inputs[TRANSFORMER]
    if len(transformer) != 1 or transformer[0][0] != HV or transformer[0][1] <= 0:
        raise ValueError('Expected one German high-voltage market input to the transformer.')
    for market in (HV, MV):
        loss = sum(a for code, a in inputs[market] if code == market)
        mix = sum(a for code, a in inputs[market] if code != market)
        if not 0 <= loss < 1 or abs(mix - 1) > 1e-10:
            raise ValueError('Incomplete electricity mix or invalid grid loss in the German market.')
    return providers, inputs


def delivery_inventory(bg, scenario):
    if bg.DATABASE != 'ecoinvent-3.12-cutoff' or bg.METHOD != bg.DEFAULT_METHOD:
        raise bg.BackgroundUnavailable('E1 and E2 require ecoinvent 3.12 cut-off and EF v3.1 no LT GWP100.')
    try:
        return _chain(bg, scenario)
    except ValueError as exc:
        raise bg.BackgroundUnavailable(f'{scenario} electricity unavailable. {exc}') from exc
    except (sqlite3.Error, OSError, pickle.PickleError, EOFError, ImportError, AttributeError,
            KeyError, TypeError, IndexError, OverflowError) as exc:
        raise bg.BackgroundUnavailable('Could not read the German electricity delivery chain.') from exc


def _market_terms(market, inputs, scores):
    """Remove the original power mix and retain grid losses and common burdens."""
    loss = source = source_gwp = 0.0
    for code, amount in inputs[market]:
        if code == market:
            loss += amount
        else:
            source += amount
            source_gwp += amount * scores[code]
    common = (1 - loss) * scores[market] - source_gwp
    return source, 1 - loss, common


def delivered_factor(scenario):
    from . import background as bg
    providers, inputs = delivery_inventory(bg, scenario)
    scores = bg.factors(list(providers.values()))
    if any(code not in scores or not math.isfinite(scores[code]) for code in providers):
        raise bg.BackgroundUnavailable('Missing or invalid local electricity score.')
    high_mix, high_net, high_grid = _market_terms(HV, inputs, scores)
    medium_mix, medium_net, medium_grid = _market_terms(MV, inputs, scores)
    high_input = inputs[TRANSFORMER][0][1]
    transformation = scores[TRANSFORMER] - high_input * scores[HV]
    lignite = scores[SCENARIOS['E1']['generation_code']]
    high = (high_mix * lignite + high_grid) / high_net
    delivered = (medium_mix * (high_input * high + transformation) + medium_grid) / medium_net
    if scenario == 'E1':
        return delivered
    # Figure 8 uses the SI conversion to nine decimal places when replacing
    # lignite with wind. Only generation changes. Retain the delivery burden once.
    source_kwh = round(high_mix * high_input * medium_mix / (high_net * medium_net), 9)
    delivery = delivered - lignite * source_kwh
    return scores[SCENARIOS['E2']['generation_code']] * source_kwh + delivery
