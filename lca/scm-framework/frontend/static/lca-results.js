/* Use only physical exchanges. Diagnostic and alias rows remain in the export. */
function renderForegroundResults(result) {
  const rows=result.records.C.exchanges.filter(row=>row.included_in_physical_inventory && row.quantity);
  const quantity=n=>Math.abs(n)<0.0001?Number(n.toPrecision(6)).toExponential():format(n);
  const label=key=>key.replace(/_(kwh|kg|mj|unit|m3)$/,'').replaceAll('_',' ').replaceAll('co2','CO₂').replace(/^./,c=>c.toUpperCase());
  return `<section class="card lca-contribution-card">
    <div class="card-heading"><h2>Foreground inventory</h2>
      <span class="quiet-badge">${format(result.summary.functional_unit_kg)} kg dry product</span></div>
    <p>Initial dry feed · ${format(result.summary.initial_feed_required_kg)} kg</p>
    <div class="table-wrap"><table aria-label="Physical exchanges">
      <thead><tr><th>Process</th><th>Flow</th><th>Quantity</th></tr></thead>
      <tbody>${rows.map(r=>`<tr><td>${esc(r.process_name)}</td><td>${esc(label(r.flow_key))}</td><td>${quantity(r.quantity)} ${esc(r.unit)}</td></tr>`).join('')}</tbody>
    </table></div>
    <p class="lca-footnote">Export the full inventory and intermediate results as JSON. GWP requires local ecoinvent.</p>
  </section>`;
}

/* Flow order is physical; signed climate contributions are shown separately. */
function renderLcaResults(result) {
  const lca = result.lca, fu = lca.functional_unit_kg;
  const gwpFormat = x => Number.isFinite(x) ? (Number(x.toFixed(4)) || 0).toFixed(4) : '—';
  const n = x => gwpFormat(x * fu);
  const signed = x => {
    const value = n(x);
    return (x > 0 && value !== '0.0000' && value !== '—' ? '+' : '') + value;
  };
  const contributions = lca.contributions.filter(r => r.gwp !== 0);
  const positive = contributions.reduce((s,r) => s + Math.max(0,r.gwp),0);
  const negative = contributions.reduce((s,r) => s + Math.min(0,r.gwp),0);
  const transport = lca.transport || [];
  const sourceCredit = ['source_avoided_once', 'c0_source_avoided_once'].includes(lca.carbon_accounting?.mode);
  const accountingMode = lca.carbon_accounting?.mode || 'legacy_release_minus_storage';
  const accountingNote = sourceCredit
    ? 'Source-release reference scenario: the avoided-emission credit is assigned to this SCM route once. This conditional result does not establish actual market avoided emissions, atmospheric removal or a full-life-cycle result.'
    : accountingMode === 'no_additional_source_credit'
      ? 'No added source-avoidance credit. CO₂ retained at the process outlet is reported as a physical quantity.'
      : 'Original paper convention: released CO₂ +1; retained CO₂ −1. Retained for reproduction of earlier results.';
  const labels = {electricity_kwh:'Equipment electricity',heat_kwh:'Process heat',water_input_kg:'Water supply',
    wastewater_treatment_kg:'Wastewater treatment',diesel_burned_mj:'Diesel combustion',heavy_machine_kg:'Machinery',
    grinding_machine_kg:'Grinding equipment',hydraulic_digger_m3:'Excavation',sorting_facility_unit:'Sorting facility',
    thermal_factory_unit:'Thermal activation plant',carbonation_factory_unit:'Carbonation plant',
    co2_emitted_kg:'Direct CO₂ released',co2_stored_kg:'Retained CO₂ · original paper credit',co2_makeup_kg:'CO₂ supply',
    co2_source_avoided_emission_kg:`Avoided source emissions · ${lca.co2_source}`,
    waste_to_process:'Inbound waste transport'};
  const stages = [];
  const inbound = transport.find(r => r.key === 'waste_to_process');
  if (inbound) stages.push({label:inbound.label,kind:'transport',gwp:inbound.gwp});
  lca.process_contributions.forEach(p => stages.push({label:p.process_name,kind:'process',gwp:p.gwp}));
  const max = Math.max(...contributions.map(r => Math.abs(r.gwp)), 1e-15);
  return `<section class="lca-hero"><div><h2>${sourceCredit?'Source-release scenario at processing gate':'SCM at processing gate'}</h2><div class="lca-total">${gwpFormat(lca.gwp_kg_co2e)} <span>kg CO₂e</span></div><p><strong>${format(fu)} kg dry SCM</strong> · ${gwpFormat(lca.gwp_kg_co2e_kg)} kg CO₂e/kg</p>${sourceCredit?'<p>Includes the explicitly selected source-avoidance credit.</p>':''}</div><a class="lca-hero-action" href="/recipes">Build a mix →</a></section>
  <div class="lca-metrics"><article class="card"><span>Positive contributions</span><strong>+${n(positive)}</strong><small>kg CO₂e</small></article><article class="card credit"><span>Negative contributions</span><strong>${n(negative)}</strong><small>kg CO₂e</small></article><article class="card"><span>Transport included</span><strong>${n(transport.reduce((s,r)=>s+r.gwp,0))}</strong><small>kg CO₂e</small></article></div>
  ${renderCarbonAccounting(lca)}
  <section class="card lca-flow-card"><div class="card-heading"><h2>LCA pathway</h2><span class="quiet-badge">kg CO₂e / ${format(fu)} kg SCM</span></div><div class="lca-flow-scroll" tabindex="0" role="region" aria-label="Climate impact contributions in process order"><ol class="lca-flow lca-flow-labelled">${stages.map(s=>`<li class="lca-flow-node ${s.kind}" aria-label="${esc(s.label)}"><strong>${esc(s.label)}</strong><b class="${s.gwp<0?'negative':''}">${signed(s.gwp)}</b></li>`).join('')}<li class="lca-flow-end finish"><strong>Total</strong><b>${gwpFormat(lca.gwp_kg_co2e)}</b></li></ol></div></section>
  <section class="card lca-contribution-card"><div class="card-heading"><h2>GWP contributions</h2><span class="quiet-badge">kg CO₂e / ${format(fu)} kg SCM</span></div><div class="lca-bars">${[...contributions].sort((a,b)=>Math.abs(b.gwp)-Math.abs(a.gwp)).map(r=>`<div class="lca-bar-row"><span>${esc(labels[r.flow]||r.flow)}</span><div class="lca-bar-track" aria-hidden="true"><i class="${r.gwp<0?'negative':'positive'}" style="width:${Math.abs(r.gwp)/max*50}%"></i></div><strong>${signed(r.gwp)}</strong></div>`).join('')}</div>${lca.co2_source?'<p class="lca-footnote">'+esc(accountingNote)+'</p>':''}</section>`;
}

function renderCarbonAccounting(lca) {
  if (!lca.co2_source) return '';
  const fu = lca.functional_unit_kg;
  const mode = lca.carbon_accounting?.mode || 'legacy_release_minus_storage';
  const sourceCredit = ['source_avoided_once', 'c0_source_avoided_once'].includes(mode);
  const original = mode === 'legacy_release_minus_storage';
  const flowGwp = key => lca.contributions.filter(row => row.flow === key).reduce((sum, row) => sum + row.gwp, 0);
  const avoided = lca.source_avoided_credit_gwp_kg_co2e_kg ?? flowGwp('co2_source_avoided_emission_kg');
  const retainedCredit = lca.legacy_retention_credit_gwp_kg_co2e_kg ?? flowGwp('co2_stored_kg');
  const before = lca.before_source_credit_gwp_kg_co2e_kg ?? (lca.gwp_kg_co2e_kg - avoided - retainedCredit);
  const release = flowGwp('co2_emitted_kg');
  const physical = (field, flow) => lca[field] ?? lca.contributions.filter(row => row.flow === flow).reduce((sum, row) => sum + row.amount * fu, 0);
  const rows = [
    ['Process and supply burdens', before - release, ''],
    ['CO₂ released', release, ''],
    ['Before source credit', before, 'subtotal'],
    [`Avoided source emissions · ${lca.co2_source}`, avoided, 'credit'],
    ...(original ? [['Retained CO₂ · original paper credit', retainedCredit, 'credit']] : []),
    [sourceCredit ? `Balance with ${lca.co2_source} source credit` : original ? 'Original paper balance' : 'Total without additional source credit', lca.gwp_kg_co2e_kg, 'total']
  ];
  const value = amount => {
    if (!Number.isFinite(amount)) return '—';
    const scaled = Number((amount * fu).toFixed(6));
    return (scaled > 0 ? '+' : '') + scaled.toFixed(6);
  };
  const note = sourceCredit
    ? 'Declared reference: the supplied CO₂ would be emitted at its source without capture. This route receives the source credit once; retained CO₂ is not deducted again.'
    : original
      ? 'This saved calculation uses the original release-minus-retention convention.'
      : 'No additional source-avoidance credit is assigned. Product retention is shown below.';
  return `<section class="card lca-carbon-accounting" aria-labelledby="carbonAccountingResultTitle">
    <div class="card-heading"><h2 id="carbonAccountingResultTitle">CO₂ accounting</h2><span class="quiet-badge">${esc(lca.co2_source)} · ${format(fu)} kg dry product</span></div>
    <p class="carbon-accounting-note">${esc(note)}</p>
    <div class="table-scroll"><table class="carbon-ledger"><caption>Climate contributions · kg CO₂e for ${format(fu)} kg dry product</caption><thead><tr><th scope="col">Contribution</th><th scope="col">kg CO₂e</th></tr></thead><tbody>${rows.map(([label, amount, kind])=>`<tr class="${kind}"><th scope="row">${esc(label)}</th><td>${value(amount)}</td></tr>`).join('')}</tbody></table></div>
    <div class="carbon-physical" aria-label="Physical CO2 quantities">
      <div><span>External CO₂ supplied</span><strong>${format(physical('physical_co2_makeup_kg','co2_makeup_kg'))} <small>kg CO₂</small></strong></div>
      <div><span>CO₂ released</span><strong>${format(physical('physical_co2_released_kg','co2_emitted_kg'))} <small>kg CO₂</small></strong></div>
      <div><span>CO₂ retained at process outlet</span><strong>${format(physical('physical_co2_retained_kg','co2_stored_kg'))} <small>kg CO₂</small></strong></div>
    </div>
    <p class="carbon-accounting-note">Physical quantities are shown for the selected dry-product output. Retention at this outlet does not establish permanent storage.</p>
  </section>`;
}
