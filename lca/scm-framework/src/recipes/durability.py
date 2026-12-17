"""Optional reported durability tests, kept separate from GWP and strength.

Records retain the reported unit. They do not predict service life, establish
performance equivalence, or enter the existing strength-normalized index.
"""
import math


DURABILITY_PROPERTIES = (
    dict(value='natural_carbonation_coefficient',
         label='Natural carbonation coefficient', unit_hint='e.g. mm/√year'),
    dict(value='accelerated_carbonation_coefficient',
         label='Accelerated carbonation coefficient', unit_hint='e.g. mm/√day'),
    dict(value='chloride_migration_coefficient',
         label='Chloride migration coefficient', unit_hint='e.g. m²/s'),
    dict(value='chloride_diffusion_coefficient',
         label='Chloride diffusion coefficient', unit_hint='e.g. m²/s'),
    dict(value='other', label='Other', unit_hint='Reported unit'),
)
_PROPERTY_VALUES = frozenset(row['value'] for row in DURABILITY_PROPERTIES)


def _text(value, label, *, required=False, max_length=None):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ValueError(f'{label} must be text')
    value = value.strip()
    if required and not value:
        raise ValueError(f'{label} is required')
    if max_length is not None and len(value) > max_length:
        raise ValueError(f'{label} must be at most {max_length} characters')
    return value


def _number(value, label, *, nonnegative=False, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f'{label} must be a finite number')
    try:
        number = float(value)
    except (ValueError, OverflowError):
        raise ValueError(f'{label} must be a finite number') from None
    if not math.isfinite(number):
        raise ValueError(f'{label} must be a finite number')
    if positive and number <= 0:
        raise ValueError(f'{label} must be greater than zero')
    if nonnegative and number < 0:
        raise ValueError(f'{label} must be at least zero')
    return number


def normalize_durability_tests(records):
    """Validate API input and return only supported fields in fresh records."""
    if records is None:
        return []
    if not isinstance(records, list):
        raise ValueError('Durability tests must be a list')
    normalized = []
    for index, record in enumerate(records, 1):
        label = f'Durability test {index}'
        if not isinstance(record, dict):
            raise ValueError(f'{label} must be an object')
        property_value = _text(record.get('property'), f'{label} property', required=True)
        if property_value not in _PROPERTY_VALUES:
            raise ValueError(f'{label} property must be one of the listed durability properties')
        property_name = (_text(record.get('property_name'), f'{label} property name', required=True, max_length=200)
                         if property_value == 'other' else '')
        value = _number(record.get('value'), f'{label} value', nonnegative=property_value != 'other')
        unit = _text(record.get('unit'), f'{label} unit', required=True, max_length=80)
        age = record.get('test_age_days')
        if age is None or (isinstance(age, str) and not age.strip()):
            age = None
        else:
            age = _number(age, f'{label} test age (days)', positive=True)
        normalized.append(dict(
            property=property_value, property_name=property_name, value=value,
            unit=unit, test_age_days=age,
            test_method_conditions=_text(record.get('test_method_conditions'), f'{label} test method and conditions', max_length=4000),
            source=_text(record.get('source'), f'{label} source', max_length=4000),
        ))
    return normalized
