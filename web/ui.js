'use strict';
const $=id=>document.getElementById(id);
const WorkbenchUI={token:''};
WorkbenchUI.dialogChoice=async dialog=>{
  dialog.returnValue='cancel';
  const choice=new Promise(resolve=>dialog.addEventListener('close',()=>resolve(dialog.returnValue),{once:true}));
  dialog.showModal();
  return await choice;
};
WorkbenchUI.confirmAction=async (title,message,action='确认')=>{
  const dialog=$('confirm-dialog');
  if(dialog.open)return false;
  $('confirm-title').textContent=title;
  $('confirm-message').textContent=message;
  $('confirm-action').textContent=action;
  return await WorkbenchUI.dialogChoice(dialog)==='confirm';
};
WorkbenchUI.element=(tag,text,parent)=>{
  const item=document.createElement(tag);
  if(text!==null&&text!==undefined)item.textContent=text;
  parent?.append(item);return item;
};
WorkbenchUI.numberField=(parent,title,value)=>{
  const label=WorkbenchUI.element('label',title,parent),input=WorkbenchUI.element('input',null,label);
  input.type='number';input.min=0;input.step=1;input.value=value;return input;
};
WorkbenchUI.frameParts=index=>{
  index=Math.max(0,Math.round(index));
  return {seconds:Math.floor(index/60),frame:index%60};
};
let toastTimer;
function toast(message, error=false){$('toast').textContent=message; $('toast').className=error?'error':''; $('toast').hidden=false; clearTimeout(toastTimer); toastTimer=setTimeout(()=>$('toast').hidden=true,6000);}
async function api(path, payload){
  const send=()=>fetch(path,payload===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Workbench-Token':WorkbenchUI.token},body:JSON.stringify(payload)});
  let response=await send(),data=await response.json();
  if(response.status===403&&data.code==='stale-token'){
    const fresh=await fetch('/api/state');const stateData=await fresh.json();
    if(stateData.token){WorkbenchUI.token=stateData.token;response=await send();data=await response.json();}
  }
  if(!response.ok) throw new Error(data.error||'请求失败'); return data;
}
