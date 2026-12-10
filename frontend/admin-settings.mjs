// /frontend/admin-settings.mjs
// Save valid administrator edits without refreshing the page or the progress monitor.
export function setupTrainingSettings(form, status, env=globalThis) {
  const key='marketmirror.admin.training-draft.v2';
  let sequence=Promise.resolve(), revision=0, dirty=false, submitting=false, waiting=false;
  function draft() {
    const values=Object.fromEntries(new env.FormData(form));
    delete values.token;
    return values;
  }
  function storeDraft() {
    dirty=true;
    try { env.sessionStorage.setItem(key,JSON.stringify(draft())); } catch { /* unavailable */ }
  }
  function clearDraft() {
    dirty=false;
    try { env.sessionStorage.removeItem(key); } catch { /* unavailable */ }
  }
  function save() {
    storeDraft();
    if (!form.checkValidity()) { status.textContent='Not saved: correct the highlighted setting.'; return sequence; }
    const number=++revision;
    const body=new URLSearchParams(new env.FormData(form));
    status.textContent='Saving training settings…';
    sequence=sequence.then(async()=>{
      const response=await env.fetch('/admin/save-training',{method:'POST',body,headers:{'X-MM-Autosave':'1'},credentials:'same-origin',keepalive:true});
      if (!response.ok || !(await response.json()).saved) throw new Error('Save failed');
      if (number===revision && JSON.stringify(draft())===JSON.stringify(Object.fromEntries([...body].filter(([k])=>k!=='token')))) {
        clearDraft(); status.textContent='Training settings saved.';
      }
    }).catch(()=>{if(number===revision)status.textContent='Not saved. Your draft is retained in this tab; select Save training settings to retry.';});
    return sequence;
  }
  try {
    const previous=JSON.parse(env.sessionStorage.getItem(key)||'null');
    if (previous) {
      for (const field of Array.from(form.elements)) {
        if (!field.name || field.name==='token') continue;
        if (field.type==='checkbox') field.checked=Object.hasOwn(previous,field.name);
        else if (Object.hasOwn(previous,field.name)) field.value=previous[field.name];
      }
      save();
    }
  } catch { /* unavailable or corrupt draft */ }
  form.addEventListener('input',storeDraft);
  form.addEventListener('change',save);
  form.addEventListener('submit',async event=>{
    if(submitting)return;
    event.preventDefault();
    if(waiting)return;waiting=true;
    const button=event.submitter;
    status.textContent='Starting model operation…';
    if(button){button.setAttribute?.('aria-disabled','true');}
    await sequence;
    clearDraft();
    submitting=true;
    form.requestSubmit(button);
  });
  // Keep the draft if the tab is refreshed during a save. In-page navigation waits for the save.
  env.document.addEventListener('click',async event=>{
    const link=event.target.closest('a[href]');
    if (!dirty || !link || event.defaultPrevented || link.target || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || link.getAttribute('href').startsWith('#')) return;
    event.preventDefault(); await save(); env.location.assign(link.href);
  });
}
export function mountTrainingSettings(env=globalThis) {
  const form=env.document?.getElementById('manual-training-form');
  if(form)setupTrainingSettings(form,env.document.getElementById('training-save-status'),env);
}
mountTrainingSettings();
