// /frontend/admin-live.mjs
const busy=new WeakSet();
function pending(form,button){
  if(!button)return;
  button.dataset.mmLabel=button.textContent;button.textContent='Starting…';button.setAttribute('aria-disabled','true');form.setAttribute('aria-busy','true');
}
document.addEventListener('submit',event=>{
  const form=event.target;if(!(form instanceof HTMLFormElement)||form.method.toLowerCase()!=='post')return;
  if(busy.has(form)){event.preventDefault();return;}
  if(event.defaultPrevented)return;busy.add(form);pending(form,event.submitter);
});
window.addEventListener('pageshow',()=>document.querySelectorAll('button[data-mm-label]').forEach(button=>{button.textContent=button.dataset.mmLabel;delete button.dataset.mmLabel;button.removeAttribute('aria-disabled');button.form?.removeAttribute('aria-busy');busy.delete(button.form);}));
async function refresh(region){
  const url=region.dataset.live;if(!url||document.hidden)return;
  try{const response=await fetch(url,{cache:'no-store',credentials:'same-origin'});if(!response.ok)return;
    const doc=new DOMParser().parseFromString(await response.text(),'text/html');const next=doc.querySelector('.live-region');if(!next)return;
    if(region.innerHTML!==next.innerHTML&&!region.contains(document.activeElement)&&!region.querySelector('form[aria-busy=true]')){
      const opened=[...region.querySelectorAll('details')].map(x=>x.open);region.innerHTML=next.innerHTML;
      region.querySelectorAll('details').forEach((x,i)=>{if(opened[i])x.open=true;});
      region.dataset.live=next.dataset.live||'';
    }
  }catch{/* Keep visible content on connection failure. */}
}
async function poll(){for(const region of document.querySelectorAll('.live-region[data-live]'))await refresh(region);setTimeout(poll,3000);}poll();
