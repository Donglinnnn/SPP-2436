'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt = (value, digits=3) => value == null ? '—' : Number(value).toLocaleString('en-GB', {maximumFractionDigits:digits});
  const roles = ['cement','scm','sand','aggregate','recycled_fine','recycled_coarse','water'];
  const labels = {cement:'Cement',scm:'Your SCM',sand:'Natural sand',aggregate:'Natural coarse aggregate',recycled_fine:'Recycled fines / fine aggregate',recycled_coarse:'Recycled coarse aggregate',water:'Recipe water'};
  function scmAccountingLabel(record) {
    const sourceCode = record?.co2_source ?? record?.scm_co2_source;
    if (!sourceCode) return '';
    const source = {C0:'Cement-kiln CO₂', C1:'By-product CO₂', C2:'Merchant liquid CO₂'}[sourceCode]
      || record.co2_source_label || record.scm_co2_source_label || 'CO₂ source not recorded';
    const policy = record.carbon_accounting ?? record.scm_carbon_accounting;
    const accounting = {source_avoided_once:'Source-release scenario',
      c0_source_avoided_once:'Earlier source-release scenario',
      no_additional_source_credit:'No additional source credit',
      legacy_release_minus_storage:'Original paper accounting'}[policy?.mode]
      || 'Accounting not recorded';
    return `${source} · ${accounting}`;
  }
  let schema, performanceTests, materials=[], projects=[], revision=0, busy=false, calculation=null;
  let directSources=[], directMaterials=[], directSerial=0, searchSerial=0;
  let historyProjectId=null, packaging=false;
  const savedOnly = () => schema?.background_available===false;
  const savedNotice = 'Viewing saved results. Configure local ecoinvent to calculate a new mix.';
  const notice = (text,error=false) => { $('recipeNotice').textContent=text; $('recipeNotice').classList.toggle('error',error); $('recipeNotice').hidden=!text; };
  async function api(path, payload) {
    const response = await fetch('/api/v1/'+path, payload===undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Request failed; inputs have been kept.');
    return result;
  }
  function applicable(role) {
    const kind=$('specimenClass').value;
    return !((kind==='paste' && ['sand','aggregate','recycled_fine','recycled_coarse'].includes(role)) ||
      (kind==='mortar' && ['aggregate','recycled_coarse'].includes(role)));
  }
  function invalidate() {
    revision++; calculation=null; $('exportRecipe').disabled=true;
    $('recipeResultBody').className='card empty-state';
    $('recipeResultBody').innerHTML='<h2>Inputs changed</h2>';
  }
  function syncReference() {
    const field=$('referenceConcreteCode'), previous=field.value;
    const concrete=$('specimenClass').value==='concrete';
    const strength=performanceTests.matched28()?.value;
    const matches=concrete && strength!=null
      ? schema.concrete_references.filter(item=>Math.abs(item.strength_mpa-strength)<1e-6) : [];
    const mixing=$('preparationMode').value==='mixing';
    const scm=materials.find(item=>item.id===$('scmItem').value);
    const outdatedScm=Number($('mass_scm').value)>0 && scm && scm.background_fingerprint!==schema.background_fingerprint;
    const ready=concrete && mixing && !outdatedScm && strength!=null;
    const prompt=!concrete?'Select Concrete as specimen class':!mixing?'Select normal concrete mixing first':outdatedScm?'Recalculate the saved SCM first':
      !ready?'Confirm 28-day strength first':
      matches.length?'Select a matching production activity':'No exact ecoinvent MPa class';
    field.innerHTML=`<option value="">${prompt}</option>`+matches.map(item=>{
      const description=item.name.replace(/^concrete production,\s*\d+(?:\.\d+)?MPa,?\s*/, '');
      return `<option value="${esc(item.code)}">${esc(item.location+' · '+description)}${item.age_days===28?' · 28 d':''}</option>`;
    }).join('');
    field.value=ready && matches.some(item=>item.code===previous)?previous:'';
    field.disabled=!ready || !matches.length;
  }
  function syncFields(clearDisallowed=false) {
    roles.forEach(role=>{
      const visible=applicable(role);
      $('row_'+role).hidden=!visible; $('rhoLabel_'+role).hidden=!visible;
      if (!visible && clearDisallowed) $('mass_'+role).value=0;
      $('mass_'+role).disabled=!visible;
    });
    const batch=$('recipeBasis').value==='batch';
    $('massUnit').textContent=batch?'Mass · kg/batch':'Mass · kg/m³';
    document.querySelectorAll('.direct-unit').forEach(node=>node.textContent=batch?'kg/batch':'kg/m³');
    $('batchControls').hidden=!batch;
    $('measuredVolumeLabel').hidden=$('volumeMode').value!=='measured';
    $('measuredVolume').required=batch && $('volumeMode').value==='measured';
    $('recycledControls').hidden=!(Number($('mass_recycled_fine').value)+Number($('mass_recycled_coarse').value));
    const specimen=$('specimenClass').value;
    const foam=specimen==='foam_concrete';
    const mixingOption=$('preparationMode').querySelector('option[value="mixing"]');
    const proxy=specimen==='paste' || specimen==='mortar';
    mixingOption.disabled=foam || !schema.preparation.available;
    mixingOption.textContent=!schema.preparation.available&&!savedOnly()?'Normal concrete mixing (unavailable)':
      proxy?'Normal concrete mixing (proxy)':'Normal concrete mixing';
    $('preparationMode').querySelector('option[value="foam"]').disabled=!foam;
    if(!foam && $('preparationMode').value==='foam') $('preparationMode').value=schema.preparation.available?'mixing':'none';
    $('foamPreparationFields').hidden=$('preparationMode').value!=='foam';
    syncReference();
    syncHistorySelection();
    syncDelivery();
  }
  function selectItem(id, changeDensity=true) {
    $('scmItem').value=id;
    performanceTests.recipeChanged();
    const item=materials.find(m=>m.id===id);
    if (item && changeDensity) $('rho_scm').value=item.density_kg_m3;
    if (!item && changeDensity) $('rho_scm').value='';
    if (!id) $('mass_scm').value=0;
    setDelivery(deliveryDefaults(item));
    syncFields(); invalidate();
  }
  function deliveryDefaults(item) {
    return item?.recipe_transport || {enabled:false};
  }
  function setDelivery(config={enabled:false}) {
    $('scmTransportEnabled').checked=config.enabled===true;
    $('scmTransportDistance').value=config.distance_km??'';
    const code=config.activity_code??schema.default_freight_code;
    $('scmTransportSource').innerHTML=schema.freight.map(r=>`<option value="${esc(r.code)}">${esc(r.name)} · ${esc(r.location)}</option>`).join('');
    if(!schema.freight.some(r=>r.code===code)) $('scmTransportSource').insertAdjacentHTML('afterbegin',`<option value="${esc(code)}">Saved freight unavailable — choose another dataset</option>`);
    $('scmTransportSource').value=code;
  }
  function deliveryPayload() {
    return {enabled:$('scmTransportEnabled').checked&&!$('scmTransportEnabled').disabled,
      distance_km:$('scmTransportDistance').value,moisture_percent:0,activity_code:$('scmTransportSource').value};
  }
  function syncDelivery() {
    const item=materials.find(m=>m.id===$('scmItem').value);
    const available=!!item&&Number($('mass_scm').value)>0;
    $('scmTransportEnabled').disabled=!available;
    const on=available&&$('scmTransportEnabled').checked;
    $('scmTransportFields').hidden=!on;
    ['Distance','Source'].forEach(suffix=>$('scmTransport'+suffix).disabled=!on);
    $('scmTransportDistance').required=on;
  }
  const selectedProject = () => projects.find(p=>'project:'+p.id===$('scmItem').value);
  function syncHistorySelection() {
    const project=selectedProject();
    const material=materials.find(m=>m.id===$('scmItem').value);
    let boundaryHost=$('scmBoundaryPreview');
    if(!boundaryHost){boundaryHost=document.createElement('div');boundaryHost.id='scmBoundaryPreview';$('scmHistoryHelp').after(boundaryHost);}
    // Keep the disclosure open while editing quantities for the same saved SCM.
    const materialId=material?.id || '';
    if(boundaryHost.dataset.materialId!==materialId){
      boundaryHost.dataset.materialId=materialId;
      boundaryHost.innerHTML=material?ScmBoundary.render(material.boundary_record,{title:'SCM entry and boundary',preview:true}):'';
      if(material?.ready_for_recipe===false || material?.boundary_record?.declaration_complete===false)
        boundaryHost.insertAdjacentHTML('beforeend','<p class="boundary-help">Complete the source route boundary descriptions and create a new SCM material before using it in a new recipe.</p>');
    }
    $('prepareHistoryScm').hidden=!project?.ready_to_package;
    $('reviewHistoryScm').hidden=!project;
    if (project) $('reviewHistoryScm').href='/?project='+encodeURIComponent(project.id);
    $('scmHistoryHelp').hidden=!project || project.ready_to_package;
    if(project){
      $('scmSelectionSummary').textContent=[project.process_names.join(' → ') || 'Saved SCM process inputs',
        scmAccountingLabel(project.lca_settings)].filter(Boolean).join(' · ');
      $('scmHistoryHelp').textContent=project.ready_to_package ? '' : 'Complete this route: '+project.issues.join('; ');
    }else{
      $('scmSelectionSummary').textContent=scmAccountingLabel(material);
      $('scmHistoryHelp').textContent='';
    }
    $('scmSelectionSummary').hidden=!$('scmSelectionSummary').textContent;
  }
  function renderHistory() {
    const previous=$('scmItem').value;
    $('scmItem').innerHTML='<option value="">Choose from SCM history / no SCM</option>'+
      (materials.length?'<optgroup label="Saved SCM materials">'+materials.map(m=>`<option value="${esc(m.id)}">${esc(m.name)} · ${esc(m.created_at.slice(0,10))}${scmAccountingLabel(m)?' · '+esc(scmAccountingLabel(m)):''}</option>`).join('')+'</optgroup>':'')+
      (projects.length?'<optgroup label="Saved SCM projects — reuse process inputs">'+projects.map(p=>`<option value="project:${p.id}">${esc(p.name)} · ${esc(p.created_at.slice(0,10))}${scmAccountingLabel(p.lca_settings)?' · '+esc(scmAccountingLabel(p.lca_settings)):''} · ${p.ready_to_package?'prepare material':'needs inputs'}</option>`).join('')+'</optgroup>':'');
    if(materials.some(m=>m.id===previous)||projects.some(p=>'project:'+p.id===previous)) $('scmItem').value=previous;
  }
  async function refreshHistory() {
    const previous=$('scmItem').value;
    const data=await api('scm-history');materials=data.materials;projects=data.projects;renderHistory();
    if(previous!==$('scmItem').value) selectItem($('scmItem').value);
    else syncHistorySelection();
  }
  function prepareHistoryScm() {
    const project=selectedProject();
    if(!project?.ready_to_package)return;
    historyProjectId=project.id;
    $('historyScmName').value=project.name;
    $('historyScmRoute').textContent=[project.name, project.process_names.join(' → '),
      scmAccountingLabel(project.lca_settings)].filter(Boolean).join(' · ');
    $('historyScmDensity').value='';$('historyScmMessage').textContent='';
    $('historyScmDialog').showModal();
  }
  async function packageHistory(event) {
    event.preventDefault();if(packaging||historyProjectId===null)return;
    packaging=true;$('confirmHistoryScm').disabled=true;
    const atRevision=revision;
    $('historyScmMessage').textContent='Calculating the saved SCM inputs…';
    try{
      const item=await api('scm-items/from-project/'+historyProjectId,{name:$('historyScmName').value,
        density_kg_m3:$('historyScmDensity').value});
      materials.unshift(item);renderHistory();
      const applyCurrent=revision===atRevision;
      if(applyCurrent) selectItem(item.id);
      else syncHistorySelection();
      $('historyScmDialog').close();notice(applyCurrent?'Saved SCM is selected. Enter its mass in this mix.':'SCM material saved to history. Your current mix selection was kept.');
    }catch(error){$('historyScmMessage').textContent=error.message;}
    finally{packaging=false;$('confirmHistoryScm').disabled=false;}
  }
  function cementOptions() {
    if(savedOnly())return;
    const chosen=$('cementCode').value || schema.providers.cement.code;
    $('cementCode').innerHTML=schema.cements.map(c=>`<option value="${esc(c.code)}">${esc(c.name)} — ${esc(c.location)}</option>`).join('');
    $('cementCode').value=chosen;
  }
  function renderDirectMaterials() {
    $('directMaterialRows').innerHTML=directMaterials.map(item=>`<div class="direct-material-row" data-direct-id="${item.id}"><div class="direct-material-title"><strong>${esc(item.source.name)} · ${esc(item.source.location)}</strong></div><label>Role in mixture<select data-direct-field="category"><option value="binder" ${item.category==='binder'?'selected':''}>Binder</option><option value="aggregate" ${item.category==='aggregate'?'selected':''}>Aggregate</option><option value="other" ${item.category==='other'?'selected':''}>Other material / admixture</option></select></label><label>Mass · <span class="direct-unit">${$('recipeBasis').value==='batch'?'kg/batch':'kg/m³'}</span><input data-direct-field="mass_kg" type="number" min="0.000001" step="any" required value="${esc(item.mass_kg)}"></label><label>Particle density · kg/m³<input data-direct-field="density_kg_m3" type="number" min="0.000001" step="any" value="${esc(item.density_kg_m3??'')}"></label><button class="text-button" type="button" data-remove-direct="${item.id}">Remove</button></div>`).join('');
  }
  async function searchDirectMaterials() {
    const query=$('directSearch').value.trim(), serial=++searchSerial, results=$('directSearchResults');
    directSources=[];results.hidden=true;results.innerHTML='';
    if(query.length<2)return;
    try{
      const result=await api('recipe-materials?q='+encodeURIComponent(query));
      if(serial!==searchSerial)return;
      directSources=result.items;
      results.innerHTML=directSources.length?'<option value="">Select a material</option>'+directSources.map(r=>`<option value="${esc(r.code)}">${esc(r.name)} · ${esc(r.location)}</option>`).join(''):'<option value="">No matching materials</option>';
      results.hidden=false;
    }catch(error){if(serial===searchSerial)notice(error.message,true);}
  }
  function addDirectMaterial(source, values={}) {
    if(directMaterials.some(item=>item.source.code===source.code)){notice('This ecoinvent activity is already in the mix. Edit its mass in the row below.',true);return false;}
    directMaterials.push({id:++directSerial,source,category:values.category||'other',mass_kg:values.mass_kg??'',density_kg_m3:values.density_kg_m3??''});
    performanceTests.recipeChanged();syncReference();
    renderDirectMaterials();invalidate();
    return true;
  }
  function directPayload() {
    return directMaterials.map(item=>({activity_code:item.source.code,category:item.category,mass_kg:item.mass_kg,density_kg_m3:item.density_kg_m3}));
  }
  function payload() {
    const amounts={}, densities={};
    roles.forEach(role=>{ amounts[role]=$('mass_'+role).value; if(applicable(role)&&$('rho_'+role).value!=='') densities[role]=$('rho_'+role).value; });
    return {name:$('recipeName').value,specimen_class:$('specimenClass').value,basis:$('recipeBasis').value,
      scm_item_id:materials.some(m=>m.id===$('scmItem').value)?$('scmItem').value:null,cement_code:$('cementCode').value,amounts,densities,
      volume_mode:$('volumeMode').value,measured_volume_m3:$('measuredVolume').value,air_percent:$('airPercent').value,
      recycled_yield_fraction:Number($('recycledYield').value)/100,direct_materials:directPayload(),
      preparation_mode:$('preparationMode').value,foam_reference_mass_kg:$('foamReferenceMass').value,
      foam_machine_kg_per_unit:$('foamMachineKgPerUnit').value,
      scm_transport:deliveryPayload(),
      performance_tests:performanceTests.get(),
      reference_concrete_code:$('referenceConcreteCode').value};
  }
  function breakdownName(row) {
    if (row.ingredient==='water') return 'Water';
    if (row.ingredient==='direct') return row.source?.reference_product || 'Other material';
    if (row.ingredient!=='scm') return labels[row.ingredient] || row.ingredient;

    const item=materials.find(m=>m.id===row.source?.item_id);
    const name=row.source?.name || item?.name || 'SCM';
    const paper=name.match(/^Paper · ([A-Z0-9-]+) · SCM$/);
    return paper && item?.source_project?.name?.startsWith(`Paper · ${paper[1]} · `) ? paper[1] : name;
  }

  function calculationScope(result, input, scm) {
    const notes=[];
    if ((result.basis ?? input.basis)==='batch') {
      const measured=input.volume_mode==='measured' ||
        (!input.volume_mode && result.volume_note==='User-supplied fresh batch volume.');
      notes.push(measured?'Measured batch volume was used.':
        'Batch volume was estimated from material densities and air content.');
    }
    notes.push(scm?'Delivery of other ingredients, curing, use and end of life are excluded.':
      'Ingredient delivery, curing, use and end of life are excluded.');
    if (scm?.gwp_kg_co2e_m3<0)
      notes.push('The negative SCM contribution depends on the selected CO₂ accounting scenario.');
    if (result.recycled_route)
      notes.push('Recycled aggregate production excludes reject treatment and coproduct credits.');
    if (result.preparation.mode==='foam')
      notes.push('Foam concrete mixing uses provisional inventory assumptions.');

    // Saved results contain text warnings. Shorten known messages for display
    // and keep any unrecognised warnings without modifying the saved record.
    for (const warning of result.warnings || []) {
      if (warning.startsWith('SCM delivery is included once in this recipe.') ||
          warning.startsWith('SCM delivery is excluded from this recipe.') ||
          warning.startsWith('Delivery of other ingredients, unlisted admixtures,') ||
          warning.startsWith('Default densities are conversion assumptions.') ||
          warning.startsWith('Mixture preparation excluded by user;') ||
          warning.startsWith('Foam mixing reference mass (')) continue;
      if (warning.startsWith('Density-based estimated volume differs from the declared 1 m³'))
        notes.push('Estimated volume differs from 1 m³ by more than 10%. Check material densities and quantities.');
      else if (warning.startsWith('Some direct materials have no particle density;'))
        notes.push('Volume check unavailable due to missing density data.');
      else if (warning.startsWith('The SCM item retains its saved background snapshot;'))
        notes.push('The saved SCM and this mix use different background data snapshots.');
      else notes.push(warning);
    }
    return notes;
  }

  function renderBreakdown(result, className, input) {
    const {ingredients, scm_transport:delivery, preparation:mixing}=result;
    const scm=ingredients.find(row=>row.ingredient==='scm');
    const hasImpact=row=>Number.isFinite(row.gwp_kg_co2e_m3);
    const breakdown=!savedOnly() && ingredients.length>0 && ingredients.every(hasImpact)
      && (!mixing.included || hasImpact(mixing)) && (!delivery?.included || hasImpact(delivery));
    const title=breakdown?'GWP breakdown':'Mix composition';
    const gwp=value=>value==null?'—':value.toLocaleString('en-GB',{minimumFractionDigits:3,maximumFractionDigits:3});
    const row=(name,mass,impact)=>`<tr><td>${esc(name)}</td>
      <td class="numeric">${fmt(mass)}</td>${breakdown?`<td class="numeric">${gwp(impact)}</td>`:''}</tr>`;
    const rows=ingredients.map(r=>row(breakdownName(r),r.mass_kg_m3,r.gwp_kg_co2e_m3));
    const exclusions=[];
    const scope=calculationScope(result,input,scm);
    if(breakdown){
      if (delivery?.included) rows.push(row('SCM delivery',null,delivery.gwp_kg_co2e_m3));
      else if (scm && delivery?.included===false) exclusions.push('SCM delivery excluded.');
      if (mixing.included) rows.push(row(mixing.mode==='foam'?'Foam concrete mixing':'Mixing',null,mixing.gwp_kg_co2e_m3));
      else exclusions.push('Mixing excluded.');
    }else{
      scope.push(mixing.included?'Mixing included.':'Mixing excluded.');
      if(scm && delivery) scope.push(delivery.included?'SCM delivery included.':'SCM delivery excluded.');
    }

    return `<section class="card gwp-breakdown" aria-labelledby="breakdownTitle">
      <div class="card-heading"><h2 id="breakdownTitle">${title}</h2>
        <span class="quiet-badge">${esc(className.charAt(0).toUpperCase()+className.slice(1))} · 1 m³</span>
      </div>
      <div class="table-wrap"><table aria-labelledby="breakdownTitle">
        <thead><tr><th scope="col">${breakdown?'Material or process':'Material'}</th>
          <th scope="col" class="numeric">Mass <span>(kg/m³)</span></th>
          ${breakdown?'<th scope="col" class="numeric">GWP <span>(kg CO₂e/m³)</span></th>':''}
        </tr></thead>
        <tbody>${rows.join('')}</tbody>
        ${breakdown?`<tfoot><tr><th scope="row" colspan="2">Total GWP<sub>100</sub></th>
          <td class="numeric">${gwp(result.gwp_kg_co2e_m3)}</td></tr></tfoot>`:''}
      </table></div>
      ${exclusions.length?`<p class="result-summary">${exclusions.join(' ')}</p>`:''}
      <details class="mix-properties"><summary>Mix properties</summary>
        <table aria-label="Mix properties">
          <thead><tr><th scope="col">Property</th><th scope="col" class="numeric">Value</th></tr></thead>
          <tbody>
            ${result.basis==='batch'?`<tr><td>Batch volume</td><td class="numeric">${fmt(result.batch_volume_m3,7)} m³</td></tr>`:''}
            <tr><td>Fresh density</td><td class="numeric">${fmt(result.fresh_density_kg_m3,1)} kg/m³</td></tr>
            <tr><td>Binder content</td><td class="numeric">${fmt(result.binder_kg_m3,2)} kg/m³</td></tr>
            <tr><td>Water-to-binder ratio</td><td class="numeric">${fmt(result.water_binder_ratio)}</td></tr>
          </tbody>
        </table>
      </details>
      <details class="result-assumptions"><summary>Calculation scope</summary>
        <ul class="result-notes">
          ${scope.map(note=>`<li>${esc(note)}</li>`).join('')}
        </ul>
        <p class="muted">EF v3.1 no LT · GWP<sub>100</sub></p>
      </details>
      ${breakdown?'':`<p class="result-summary">${savedOnly()?'Recalculate with local ecoinvent to view the GWP breakdown.':
        mixing.included && mixing.mode==='mixing' && !schema.preparation.available?'Configure the local mixing inventory to recalculate this mix.':
        'Select Calculate recipe to view the GWP breakdown.'}</p>`}
    </section>`;
  }

  function showResult(result,input,saved=null) {
    calculation={input,result,saved_recipe_id:saved?.id||null}; $('exportRecipe').disabled=false;
    const p=result.performance;
    const className=result.specimen_class.replaceAll('_',' ');
    const ref=result.reference_concrete;
    const changeLabel=ref?.reduction_percent>0?'Indicative GWP reduction':ref?.reduction_percent<0?'Indicative GWP increase':'Indicative GWP change';
    const referenceHtml=ref?`<section class="card reference-result"><div class="card-heading"><h2>Reference concrete · ${fmt(ref.strength_mpa,0)} MPa · ${esc(ref.source.location)}</h2><span class="quiet-badge">${ref.reference_age_days===28?'28-day strength documented':'Reference age unstated'}</span></div><div class="reference-metrics"><div><span>Reference GWP100</span><strong>${fmt(ref.gwp_kg_co2e_m3,2)}</strong><small>kg CO₂e/m³</small></div><div><span>Current recipe</span><strong>${fmt(result.gwp_kg_co2e_m3,2)}</strong><small>kg CO₂e/m³</small></div><div class="reference-delta ${ref.reduction_percent<0?'is-increase':''}"><span>${changeLabel}</span><strong>${fmt(Math.abs(ref.reduction_percent),1)}%</strong></div></div><details><summary>Reference source</summary><p>${esc(ref.source.name)} · ${esc(ref.source.location)} · ${esc(ref.source.database)}</p><p>${esc(ref.age_note)}</p><p>${esc(ref.boundary_note)}</p></details></section>`:'';
    $('recipeResultBody').className='';
    $('recipeResultBody').innerHTML=`<div class="recipe-metrics"><div class="card"><span class="metric-label">Mixture GWP100</span><strong>${fmt(result.gwp_kg_co2e_m3,2)}</strong><small>kg CO₂e per m³ fresh ${esc(className)}</small></div><div class="card"><span class="metric-label">28-day performance index</span><strong>${fmt(p.index_kg_co2e_m3_mpa,3)}</strong><small>kg CO₂e / (m³ · MPa)</small></div><div class="card"><span class="metric-label">Saved SCM share of binder</span><strong>${fmt(result.scm_replacement_fraction*100,1)}%</strong><small>Water / binder = ${fmt(result.water_binder_ratio,3)}</small></div></div>${referenceHtml}
    ${renderBreakdown(result,className,input)}`;
    $('recipeResultBody').querySelector('.recipe-metrics').insertAdjacentHTML('afterend',performanceTests.renderResults(input,result));
  }
  async function calculate(save) {
    if(savedOnly() || busy || !performanceTests || performanceTests.editing() || !$('recipeForm').reportValidity()) return;
    if(Number($('mass_scm').value)>0&&!materials.some(m=>m.id===$('scmItem').value)){
      notice(selectedProject()?'Prepare the selected saved SCM first, or open its route to complete the missing inputs.':'Choose a saved SCM from history before entering its mass.',true);return;
    }
    const input=payload(), atRevision=revision;
    busy=true; $('calculateRecipe').disabled=true; $('saveRecipe').disabled=true;
    notice(save?'Calculating and saving an immutable recipe snapshot…':'Calculating GWP from the selected inventories…');
    try {
      const data=await api(save?'recipes':'recipes/calculate',input);
      if(save) {
        if(revision===atRevision) performanceTests.saved();
        await refreshRecipes();
      }
      if(revision!==atRevision) {notice(save?'The submitted recipe was saved, but the form has since changed. Recalculate the current inputs.':'Inputs changed during calculation; recalculate the current recipe.');return;}
      showResult(save?data.result:data,input,save?data:null);
      notice(save?'Recipe snapshot saved. Subsequent edits create a new entry.':'Recipe calculated. GWP and performance are shown below.');
      $('recipeResults').scrollIntoView({behavior:'smooth',block:'start'});
    } catch(error){notice(error.message,true);}
    finally{busy=false;$('calculateRecipe').disabled=false;$('saveRecipe').disabled=false;}
  }
  async function refreshRecipes(){
    const {items}=await api('recipes');
    $('savedRecipeList').innerHTML=items.length?items.map(r=>{
      const badge=r.is_example?'<span class="quiet-badge example-badge">Example</span>':'';
      const name=r.is_example?r.name.replace(/^Paper · /,''):r.name;
      const accounting=scmAccountingLabel(r);
      return `<div class="saved-recipe"><div><strong>${badge}${esc(name)}</strong>
        <time>${esc(r.created_at)} UTC</time>${accounting?'<p>'+esc(accounting)+'</p>':''}</div>
        <button type="button" class="button" data-recipe="${esc(r.id)}">Open snapshot</button></div>`;
    }).join(''):'<p>No saved recipes yet.</p>';
    document.querySelectorAll('[data-recipe]').forEach(button=>button.addEventListener('click',()=>openRecipe(button.dataset.recipe)));
  }
  async function openRecipe(id){
    if (performanceTests.hasChanges() && !window.confirm('Replace unsaved performance tests with this snapshot?')) return;
    const atRevision=revision;
    try{
      const record=await api('recipes/'+id);
      if(revision!==atRevision || performanceTests.editing()){notice('The form changed while loading. Click Open snapshot again to replace it.');return;}
      const p=record.payload;
      $('recipeName').value=p.name;$('specimenClass').value=p.specimen_class;$('recipeBasis').value=p.basis??schema.input_defaults.basis;
      if(!savedOnly()){
        cementOptions();$('cementCode').value=p.cement_code||schema.providers.cement.code;
      }
      $('scmItem').value=p.scm_item_id||'';
      roles.forEach(role=>{$('mass_'+role).value=p.amounts[role]||0;$('rho_'+role).value=p.densities?.[role]||schema.default_densities[role]||materials.find(m=>m.id===p.scm_item_id)?.density_kg_m3||'';});
      $('volumeMode').value=p.volume_mode||schema.input_defaults.volume_mode;$('measuredVolume').value=p.measured_volume_m3||'';$('airPercent').value=p.air_percent??schema.input_defaults.air_percent;
      $('recycledYield').value=(p.recycled_yield_fraction??schema.input_defaults.recycled_yield_fraction)*100;
      $('preparationMode').value=p.preparation_mode==='common'?'mixing':(p.preparation_mode||(p.include_preparation===false?'none':schema.input_defaults.preparation_mode));
      $('foamReferenceMass').value=p.foam_reference_mass_kg??schema.input_defaults.foam_reference_mass_kg;
      $('foamMachineKgPerUnit').value=p.foam_machine_kg_per_unit??schema.input_defaults.foam_machine_kg_per_unit;
      directMaterials=[];
      (p.direct_materials||[]).forEach((entry,index)=>{
        const source=record.result.ingredients.filter(row=>row.ingredient==='direct')[index]?.source;
        if(source) directMaterials.push({id:++directSerial,source,category:entry.category||'other',mass_kg:entry.mass_kg,density_kg_m3:entry.density_kg_m3??''});
      });
      renderDirectMaterials();
      setDelivery(p.scm_transport??deliveryDefaults(materials.find(m=>m.id===p.scm_item_id)));
      performanceTests.set(p,record.result);
      syncFields();$('referenceConcreteCode').value=p.reference_concrete_code||'';revision++;
      showResult(record.result,p,record);
      $('recipeForm').hidden=false;
      $('recipeResults').hidden=false;
      notice(savedOnly()?savedNotice:Number(p.scm_transport?.moisture_percent||0)>0
        ? 'This saved result used moist cargo. New calculations use dry SCM mass for delivery.'
        : 'Opened the saved inputs and result snapshot. Recalculate to use today’s background factors.');
      $('recipeNotice').scrollIntoView({block:'start'});
    }catch(error){notice(error.message,true);}
  }
  async function init(){
    try {
      const [s,h]=await Promise.all([api('recipe-schema'),api('scm-history')]);schema=s;materials=h.materials;projects=h.projects;
      performanceTests=RecipePerformance.create({properties:s.performance_properties,esc,fmt,
        onChange:()=>{ syncReference();invalidate(); }});
      $('recipeName').value=s.form_defaults.name;$('specimenClass').value=s.form_defaults.specimen_class;
      $('recipeBasis').value=s.input_defaults.basis;$('volumeMode').value=s.input_defaults.volume_mode;
      $('airPercent').value=s.input_defaults.air_percent;
      $('recycledYield').value=s.input_defaults.recycled_yield_fraction*100;
      $('preparationMode').value=s.preparation.available?s.input_defaults.preparation_mode:'none';
      $('foamReferenceMass').value=s.input_defaults.foam_reference_mass_kg;
      $('foamMachineKgPerUnit').value=s.input_defaults.foam_machine_kg_per_unit;
      $('ingredientRows').innerHTML=roles.map(role=>{
        if(role==='scm')return `<div class="ingredient-row scm-history-row" id="row_scm"><div><label for="scmItem"><strong>Your SCM</strong></label><select id="scmItem" aria-label="Your SCM from history"></select></div><label>SCM mass<input id="mass_scm" aria-label="Your SCM mass" type="number" min="0" step="any" required value="${s.form_defaults.amounts.scm}"></label><div class="scm-history-detail"><strong id="scmSelectionSummary" hidden></strong><p id="scmHistoryHelp" hidden></p><div class="scm-history-actions"><button type="button" class="button primary" id="prepareHistoryScm" hidden>Use this saved SCM</button><a class="button" id="reviewHistoryScm" href="/" target="_blank" rel="noopener" hidden>Open SCM route ↗</a><button type="button" class="text-button" id="refreshMaterials">Refresh history</button><a class="text-button" href="/">Build a new SCM →</a></div></div></div>`;
        return `<div class="ingredient-row" id="row_${role}"><div><label for="mass_${role}"><strong>${labels[role]}</strong></label></div><input id="mass_${role}" aria-label="${labels[role]} mass" type="number" min="0" step="any" required value="${s.form_defaults.amounts[role]}"></div>`;
      }).join('');
      $('densityFields').innerHTML=roles.map(role=>`<label id="rhoLabel_${role}" for="rho_${role}">${labels[role]} · kg/m³<input id="rho_${role}" type="number" min="0.001" step="any" value="${s.default_densities[role]||''}"></label>`).join('');
      cementOptions();renderHistory();setDelivery();syncFields();
      $('directSearch').addEventListener('input',searchDirectMaterials);
      $('directSearch').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();if(!$('directSearchResults').hidden)$('directSearchResults').focus();}});
      $('directSearchResults').addEventListener('change',()=>{
        const source=directSources.find(r=>r.code===$('directSearchResults').value);
        if(!source)return;
        $('directSearchResults').value='';
        if(addDirectMaterial(source)){
          searchSerial++;directSources=[];$('directSearch').value='';$('directSearchResults').hidden=true;$('directSearchResults').innerHTML='';
        }
      });
      $('directMaterialRows').addEventListener('click',event=>{
        const id=Number(event.target.dataset.removeDirect);
        if(!id)return;
        directMaterials=directMaterials.filter(item=>item.id!==id);
        performanceTests.recipeChanged();syncReference();
        renderDirectMaterials();invalidate();
      });
      $('prepareHistoryScm').addEventListener('click',prepareHistoryScm);
      $('refreshMaterials').addEventListener('click',()=>refreshHistory().catch(e=>notice(e.message,true)));
      const selected=new URLSearchParams(location.search).get('scm');
      if(selected && materials.some(m=>m.id===selected)) selectItem(selected);
      $('recipeFields').disabled=savedOnly();
      if(savedOnly()){
        $('recipeForm').hidden=true;
        $('recipeResults').hidden=true;
        document.querySelectorAll('.cement-picker,.direct-search,.run-bar,.scm-history-actions').forEach(el=>el.hidden=true);
        notice('Open a saved mix to view its inputs and results. New GWP calculations require local ecoinvent.');
      }
      await refreshRecipes();
      const recipeId=new URLSearchParams(location.search).get('recipe');
      if(recipeId) await openRecipe(encodeURIComponent(recipeId));
      else if(location.hash==='#savedRecipes') $('savedRecipes').scrollIntoView({block:'start'});
    }catch(error){notice(error.message,true);}
  }
  $('recipeForm').addEventListener('input',event=>{
    if(['directSearch','directSearchResults','testCategory'].includes(event.target.id))return;
    const directRow=event.target.closest('[data-direct-id]');
    if(directRow&&event.target.dataset.directField){
      const item=directMaterials.find(row=>row.id===Number(directRow.dataset.directId));
      if(item)item[event.target.dataset.directField]=event.target.value;
    }
    // Editing composition or conversion invalidates previous performance matches.
    if(!event.target.id.startsWith('scmTransport')
        && !['recipeName','scmItem','preparationMode','referenceConcreteCode'].includes(event.target.id)) performanceTests.recipeChanged();
    if(event.target.id==='specimenClass') {
      $('preparationMode').value=$('specimenClass').value==='foam_concrete'?'foam':schema.preparation.available?'mixing':'none';
      syncFields(true);
    }
    else if(event.target.id==='scmItem') {selectItem($('scmItem').value);return;}
    else syncFields();
    invalidate();
  });
  $('recipeForm').addEventListener('submit',event=>{event.preventDefault();calculate(false);});
  $('saveRecipe').addEventListener('click',()=>calculate(true));
  $('refreshRecipes').addEventListener('click',()=>refreshRecipes().catch(e=>notice(e.message,true)));
  $('historyScmForm').addEventListener('submit',packageHistory);
  $('closeHistoryScm').addEventListener('click',()=>$('historyScmDialog').close());
  $('exportRecipe').addEventListener('click',()=>{if(calculation){$('recipeExportText').value=JSON.stringify(calculation,null,2);$('recipeExportDialog').showModal();}});
  $('closeRecipeExport').addEventListener('click',()=>$('recipeExportDialog').close());
  $('downloadRecipeJson').addEventListener('click',()=>{if(!calculation)return;const link=document.createElement('a'),url=URL.createObjectURL(new Blob([JSON.stringify(calculation,null,2)],{type:'application/json'}));link.href=url;link.download='mixture-recipe.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
  init();
})();
