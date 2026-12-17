'use strict';
/* Input-only performance records. GWP and strength indices come from the server. */
window.RecipePerformance = (() => {
  const $ = id => document.getElementById(id);
  const numberOrNull = field => field.value === '' ? null : field.valueAsNumber;
  const isCompressive = row => row.property === 'compressive_strength';
  const fieldIds = {
    specimen: 'testSpecimen', curing: 'testCuring',
    test_method_conditions: 'testMethod',
  };
  const days = value => value == null ? 'Age not reported' : value + ' d';
  const amount = row => String(row.value) + ' ' + row.unit;

  // Read legacy snapshots as entered. No new test or index is written on open.
  function fromSnapshot(input, result) {
    const p = result.performance;
    if (Array.isArray(p.tests)) return p.tests;
    if (Array.isArray(input.performance_tests)) return input.performance_tests;
    const tests = [];
    const strength = p.strength_mpa ?? input.strength_mpa;
    if (strength != null && strength !== '') {
      const indexed = p.index_kg_co2e_m3_mpa != null;
      tests.push({
        property:'compressive_strength', value:Number(strength), unit:'MPa',
        test_age_days:p.age_days ?? input.strength_age_days ?? (indexed ? 28 : null),
        index_kg_co2e_m3_mpa:p.index_kg_co2e_m3_mpa,
        matches_recipe:input.strength_matches_recipe ?? indexed,
      });
    }
    return tests.concat(p.durability_tests || input.durability_tests || []);
  }

  function create({properties, onChange, esc, fmt}) {
    const category = $('testCategory'), indicator = $('testProperty');
    const card = $('performanceRows'), dialog = $('performanceDialog'), form = $('performanceForm');
    const value = $('testValue'), unit = $('testUnit'), age = $('testAge');
    const exposure = $('testExposure'), custom = $('testPropertyName'), match = $('testMatched');
    const meta = key => properties.find(p => p.value === key);
    const title = row => row.property === 'other' ? row.property_name : meta(row.property)?.label || row.property;
    let rows = [], editIndex = -1, draftChanged = false, unsaved = false;
    const review = new Set();
    for (const name of new Set(properties.map(p => p.category))) {
      category.add(new Option(name, name));
    }

    function render() {
      $('testCount').textContent = rows.length ? rows.length + (rows.length === 1 ? ' test' : ' tests') : 'Optional';
      $('testReview').hidden = !review.size;
      $('testStatus').textContent = unsaved ? 'Save a recipe snapshot to keep your changes.' : '';
      card.innerHTML = rows.map((row, i) => {
        const label = esc(title(row));
        const state = review.has(row) ? 'Check recipe' : row.matches_recipe ? 'Matched' : 'Unconfirmed';
        return `<article class="test-record">
          <strong>${label}</strong>
          <div class="test-measure"><span>${esc(amount(row))}</span><small>${esc(days(row.test_age_days))}</small></div>
          <div class="test-controls"><small class="${row.matches_recipe ? 'matched' : 'unmatched'}">${state}</small>
          <button type="button" class="text-button" data-edit-test="${i}" aria-label="Edit ${label}">Edit</button>
          <button type="button" class="text-button" data-remove-test="${i}" aria-label="Remove ${label}">Remove</button></div>
        </article>`;
      }).join('');
    }
    function changed() {
      unsaved = true;
      render();
      onChange();
    }

    function displayField(field, show) {
      field.closest('label').hidden = !show;
      field.disabled = !show;
    }
    function updateHint() {
      if (indicator.value === 'compressive_strength') {
        $('testHint').textContent = !match.checked || !age.value
          ? 'Enter the test age and confirm the recipe match to calculate strength-normalized GWP.'
          : 'GWP per m³ will be divided by the ' + age.value + '-day compressive strength.';
      } else if (indicator.value === 'carbonation_depth') {
        $('testHint').textContent = 'Include exposure duration to compare carbonation depths.';
      } else if (meta(indicator.value).category === 'Chloride ingress') {
        $('testHint').textContent = 'Enter the reported unit, including its scale (e.g. 10⁻¹² m²/s).';
      } else {
        $('testHint').textContent = 'Only matched tests are eligible for comparison.';
      }
    }
    function configureIndicator() {
      const property = meta(indicator.value);
      const strength = property.category === 'Mechanical strength';
      const carbonation = property.category === 'Carbonation resistance';
      displayField(custom, property.value === 'other');
      custom.required = !custom.disabled;
      displayField(exposure, carbonation);
      $('testAgeLabel').textContent = carbonation ? 'Age at exposure · d' : 'Test age · days';
      $('testMethod').placeholder = carbonation ? 'Standard, CO₂ concentration, temperature and relative humidity'
        : property.category === 'Chloride ingress' ? 'Standard, conditioning, temperature and applied voltage, if used'
        : 'Standard, procedure and conditions';
      unit.value = property.unit;
      unit.placeholder = property.unit_hint;
      unit.readOnly = strength;
      const choices = property.category === 'Chloride ingress' ? ['m²/s', '10⁻¹² m²/s']
        : carbonation && property.value !== 'carbonation_depth' ? ['mm/√day', 'mm/√year'] : [];
      $('testUnits').replaceChildren(...choices.map(text => new Option(text, text)));
      if (choices.length) unit.setAttribute('list', 'testUnits');
      else unit.removeAttribute('list');
      if (property.value === 'other') value.removeAttribute('min');
      else value.min = '0';
      updateHint();
    }
    function edit(name, index = -1) {
      const row = rows[index];
      editIndex = index;
      form.reset();
      $('testError').hidden = true;
      $('testCategoryName').textContent = name;
      $('testTitle').textContent = row ? 'Edit test result' : 'Add test result';
      $('testClass').textContent = $('specimenClass').selectedOptions[0].textContent;
      indicator.replaceChildren(...properties.filter(p => p.category === name)
        .map(p => new Option(p.label, p.value)));
      if (row) indicator.value = row.property;
      configureIndicator();
      if (row) {
        custom.value = row.property_name || '';
        value.value = row.value;
        unit.value = row.unit;
        age.value = row.test_age_days ?? '';
        exposure.value = row.exposure_days ?? '';
        match.checked = row.matches_recipe === true;
        for (const [field,id] of Object.entries(fieldIds)) $(id).value = row[field] || '';
      }
      updateHint();
      draftChanged = false;
      dialog.showModal();
      dialog.scrollTop = 0;
    }
    function error(field, message) {
      $('testError').textContent = message;
      $('testError').hidden = false;
      field.focus();
    }
    function confirm(event) {
      event.preventDefault();
      if (!custom.disabled && !custom.value.trim()) return error(custom, 'Enter the indicator name.');
      if (!unit.value.trim()) return error(unit, 'Enter the reported unit.');
      if (unit.readOnly && value.valueAsNumber <= 0) return error(value, 'Strength must be positive.');
      for (const field of [age, exposure]) {
        if (!field.disabled && field.value !== '' && field.valueAsNumber <= 0)
          return error(field, 'Use a positive number of days or leave this field blank.');
      }
      const row = {
        property:indicator.value, property_name:custom.disabled ? '' : custom.value.trim(),
        value:value.valueAsNumber, unit:unit.value.trim(), matches_recipe:match.checked,
        test_age_days:numberOrNull(age), exposure_days:exposure.disabled ? null : numberOrNull(exposure),
      };
      for (const [field,id] of Object.entries(fieldIds)) row[field] = $(id).value.trim();
      // Keep the citation of an existing test without copying it to a new indicator.
      const previous = rows[editIndex];
      if (previous?.source && previous.property === row.property &&
          (previous.property_name || '') === row.property_name) row.source = previous.source;
      if (isCompressive(row) && row.matches_recipe && row.test_age_days != null &&
          rows.some((r,i) => i !== editIndex && isCompressive(r) && r.matches_recipe && r.test_age_days === row.test_age_days)) {
        return error(age, 'A matched compressive strength already exists at this age. Edit that test or record the new result as unconfirmed.');
      }
      if (editIndex === -1) rows.push(row);
      else {
        review.delete(rows[editIndex]);
        rows[editIndex] = row;
      }
      dialog.close();
      changed();
      (card.querySelector('[data-edit-test="' + editIndex + '"]') || category).focus();
    }

    category.addEventListener('change', () => {
      if (category.value) edit(category.value);
      category.value = '';
    });
    form.addEventListener('submit', confirm);
    form.addEventListener('input', () => {
      draftChanged = true;
      $('testError').hidden = true;
      updateHint();
    });
    indicator.addEventListener('change', () => {
      // A reported result or unit cannot be carried across indicators.
      value.value = '';
      match.checked = false;
      configureIndicator();
    });
    dialog.addEventListener('cancel', event => {
      if (draftChanged && !window.confirm('Discard changes to this test?')) event.preventDefault();
    });
    $('cancelTest').addEventListener('click', () => {
      if (!draftChanged || window.confirm('Discard changes to this test?')) dialog.close();
    });
    card.addEventListener('click', event => {
      const btn = event.target.closest('button');
      if (!btn) return;
      if (btn.hasAttribute('data-edit-test')) {
        const index = Number(btn.dataset.editTest);
        edit(meta(rows[index].property).category, index);
      } else if (btn.hasAttribute('data-remove-test')) {
        const index = Number(btn.dataset.removeTest);
        review.delete(rows[index]);
        rows.splice(index, 1);
        changed();
        category.focus();
      }
    });
    window.addEventListener('beforeunload', event => {
      if (unsaved || (dialog.open && draftChanged)) {
        event.preventDefault();
        event.returnValue = true;
      }
    });

    function renderResults(input, result) {
      const tests = fromSnapshot(input, result);
      if (!tests.length) return '';
      const detail = row => Object.entries({
        Specimen:row.specimen, Curing:row.curing,
        'Test method and conditions':row.test_method_conditions, Source:row.source,
      }).filter(([,v]) => v).map(([k,v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join('');
      const body = tests.map(row => {
        const notes = detail(row);
        const index = row.index_kg_co2e_m3_mpa;
        const exposureText = row.exposure_days == null ? '' : `<small>${esc(row.exposure_days)} d exposure</small>`;
        return `<div class="test-result">
          <div><strong>${esc(title(row))}</strong>
            <small>${row.matches_recipe ? 'Matched' : 'Unconfirmed'}</small>
          </div>
          <div>${esc(days(row.test_age_days))}${exposureText}</div>
          <div>${esc(amount(row))}</div>
          <div>${fmt(index,3)}</div>
          ${notes ? `<details class="wide"><summary>Test details</summary><dl>${notes}</dl></details>` : ''}
        </div>`;
      }).join('');
      return `<section class="card" id="performanceResults">
        <div class="card-heading"><h2>Performance</h2></div>
        <div class="test-result-header"><span>Indicator</span><span>Test age</span><span>Result</span><span>GWP / strength</span></div>
        ${body}
        <small>Strength-normalized GWP in kg CO₂e/(m³ · MPa) uses the matched compressive strength at each age. Other measurements do not affect GWP.</small>
      </section>`;
    }
    return {
      get: () => rows.map(row => ({...row})),
      hasChanges: () => unsaved,
      editing: () => dialog.open,
      matched28: () => rows.find(r => isCompressive(r) && r.matches_recipe && r.test_age_days === 28),
      renderResults,
      saved() { unsaved = false; render(); },
      set(input, result) {
        rows = fromSnapshot(input, result).map(({index_kg_co2e_m3_mpa, ...test}) =>
          ({...test, matches_recipe:test.matches_recipe === true}));
        unsaved = false;
        review.clear();
        render();
      },
      recipeChanged() {
        if (!rows.length) return;
        for (const row of rows) {
          row.matches_recipe = false;
          review.add(row);
        }
        unsaved = true;
        render();
      },
    };
  }
  return {create};
})();
