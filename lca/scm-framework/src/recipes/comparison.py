"""Screen two immutable mix results. No inventory evaluation or database access."""
import math
from collections import defaultdict

from .carbon_accounting import LEGACY
from .performance import PERFORMANCE_PROPERTIES, tests_for_record


_METADATA = {item['value']: item for item in PERFORMANCE_PROPERTIES}
_TEST_FIELDS = {
    'unit': 'unit',
    'test_age_days': 'test age',
    'exposure_days': 'exposure duration',
    'specimen': 'specimen',
    'curing': 'curing',
    'test_method_conditions': 'test method or conditions',
}


def _row(key, label, unit, reference, alternative, direction, reason=None,
         reference_test=None, alternative_test=None):
    row = dict(key=key, label=label, unit=unit, direction=direction,
               reference=reference, alternative=alternative,
               reference_test=reference_test, alternative_test=alternative_test,
               delta=None, change_percent=None, reference_index=None, reason=reason)
    if reason:
        return row
    if reference is None or alternative is None:
        row['reason'] = 'One or both values are missing.'
        return row
    delta = alternative - reference
    if not math.isfinite(delta):
        row['reason'] = 'Difference exceeds the supported numeric range.'
        return row
    row['delta'] = delta
    # A negative or zero denominator makes the usual reduction metric misleading.
    # Use no absolute tolerance: diffusion coefficients around 1e-12 are ordinary.
    if reference <= 0:
        row['reason'] = 'Only the signed difference is shown for a non-positive reference.'
        return row
    percent = delta / reference * 100
    index = alternative / reference * 100
    if math.isfinite(percent) and math.isfinite(index):
        row.update(change_percent=percent, reference_index=index)
    else:
        row['reason'] = 'Relative change exceeds the supported numeric range.'
    return row


def _delivery(result):
    transport = result.get('scm_transport') or {}
    return (transport.get('included'), transport.get('distance_km'),
            transport.get('moisture_percent', 0), (transport.get('provider') or {}).get('code'))


def _has_scm(result):
    return bool(result.get('scm_replacement_fraction') or result.get('scm_boundary_record')
                or result.get('scm_carbon_accounting')
                or any(row.get('ingredient') == 'scm' for row in result.get('ingredients', [])))


def _gwp_checks(a, b, warnings):
    """Distinguish an incompatible basis from differences worth reviewing."""
    blocks = []
    for key, name in [('method', 'LCIA method'), ('background_fingerprint', 'background database')]:
        if not a.get(key) or not b.get(key):
            blocks.append(f'Missing {name} information.')
        elif a[key] != b[key]:
            blocks.append(f'The {name} differs between mixes.')

    mixing = [(r.get('preparation') or {}).get('included') for r in (a, b)]
    if None in mixing:
        warnings.append('Mixing coverage was not recorded for both mixes.')
    elif mixing[0] != mixing[1]:
        blocks.append('Only one mix includes the mixing inventory.')
    elif not mixing[0]:
        warnings.append('Both mixes exclude mixing burdens.')
    deliveries = [_delivery(r) for r in (a, b)]
    if any(data[0] is None for data in deliveries):
        warnings.append('SCM delivery coverage was not recorded for both mixes.')
    elif deliveries[0] != deliveries[1]:
        warnings.append('SCM delivery settings differ. The stored totals include the selected delivery burdens.')
    # Older mix snapshots stored this conflict only in the calculation warnings.
    if any('retains its saved background snapshot' in w for r in (a, b) for w in r.get('warnings', [])):
        blocks.append('An SCM uses a different background database snapshot from its mix.')

    # A cement-only control has no SCM boundary or carbon policy to compare.
    with_scm = [r for r in (a, b) if _has_scm(r)]
    scopes = [r.get('scm_boundary_record') or {} for r in with_scm]
    policies = [(r.get('scm_carbon_accounting') or {}).get('mode') for r in with_scm]
    if LEGACY in policies:
        warnings.append('A saved SCM uses legacy CO₂ accounting (released minus retained CO₂).')
    if None in policies:
        warnings.append('An SCM has no recorded CO₂ accounting convention.')
    if any(not s.get('computed') or not s.get('declaration_complete') for s in scopes):
        warnings.append('An SCM has an incomplete entry boundary. Check the included preparation steps.')
    if len(with_scm) == 2:
        first, second = [s.get('computed') or {} for s in scopes]
        if policies[0] != policies[1]:
            blocks.append('SCM carbon accounting conventions differ.')
        if (first.get('output') or {}).get('basis') != (second.get('output') or {}).get('basis'):
            blocks.append('SCM output bases differ.')
        if any(first.get(k) != second.get(k) for k in ('feedstock_burdens', 'model_exclusions')):
            blocks.append('SCM system boundaries use different burden rules or exclusions.')
        if (scopes[0].get('declared') != scopes[1].get('declared')
                or first.get('processes') != second.get('processes')):
            warnings.append('SCM entry declarations or process steps differ. Review preparation coverage.')
        if first.get('transport') != second.get('transport') or a.get('scm_co2_source') != b.get('scm_co2_source'):
            warnings.append('SCM inbound transport or CO₂ supply settings differ.')
    warnings.extend(blocks)
    return blocks[0] if blocks else None


def _pair_key(test):
    # Keep case and scale in units (MPa and mPa differ). Citation text is
    # provenance, not a test condition. Never infer equivalence of free text.
    return (test['property'], test['property_name'],
            *(test[name] for name in _TEST_FIELDS), test['matches_recipe'])


def _unpaired_reason(test, others, side):
    candidates = [t for t in others if t['property'] == test['property']
                  and t['property_name'] == test['property_name']]
    if not candidates:
        return f'No matching {side} test.'
    differences = ([name for key, name in _TEST_FIELDS.items() if other[key] != test[key]]
                   for other in candidates)
    fields = min(differences, key=len)
    if not fields:
        return 'The recipe match is not confirmed for both tests.'
    return 'No match for ' + ', '.join(fields) + '.'


def _pair_tests(left, right):
    """Exact one-to-one pairing only. Preserve unpaired values and replicates."""
    grouped = defaultdict(lambda: ([], []))
    for side, tests in enumerate((left, right)):
        for test in tests:
            grouped[_pair_key(test)][side].append(test)
    for a, b in grouped.values():
        if len(a) == len(b) == 1:
            yield a[0], b[0], None
            continue
        reason = None
        if len(a) > 1 or len(b) > 1:
            reason = 'Multiple tests share these conditions. No replicate was selected.'
        for test in a:
            yield test, None, reason or _unpaired_reason(test, right, 'alternative')
        for test in b:
            yield None, test, reason or _unpaired_reason(test, left, 'reference')


def _test_rows(left, right, reason, gwp_reason, warnings):
    test = left or right
    key = test['property']
    meta = _METADATA[key]
    label = test['property_name'] if key == 'other' else meta['label']
    age = test['test_age_days']
    suffix = f' · {age:g} d' if age is not None else ''
    if test['exposure_days'] is not None:
        suffix += f" · {test['exposure_days']:g} d exposure"
    if not reason:
        if not test['matches_recipe']:
            reason = 'The recipe match is not confirmed for both tests.'
        elif meta['category'] == 'Mechanical strength' and age is None:
            reason = 'Test age is required to compare strength.'
        elif key == 'carbonation_depth' and test['exposure_days'] is None:
            reason = 'Exposure duration is required to compare carbonation depths.'
        elif (key in ('accelerated_carbonation_coefficient', 'natural_carbonation_coefficient')
              and age is None and all(test[k] for k in ('specimen', 'curing', 'test_method_conditions'))):
            warnings.append(f'{label} has no single test age recorded. Check the exposure times in the test details.')
        elif not all(test[k] for k in ('test_age_days', 'specimen', 'curing', 'test_method_conditions')):
            warnings.append('Some paired tests lack age, specimen, curing or method details. Check the original reports.')
    yield _row(key, label + suffix, test['unit'], left and left['value'], right and right['value'],
               meta['direction'], reason, left, right)

    # Only the strength-normalized index is a GWP/performance quotient.
    if key == 'compressive_strength':
        first = left and left.get('index_kg_co2e_m3_mpa')
        second = right and right.get('index_kg_co2e_m3_mpa')
        if first is not None or second is not None:
            yield _row('strength_index', 'Strength-normalized GWP' + suffix, 'kg CO₂-eq/(m³·MPa)',
                       first, second, 'lower', reason or gwp_reason, left, right)


def compare_recipes(reference, alternative):
    """Compare two saved records on the reported 1 m³ basis, without rescaling batches."""
    for record in (reference, alternative):
        if not record or not record.get('id') or not record.get('result'):
            raise ValueError('Select two saved recipes.')
        value = record['result'].get('gwp_kg_co2e_m3')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError('A saved recipe is missing a finite GWP result per m³.')
    if reference['id'] == alternative['id']:
        raise ValueError('Choose two different saved recipes.')

    a, b = reference['result'], alternative['result']
    warnings = []
    class_reason = None
    if not a.get('specimen_class') or not b.get('specimen_class'):
        class_reason = 'Missing specimen class.'
    elif a['specimen_class'] != b['specimen_class']:
        class_reason = 'Specimen classes differ. Values are shown without ranking the mixes.'
    if class_reason:
        warnings.append(class_reason)
    gwp_reason = _gwp_checks(a, b, warnings) or class_reason
    rows = [_row('gwp', 'Recipe GWP', 'kg CO₂-eq/m³',
                 a['gwp_kg_co2e_m3'], b['gwp_kg_co2e_m3'], 'lower', gwp_reason)]
    for left, right, reason in _pair_tests(tests_for_record(reference), tests_for_record(alternative)):
        rows.extend(_test_rows(left, right, reason or class_reason, gwp_reason, warnings))
    return dict(ok=True, rows=rows, warnings=list(dict.fromkeys(warnings)))
