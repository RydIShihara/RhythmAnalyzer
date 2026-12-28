'use strict';
window.VideoCache=(()=>{
  let current=null;
  function size(bytes){
    if(bytes===0)return '0 B';
    const units=['B','KiB','MiB','GiB','TiB'],index=Math.min(Math.floor(Math.log(bytes)/Math.log(1024)),units.length-1);
    return (bytes/1024**index).toFixed(index===0?0:2)+' '+units[index];
  }
  async function open({api,onDeleting,onDeleted}){
    if(current){current.focus();return;}
    const dialog=document.createElement('dialog');dialog.className='cache-dialog';current=dialog;document.body.append(dialog);
    let data,files=[],busy=false;
    const selected=new Set(),groups=[];
    const key=file=>JSON.stringify([file.folder,file.name]);
    function el(tag,text,host=dialog){const item=document.createElement(tag);if(text!==null)item.textContent=text;host.append(item);return item;}
    const heading=el('div',null);heading.className='section-title';el('h2','缓存清理',heading);
    const close=el('button','关闭',heading);
    const summary=el('p','正在读取视频文件…');
    const toolbar=el('div',null);toolbar.className='button-row';
    const allLabel=el('label',null,toolbar),all=el('input',null,allLabel);all.type='checkbox';allLabel.append('全选');
    const refresh=el('button','刷新',toolbar),remove=el('button','删除选中',toolbar);remove.className='cache-delete';remove.disabled=true;
    const selectedSummary=el('span','未选择文件',toolbar);
    const status=el('p','');status.setAttribute('role','status');
    const wrapper=el('div',null);wrapper.className='cache-table-wrap';
    const table=el('table',null,wrapper);
    function update(){
      const chosen=files.filter(file=>selected.has(key(file)));
      selectedSummary.textContent='已选 '+chosen.length+' 个文件，共 '+size(chosen.reduce((sum,file)=>sum+file.size,0));
      remove.disabled=busy||!chosen.length;refresh.disabled=busy;close.disabled=busy;
      for(const {input,items} of [{input:all,items:files},...groups]){
        const count=items.filter(file=>selected.has(key(file))).length;
        input.checked=items.length>0&&count===items.length;input.indeterminate=count>0&&count<items.length;input.disabled=busy||!items.length;
      }
    }
    function bind(input,items){groups.push({input,items});input.onchange=()=>{for(const file of items){if(input.checked)selected.add(key(file));else selected.delete(key(file));}update();};}
    function choice(host,text,items){const label=el('label',null,host),input=el('input',null,label);input.type='checkbox';label.append(text);bind(input,items);return label;}
    function render(){
      table.replaceChildren();groups.length=0;
      const folders=data.folders.filter(folder=>folder.files.length);
      files=data.folders.flatMap(folder=>folder.files.map(file=>({...file,folder:folder.folder})));
      summary.textContent=folders.length+' 个文件夹，'+files.length+' 个视频及临时文件，共 '+size(data.size);
      const header=el('tr',null,el('thead',null,table));el('th','谱面文件夹 / 合计',header);
      for(const category of data.categories){
        const items=files.filter(file=>file.category===category.id),cell=el('th',null,header);
        choice(cell,category.name,items);el('small',size(items.reduce((sum,file)=>sum+file.size,0)),cell);
      }
      const body=el('tbody',null,table);
      for(const folder of folders){
        const row=el('tr',null,body),items=files.filter(file=>file.folder===folder.folder),name=el('td',null,row);
        choice(name,folder.folder,items);el('small',size(folder.size),name);
        for(const category of data.categories){
          const cell=el('td',null,row),matches=items.filter(file=>file.category===category.id);
          if(!matches.length){el('span','—',cell);continue;}
          choice(cell,size(matches.reduce((sum,file)=>sum+file.size,0)),matches);
          const details=el('details',null,cell);el('summary',matches.length+' 个文件',details);
          for(const file of matches){const label=choice(details,file.name+' · '+size(file.size),[file]);label.className='cache-file';}
        }
      }
      if(!folders.length){const cell=el('td','没有可清理的视频缓存',el('tr',null,body));cell.colSpan=data.categories.length+1;}
      update();
    }
    async function load(){
      busy=true;update();
      try{data=await api('/api/video-cache');selected.clear();render();}
      finally{busy=false;update();}
    }
    function fail(error){status.textContent=error.message;}
    all.onchange=()=>{for(const file of files){if(all.checked)selected.add(key(file));else selected.delete(key(file));}update();};
    refresh.onclick=()=>{status.textContent='';load().catch(fail);};
    remove.onclick=async()=>{
      const chosen=files.filter(file=>selected.has(key(file))),total=chosen.reduce((sum,file)=>sum+file.size,0);
      if(!chosen.length||!await WorkbenchUI.confirmAction('删除视频缓存','删除选中的 '+chosen.length+' 个视频文件（'+size(total)+'）？','删除'))return;
      busy=true;update();
      try{
        await onDeleting?.();
        const result=await api('/api/video-cache/delete',{files:chosen});
        status.textContent='已删除 '+result.deleted+' 个文件，释放 '+size(result.size)+(result.errors.length?'。'+result.errors.map(item=>item.folder+'/'+item.name+'：'+item.error).join('；'):'。');
        await load();await onDeleted?.();
      }catch(error){fail(error);}finally{busy=false;update();}
    };
    dialog.addEventListener('cancel',event=>{if(busy)event.preventDefault();});
    close.onclick=()=>dialog.close();dialog.addEventListener('close',()=>{current=null;dialog.remove();});
    dialog.showModal();await load().catch(fail);
  }
  return {open};
})();

'use strict';
const state = {token:'', charts:[], events:[], selected:0, text:'', original:'', dirty:false, running:false, lastStatus:'idle', pending:null, loadedFolder:'', loadedChart:3, loadedSource:''};
let selectionVersion=0,jobPollVersion=0;
function tabSettings(){
  try{return JSON.parse(sessionStorage.getItem('workbench-tab')||'{}')||{};}catch{return {};}
}
function selectionSnapshot(){return {version:selectionVersion,folder:$('folder').value,chart:Number($('chart').value),source:$('source').value};}
function selectionCurrent(snapshot){return snapshot.version===selectionVersion&&snapshot.folder===$('folder').value&&snapshot.chart===Number($('chart').value)&&snapshot.source===$('source').value;}
function persistSelection(payload,snapshot){
  if(!selectionCurrent(snapshot))return;
  try{sessionStorage.setItem('workbench-tab',JSON.stringify({...tabSettings(),...payload}));}catch{}
}

let stepCompletion={key:'',steps:{},files:{}};
let stepRequest=0,stepChecked=0,stepTimer=0;
function stepSelectionKey(){return JSON.stringify({...current(),source:$('source').value});}
async function refreshStepCompletion(){
  if(!$('folder').value)return;
  const request=++stepRequest;stepChecked=Date.now();
  const snapshot=selectionSnapshot(),key=stepSelectionKey(),params=new URLSearchParams({...current(),source:$('source').value,detail:'1'});
  const status=await api('/api/completed-steps?'+params);
  if(!selectionCurrent(snapshot)||request!==stepRequest)return;
  stepCompletion={key,...status};updateActions();
}
function outputsChanged(){
  clearTimeout(stepTimer);
  stepTimer=setTimeout(()=>refreshStepCompletion().catch(()=>{}),150);
}
window.WorkbenchPlayback={toggle(){activePreview?.toggle?.();}};
for(const type of ['keydown','keyup'])window.addEventListener(type,event=>{
  if(event.code!=='Space'&&event.key!==' ')return;
  if(event.isComposing)return;
  const target=event.target instanceof Element?event.target:null;
  if(window.CoverPanel?.isOpen()){
    if(target?.closest('textarea,[contenteditable]:not([contenteditable="false"]),input:not([type]),input[type="text"]'))return;
    event.preventDefault();event.stopImmediatePropagation();
    if(type==='keydown'&&!event.repeat)window.CoverPanel.toggle();return;
  }
  if(target?.closest('dialog,textarea,select,[contenteditable]:not([contenteditable="false"]),input:not([type="range"]):not([type="checkbox"]):not([type="radio"]):not([type="button"]):not([type="submit"]):not([type="reset"]):not([type="file"]):not([type="color"])'))return;
  event.preventDefault();event.stopImmediatePropagation();
  if(type==='keydown'&&!event.repeat)window.WorkbenchPlayback.toggle();
},{capture:true});
function current(){return {folder:$('folder').value,chart:Number($('chart').value)};}
function query(){return new URLSearchParams({...current(),source:$('source').value}).toString();}
function markDirty(){state.dirty=state.text!==state.original; $('dirty').textContent=state.dirty?'待自动保存':'已保存';if(state.dirty)scheduleTimingSave();}
// Library and navigation only change the workspace view.
const compactShelf=matchMedia('(max-width: 960px)');
let gameFilter='all',sortByName=false;
const shelf=$('shelf'),drawer=$('drawer'),toggleShelf=$('toggle-shelf');
function syncShelf(){
  if(drawer.open)drawer.close();
  if(compactShelf.matches)drawer.append(shelf);
  else document.body.insertBefore(shelf,drawer);
  toggleShelf.setAttribute('aria-expanded',!compactShelf.matches&&!document.body.classList.contains('collapsed'));
}
compactShelf.addEventListener('change',syncShelf);
syncShelf();
toggleShelf.onclick=()=>{
  if(compactShelf.matches){
    drawer.showModal();toggleShelf.setAttribute('aria-expanded','true');
    $('search').focus({preventScroll:true});
  }else toggleShelf.setAttribute('aria-expanded',!document.body.classList.toggle('collapsed'));
  revealSelection();
};
drawer.onclose=()=>{if(compactShelf.matches)toggleShelf.setAttribute('aria-expanded','false');};
drawer.onclick=e=>{if(e.target===drawer)drawer.close();};
$('close-shelf').onclick=()=>drawer.close();
function revealSelection(){
  const list=$('library'),item=list.querySelector('.active');
  if(!item||!list.clientHeight)return;
  const y=item.offsetTop-list.scrollTop;
  if(y<0||y+item.offsetHeight>list.clientHeight)list.scrollTop=item.offsetTop-(list.clientHeight-item.offsetHeight)/2;
}
$('filters').onclick=e=>{
  const filter=e.target.closest('[data-game]');if(!filter)return;
  gameFilter=filter.dataset.game;
  for(const chip of $('filters').children)chip.setAttribute('aria-pressed',chip===filter);
  library(true);
};
$('sort-library').onclick=()=>{
  sortByName=!sortByName;
  $('sort-library').textContent=sortByName?'名称 A–Z':'最近修改 ↓';library(true);
};
const sectionLinks=[...document.querySelectorAll('header nav a')];
let navPending=false;
function highlightSection(){
  navPending=false;
  const root=document.documentElement;
  const last=root.scrollHeight>innerHeight+2&&scrollY+innerHeight>=root.scrollHeight-2;
  const selected=last?sectionLinks.at(-1):sectionLinks.filter(a=>$(a.hash.slice(1)).getBoundingClientRect().top<=96).at(-1)||sectionLinks[0];
  for(const link of sectionLinks){
    if(link===selected)link.setAttribute('aria-current','location');
    else link.removeAttribute('aria-current');
  }
}
function scheduleHighlight(){if(!navPending){navPending=true;requestAnimationFrame(highlightSection);}}
window.addEventListener('scroll',scheduleHighlight,{passive:true});
new ResizeObserver(scheduleHighlight).observe(document.querySelector('.workspace'));
function focusPreview(enabled,{writeHash=true,scroll=true}={}){
  document.body.classList.toggle('focused',enabled);
  $('focus-preview').setAttribute('aria-pressed',enabled);
  $('focus-preview').querySelector('span').textContent=enabled?'退出专注':'专注预览';
  if(writeHash){const url=location.pathname+location.search+(enabled?'#focus':'');history.replaceState(null,'',url);}
  if(scroll)$('play').scrollIntoView({block:'start'});
}
$('focus-preview').onclick=()=>focusPreview(!document.body.classList.contains('focused'));
window.addEventListener('hashchange',event=>{
  const nextHash=new URL(event.newURL).hash,previousHash=new URL(event.oldURL).hash;
  if(nextHash==='#focus')focusPreview(true,{writeHash:false});
  else if(previousHash==='#focus')focusPreview(false,{writeHash:false,scroll:false});
});
$('dock-log').onclick=()=>{
  if(document.body.classList.contains('focused'))focusPreview(false);
  $('log-details').open=true;
  $('log-details').scrollIntoView({block:'start'});
  $('log-details').querySelector('summary').focus({preventScroll:true});
};
$('dock-cancel').onclick=()=>$('cancel').click();
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&document.body.classList.contains('focused')&&!document.querySelector('dialog[open]'))focusPreview(false);
});
function library(reset=false){
  const search=$('search').value.trim().toLowerCase(),list=$('library'),old=list.scrollTop;
  const items=state.charts.filter(item=>item.folder.toLowerCase().includes(search)&&
    (gameFilter==='all'||Object.values(item.sources).includes(gameFilter)));
  if(sortByName)items.sort((a,b)=>a.folder.localeCompare(b.folder,'zh-CN',{numeric:true}));
  $('chart-count').textContent=items.length;
  const rows=document.createDocumentFragment();
  for(const item of items){
    const button=document.createElement('button'),badge=document.createElement('span'),name=document.createElement('span');
    const phi=item.sources[item.default_chart??Math.max(...item.charts)]==='phi';
    badge.textContent=phi?'P':'A';badge.className=phi?'game phi':'game';
    name.textContent=item.folder;button.title=item.folder;
    button.append(badge,name);
    button.setAttribute('aria-label',(phi?'Phigros':'Arcaea')+' '+item.folder);
    if(item.folder===$('folder').value){button.classList.add('active');button.setAttribute('aria-current','true');}
    button.onclick=()=>guard(async()=>{
      if(drawer.open)drawer.close();
      $('folder').value=item.folder;await selectChart(true);
    });
    rows.append(button);
  }
  if(!items.length){
    const empty=document.createElement('p');empty.className='empty';
    empty.textContent=state.charts.length?'没有匹配的谱面':'导入谱面后会显示在这里';rows.append(empty);
  }
  list.replaceChildren(rows);list.scrollTop=reset?0:old;
  if(!reset)revealSelection();
}
async function guard(action){try{await flushTimingForNoteEdit();if(state.dirty)await save(true);}catch{state.pending=action;$('unsaved-dialog').showModal();return;}await safe(action);}
async function safe(action){try{await action();}catch(error){toast(error.message,true);}}
const recentSelectionKey='workbench-last-selection';
function initialSelection(charts,tab,config){
  let recent;
  try{recent=JSON.parse(localStorage.getItem(recentSelectionKey));}catch{}
  for(const saved of [tab,recent,config]){
    const item=charts.find(c=>c.folder===saved?.folder);
    if(!item)continue;
    const chart=Number(saved.chart);
    if(!item.charts.includes(chart))return {folder:item.folder,chart:item.default_chart};
    const source=saved!==config&&['arcaea','phi'].includes(saved.source)?saved.source:undefined;
    return {folder:item.folder,chart,source};
  }
  return {folder:charts[0]?.folder,chart:charts[0]?.default_chart};
}
async function selectChart(resetChart=false,persist=true,refreshFolder=resetChart,initialSource,restoredChart){
  const version=++selectionVersion;
  state.running=false;$('task-dock').hidden=true;OverwritePrompt.update(null);
  clearTimeout(previewTimer);closePreview();previewSequence++;
  $('artifacts').replaceChildren();
  if(refreshFolder){
    const folder=$('folder').value,fresh=await api('/api/state?'+new URLSearchParams({folder}));
    if(version!==selectionVersion||$('folder').value!==folder)return;
    state.charts=state.charts.map(item=>item.folder===folder?(fresh.charts[0]||item):item);
  }
  const item=state.charts.find(item=>item.folder===$('folder').value);if(!item)return;
  const previous=restoredChart??Number($('chart').value);$('chart').replaceChildren();
  for(const number of item.charts){const option=document.createElement('option');option.value=number;option.textContent=number;$('chart').append(option);}
  $('chart').value=resetChart?(item.default_chart??Math.max(...item.charts)):(item.charts.includes(previous)?previous:item.charts[0]);
  $('source').value=initialSource||item.sources[$('chart').value]||'arcaea';
  updateActions();
  const snapshot=selectionSnapshot(),params=new URLSearchParams(snapshot);
  const song=await api('/api/song-config?'+params);if(!selectionCurrent(snapshot))return;
  $('song-title').value=song.song_title||song.cover_title||'';
  $('topview-side').value=song.side||'dark';
  $('base-bpm').value=song.base_bpm??'';
  $('arc-fragment').value=song['arc_fragment_'+$('chart').value]??'default';
  $('phi-fallback').value=song['phi_fallback_'+$('chart').value]??'128';
  if(persist){
    const selection={folder:snapshot.folder,chart:snapshot.chart,source:snapshot.source};
    // 升级时可沿用原标签页的选曲，之后刷新旧标签不覆盖最近的主动选择。
    const migrate=restoredChart!==undefined&&tabSettings().folder===selection.folder;
    persistSelection(selection,snapshot);
    try{
      if(restoredChart===undefined||(migrate&&!localStorage.getItem(recentSelectionKey))){
        localStorage.setItem(recentSelectionKey,JSON.stringify(selection));
      }
    }catch{}
  }
  if(!selectionCurrent(snapshot))return;
  $('title').textContent=$('song-title').value||item.folder;$('timing-name').textContent=`timing_${$('chart').value}.txt`;
  library();updateActions();await Promise.all([poll(snapshot,false),refreshStepCompletion()]);if(!selectionCurrent(snapshot))return;await loadTiming(snapshot);if(!selectionCurrent(snapshot))return;await artifacts(snapshot);if(selectionCurrent(snapshot))schedulePreview();
}
function updateActions(){
  const phi=$('source').value==='phi';
  $('game-badge').textContent=(phi?'Phigros':'Arcaea')+'  ·  '+$('chart').value;
  $('game-badge').classList.toggle('phi',phi);
  $('base-bpm-setting').hidden=phi;
  $('phi-fallback-setting').hidden=!phi;
  $('arc-fragment-setting').hidden=phi;
  $('base-bpm').disabled=state.running;
  $('arc-fragment').disabled=state.running;
  let stepNumber=0;
  for(const button of $('steps').querySelectorAll('button')){
    button.hidden=false;
    if(!button.hidden)button.querySelector('.step-number').textContent=String(++stepNumber).padStart(2,'0');
  }
  $('steps').style.setProperty('--step-count',6);
  $('steps').querySelector('[data-stage="prepare"] small').textContent=phi?'提取音符与 BPM 分组':'AFF 预处理';
  $('steps').querySelector('[data-stage="video"] small').textContent=phi?'打击音与节奏视频':'音频、节奏与俯视';
  $('cancel').disabled=!state.running;
  if(state.running&&$('task-dock').hidden)renderTaskDock();
  $('task-dock').hidden=!state.running;
  $('task-indicator').hidden=!state.running;
  document.querySelectorAll('[data-stage]').forEach(button=>button.disabled=state.running||!$('folder').value);
  const statusMatches=stepCompletion.key===stepSelectionKey();
  for(const button of document.querySelectorAll('[data-stage]')){
    const status=statusMatches?stepCompletion.steps[button.dataset.stage]:null;
    const cover=button.dataset.stage==='cover';
    const label=button.querySelector('span:last-child');
    label.classList.toggle('stale-output',status==='stale');
    label.textContent=status==='current'?(cover?'已生成':'最新'):status==='stale'?'待更新':'↗';
    if(button.dataset.status!==(status||'missing'))button.dataset.status=status||'missing';
    button.title=status==='current'?(cover?'封面已生成':'输出与当前输入匹配'):status==='stale'?'输入已变化或缺失，需要重新生成':'尚未完成';
  }
  for(const label of $('artifacts').querySelectorAll('[data-output-name]')){
    label.hidden=!statusMatches||stepCompletion.files[label.dataset.outputName]!=='stale';
  }
  for(const id of ['source','song-title','offset','volume','note-start','measure-start','version','a192','reload','save','timing-text'])$(id).disabled=state.running;
  for(const id of ['beats','accents','apply-lines'])$(id).disabled=state.running||!state.events.length;
  document.querySelectorAll('#timing-rows input').forEach(input=>input.disabled=state.running);
  if(state.loadedFolder!==$('folder').value||state.loadedChart!==Number($('chart').value)||state.loadedSource!==$('source').value){
    for(const id of ['save','song-title','timing-text','note-start','beats','accents','apply-lines'])$(id).disabled=true;
    document.querySelectorAll('[data-stage]').forEach(button=>button.disabled=true);
    document.querySelectorAll('#timing-rows input').forEach(input=>input.disabled=true);
  }
  updateOriginControls();
  const arcaea=$('source').value==='arcaea',liveActive=!$('preview-panel').hidden&&!state.finalMode&&!state.filePreview;
  $('topview-layout').hidden=!liveActive;
  $('live-playback').hidden=!liveActive;
  $('topview-layout').classList.toggle('no-topview',!arcaea);
  $('view-options').hidden=!arcaea||!liveActive;
  $('topview-content').hidden=!arcaea;
  document.querySelector('.preview-launcher').classList.toggle('with-topview',arcaea&&liveActive);
  $('preview-description').textContent=state.filePreview?'正在查看输出文件':state.finalMode?'最终画布 1920×1080，60 fps，按首音对齐并裁取共同时间区间。':arcaea?'俯视图读取原始 AFF，与节奏图同步播放。':'按当前 Timing 滚动，点击音符即可编辑。';
  for(const id of ['topview-side','topview-skin','topview-beats'])$(id).disabled=state.running;
  const workflow=$('workflow-summary');
  const workflowMessage=$('workflow-message');$('open-live-edit').disabled=!$('folder').value||state.running||
    state.loadedFolder!==$('folder').value||state.loadedChart!==Number($('chart').value)||state.loadedSource!==$('source').value;
  if(!$('folder').value)workflowMessage.textContent='选择谱面后显示当前状态和建议的下一步。';
  else if(!statusMatches)workflowMessage.textContent='正在读取当前难度的产物状态…';
  else{
    const steps=stepCompletion.steps||{},stale=value=>value==='stale'||value==='missing';
    if(stale(steps.prepare))workflowMessage.textContent='下一步：处理谱面。日常修改请使用即时编辑；重处理会按所选方式改变现有处理谱。';
    else if(stale(steps.analyze))workflowMessage.textContent='节奏分析待更新，重新分析可能覆盖手动时值。';
    else if(stale(steps.video))workflowMessage.textContent='谱面与节奏已处理。渲染素材会生成节奏图、音频及视频，无需重复手动绘制节奏图。';
    else if(stale(steps.compose))workflowMessage.textContent='主要渲染产物已就绪，合成视频待更新。可直接返回即时编辑继续操作。';
    else workflowMessage.textContent='当前谱面产物与输入匹配。可直接打开即时编辑继续操作，或按需重新生成输出。';
  }
}
function topviewOptions(){return {side:$('topview-side').value,skin:$('topview-skin').value,view_beats:$('topview-beats').value};}
async function loadTopviewSkins(){
  const skins=await api('/api/topview-skins'),previous=$('topview-skin').value;
  $('topview-skin').replaceChildren();
  for(const skin of skins)$('topview-skin').add(new Option(skin.name,skin.id));
  if(Array.from($('topview-skin').options).some(option=>option.value===previous))$('topview-skin').value=previous;
}
function durationLabel(seconds){if(seconds===null||seconds===undefined||!Number.isFinite(seconds))return '估算中';seconds=Math.max(0,Math.round(seconds));return seconds>=60?`${Math.floor(seconds/60)} 分 ${seconds%60} 秒`:`${seconds} 秒`;}
async function artifacts(snapshot=selectionSnapshot()){
  if(!snapshot.folder)return;const files=await api('/api/artifacts?'+new URLSearchParams(snapshot));if(!selectionCurrent(snapshot))return;$('artifacts').replaceChildren();
  if(!files.length){const empty=document.createElement('div');empty.className='empty';empty.textContent='尚无生成结果';$('artifacts').append(empty);return;}
  for(const file of files){
    const row=document.createElement('div');row.className='artifact';
    const icon=document.createElement('span');icon.className='file-icon';icon.textContent=file.name.split('.').pop().toUpperCase();
    const info=document.createElement('div'),name=document.createElement('div'),size=document.createElement('small');name.className='artifact-name';name.textContent=file.name;size.textContent=file.size>1048576?(file.size/1048576).toFixed(1)+' MB':(file.size/1024).toFixed(1)+' KB';
    const status=document.createElement('small');status.className='stale-output';status.dataset.outputName=file.name;status.textContent='待更新';
    status.hidden=stepCompletion.key!==stepSelectionKey()||stepCompletion.files[file.name]!=='stale';info.append(name,size,status);
    const preview=document.createElement('button');preview.textContent='预览';preview.onclick=()=>safe(()=>previewFile(file));
    const download=document.createElement('a');download.textContent='下载';download.href=file.url;download.download=file.name;
    row.append(icon,info,preview,download);$('artifacts').append(row);
  }
}
$('search').oninput=()=>library(true);
$('open-live-edit').onclick=()=>guard(()=>livePreview(true));
$('song-title').onchange=()=>safe(async()=>{
  const snapshot=selectionSnapshot(),value=$('song-title').value.trim();
  if(!snapshot.folder||snapshot.folder!==state.loadedFolder||snapshot.chart!==state.loadedChart)return;
  const saved=await api('/api/song-config',{...current(),song_title:value});
  if(!selectionCurrent(snapshot))return;
  $('title').textContent=saved.resolved_title;
  if($('song-title').value.trim()===value)$('song-title').value=saved.song_title||'';
  toast('曲名已保存');
});
$('import-chart').onclick=()=>ChartImport.open(async()=>{
  const data=await api('/api/state'),folder=$('folder').value;
  state.charts=data.charts;$('chart-count').textContent=state.charts.length;
  $('folder').replaceChildren(...state.charts.map(item=>new Option(item.folder,item.folder)));
  if(state.charts.some(item=>item.folder===folder))$('folder').value=folder;
  else if(state.charts.length){await selectChart(true,!state.running,false);return;}
  library();updateActions();
});
$('phi-fallback').onchange=()=>safe(async()=>{
  await api('/api/song-config',{...current(),phi_fallback:$('phi-fallback').value});
  toast('当前难度兜底网格已保存，重新分析节奏后生效');
});
$('video-cache').onclick=()=>safe(()=>VideoCache.open({api,onDeleting:()=>{clearTimeout(previewTimer);closePreview();},onDeleted:async()=>{await artifacts();await refreshStepCompletion();}}));
$('folder').onchange=()=>{const chosen=$('folder').value;$('folder').value=state.loadedFolder;guard(async()=>{$('folder').value=chosen;await selectChart(true);});};
$('chart').onchange=()=>{const chosen=$('chart').value;$('chart').value=state.loadedChart;guard(async()=>{$('chart').value=chosen;await selectChart();});};
$('source').onchange=()=>{const chosen=$('source').value;$('source').value=state.loadedSource||'arcaea';guard(async()=>{await selectChart(false,true,false,chosen);});};
for(const id of ['base-bpm','arc-fragment'])$(id).onchange=()=>safe(async()=>{
  if(id==='base-bpm'){
    const value=Number($('base-bpm').value);if(!Number.isFinite(value)||value<=0)throw new Error('Base BPM 必须为正数');
    await api('/api/song-config',{...current(),base_bpm:value});
    toast('Base BPM 已保存，整首歌所有难度共用');
  }else{
    await api('/api/song-config',{...current(),arc_fragment:$('arc-fragment').value});
    toast('当前难度碎蛇设置已保存；只有运行“处理谱面”才会应用');
  }
  if(id==='base-bpm')schedulePreview();
});
for(const id of ['volume','version','a192'])$(id).onchange=()=>safe(async()=>{
  const snapshot=selectionSnapshot();
  const payload=current();payload.offset=$('offset').value.trim();payload.volume=Number($('volume').value);
  for(const key of ['version','a192'])payload[key]=Number($(key).checked);
  persistSelection(payload,snapshot);if(!selectionCurrent(snapshot))return;toast('本标签页设置已保存');schedulePreview();
});
document.querySelectorAll('[data-stage]').forEach(button=>button.onclick=()=>safe(()=>button.dataset.stage==='compose'?finalPreview():button.dataset.stage==='cover'?CoverPanel.open({api,selection:{...current(),source:$('source').value},onSideChange:value=>{$('topview-side').value=value;},onTitleChange:value=>{$('song-title').value=value;$('title').textContent=value;},onSaved:async()=>{await artifacts();await refreshStepCompletion();},onClose:()=>schedulePreview()}):run(button.dataset.stage)));
$('cancel').onclick=()=>safe(async()=>{await api('/api/cancel',current());toast('正在停止当前谱面的任务');});
$('refresh-artifacts').onclick=()=>safe(async()=>{await refreshStepCompletion();await artifacts();});
$('view-options').onclick=()=>$('view-dialog').showModal();
for(const id of ['topview-side','topview-skin','topview-beats'])$(id).onchange=()=>safe(async()=>{
  if(id==='topview-side')await api('/api/song-config',{...current(),side:$('topview-side').value});
  try{const {side,...preferences}=topviewOptions();localStorage.setItem('workbench-topview',JSON.stringify(preferences));}catch{}
  if($('source').value==='arcaea')await activePreview?.refreshTopview?.();
});
$('unsaved-cancel').onclick=()=>{$('unsaved-dialog').close();state.pending=null;};
$('unsaved-discard').onclick=()=>safe(async()=>{const action=state.pending;state.pending=null;$('unsaved-dialog').close();state.text=state.original;markDirty();await action();});
$('unsaved-save').onclick=()=>safe(async()=>{await flushTimingForNoteEdit();await save();const action=state.pending;state.pending=null;$('unsaved-dialog').close();await action();});
window.addEventListener('beforeunload',event=>{if(state.dirty){event.preventDefault();event.returnValue='';}});

async function init(){
  const data=await api('/api/state');WorkbenchUI.token=data.token;state.charts=data.charts;$('chart-count').textContent=data.charts.length;
  await loadTopviewSkins();
  try{const preferences=JSON.parse(localStorage.getItem('workbench-topview')||'{}');
    for(const [key,id] of [['skin','topview-skin'],['view_beats','topview-beats']])
      if(preferences[key]!==undefined){
        const value=String(preferences[key]);if(key!=='skin'||Array.from($(id).options).some(option=>option.value===value))$(id).value=value;
      }
  }catch{}
  for(const item of data.charts){const option=document.createElement('option');option.value=item.folder;option.textContent=item.folder;$('folder').append(option);}
  const saved=tabSettings(),prefs={...data.config,...saved};
  const start=initialSelection(data.charts,saved,data.config);
  if(start.folder)$('folder').value=start.folder;
  for(const key of ['offset','volume'])$(key).value=prefs[key];for(const key of ['version','a192'])$(key).checked=!!prefs[key];
  const missing=Object.entries(data.dependencies).filter(([,ready])=>!ready).map(([name])=>name);if(!data.ffmpeg)missing.push('FFmpeg');
  $('environment').textContent=missing.length?'缺少依赖：'+missing.join('、'):'● 渲染依赖已就绪';$('environment').classList.toggle('warning',!!missing.length);
  if(data.charts.length)await selectChart(false,true,false,start.source,start.chart);
  if(location.hash==='#focus')focusPreview(true,{writeHash:false});
  let pollTimer=0,polling=false;
  async function pollAgain(){
    clearTimeout(pollTimer);
    if(polling)return;
    polling=true;
    try{await poll();}catch(error){$('connection').textContent='本地服务已断开';$('connection').title=error.message;}
    finally{
      polling=false;
      if(Date.now()-stepChecked>(document.hidden?60000:15000))outputsChanged();
      pollTimer=setTimeout(pollAgain,state.running?1200:document.hidden?5000:3000);
    }
  }
  document.addEventListener('visibilitychange',()=>{if(!document.hidden){outputsChanged();pollAgain();}});
  pollTimer=setTimeout(pollAgain,1200);
}
safe(init);
