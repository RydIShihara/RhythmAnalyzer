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
WorkbenchUI.timeLabel=seconds=>{
  const s=Math.floor(Math.max(0,seconds));
  return Math.floor(s/60)+':'+String(s%60).padStart(2,'0');
};
WorkbenchUI.playbackBar=(parent,duration,frameMode=false)=>{
  const el=WorkbenchUI.element,controls=el('div',null,parent);
  controls.className='player-controls';
  const play=el('button','播放',controls);play.dataset.action='play';
  const seek=el('input',null,controls);seek.type='range';seek.min=0;seek.max=duration;
  seek.step=frameMode?1/60:.001;seek.value=0;seek.setAttribute('aria-label','播放进度');
  const clock=el('span',null,controls);clock.className='player-clock';
  const speed=el('select',null,controls);speed.setAttribute('aria-label','播放速度');
  for(const value of [.5,.75,1,1.25,1.5,2])speed.add(new Option(value+'倍',value));
  speed.value=1;
  function updateTime(time,total){
    seek.value=time;
    clock.textContent=WorkbenchUI.timeLabel(time)+' / '+WorkbenchUI.timeLabel(total);
  }
  updateTime(0,duration);
  if(frameMode){
    for(const delta of [-1,1]){
      const button=el('button',delta<0?'上一帧':'下一帧',controls);
      button.onclick=()=>controls.step(delta);
    }
  }
  return {controls,play,seek,speed,updateTime};
};
WorkbenchUI.numberField=(parent,title,value)=>{
  const label=WorkbenchUI.element('label',title,parent),input=WorkbenchUI.element('input',null,label);
  input.type='number';input.min=0;input.step=1;input.value=value;return input;
};
// Seek inside the frame interval to avoid rounding onto the previous frame.
WorkbenchUI.frameSampleTime=index=>(index+0.5)/60;
WorkbenchUI.frameParts=index=>{
  index=Math.max(0,Math.round(index));
  return {seconds:Math.floor(index/60),frame:index%60};
};
let toastTimer;
function toast(message, error=false, action=null){const host=$('toast');host.replaceChildren(document.createTextNode(message));host.className=error?'error':'';if(action){const button=document.createElement('button');button.type='button';button.textContent='撤销';button.onclick=action;host.append(button);}host.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>host.hidden=true,6000);}
async function api(path, payload){
  const send=()=>fetch(path,payload===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Workbench-Token':WorkbenchUI.token},body:JSON.stringify(payload)});
  let response=await send(),data=await response.json();
  if(response.status===403&&data.code==='stale-token'){
    const fresh=await fetch('/api/state?summary=1');const stateData=await fresh.json();
    if(stateData.token){WorkbenchUI.token=stateData.token;response=await send();data=await response.json();}
  }
  if(!response.ok) throw new Error(data.error||'请求失败'); return data;
}
