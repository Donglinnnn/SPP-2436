/* Descriptions accompany a run; they never supply numeric process parameters. */
window.ScmBoundary = (() => {
  const defaults = [
    {key:'material_form', label:'Material form', required:true},
    {key:'particle_size', label:'Particle size', required:false},
    {key:'moisture_condition', label:'Moisture condition', required:false},
    {key:'entry_state', label:'Additional description', required:false}
  ];
  const legacyLabels = {pre_entry_processing:'Pre-entry processing and exclusions', boundary_source:'Source or assumption'};
  const formLabels = {powder:'Powder', granules:'Granules', pieces:'Bulk pieces', paste:'Paste', slurry:'Slurry', other:'Other'};
  let fields = defaults, retained = {}, serial = 0;
  const escape = value => String(value ?? '').replace(/[&<>"']/g,
    c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const input = key => document.querySelector(`[data-boundary-field="${key}"]`);
  const rows = () => [...document.querySelectorAll('#characterizationRows [data-characterization-row]')];
  // Keep the citation with its saved row, even if an earlier row is removed.
  const citations = new WeakMap();
  function configure(schema) {
    const definitions = schema?.boundary?.material_fields;
    if (!definitions) return;
    fields = defaults.map(field => {
      const definition = Array.isArray(definitions)
        ? definitions.find(row => (row.key || row.name || row.code) === field.key)
        : definitions[field.key];
      return {...field, label: typeof definition === 'string' ? definition : definition?.label || field.label,
        required: typeof definition?.required === 'boolean' ? definition.required : field.required};
    });
  }
  function read() {
    return {...retained, ...Object.fromEntries(fields.map(field => [field.key, input(field.key)?.value || ''])),
      characterizations:rows().map(row => {
        const method = row.querySelector('[data-characterization-field="method"]').value;
        const result = row.querySelector('[data-characterization-field="result"]').value;
        const saved = citations.get(row);
        return {method, result, reference: saved?.method === method ? saved.reference : ''};
      })};
  }
  function addCharacterization(record = {}, focus = false) {
    const host = document.querySelector('#characterizationRows');
    if (!host) return;
    const id = 'characterization-' + (++serial);
    const row = document.createElement('div');
    row.className = 'characterization-record';
    row.setAttribute('data-characterization-row', '');
    if (record.reference) citations.set(row, {method:record.method, reference:record.reference});
    row.innerHTML = '<div class="characterization-row-heading"><span>Entry material characterization</span><button type="button" class="text-button" data-remove-characterization>Remove</button></div>' +
      '<div class="characterization-fields"><label class="full-width" for="' + id + '-method">Method<input id="' + id + '-method" data-characterization-field="method" list="characterizationMethods" placeholder="e.g. TGA, XRD, XRF" value="' + escape(record.method) + '"></label>' +
      '<label class="full-width" for="' + id + '-result">Result<textarea id="' + id + '-result" data-characterization-field="result" rows="2" placeholder="Value with units, or a description">' + escape(record.result) + '</textarea></label></div>';
    host.append(row);
    if (focus) row.querySelector('[data-characterization-field="method"]').focus();
  }
  function write(material = {}) {
    retained = Object.fromEntries(Object.keys(legacyLabels).map(key => [key, typeof material[key] === 'string' ? material[key] : '']));
    fields.forEach(field => {
      const element = input(field.key);
      if (!element) return;
      const value = typeof material[field.key] === 'string' ? material[field.key] : '';
      if (field.key === 'material_form' && value && ![...element.options].some(option => option.value === value)) {
        const option = document.createElement('option');
        option.value = value; option.textContent = value; element.append(option);
      }
      element.value = value;
      element.removeAttribute('aria-invalid');
    });
    document.querySelector('#characterizationRows')?.replaceChildren();
    if (Array.isArray(material.characterizations)) material.characterizations.forEach(record => addCharacterization(record));
  }
  function missing(material = read()) {
    const empty = fields.filter(field => field.required && (typeof material[field.key] !== 'string' || !material[field.key].trim()));
    (material.characterizations || []).forEach((row, index) => {
      ['method','result'].forEach(key => {
        if (typeof row[key] !== 'string' || !row[key].trim()) empty.push({row:index, key, label:'Characterization ' + (index + 1) + ': ' + key});
      });
    });
    return empty;
  }
  function validate(material = read()) {
    const empty = missing(material);
    document.querySelectorAll('[data-boundary-field], [data-characterization-field]').forEach(element => element.removeAttribute('aria-invalid'));
    const elementFor = field => field.row === undefined ? input(field.key) : rows()[field.row]?.querySelector(`[data-characterization-field="${field.key}"]`);
    empty.forEach(field => elementFor(field)?.setAttribute('aria-invalid', 'true'));
    if (empty.length) elementFor(empty[0])?.focus();
    return empty.length ? 'Complete the material information: ' + empty.map(field => field.label).join('; ') + '.' : '';
  }
  function recipeScope(record, fallback) {
    const d = record.declared || {}, c = record.computed;
    const entry = [formLabels[d.material_form] || d.material_form, d.particle_size,
      d.moisture_condition, d.entry_state].filter(Boolean).join(' · ');
    const row = (label, text) => text ? '<dt>' + escape(label) + '</dt><dd>' + escape(text) + '</dd>' : '';
    const start = '<dl class="scm-scope">' + row('Entry', entry);
    // Older saved items may have only the original text summary.
    if (!Array.isArray(c?.processes) || !c.output || !c.transport) return start + '</dl>' + fallback;
    const output = c.output;
    const basis = output.functional_unit_kg + (output.basis === 'dry_final_product' ? ' kg dry mass' : ' kg');
    const outputText = [output.reference_product, basis].filter(Boolean).join(' · ');
    const {feedstock_to_process: feed, co2_supply: supply, scm_to_recipe: delivery} = c.transport;
    const transport = [];
    if (feed?.status === 'included') {
      transport.push('Inbound freight included' + (feed.distance_km != null ? ' (' + feed.distance_km + ' km)' : ''));
    } else if (feed?.status === 'excluded') transport.push('Inbound freight excluded');
    if (delivery?.status === 'outside_scm_stage') transport.push('SCM delivery set in this recipe');
    const freight = {explicit_common_freight:'includes CO₂ transport', provider_inventory_only:'transport as modelled by the provider'};
    const co2 = supply?.status === 'included'
      ? [supply.source || 'Included', freight[supply.freight_scope]].filter(Boolean).join(' · ') : '';
    const labels = {solid_reject_treatment:'solid reject treatment', use:'use phase', end_of_life:'end of life'};
    const exclusions = (c.model_exclusions || []).map(k => labels[k] || k);
    if (c.feedstock_burdens?.rule === 'excluded waste burden') exclusions.unshift('Previous-life burdens');
    return start + row('Processes', c.processes.map(p => p.process_name).join(' → ')) +
      row('Output', outputText) + row('Transport', transport.join(' · ')) +
      row('CO₂ supply', co2) + row('Excluded', exclusions.join(', ')) + '</dl>';
  }
  function render(record, {title = 'Input material and calculated scope', declarations = true, card = true, preview = false} = {}) {
    if (!record) return '<p class="boundary-help">Entry material and scope were not recorded for this result.</p>';
    const declared = record.declared || {};
    const descriptions = declarations ? '<dl class="boundary-descriptions">' + fields.filter(field => declared[field.key]).map(field => {
      const value = field.key === 'material_form' ? formLabels[declared[field.key]] || declared[field.key] : declared[field.key];
      return '<div><dt>' + escape(field.label) + '</dt><dd>' + escape(value) + '</dd></div>';
    }).join('') + '</dl>' : '';
    const characterizations = declarations && Array.isArray(declared.characterizations) && declared.characterizations.length
      ? '<div class="boundary-characterizations"><h4>Entry material characterization</h4>' + declared.characterizations.map(row =>
        '<dl class="boundary-descriptions"><div><dt>' + escape(row.method || 'Method not recorded') + '</dt><dd>' + escape(row.result || 'Result not recorded') +
        (row.reference ? '<small class="characterization-reference">' + escape(row.reference) + '</small>' : '') + '</dd></div></dl>'
      ).join('') + '</div>' : '';
    const legacy = declarations ? Object.entries(legacyLabels).filter(([key]) => declared[key]).map(([key,label]) =>
      '<div><dt>' + escape(label) + '</dt><dd>' + escape(declared[key]) + '</dd></div>').join('') : '';
    const retainedDetails = legacy ? '<details class="boundary-legacy"><summary>Previously recorded boundary and source</summary><dl class="boundary-descriptions">' + legacy + '</dl></details>' : '';
    const summary = Array.isArray(record.summary) ? record.summary : [];
    const scope = '<ul class="boundary-scope">' + summary.map(text => '<li>' + escape(text) + '</li>').join('') + '</ul>';
    if (preview) {
      const extra = legacy ? '<details><summary>Preparation and sources</summary><dl class="boundary-descriptions">' + legacy + '</dl></details>' : '';
      return '<details class="scm-entry"><summary>' + escape(title) + '</summary>' +
        recipeScope(record, scope) + characterizations + extra + '</details>';
    }
    const incomplete = record.declaration_complete === false
      ? '<p class="boundary-help">Complete the material form and any added characterization rows before calculating.</p>' : '';
    return '<section class="boundary-record' + (card ? ' card' : '') + '"><h3>' + escape(title) + '</h3>' +
      descriptions + characterizations + retainedDetails + scope + incomplete +
      '<p class="boundary-help">Compare routes after checking their scope and product requirements.</p></section>';
  }
  return {configure, read, write, addCharacterization, missing, validate, render};
})();
