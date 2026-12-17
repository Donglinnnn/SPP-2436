/* Background selections belong to the pathway, not to individual process forms. */
const ScmLca = (() => {
  const $ = id => document.getElementById(id);
  const keys = ['waste_to_process'];
  const pairedEnergyVersion = 'paired-energy-2026-12-v3';
  const previousEnergyVersion = 'paired-energy-2026-10-v2';
  const inputDefaultsVersion = 'carbonation-route-specific-fill-2026-10-v5';
  let catalogue = null, settings = {}, onChange = () => {}, started = false, carbonationSelected = false;
  const savedSwissE2 = () => settings.energy_scenario_version === previousEnergyVersion
    && settings.electricity_scenario === 'E2';
  const clone = value => JSON.parse(JSON.stringify(value));
  const option = (text, value) => new Option(text, value);
  const sourceCreditPolicy = () => ({mode:'source_avoided_once', credit_owner:'this_route',
    counterfactual:'source_release_without_capture',
    source_product_accounting:'reference_emissions_unchanged', supply_credit:'not_included'});
  function sourceLabel(r) { return `${r.name} · ${r.location}`; }
  const hasIndependentEnergySettings = value => ['electricity_code','heat_code','electricity_source','heat_source','heat_market']
    .some(key => Object.hasOwn(value || {}, key));
  const isCurrentSettings = value => [pairedEnergyVersion, previousEnergyVersion].includes(value?.energy_scenario_version)
    && value?.input_defaults_version === inputDefaultsVersion
    && ['E0','E1','E2'].includes(value?.electricity_scenario || 'E0')
    && ['C0','C1','C2'].includes(value?.co2_source || 'C0')
    && !Object.hasOwn(value, 'co2_supply_factor')
    && !Object.hasOwn(value?.transport || {}, 'scm_to_mix')
    && !hasIndependentEnergySettings(value);
  function fillSources() {
    if (!catalogue) return;
    const scenarios = catalogue.energy_scenarios || catalogue.electricity_scenarios || [];
    const selected = scenarios.some(r => r.code === settings.electricity_scenario)
      ? settings.electricity_scenario : 'E0';
    const shortLabels = {
      E0: 'E0 · Grid electricity + natural-gas heat',
      E1: 'E1 · German lignite + non-natural-gas heat',
      E2: 'E2 · German onshore wind + future heat'
    };
    const energyField = $('electricitySource');
    energyField.replaceChildren(...scenarios.map(r => option(shortLabels[r.code] || r.label, r.code)));
    if (savedSwissE2()) {
      // Selecting the new E2 explicitly must fire a change event even for a saved E2.
      const saved = option('Saved E2 · Swiss renewable electricity + future heat', 'saved-E2-CH');
      saved.disabled = true;
      energyField.prepend(saved);
      energyField.value = saved.value;
    } else {
      energyField.value = selected;
    }
    if (catalogue.background_available === false) {
      $('electricitySource').disabled = true;
      $('wastewaterSource').replaceChildren(option(settings.wastewater_code ? 'Saved selection' : 'Framework default', settings.wastewater_code || ''));
      keys.forEach(key => {
        $(key + 'Enabled').disabled = true;
        $(key + 'Distance').disabled = true;
        $(key + 'Source').replaceChildren(option('Local database required', settings.transport?.[key]?.activity_code || ''));
      });
      return;
    }
    $('electricitySource').disabled = false;
    const wastewater = catalogue.wastewater || [];
    const defaultWastewater = wastewater.find(r => r.code === catalogue.defaults.wastewater_code);
    const wastewaterCode = settings.wastewater_code ?? '';
    const wastewaterField = $('wastewaterSource');
    wastewaterField.replaceChildren(
      option(defaultWastewater ? `Default · ${sourceLabel(defaultWastewater)}` : 'Framework default', ''),
      ...wastewater.map(r => option(sourceLabel(r), r.code)));
    if (wastewaterCode && !wastewater.some(r => r.code === wastewaterCode))
      wastewaterField.prepend(option('Saved wastewater unavailable — choose again', wastewaterCode));
    wastewaterField.value = wastewaterCode;
    wastewaterField.disabled = false;
    keys.forEach(key => {
      const field = $(key + 'Source');
      const transportCode = settings.transport?.[key]?.activity_code ?? catalogue.defaults.transport_code;
      field.replaceChildren(...catalogue.transport.map(r => option(sourceLabel(r), r.code)));
      if (!catalogue.transport.some(r => r.code === transportCode)) field.prepend(option('Saved freight unavailable — choose again', transportCode));
      field.value = transportCode; field.disabled = false;
    });
  }
  function render() {
    $('lcaCo2SourceField').hidden = !carbonationSelected;
    $('lcaCo2Source').value = settings.co2_source || 'C0';
    const accountingMode = settings.carbon_accounting?.mode || 'legacy_release_minus_storage';
    const sourceCredit = ['source_avoided_once', 'c0_source_avoided_once'].includes(accountingMode);
    $('lcaCarbonAccountingField').hidden = !carbonationSelected;
    // Display historical C0 inputs without changing their saved declarations.
    $('lcaCarbonAccounting').value = sourceCredit ? 'source_avoided_once' : accountingMode;
    $('lcaCarbonAccountingNote').textContent = accountingMode === 'c0_source_avoided_once'
      ? 'Saved C0 scenario: source release without capture, with the credit assigned to this route once. Changing the source or accounting choice applies the common scenario for C0, C1 and C2.'
      : sourceCredit
      ? 'Common scenario for C0, C1 and C2: without capture, the supplied CO₂ would be emitted at its source. The source main product keeps its reference emissions account; the supply inventory excludes this credit. This route receives the credit once. These are modelling assumptions.'
      : accountingMode === 'no_additional_source_credit'
        ? 'Includes supply and process emissions, with no added source-avoidance credit. Product retention is reported separately.'
        : 'Reproduces the original release-minus-retention calculation. This setting is retained for existing projects.';
    keys.forEach(key => {
      const leg = settings.transport?.[key] || {};
      $(key + 'Enabled').checked = leg.enabled === true;
      $(key + 'Fields').hidden = !leg.enabled;
      $(key + 'Distance').value = leg.distance_km ?? '';
      document.querySelector(`[data-transport="${key}"]`).classList.toggle('included', !!leg.enabled);
    });
    fillSources();
    if (catalogue) {
      const offline = catalogue.background_available === false;
      const status = $('lcaCatalogueStatus');
      status.hidden = !offline && !savedSwissE2();
      if (offline) status.textContent = 'Foreground inventory only. GWP calculations require local ecoinvent.';
      else if (savedSwissE2()) status.textContent = 'This project used Swiss renewable electricity. Select an energy scenario before recalculating GWP.';
    }
  }
  function setSettings(value) {
    if (!isCurrentSettings(value)) throw new Error('This saved route uses an incompatible model. Start a new project.');
    settings = clone(value || {});
    if (started) render();
  }
  function setCarbonationSelected(selected) {
    carbonationSelected = !!selected;
    render();
  }
  function getSettings() {
    const value = clone(settings);
    delete value.model_version;
    if (!value.electricity_scenario) value.electricity_scenario = 'E0';
    if (carbonationSelected) {
      if (!value.co2_source) value.co2_source = 'C0';
    } else {
      delete value.co2_source;
    }
    return value;
  }
  function readInputs() {
    settings.transport ||= {};
    keys.forEach(key => {
      const previous = settings.transport[key] || {};
      settings.transport[key] = {enabled: $(key + 'Enabled').checked,
        distance_km: $(key + 'Distance').value, moisture_percent: 0,
        activity_code: $(key + 'Source').value || previous.activity_code || catalogue?.defaults.transport_code};
    });
  }
  async function init(callback) {
    onChange = callback; started = true; render();
    $('electricitySource').addEventListener('change', () => {
      const choice = $('electricitySource').value;
      if (!['E0', 'E1', 'E2'].includes(choice)) return;
      settings.electricity_scenario = choice;
      settings.energy_scenario_version = pairedEnergyVersion;
      render(); onChange();
    });
    $('wastewaterSource').addEventListener('change', () => {
      const code = $('wastewaterSource').value;
      if (code) settings.wastewater_code = code;
      else delete settings.wastewater_code;
      render(); onChange();
    });
    $('lcaCo2Source').addEventListener('change', () => {
      if (settings.carbon_accounting?.mode === 'c0_source_avoided_once')
        settings.carbon_accounting = sourceCreditPolicy();
      settings.co2_source = $('lcaCo2Source').value;
      render(); onChange();
    });
    $('lcaCarbonAccounting').addEventListener('change', () => {
      const mode = $('lcaCarbonAccounting').value;
      if (mode === 'source_avoided_once') {
        settings.carbon_accounting = sourceCreditPolicy();
      } else {
        settings.carbon_accounting = {mode};
      }
      render(); onChange();
    });
    keys.forEach(key => {
      $(key + 'Enabled').addEventListener('change', () => { readInputs(); render(); onChange(); });
      $(key + 'Distance').addEventListener('input', () => { readInputs(); onChange(); });
      $(key + 'Source').addEventListener('change', () => { readInputs(); onChange(); });
    });
    try {
      const response = await fetch('/api/v1/lca-schema'); const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Background catalogue unavailable');
      catalogue = data; render();
    } catch (error) {
      $('lcaCatalogueStatus').hidden = false;
      $('lcaCatalogueStatus').textContent = error.message + ' No placeholder impact factors will be used.';
    }
  }
  return {init, setSettings, setCarbonationSelected, getSettings,
          foregroundOnly: () => catalogue?.background_available === false,
          isCurrentSettings, hasIndependentEnergySettings, pairedEnergyVersion, inputDefaultsVersion};
})();
