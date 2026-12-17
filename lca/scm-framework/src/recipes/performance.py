"""Reported mix properties. Only matched compressive strength normalizes GWP."""
import math

from .durability import _number, _text


def _property(value, label, category, unit, direction='lower'):
    return dict(value=value, label=label, category=category, unit=unit,
                unit_hint=unit or 'Reported unit', direction=direction)


PERFORMANCE_PROPERTIES = (
    _property('compressive_strength', 'Compressive strength', 'Mechanical strength', 'MPa', 'higher'),
    _property('flexural_strength', 'Flexural strength', 'Mechanical strength', 'MPa', 'higher'),
    _property('splitting_tensile_strength', 'Splitting tensile strength', 'Mechanical strength', 'MPa', 'higher'),
    _property('chloride_migration_coefficient', 'Chloride migration coefficient', 'Chloride ingress', 'm²/s'),
    _property('chloride_diffusion_coefficient', 'Chloride diffusion coefficient', 'Chloride ingress', 'm²/s'),
    _property('natural_carbonation_coefficient', 'Natural carbonation coefficient', 'Carbonation resistance', 'mm/√year'),
    _property('accelerated_carbonation_coefficient', 'Accelerated carbonation coefficient', 'Carbonation resistance', 'mm/√day'),
    _property('carbonation_depth', 'Carbonation depth', 'Carbonation resistance', 'mm'),
    _property('water_absorption_immersion', 'Water absorption by immersion', 'Water absorption', '%'),
    _property('capillary_absorption_coefficient', 'Capillary absorption coefficient', 'Water absorption', 'kg/(m²·√min)'),
    _property('other', 'Other', 'Other', '', 'neutral'),
)
_BY_PROPERTY = {item['value']: item for item in PERFORMANCE_PROPERTIES}


def _days(value, label):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _number(value, label, positive=True)


def normalize_performance_tests(records):
    """Keep distinct ages, units and procedures. Do not select or average replicates."""
    if not isinstance(records, list):
        raise ValueError('Performance tests must be a list')
    tests = []
    matched_ages = set()
    for i, record in enumerate(records, 1):
        label = f'Performance test {i}'
        if not isinstance(record, dict):
            raise ValueError(f'{label} must be an object')
        key = _text(record.get('property'), f'{label} indicator', required=True)
        if key not in _BY_PROPERTY:
            raise ValueError(f'{label} must use a supported indicator')
        strength = _BY_PROPERTY[key]['category'] == 'Mechanical strength'
        unit = _text(record.get('unit'), f'{label} unit', required=True, max_length=80)
        if strength and unit != 'MPa':
            raise ValueError(f'{label} strength must be reported in MPa')
        value = _number(record.get('value'), f'{label} value',
                        positive=strength, nonnegative=key != 'other')
        age = _days(record.get('test_age_days'), f'{label} age (days)')
        matched = record.get('matches_recipe', False)
        if not isinstance(matched, bool):
            raise ValueError(f'{label} recipe confirmation must be boolean')
        if key == 'compressive_strength' and matched and age is not None:
            if age in matched_ages:
                raise ValueError(f'{label}: only one matched compressive strength is allowed at {age:g} days. '
                                 'Use the reported mean or uncheck the duplicate.')
            matched_ages.add(age)
        tests.append(dict(
            property=key, value=value, unit=unit, test_age_days=age, matches_recipe=matched,
            property_name=(_text(record.get('property_name'), f'{label} name',
                                 required=True, max_length=200) if key == 'other' else ''),
            exposure_days=_days(record.get('exposure_days'), f'{label} exposure (days)'),
            specimen=_text(record.get('specimen'), f'{label} specimen', max_length=1000),
            curing=_text(record.get('curing'), f'{label} curing', max_length=1000),
            test_method_conditions=_text(record.get('test_method_conditions'),
                                         f'{label} method and conditions', max_length=4000),
            source=_text(record.get('source'), f'{label} source', max_length=4000),
        ))
    return tests


def paper_strength(tests):
    """The paper metric and ecoinvent comparison keep their 28-day basis."""
    rows = [t for t in tests if t['property'] == 'compressive_strength' and t['test_age_days'] == 28]
    for row in rows:
        if row['matches_recipe']:
            return row['value'], 28, True
    if len(rows) == 1:
        return rows[0]['value'], 28, False
    return None, None, False


def indexed_tests(tests, gwp):
    """Derive screening indices from the calculated or saved per-m³ GWP only."""
    rows = []
    for test in tests:
        index = None
        if test['property'] == 'compressive_strength' and test['matches_recipe'] and test['test_age_days'] is not None:
            index = gwp / test['value']
            if not math.isfinite(index):
                raise ValueError('Strength-normalized GWP overflow. Check the measured compressive strength.')
        rows.append(dict(test, index_kg_co2e_m3_mpa=index))
    return rows


def tests_for_record(record):
    """Read new and historical snapshots without updating records or rerunning LCA."""
    result = record['result']
    perf = result.get('performance') or {}
    payload = record.get('payload') or {}
    tests = perf.get('tests', payload.get('performance_tests'))
    if tests is not None:
        return indexed_tests(normalize_performance_tests(tests), result['gwp_kg_co2e_m3'])

    legacy = []
    strength = perf.get('strength_mpa', payload.get('strength_mpa'))
    if strength not in (None, ''):
        has_index = perf.get('index_kg_co2e_m3_mpa') is not None
        legacy.append(dict(property='compressive_strength', unit='MPa', value=strength,
                           test_age_days=perf.get('age_days', payload.get('strength_age_days', 28 if has_index else None)),
                           matches_recipe=payload.get('strength_matches_recipe', has_index)))
    legacy.extend(perf.get('durability_tests', payload.get('durability_tests')) or [])
    normalized = normalize_performance_tests(legacy)
    for row in normalized:
        if row['property'] != 'compressive_strength':
            # The old durability editor never asked for a recipe confirmation.
            row['matches_recipe'] = None
    return indexed_tests(normalized, result['gwp_kg_co2e_m3'])
