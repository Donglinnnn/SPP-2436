/* Exercise the builder's actual parameter and migration handlers without a browser. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.resolve(__dirname, '../frontend/static/workspace.js'), 'utf8');
const builder = source.slice(0, source.indexOf("document.addEventListener('click',event=>"));

function openSorting(saved) {
  const form = {};
  const buttons = {};
  const document = {querySelector(selector) {
    if (selector === '#paramForm') return form;
    if (selector === '#paramStatus') return {classList:{toggle(){}}};
    if (selector === '#paramTitle') return {};
    if (['#saveLocalInputs', '#updateSorting'].includes(selector)) {
      return {addEventListener(_, handler) {buttons[selector] = handler;}};
    }
    return null;
  }};
  const sandbox = vm.createContext({document, ScmLca:{}, saved});
  vm.runInContext(builder + `
    let preserveDraft = false;
    schema = {processes:{Sorting:{parameters:{
      inventory_id:{default:'current-test-id'}, inventory_basis:{default:'processed_input'}
    }}}};
    state.current = 'Sorting';
    state.selected = ['Sorting'];
    state.parameters.Sorting = Object.entries(saved).map(([parameter_code,value])=>({parameter_code,value}));
    changed = () => { state.revision++; };
    renderForm();
  `, sandbox);
  const values = () => Object.fromEntries(vm.runInContext(
    "parametersForRequest('Sorting',state.parameters.Sorting).map(r=>[r.parameter_code,r.value])", sandbox));
  return {form, buttons, values};
}

test('new Sorting uses the current inventory identifier and feed basis without editable coefficients', () => {
  const {form, values} = openSorting({input_mass_kg:'10',output_mass_kg:'8'});
  assert.match(form.innerHTML, /Per kg of feed/);
  assert.doesNotMatch(form.innerHTML, /target_output|data-parameter-code="inventory_basis"/);
  assert.equal(values().inventory_id, 'current-test-id');
  assert.equal(values().inventory_basis, 'processed_input');
});

test('older Sorting keeps its original settings until the user accepts the feed basis', () => {
  const saved = {input_mass_kg:'10', output_mass_kg:'8', allocation_method:'mass',
    inventory_id:'cycle2-sorting-v1', inventory_basis:'target_output'};
  const {form, buttons, values} = openSorting(saved);
  assert.deepEqual(values(), saved);
  assert.match(form.innerHTML, /older Sorting inventory/);
  buttons['#updateSorting']();
  assert.deepEqual(values(), {...saved, inventory_id:'current-test-id', inventory_basis:'processed_input'});
  assert.doesNotMatch(form.innerHTML, /older Sorting inventory/);
});
