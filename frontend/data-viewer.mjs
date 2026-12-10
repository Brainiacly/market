// /frontend/data-viewer.mjs
// Progressive enhancement: links remain usable without JavaScript.
const dialog=document.createElement('dialog');dialog.className='data-dialog';dialog.setAttribute('aria-label','Collected market data');
const close=document.createElement('button');close.textContent='Close viewer';close.type='button';
const frame=document.createElement('iframe');frame.title='Monthly market data and column definitions';
dialog.append(close,frame);document.body.append(dialog);
let trigger;
close.addEventListener('click',()=>dialog.close());
dialog.addEventListener('close',()=>{frame.removeAttribute('src');trigger?.focus();});
document.addEventListener('click',event=>{const a=event.target.closest('a.viewer-link');if(!a||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||typeof dialog.showModal!=='function')return;event.preventDefault();trigger=a;frame.src=a.href;dialog.showModal();close.focus();});
