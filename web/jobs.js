'use strict';
window.OverwritePrompt=(()=>{
  let dialog=null,active=null,deadline=0,timer=0,sending=false,send=null;
  let files,countdown,overwrite,skip,cancel;
  function close(){
    clearInterval(timer);timer=0;active=null;sending=false;
    if(dialog?.open)dialog.close();
  }
  function clock(){
    if(!active)return;
    if(deadline===null){countdown.textContent='此操作会覆盖现有编辑，请手动确认；不会自动覆盖。';overwrite.textContent='确认覆盖';return;}
    const seconds=Math.max(0,Math.ceil((deadline-performance.now())/1000));
    countdown.textContent=seconds?`${seconds} 秒后自动确认覆盖`:'正在自动确认覆盖…';
    overwrite.textContent=seconds?`立即覆盖（${seconds}）`:'立即覆盖';
  }
  async function answer(choice){
    if(!active||sending)return;
    const id=active;sending=true;
    for(const button of [overwrite,skip,cancel])button.disabled=true;
    try{
      await send('/api/overwrite',{id,choice});
      if(active===id)close();
    }catch(error){
      if(active===id){
        countdown.textContent=error.message;
        sending=false;for(const button of [overwrite,skip,cancel])button.disabled=false;
      }
    }
  }
  function create(){
    dialog=document.createElement('dialog');dialog.className='overwrite-dialog';
    const title=document.createElement('h2');title.id='overwrite-title';title.textContent='文件已存在';
    dialog.setAttribute('aria-labelledby',title.id);
    const description=document.createElement('p');description.textContent='确认覆盖此文件？保留后将继续后续步骤。';
    files=document.createElement('ul');files.className='overwrite-files';
    countdown=document.createElement('p');countdown.className='overwrite-countdown';
    const buttons=document.createElement('div');buttons.className='button-row';
    cancel=document.createElement('button');cancel.textContent='停止任务';cancel.onclick=()=>answer('cancel');
    skip=document.createElement('button');skip.textContent='保留此文件';skip.onclick=()=>answer('skip');
    overwrite=document.createElement('button');overwrite.className='primary';overwrite.onclick=()=>answer('overwrite');
    buttons.append(cancel,skip,overwrite);dialog.append(title,description,files,countdown,buttons);
    dialog.addEventListener('cancel',event=>{event.preventDefault();answer('skip');});
    document.body.append(dialog);
  }
  function update(pending,api){
    if(!pending){close();return;}
    if(!dialog)create();
    send=api;deadline=pending.seconds_remaining===null?null:performance.now()+Math.max(0,pending.seconds_remaining)*1000;
    if(active!==pending.id){
      close();active=pending.id;
      files.replaceChildren(...pending.files.map(name=>{const item=document.createElement('li');item.textContent=name;return item;}));
      for(const button of [overwrite,skip,cancel])button.disabled=false;
      clock();dialog.showModal();timer=setInterval(clock,200);
    }else clock();
  }
  return {update};
})();

let runPending=false;
async function run(stage){
  if(runPending)return;
  runPending=true;
  try{await guard(async()=>{
    const snapshot=selectionSnapshot();
    if(snapshot.folder!==state.loadedFolder||snapshot.chart!==state.loadedChart||snapshot.source!==state.loadedSource)throw new Error('请等待当前谱面加载完成');
    const payload={...current(),source:$('source').value,stage};
    if(stage==='prepare'){
      const {steps}=await api('/api/completed-steps?'+new URLSearchParams({...current(),source:payload.source,detail:'1'}));
      if(!selectionCurrent(snapshot))return;
      if(steps.prepare!=='missing'||steps.analyze!=='missing'){
        $('prepare-arc-hint').hidden=payload.source!=='arcaea';
        $('prepare-refilter').hidden=payload.source!=='arcaea'||steps.prepare==='missing';
        const choice=await WorkbenchUI.dialogChoice($('prepare-dialog'));
        if(!['rebuild','refilter'].includes(choice)||!selectionCurrent(snapshot))return;
        payload.prepare_mode=choice;
      }
    }
    payload.offset=$('offset').value.trim();payload.volume=Number($('volume').value);
    payload.version=Number($('version').checked);
    if(payload.source==='arcaea'&&stage==='prepare')
      await api('/api/song-config',{folder:payload.folder,chart:payload.chart,base_bpm:Number($('base-bpm').value),arc_fragment:$('arc-fragment').value});
    if(!selectionCurrent(snapshot))return;
    if(payload.source==='arcaea'&&stage==='video')payload.topview=topviewOptions();
    await api('/api/run',payload);if(!selectionCurrent(snapshot))return;
    state.running=true;updateActions();toast('任务已开始');await poll(snapshot);
  });}finally{runPending=false;}
}
let jobLog={selection:null,cursor:null,lines:[]};
function renderTaskDock(job={},percent=null){
  const bar=$('dock-bar'),track=bar.parentElement;
  $('task-dock').hidden=false;
  $('dock-label').textContent=job.overwrite?'等待确认覆盖':job.step||'正在准备任务';
  const meta=[];
  if(job.total)meta.push(`步骤 ${Math.min(job.total,job.completed+1)} / ${job.total}`);
  if(Number.isFinite(job.progress?.remaining)&&!job.overwrite)meta.push('剩余 '+durationLabel(job.progress.remaining));
  $('dock-meta').textContent=meta.join(' · ')||job.folder||$('folder').value;
  const phase=job.progress?.phase;
  $('dock-percent').textContent=phase==='拼接视频中'?'拼接中':phase||(percent===null?'处理中':Math.floor(percent)+'%');
  track.classList.toggle('indeterminate',percent===null);
  bar.style.width=(percent??0)+'%';
  if(percent===null)track.removeAttribute('aria-valuenow');
  else track.setAttribute('aria-valuenow',Math.floor(percent));
}
async function poll(snapshot=selectionSnapshot(),notify=true){
  if(!snapshot.folder||!snapshot.chart)return;
  const version=++jobPollVersion;
  const params=new URLSearchParams(snapshot);
  if(jobLog.selection===snapshot.version&&jobLog.cursor!==null)params.set('log_cursor',jobLog.cursor);
  const job=await api('/api/job?'+params);
  if(!selectionCurrent(snapshot)||version!==jobPollVersion)return;
  const wasRunning=state.running;state.running=job.status==='running';
  OverwritePrompt.update(job.overwrite,(path,payload)=>api(path,{...payload,folder:snapshot.folder,chart:snapshot.chart}));
  $('job-label').textContent=job.step||'就绪，等待开始';
  if(job.folder)$('job-label').textContent=`${job.folder} · ${job.chart} · ${$('job-label').textContent}`;
  const progress=job.progress,known=progress&&progress.total>0;
  const phase=state.running?progress?.phase:null;
  const percent=known?Math.min(100,Math.max(0,100*progress.current/progress.total)):null;
  const track=$('progress-bar').parentElement;
  track.classList.toggle('indeterminate',state.running&&!known);
  $('progress-bar').style.width=(job.status==='success'?100:percent??0)+'%';
  if(percent!==null)track.setAttribute('aria-valuenow',Math.round(percent));else track.removeAttribute('aria-valuenow');
  if(state.running)renderTaskDock(job,percent);
  $('progress-percent').textContent=job.status==='success'?'已完成':job.status==='error'?'执行失败':job.status==='cancelled'?'已停止':phase||(percent!==null?`${Math.floor(percent)}%`:state.running?'处理中…':'等待任务');
  $('task-indicator').hidden=!state.running;
  $('task-indicator').textContent=phase||(percent===null?'…':Math.floor(percent)+'%');
  $('progress-steps').textContent=job.total?`步骤 ${Math.min(job.total,job.completed+(state.running?1:0))} / ${job.total}`:'';
  $('progress-detail').textContent=job.status==='success'?'所有步骤已完成，可以查看输出文件。':job.status==='error'?'请展开详细日志查看错误原因。':job.status==='cancelled'?'任务已停止，可以重新运行。':known?`${Number(progress.current).toLocaleString()} / ${Number(progress.total).toLocaleString()} · 已用 ${durationLabel(progress.elapsed)} · 预计剩余 ${durationLabel(progress.remaining)}`:state.running?'正在准备或计算，请稍候。':'开始任务后显示完成数量、用时和预计剩余时间。';
  if(job.overwrite)$('progress-detail').textContent='等待确认覆盖：'+job.overwrite.files.join('、')+(job.overwrite.seconds_remaining===null?'；必须手动确认。':'；10 秒后自动确认。');
  else if(phase&&progress.file)$('progress-detail').textContent=progress.file;
  if(job.status==='error')$('log-details').open=true;
  if(job.log_reset||job.logs.length||jobLog.selection!==snapshot.version){
    const lines=job.log_reset?job.logs:jobLog.lines.concat(job.logs);
    const count=job.log_cursor-job.log_start;
    jobLog.lines=count?lines.slice(-count):[];
    const logs=$('logs'),follow=logs.scrollHeight-logs.scrollTop-logs.clientHeight<60;
    logs.textContent=jobLog.lines.length?jobLog.lines.join('\n'):'选择操作后，运行日志会显示在这里。';
    if(follow)logs.scrollTop=logs.scrollHeight;
  }
  jobLog.selection=snapshot.version;jobLog.cursor=job.log_cursor;
  updateActions();
  if(notify&&wasRunning&&!state.running){
    outputsChanged();
    await artifacts(snapshot);if(!selectionCurrent(snapshot))return;
    const affectsPreview=!state.finalMode&&(!activePreview?.liveKey||!['compose','topview'].includes(job.stage));
    if(affectsPreview&&!state.dirty)await loadTiming(snapshot);if(!selectionCurrent(snapshot))return;
    toast(job.status==='success'?'任务完成':job.status==='cancelled'?'任务已停止，重新运行时建议重建输出':'任务失败，请查看日志',job.status==='error');
    if(affectsPreview)invalidatePreview();
  }
  state.lastStatus=job.status;
}
