/* Run with Node; no DOM library, network, browser storage or database is used. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const frontend = path.resolve(__dirname, '../frontend/static');
const panelSource = fs.readFileSync(path.join(frontend, 'lca-panel.js'), 'utf8');
const resultSource = fs.readFileSync(path.join(frontend, 'lca-results.js'), 'utf8');
const workspaceSource = fs.readFileSync(path.join(frontend, 'workspace.js'), 'utf8');
const initialState = workspaceSource.match(/^const state = .+;$/m)?.[0];
const changedFunction = workspaceSource.match(/function changed\(\)\s*\{[\s\S]*?\n\}/)?.[0];
assert.ok(initialState && changedFunction, 'Load the actual workspace defaults and invalidation callback');

const NO_CREDIT = 'no_additional_source_credit';
const LEGACY = 'legacy_release_minus_storage';
const OLD_C0 = 'c0_source_avoided_once';
const SOURCE_ONCE = 'source_avoided_once';
const SOURCE_POLICY = {
  mode: SOURCE_ONCE,
  credit_owner: 'this_route',
  counterfactual: 'source_release_without_capture',
  source_product_accounting: 'reference_emissions_unchanged',
  supply_credit: 'not_included',
};
const plain = value => JSON.parse(JSON.stringify(value));

test('a saved zero-heat case is distinct from an incomplete custom heat entry', () => {
  const definition = workspaceSource.match(/function hasDisabledReactionHeat\([^]*?\n\}/)?.[0];
  assert.ok(definition);
  const disabled = vm.runInNewContext(definition + '\nhasDisabledReactionHeat');
  const zero = {reaction_heat_kj_per_mol_co2: 0, reaction_heat_utilization_factor: 0};
  assert.equal(disabled(zero), true);
  assert.equal(disabled({...zero, reaction_heat_utilization_factor: 1}), false);
  assert.equal(disabled({...zero, reaction_phase: 'a_phase'}), false);
  assert.equal(disabled({...zero, reaction_heat_kj_per_mol_co2: 200}), false);
  assert.equal(disabled(undefined), false);
});

class Element {
  constructor(value = '') {
    this.value = value;
    this.options = [];
    this.events = new Map();
    this.disabled = false;
    this.hidden = false;
    this.checked = false;
    this.textContent = '';
    this.classList = {toggle() {}};
  }
  addEventListener(name, callback) {
    this.events.set(name, [...(this.events.get(name) || []), callback]);
  }
  emit(name) {
    for (const callback of this.events.get(name) || []) callback({target: this});
  }
  querySelector(selector) {
    const value = selector.match(/^\[value="([^"]+)"\]$/)?.[1];
    return this.options.find(option => option.value === value) || null;
  }
  replaceChildren(...options) { this.options = options; }
  prepend(option) { this.options.unshift(option); }
}

function harness(backgroundAvailable = true) {
  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  element('lcaCo2Source').options = ['C0', 'C1', 'C2'].map(value => new Element(value));
  element('lcaCarbonAccounting').options = [NO_CREDIT, SOURCE_ONCE, LEGACY].map(value => new Element(value));
  const context = vm.createContext({
    document: {getElementById: element, querySelector: element},
    Option: class { constructor(text, value) { this.text = text; this.value = value; } },
    fetch: async () => ({ok: true, json: async () => ({
      background_available: backgroundAvailable,
      energy_scenarios: ['E0', 'E1', 'E2'].map(code => ({code, label: code})),
      defaults: {transport_code: 'synthetic-freight', wastewater_code: 'average-wastewater'},
      wastewater: [
        {code: 'average-wastewater', name: 'Average wastewater', location: 'Europe'},
        {code: 'paper-wastewater', name: 'Concrete production wastewater', location: 'RoW'},
      ],
      transport: [{code: 'synthetic-freight', name: 'Synthetic freight', location: 'XX'}]
    })}),
    // The real changed() callback runs, with rendering and timer effects stubbed.
    saveForm() {}, renderFlow() {}, renderCounts() {}, persistDraft() {},
    clearTimeout() {}, setTimeout() { return 1; },
    qs: selector => element(selector.replace(/^#/, '')), qsa: () => [],
    draftTimer: null, lastCalculation: {response: {ok: true}}, lastCalculationRevision: 0,
    esc: value => String(value ?? '').replace(/[&<>"']/g,
      character => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[character])),
    format: value => String(value),
  });
  vm.runInContext(panelSource, context, {filename: 'lca-panel.js'});
  vm.runInContext(initialState + '\n' + changedFunction, context, {filename: 'workspace-excerpts.js'});
  vm.runInContext(resultSource, context, {filename: 'lca-results.js'});
  return {
    context, element,
    panel: vm.runInContext('ScmLca', context),
    state: vm.runInContext('state', context),
    changed: vm.runInContext('changed', context),
    render: result => context.renderLcaResults(result),
  };
}

test('new energy options name the German sources and preserve the heat choices', async () => {
  const ui = harness();
  ui.panel.setSettings(ui.state.lcaSettings);
  await ui.panel.init(ui.changed);
  const field = ui.element('electricitySource');
  assert.equal(field.value, 'E0');
  assert.equal(ui.panel.getSettings().energy_scenario_version, 'paired-energy-2026-12-v3');
  assert.match(field.querySelector('[value="E1"]').text, /German lignite.*non-natural-gas heat/);
  assert.match(field.querySelector('[value="E2"]').text, /German onshore wind.*future heat/);
  for (const code of ['E0', 'E1']) {
    const saved = {...plain(ui.state.lcaSettings), energy_scenario_version: 'paired-energy-2026-10-v2',
      electricity_scenario: code};
    ui.panel.setSettings(saved);
    assert.equal(field.value, code);
    assert.deepEqual(plain(ui.panel.getSettings()), saved);
    assert.equal(ui.element('lcaCatalogueStatus').hidden, true);
  }
});

test('a saved Swiss E2 stays distinct until an energy option is selected explicitly', async () => {
  for (const next of ['E0', 'E1', 'E2']) {
    const ui = harness();
    const saved = {...plain(ui.state.lcaSettings), energy_scenario_version: 'paired-energy-2026-10-v2',
      electricity_scenario: 'E2'};
    ui.panel.setSettings(saved);
    await ui.panel.init(ui.changed);
    const field = ui.element('electricitySource');
    const status = ui.element('lcaCatalogueStatus');
    assert.notEqual(field.value, 'E2');
    const previous = field.options.find(o => o.value === field.value);
    assert.match(previous.text, /Swiss renewable/);
    assert.equal(previous.disabled, true);
    assert.equal(status.hidden, false);
    assert.match(status.textContent, /Select an energy scenario/);
    assert.deepEqual(plain(ui.panel.getSettings()), saved);
    assert.equal(ui.state.revision, 0);
    field.value = next;
    field.emit('change');
    assert.equal(field.value, next);
    assert.equal(field.options.length, 3);
    assert.equal(status.hidden, true);
    assert.equal(ui.state.revision, 1);
    assert.deepEqual(plain(ui.panel.getSettings()), {...saved, electricity_scenario: next,
      energy_scenario_version: 'paired-energy-2026-12-v3'});
  }
});

test('offline Swiss E2 remains visible without changing the saved scenario', async () => {
  const ui = harness(false);
  const saved = {...plain(ui.state.lcaSettings), energy_scenario_version: 'paired-energy-2026-10-v2',
    electricity_scenario: 'E2'};
  ui.panel.setSettings(saved);
  await ui.panel.init(ui.changed);
  const field = ui.element('electricitySource');
  assert.equal(field.disabled, true);
  assert.match(field.options.find(o => o.value === field.value).text, /Swiss renewable/);
  assert.match(ui.element('lcaCatalogueStatus').textContent, /Foreground inventory only/);
  assert.deepEqual(plain(ui.panel.getSettings()), saved);
});

test('new no-credit default survives a draft saved before Carbonation is selected', async () => {
  const first = harness();
  first.panel.setSettings(first.state.lcaSettings);
  await first.panel.init(first.changed);
  first.panel.setCarbonationSelected(false);
  const saved = plain(first.panel.getSettings());
  assert.equal(saved.carbon_accounting.mode, NO_CREDIT);
  assert.equal(Object.hasOwn(saved, 'co2_source'), false);

  const reopened = harness();
  reopened.panel.setSettings(saved);
  await reopened.panel.init(reopened.changed);
  reopened.panel.setCarbonationSelected(true);
  assert.equal(reopened.element('lcaCarbonAccounting').value, NO_CREDIT);
  assert.equal(reopened.panel.getSettings().carbon_accounting.mode, NO_CREDIT);
  assert.equal(reopened.panel.getSettings().co2_source, 'C0');
});

test('an old draft without an accounting choice remains legacy and is not rewritten', async () => {
  const ui = harness();
  const saved = plain(ui.state.lcaSettings);
  delete saved.carbon_accounting;
  ui.panel.setSettings(saved);
  await ui.panel.init(ui.changed);
  ui.panel.setCarbonationSelected(true);
  assert.equal(ui.element('lcaCarbonAccounting').value, LEGACY);
  assert.equal(Object.hasOwn(ui.panel.getSettings(), 'carbon_accounting'), false);
  assert.equal(ui.state.revision, 0, 'Merely restoring a historical choice is not an edit');
});

test('one declared accounting rule applies to all three independent source choices', async () => {
  const ui = harness();
  ui.panel.setSettings({...plain(ui.state.lcaSettings), co2_source: 'C1'});
  await ui.panel.init(ui.changed);
  ui.panel.setCarbonationSelected(true);
  const policy = ui.element('lcaCarbonAccounting');
  const source = ui.element('lcaCo2Source');
  assert.equal(policy.querySelector(`[value="${SOURCE_ONCE}"]`).disabled, false);
  policy.value = SOURCE_ONCE;
  policy.emit('change');
  assert.deepEqual(plain(ui.panel.getSettings().carbon_accounting), SOURCE_POLICY);
  assert.equal(ui.panel.getSettings().co2_source, 'C1', 'Accounting choice does not rewrite supply choice');
  assert.equal(ui.state.revision, 1);

  for (const selected of ['C0', 'C2', 'C1']) {
    assert.equal(source.options.find(option => option.value === selected).disabled, false);
    ui.context.lastCalculationRevision = ui.state.revision;
    ui.element('downloadResult').disabled = false;
    source.value = selected;
    source.emit('change');
    assert.equal(ui.panel.getSettings().co2_source, selected);
    assert.deepEqual(plain(ui.panel.getSettings().carbon_accounting), SOURCE_POLICY,
      'Changing the physical supply retains the complete accounting declaration');
    assert.equal(policy.value, SOURCE_ONCE);
    assert.equal(ui.state.revision, ui.context.lastCalculationRevision + 1);
    assert.equal(ui.element('downloadResult').disabled, true);
    assert.equal(ui.element('resultCount').textContent, '↻');
  }
});

test('old C0 records remain unchanged on load and upgrade only after a source edit', async () => {
  const ui = harness();
  const historical = {mode: OLD_C0, credit_owner: 'this_route', counterfactual: 'source_release_without_capture'};
  ui.panel.setSettings({...plain(ui.state.lcaSettings), co2_source: 'C0', carbon_accounting: historical});
  await ui.panel.init(ui.changed);
  ui.panel.setCarbonationSelected(true);
  assert.equal(ui.element('lcaCarbonAccounting').value, SOURCE_ONCE);
  assert.deepEqual(plain(ui.panel.getSettings().carbon_accounting), historical);
  assert.equal(ui.state.revision, 0, 'Opening a historical project is not a migration');

  const source = ui.element('lcaCo2Source');
  assert.equal(source.options.find(option => option.value === 'C2').disabled, false);
  source.value = 'C2';
  source.emit('change');
  assert.equal(ui.panel.getSettings().co2_source, 'C2');
  assert.deepEqual(plain(ui.panel.getSettings().carbon_accounting), SOURCE_POLICY);
  assert.equal(ui.state.revision, 1);
  assert.equal(ui.element('downloadResult').disabled, true);
});

test('editing the historical C0 accounting selection writes the complete generic declaration', async () => {
  const ui = harness();
  ui.panel.setSettings({...plain(ui.state.lcaSettings), co2_source: 'C0',
    carbon_accounting: {mode: OLD_C0, credit_owner: 'this_route', counterfactual: 'source_release_without_capture'}});
  await ui.panel.init(ui.changed);
  ui.panel.setCarbonationSelected(true);
  const policy = ui.element('lcaCarbonAccounting');
  policy.value = NO_CREDIT;
  policy.emit('change');
  assert.deepEqual(plain(ui.panel.getSettings().carbon_accounting), {mode: NO_CREDIT});
  policy.value = SOURCE_ONCE;
  policy.emit('change');
  assert.deepEqual(plain(ui.panel.getSettings().carbon_accounting), SOURCE_POLICY);
  assert.equal(ui.panel.getSettings().co2_source, 'C0');
  assert.equal(ui.state.revision, 2);
});

function resultFixture(mode = SOURCE_ONCE, source = 'C0') {
  // This is the backend contract: climate contributions are per kg; explicit
  // physical_* masses and gwp_kg_co2e already refer to the requested 3 kg FU.
  const sourceCredit = mode === SOURCE_ONCE || mode === OLD_C0;
  const total = sourceCredit ? -.03 : .17;
  return {lca: {
    functional_unit_kg: 3, gwp_kg_co2e_kg: total, gwp_kg_co2e: total * 3,
    co2_source: source, carbon_accounting: mode === SOURCE_ONCE ? {...SOURCE_POLICY} : {mode},
    before_source_credit_gwp_kg_co2e_kg: .17,
    source_avoided_credit_gwp_kg_co2e_kg: sourceCredit ? -.2 : 0,
    legacy_retention_credit_gwp_kg_co2e_kg: 0,
    physical_co2_functional_unit_kg: 3,
    physical_co2_makeup_kg: .6, physical_co2_released_kg: .06, physical_co2_retained_kg: .54,
    transport: [], process_contributions: [{process_name: 'Carbonation', gwp: total}],
    contributions: [
      {flow: 'electricity_kwh', amount: 1, gwp: .1},
      {flow: 'co2_makeup_kg', amount: .2, gwp: .05},
      {flow: 'co2_emitted_kg', amount: .02, gwp: .02},
      ...(sourceCredit ? [{flow: 'co2_source_avoided_emission_kg', amount: .2, gwp: -.2}] : []),
    ],
  }};
}

function expectLedger(html, label, value) {
  assert.ok(html.includes(`<th scope="row">${label}</th><td>${value}</td>`),
    `Expected ${label} = ${value} on the selected functional unit`);
}

for (const source of ['C0', 'C1', 'C2']) test(`3 kg ${source} result uses its actual source and scales climate values once`, () => {
  const html = harness().render(resultFixture(SOURCE_ONCE, source));
  assert.ok(html.includes('<div class="lca-total">-0.0900 <span>kg CO₂e</span>'));
  assert.ok(html.includes('-0.0300 kg CO₂e/kg'));
  expectLedger(html, 'Process and supply burdens', '+0.450000');
  expectLedger(html, 'CO₂ released', '+0.060000');
  expectLedger(html, 'Before source credit', '+0.510000');
  expectLedger(html, `Avoided source emissions · ${source}`, '-0.600000');
  expectLedger(html, `Balance with ${source} source credit`, '-0.090000');
  assert.ok(html.includes('<span>External CO₂ supplied</span><strong>0.6 <small>kg CO₂</small>'));
  assert.ok(html.includes('<span>CO₂ released</span><strong>0.06 <small>kg CO₂</small>'));
  assert.ok(html.includes('<span>CO₂ retained at process outlet</span><strong>0.54 <small>kg CO₂</small>'));
  assert.equal(html.includes('Retained CO₂ · original paper credit'), false);
  if (source !== 'C0') {
    assert.equal(html.includes('C0 scenario balance'), false);
    assert.equal(html.includes('Avoided source emissions · C0'), false);
    assert.equal(html.includes('Balance with C0 source credit'), false);
  }
});

test('no-credit output still displays physical retention without a negative retention row', () => {
  const html = harness().render(resultFixture(NO_CREDIT, 'C2'));
  expectLedger(html, 'Before source credit', '+0.510000');
  expectLedger(html, 'Avoided source emissions · C2', '0.000000');
  expectLedger(html, 'Total without additional source credit', '+0.510000');
  assert.ok(html.includes('<span>CO₂ retained at process outlet</span><strong>0.54 <small>kg CO₂</small>'));
  assert.equal(html.includes('Retained CO₂ · original paper credit'), false);
});

test('historical C0 result still displays the correct source-credit ledger', () => {
  const html = harness().render(resultFixture(OLD_C0, 'C0'));
  expectLedger(html, 'Avoided source emissions · C0', '-0.600000');
  expectLedger(html, 'Balance with C0 source credit', '-0.090000');
  assert.equal(html.includes('Retained CO₂ · original paper credit'), false);
});

test('wastewater selection survives reopening and invalidates the previous result', async () => {
  const first = harness();
  first.panel.setSettings(first.state.lcaSettings);
  await first.panel.init(first.changed);
  assert.equal(first.element('wastewaterSource').value, '');
  assert.equal(Object.hasOwn(first.panel.getSettings(), 'wastewater_code'), false);
  first.element('wastewaterSource').value = 'paper-wastewater';
  first.element('wastewaterSource').emit('change');
  assert.equal(first.state.revision, first.context.lastCalculationRevision + 1);
  assert.equal(first.element('downloadResult').disabled, true);
  assert.equal(first.element('resultCount').textContent, '↻');
  const saved = plain(first.panel.getSettings());
  assert.equal(saved.wastewater_code, 'paper-wastewater');
  const reopened = harness();
  reopened.panel.setSettings(saved);
  await reopened.panel.init(reopened.changed);
  assert.equal(reopened.element('wastewaterSource').value, 'paper-wastewater');
  assert.equal(reopened.panel.getSettings().wastewater_code, 'paper-wastewater');
  reopened.element('wastewaterSource').value = '';
  reopened.element('wastewaterSource').emit('change');
  assert.equal(Object.hasOwn(reopened.panel.getSettings(), 'wastewater_code'), false);
});

test('an unavailable saved wastewater choice is shown without silent substitution', async () => {
  const ui = harness();
  ui.panel.setSettings({...plain(ui.state.lcaSettings), wastewater_code: 'unavailable'});
  await ui.panel.init(ui.changed);
  assert.equal(ui.element('wastewaterSource').value, 'unavailable');
  assert.ok(ui.element('wastewaterSource').options.some(r => r.text.includes('unavailable')));
  assert.equal(ui.panel.getSettings().wastewater_code, 'unavailable');
});
