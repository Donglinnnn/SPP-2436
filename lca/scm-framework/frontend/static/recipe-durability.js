'use strict';
/* Optional measured properties. No unit conversions or durability calculations. */
window.RecipeDurability = (() => {
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const fields = ['property', 'property_name', 'value', 'unit', 'test_age_days',
    'test_method_conditions', 'source'];
  const valueText = value => {
    if (value === null || value === undefined || value === '') return '—';
    const number = Number(value);
    if (!Number.isFinite(number)) return String(value);
    if (number !== 0 && (Math.abs(number) < .001 || Math.abs(number) >= 1e6)) {
      return number.toExponential().replace('e+', 'e');
    }
    return String(number);
  };

  function create({rows, addButton, details, recipeNotice, properties, onChange}) {
    let serial = 0;
    const meta = property => properties.find(item => item.value === property);
    function syncProperty(row) {
      const property = row.querySelector('[data-durability-field="property"]').value;
      const custom = row.querySelector('[data-durability-field="property_name"]');
      custom.closest('label').hidden = property !== 'other';
      custom.disabled = property !== 'other';
      custom.required = property === 'other';
      row.querySelector('[data-durability-field="unit"]').placeholder = meta(property)?.unit_hint || 'Unit';
      const value = row.querySelector('[data-durability-field="value"]');
      if (property && property !== 'other') value.min = '0';
      else value.removeAttribute('min');
    }
    function renumber() {
      rows.querySelectorAll('[data-durability-row]').forEach((row, i) => {
        row.querySelector('.durability-test-title').textContent = `Test ${i + 1}`;
        row.querySelector('[data-remove-durability]').setAttribute('aria-label', `Remove durability test ${i + 1}`);
      });
      if (!rows.childElementCount) recipeNotice.hidden = true;
    }
    function append(record = {}) {
      const id = `durability-${++serial}`;
      const row = document.createElement('div');
      row.className = 'durability-test';
      row.dataset.durabilityRow = id;
      row.innerHTML = `<div class="durability-test-heading"><strong class="durability-test-title"></strong><button type="button" class="text-button" data-remove-durability>Remove</button></div>
        <label>Property<select data-durability-field="property" required><option value="">Select a property</option>${properties.map(item => `<option value="${esc(item.value)}">${esc(item.label)}</option>`).join('')}</select></label>
        <label hidden>Property name<input data-durability-field="property_name" maxlength="200" disabled></label>
        <div class="durability-value-row"><label>Value<input data-durability-field="value" type="number" step="any" required></label><label>Unit<input data-durability-field="unit" maxlength="80" required></label></div>
        <label>Test age · days<input data-durability-field="test_age_days" type="number" min="0.000001" step="any" placeholder="Not reported" aria-describedby="${id}-age-note"></label>
        <small id="${id}-age-note">Specimen age at the start of the test.</small>
        <label>Test method and conditions<textarea data-durability-field="test_method_conditions" rows="3" maxlength="4000" placeholder="Method, curing, exposure and test duration"></textarea></label>
        <label>Source<textarea data-durability-field="source" rows="2" maxlength="4000" placeholder="Paper, table or test report"></textarea></label>`;
      fields.forEach(field => {
        row.querySelector(`[data-durability-field="${field}"]`).value = record[field] ?? '';
      });
      rows.append(row);
      syncProperty(row);
      renumber();
      return row;
    }
    rows.addEventListener('input', event => {
      const row = event.target.closest('[data-durability-row]');
      if (!row) return;
      if (event.target.dataset.durabilityField === 'property') syncProperty(row);
      onChange();
    });
    rows.addEventListener('click', event => {
      const remove = event.target.closest('[data-remove-durability]');
      if (!remove) return;
      const row = remove.closest('[data-durability-row]');
      const next = row.nextElementSibling || row.previousElementSibling;
      row.remove();
      renumber();
      (next?.querySelector('select') || addButton).focus();
      onChange();
    });
    addButton.addEventListener('click', () => {
      const row = append();
      details.open = true;
      row.querySelector('select').focus();
      onChange();
    });
    // Reveal collapsed invalid fields before native form validation focuses them.
    rows.addEventListener('invalid', () => { details.open = true; }, true);

    return {
      get() {
        return Array.from(rows.querySelectorAll('[data-durability-row]'), row => {
          const record = Object.fromEntries(fields.map(field => [field,
            row.querySelector(`[data-durability-field="${field}"]`).value]));
          if (record.property !== 'other') record.property_name = '';
          if (record.test_age_days === '') record.test_age_days = null;
          return record;
        });
      },
      set(records = []) {
        rows.replaceChildren();
        records.forEach(append);
        recipeNotice.hidden = true;
        details.open = records.length > 0;
      },
      recipeChanged() {
        if (rows.childElementCount) {
          recipeNotice.hidden = false;
          details.open = true;
        }
      },
      renderResults(records = []) {
        if (!records.length) return '';
        return `<section class="card durability-results"><div class="card-heading"><h2>Durability test results</h2></div><div class="table-wrap"><table><thead><tr><th>Property</th><th>Value and unit</th><th>Test age · days</th><th>Test method and conditions</th><th>Source</th></tr></thead><tbody>${records.map(record => `<tr><td>${esc(record.property === 'other' ? record.property_name : meta(record.property)?.label || record.property)}</td><td class="durability-result-value">${esc(valueText(record.value))} ${esc(record.unit)}</td><td>${esc(valueText(record.test_age_days))}</td><td class="durability-result-text">${esc(record.test_method_conditions || '—')}</td><td class="durability-result-text">${esc(record.source || '—')}</td></tr>`).join('')}</tbody></table></div><p class="muted">Reported test values. Compare results with matching test methods and conditions. These records do not change GWP or I₂₈.</p></section>`;
      }
    };
  }
  return {create};
})();
