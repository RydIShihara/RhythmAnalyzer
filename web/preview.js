'use strict';

let activePreview=null,previewRequest=0,previewBusy=false,previewTimer=0;
function closePreview(){
  state.finalMode=false;state.filePreview=false;$('back-live').hidden=true;
  previewRequest++;if(activePreview){activePreview.destroy();activePreview=null;}
  $('preview-panel').hidden=true;$('preview-content').replaceChildren();
  $('live-playback').hidden=true;
  $('view-dialog').close();
  $('topview-layout').hidden=true;$('topview-content').replaceChildren();
  $('track-playback').replaceChildren();$('player-editing-slot').replaceChildren();
  $('preview-heading').hidden=false;
}
async function finalPreview(){
  const snapshot=selectionSnapshot();await flushTimingForNoteEdit();if(!selectionCurrent(snapshot))return;
  clearTimeout(previewTimer);
  closePreview();const request=++previewRequest;state.finalMode=true;$('back-live').hidden=false;updateActions();
  $('preview-panel').hidden=false;$('preview-title').textContent='最终视频 · 1920×1080 · 60 fps';
  $('preview-content').textContent='正在读取素材与对轴配置…';
  const selection={...current(),source:$('source').value};
  try{
    const data=await api('/api/composition?'+new URLSearchParams({...selection,...topviewOptions()}));if(request!==previewRequest)return;
    $('preview-content').replaceChildren();
    if(data.preview&&!data.preview.is_60fps){
      const message=document.createElement('p');message.textContent='谱面预览为 '+data.preview.fps+' fps，需要转换为 60fps 后合成。';
      const convert=document.createElement('button');convert.textContent='将现有谱面预览转换为 60fps';
      convert.onclick=()=>safe(async()=>{if(request!==previewRequest)return;convert.disabled=true;try{await api('/api/composition-normalize',selection);if(request===previewRequest){outputsChanged();await finalPreview();}}finally{convert.disabled=false;}});
      $('preview-content').append(message,convert);
    }
    const playerParent=document.createElement('div');$('preview-content').append(playerParent);
    activePreview=CompositionPlayer.create(data,playerParent,{
      chart:selection.chart,selection,api,onBack:()=>guard(()=>livePreview(false)),
      onSaved:()=>{if(request===previewRequest)outputsChanged();},
      upload:async (file,report)=>{
        if(request!==previewRequest)throw new Error('谱面选择已更改');
        const send=()=>new Promise((resolve,reject)=>{
          const request=new XMLHttpRequest();
          request.open('POST','/api/composition-source?'+new URLSearchParams({...selection,name:file.name}));
          request.setRequestHeader('X-Workbench-Token',WorkbenchUI.token);request.setRequestHeader('Content-Type','application/octet-stream');
          request.upload.onprogress=event=>{if(event.lengthComputable)report('正在上传 '+file.name+'：'+Math.round(event.loaded/event.total*100)+'%');};
          request.upload.onload=()=>report('上传完成，正在读取视频信息；非 MP4 文件需要转换，请稍候…');
          request.onerror=()=>reject(new Error('无法连接服务，谱面预览未导入。请确认本地服务正在运行。'));
          request.onabort=()=>reject(new Error('谱面预览导入已中断'));
          request.onload=()=>{try{resolve({status:request.status,result:JSON.parse(request.responseText)});}catch(error){reject(new Error('视频导入失败：服务未返回有效结果'));}};
          request.send(file);
        });
        let {status,result}=await send();
        if(status===403&&result.code==='stale-token'){WorkbenchUI.token=(await api('/api/state')).token;({status,result}=await send());}
        if(status<200||status>=300)throw new Error(result.error||'视频导入失败');
        if(request===previewRequest)outputsChanged();
        return result;
      },
      export:async composition=>{
        if(request!==previewRequest)throw new Error('谱面选择已更改');
        await flushTimingForNoteEdit();if(request!==previewRequest||!selectionCurrent(snapshot))throw new Error('谱面或Timing已改变，请重新打开最终预览');
        await api('/api/run',{...selection,stage:'compose',composition});
        if(request===previewRequest){state.running=true;updateActions();await poll();}
      }
    });
  }catch(error){if(request===previewRequest)$('preview-content').textContent=error.message;}
  if(request===previewRequest)$('preview-panel').scrollIntoView({behavior:'smooth',block:'nearest'});
}
async function previewFile(file){
  clearTimeout(previewTimer);closePreview();const request=++previewRequest;
  state.filePreview=true;$('back-live').hidden=false;updateActions();
  $('preview-panel').hidden=false;$('preview-title').textContent=file.name;$('preview-content').replaceChildren();
  const url=file.url+'&v='+Date.now();let element;
  if(file.name.endsWith('.svg')){
    const svg=await(await fetch(url+'&tiles=1')).json();if(request!==previewRequest)return;activePreview=RhythmPlayer.svg(svg,$('preview-content'));
    $('preview-panel').scrollIntoView({behavior:'smooth',block:'nearest'});return;
  }
  else if(/\.(mp4|wav)$/.test(file.name)){element=document.createElement(file.name.endsWith('.wav')?'audio':'video');element.controls=true;element.preload='metadata';element.src=url;if(file.name.startsWith('topview_'))element.className='topview-media';}
  else{element=document.createElement('pre');element.textContent=await(await fetch(url)).text();}
  if(request!==previewRequest)return;
  if(element instanceof HTMLMediaElement)activePreview={toggle(){element.paused?element.play().catch(error=>toast(error.message)):element.pause();},destroy(){element.pause();element.removeAttribute('src');element.load();}};
  $('preview-content').append(element);$('preview-panel').scrollIntoView({behavior:'smooth',block:'nearest'});
}

function schedulePreview(delay=450){
  if(state.running||state.finalMode||state.loadedFolder!==$('folder').value||state.loadedChart!==Number($('chart').value))return;
  clearTimeout(previewTimer);
  previewTimer=setTimeout(()=>{if($('folder').value&&!state.finalMode)livePreview(false).catch(()=>{});},delay);
}
async function livePreview(focus=true){
  const topview=$('source').value==='arcaea';
  const key=JSON.stringify(selectionSnapshot());
  if(activePreview?.liveKey===key){
    const payload={...current(),source:$('source').value,text:state.text,offset:$('offset').value.trim(),volume:Number($('volume').value),interactive_notes:true,defer_values:true};
    for(const name of ['version','a192'])payload[name]=Number($(name).checked);
    await activePreview.refresh(payload);
    if(focus)$('preview-panel').scrollIntoView({behavior:'smooth',block:'nearest'});
    return;
  }
  closePreview();const request=++previewRequest;previewBusy=true;updateActions();
  $('preview-panel').hidden=false;$('preview-title').textContent='正在准备预览…';
  $('preview-heading').hidden=topview;$('topview-title').textContent=`${$('folder').value} · 俯视预览`;
  let topviewFrame=null,previewTime=0,topviewVersion='',viewRequest=0,viewSettings='';
  const syncTopview=time=>{previewTime=time;topviewFrame?.sync(time);};
  async function refreshTopview(){
    if(!topview)return;
    const version=++viewRequest;
    const currentView=()=>request===previewRequest&&version===viewRequest;
    try{
      viewSettings=JSON.stringify(topviewOptions());
      const params=new URLSearchParams({...current(),...topviewOptions(),version:topviewVersion});
      const view=await api('/api/topview?'+params);
      if(!currentView()||!view.events||view.version===topviewVersion)return;
      const staging=document.createElement('div');
      const replacement=await TopviewPreview.create(view,staging);
      if(!currentView()){replacement.destroy();return;}
      topviewFrame?.destroy();
      $('topview-content').replaceChildren(...staging.childNodes);
      topviewFrame=replacement;topviewVersion=view.version;
      replacement.sync(previewTime);
      if(view.warnings?.length)toast(view.warnings.join('；'));
    }catch(error){
      if(currentView())toast('俯视预览加载失败，仍可编辑音符。'+error.message,true);
    }
  }
  const destroyView=()=>{viewRequest++;topviewFrame?.destroy();};
  activePreview={refreshTopview,destroy:destroyView};
  void refreshTopview();
  try{
    if(state.text.trim()){await validate();if(request!==previewRequest)return;updateOriginControls();}
    const payload={...current(),source:$('source').value};
    payload.offset=$('offset').value.trim();payload.volume=Number($('volume').value);
    for(const key of ['version','a192'])payload[key]=Number($(key).checked);
    if(state.text.trim())payload.text=state.text;
    payload.interactive_notes=true;
    payload.defer_values=true;
    const timingRevisionAtRequest=timingWriteRevision,timingTextAtRequest=state.text;
    let data=await api('/api/live-preview',payload);
    if(request!==previewRequest||timingRevisionAtRequest!==timingWriteRevision||timingTextAtRequest!==state.text)return;
    if(data.warnings&&data.warnings.length)toast(data.warnings.join('；'));
    $('preview-title').textContent=`${data.folder} · 实时滚动预览`;
    if(topview)$('topview-title').textContent=`${data.folder} · 俯视预览`;
    function adoptTiming(result){
      if(!result.timing_text)return;
      payload.text=result.timing_text;
      if(request===previewRequest&&state.loadedFolder===payload.folder&&state.loadedChart===payload.chart){
        const line=result.timing_text.match(/^rhythm_lead=[^\r\n]*/m)[0];
        state.text=/^rhythm_lead=[^\r\n]*/m.test(state.text)?state.text.replace(/^rhythm_lead=[^\r\n]*/m,line):line+'\n'+state.text;
        state.original=result.timing_saved_text;$('timing-text').value=state.text;markDirty();
      }
    }
    let player,refreshVersion=0,displayedTimingRevision=timingWriteRevision;
    const currentPreviewData=()=>player?.getData?.()||data;
    async function syncLatestTiming(sourceId,isCandidate=false){
      const version=++refreshVersion;
      const requestedTimingRevision=timingWriteRevision,requestedDraft=state.text;
      const wrote=await flushTimingForNoteEdit();
      if(request!==previewRequest||version!==refreshVersion)throw new Error('谱面或Timing已改变，请重新选择音符');
      if(state.text!==state.original)throw new Error('Timing 草稿仍有未保存修改，请重试音符操作');
      const savedTimingRevision=timingWriteRevision,savedText=state.text;
      const needsRefresh=wrote||requestedTimingRevision!==savedTimingRevision||requestedDraft!==savedText||
        displayedTimingRevision!==savedTimingRevision||payload.text!==savedText;
      if(needsRefresh){
        clearTimeout(previewTimer);previewTimer=0;
        const nextPayload={...payload,text:savedText,offset:$('offset').value.trim()};
        const next=await api('/api/live-preview',{...nextPayload,interactive_notes:true,defer_values:true});
        if(request!==previewRequest||version!==refreshVersion||timingWriteRevision!==savedTimingRevision||state.text!==savedText)
          throw new Error('Timing 在预览更新期间改变，请重新选择音符');
        const applied=await player.update(next,()=>request===previewRequest&&version===refreshVersion&&
          timingWriteRevision===savedTimingRevision&&state.text===savedText);
        if(!applied||request!==previewRequest||version!==refreshVersion||timingWriteRevision!==savedTimingRevision||state.text!==savedText)
          throw new Error('预览已更新，请重新选择音符');
        Object.assign(payload,nextPayload);data=next;displayedTimingRevision=savedTimingRevision;
      }
      const latest=currentPreviewData();
      const note=sourceId?(isCandidate?latest.candidates.find(item=>item.id===sourceId):
        latest.editor_notes.find(item=>item.source_id===sourceId)):null;
      return {revision:latest.revision,index:note?.index,note,changed:needsRefresh};
    }
    async function refreshSavedEdit(result,reuseBackground=false){
      const version=refreshVersion,timingRevision=timingWriteRevision,timingText=state.text;
      try{
        const fresh=await api('/api/live-preview',{...payload,reuse_background:reuseBackground});
        if(request!==previewRequest||version!==refreshVersion||timingRevision!==timingWriteRevision||timingText!==state.text){
          schedulePreview();return {saved:true,revision:result.revision,refresh_error:'Timing 或预览已变化，旧结果已丢弃'};
        }
        return fresh;
      }catch(error){return {saved:true,revision:result.revision,refresh_error:error.message||String(error)};}
    }
    async function submitNoteEdit(changes,isCandidate){
      if(request!==previewRequest)throw new Error('谱面选择已更改');
      const before=currentPreviewData(),originalRevision=before.revision;
      const sourceId=isCandidate?changes.id:(changes.source_id||before.editor_notes[changes.index]?.source_id);
      const synced=await syncLatestTiming(sourceId,isCandidate);
      const latest=currentPreviewData();
      if(isCandidate&&!latest.candidates.some(item=>item.id===changes.id))
        throw new Error('候选音符已改变，请重新选择');
      if(sourceId&&!synced.note)throw new Error('音符已改变，请重新选择');
      if(!sourceId&&synced.revision!==originalRevision)
        throw new Error('无法跨 Timing 版本定位该音符，请重新选择');
      const currentNote=sourceId?synced.note:latest.editor_notes[changes.index];
      if(!currentNote)throw new Error('音符已改变，请重新选择');
      const editVersion=++refreshVersion,timingRevision=timingWriteRevision,timingText=state.text;
      const displayBeat=Object.hasOwn(changes,'display_beat')?player.displayBeat(currentNote):undefined;
      const result=await api(isCandidate?'/api/note-state':'/api/note-index',{
        folder:payload.folder,chart:payload.chart,source:payload.source,...changes,
        ...(isCandidate?{id:sourceId}:{index:sourceId?synced.index:currentNote.index,source_id:sourceId}),
        timing_text:payload.text,revision:synced.revision,
        ...(displayBeat!==undefined?{display_beat:displayBeat}:{})});
      // POST 已成功。后续处理失败只能恢复画面，不能重新提交。
      const savedError=message=>({saved:true,revision:result.revision,refresh_error:message});
      if(request!==previewRequest)return savedError('谱面已切换，旧画面不再更新');
      try{
        outputsChanged();
        if(editVersion!==refreshVersion||timingRevision!==timingWriteRevision||timingText!==state.text||timingText!==payload.text){
          schedulePreview();
          return savedError('Timing 或预览已变化，旧结果已丢弃');
        }
        adoptTiming(result);
        if(result.refresh_error)return await refreshSavedEdit(result,false);
        if(result.local_update)return {local_update:result.local_update};
        const pureSolid=!isCandidate&&Object.hasOwn(changes,'solid')&&
          Object.keys(changes).every(key=>['index','source_id','revision','solid'].includes(key));
        return await refreshSavedEdit(result,pureSolid);
      }catch(error){return savedError(error.message||String(error));}
    }
    player=await RhythmPlayer.create(data,$('preview-content'),{
      layout:{canvasHost:$('preview-content'),controlsHost:$('track-playback'),editorHost:$('player-editing-slot')},
      onTime:syncTopview,
      refreshAfterEdit:async()=>{
        const version=refreshVersion,revision=timingWriteRevision,text=state.text;
        const fresh=await api('/api/live-preview',payload);
        if(request!==previewRequest||version!==refreshVersion||revision!==timingWriteRevision||text!==state.text)
          throw new Error('Timing 或预览已变化，旧预览结果已丢弃');
        return fresh;
      },
      loadValues:()=>api('/api/live-preview',{...payload,values_only:true}),
      noteState:changes=>submitNoteEdit(changes,true),
      rhythmIndex:changes=>submitNoteEdit(changes,false)
    });
    if(request!==previewRequest||timingRevisionAtRequest!==timingWriteRevision||timingTextAtRequest!==state.text){player.destroy();return;}
    activePreview={liveKey:key,refreshTopview,toggle(){player.toggle();},
      async refresh(nextPayload){
        if(topview&&viewSettings!==JSON.stringify(topviewOptions()))void refreshTopview();
        const version=++refreshVersion;
        const timingRevision=timingWriteRevision,timingText=state.text;
        if(nextPayload.text!==undefined&&nextPayload.text!==timingText)return;
        const valid=()=>request===previewRequest&&version===refreshVersion&&timingWriteRevision===timingRevision&&state.text===timingText;
        const next=await api('/api/live-preview',nextPayload);
        if(!valid()||!await player.update(next,valid)||!valid())return;
        Object.assign(payload,nextPayload);data=next;displayedTimingRevision=timingRevision;
      },
      destroy(){refreshVersion++;player.destroy();destroyView();}};
    requestAnimationFrame(()=>player.loadValues());
    if(focus)$('preview-panel').scrollIntoView({behavior:'smooth',block:'nearest'});
  }catch(error){if(request===previewRequest){$('preview-title').textContent='无法预览';const message=document.createElement('p');message.textContent=error.message;$('preview-content').append(message);}throw error;}
  finally{previewBusy=false;updateActions();}
}

$('back-live').onclick=()=>guard(async()=>{
  clearTimeout(previewTimer);
  await livePreview(true);
});
