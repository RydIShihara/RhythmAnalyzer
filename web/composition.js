'use strict';
window.CompositionPlayer=(()=>{
  function create(data,parent,options){
    const nodes=[],videos={},frames={},inputs={},pendingWaits=new Set(),axes=structuredClone(data.anchors);
    let destroyed=false,playing=false,raf=0,redrawRaf=0,dirty=true,buffering=false,bufferTimer=0,lastSync=0,timeline=null,videoInfo=data.preview,position=0,version=0,loading=false;
    function el(tag,text,host=parent){return WorkbenchUI.element(tag,text,host);}
    const shell=el('div',null);shell.className='composition-player';
    const canvas=el('canvas',null,shell);canvas.width=1920;canvas.height=1080;canvas.setAttribute('aria-label','最终视频拼接画布，1920×1080，60fps');
    const ctx=canvas.getContext('2d'),tools=el('div',null,shell);tools.className='composition-tools';
    const pick=el('button','选择谱面预览',tools),file=el('input',null,tools);file.type='file';file.accept='.mp4,.mov,.webm,.mkv';file.hidden=true;pick.onclick=()=>file.click();
    const save=el('button','保存对轴',tools),exportButton=el('button','合成最终视频',tools);exportButton.className='primary';
    const returnButton=el('button','返回即时预览',tools);returnButton.onclick=options.onBack;
    const {controls,play,seek,speed,updateTime}=WorkbenchUI.playbackBar(shell,0,true);
    canvas.after(controls);
    const first=el('button','跳到首音',tools);
    let playbackRate=1;
    speed.onchange=()=>{
      playbackRate=Number(speed.value);
      for(const item of Object.values(videos))item.playbackRate=playbackRate;
    };
    const grid=el('div',null,shell);grid.className='composition-axes';
    const status=el('p','',tools),hint=el('p','三路均以各自视频中的首音位置对齐。秒、帧从 0 开始；逐帧按钮调整该视频首音位置。对轴保存到曲目 config.txt 的 alignment_'+options.chart+'。',shell);hint.className='hint';
    status.setAttribute('role','status');status.style.flexBasis='100%';
    const labels={rhythm:'滚动节奏条',topview:'俯视预览',preview:'谱面预览'};
    function message(text){status.textContent=text;}
    function queueDraw(){
      dirty=true;
      if(!playing&&!destroyed&&!redrawRaf)redrawRaf=requestAnimationFrame(()=>{redrawRaf=0;draw();});
    }
    function capture(kind,item,time){
      const frame=frames[kind];
      if(destroyed||frame?.item!==item||item.seeking||item.readyState<2||!item.videoWidth||frame.time===time)return;
      const scale=Math.min(1,1920/item.videoWidth,1080/item.videoHeight);
      const width=Math.max(1,Math.round(item.videoWidth*scale)),height=Math.max(1,Math.round(item.videoHeight*scale));
      let surface=frame.canvas,context=frame.ctx;
      if(surface.width!==width||surface.height!==height){surface=document.createElement('canvas');surface.width=width;surface.height=height;context=surface.getContext('2d');}
      try{context.drawImage(item,0,0,width,height);}catch(error){if(error.name==='InvalidStateError')return;throw error;}
      frame.canvas=surface;frame.ctx=context;frame.time=time;frame.ready=true;queueDraw();
    }
    function waitFor(item,event,ready){
      if(ready())return Promise.resolve();
      return new Promise((resolve,reject)=>{
        let timer;
        const done=error=>{clearTimeout(timer);item.removeEventListener(event,finish);item.removeEventListener('error',fail);pendingWaits.delete(cancel);error?reject(error):resolve();};
        const finish=()=>{if(ready())done();},fail=()=>done(new Error('视频加载失败')),cancel=()=>done();
        item.addEventListener(event,finish);item.addEventListener('error',fail);pendingWaits.add(cancel);
        timer=setTimeout(()=>done(new Error('视频加载超时，请稍后重试')),15000);finish();
      });
    }
    function buffer(){
      if(!playing||destroyed)return;
      pause();buffering=true;play.textContent='缓冲中…';
      function ready(){
        if(!buffering||destroyed)return;
        if(Object.values(videos).every(item=>!item.seeking&&item.readyState>=3)){buffering=false;resume();}
        else bufferTimer=setTimeout(ready,150);
      }
      bufferTimer=setTimeout(ready,150);
    }
    function video(kind,url){
      const item=el('video',null,shell);item.hidden=true;item.preload='auto';item.playsInline=true;item.muted=kind!=='rhythm';
      item.src=url+(url.includes('?')?'&':'?')+'v='+Date.now();videos[kind]=item;nodes.push(item);
      const prior=frames[kind];
      if(prior?.callback!==null&&prior?.callback!==undefined)prior.item.cancelVideoFrameCallback(prior.callback);
      const surface=prior?.canvas||document.createElement('canvas');
      const frame=frames[kind]={item,canvas:surface,ctx:surface.getContext('2d'),ready:prior?.ready||false,time:null,callback:null,lastPresented:performance.now(),fallbackFrame:-1,driftSince:0,lastCorrection:0};
      if(typeof item.requestVideoFrameCallback==='function'){
        const presented=(_now,info)=>{
          if(destroyed||frames[kind]!==frame)return;
          frame.lastPresented=performance.now();capture(kind,item,info.mediaTime);frame.callback=item.requestVideoFrameCallback(presented);
        };
        frame.callback=item.requestVideoFrameCallback(presented);
      }
      for(const event of ['loadeddata','seeked'])item.addEventListener(event,()=>capture(kind,item,item.currentTime));
      item.addEventListener('waiting',()=>{if(videos[kind]===item)buffer();});
      item.addEventListener('error',()=>{pause();message(labels[kind]+'无法在浏览器中播放，请使用浏览器支持的 H.264 MP4 视频。');});
      return waitFor(item,'loadeddata',()=>item.readyState>=2);
    }
    function value(kind){const a=axes[kind];return Number(a.seconds)+Number(a.frame)/60;}
    function payload(){return {anchors:structuredClone(axes),topview_options:data.topview_options};}
    function recompute(){
      const items={...data.media};if(videoInfo)items.preview=videoInfo;
      const keys=Object.keys(items),start=Math.max(...keys.map(kind=>-value(kind))),end=Math.min(...keys.map(kind=>items[kind].duration-value(kind)));
      timeline={start,end,duration:Math.max(0,end-start)};position=Math.max(0,Math.min(position,timeline.duration));seek.max=timeline.duration;
      play.disabled=loading||!timeline.duration;
      save.disabled=exportButton.disabled=play.disabled||!videoInfo;
    }
    function updateFields(kind){
      axes[kind].frame=Math.round(axes[kind].frame);
      if(axes[kind].frame>=60){axes[kind].seconds++;axes[kind].frame=0;}
      inputs[kind].seconds.value=axes[kind].seconds;inputs[kind].frame.value=axes[kind].frame;inputs[kind].rate.textContent='60 fps';
      inputs[kind].frame.max=60-1;}
    function seekVideos(sampleFrame=true){
      if(!timeline)return;
      for(const [kind,item] of Object.entries(videos)){
        const time=Math.max(0,timeline.start+position+value(kind));
        const duration=item.duration||Infinity;
        const frameIndex=Math.floor(time*60+1e-6);
        const target=sampleFrame&&time<duration
          ?Math.min(WorkbenchUI.frameSampleTime(frameIndex),(frameIndex/60+duration)/2)
          :Math.min(time,duration);
        if(Number.isFinite(target)&&Math.abs(item.currentTime-target)>.0001)item.currentTime=target;
      }
      seek.value=position;queueDraw();
    }
    function current(){return playing&&timeline?videos.rhythm.currentTime-value('rhythm')-timeline.start:position;}
    function pause(){
      if(playing)position=current();playing=false;buffering=false;version++;clearTimeout(bufferTimer);cancelAnimationFrame(raf);
      for(const cancel of [...pendingWaits])cancel();
      for(const item of Object.values(videos))item.pause();
      play.textContent='播放';
    }
    function bounds(){
      const h=Math.round(1920*data.media.rhythm.height/data.media.rhythm.width),top=Math.round(data.strip_center-h/2);
      if(!data.topview)return {top,h,left:1920,offset:1920,width:0};
      const model=data.topview,layout=model.layout,border=layout.track_border_pixels,usable=layout.track_usable_width;
      const now=((timeline?.start||0)+position+value('topview')-data.media.topview.preroll)*1000;
      let camera=0;
      for(const control of model.scenecontrols){if(control.time>now)break;if(control.type!=='enwidencamera')continue;
        const p=control.duration?Math.max(0,Math.min(1,(now-control.time)/control.duration)):1;
        camera=control.from+(control.target-control.from)*p;}
      const ratio=(border.left+border.right)/usable,four=model.width*(model.has_six?.8:1)/(1+ratio),six=model.width/(1.5+ratio),tw=four+(six-four)*camera;
      const left=(model.width-tw+tw*(border.left-border.right)/usable)/2;
      const width=Math.round(model.width*top/model.height/2)*2,scale=width/model.width,right=(left+tw*(1+border.right/usable+camera/4))*scale;
      return {top,h,left:1920-tw*(1+camera/2+ratio)*scale,offset:1920-right,width};
    }
    function draw(){
      if(destroyed)return;
      if(playing)position=Math.max(0,Math.min(current(),timeline.duration));
      const now=performance.now();
      for(const [kind,item] of Object.entries(videos)){
        const frame=frames[kind];
        // Hidden decoder elements may throttle frame callbacks. Fall back to
        // decoded-frame counts, without repeatedly copying the same frame.
        if(typeof item.requestVideoFrameCallback==='function'&&now-frame.lastPresented<=150)continue;
        if(item.seeking||item.readyState<2)continue;
        const count=item.getVideoPlaybackQuality?.().totalVideoFrames;
        const decoded=count>0?count:Math.floor(item.currentTime*60);
        if(frame.fallbackFrame===decoded&&frame.ready)continue;
        frame.fallbackFrame=decoded;capture(kind,item,item.currentTime);
      }
      updateTime(position,timeline.duration);
      if(!dirty)return;dirty=false;
      const topFrame=frames.topview?.ready?frames.topview.canvas:null,previewFrame=frames.preview?.ready?frames.preview.canvas:null,rhythmFrame=frames.rhythm?.ready?frames.rhythm.canvas:null;
      const g=bounds();ctx.fillStyle=data.background;ctx.fillRect(0,0,1920,1080);
      ctx.save();ctx.beginPath();ctx.rect(0,0,1920,g.top);ctx.clip();
      if(topFrame)ctx.drawImage(topFrame,g.offset,0,g.width,g.top);
      if(previewFrame){
        if(data.topview){const height=g.left*previewFrame.height/previewFrame.width;ctx.drawImage(previewFrame,0,(g.top-height)/2,g.left,height);}
        else{const width=g.top*previewFrame.width/previewFrame.height;ctx.drawImage(previewFrame,(1920-width)/2,0,width,g.top);}
      }
      ctx.restore();ctx.fillStyle='black';ctx.fillRect(0,g.top+g.h,1920,1080-g.top-g.h);
      if(rhythmFrame)ctx.drawImage(rhythmFrame,0,g.top,1920,g.h);
    }
    function tick(){
      if(!playing||destroyed)return;draw();
      if(position>=timeline.duration-1/120){pause();draw();return;}
      const now=performance.now();
      if(now-lastSync>=100){
        lastSync=now;
        for(const [kind,item] of Object.entries(videos))if(kind!=='rhythm'){
          if(item.seeking||item.readyState<2)continue;
          const frame=frames[kind],error=timeline.start+position+value(kind)-item.currentTime;
          // Correct ordinary drift by changing rate, without flushing decoded frames.
          const rate=playbackRate+(Math.abs(error)<=1/60?0:Math.max(-.04,Math.min(.04,error*.3)));
          if(Math.abs(item.playbackRate-rate)>.001)item.playbackRate=rate;
          if(Math.abs(error)<.25){frame.driftSince=0;continue;}
          if(!frame.driftSince)frame.driftSince=now;
          // Seek only for sustained large errors, with a cooldown between attempts.
          if(now-frame.driftSince>=750&&now-frame.lastCorrection>=2000){
            frame.lastCorrection=now;frame.driftSince=0;item.playbackRate=playbackRate;
            item.currentTime=Math.max(0,Math.min(item.duration,timeline.start+position+value(kind)));
          }
        }
      }
      raf=requestAnimationFrame(tick);
    }
    async function resume(){
      if(!timeline?.duration||loading)return;
      if(position>=timeline.duration-1/60)position=0;
      pause();const generation=++version;seekVideos(false);play.textContent='加载中…';
      try{
        await Promise.all(Object.values(videos).map(item=>waitFor(item,'seeked',()=>!item.seeking)));
        if(destroyed||generation!==version)return;
        await Promise.all(Object.values(videos).map(item=>waitFor(item,'canplay',()=>item.readyState>=3)));
        if(destroyed||generation!==version)return;
        await Promise.all(Object.values(videos).map(item=>{item.playbackRate=playbackRate;return item.play();}));
        if(destroyed||generation!==version){if(destroyed||(!playing&&play.textContent!=='加载中…'))for(const item of Object.values(videos))item.pause();return;}
        for(const frame of Object.values(frames)){frame.driftSince=0;frame.lastCorrection=performance.now();}
        lastSync=0;playing=true;play.textContent='暂停';tick();
      }catch(error){if(generation===version){pause();message('播放失败：'+error.message);}}
    }
    function toggle(){if(playing||buffering||play.textContent==='加载中…')pause();else resume();}
    for(const kind of ['preview',...Object.keys(data.media)]){
      const row=el('div',null,grid);row.className='composition-axis';el('strong',labels[kind],row);
      const seconds=WorkbenchUI.numberField(row,'首音：第几秒',0);
      const frame=WorkbenchUI.numberField(row,'该秒内第几帧',0);
      const rate=el('small','',row);inputs[kind]={seconds,frame,rate};updateFields(kind);
      function change(){pause();const s=Number(seconds.value),f=Number(frame.value);if(!Number.isInteger(s)||s<0||!Number.isInteger(f)||f<0||f>=60){message('请输入有效的整数秒数和帧号');return;}
        axes[kind].seconds=s;axes[kind].frame=f;recompute();position=Math.max(0,Math.min(-timeline.start,timeline.duration));seekVideos();message('对轴已修改，点击“保存对轴”写入谱面配置。');}
      seconds.onchange=frame.onchange=change;
      const selectCurrent=el('button','选中当前时间',row);
      selectCurrent.onclick=()=>{
        const item=videos[kind];
        if(!item||item.readyState<2){message('请先加载'+labels[kind]+'视频。');return;}
        if(item.seeking){message('正在定位视频帧，请稍后再选择。');return;}
        pause();
        const fps=60,count=Math.max(0,Math.floor(item.currentTime*fps+1e-4)),s=Math.floor(count/fps);
        axes[kind].seconds=s;axes[kind].frame=count-s*fps;
        updateFields(kind);change();
      };
      for(const direction of [-1,1]){const button=el('button',direction<0?'−1 帧':'+1 帧',row);button.onclick=()=>{
        Object.assign(axes[kind],WorkbenchUI.frameParts(Math.round(value(kind)*60)+direction));updateFields(kind);change();};}
    }
    seek.oninput=()=>{pause();position=Number(seek.value);seekVideos();};play.onclick=toggle;
    controls.step=delta=>{
      if(play.disabled)return;
      pause();
      const last=Math.max(0,Math.ceil(timeline.duration*60-1e-6)-1);
      position=Math.max(0,Math.min(last,Math.floor(position*60+1e-6)+delta))/60;
      seekVideos();
    };
    first.onclick=()=>{pause();position=Math.max(0,Math.min(timeline.duration,-timeline.start));seekVideos();};
    save.onclick=async()=>{try{pause();await options.api('/api/composition-axis',{...options.selection,...payload()});options.onSaved?.();message('已保存至 config.txt 的 alignment_'+options.chart);}catch(error){message(error.message);}};
    exportButton.onclick=async()=>{pause();exportButton.disabled=true;try{await options.export(payload());message('最终视频合成已开始，进度见下方任务进度。');}catch(error){message(error.message);}finally{if(!destroyed)exportButton.disabled=false;}};
    file.onchange=async()=>{
      const selected=file.files[0];if(!selected)return;pause();loading=true;recompute();pick.disabled=true;pick.textContent='正在导入…';message('正在上传 '+selected.name+'…');
      const previous=videos.preview,previousUrl=previous?.src;
      // Release the old HTTP stream before replacing its fixed file on Windows.
      if(previous){previous.removeAttribute('src');previous.load();}
      try{
        const imported=await options.upload(selected,message);if(destroyed)return;
        if(videos.preview){videos.preview.pause();videos.preview.removeAttribute('src');videos.preview.load();videos.preview.remove();delete videos.preview;}
        videoInfo=imported;axes.preview=imported.anchor;updateFields('preview');
        message('上传完成，正在加载视频画面…');await video('preview',imported.url);if(destroyed)return;
        position=0;recompute();seekVideos();message('已导入 '+selected.name+'，请调整三路首音位置并保存。');
      }catch(error){if(!destroyed&&previous&&videos.preview===previous&&previousUrl){previous.src=previousUrl;previous.load();}message(error.message);}finally{loading=false;pick.disabled=false;pick.textContent='选择谱面预览';recompute();file.value='';}
    };
    recompute();draw();loading=true;recompute();
    Promise.all([...Object.entries(data.media).map(([kind,item])=>video(kind,item.url)),...(videoInfo?[video('preview',videoInfo.url)]:[])])
      .then(()=>{if(destroyed)return;loading=false;recompute();seekVideos();message(videoInfo?'已读取谱面配置中的对轴信息。':'可直接播放已有轨道。导入谱面预览后可保存对轴、合成最终视频。');})
      .catch(error=>{loading=false;message(error.message);});
    return {toggle,destroy(){destroyed=true;pause();cancelAnimationFrame(redrawRaf);for(const frame of Object.values(frames))if(frame.callback!==null)frame.item.cancelVideoFrameCallback(frame.callback);for(const item of nodes){item.removeAttribute('src');item.load();}shell.remove();}};
  }
  return {create};
})();
