/* Uses the builder's input contract; never trusts a stale displayed calculation. */
(() => {
  const dialog = document.querySelector('#scmItemDialog');
  let pending = false;
  function scmAccountingLabel(item) {
    if (!item.co2_source) return '';
    const source = {C0:'Cement-kiln CO₂', C1:'By-product CO₂', C2:'Merchant liquid CO₂'}[item.co2_source]
      || item.co2_source_label || 'CO₂ source not recorded';
    const accounting = {source_avoided_once:'Source-release scenario',
      c0_source_avoided_once:'Earlier source-release scenario',
      no_additional_source_credit:'No additional source credit',
      legacy_release_minus_storage:'Original paper accounting'}[item.carbon_accounting?.mode]
      || 'Accounting not recorded';
    return `${source} · ${accounting}`;
  }
  document.querySelector('#saveScmItem').addEventListener('click', () => {
    const pathway=collectPayload();
    if(ScmBoundary.missing(pathway.material).length){showView('builder');notify(ScmBoundary.validate(pathway.material),true);return;}
    document.querySelector('#scmItemName').value = document.querySelector('#pathwayName').value || document.querySelector('#materialName').value;
    document.querySelector('#scmItemMessage').textContent = '';
    document.querySelector('#openScmRecipe').hidden = true;
    document.querySelector('#scmItemBoundary').textContent = 'The entry descriptions and calculated scope will be retained in the new material snapshot.';
    dialog.showModal();
  });
  document.querySelector('#closeScmItem').addEventListener('click', () => dialog.close());
  document.querySelector('#scmItemForm').addEventListener('submit', async event => {
    event.preventDefault();
    if (pending) return;
    const button = document.querySelector('#confirmScmItem');
    const message = document.querySelector('#scmItemMessage');
    const payload = {name: document.querySelector('#scmItemName').value, density_kg_m3: document.querySelector('#scmItemDensity').value,
      pathway: collectPayload()};
    if(ScmBoundary.missing(payload.pathway.material).length){dialog.close();showView('builder');notify(ScmBoundary.validate(payload.pathway.material),true);return;}
    pending = true; button.disabled = true; message.textContent = 'Characterizing and saving the 1 kg snapshot…';
    try {
      const response = await fetch('/api/v1/scm-items', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
      const item = await response.json();
      if (!response.ok) throw new Error(item.error || 'Material item could not be created');
      document.querySelector('#scmItemBoundary').innerHTML=ScmBoundary.render(item.boundary_record||item.snapshot?.boundary_record,{title:'Saved material boundary',card:false});
      const accounting = scmAccountingLabel(item);
      message.textContent = `Saved: ${item.name}${accounting?' · '+accounting:''} · ${item.gwp_kg_co2e_kg.toPrecision(5)} kg CO₂e/kg SCM (conditional route GWP).`;
      const link = document.querySelector('#openScmRecipe');
      link.href = '/recipes?scm=' + encodeURIComponent(item.id); link.hidden = false;
      notify('A new SCM material snapshot was saved. It is ready for a recipe.');
    } catch (error) { message.textContent = error.message; }
    finally { pending = false; button.disabled = false; }
  });
})();
