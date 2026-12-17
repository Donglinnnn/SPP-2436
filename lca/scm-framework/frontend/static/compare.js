'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const ref = $('referenceMix'), alt = $('alternativeMix');
  const mixes = new Map();
  const names = new Map();
  let current = null, loading = false;
  const missing = '—';
  const classes = {paste:'Paste', mortar:'Mortar', concrete:'Concrete', foam_concrete:'Foam concrete'};
  const materials = {cement:'Cement', scm:'SCM', sand:'Natural sand', aggregate:'Coarse aggregate',
    recycled_fine:'Recycled fines', recycled_coarse:'Recycled coarse aggregate', water:'Water'};
  const fmt = (x, digits=3) => {
    if (!Number.isFinite(x)) return missing;
    if (x && (Math.abs(x)<10**(-digits) || Math.abs(x)>=1e7)) return x.toExponential(3);
    return x.toLocaleString('en-GB',{maximumFractionDigits:digits});
  };
  const signed = (x,digits) => (x>0?'+':'')+fmt(x,digits);
  const node = (tag, text, cls) => {
    const n=document.createElement(tag);
    if (text != null) n.textContent=text;
    if (cls) n.className=cls;
    return n;
  };
  function showError(err) {
    $('pairError').hidden=!err;
    $('pairError').textContent=err?.message || '';
  }
  async function request(url, options) {
    const response = await fetch('/api/v1/recipes'+url, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Unable to load saved recipes.');
    return data;
  }
  function mixNames(items) {
    names.clear();
    const duplicates=new Map(), headers=new Map();
    for (const mix of items) {
      const label=mix.name.replace(/^Paper · (?=[A-Z0-9-]+ · )/,'');
      const short=mix.is_example ? label.split(' · ')[0] : label;
      names.set(mix.id,{label,short});
      duplicates.set(label,(duplicates.get(label)||0)+1);
      headers.set(short,(headers.get(short)||0)+1);
    }
    const seen=new Map();
    for (const mix of items) {
      const entry=names.get(mix.id);
      if (headers.get(entry.short)>1 || (entry.short!==entry.label && duplicates.has(entry.short))) entry.short=entry.label;
      if (duplicates.get(entry.label)<2) continue;
      const dated=entry.label+' · '+mix.created_at.slice(0,10);
      const count=(seen.get(dated)||0)+1;
      seen.set(dated,count);
      entry.label=entry.short=dated+(count===1?'':' · '+count);
    }
  }
  function describeMix(id, field) {
    const r=mixes.get(id);
    $(field).textContent=r ? [classes[r.specimen_class] || 'Unknown class',
      fmt(r.gwp_kg_co2e_m3,2)+' kg CO₂e/m³'].join(' · ') : '';
  }
  function controls() {
    const ready=mixes.size>=2, complete=ref.value && alt.value && ref.value!==alt.value;
    for (const [select,other] of [[ref,alt],[alt,ref]]) {
      select.disabled=loading || !ready;
      for (const option of select.options) option.disabled=!!option.value && option.value===other.value;
    }
    $('compareMixes').disabled=$('swapMixes').disabled=loading || !complete;
    $('reloadMixes').disabled=loading;
    $('compareMixes').hidden=!ready && !loading;
    $('buildMix').hidden=loading || ready;
    describeMix(ref.value,'referenceSummary');
    describeMix(alt.value,'alternativeSummary');
    if (!loading) $('pairStatus').textContent=ready?'':'Save at least two mixes to compare them.';
  }
  function invalidate() {
    current=null;
    $('pairResults').hidden=true;
    $('mixDetails').open=false;
    showError(null);
    controls();
  }
  async function loadMixes() {
    if (loading) return;
    const previous=[ref.value,alt.value];
    loading=true;
    invalidate();
    $('pairStatus').textContent='Loading saved mixes…';
    try {
      const {items}=await request('');
      mixes.clear();
      for (const r of items) mixes.set(r.id,r);
      mixNames(items);
      [ref,alt].forEach((select,i)=>{
        select.replaceChildren(new Option('Select a saved mix',''));
        for (const r of items) {
          select.add(new Option(names.get(r.id).label,r.id));
        }
        if (mixes.has(previous[i])) select.value=previous[i];
      });
    } catch (e) {showError(e);}
    finally {loading=false; controls();}
  }
  // A coefficient can be fitted across several exposures. Only use a range
  // explicitly recorded for both tests, never infer it from age or curing.
  function exposureLabel(row) {
    const a=row.reference_test, b=row.alternative_test;
    if (!['accelerated_carbonation_coefficient','natural_carbonation_coefficient'].includes(row.key)
        || !a || !b || a.test_age_days!=null || b.test_age_days!=null
        || a.test_method_conditions!==b.test_method_conditions || !a.test_method_conditions) return '';
    if (a.exposure_days!=null && a.exposure_days===b.exposure_days) return a.exposure_days+' d exposure';
    const ranges=[...a.test_method_conditions.matchAll(/\b(\d+(?:\.\d+)?)\s*[-–—]\s*(\d+(?:\.\d+)?)\s*(?:d|days?)\s+(?:of\s+)?exposure\b/gi)];
    if (ranges.length!==1 || +ranges[0][1]>=+ranges[0][2]) return '';
    return ranges[0][1]+'–'+ranges[0][2]+' d exposure';
  }
  const shortWarnings=new Map([
    ['Specimen classes differ. Values are shown without ranking the mixes.','Different specimen classes.'],
    ['Some paired tests lack age, specimen, curing or method details. Check the original reports.','Some test conditions are missing.'],
    ['SCM entry declarations or process steps differ. Review preparation coverage.','SCM preparation steps or entry conditions differ.'],
    ['SCM delivery settings differ. The stored totals include the selected delivery burdens.','SCM delivery settings differ.'],
    ['SCM carbon accounting conventions differ.','Different CO₂ accounting methods.'],
    ['Only one mix includes the mixing inventory.','Only one mix includes mixing.'],
    ['Both mixes exclude mixing burdens.','Both mixes exclude mixing.'],
    ['An SCM has an incomplete entry boundary. Check the included preparation steps.','SCM entry or preparation details are incomplete.'],
    ['Only the signed difference is shown for a non-positive reference.','Reference ≤ 0. Only Δ is shown.'],
    ['Multiple tests share these conditions. No replicate was selected.','Multiple matching tests. No replicate selected.'],
    ['The recipe match is not confirmed for both tests.','Recipe match unconfirmed.'],
    ['No match for specimen, curing, test method or conditions.','Specimen, curing and test conditions differ.']
  ]);
  function comparisonNotes(data) {
    const notices=new Set(), inline=new Map(), grouped=new Map();
    for (const msg of data.warnings) {
      const age=msg.match(/^(.+) has no single test age recorded\./);
      if (age) {
        const relevant=data.rows.filter(r=>r.label===age[1] || r.label.startsWith(age[1]+' · '));
        if (relevant.length && relevant.every(exposureLabel)) continue;
      }
      notices.add(shortWarnings.get(msg)||msg);
    }
    for (const row of data.rows) {
      if (!row.reason || data.warnings.includes(row.reason)) continue;
      if (!grouped.has(row.reason)) grouped.set(row.reason,[]);
      grouped.get(row.reason).push(row);
    }
    for (const [msg,affected] of grouped) {
      const reason=shortWarnings.get(msg)||msg;
      if (affected.length===1) inline.set(affected[0],reason);
      else if (data.rows.every(r=>r.key==='gwp'||r.reason===msg)) notices.add(reason);
      else {
        const labels=[...new Set(affected.map(r=>r.label))];
        notices.add(labels.join(', ')+' — '+reason);
      }
    }
    return {notices:[...notices],inline};
  }

  // Keep the side of each result, even if a test is present in just one mix.
  function testFields(row) {
    const a=row.reference_test, b=row.alternative_test;
    const fields=[];
    for (const [label,key] of [['Specimen','specimen'],['Curing','curing'],
        ['Test method','test_method_conditions'],['Source','source']]) {
      if (a?.[key] || b?.[key]) fields.push([label,a?.[key],b?.[key]]);
    }
    if ((a && !a.matches_recipe) || (b && !b.matches_recipe)) {
      const match=t=>!t ? null : t.matches_recipe?'Confirmed':'Unconfirmed';
      fields.push(['Recipe match',match(a),match(b)]);
    }
    return fields;
  }
  function toggleDetails(label, target, id) {
    const button=node('button',label,'row-toggle');
    button.type='button';
    target.id=id;
    target.hidden=true;
    button.setAttribute('aria-controls',id);
    button.setAttribute('aria-expanded','false');
    button.addEventListener('click',()=>{
      target.hidden=!target.hidden;
      button.setAttribute('aria-expanded',String(!target.hidden));
    });
    return button;
  }
  function testTitle(row, heading, index) {
    const label=row.key==='gwp'?'GWP':row.label;
    const unit=row.unit.replace('CO₂-eq','CO₂e');
    const range=exposureLabel(row);
    const fields=row.key==='strength_index'?[]:testFields(row);
    let extra=null;
    if (fields.length) {
      extra=node('tr',null,'test-info');
      const cell=node('td'), list=node('dl');
      cell.colSpan=5;
      for (const [title,left,right] of fields) {
        const line=node('div');
        line.append(node('dt',title));
        if (left===right || !row.reference_test || !row.alternative_test) line.append(node('dd',left||right));
        else {
          const values=node('dd',null,'sided-values');
          for (const [role,value] of [['Reference',left],['Alternative',right]]) {
            const side=node('div');
            side.append(node('strong',role),node('span',value||missing));
            values.append(side);
          }
          line.append(values);
        }
        list.append(line);
      }
      if (!row.reference_test || !row.alternative_test)
        cell.append(node('strong',row.reference_test?'Reference':'Alternative'));
      cell.append(list);extra.append(cell);
      heading.append(toggleDetails(label,extra,'testDetails'+index));
    } else heading.append(node('span',label));
    heading.append(node('small',range && !label.includes(range)?unit+' · '+range:unit));
    return extra;
  }
  function changeCell(cell,row,precision,style) {
    cell.className='change '+style;
    if (row.delta==null) return;
    const unit=row.unit==='%'?'pp':row.unit.replace('CO₂-eq','CO₂e');
    const diff='Δ '+signed(row.delta,precision)+' '+unit;
    if (row.change_percent==null) {
      cell.textContent=diff;
      return;
    }
    const change=signed(row.change_percent,1)+'%';
    const details=node('details',null,'delta');
    const toggle=node('summary',change);
    toggle.title=unit==='pp'?diff+' (percentage points)':diff;
    const meaning=style==='favourable'?', favourable':style==='adverse'?', unfavourable':'';
    toggle.setAttribute('aria-label',change+meaning+'. Absolute difference '+toggle.title);
    details.append(toggle,node('small',diff));
    cell.replaceChildren(details);
  }
  function relativeCell(cell,row,span,style) {
    if (row.reference_index==null) {cell.textContent=missing;return;}
    const group=node('div',null,'relative');
    const track=node('div',null,'scale'), bar=node('span',null,'bar '+style);
    track.setAttribute('aria-hidden','true');
    const signedWidth=(row.change_percent/span)*50;
    bar.style.left=(50+Math.min(signedWidth,0))+'%';
    bar.style.width=Math.abs(signedWidth)+'%';
    track.append(bar);
    group.append(track,node('b',fmt(row.reference_index,1)));
    cell.append(group);
  }
  function displayRows(rows,inline) {
    const body=$('comparisonRows');
    body.replaceChildren();
    // All bars share a scale centred on the reference. No per-row rescaling.
    const span=rows.reduce((s,r)=>Math.max(s,Math.abs(r.change_percent || 0)),5);
    for (const [index,r] of rows.entries()) {
      const line=node('tr',null,'indicator-row'),heading=node('th');
      heading.scope='row';
      const extra=testTitle(r,heading,index);
      line.append(heading);
      const cell=(label,text)=>{
        const td=node('td',text);
        td.dataset.label=label;
        line.append(td);
        return td;
      };
      let precision=r.key==='strength_index'?3:2;
      if (r.key!=='gwp' && r.key!=='strength_index' && r.unit!=='MPa') precision=5;
      // Do not round two different measurements to identical values.
      while (r.delta && precision<8 && fmt(r.reference,precision)===fmt(r.alternative,precision)) precision++;
      cell($('referenceName').textContent,fmt(r.reference,precision));
      cell($('alternativeName').textContent,fmt(r.alternative,precision));
      const polarity=(r.direction==='higher'?1:r.direction==='lower'?-1:0)*(r.delta||0);
      const style=polarity>0?'favourable':polarity<0?'adverse':'';
      changeCell(cell('Change',missing),r,precision,style);
      relativeCell(cell('Relative value · reference = 100'),r,span,style);
      body.append(line);
      if (extra) body.append(extra);
      if (inline.has(r)) {
        const note=node('tr',null,'reason'), text=node('td',inline.get(r));
        text.colSpan=5;note.append(text);body.append(note);
      }
    }
    $('pairLegend').hidden=!body.querySelector('.change.favourable,.change.adverse');
  }
  function scmInfo(mix) {
    const item=mix.ingredients.find(r=>r.ingredient==='scm');
    const boundary=mix.scm_boundary_record;
    const d=boundary?.declared||{}, c=boundary?.computed||{};
    const present=!!(item || boundary || mix.scm_replacement_fraction);
    const ops=(c.processes||[]).map(p=>p.process_name);
    const entry=[d.material_form,d.particle_size,d.moisture_condition].filter(Boolean).join(' · ');
    const delivery=mix.scm_delivery;
    const policy=mix.scm_carbon_accounting?.mode;
    const supply=mix.scm_co2_source || c.transport?.co2_supply?.source;
    const carbonated=ops.includes('Carbonation') || !!supply || (policy && policy!=='no_additional_source_credit');
    const accounting={source_avoided_once:'Source-release scenario',c0_source_avoided_once:'Earlier source-release scenario',
      no_additional_source_credit:'No source credit',legacy_release_minus_storage:'Released minus retained CO₂'};
    return {
      present,
      name:item?.name?.replace(/^Paper · ([A-Z0-9-]+) · SCM$/,'$1') || 'SCM',
      delivery:!present?null:delivery?.included===true?fmt(delivery.distance_km)+' km':delivery?.included===false?'Excluded':null,
      entry:entry?entry.charAt(0).toUpperCase()+entry.slice(1):d.entry_state,
      operations:ops.join(' → '),
      preparation:[entry && d.entry_state,d.pre_entry_processing].filter(Boolean).join(' '),
      policy:carbonated ? accounting[policy] || policy?.replaceAll('_',' ') : null,
      supply
    };
  }
  function ingredientRows(pair,scm) {
    const lines=new Map();
    pair.forEach((mix,side)=>{
      mix.ingredients.forEach((item,i)=>{
        const kind=item.ingredient;
        let key=kind, label=materials[kind];
        if (kind==='scm') {
          label=scm[side].name;
          key='scm:'+item.name;
        } else if (kind==='direct') {
          // A market name alone cannot identify an activity or region across mixes.
          key='direct:'+side+':'+i;
          label=(item.name||'Additional material').replace(/^market for /,'');
        }
        if (!lines.has(key)) lines.set(key,[label||item.name||'Material',null,null]);
        lines.get(key)[side+1]=fmt(item.mass_kg_m3);
      });
    });
    const rank=key=>key.startsWith('scm:')?1:({cement:0,sand:2,aggregate:3,recycled_fine:4,recycled_coarse:5,water:6})[key]??7;
    return [...lines.keys()].sort((a,b)=>rank(a)-rank(b)).map(key=>lines.get(key));
  }
  function methodLabel(method) {
    if (!Array.isArray(method)) return method||missing;
    if (method.includes('EF v3.1 no LT') && method.some(x=>x.includes('GWP100'))) return 'EF v3.1 no LT · GWP₁₀₀';
    return [...new Set(method)].join(' · ');
  }
  function mixContext(pair,headers) {
    const root=$('mixContexts'), table=node('table',null,'scope-table');
    table.setAttribute('aria-label','Mix proportions and scope');
    const scm=pair.map(scmInfo);
    const head=table.createTHead().insertRow();
    for (const text of ['Property',...headers]) {
      const col=node('th',text);col.scope='col';head.append(col);
    }
    const body=table.createTBody();
    const group=label=>{
      const section=node('th',label);
      section.colSpan=3;
      body.insertRow().append(section);
    };
    const entry=(term,left,right)=>{
      const row=body.insertRow(), heading=node('th',term);
      heading.scope='row';
      row.append(heading,node('td',left||missing),node('td',right||missing));
      return row;
    };
    group('Mix proportions · kg/m³');
    for (const line of ingredientRows(pair,scm)) entry(...line);
    group('Mix properties');
    if (pair[0].specimen_class!==pair[1].specimen_class)
      entry('Specimen class',...pair.map(m=>classes[m.specimen_class]));
    entry('Water-to-binder ratio',...pair.map(m=>fmt(m.water_binder_ratio)));
    entry('Binder content · kg/m³',...pair.map(m=>fmt(m.binder_kg_m3)));
    const hasScm=scm.some(s=>s.present);
    if (hasScm) entry('SCM share of binder by mass',...pair.map(m=>m.scm_replacement_fraction==null?missing:fmt(m.scm_replacement_fraction*100,2)+'%'));
    group('Calculation scope');
    const mixing={mixing:'Included',common:'Included',foam:'Foam concrete',none:'Excluded'};
    entry('Mixing',...pair.map(m=>mixing[m.mixing]));
    if (hasScm) {
      entry('SCM delivery',...scm.map(s=>s.delivery));
      entry('SCM at entry',...scm.map(s=>s.entry));
      entry('Processing',...scm.map(s=>s.operations));
      if (scm.some(s=>s.preparation)) {
        const row=body.insertRow(),cell=row.insertCell();
        cell.colSpan=3;
        const notes=body.insertRow(), content=notes.insertCell();
        content.colSpan=3;
        notes.className='preparation-notes';
        if (scm[0].preparation===scm[1].preparation) content.append(node('p',scm[0].preparation));
        else scm.forEach((s,i)=>{
          if (!s.preparation) return;
          const text=node('p');
          text.append(node('strong',headers[i]),node('span',s.preparation));
          content.append(text);
        });
        cell.append(toggleDetails('Preparation details',notes,'preparationDetails'));
      }
      if (scm.some(s=>s.policy)) entry('CO₂ accounting',...scm.map(s=>s.policy));
      if (scm.some(s=>s.supply)) entry('CO₂ supply',...scm.map(s=>s.supply));
    }
    root.replaceChildren(table);
    const methods=pair.map(m=>methodLabel(m.method));
    if (JSON.stringify(pair[0].method)===JSON.stringify(pair[1].method)) root.append(node('p',methods[0],'method-note'));
    else entry('LCIA method',...pair.map(m=>Array.isArray(m.method)?m.method.join(' · '):m.method));
  }
  function shortReportedNote(text) {
    if (!text) return '';
    // Only rephrase the known relative-only observation. Never add a test value.
    const match=text.match(/^(.+?) reported a roughly ([\d.]+%) higher capillary absorption coefficient for (.+?) at (\d+) days\. Only the relative change was available/);
    if (!match) return text;
    return 'Capillary absorption coefficient ('+match[4]+' d) ≈ +'+match[2]+' for '+match[3]+'. '+match[1]+' reported only the relative change.';
  }
  function render(data) {
    const pair=[data.reference,data.alternative];
    const headers=pair.map(m=>names.get(m.id)?.short||m.name);
    $('referenceName').textContent=headers[0];
    $('alternativeName').textContent=headers[1];
    const {notices,inline}=comparisonNotes(data);
    const warning=$('comparisonWarnings');
    warning.hidden=!notices.length;
    warning.querySelector('ul').replaceChildren(...notices.map(x=>node('li',x)));
    displayRows(data.rows,inline);
    $('reportedNote').textContent=shortReportedNote(data.reported_note);
    $('reportedNote').hidden=!data.reported_note;
    $('pairNote').textContent=data.rows.length===1?'No performance tests recorded.':'';
    $('pairNote').hidden=data.rows.length!==1;
    mixContext(pair,headers);
    $('pairResults').hidden=false;
  }
  async function runComparison() {
    if (loading || !ref.value || !alt.value || ref.value===alt.value) return;
    loading=true;invalidate();$('pairStatus').textContent='Comparing saved results…';
    try {
      const data=await request('/compare',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({reference_id:ref.value,alternative_id:alt.value})});
      render(data);current=data;
    } catch(e) {showError(e);}
    finally {loading=false;controls();}
  }
  $('pairForm').addEventListener('submit',e=>{e.preventDefault();runComparison();});
  [ref,alt].forEach(s=>s.addEventListener('change',invalidate));
  $('swapMixes').addEventListener('click',()=>{
    const rerun=!!current;
    [ref.value,alt.value]=[alt.value,ref.value];
    invalidate();if (rerun) runComparison();
  });
  $('reloadMixes').addEventListener('click',loadMixes);
  $('exportPair').addEventListener('click',()=>{
    if (!current) return;
    const url=URL.createObjectURL(new Blob([JSON.stringify(current,null,2)],{type:'application/json'}));
    const link=node('a');
    link.href=url;
    link.download='mix-comparison-'+ref.value.slice(0,8)+'-'+alt.value.slice(0,8)+'.json';
    link.click();
    setTimeout(()=>URL.revokeObjectURL(url),2000);
  });
  async function init(){
    await loadMixes();
    const params=new URLSearchParams(location.search);
    const reference=params.get('reference'), alternative=params.get('alternative');
    if ((!reference && !alternative) || !$('pairError').hidden) return;
    if (!mixes.has(reference) || !mixes.has(alternative) || reference === alternative) {
      showError(new Error('This pair is unavailable. Select two saved mixes.'));
      return;
    }
    ref.value=reference;
    alt.value=alternative;
    await runComparison();
  }
  init();
})();
