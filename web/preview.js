'use strict';

let activePreview=null,previewRequest=0,previewBusy=false,previewTimer=0,previewGeneration=0;
function invalidatePreview(){
  previewGeneration++;
  schedulePreview();
}
function displaySettings(){
  return {volume:Number($('volume').value),version:Number($('version').checked)};
}
async function closePreview(){
  if(activePreview?.flushEdits&&!await activePreview.flushEdits())throw new Error('音符修改未保存，请点击播放器状态重试后再切换预览');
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
  const snapshot=selectionSnapshot();clearTimeout(previewTimer);await closePreview();await flushTimingForNoteEdit();if(!selectionCurrent(snapshot))return;
  const request=++previewRequest;state.finalMode=true;$('back-live').hidden=false;updateActions();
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
        if(status===403&&result.code==='stale-token'){WorkbenchUI.token=(await api('/api/state?summary=1')).token;({status,result}=await send());}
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
  clearTimeout(previewTimer);await closePreview();const request=++previewRequest;
  state.filePreview=true;$('back-live').hidden=false;updateActions();
  $('preview-panel').hidden=false;$('preview-title').textContent=file.name;$('preview-content').replaceChildren();
  const url=file.url+'&v='+Date.now();let element;
  if(/\.(mp4|ogg)$/.test(file.name)){element=document.createElement(file.name.endsWith('.mp4')?'video':'audio');element.controls=true;element.preload='metadata';element.src=url;if(file.name.startsWith('topview_'))element.className='topview-media';}
  else{element=document.createElement('pre');element.textContent=await(await fetch(url)).text();}
  if(request!==previewRequest)return;
  if(element instanceof HTMLMediaElement)activePreview={toggle(){element.paused?element.play().catch(error=>toast(error.message)):element.pause();},destroy(){element.pause();element.removeAttribute('src');element.load();}};
  $('preview-content').append(element);$('preview-panel').scrollIntoView({behavior:'smooth',block:'nearest'});
}

function schedulePreview(delay=450){
  if(state.running||state.finalMode||state.loadedFolder!==$('folder').value||state.loadedChart!==Number($('chart').value))return;
  clearTimeout(previewTimer);
  const timer=previewTimer=setTimeout(async()=>{
    if(state.dirty)await timingWrites.catch(()=>{});
    if(timer===previewTimer&&$('folder').value&&!state.running&&!state.finalMode&&!state.filePreview)livePreview(false).catch(()=>{});
  },delay);
}
async function livePreview(focus=true){
  clearTimeout(previewTimer);previewTimer=0;
  if(!activePreview&&maimaiHint())return;
  const topview=$('source').value==='arcaea';
  const key=JSON.stringify(selectionSnapshot());
  const generation=previewGeneration;
  const payload={...current(),source:$('source').value,text:state.text,offset:$('offset').value.trim(),
    ...displaySettings(),interactive_notes:true};
  if(!payload.text.trim())delete payload.text;
  const signature=JSON.stringify([key,generation,payload.text,payload.offset,timingWriteRevision]);
  if(activePreview?.pending===signature)return;
  if(activePreview?.liveKey===key){
    const currentView=activePreview;
    currentView.pending=signature;
    try{await currentView.refresh(payload,generation);}
    finally{if(currentView.pending===signature)currentView.pending=null;}
    if(focus)$('preview-panel').scrollIntoView({behavior:'smooth',block:'nearest'});
    return;
  }
  await closePreview();const request=++previewRequest;previewBusy=true;updateActions();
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
  activePreview={pending:signature,refreshTopview,destroy:destroyView};
  void refreshTopview();
  try{
    if(state.text.trim()){await validate();if(request!==previewRequest)return;updateOriginControls();}
    if(payload.text!==(state.text.trim()?state.text:undefined)){schedulePreview();return;}
    payload.offset=$('offset').value.trim();
    const timingRevisionAtRequest=timingWriteRevision,timingTextAtRequest=state.text;
    let data=await api('/api/live-preview',payload);
    if(request!==previewRequest||timingRevisionAtRequest!==timingWriteRevision||timingTextAtRequest!==state.text)return;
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
    let player,refreshVersion=0,displayedTimingRevision=timingWriteRevision,displayedGeneration=generation;
    const currentPreviewData=()=>player?.getData?.()||data;
    const refreshData=async settings=>{
      const next=await api('/api/live-preview',settings);
      Object.assign(next,displaySettings());
      return next;
    };
    async function syncLatestTiming(sourceId,isCandidate=false){
      const version=++refreshVersion;
      await flushTimingForNoteEdit();
      if(request!==previewRequest||version!==refreshVersion)throw new Error('谱面或Timing已改变，请重新选择音符');
      if(state.text!==state.original)throw new Error('Timing 草稿仍有未保存修改，请重试音符操作');
      const savedTimingRevision=timingWriteRevision,savedText=state.text;
      clearTimeout(previewTimer);previewTimer=0;
      // Rebind first if a Timing save rewrote Phi intervals or the chart was reloaded.
      if(displayedTimingRevision<rhythmRewriteRevision||displayedGeneration!==previewGeneration){
        const nextPayload={...payload,text:savedText,offset:$('offset').value.trim()};
        const next=await refreshData(nextPayload);
        // 同一请求内重复的异步边界判断收敛为局部谓词；每个 await 后仍逐点检查。
        const stillValid=()=>request===previewRequest&&version===refreshVersion&&
          timingWriteRevision===savedTimingRevision&&state.text===savedText;
        if(!stillValid())throw new Error('Timing 在预览更新期间改变，请重新选择音符');
        const applied=await player.update(next,stillValid);
        if(!applied||!stillValid())throw new Error('预览已更新，请重新选择音符');
        Object.assign(payload,nextPayload);data=next;displayedTimingRevision=savedTimingRevision;
        displayedGeneration=previewGeneration;
      }else{
        payload.text=savedText;payload.offset=$('offset').value.trim();
      }
      const latest=currentPreviewData();
      // 候选只在采用后的同一份最新数据中查找这一次：存在性校验、displayBeat
      // 和提交共用该对象。正式音不做来源首项 find（同源多行时首项不等于
      // 点击对象），目标由提交处的「点击行+来源」双重校验确认。
      const note=sourceId&&isCandidate?latest.candidates.find(item=>item.id===sourceId):null;
      return {revision:latest.revision,note};
    }
    async function submitNoteEdit(changes,isCandidate,editContext){
      if(request!==previewRequest)throw new Error('谱面选择已更改');
      const before=currentPreviewData(),originalRevision=before.revision;
      const sourceId=isCandidate?changes.id:(changes.source_id||before.editor_notes[changes.index]?.source_id);
      const synced=await syncLatestTiming(sourceId,isCandidate);
      const latest=currentPreviewData();
      if(isCandidate&&!synced.note)throw new Error('候选音符已改变，请重新选择');
      if(!sourceId&&synced.revision!==originalRevision)
        throw new Error('无法跨 Timing 版本定位该音符，请重新选择');
      const savedIndex=isCandidate?undefined:changes.index;
      if(!isCandidate){
        if(!Number.isInteger(savedIndex))throw new Error('无法定位该音符的行号，请重新选择');
        const rowNote=latest.editor_notes[savedIndex];
        if(!rowNote||(sourceId?rowNote.source_id!==sourceId:rowNote.source_id!=null))
          throw new Error('音符已改变，请重新选择');
        if(synced.revision!==originalRevision&&sourceId){
          if(editContext&&editContext.sourceUnique===false)
            throw new Error('无法跨 Timing 版本唯一确认该音符，请重新选择');
          if(latest.editor_notes.filter(note=>note.source_id===sourceId).length>1)
            throw new Error('无法跨 Timing 版本唯一确认该音符，请重新选择');
        }
      }
      const version=refreshVersion,timingRevision=timingWriteRevision,text=state.text;
      const result=await api(isCandidate?'/api/note-state':'/api/note-index',{
        folder:payload.folder,chart:payload.chart,source:payload.source,...changes,
        ...(isCandidate?{id:sourceId}:{index:savedIndex,source_id:sourceId}),
        timing_text:payload.text,revision:synced.revision,preview_id:latest.preview_id,
        longchart:payload.longchart,...displaySettings()});
      if(request!==previewRequest)throw new Error('谱面已切换，旧结果不再更新');
      if(version!==refreshVersion||timingRevision!==timingWriteRevision||text!==state.text)
        return {...result,refresh_error:'Timing 已变化，正在重新加载预览'};
      if(result.preview)Object.assign(result.preview,displaySettings());
      outputsChanged();adoptTiming(result);
      return result;
    }
    player=await RhythmPlayer.create(data,$('preview-content'),{
      layout:{canvasHost:$('preview-content'),controlsHost:$('track-playback'),editorHost:$('player-editing-slot')},
      onTime:syncTopview,
      refreshAfterEdit:async()=>{
        const version=refreshVersion,revision=timingWriteRevision,text=state.text;
        const fresh=await refreshData(payload);
        if(request!==previewRequest||version!==refreshVersion||revision!==timingWriteRevision||text!==state.text)
          throw new Error('Timing 或预览已变化，旧预览结果已丢弃');
        return fresh;
      },
      afterStructureEdit(saved,applied){
        if(request!==previewRequest)return;
        if(applied)displayedTimingRevision=timingWriteRevision;
        else if(saved)invalidatePreview();
        else if(displayedTimingRevision!==timingWriteRevision)schedulePreview();
      },
      saveRows:async ({revision,rows,lead_delta})=>{
        if(request!==previewRequest)throw new Error('谱面选择已更改');
        const result=await api('/api/note-save',{folder:payload.folder,chart:payload.chart,source:payload.source,
          revision,rows,...(lead_delta?{lead_delta}:{})});
        if(request!==previewRequest)throw new Error('谱面选择已更改');
        adoptTiming(result);outputsChanged();return result;
      },
      saveDisplay:async ({items})=>{
        if(request!==previewRequest)throw new Error('谱面选择已更改');
        const result=await api('/api/note-display',{folder:payload.folder,chart:payload.chart,source:payload.source,items});
        outputsChanged();return result;
      },
      noteState:(changes,editContext)=>submitNoteEdit(changes,true,editContext),
      rhythmIndex:(changes,editContext)=>submitNoteEdit(changes,false,editContext),
      onUnsavedEdits:({rows})=>toast(`预览关闭时仍有 ${rows} 行音符修改未保存`,true)
    });
    if(request!==previewRequest||timingRevisionAtRequest!==timingWriteRevision||timingTextAtRequest!==state.text){player.destroy();return;}
    function applySettings(){
      const settings=displaySettings();
      Object.assign(payload,settings);
      player.setVolume(settings.volume);
      player.setDisplay(settings.version,ringMask());
    }
    applySettings();
    activePreview={liveKey:key,refreshTopview,applySettings,flushEdits:()=>player.flushEdits(),hasUnsavedEdits:()=>player.hasUnsavedEdits(),toggle(){player.toggle();},
      async refresh(nextPayload,nextGeneration){
        if(topview&&viewSettings!==JSON.stringify(topviewOptions()))void refreshTopview();
        if(displayedGeneration===nextGeneration&&displayedTimingRevision===timingWriteRevision&&
           payload.text===nextPayload.text&&payload.offset===nextPayload.offset){applySettings();return;}
        const version=++refreshVersion;
        if(!await player.flushEdits())throw new Error('音符修改尚未保存');
        if(request!==previewRequest||version!==refreshVersion)return;
        const editVersion=player.getEditVersion();
        const timingRevision=timingWriteRevision,timingText=state.text;
        if(nextPayload.text!==undefined&&nextPayload.text!==timingText)return;
        const valid=()=>request===previewRequest&&version===refreshVersion&&player.getEditVersion()===editVersion&&timingWriteRevision===timingRevision&&state.text===timingText;
        const next=await refreshData(nextPayload);
        if(!valid()){schedulePreview();return;}
        if(!await player.update(next,valid)||!valid()){schedulePreview();return;}
        Object.assign(payload,nextPayload);data=next;displayedTimingRevision=timingRevision;
        displayedGeneration=nextGeneration;applySettings();
      },
      destroy(){refreshVersion++;player.destroy();destroyView();}};
    if(focus)$('preview-panel').scrollIntoView({behavior:'smooth',block:'nearest'});
  }catch(error){if(request===previewRequest){$('preview-title').textContent='无法预览';const message=document.createElement('p');message.textContent=error.message;$('preview-content').append(message);}throw error;}
  finally{if(request===previewRequest&&activePreview?.pending===signature)activePreview.pending=null;previewBusy=false;updateActions();}
}

$('back-live').onclick=()=>guard(async()=>{
  clearTimeout(previewTimer);
  await livePreview(true);
});
