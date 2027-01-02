'use strict';
async function loadTiming(snapshot=selectionSnapshot()){
  const selected=snapshot;
  const data=await api('/api/timing?'+new URLSearchParams(snapshot));
  if(!selectionCurrent(snapshot))return;
  state.text=data.text;state.original=data.text;state.events=data.events;state.selected=0;
  $('measure-start').value=data.measure_start??'';
  $('note-start').value=data.note_start??'';$('offset').value=data.offset??'0';updateOriginControls();
  state.loadedFolder=selected.folder;state.loadedChart=selected.chart;state.loadedSource=selected.source;
  $('timing-text').value=state.text;markDirty();renderRows();
  updateActions();
  if(data.error){
    $('visual-editor').hidden=true;$('raw-editor').hidden=false;
    document.querySelectorAll('[data-tab]').forEach(tab=>tab.classList.toggle('active',tab.dataset.tab==='raw'));
    toast(data.error,true);
  }
  schedulePreview();
}
function updateOriginControls(){
  for(const field of ['note','measure','offset']){
    const value=$(field==='offset'?field:field+'-start').value.trim(),button=$('convert-'+(field==='offset'?field:field+'-start'));
    button.textContent=value.includes(':')?'转毫秒':'转拍数';button.disabled=state.running||!value;
  }
}
function numberValue(value){const parts=String(value).split('/');return parts.length===2?Number(parts[0])/Number(parts[1]):Number(value);}
function renderRows(){
  updateOriginControls();
  $('timing-rows').replaceChildren();
  state.events.forEach((event,index)=>{
    const row=document.createElement('tr');row.classList.toggle('chosen',index===state.selected);
    const first=document.createElement('td');first.textContent=String(index+1).padStart(2,'0');row.append(first);
    for(const key of ['timestamp','bpm','length','denominator','speed']){
      const td=document.createElement('td'),input=document.createElement('input');input.value=event[key];input.setAttribute('aria-label',`第 ${index+1} 行 ${key}`);input.disabled=state.running;
      if(key==='timestamp'){input.placeholder='毫秒 / 3:3+1/2';input.title=`实际位置：${event.resolved_ms.toFixed(6).replace(/\.?0+$/,'')} ms`;}
      input.onchange=()=>safe(async()=>{const old=event[key];event[key]=input.value;rewriteEvent(index);try{await validate();renderRows();schedulePreview();}catch(error){event[key]=old;rewriteEvent(index);renderRows();throw error;}});
      input.onfocus=()=>{if(state.selected!==index){state.selected=index;highlightRows();lineEditor();}};td.append(input);row.append(td);
    }
    const last=document.createElement('td'),tag=document.createElement('button');tag.className=Object.keys(event.rules).length?'rule-tag':'auto-tag';tag.textContent=Object.keys(event.rules).length?'自定义':'自动';tag.title='编辑第 '+(index+1)+' 行节拍线';
    tag.onclick=e=>{
      e.stopPropagation();state.selected=index;highlightRows();lineEditor();
      $('line-editor').open=true;
      $('line-editor').scrollIntoView({block:'nearest'});
      $('beats').focus({preventScroll:true});
    };
    last.append(tag);row.append(last);
    const actions=document.createElement('td');actions.className='timing-actions';
    for(const [label,target] of [[String(event.timestamp).includes(':')?'转毫秒':'转拍位置',String(event.timestamp).includes(':')?'ms':'beat'],['删除','delete']]){
      const button=document.createElement('button');button.textContent=label;button.disabled=state.running||(target==='delete'&&state.events.length<=1);
      button.onclick=event=>{event.stopPropagation();safe(()=>changeTimingPosition(index,target));};actions.append(button);
    }
    row.append(actions);
    const headings=['序号','位置','BPM','小节总长','分母','倍率','节拍线','操作'];
    [...row.cells].forEach((cell,i)=>cell.dataset.label=headings[i]);
    row.onclick=()=>{state.selected=index;highlightRows();lineEditor();};$('timing-rows').append(row);
  });
  if(!state.events.length){const row=document.createElement('tr'),cell=document.createElement('td');cell.colSpan=8;cell.textContent='暂无 timing。可先分析 Phi 谱面，或在原始文本中填写。';row.append(cell);$('timing-rows').append(row);}
  lineEditor();
}
function highlightRows(){[...$('timing-rows').children].forEach((row,i)=>row.classList.toggle('chosen',i===state.selected));}
async function changeTimingPosition(index,target){
  const snapshot=selectionSnapshot(),text=state.text;
  const result=await api('/api/timing-position',{text,index,target});
  if(!selectionCurrent(snapshot)||state.text!==text)return;
  let message=target==='delete'?`删除第 ${index+1} 条 timing？`:`转换为 ${result.position}？`;
  if(target==='beat'&&!result.exact)message+=`\n已按 1/12 四分拍取最近位置，时间调整 ${result.delta_ms.toFixed(6)} ms。`;
  const shifts=result.changes.filter(change=>target==='delete'||change.index!==index+1);
  if(shifts.length)message+=`\n另有 ${shifts.length} 条拍位置 timing 的实际时刻改变：\n`+shifts.slice(0,5).map(c=>`第${c.index}行：${c.before.toFixed(3)} → ${c.after.toFixed(3)} ms`).join('\n');
  const positionParts=String(result.position??'').split('+');
  const wholeOrHalf=positionParts.length<2||positionParts[1]==='0'||positionParts[1]==='1/2';
  const needsConfirmation=target==='delete'||Math.abs(result.delta_ms??0)>=3||(target==='beat'&&!result.exact&&!wholeOrHalf)||shifts.some(change=>Math.abs(change.after-change.before)>=3);
  if(needsConfirmation&&!await WorkbenchUI.confirmAction(target==='delete'?'删除 Timing':'转换 Timing 位置',message))return;
  if(!selectionCurrent(snapshot)||state.text!==text)return;
  state.text=result.text;state.events=result.events;state.selected=Math.min(index,state.events.length-1);
  $('timing-text').value=state.text;markDirty();renderRows();schedulePreview();
}
$('back-row').onclick=()=>{
  const row=$('timing-rows').children[state.selected];
  row?.scrollIntoView({block:'center'});
  row?.querySelector('input')?.focus({preventScroll:true});
};
function lineEditor(){
  $('back-row').textContent='返回第 '+(state.selected+1)+' 行';
  $('back-row').hidden=!state.events[state.selected];
  const event=state.events[state.selected];
  for(const key of ['beats','accents']){$(key).disabled=!event||state.running;$(key).value=event&&key in event.rules?(event.rules[key].length?event.rules[key].join(', '):'[]'):'';}
  $('apply-lines').disabled=!event||state.running;beatPreview(event);
}
let previewSequence=0;
async function beatPreview(event){
  const sequence=++previewSequence,preview=$('beat-preview');
  preview.replaceChildren();if(!event)return;
  try{
    const rules={};for(const key of ['beats','accents']){const values=parseOffsets($(key).value);if(values!==undefined)rules[key]=values;}
    const text=`timing(0,${event.bpm},${event.length},${event.denominator},${event.speed},${JSON.stringify(rules)});`;
    const data=await api('/api/preview',{text});if(sequence!==previewSequence)return;
    const meta=document.createElement('div');meta.className='preview-meta';
    meta.textContent=`小节长度 ${data.length} 拍 · 细拍线${data.beats_auto?'自动':'自定义'} · 粗拍线${data.accents_auto?'自动':'自定义'}`;preview.append(meta);
    const track=document.createElement('div');track.className='preview-track';preview.append(track);
    function point(kind,value,label){
      const element=document.createElement('span');element.className=kind;element.dataset.position=value;
      element.style.left=(value/data.length*100)+'%';
      if(label!==undefined)element.textContent=label;track.append(element);return element;
    }
    // Quarter-beat subdivisions, with a stronger grid at whole quarter notes.
    const gridStep=data.length>64?Math.ceil(data.length/64):0.25;
    for(let n=0;n<data.length-1e-9;n+=gridStep){
      const whole=Math.abs(n-Math.round(n))<1e-9;
      point('preview-grid'+(whole?' whole':''),n);
      if(whole&&n>0&&n<data.length-Math.min(0.35,data.length*0.08))point('preview-axis-label',n,String(n));
    }
    point('preview-boundary',0);point('preview-boundary',data.length);
    point('preview-axis-label start',0,'0');point('preview-axis-label end',data.length,`${data.length} 拍`);
    for(const [positions,thick] of [[data.beats,false],[data.accents,true]])for(const value of positions){
      const marker=point('preview-beat'+(thick?' thick':data.muted?' muted':''),value);
      marker.title=`${thick?'粗':'细'}拍线：${value} 拍`;
      if(thick){const label=document.createElement('small');label.textContent=value;marker.append(label);}
    }
  }catch(error){
    if(sequence!==previewSequence)return;
    const message=document.createElement('p');message.className='preview-error';message.textContent=error.message;preview.replaceChildren(message);
  }
}
function rewriteEvent(index){
  const event=state.events[index],lines=state.text.split('\n');let count=0;
  for(let n=0;n<lines.length;n++)if(lines[n].trim().startsWith('timing(')){
    if(count++!==index)continue;
    const rules=Object.keys(event.rules).length?','+JSON.stringify(event.rules):'';
    lines[n]=`timing(${event.timestamp},${event.bpm},${event.length},${event.denominator},${event.speed}${rules});`;break;
  }
  state.text=lines.join('\n');$('timing-text').value=state.text;markDirty();
}
async function validate(){
  const snapshot=selectionSnapshot(),text=state.text;
  try{
    const data=await api('/api/validate',{text,source:snapshot.source});
    if(!selectionCurrent(snapshot)||text!==state.text)return;
    state.events=data.events;$('note-start').value=data.note_start??'';$('offset').value=data.offset??'0';updateOriginControls();$('measure-start').value=data.measure_start??'';updateActions();state.selected=Math.min(state.selected,Math.max(0,state.events.length-1));
  }catch(error){if(selectionCurrent(snapshot)&&text===state.text)throw error;}
}
let timingSaveTimer=0,timingWrites=Promise.resolve(),timingWriteRevision=0,rhythmRewriteRevision=0;
function scheduleTimingSave(){
  clearTimeout(timingSaveTimer);
  timingSaveTimer=setTimeout(()=>save(true).catch(error=>{if(state.dirty){$('dirty').textContent='未保存：'+error.message;}}),450);
}
async function save(quiet=false,editsFlushed=false){
  clearTimeout(timingSaveTimer);
  if(!editsFlushed&&activePreview?.flushEdits&&!await activePreview.flushEdits())throw new Error('音符修改尚未保存，请重试');
  const snapshot=selectionSnapshot(),text=state.text;
  const work=timingWrites.catch(()=>{}).then(()=>saveTiming(snapshot,text,quiet));
  timingWrites=work;return work;
}
async function saveTiming(snapshot,text,quiet){
  if(!selectionCurrent(snapshot))return;
  if(snapshot.folder!==state.loadedFolder||snapshot.chart!==state.loadedChart||snapshot.source!==state.loadedSource)throw new Error('请等待当前谱面加载完成');
  if(text===state.original)return;
  const data=await api('/api/timing',{folder:state.loadedFolder,chart:state.loadedChart,source:$('source').value,text});
  if(!selectionCurrent(snapshot))return;
  timingWriteRevision++;
  if(data.rhythm_updates)rhythmRewriteRevision=timingWriteRevision;
  state.original=data.text??text;
  if(state.text===text){state.text=state.original;$('timing-text').value=state.text;}
  markDirty();
  outputsChanged();
  if(!quiet){await validate();if(!selectionCurrent(snapshot))return;renderRows();}
  if(state.text===state.original)schedulePreview();
  if(data.timing_notice)toast(data.timing_notice);
}
async function flushTimingForNoteEdit(){
  if(activePreview?.flushEdits&&!await activePreview.flushEdits())throw new Error('音符修改尚未保存，请重试');
  const previous=timingWriteRevision;
  while(true){
    await originUpdates;
    if(state.text!==state.original){await save(false,true);continue;}
    const waitingFor=timingWriteRevision;
    await timingWrites;
    await originUpdates;
    if(state.text!==state.original)continue;
    if(waitingFor===timingWriteRevision)return timingWriteRevision!==previous;
  }
}
function parseOffsets(text){if(!text.trim())return undefined;if(text.trim()==='[]')return [];return text.split(/[,，]/).map(x=>{x=x.trim();if(!x||!Number.isFinite(numberValue(x)))throw new Error('节拍线位置请填写数字或分数，用逗号分隔');return x;});}
for(const key of ['beats','accents'])$(key).oninput=()=>beatPreview(state.events[state.selected]);
let originUpdates=Promise.resolve();
function queueOriginChange(field,target){
  const snapshot=selectionSnapshot(),raw=$(field==='offset'?'offset':field.replace('_','-')).value.trim();
  const work=originUpdates.catch(()=>{}).then(async()=>{
    if(!selectionCurrent(snapshot))return;
    const previous=state.text;
    try{
      const result=await api('/api/measure-start',{text:previous,value:raw,field,...(target?{target}:{})});
      if(!selectionCurrent(snapshot)||state.text!==previous)return;
      if(target&&(Math.abs(result.delta_ms)>=3||(!result.whole_or_half&&result.delta_ms!==0))
        &&!await WorkbenchUI.confirmAction('转换 Timing 位置',`转换为 ${result.position}，时间调整 ${result.delta_ms.toFixed(6)} ms。`))return;
      if(!selectionCurrent(snapshot)||state.text!==previous)return;
      state.text=result.text;state.events=result.events;$('timing-text').value=state.text;
      $('measure-start').value=result.measure_start??'';$('note-start').value=result.note_start??'';$('offset').value=result.offset??'0';
      markDirty();await validate();renderRows();updateActions();schedulePreview();
      if(result.millisecond_rows.length)toast(`已保持原时间，${result.millisecond_rows.length} 条 timing 改用毫秒位置`);
    }catch(error){if(selectionCurrent(snapshot)&&state.text===previous)await validate();throw error;}
  });
  originUpdates=work;return work;
}
for(const field of ['measure_start','note_start','offset']){
  const id=field==='offset'?'offset':field.replace('_','-');
  $(id).oninput=updateOriginControls;
  $(id).onchange=()=>safe(()=>queueOriginChange(field));
  $('convert-'+id).onclick=()=>safe(async()=>{
    await originUpdates.catch(()=>{});
    await queueOriginChange(field,$(id).value.includes(':')?'ms':'beat');
  });
}
$('reload').onclick=()=>guard(async()=>{await loadTiming();invalidatePreview();});$('save').onclick=()=>safe(save);
$('timing-text').oninput=()=>{state.text=$('timing-text').value;markDirty();schedulePreview();};
document.querySelectorAll('[data-tab]').forEach(button=>button.onclick=()=>safe(async()=>{
  if(button.dataset.tab==='visual'&&state.text.trim()){await validate();renderRows();}
  const visual=button.dataset.tab==='visual';$('visual-editor').hidden=!visual;$('raw-editor').hidden=visual;
  document.querySelectorAll('[data-tab]').forEach(tab=>tab.classList.toggle('active',tab===button));
}));
$('apply-lines').onclick=()=>safe(async()=>{
  const event=state.events[state.selected],previous={...event.rules};
  for(const key of ['beats','accents']){const values=parseOffsets($(key).value);if(values===undefined)delete event.rules[key];else event.rules[key]=values;}
  rewriteEvent(state.selected);try{await validate();renderRows();schedulePreview();}catch(error){event.rules=previous;rewriteEvent(state.selected);throw error;}
});
