"""Carbon-accounting choices, separate from the unchanged physical inventory.

Missing settings retain the historical ledger. The common industrial-source
scenario assigns the source credit once; physical retention is not a second
credit. The former C0-only option remains available for historical inputs.
"""
import math

LEGACY = 'legacy_release_minus_storage'
NO_CREDIT = 'no_additional_source_credit'
C0_ONCE = 'c0_source_avoided_once'
SOURCE_ONCE = 'source_avoided_once'
CARBON_ACCOUNTING_VERSION = 'carbon-accounting-v2'
SOURCE_CREDIT_FLOW = 'co2_source_avoided_emission_kg'


def uses_source_credit(config):
    return config.get('mode') in (C0_ONCE, SOURCE_ONCE)


def normalize_carbon_accounting(settings):
    config = settings.get('carbon_accounting')
    if config is None:
        return {'mode': LEGACY}
    if not isinstance(config, dict) or set(config) - {
            'mode', 'credit_owner', 'counterfactual', 'source_product_accounting', 'supply_credit'}:
        raise ValueError('carbon_accounting contains unsupported fields')
    mode = config.get('mode')
    if mode in (LEGACY, NO_CREDIT):
        if set(config) != {'mode'}:
            raise ValueError('This carbon-accounting mode does not assign a source credit')
        return dict(config)
    if not uses_source_credit(config):
        raise ValueError('Unknown carbon_accounting mode')
    if mode == C0_ONCE:
        if set(config) - {'mode', 'credit_owner', 'counterfactual'}:
            raise ValueError('Historical C0 accounting accepts only its original declaration fields')
        if settings.get('co2_source', 'C0') != 'C0':
            raise ValueError('c0_source_avoided_once requires CO2 source C0')
    elif settings.get('co2_source', 'C0') not in ('C0', 'C1', 'C2'):
        raise ValueError('source_avoided_once requires CO2 source C0, C1 or C2')
    if config.get('credit_owner') != 'this_route':
        raise ValueError('Source avoided credit must be assigned to this_route exactly once')
    if config.get('counterfactual') != 'source_release_without_capture':
        raise ValueError('Source accounting requires source_release_without_capture counterfactual')
    if mode == SOURCE_ONCE:
        if config.get('source_product_accounting') != 'reference_emissions_unchanged':
            raise ValueError('source_product_accounting must be reference_emissions_unchanged')
        if config.get('supply_credit') != 'not_included':
            raise ValueError('supply_credit must be not_included to avoid claiming the same credit twice')
    return dict(config)


def carbon_rows(flows, config, *, validate_balance=True):
    values = {}
    for key in ('co2_makeup_kg', 'co2_stored_kg', 'co2_emitted_kg'):
        value = flows.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f'{key} must be a nonnegative finite physical mass')
        values[key] = value
    mode = config['mode']
    if mode not in (LEGACY, NO_CREDIT, C0_ONCE, SOURCE_ONCE):
        raise ValueError('Unknown carbon_accounting mode')
    # Check individual operations: route totals can also contain thermal CO2
    # from feedstock, which is not part of the externally supplied gas balance.
    if mode != LEGACY and validate_balance and (values['co2_makeup_kg'] or values['co2_stored_kg']):
        if not math.isclose(values['co2_makeup_kg'], values['co2_stored_kg'] + values['co2_emitted_kg'],
                            rel_tol=1e-9, abs_tol=1e-10):
            raise ValueError('External CO2 accounting requires fresh CO2 = retained + released CO2')
    pairs = [('co2_emitted_kg', values['co2_emitted_kg'], 1)]
    if uses_source_credit(config):
        pairs.append((SOURCE_CREDIT_FLOW, values['co2_makeup_kg'], -1))
    elif mode == LEGACY:
        pairs.append(('co2_stored_kg', values['co2_stored_kg'], -1))
    return [dict(flow=flow, amount=amount, factor=factor, gwp=amount * factor, unit='kg')
            for flow, amount, factor in pairs]


def physical_co2_record(totals, functional_unit_kg):
    """Physical masses before burden allocation; never sum the release alias."""
    return dict(
        physical_co2_makeup_kg=totals.get('co2_makeup_kg', 0),
        physical_co2_released_kg=totals.get('co2_emitted_kg', 0),
        physical_co2_retained_kg=totals.get('co2_stored_kg', 0),
        physical_co2_functional_unit_kg=functional_unit_kg,
        physical_co2_basis='requested_final_dry_product_before_burden_allocation')


def accounting_note(config, source=None):
    if config['mode'] == SOURCE_ONCE:
        selected = f' ({source})' if source else ''
        return (f'Common industrial point-source research scenario{selected}: without capture '
                'for this route, the source CO2 would be emitted. The source main product '
                'retains its reference-emission account; the supply inventory contains no '
                'credit for the same CO2; this route receives that source credit once. '
                'Process and supply burdens plus released CO2 minus external makeup CO2 '
                'are reported. Physical retention is not deducted again. These are declared '
                'modelling assumptions, not verified market avoided emissions, atmospheric '
                'removal or cement-substitution credit.')
    if config['mode'] == C0_ONCE:
        return ('C0 source-release counterfactual: process and supply burdens plus released CO2 '
                'minus external makeup CO2; the source credit belongs to this route once. '
                'Physical retention is not deducted again. This is conditional avoided source '
                'emission, not atmospheric removal or cement-substitution credit.')
    if config['mode'] == NO_CREDIT:
        return ('No additional source credit: process and supply burdens plus released CO2. '
                'Retained CO2 is a physical result only, with no separate negative contribution.')
    return ('Legacy conditional CO2 convention: released CO2 +1; retained CO2 -1. '
            'Retained legacy results do not establish atmospheric removal or source-credit ownership.')
