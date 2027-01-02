"use strict";
window.RhythmAudio=(()=>{
  const soundNames={arc:'arc.wav',drag:'drag.ogg',flick:'flick.ogg',click:'click.ogg',tap:'tap.wav'};
  function create(){
    let context=null,musicBuffer=null,musicNode=null,musicGain=null,musicVolume=1,active=false,disposed=false;
    let epoch=0,offset=0,rate=1,timer=0,version=0,prepareVersion=0,notes=[],cursor=0;
    let rateHistory=[];
    const decoded=new Map(),sounds={},gains={},nodes=new Map();
    const abort=new AbortController();
    function sourceTime(time){
      let segment=rateHistory[0]||{time:epoch,offset,rate};
      for(let index=rateHistory.length-1;index>=0;index--){if(rateHistory[index].time<=time){segment=rateHistory[index];break;}}
      return segment.offset+Math.max(0,time-segment.time)*segment.rate;
    }
    function audibleTime(){
      const now=context.currentTime,stamp=context.getOutputTimestamp?.();
      if(stamp&&stamp.contextTime>0&&Number.isFinite(stamp.performanceTime)){
        const elapsed=(performance.now()-stamp.performanceTime)/1000;
        if(elapsed>=-.05&&elapsed<.5)return Math.min(now,stamp.contextTime+elapsed);
      }
      return now-Math.max(0,context.baseLatency||0)-Math.max(0,context.outputLatency||0);
    }
    function current(){return active?sourceTime(audibleTime()):offset;}
    function clearHits(preserveActive=false){
      clearTimeout(timer);timer=0;
      for(const [node,when] of nodes){
        if(preserveActive&&when<=context.currentTime)continue;
        nodes.delete(node);try{node.stop();node.disconnect();}catch(_){}
      }
    }
    function stopMusic(){if(musicNode){try{musicNode.stop();musicNode.disconnect();}catch(_){}musicNode=null;}}
    function pause(){
      offset=current();active=false;version++;clearHits();stopMusic();return offset;
    }
    function findNext(time){
      let low=0,high=notes.length;
      while(low<high){const middle=(low+high)>>>1;if(notes[middle][0]/1000<time-1e-9)low=middle+1;else high=middle;}
      return low;
    }
    function tick(token){
      if(disposed||!active||token!==version)return;
      const now=context.currentTime,horizon=now+(document.hidden?2:.35);
      while(cursor<notes.length){
        const [time,kind]=notes[cursor],when=epoch+(time/1000-offset)/rate;
        if(when>horizon)break;cursor++;
        const buffer=sounds[soundNames[kind]];
        if(!buffer||when<now-.01)continue;
        const trim=Math.max(0,now-when);if(trim>=buffer.duration)continue;
        const node=context.createBufferSource();node.buffer=buffer;
        if(!gains[kind]){const gain=context.createGain();gain.gain.value=kind==='arc'?.55:.85;gain.connect(context.destination);gains[kind]=gain;}
        node.connect(gains[kind]);nodes.set(node,when);
        node.onended=()=>{nodes.delete(node);node.disconnect();};
        node.start(Math.max(now,when),trim);
      }
      timer=setTimeout(()=>tick(token),25);
    }
    function refresh(preserveActive){
      version++;clearHits(preserveActive);cursor=findNext(sourceTime(Math.max(context.currentTime,epoch)));tick(version);
    }
    async function prepare(soundUrls,musicUrl){
      const token=++prepareVersion;
      if(!context)context=new (window.AudioContext||window.webkitAudioContext)({latencyHint:'interactive'});
      if(!musicGain){musicGain=context.createGain();musicGain.gain.value=musicVolume;musicGain.connect(context.destination);}
      if(context.state==='suspended')await context.resume();
      function decode(url){
        if(!decoded.has(url)){
          const promise=fetch(url,{signal:abort.signal}).then(response=>{if(!response.ok)throw new Error('音频加载失败');return response.arrayBuffer();})
            .then(bytes=>context.decodeAudioData(bytes));
          decoded.set(url,promise);promise.catch(()=>{if(decoded.get(url)===promise)decoded.delete(url);});
        }
        return decoded.get(url);
      }
      const [loaded,music]=await Promise.all([
        Promise.all(Object.entries(soundUrls||{}).map(async([name,url])=>[name,await decode(url)])),
        musicUrl?decode(musicUrl):null
      ]);
      if(disposed||token!==prepareVersion)return false;
      for(const [name,buffer] of loaded)sounds[name]=buffer;musicBuffer=music;return true;
    }
    function start(from,speed,events){
      if(disposed||!context)throw new Error('音频尚未准备完成');
      pause();offset=from;rate=speed;epoch=context.currentTime+.025;
      rateHistory=[{time:epoch,offset,rate}];
      notes=[...(events||[])].sort((a,b)=>a[0]-b[0]);active=true;
      if(musicBuffer&&from<musicBuffer.duration){
        musicNode=context.createBufferSource();musicNode.buffer=musicBuffer;musicNode.playbackRate.value=rate;
        musicNode.connect(musicGain);musicNode.start(epoch,Math.max(0,from));
      }
      refresh(false);
    }
    function setRate(speed){
      if(!active){rate=speed;return;}
      const when=Math.max(context.currentTime,epoch),at=sourceTime(when);
      if(musicNode)musicNode.playbackRate.setValueAtTime(speed,when);
      offset=at;epoch=when;rate=speed;
      rateHistory.push({time:epoch,offset,rate});if(rateHistory.length>32)rateHistory.shift();
      refresh(true);
    }
    function setNotes(events){notes=[...(events||[])];if(notes.some((note,index)=>index>0&&notes[index-1][0]>note[0]))notes.sort((a,b)=>a[0]-b[0]);if(active)refresh(true);}
    function visibilityChanged(){if(active){version++;clearTimeout(timer);tick(version);}}
    document.addEventListener('visibilitychange',visibilityChanged);
    function setMusicVolume(value){musicVolume=Math.max(0,Math.min(2,Number(value)||0));if(musicGain)musicGain.gain.setValueAtTime(musicVolume,context.currentTime);}
    return {prepare,start,pause,current,setRate,setNotes,setMusicVolume,
      get musicDuration(){return musicBuffer?.duration||0;},
      destroy(){if(disposed)return;pause();disposed=true;prepareVersion++;abort.abort();document.removeEventListener('visibilitychange',visibilityChanged);if(context)context.close().catch(()=>{});decoded.clear();}
    };
  }
  function mediaOutput(element){
    let context=null,gain=null,volume=1;
    return {
      setVolume(value){volume=Math.max(0,Math.min(2,Number(value)||0));if(gain)gain.gain.setValueAtTime(volume,context.currentTime);},
      async resume(){if(!context){context=new (window.AudioContext||window.webkitAudioContext)({latencyHint:'interactive'});gain=context.createGain();gain.gain.value=volume;context.createMediaElementSource(element).connect(gain);gain.connect(context.destination);}if(context.state==='suspended')await context.resume();},
      destroy(){if(context)context.close().catch(()=>{});}
    };
  }
  return {create,mediaOutput};
})();

"use strict";
window.RhythmPlayer=(()=>{
  const {noteX}=window.RhythmStrip;
  const element=WorkbenchUI.element;
  async function create(initial,parent,options={}){
    let data=initial,destroyed=false,frame=0,playing=false,position=0,started=0,rate=1,duration=data.duration,busy=false,targets=[],editor=null;
    let realtime=null,preparing=false,playVersion=0,updateVersion=0;
    const audio=new Audio();audio.preload='metadata';
    const mediaOutput=window.RhythmAudio.mediaOutput(audio);
    const shell=element('div',null,parent);shell.className='scroll-player';
    // 画布高度由两种模式共用，窗口宽度只决定可见拍数。
    let windowWidth=400;
    const canvas=element('canvas',null,shell);canvas.width=windowWidth*6;canvas.height=192;canvas.setAttribute('aria-label','实时滚动节奏预览');
    const context=canvas.getContext('2d');
    const {prepareScene,visibleRange,drawFrame}=window.RhythmStrip.create(canvas,context);
    const {controls,play,seek,speed,updateTime}=WorkbenchUI.playbackBar(shell,duration);
    controls.step=delta=>{seek.value=Math.max(0,Math.min(duration,current()+delta));seek.oninput();};
    const source=element('select',null,controls);source.setAttribute('aria-label','音频来源');
    for(const [value,label] of [['','静音'],['realtime','实时打击音']]){const o=element('option',label,source);o.value=value;}
    for(const item of data.audio||[]){const o=element('option',item.label+' · '+item.name,source);o.value=item.url;}
    source.value='realtime';
    const editing=element('div',null,shell);editing.className='player-editing';
    element('strong','音符编辑',editing);
    const status=element('span','',editing);status.className='hint';status.dataset.action='annotation-status';status.setAttribute('role','status');
    const showLabel=element('label',null,editing),show=element('input',null,showLabel);
    show.type='checkbox';show.checked=true;show.dataset.action='show-candidates';showLabel.title='在节奏条上显示可点击启用的淡色音符，包括黄键、蛇拐点和隐藏音符。取消勾选不会修改谱面。';showLabel.append('显示候选音符');
    const panel=element('div',null,shell);panel.className='note-panel';panel.hidden=true;
    const visibleLabel=element('label',null,panel),visible=element('input',null,visibleLabel);visible.type='checkbox';visible.dataset.action='note-visible';visibleLabel.append(document.createTextNode(' 显示'));
    const solidLabel=element('label',null,panel),solid=element('input',null,solidLabel);solid.type='checkbox';solid.dataset.action='note-solid';solidLabel.append(document.createTextNode(' 实心'));
    const valueLabel=element('label','时值预设',panel),values=element('select',null,valueLabel);values.dataset.action='note-values';
    const manual=element('input',null,panel);manual.type='text';manual.setAttribute('aria-label','手动时值');manual.placeholder='输入时值';manual.dataset.action='note-value';
    const grace=element('select',null,panel);grace.dataset.action='note-grace';grace.setAttribute('aria-label','倚音类型');
    for(const [value,label] of [['normal','普通'],['before','前倚音'],['after','后倚音']]){const option=element('option',label,grace);option.value=value;}
    grace.onchange=()=>editor&&commit(editor,{grace:grace.value});
    const detail=element('span',null,panel);detail.className='hint';
    const moveControls=element('div',null,panel);moveControls.className='note-move';
    const moveLabel=element('label','每份时值 ',moveControls),moveValue=element('input',null,moveLabel);moveValue.type='text';moveValue.placeholder='96';moveValue.dataset.action='note-move-value';moveValue.setAttribute('aria-label','移动时值，留空为96分');
    const countLabel=element('label','份数 ',moveControls),moveCount=element('input',null,countLabel);moveCount.type='text';moveCount.value='1';moveCount.dataset.action='note-move-count';
    const moveBack=element('button','前移',moveControls),moveForward=element('button','后移',moveControls);moveBack.type=moveForward.type='button';moveBack.dataset.action='note-move-back';moveForward.dataset.action='note-move-forward';
    const displaySettings=element('div',null,panel);displaySettings.className='note-display-settings';
    const sizeLabel=element('label','时值字号',displaySettings),sizeSelect=element('select',null,sizeLabel);sizeSelect.dataset.action='note-display-size';
    for(const [value,label] of [['auto','自动'],['4.8','小'],['5.4','中'],['5.7','大']]){const option=element('option',label,sizeSelect);option.value=value;}
    const indentLabel=element('label','时值缩进',displaySettings),indentSelect=element('select',null,indentLabel);indentSelect.dataset.action='note-display-indent';
    for(const [value,label] of [['auto','自动'],['-1','-1 格'],['0','无'],['1','1 格'],['2','2 格']]){const option=element('option',label,indentSelect);option.value=value;}
    const tupletLabel=element('label','连音数字',displaySettings),tupletSelect=element('select',null,tupletLabel);tupletSelect.dataset.action='note-display-tuplet';
    for(const [value,label] of [['auto','自动'],['0','无'],['3','3'],['5','5'],['7','7'],['9','9'],['custom','自定义']]){const option=element('option',label,tupletSelect);option.value=value;}
    const tupletCustom=element('input',null,tupletLabel);tupletCustom.type='text';tupletCustom.inputMode='numeric';tupletCustom.placeholder='数字';tupletCustom.setAttribute('aria-label','自定义连音数字');tupletCustom.hidden=true;
    const ringLabel=element('label','音符外圈',displaySettings),ringSelect=element('select',null,ringLabel);
    ringSelect.dataset.action='note-display-ring';
    const ringNames=['常规','多押','红键','多押+红键'];
    ringSelect.add(new Option('自动','auto'));
    for(const value of data.source==='phi'?[0,2,1,3]:[0,1]){
      ringSelect.add(new Option(ringNames[value],value));
    }
    let sweepSelect;
    if(data.source==='maimai'){
      sweepSelect=element('select',null,element('label','扫键起点',displaySettings));
      sweepSelect.dataset.action='note-display-sweep';
      for(const [value,label] of [['auto','自动'],['yes','标记'],['no','取消标记']])sweepSelect.add(new Option(label,value));
      sweepSelect.onchange=()=>saveDisplay('sweep',sweepSelect.value==='auto'?null:sweepSelect.value==='yes');
    }
    function updateAutoRing(note){
      if(sweepSelect){
        sweepSelect.options[0].textContent=note?.selected?'自动（'+(note.ring&16?'是':'否')+'）':'自动';
        const value=note?.display_override?.sweep;
        sweepSelect.value=value==null?'auto':value?'yes':'no';
        sweepSelect.disabled=busy||!note?.selected;
      }
      ringSelect.options[0].textContent=note?.selected?`自动（${ringNames[note.ring&data.ring_mask&3]}）`:'自动';
    }
    const meta=element('div',null,panel);meta.className='note-meta';
    const badge=element('strong','未选择',meta);
    meta.append(detail,visibleLabel,solidLabel);
    const fields=element('div',null,panel);fields.className='note-fields';fields.append(valueLabel);
    element('label','手动时值',fields).append(manual);
    element('label','倚音类型',fields).append(grace);
    moveBack.textContent='← 前移';moveForward.textContent='后移 →';
    panel.append(moveControls,displaySettings);
    const hint=element('p','点击下方音符开始编辑，淡色音符可直接启用。',shell);hint.className='hint';
    let scene=null;
    const edits=window.RhythmNoteEdit.createEditor(()=>data,options,status);
    try{scene=await prepareScene(data);}
    catch(error){shell.remove();throw error;}
    if(!scene){shell.remove();throw new Error('预览已取消');}
    function baseAudio(){return (data.audio||[]).find(item=>item.kind==='music'||/^base\.(ogg|mp3|wav)$/i.test(item.name)||item.label==='原曲');}
    function hasAudio(){return !!source.value&&source.value!=='realtime';}
    function current(){return source.value==='realtime'?(playing?realtime.current():position):hasAudio()?audio.currentTime:playing?position+(performance.now()-started)/1000*rate:position;}
    function redraw(){if(!playing&&!destroyed)draw();}
    function chartDuration(){
      const notes=data.editor_notes||[];if(!notes.length)return Number(data.duration)||0;
      const ms=window.RhythmNoteEdit.noteEndMs(data.events,notes[notes.length-1]);
      return Math.max(Number(data.duration)||0,ms/1000+1);
    }
    let editorIndex,candidateIndex,editorBySource;
    function indexVisibleNotes(){
      const sorted=notes=>{
        const values=(notes||[]).slice();
        if(values.some((note,index)=>index>0&&noteX(values[index-1])>noteX(note)))values.sort((a,b)=>noteX(a)-noteX(b));
        return values;
      };
      editorIndex=sorted(data.editor_notes);
      candidateIndex=sorted(data.candidates);
      editorBySource=new Map();
      for(const note of editorIndex){
        const id=note.source_id;
        if(id==null)continue;
        if(!editorBySource.has(id))editorBySource.set(id,[]);
        editorBySource.get(id).push(note);
      }
    }
    indexVisibleNotes();
    function ghost(item,x,alpha=.25){
      const displayValue=item.display_value===undefined?item.value:item.display_value;
      context.save();context.globalAlpha=alpha;context.strokeStyle='#fff';context.fillStyle='#000';context.lineWidth=data.ring_mask?4.5:3;context.setLineDash(item.dashed===false?[]:[6,6]);
      const dotted=String(displayValue||'').endsWith('.');
      context.save();context.translate(x,item.screenY??72);if(dotted)context.rotate(Math.PI/4);
      context.beginPath();if(dotted)context.rect(-27.6,-27.6,55.2,55.2);else context.arc(0,0,34.5,0,Math.PI*2);context.fill();context.stroke();context.setLineDash([]);
      context.fillStyle=item.color||(item.type==='arc'?'#ffb74d':'#33ff00');context.beginPath();if(dotted)context.rect(-24.6,-24.6,49.2,49.2);else context.arc(0,0,30,0,Math.PI*2);context.fill();context.restore();
      if(displayValue){context.font=`${item.dashed?'italic ':''}500 22px "Rhythm Exo"`;context.textAlign='center';context.textBaseline='alphabetic';context.fillText(displayValue,x,182);}
      if(Math.abs(item.delta_ms||0)>5){context.fillStyle='#ffb4ab';context.font='20px sans-serif';context.textAlign='center';context.fillText(`${Math.round(item.delta_ms)>0?'+':''}${Math.round(item.delta_ms)}`,x,21);}
      context.restore();
    }
    function paintDeviation(item,x){
      if(Math.abs(item.delta_ms||0)>5){context.save();context.fillStyle='#ffb4ab';context.font='19.8px sans-serif';context.textAlign='center';context.textBaseline='alphabetic';context.fillText(`${Math.round(item.delta_ms)>0?'+':''}${Math.round(item.delta_ms)}`,x,21);context.restore();}
    }
    function drawEditor(range,offset){
      targets=[];const ghosts=[];
      // 命中目标沿用原边界 [200, canvas.width+35]：仅画面边缘伸入的图形
      // 外扩不扩大点击区，只按实际屏幕坐标筛选。
      for(let i=range[0];i<range[1];i++){
        const note=editorIndex[i],x=(noteX(note)-offset)*6;
        if(x<200||x>canvas.width+35)continue;
        if(!note.selected&&!show.checked)continue;
        const item={...note,screenX:x,screenY:(note.display_y??12)*6};
        targets.push(item);
        if(!note.selected)ghosts.push(item);
        else if(!scene.partsByRow[note.index]?.length)ghosts.push(item);
      }
      for(const item of targets)if(item.kind!=='candidate'&&scene.partsByRow[item.index]?.length)paintDeviation(item,item.screenX);
      // 缺正式图形只以 0.25 淡色临时显示，与候选同透明度，不冒充正式图形。
      for(const item of ghosts)ghost(item,item.screenX);
      // 候选只在显示时查询一次，拖动进度条按新 offset 重新二分。
      if(show.checked){
        const [cl,ce]=visibleRange(candidateIndex,offset);
        for(let i=cl;i<ce;i++){const note=candidateIndex[i];const x=(noteX(note)-offset)*6;const item={...note,kind:'candidate',selected:false,dashed:note.dashed!==false,screenX:x};targets.push(item);ghost(item,x);}
      }
      if(editor){
        const id=editor.source_id||editor.id;
        const picked=editor.kind==='candidate'?targets.find(n=>n.kind==='candidate'&&n.id===id):
          targets.find(n=>n.kind!=='candidate'&&n.index===editor.index&&n.source_id===editor.source_id);
        if(picked){
          context.save();context.strokeStyle='#c7baff';context.lineWidth=4;
          context.beginPath();context.arc(picked.screenX,picked.screenY??72,picked.grace?29:41,0,2*Math.PI);context.stroke();context.restore();
        }
      }
    }
    function draw(){
      if(destroyed)return;
      const time=Math.min(duration,Math.max(0,current()));
      const {beat,measure}=drawFrame(scene,editorIndex,time,undefined,drawEditor);
      canvas.dataset.measure=measure;
      updateTime(time,duration);canvas.dataset.time=time;canvas.dataset.beat=beat;
      options.onTime?.(time);
      if(playing&&time>=duration){pause();return;}if(playing)frame=requestAnimationFrame(draw);
    }
    function pause(){playVersion++;position=current();playing=false;preparing=false;audio.pause();if(realtime)realtime.pause();cancelAnimationFrame(frame);play.textContent='播放';draw();}
    async function resume(){
      const version=++playVersion;preparing=true;play.textContent='加载中…';
      try{
        if(current()>=duration){position=0;if(hasAudio())audio.currentTime=0;}
        if(source.value==='realtime'){
          if(!window.RhythmAudio?.create)throw new Error('音频模块加载失败，请刷新页面后重试');
          if(!realtime)realtime=window.RhythmAudio.create();
          realtime.setMusicVolume(data.volume??1);
          await realtime.prepare(data.sounds,baseAudio()?.url);
          if(destroyed||version!==playVersion)return;
          duration=Math.max(data.duration,realtime.musicDuration);seek.max=duration;
          realtime.start(position,rate,data.notes);
        }else if(hasAudio()){mediaOutput.setVolume(source.value===baseAudio()?.url?(data.volume??1):1);await mediaOutput.resume();await audio.play();}
        if(destroyed||version!==playVersion)return;
        started=performance.now();preparing=false;playing=true;play.textContent='暂停';cancelAnimationFrame(frame);frame=requestAnimationFrame(draw);
      }catch(error){if(destroyed||version!==playVersion)return;preparing=false;playing=false;play.textContent='播放';if(realtime)realtime.pause();status.textContent='播放失败：'+error.message;}
    }
    function setSource(){
      pause();position=0;
      const url=hasAudio()?source.value:'';
      if(url){audio.src=url;audio.playbackRate=rate;}else{audio.removeAttribute('src');audio.load();duration=data.duration;seek.max=duration;}
      draw();
    }
    function at(event){
      const rect=canvas.getBoundingClientRect(),x=(event.clientX-rect.left)*canvas.width/rect.width,y=(event.clientY-rect.top)*192/rect.height;
      if(x<245||x>canvas.width-86||y<5||y>112)return null;
      const distance=n=>Math.hypot(n.screenX-x,(n.screenY??72)-y);
      return targets.reduce((best,n)=>distance(n)<=(n.grace?26:36)&&(!best||distance(n)<distance(best))?n:best,null);
    }
    function durationOptions(note){
      values.replaceChildren();
      const placeholder=element('option','选择时值',values);placeholder.value='';placeholder.disabled=true;placeholder.selected=true;
      const options=[];for(const [grid,value] of note.duration_grids||[])options.push([value,`${grid}分网格 ${value}`]);
      const ms=Number(note.duration_ms),beats=Number(note.duration_beats);
      if(ms>0&&beats>0){const value=note.duration_value||String(4/beats);options.push([value,`${note.insertion_value?'插入时值':'原谱时值'} ${value}`]);}
      if(note.source_value&&note.source_value!==note.duration_value)options.push([note.source_value,`原谱参考 ${note.source_value}`]);
      for(const value of note.duration_choices||[])options.push([value,`10ms 内 ${value}`]);
      const seen=new Set();for(const [raw,label] of options){const value=raw;if(seen.has(value))continue;seen.add(value);const o=element('option',label.replace(raw,value),values);o.value=value;}
      values.disabled=busy||!options.length;detail.textContent=ms>0?`原始间隔 ${ms.toFixed(3)} ms`:'末尾音符无后续间隔';
    }
    function displayOptions(note){
      const auto=note.auto_display||{below_size:5.7,below_indent:0,tuplet:1},override=note.display_override||{};
      const graceNote=note.grace==='before'||note.grace==='after';
      const sizeName=auto.below_size===4.8?'小':auto.below_size===5.4?'中':auto.below_size===5.7?'大':auto.below_size.toFixed(1);
      sizeSelect.options[0].textContent=`自动（${sizeName}）`;
      indentSelect.options[0].textContent=`自动（${auto.below_indent?auto.below_indent+' 格':'无'}）`;
      tupletSelect.options[0].textContent=`自动（${auto.tuplet===1?'无':auto.tuplet}）`;
      sizeSelect.value=!graceNote&&Object.hasOwn(override,'below_size')?String(override.below_size):'auto';
      indentSelect.value=!graceNote&&Object.hasOwn(override,'below_indent')?String(override.below_indent):'auto';
      const tuple=Object.hasOwn(override,'tuplet')?override.tuplet:null;
      const standard=[0,3,5,7,9].includes(tuple);tupletSelect.value=tuple===null?'auto':standard?String(tuple):'custom';
      tupletCustom.hidden=tupletSelect.value!=='custom';tupletCustom.value=tupletSelect.value==='custom'?String(tuple):'';
      sizeSelect.disabled=indentSelect.disabled=busy||!note.selected||graceNote;
      updateAutoRing(note);
      ringSelect.value=String(override.ring??'auto');
      ringSelect.disabled=tupletSelect.disabled=tupletCustom.disabled=busy||!note.selected;
    }
    function saveDisplay(name,value){
      if(!editor?.selected||(editor.grace&&(name==='below_size'||name==='below_indent')))return;
      try{edits.display(scene,editor.index,{[name]:value});displayOptions(data.editor_notes[editor.index]);redraw();}
      catch(error){status.textContent='设置未应用：'+(error.message||String(error));}
    }
    function clearEditor(){
      updateAutoRing(null);
      ringSelect.value='auto';
      editor=null;panel.hidden=false;status.textContent='';
      badge.textContent='未选择';detail.textContent='';manual.value='';manual.placeholder='输入时值';
      values.replaceChildren(new Option('选择时值',''));grace.value='normal';visible.checked=solid.checked=false;
      hint.textContent='点击下方音符开始编辑，淡色音符可直接启用。';
      for(const input of panel.querySelectorAll('input,select,button'))input.disabled=true;
    }
    clearEditor();
    function activatedNote(id,time,expectedIndex){
      const list=editorBySource.get(id)||[];
      let match=null;
      if(list.length===1)match=list[0];
      else if(list.length>1&&Number.isFinite(expectedIndex)){
        // 同源多行：只有业务行上的对象确为该来源时才可确认。
        const at=data.editor_notes[expectedIndex];
        if(at&&at.source_id===id)match=at;
      }
      if(match?.selected&&(data.source==='phi'||!Number.isFinite(time)||match.source_ms===time))return match;
      // AFF 候选转为正式音符时可能重新编号，仅接受唯一的同源时间。
      if(!Number.isFinite(time))return null;
      const same=data.editor_notes.filter(n=>n.selected&&n.source_ms===time);
      return same.length===1?same[0]:null;
    }
    function openEditor(note){
      for(const input of panel.querySelectorAll('input,select,button'))input.disabled=busy;
      visible.disabled=grace.disabled=busy;
      badge.textContent=note.selected?'时值 '+(note.value||'—'):'候选音符';
      hint.textContent='与原谱偏差超过 5 ms 时，音符上方会显示偏差。';
      editor=note;grace.value=note.grace||'normal';panel.hidden=false;visible.checked=!!note.selected;solid.checked=!note.dashed;manual.value=note.value||'';manual.placeholder='输入时值';
      durationOptions(note);
      displayOptions(note);
      moveBack.disabled=moveForward.disabled=busy||!note.selected;
    }
    async function update(next,accept=()=>true){
      const version=++updateVersion;
      const selectedId=editor?.source_id||editor?.id||null,selectedKind=editor?.kind,selectedIndex=editor?.index,selectedRevision=data.revision;
      let nextScene;
      try{
        if(next.row_patch){
          const {row_patch:[first,removed,rows],hit_patch,...fields}=next;
          if(hit_patch){
            const [start,count,hits]=hit_patch;
            fields.notes=data.notes.slice(0,start).concat(hits,data.notes.slice(start+count));
          }
          const tail=first+removed,shift=rows.length-removed;
          const notes=data.editor_notes.slice(0,first).concat(rows,
            data.editor_notes.slice(tail).map(n=>shift?{...n,index:n.index+shift}:n));
          next={...data,...fields,editor_notes:notes};
          if(!fields.strip&&!fields.events&&!fields.grace_layout&&next.version===data.version){
            const parts=scene.partsByRow.slice(0,first).concat(new Array(rows.length),scene.partsByRow.slice(tail));
            nextScene={...scene,data:next,partsByRow:parts};
            const last=notes.length-1;
            window.RhythmNoteEdit.layout(next,nextScene,Math.min(first,last),Math.min(first+rows.length,last));
          }
        }
        if(!nextScene)nextScene=await prepareScene(next,()=>!destroyed&&accept());
      }
      catch(error){if(!destroyed)status.textContent='节奏图更新失败：'+(error.message||String(error));return false;}
      if(!nextScene||destroyed||version!==updateVersion)return false;
      scene=nextScene;
      data=next;indexVisibleNotes();
      if(editor&&!busy){const candidateReplacement=selectedId&&selectedKind==='candidate'?data.candidates.find(note=>note.id===selectedId):null;
        const replacement=candidateReplacement||(selectedKind==='candidate'?activatedNote(selectedId,editor.time,selectedIndex):selectedId?resolveEditorNote(selectedId,selectedIndex,next.revision===selectedRevision):
          next.revision===selectedRevision?data.editor_notes[selectedIndex]:null);
        if(replacement)openEditor(candidateReplacement?{...replacement,kind:'candidate'}:replacement);
        else clearEditor();}
      if(!hasAudio())duration=Math.max(chartDuration(),source.value==='realtime'&&realtime?realtime.musicDuration:0);seek.max=duration;
      if(realtime){realtime.setMusicVolume(data.volume??1);realtime.setNotes(data.notes);}mediaOutput.setVolume(source.value===baseAudio()?.url?(data.volume??1):1);redraw();return true;
    }
    function localEdit(note,changes){
      try{
        edits.edit(scene,note.index,changes);
        if(!hasAudio()){duration=Math.max(duration,chartDuration());seek.max=duration;}
        const updated=data.editor_notes[note.index];
        if(editor?.index===note.index&&updated?.source_id===note.source_id){
          editor=updated;badge.textContent='时值 '+(updated.value||'—');solid.checked=!updated.dashed;
          grace.value=updated.grace||'normal';
          if(document.activeElement!==manual)manual.value=updated.value||'';
          durationOptions(updated);
          displayOptions(updated);
        }
        redraw();
      }catch(error){
        const unchanged=data.editor_notes[note.index];
        if(unchanged&&editor?.index===note.index)grace.value=unchanged.grace||'normal';
        status.textContent='编辑未应用：'+(error.message||String(error));
      }
    }
    function resolveEditorNote(sourceId,expectedIndex,revisionOk){
      const list=sourceId!=null?editorBySource.get(sourceId)||[]:[];
      if(list.length===1)return list[0];
      if(list.length>1&&Number.isFinite(expectedIndex)&&revisionOk!==false){
        // 同源多行：仅当业务行上的对象确为该来源时才可确认。
        const at=data.editor_notes[expectedIndex];
        if(at&&at.source_id===sourceId)return at;
      }
      return null;
    }
    async function commit(note,changes){
      if(destroyed)return;
      if(busy)return;
      if(note?.selected&&note.kind!=='candidate'&&
          (Object.hasOwn(changes,'solid')||Object.hasOwn(changes,'value')||Object.hasOwn(changes,'move')||Object.hasOwn(changes,'grace'))){localEdit(note,changes);return;}
      busy=true;for(const input of panel.querySelectorAll('input,select,button'))input.disabled=true;
      const sourceId=note.source_id||note.id;
      const isCandidate=note.kind==='candidate';
      const row=data.editor_notes[note.index];
      const currentNote=isCandidate?data.candidates.find(item=>item.id===sourceId):
        sourceId?resolveEditorNote(sourceId,note.index,true):row?.source_id==null?row:null;
      if(!currentNote){busy=false;for(const input of panel.querySelectorAll('input,select,button'))input.disabled=!editor;if(editor)displayOptions(editor);status.textContent='音符已改变，请重新选择';return;}
      note=currentNote;
      // 记录确认时刻该来源在数据中的唯一性：editorBySource 列表长度为 1
      // 即唯一。跨版本保存时 preview 端据此判断「旧版同源多行缩减为新版
      // 单行」的反例——此时旧行号+来源无法证明新单行就是点击的那个。
      const sourceUniqueAtConfirm=isCandidate?undefined:
        sourceId?(editorBySource.get(sourceId)||[]).length===1:undefined;
      const activating=changes.selected===true;
      const locator={source_id:note.source_id||note.id,index:note.index};let refreshError=null,saved=false,applied=false;status.textContent='保存中…';
      try{
        if(!await edits.flush())throw new Error('音符修改未写入，请点击保存状态重试');
        const fresh=isCandidate?await options.noteState({...changes,id:sourceId}):
          await options.rhythmIndex({...changes,index:note.index,source_id:note.source_id},
            {sourceUnique:sourceUniqueAtConfirm});
        saved=true;
        if(fresh.refresh_error)refreshError=String(fresh.refresh_error);
        else{
          const next=fresh.preview??await options.refreshAfterEdit();
          applied=await update(next);
          if(!applied)refreshError='预览已变化或画面刷新失败';
        }
        if(destroyed)return;
        if(!refreshError){
          const replacement=fresh.edited_index!=null?data.editor_notes[fresh.edited_index]:
            activating&&isCandidate?activatedNote(locator.source_id,note.time,locator.index):
            sourceUniqueAtConfirm?resolveEditorNote(locator.source_id,locator.index,false):null;
          if(changes.selected!==false&&replacement?.selected)openEditor({...replacement,kind:'rhythm'});
          else clearEditor();
          redraw();
        }
        status.textContent=refreshError?`已保存，画面恢复失败：${refreshError}`:activating&&!editor?'已启用，未能定位音符':'已保存';
      }catch(error){
        status.textContent=saved?`已保存，画面恢复失败：${error.message||String(error)}`:'保存失败：'+(error.message||String(error));
        if(!saved&&editor)openEditor(editor);
      }
      finally{busy=false;if(!destroyed){options.afterStructureEdit?.(saved,applied);for(const input of panel.querySelectorAll('input,select,button'))input.disabled=!editor;if(editor)displayOptions(editor);if(values.options.length<=1)values.disabled=true;moveBack.disabled=moveForward.disabled=!editor?.selected;}}
    }
    canvas.onclick=event=>{if(busy)return;const note=at(event);if(!note)return;status.textContent='';openEditor(note);redraw();if(!note.selected)commit(note,{selected:true,solid:!note.dashed});};
    canvas.onpointermove=event=>{const n=at(event),value=n&&(n.display_value===undefined?n.value:n.display_value);canvas.style.cursor=busy?'wait':n?'pointer':'';canvas.title=n?`${n.category||'音符'} · ${value||'-'} · ${n.selected?'点击编辑':'点击启用'}`:'';};
    visible.onchange=()=>editor&&commit(editor,{selected:visible.checked});solid.onchange=()=>editor&&commit(editor,{solid:solid.checked});
    values.onchange=()=>{if(editor&&values.value)commit(editor,{value:values.value});};manual.onchange=()=>{if(editor&&manual.value.trim())commit(editor,{value:manual.value.trim()});};
    const moveNote=direction=>{if(editor?.selected)commit(editor,{move:direction,move_value:moveValue.value.trim()||'96',move_count:moveCount.value.trim()||'1'});};
    moveBack.onclick=()=>moveNote(-1);moveForward.onclick=()=>moveNote(1);
    sizeSelect.onchange=()=>saveDisplay('below_size',sizeSelect.value==='auto'?null:Number(sizeSelect.value));
    indentSelect.onchange=()=>saveDisplay('below_indent',indentSelect.value==='auto'?null:Number(indentSelect.value));
    ringSelect.onchange=()=>saveDisplay('ring',ringSelect.value==='auto'?null:Number(ringSelect.value));
    tupletSelect.onchange=()=>{
      const custom=tupletSelect.value==='custom';tupletCustom.hidden=!custom;
      if(!custom)saveDisplay('tuplet',tupletSelect.value==='auto'?null:Number(tupletSelect.value));else tupletCustom.focus();
    };
    tupletCustom.onchange=()=>{const value=Number(tupletCustom.value);if(Number.isInteger(value)&&value>=2&&value<=64)saveDisplay('tuplet',value);};
    play.onclick=()=>playing||preparing?pause():resume();show.onchange=redraw;
    seek.oninput=()=>{const target=Number(seek.value);if(preparing)pause();position=target;if(hasAudio())audio.currentTime=position;started=performance.now();cancelAnimationFrame(frame);if(playing&&source.value==='realtime')realtime.start(position,rate,data.notes);draw();};
    speed.onchange=()=>{position=current();started=performance.now();rate=Number(speed.value);audio.playbackRate=rate;if(realtime)realtime.setRate(rate);redraw();};
    source.onchange=setSource;
    audio.onloadedmetadata=()=>{if(hasAudio()&&Number.isFinite(audio.duration)){duration=audio.duration;seek.max=duration;redraw();}};
    audio.onended=()=>{if(hasAudio())pause();};audio.onerror=()=>{if(hasAudio())status.textContent='音频加载失败，请切换音频来源';};setSource();draw();
    if(options.layout){
      const {canvasHost,controlsHost,editorHost}=options.layout;
      if(canvasHost)canvasHost.append(canvas);
      if(controlsHost)controlsHost.append(controls);
      if(editorHost)editorHost.append(editing,panel,hint);
      shell.remove();
    }
    function resizeWindow(){
      const rect=canvas.getBoundingClientRect();
      if(destroyed||!rect.width||!rect.height)return;
      const pixels=Math.round(canvas.height*rect.width/rect.height);
      if(pixels===canvas.width)return;
      windowWidth=pixels/6;canvas.width=pixels;targets=[];redraw();
    }
    const sizeObserver=new ResizeObserver(resizeWindow);
    sizeObserver.observe(canvas);
    resizeWindow();
    return {update,flushEdits:edits.flush,getEditVersion:()=>edits.version,hasUnsavedEdits:edits.pending,getData(){return data;},
      setVolume(value){data.volume=value;realtime?.setMusicVolume(value);mediaOutput.setVolume(source.value===baseAudio()?.url?value:1);},
      setDisplay(version,mask){
        if(data.version===version&&data.ring_mask===mask)return;
        data.ring_mask=mask;
        updateAutoRing(editor);
        if(data.version!==version){
          data.version=version;
          window.RhythmNoteEdit.layout(data,scene);
        }
        redraw();
      },
      toggle(){if(!destroyed)playing||preparing?pause():resume();},destroy(){edits.destroy();sizeObserver.disconnect();destroyed=true;playVersion++;updateVersion++;playing=false;preparing=false;if(realtime)realtime.destroy();mediaOutput.destroy();cancelAnimationFrame(frame);audio.pause();audio.removeAttribute('src');audio.load();scene=null;canvas.remove();controls.remove();editing.remove();panel.remove();hint.remove();shell.remove();}};
  }
  return {create};
})();
