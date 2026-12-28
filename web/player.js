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
    function setNotes(events){notes=[...(events||[])].sort((a,b)=>a[0]-b[0]);if(active)refresh(true);}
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
  const timeLabel=s=>`${Math.floor(Math.max(0,s)/60)}:${Math.floor(Math.max(0,s)%60).toString().padStart(2,'0')}`;
  function beatAt(events,time){
    if(!events.length)return 0;
    if(events[0].length>3){
      const first=events[0];if(time<first[0])return time*first[1]*first[2]/60000;
      let low=0,high=events.length;while(low<high){const middle=(low+high)>>>1;if(events[middle][0]<=time)low=middle+1;else high=middle;}
      const event=events[Math.max(0,low-1)];return event[3]+(time-event[0])*event[1]*event[2]/60000;
    }
    const [first,bpm,speed]=events[0];let beat=first*bpm*speed/60000;
    if(time<first)return time*bpm*speed/60000;
    for(let i=0;i<events.length;i++){
      const [start,b,s]=events[i],end=i+1<events.length?events[i+1][0]:time;
      if(time<=end)return beat+(time-start)*b*s/60000;
      beat+=(end-start)*b*s/60000;
    }return beat;
  }
  function msAtBeat(events,beat){
    if(!events.length)return 0;
    if(events[0].length>3&&beat<events[0][3])return beat*60000/(events[0][1]*events[0][2]);
    let low=0,high=events.length;while(low<high){const middle=(low+high)>>>1;if(events[middle].length>3&&events[middle][3]<=beat)low=middle+1;else high=middle;}
    const event=events[Math.max(0,low-1)],base=event.length>3?event[3]:event[0]*event[1]*event[2]/60000;
    return event[0]+(beat-base)*60000/(event[1]*event[2]);
  }
  function timingAt(events,time){
    if(!events.length)return [0,0,1,0];
    let low=0,high=events.length;while(low<high){const middle=(low+high)>>>1;if(events[middle][0]<=time)low=middle+1;else high=middle;}
    return events[Math.max(0,low-1)];
  }
  function svgImage(text,urls){
    const url=URL.createObjectURL(new Blob([text],{type:'image/svg+xml'}));urls.push(url);
    return new Promise((resolve,reject)=>{const img=new Image();img.onload=()=>resolve(img);img.onerror=()=>reject(new Error('SVG 加载失败'));img.src=url;});
  }
  async function svgSource(text,tiles,urls,onload){
    if(Array.isArray(tiles)&&tiles.length)return {tiles,images:new Map(),urls};
    return {full:await svgImage(text,urls),urls};
  }
  function releaseSvgSource(source){
    for(const url of source?.urls||[])URL.revokeObjectURL(url);
    source?.images?.clear();
  }
  const element=WorkbenchUI.element;
  function numeric(value){const v=String(value).replace(/!$/,'');if(v.endsWith('.'))return numeric(v.slice(0,-1))/1.5;const p=v.split('/');return p.length===2?Number(p[0])/Number(p[1]):Number(v);}
  function tupleCount(value){let number=numeric(String(value).replaceAll('@','').replace(/!$/,'').replace(/\.$/,''))*2;if(!Number.isInteger(number)||number<=0)return 1;while(number%2===0)number/=2;return number;}
  async function create(initial,parent,options={}){
    let data=initial,urls=[],destroyed=false,frame=0,playing=false,position=0,started=0,rate=1,duration=data.duration,busy=false,targets=[],editor=null;
    let realtime=null,preparing=false,playVersion=0,updateVersion=0;
    const audio=new Audio();audio.preload='metadata';
    const mediaOutput=window.RhythmAudio.mediaOutput(audio);
    const shell=element('div',null,parent);shell.className='scroll-player';
    // 画布高度由两种模式共用，窗口宽度只决定可见拍数。
    let windowWidth=400;
    const scrollOffset=(raw)=>Math.min(Math.max(0,raw),Math.max(0,data.canvas_width-(data.viewport_width||320)));
    const canvas=element('canvas',null,shell);canvas.width=windowWidth*6;canvas.height=192;canvas.setAttribute('aria-label','实时滚动节奏预览');
    const context=canvas.getContext('2d');
    const controls=element('div',null,shell);controls.className='player-controls';
    const play=element('button','播放',controls);play.dataset.action='play';play.className='secondary';
    const seek=element('input',null,controls);seek.type='range';seek.min=0;seek.max=duration;seek.step=.001;seek.value=0;seek.setAttribute('aria-label','播放进度');
    const clock=element('span',null,controls);clock.className='player-clock';
    const speed=element('select',null,controls);speed.setAttribute('aria-label','播放速度');
    for(const value of [.5,.75,1,1.25,1.5,2]){const o=element('option',`${value}倍`,speed);o.value=value;}speed.value=1;
    const source=element('select',null,controls);source.setAttribute('aria-label','音频来源');
    for(const [value,label] of [['','静音'],['realtime','实时打击音']]){const o=element('option',label,source);o.value=value;}
    for(const item of data.audio||[]){const o=element('option',item.label+' · '+item.name,source);o.value=item.url;}
    source.value='realtime';
    const editing=element('div',null,shell);editing.className='player-editing';
    element('strong','音符编辑',editing);
    const status=element('span','',editing);status.className='hint';status.dataset.action='annotation-status';status.setAttribute('role','status');
    const showLabel=element('label',null,editing),show=element('input',null,showLabel);
    show.type='checkbox';show.checked=true;show.dataset.action='show-candidates';showLabel.title='黄键、蛇拐点和隐藏音符';showLabel.append('显示候选音符');
    const collapse=element('button','收起编辑',editing);collapse.type='button';collapse.className='secondary';collapse.hidden=true;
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
    const meta=element('div',null,panel);meta.className='note-meta';
    const badge=element('strong','未选择',meta);
    meta.append(detail,visibleLabel,solidLabel);
    const fields=element('div',null,panel);fields.className='note-fields';fields.append(valueLabel);
    element('label','手动时值',fields).append(manual);
    element('label','倚音类型',fields).append(grace);
    moveBack.textContent='← 前移';moveForward.textContent='后移 →';
    panel.append(moveControls);
    const hint=element('p','点击下方音符开始编辑，淡色音符可直接启用。',shell);hint.className='hint';
    let rhythm,base,loadingValues=false;
    let rhythmUrls=[],baseUrls=[];
    try{[rhythm,base]=await Promise.all([svgSource(data.rhythm,data.rhythm_tiles,rhythmUrls,redraw),svgSource(data.default,data.default_tiles,baseUrls,redraw)]);}catch(error){for(const url of [...rhythmUrls,...baseUrls])URL.revokeObjectURL(url);shell.remove();throw error;}
    function tileImage(source,index){
      let cached=source.images.get(index);if(cached){source.images.delete(index);source.images.set(index,cached);return cached.image;}
      const tile=source.tiles[index];if(!tile)return null;
      const url=URL.createObjectURL(new Blob([tile.svg],{type:'image/svg+xml'}));source.urls.push(url);
      const image=new Image(),entry={image,url,failed:false};image.onload=()=>{if(!destroyed&&(source===rhythm||source===base)&&source.images.get(index)===entry){if(playing){cancelAnimationFrame(frame);frame=requestAnimationFrame(draw);}else redraw();}};
      image.onerror=()=>{if(destroyed||source.images.get(index)!==entry)return;entry.failed=true;status.textContent='节奏图分块加载失败，当前分块可能不完整';if(playing){cancelAnimationFrame(frame);frame=requestAnimationFrame(draw);}else redraw();};
      image.src=url;source.images.set(index,entry);
      while(source.images.size>8){const [oldIndex,old]=source.images.entries().next().value;if(oldIndex===index)break;source.images.delete(oldIndex);const at=source.urls.indexOf(old.url);if(at>=0)source.urls.splice(at,1);URL.revokeObjectURL(old.url);}
      return image;
    }
    function tileRange(source,left,right){
      let low=0,high=source.tiles.length;while(low<high){const middle=(low+high)>>>1,tile=source.tiles[middle];if(tile.start+tile.width<=left)low=middle+1;else high=middle;}
      const first=low;let end=first;while(end<source.tiles.length&&source.tiles[end].start<right)end++;
      return [first,end];
    }
    function readyWindow(source,left,right){
      if(!source?.tiles)return true;
      const [first,end]=tileRange(source,left,right),lastIndex=end-1;
      let ready=true;
      for(let index=Math.max(0,first-1);index<=Math.min(source.tiles.length-1,lastIndex+1);index++){
        const image=tileImage(source,index),entry=source.images.get(index);if(index>=first&&index<=lastIndex&&(!image?.complete||(!image.naturalWidth&&!entry?.failed)))ready=false;
      }
      return ready;
    }
    async function waitWindow(source,left,right){
      if(!source?.tiles)return;
      const [first,last]=tileRange(source,left,right);
      const pending=[];
      for(let index=first;index<last;index++){const image=tileImage(source,index);if(image&&!image.complete)pending.push(new Promise(resolve=>{image.addEventListener('load',resolve,{once:true});image.addEventListener('error',resolve,{once:true});}));}
      await Promise.all(pending);
    }
    function drawSource(source,left,right,destX){
      if(!source||right<=left)return;
      if(source.full){context.drawImage(source.full,left,0,right-left,32,destX,0,(right-left)*6,192);return;}
      const [first,end]=tileRange(source,left,right);
      for(let index=first;index<end;index++){
        const tile=source.tiles[index],from=Math.max(left,tile.start),to=Math.min(right,tile.start+tile.width);
        if(to<=from)continue;
        const image=tileImage(source,index);
        if(image?.complete&&image.naturalWidth){
          context.drawImage(image,from-tile.start,0,to-from,32,destX+(from-left)*6,0,(to-from)*6,192);
        }
      }
    }
    function baseAudio(){return (data.audio||[]).find(item=>item.kind==='music'||/^base\.(ogg|mp3|wav)$/i.test(item.name)||item.label==='原曲');}
    function hasAudio(){return !!source.value&&source.value!=='realtime';}
    function current(){return source.value==='realtime'?(playing?realtime.current():position):hasAudio()?audio.currentTime:playing?position+(performance.now()-started)/1000*rate:position;}
    function redraw(){if(!playing&&!destroyed)draw();}
    const indexNotes=notes=>(notes||[]).map((note,order)=>({note,order,x:noteX(note)})).sort((a,b)=>a.x-b.x);
    let editorIndex,candidateIndex,positionTree=new Float64Array((data.editor_notes||[]).length+1);
    let editorBySource=new Map(),editorNodeByNote=new Map();
    let candidateById=new Map(),candidateNodeById=new Map();
    const locallyChangedNotes=new Set(),locallyChangedRanges=[],localErasePatches=[];
    function treeAdd(index,value){for(let i=index+1;i<positionTree.length;i+=i&-i)positionTree[i]+=value;}
    function treePrefix(index){let value=0;for(let i=index+1;i>0;i-=i&-i)value+=positionTree[i];return value;}
    function treeRange(start,end,value){if(start>end||!value)return;treeAdd(start,value);if(end+1<(positionTree.length-1))treeAdd(end+1,-value);}
    function noteBaseX(note){return note.position_x_base??note.display_x??note.x;}
    function noteX(note){return note.position_index===undefined?noteBaseX(note):noteBaseX(note)+treePrefix(note.position_index);}
    function displayBeat(note){return noteX(note)/48-(data.drawing_origin??data.measure_origin??16)+data.first_note_beat;}
    function indexVisibleNotes(preservePositions=false,preserveCandidateOrder=false){
      const previous=preservePositions?new Map((data.editor_notes||[]).map(note=>[note,noteX(note)])):null;
      positionTree=new Float64Array((data.editor_notes||[]).length+1);
      editorBySource=new Map();
      for(let i=0;i<(data.editor_notes||[]).length;i++){
        const note=data.editor_notes[i],base=note.position_x_base??note.display_x??note.x;
        note.position_x_base=base;note.position_index=i;note.index=i;
        if(note.source_id)editorBySource.set(note.source_id,note);
        if(previous&&previous.has(note))treeRange(i,i,previous.get(note)-base);
      }
      if(!preservePositions){
        editorIndex=(data.editor_notes||[]).map(note=>({note,order:0,x:noteX(note)})).sort((a,b)=>a.x-b.x);
        editorIndex.forEach((node,order)=>{node.order=order;});
        editorNodeByNote=new Map(editorIndex.map(node=>[node.note,node]));
      }
      candidateById=new Map((data.candidates||[]).map(note=>[note.id||note.source_id,note]));
      if(!preserveCandidateOrder)candidateIndex=indexNotes(data.candidates);
      candidateNodeById=new Map();
      for(let i=0;i<candidateIndex.length;i++){
        const node=candidateIndex[i];node.order=i;candidateNodeById.set(node.note.id||node.note.source_id,node);
      }
    }
    indexVisibleNotes();
    function visibleNotes(index,offset){
      let low=0,high=index.length;
      while(low<high){const middle=(low+high)>>>1;if((noteX(index[middle].note)-offset)*6<200)low=middle+1;else high=middle;}
      const visible=[];
      for(let i=low;i<index.length&&(noteX(index[i].note)-offset)*6<=canvas.width+35;i++)visible.push(index[i]);
      return visible.map(item=>item.note);
    }
    function removeEditorIndex(note){
      const node=editorNodeByNote.get(note);
      editorIndex.splice(node.order,1);
      editorNodeByNote.delete(note);
      for(let i=node.order;i<editorIndex.length;i++){editorIndex[i].order=i;}
    }
    function addEditorIndex(note){
      const x=noteX(note),node={note,order:0,x};let low=0,high=editorIndex.length;
      while(low<high){const middle=(low+high)>>>1;if(noteX(editorIndex[middle].note)<=x)low=middle+1;else high=middle;}
      editorIndex.splice(low,0,node);
      for(let i=low;i<editorIndex.length;i++)editorIndex[i].order=i;
      editorNodeByNote.set(note,node);
    }
    function addChangedRange(start,end){
      if(start>end)return;let left=start,right=end,index=0;
      while(index<locallyChangedRanges.length&&locallyChangedRanges[index].end+1<left)index++;
      while(index<locallyChangedRanges.length&&locallyChangedRanges[index].start<=right+1){left=Math.min(left,locallyChangedRanges[index].start);right=Math.max(right,locallyChangedRanges[index].end);locallyChangedRanges.splice(index,1);}
      locallyChangedRanges.splice(index,0,{start:left,end:right});
    }
    function locallyChanged(note){
      if(locallyChangedNotes.has(note.source_id))return true;
      const index=note.position_index;if(index===undefined)return false;
      let low=0,high=locallyChangedRanges.length;while(low<high){const middle=(low+high)>>>1;if(locallyChangedRanges[middle].end<index)low=middle+1;else high=middle;}
      return low<locallyChangedRanges.length&&locallyChangedRanges[low].start<=index;
    }
    function addEraseRegion(start,end){
      if(end<start)[start,end]=[end,start];
      let low=0,high=localErasePatches.length;
      while(low<high){const middle=(low+high)>>>1;if(localErasePatches[middle].end<start)low=middle+1;else high=middle;}
      let left=start,right=end,index=low;
      while(index<localErasePatches.length&&localErasePatches[index].start<=right){
        left=Math.min(left,localErasePatches[index].start);right=Math.max(right,localErasePatches[index].end);localErasePatches.splice(index,1);
      }
      localErasePatches.splice(index,0,{start:left,end:right});
    }
    function noteHalfWidth(value,delta){
      const label=String(value||'').replace(/!$/,'');let half=42;
      if(label&&label!=='-'){
        const dotted=label.endsWith('.'),number=Number(dotted?label.slice(0,-1):label);
        let size=34.2;if(dotted&&(number===32||number===28))size=32.4;else if(number>=25)size=28.8;
        context.font=`${String(value).endsWith('!')?'italic ':''}${size}px "${dotted?'Exo Semibold':'Exo Medium'}",sans-serif`;
        half=Math.max(half,context.measureText(label).width/2+5);
      }
      if(Math.abs(Number(delta)||0)>5){context.font='19.8px sans-serif';half=Math.max(half,context.measureText(`${Math.round(delta)>0?'+':''}${Math.round(delta)}`).width/2+4);}
      return half;
    }
    function addErasePatch(x,value,delta){
      const worldHalf=noteHalfWidth(value,delta)/6;addEraseRegion(x-worldHalf,x+worldHalf);
    }
    function addCandidateIndex(note){
      const node={note,order:0,x:noteX(note)};let low=0,high=candidateIndex.length;
      while(low<high){const middle=(low+high)>>>1;if(candidateIndex[middle].x<=node.x)low=middle+1;else high=middle;}
      candidateIndex.splice(low,0,node);
      for(let i=low;i<candidateIndex.length;i++)candidateIndex[i].order=i;
      candidateNodeById.set(note.id||note.source_id,node);
    }
    function removeCandidateIndex(note){
      const key=note.id||note.source_id,node=candidateNodeById.get(key);if(!node)return false;
      candidateIndex.splice(node.order,1);candidateNodeById.delete(key);
      for(let i=node.order;i<candidateIndex.length;i++)candidateIndex[i].order=i;
      return true;
    }
    function ghost(item,x){
      const displayValue=item.display_value===undefined?item.value:item.display_value;
      context.save();context.globalAlpha=.25;context.strokeStyle='#fff';context.fillStyle='#000';context.lineWidth=3;context.setLineDash(item.dashed===false?[]:[6,6]);
      const dotted=String(displayValue||'').endsWith('.');
      context.save();context.translate(x,72);if(dotted)context.rotate(Math.PI/4);
      context.beginPath();if(dotted)context.rect(-27.6,-27.6,55.2,55.2);else context.arc(0,0,34.5,0,Math.PI*2);context.fill();context.stroke();context.setLineDash([]);
      context.fillStyle=item.color||(item.type==='arc'?'#ffb74d':'#33ff00');context.beginPath();if(dotted)context.rect(-24.6,-24.6,49.2,49.2);else context.arc(0,0,30,0,Math.PI*2);context.fill();context.restore();
      if(displayValue){context.font='22px sans-serif';context.textAlign='center';context.fillText(displayValue,x,182);}
      if(Math.abs(item.delta_ms||0)>5){context.fillStyle='#ffb4ab';context.font='20px sans-serif';context.textAlign='center';context.fillText(`${Math.round(item.delta_ms)>0?'+':''}${Math.round(item.delta_ms)}`,x,21);}
      context.restore();
    }
    function restoreNotePatch(start,end,offset){
      const left=Math.max(0,(start-offset)*6),right=Math.min(canvas.width,(end-offset)*6);
      if(right<=left)return;
      context.save();context.beginPath();context.rect(left,0,right-left,192);context.clip();
      drawSource(base,offset+left/6,offset+right/6,left);context.restore();
    }
    function intersectsErase(x,value,delta,regions){
      const radius=noteHalfWidth(value,delta)/6;let low=0,high=regions.length;
      while(low<high){const middle=(low+high)>>>1;if(regions[middle].end<x-radius)low=middle+1;else high=middle;}
      return low<regions.length&&regions[low].start<=x+radius;
    }
    function paintNoteGlyph(item,x){
      context.save();context.translate(x,(item.display_y??12)*6);context.fillStyle='#000';context.strokeStyle='white';context.lineWidth=3;
      const dotted=String(item.value||'').endsWith('.');context.beginPath();if(dotted){context.save();context.rotate(Math.PI/4);context.rect(-27.6,-27.6,55.2,55.2);context.restore();}else context.arc(0,0,34.5,0,Math.PI*2);
      context.fill();context.setLineDash(item.dashed?[6,6]:[]);context.stroke();context.setLineDash([]);
      context.fillStyle=item.color||'#33ff00';context.strokeStyle='#000';context.lineWidth=3;context.beginPath();if(dotted){context.save();context.rotate(Math.PI/4);context.rect(-24.6,-24.6,49.2,49.2);context.restore();}else context.arc(0,0,30,0,Math.PI*2);context.fill();context.stroke();context.restore();
    }
    function paintValueLabel(item,x){
      if(item.value&&item.value!=='-'){
        const label=String(item.value).replace(/!$/,''),dotted=label.endsWith('.');
        const number=Number(dotted?label.slice(0,-1):label);let fontSize=34.2,baseline=180.3;
        if(dotted&&(number===32||number===28)){fontSize=32.4;baseline=179.88;}
        else if(number>=25){fontSize=28.8;baseline=179.1;}
        context.font=`${item.dashed?'italic ':''}${fontSize}px "${dotted?'Exo Semibold':'Exo Medium'}",sans-serif`;context.textAlign='center';
        const width=Math.min(108,context.measureText(label).width+8);context.fillStyle='#fff';context.fillRect(x-width/2,145,width,44);
        context.fillStyle=dotted?'#dd1313':'#000';
        context.fillText(label,x,baseline);
      }
    }
    function paintDeviation(item,x){
      if(Math.abs(item.delta_ms||0)>5){context.fillStyle='#ffb4ab';context.font='19.8px sans-serif';context.textAlign='center';context.fillText(`${Math.round(item.delta_ms)>0?'+':''}${Math.round(item.delta_ms)}`,x,21);}
    }
    function draw(){
      if(destroyed)return;
      const time=Math.min(duration,Math.max(0,current())),origin=data.measure_origin||16,drawingOrigin=data.drawing_origin??origin,beat=beatAt(data.events,time*1000)-data.first_note_beat,rawOffset=(drawingOrigin-1.139+beat)*48,offset=scrollOffset(rawOffset);
      const baseReady=readyWindow(base,offset,offset+windowWidth),rhythmReady=readyWindow(rhythm,offset,offset+windowWidth);
      if(!baseReady||!rhythmReady){targets=[];if(playing){cancelAnimationFrame(frame);frame=requestAnimationFrame(draw);}return;}
      context.fillStyle='#000';context.fillRect(0,0,canvas.width,144);context.fillStyle='#fff';context.fillRect(0,144,canvas.width,48);
      drawSource(base,offset,offset+windowWidth,0);drawSource(rhythm,offset,offset+windowWidth,0);
      const dirtyRegions=[];let patchLow=0,patchHigh=localErasePatches.length;
      while(patchLow<patchHigh){const middle=(patchLow+patchHigh)>>>1;if(localErasePatches[middle].end<offset)patchLow=middle+1;else patchHigh=middle;}
      for(let i=patchLow;i<localErasePatches.length&&localErasePatches[i].start<=offset+windowWidth;i++){
        const region=localErasePatches[i];dirtyRegions.push(region);restoreNotePatch(region.start,region.end,offset);
      }
      targets=[];const repaint=[],ghosts=[];
      for(const note of visibleNotes(editorIndex,offset)){
        const x=(noteX(note)-offset)*6;if(!note.selected&&!show.checked)continue;
        const item={...note,screenX:x,screenY:(note.display_y??12)*6};
        if(locallyChanged(note)&&Number.isFinite(Number(note.source_ms)))item.delta_ms=msAtBeat(data.events,displayBeat(note))-Number(note.source_ms);
        targets.push(item);
        if(note.selected&&intersectsErase(noteX(note),item.value,item.delta_ms,dirtyRegions))repaint.push(item);
        if(!note.selected)ghosts.push(item);
      }
      if(dirtyRegions.length&&repaint.length){
        context.save();context.beginPath();
        for(const region of dirtyRegions){const left=Math.max(0,(region.start-offset)*6),right=Math.min(canvas.width,(region.end-offset)*6);if(right>left)context.rect(left,0,right-left,192);}
        context.clip();
        for(const item of repaint)paintNoteGlyph(item,item.screenX);
        for(const item of repaint)paintValueLabel(item,item.screenX);
        for(const item of repaint)paintDeviation(item,item.screenX);
        context.restore();
      }
      for(const item of ghosts)ghost(item,item.screenX);
      if(show.checked)for(const note of visibleNotes(candidateIndex,offset)){const x=(note.x-offset)*6;const item={...note,kind:'candidate',selected:false,dashed:note.dashed!==false,screenX:x};targets.push(item);ghost(item,x);}
      if(editor){
        const id=editor.source_id||editor.id;
        const picked=targets.find(n=>id?(n.source_id||n.id)===id:n.kind!=='candidate'&&n.index===editor.index);
        if(picked){
          context.save();context.strokeStyle='#c7baff';context.lineWidth=4;
          context.beginPath();context.arc(picked.screenX,picked.screenY??72,picked.grace?29:41,0,2*Math.PI);context.stroke();context.restore();
        }
      }
      context.fillStyle='#b6a0ff';context.fillRect(1.139*288-1,0,2,192);
      const event=timingAt(data.events,time*1000);
      context.fillStyle='#18151f';context.fillRect(0,0,200,192);context.fillStyle='#e5d4ff';context.font='25px sans-serif';context.fillText('BPM',22,58);
      context.fillStyle='#fff';context.font='52px sans-serif';context.fillText(String(Math.round(event[1]*event[2])),22,120);
      let count=0,start=origin;for(const point of data.measures||[]){if(point<=origin+beat+1e-6){count++;start=point;}else break;}
      const measure=Math.max(0,count-(data.measure_base??1)+1);
      canvas.dataset.measure=measure;if(measure){context.fillStyle='#e5d4ff';context.font='19px sans-serif';context.fillText(`小节 ${measure} · 拍 ${(origin+beat-start).toFixed(2)}`,22,165);}
      seek.value=time;clock.textContent=`${timeLabel(time)} / ${timeLabel(duration)}`;canvas.dataset.time=time;canvas.dataset.beat=beat;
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
      if(x<200||y<5||y>112)return null;
      const distance=n=>Math.hypot(n.screenX-x,(n.screenY??72)-y);
      return targets.reduce((best,n)=>distance(n)<=(n.grace?26:36)&&(!best||distance(n)<distance(best))?n:best,null);
    }
    function durationOptions(note){
      values.replaceChildren();
      const placeholder=element('option','选择时值',values);placeholder.value='';placeholder.disabled=true;placeholder.selected=true;
      const options=[];for(const [grid,value] of note.duration_grids||[])options.push([value,`${grid}分网格 ${value}`]);
      const ms=Number(note.duration_ms),beats=Number(note.duration_beats);
      if(ms>0&&beats>0){const value=note.duration_value||String(4/beats);options.push([value,`${note.insertion_value?'插入时值':note.saved_value?'当前时值':data.values_pending?'近似时值':'原谱时值'} ${value}`]);}
      if(note.source_value&&note.source_value!==note.duration_value)options.push([note.source_value,`原谱参考 ${note.source_value}`]);
      for(const value of note.duration_choices||[])options.push([value,`10ms 内 ${value}`]);
      const seen=new Set();for(const [raw,label] of options){const value=raw;if(seen.has(value))continue;seen.add(value);const o=element('option',label.replace(raw,value),values);o.value=value;}
      values.disabled=busy||!options.length;detail.textContent=ms>0?`原始间隔 ${ms.toFixed(3)} ms`:'末尾音符无后续间隔';
    }
    function clearEditor(){
      editor=null;collapse.hidden=true;panel.hidden=false;status.textContent='';
      badge.textContent='未选择';detail.textContent='';manual.value='';manual.placeholder='输入时值';
      values.replaceChildren(new Option('选择时值',''));grace.value='normal';visible.checked=solid.checked=false;
      hint.textContent='点击下方音符开始编辑，淡色音符可直接启用。';
      for(const input of panel.querySelectorAll('input,select,button'))input.disabled=true;
    }
    clearEditor();
    function activatedNote(id,time){
      const match=editorBySource.get(id);
      if(match?.selected&&(data.source==='phi'||!Number.isFinite(time)||match.source_ms===time))return match;
      // AFF 候选转为正式音符时可能重新编号，仅接受唯一的同源时间。
      if(!Number.isFinite(time))return null;
      const same=data.editor_notes.filter(n=>n.selected&&n.source_ms===time);
      return same.length===1?same[0]:null;
    }
    function openEditor(note){
      for(const input of panel.querySelectorAll('input,select,button'))input.disabled=busy;
      badge.textContent=note.selected?'时值 '+(note.value||'—'):'候选音符';
      hint.textContent='与原谱偏差超过 5 ms 时，音符上方会显示偏差。';
      editor=note;grace.value=String(note.value).startsWith('@')?'after':String(note.value).replace(/!$/,'').endsWith('@')?'before':'normal';panel.hidden=false;collapse.hidden=false;collapse.textContent='收起编辑';visible.checked=!!note.selected;solid.checked=!note.dashed;manual.value=note.value||'';manual.placeholder='输入时值';
      durationOptions(note);
      moveBack.disabled=moveForward.disabled=busy||!note.selected;
    }
    function restoreEditor(note,collapsed=panel.hidden,kind){
      openEditor(kind?{...note,kind}:note);
      if(collapsed){panel.hidden=true;collapse.textContent='展开编辑';}
    }
    collapse.onclick=()=>{if(!editor)return;panel.hidden=!panel.hidden;collapse.textContent=panel.hidden?'展开编辑':'收起编辑';};
    function loadValues(){
      if(!data.values_pending||!options.loadValues||loadingValues||destroyed)return;
      const requested=data,requestedRevision=data.revision;
      loadingValues=true;
      options.loadValues().then(result=>{
        if(destroyed||data!==requested||result.revision!==data.revision)return;
        for(const note of data.editor_notes||[]){
          const value=result.editor[note.index];if(value){note.duration_value=value;if(note.display_source_value)note.source_value=value;note.saved_value=false;}
        }
        for(const note of data.candidates||[]){
          const entry=result.candidates[note.id];if(entry){note.source_value=entry[0];if(note.display_source_value)note.display_value=entry[0];if(!note.insertion_value){note.value=entry[0];note.color=entry[1];note.duration_value=note.value;}else if(note.display_source_value)note.color=entry[1];}
        }
        data.values_pending=false;
        if(editor){
          const note=editor.kind==='candidate'?data.candidates.find(note=>note.id===editor.id):data.editor_notes.find(note=>note.index===editor.index);
          if(note){
            Object.assign(editor,note);
            if(document.activeElement===values)values.addEventListener('blur',()=>{if(editor&&!busy)durationOptions(editor);},{once:true});
            else durationOptions(editor);
          }
        }
        redraw();
      }).catch(()=>{}).finally(()=>{
        loadingValues=false;
        if((data!==requested||data.revision!==requestedRevision)&&data.values_pending)loadValues();
      });
    }
    async function update(next,accept=()=>true){
      const version=++updateVersion;
      const selectedId=editor?.source_id||editor?.id||null,selectedKind=editor?.kind,selectedIndex=editor?.index,selectedRevision=data.revision,editorCollapsed=panel.hidden&&!!editor;
      const nextRhythmUrls=[],nextBaseUrls=[];let images;
      const replaceRhythm=!!next.rhythm_tiles||next.rhythm!==data.rhythm||!!data.rhythm_tiles;
      const replaceBase=next.default_tiles!==undefined||
        (next.default!==undefined&&(next.default!==data.default||!!data.default_tiles));
      try{images=await Promise.all([replaceRhythm?svgSource(next.rhythm,next.rhythm_tiles,nextRhythmUrls,redraw):rhythm,
        replaceBase?svgSource(next.default,next.default_tiles,nextBaseUrls,redraw):base]);}
      catch(error){for(const u of [...nextRhythmUrls,...nextBaseUrls])URL.revokeObjectURL(u);throw error;}
      if(destroyed||version!==updateVersion||!accept()){for(const u of [...nextRhythmUrls,...nextBaseUrls])URL.revokeObjectURL(u);return false;}
      if(replaceRhythm){releaseSvgSource(rhythm);rhythm=images[0];rhythmUrls=nextRhythmUrls;}
      if(replaceBase){releaseSvgSource(base);base=images[1];baseUrls=nextBaseUrls;}
      data={...next,default:next.default??data.default};locallyChangedNotes.clear();locallyChangedRanges.length=0;localErasePatches.length=0;indexVisibleNotes();
      if(editor){const candidateReplacement=selectedId&&selectedKind==='candidate'?data.candidates.find(note=>note.id===selectedId):null;
        const replacement=candidateReplacement||(selectedKind==='candidate'?activatedNote(selectedId,editor.time):selectedId?editorBySource.get(selectedId):
          next.revision===selectedRevision?data.editor_notes[selectedIndex]:null);
        if(replacement)restoreEditor(replacement,editorCollapsed,candidateReplacement?'candidate':undefined);
        else clearEditor();}
      if(!hasAudio())duration=Math.max(next.duration,source.value==='realtime'&&realtime?realtime.musicDuration:0);seek.max=duration;
      if(realtime){realtime.setMusicVolume(data.volume??1);realtime.setNotes(data.notes);}mediaOutput.setVolume(source.value===baseAudio()?.url?(data.volume??1):1);redraw();loadValues();return true;
    }
    function planLocalUpdate(change){
      const changes=change.updated_notes||[change];
      const changedIds=new Set(changes.map(item=>item.source_id).filter(Boolean));
      const requestedRange=change.position_shift_range;
      const changedByRange=note=>requestedRange&&note.position_index>=Number(requestedRange.start_index)&&note.position_index<=Number(requestedRange.end_index);
      function nearbyUnchanged(x,ignore){
        let low=0,high=editorIndex.length;
        while(low<high){const middle=(low+high)>>>1;if(noteX(editorIndex[middle].note)<x)low=middle+1;else high=middle;}
        // 仅扫描命中半径内的音符，避免沿整段已平移的后缀查找。
        for(const step of [-1,1]){
          for(let i=step<0?low-1:low;i>=0&&i<editorIndex.length;i+=step){
            const other=editorIndex[i].note;
            if(Math.abs(noteX(other)-x)*6>=56)break;
            if(other!==ignore&&!changedIds.has(other.source_id)&&!changedByRange(other))return true;
          }
        }
        return false;
      }
      const planned=[];
      for(const update of changes){
        const note=update.source_id?editorBySource.get(update.source_id):data.editor_notes[update.index];
        if(!note||note.grace||tupleCount(note.value)!==1||! /^(?:\d{1,2}\.?|-)!?$/.test(String(update.value)))return false;
        const oldX=noteX(note),newBeat=update.beat===undefined?displayBeat(note)+Number(update.position_shift||0):Number(update.beat);
        const newX=update.beat===undefined?oldX+Number(update.position_shift||0)*48:
          ((data.drawing_origin??data.measure_origin)+newBeat-data.first_note_beat)*48;
        if(nearbyUnchanged(oldX,note)||(newX!==oldX&&nearbyUnchanged(newX,note)))return false;
        planned.push({update,note,oldX,newX,newBeat});
      }
      const plannedPositions=new Map(planned.map(item=>[item.note,item.newX]));
      for(const item of planned){
        const node=editorNodeByNote.get(item.note);
        if(!node||editorIndex[node.order]!==node)return false;
        const previous=editorIndex[node.order-1]?.note,following=editorIndex[node.order+1]?.note;
        const previousX=previous?(plannedPositions.get(previous)??noteX(previous)):null;
        const followingX=following?(plannedPositions.get(following)??noteX(following)):null;
        if((previousX!==null&&item.newX<previousX)||(followingX!==null&&item.newX>followingX))return false;
      }
      const removedIds=change.removed_ids||[],insertions=change.inserted_notes||[];
      for(const sourceId of removedIds){
        const note=editorBySource.get(sourceId),node=editorNodeByNote.get(note);
        if(!node||editorIndex[node.order]!==node||data.editor_notes[note.index]!==note)return false;
        if(nearbyUnchanged(noteX(note),note))return false;
      }
      const insertionRows=new Map();
      for(const inserted of insertions){
        const id=inserted.source_id,candidate=candidateById.get(id),node=candidateNodeById.get(id);
        if(!candidate||!node||node.note!==candidate||candidateIndex[node.order]!==node)return false;
        const row=data.candidates.indexOf(candidate);
        if(row<0||! /^(?:\d{1,2}\.?|-)!?$/.test(String(inserted.value)))return false;
        insertionRows.set(id,row);
        const x=((data.drawing_origin??data.measure_origin)+Number(inserted.beat)-data.first_note_beat)*48;
        if(nearbyUnchanged(x,null))return false;
      }
      let rangePlan=null;
      if(requestedRange?.shift){
        const start=Number(requestedRange.start_index),end=Number(requestedRange.end_index),shift=Number(requestedRange.shift)*48;
        const first=data.editor_notes[start],last=data.editor_notes[end],previous=data.editor_notes[start-1],following=data.editor_notes[end+1];
        if(!first||!last)return false;
        if(previous&&(noteX(first)+shift<=noteX(previous)||Math.abs(noteX(first)+shift-noteX(previous))*6<56))return false;
        if(following&&(noteX(following)<=noteX(last)+shift||Math.abs(noteX(following)-noteX(last)-shift)*6<56))return false;
        rangePlan={start,end,shift,first,last};
      }
      const plannedCandidates=[];
      for(const update of change.candidate_updates||[]){
        const candidate=candidateById.get(update.source_id),node=candidateNodeById.get(update.source_id);
        if(!candidate||!node)return false;
        const beat=update.beat===undefined?
          Number(candidate.beat??(candidate.x/48-(data.drawing_origin??data.measure_origin)+data.first_note_beat))+Number(update.position_shift||0):Number(update.beat);
        const x=((data.drawing_origin??data.measure_origin)+beat-data.first_note_beat)*48;
        plannedCandidates.push({update,candidate,node,beat,x});
      }
      const plannedCandidatePositions=new Map(plannedCandidates.map(item=>[item.node,item.x]));
      for(const item of plannedCandidates){
        const previous=candidateIndex[item.node.order-1],following=candidateIndex[item.node.order+1];
        if((previous&&item.x<(plannedCandidatePositions.get(previous)??previous.x))||
           (following&&item.x>(plannedCandidatePositions.get(following)??following.x)))return false;
      }
      return {planned,plannedCandidates,rangePlan,insertions,insertionRows,removedIds};
    }
    const patchFields=['duration_ms','duration_beats','duration_grids','duration_choices',
                       'source_value','insertion_value','color','display_value','duration_value','saved_value'];
    function applyFields(note,update,beat,sourceTime){
      for(const key of patchFields)if(update[key]!==undefined)note[key]=update[key];
      if(update.delta_ms!==undefined)note.delta_ms=update.delta_ms;
      else if(sourceTime!=null&&Number.isFinite(Number(sourceTime)))
        note.delta_ms=msAtBeat(data.events,beat)-Number(sourceTime);
    }
    function applyPositions({planned,plannedCandidates,rangePlan}){
      for(const item of planned){
        const {update,note,oldX,newX,newBeat}=item;
        addErasePatch(oldX,note.value,note.delta_ms);addErasePatch(noteBaseX(note),note.value,note.delta_ms);
        if(newX!==oldX){treeRange(note.position_index,note.position_index,newX-oldX);note.beat=newBeat;}
        note.value=String(update.value).replace(/!$/,'');note.dashed=String(update.value).endsWith('!');
        applyFields(note,update,newBeat,newX===oldX?null:note.source_ms);
        addErasePatch(newX,note.value,note.delta_ms);
        if(note.source_id)locallyChangedNotes.add(note.source_id);
      }
      if(rangePlan){
        const {start,end,shift,first,last}=rangePlan;
        const oldStart=noteX(first),oldEnd=noteX(last),baseStart=noteBaseX(first),baseEnd=noteBaseX(last);
        const half=Math.max(noteHalfWidth(first.value,first.delta_ms),noteHalfWidth(last.value,last.delta_ms))/6;
        addEraseRegion(oldStart-half,oldEnd+half);addEraseRegion(baseStart-half,baseEnd+half);
        treeRange(start,end,shift);
        addEraseRegion(oldStart+shift-half,oldEnd+shift+half);addChangedRange(start,end);
      }
      for(const item of plannedCandidates){
        const {update,candidate,node,beat,x}=item;
        candidate.beat=beat;candidate.x=x;node.x=x;
        applyFields(candidate,update,beat,candidate.time);
      }
    }
    function applyStructure(change,{removedIds,insertions,insertionRows}){
      // 重排业务下标之前，将区间修改转为稳定的来源 ID。
      if(locallyChangedRanges.length){
        for(const note of data.editor_notes)if(locallyChanged(note))locallyChangedNotes.add(note.source_id);
        locallyChangedRanges.length=0;
      }
      for(const sourceId of removedIds){
        const note=editorBySource.get(sourceId),row=note.index,baseX=noteBaseX(note),currentX=noteX(note);
        addErasePatch(baseX,note.value,note.delta_ms);if(currentX!==baseX)addErasePatch(currentX,note.value,note.delta_ms);
        removeEditorIndex(note);
        data.editor_notes.splice(row,1);editorBySource.delete(sourceId);locallyChangedNotes.delete(sourceId);
        const metadata=change.removed_candidate||{},beat=Number(metadata.beat??displayBeat(note));
        const x=((data.drawing_origin??data.measure_origin)+beat-data.first_note_beat)*48;
        const candidate={...note,...metadata,id:sourceId,source_id:sourceId,x,beat,selected:false,
          kind:'candidate',type:'hidden',category:'隐藏音符',dashed:metadata.dashed??!!note.dashed,time:note.source_ms};
        candidate.display_source_value=metadata.display_source_value===true;
        if(candidate.display_source_value)candidate.display_value=metadata.display_value??note.source_value??'';
        else delete candidate.display_value;
        candidate.color=metadata.color||note.color;
        delete candidate.position_index;delete candidate.position_x_base;delete candidate.display_x;data.candidates.push(candidate);
        candidateById.set(sourceId,candidate);addCandidateIndex(candidate);
      }
      for(const inserted of insertions){
        const candidate=candidateById.get(inserted.source_id),candidateRow=insertionRows.get(inserted.source_id),beat=Number(inserted.beat);
        removeCandidateIndex(candidate);
        data.candidates.splice(candidateRow,1);
        for(const [id,row] of insertionRows)if(row>candidateRow)insertionRows.set(id,row-1);
        candidateById.delete(inserted.source_id);
        const x=((data.drawing_origin??data.measure_origin)+beat-data.first_note_beat)*48;
        const note={...candidate,...inserted,id:inserted.source_id,source_id:inserted.source_id,
          beat,x,display_x:x,display_y:12,position_x_base:x,value:String(inserted.value).replace(/!$/,''),
          dashed:String(inserted.value).endsWith('!'),selected:true,grace:null,kind:'rhythm'};
        addErasePatch(x,note.value,note.delta_ms);
        data.editor_notes.splice(Math.max(0,Math.min(data.editor_notes.length,Number(inserted.index))),0,note);
        addEditorIndex(note);
        locallyChangedNotes.add(note.source_id);
      }
      indexVisibleNotes(true,true);
    }
    function updateLocal(change){
      const plan=planLocalUpdate(change);
      if(!plan)return false;
      applyPositions(plan);
      const structural=plan.removedIds.length||plan.insertions.length;
      if(structural)applyStructure(change,plan);
      if(change.audio_updates){data.notes=change.audio_updates;if(realtime)realtime.setNotes(data.notes);}
      if(structural)data.values_pending=true;
      data.revision=change.revision;
      redraw();if(structural)loadValues();return true;
    }
    async function commit(note,changes){
      if(busy||destroyed)return;busy=true;for(const input of panel.querySelectorAll('input,select,button'))input.disabled=true;
      const sourceId=note.source_id||note.id;
      const isCandidate=note.kind==='candidate';
      const currentNote=isCandidate?data.candidates.find(item=>item.id===sourceId):
        sourceId?data.editor_notes.find(item=>item.source_id===sourceId):data.editor_notes[note.index];
      if(!currentNote){busy=false;for(const input of panel.querySelectorAll('input,select,button'))input.disabled=false;status.textContent='音符已改变，请重新选择';return;}
      note=currentNote;
      const activating=changes.selected===true,collapsed=panel.hidden;
      const locator={source_id:note.source_id||note.id,index:note.index};let refreshError=null,saved=false;status.textContent='保存中…';
      try{
        const payload={...changes,revision:data.revision};
        if(Object.hasOwn(changes,'move')||Object.hasOwn(changes,'value'))payload.display_beat=displayBeat(note);
        const fresh=isCandidate?await options.noteState({...payload,id:sourceId,
          display_value:currentNote.display_source_value?(currentNote.source_value||currentNote.display_value||''):undefined}):
          await options.rhythmIndex({...payload,index:note.index,source_id:note.source_id,
            display_value:currentNote.display_source_value?(currentNote.source_value||currentNote.display_value||''):undefined});
        saved=true;
        if(fresh.refresh_error)refreshError=String(fresh.refresh_error);
        else if(fresh.local_update){
          let applied=false;
          try{applied=updateLocal(fresh.local_update);}catch{}
          if(!applied){
            if(options.refreshAfterEdit){try{if(!await update(await options.refreshAfterEdit()))refreshError='预览已变化，未采用旧更新';}catch(error){refreshError=error.message||String(error);}}
            else refreshError='本地更新未能应用';
          }
        }else{try{if(!await update(fresh))refreshError='预览已变化，未采用旧更新';}catch(error){refreshError=error.message||String(error);}}
        if(destroyed)return;
        if(!refreshError){
          const replacement=activating&&isCandidate?activatedNote(locator.source_id,note.time):
            locator.source_id?editorBySource.get(locator.source_id):data.editor_notes[locator.index];
          if(changes.selected!==false&&replacement?.selected)restoreEditor({...replacement,kind:'rhythm'},activating?false:collapsed);
          else clearEditor();
          redraw();
        }
        status.textContent=refreshError?`已保存，画面恢复失败：${refreshError}`:activating&&!editor?'已启用，未能定位音符':'已保存';
      }catch(error){status.textContent=saved?`已保存，画面恢复失败：${error.message||String(error)}`:'保存失败：'+(error.message||String(error));if(!saved&&editor)openEditor(editor);}
      finally{busy=false;if(!destroyed){for(const input of panel.querySelectorAll('input,select,button'))input.disabled=!editor;if(values.options.length<=1)values.disabled=true;moveBack.disabled=moveForward.disabled=!editor?.selected;}}
    }
    canvas.onclick=event=>{if(busy)return;const note=at(event);if(!note)return;status.textContent='';openEditor(note);redraw();if(!note.selected)commit(note,{selected:true,solid:!note.dashed});};
    canvas.onpointermove=event=>{const n=at(event),value=n&&(n.display_value===undefined?n.value:n.display_value);canvas.style.cursor=busy?'wait':n?'pointer':'';canvas.title=n?`${n.category||'音符'} · ${value||'-'} · ${n.selected?'点击编辑':'点击启用'}`:'';};
    visible.onchange=()=>editor&&commit(editor,{selected:visible.checked});solid.onchange=()=>editor&&commit(editor,{solid:solid.checked});
    values.onchange=()=>{if(editor&&values.value)commit(editor,{value:values.value});};manual.onchange=()=>{if(editor&&manual.value.trim())commit(editor,{value:manual.value.trim()});};
    const moveNote=direction=>{if(editor?.selected)commit(editor,{move:direction,move_value:moveValue.value.trim()||'96',move_count:moveCount.value.trim()||'1'});};
    moveBack.onclick=()=>moveNote(-1);moveForward.onclick=()=>moveNote(1);
    play.onclick=()=>playing||preparing?pause():resume();show.onchange=redraw;
    seek.oninput=()=>{const target=Number(seek.value);if(preparing)pause();position=target;if(hasAudio())audio.currentTime=position;started=performance.now();cancelAnimationFrame(frame);if(playing&&source.value==='realtime')realtime.start(position,rate,data.notes);draw();};
    speed.onchange=()=>{position=current();started=performance.now();rate=Number(speed.value);audio.playbackRate=rate;if(realtime)realtime.setRate(rate);redraw();};
    source.onchange=setSource;
    audio.onloadedmetadata=()=>{if(hasAudio()&&Number.isFinite(audio.duration)){duration=audio.duration;seek.max=duration;redraw();}};
    audio.onended=()=>{if(hasAudio())pause();};audio.onerror=()=>{if(hasAudio())status.textContent='音频加载失败，请切换音频来源';};setSource();draw();
    if(rhythm.tiles||base.tiles){const beat=beatAt(data.events,0)-data.first_note_beat,drawingOrigin=data.drawing_origin??data.measure_origin,offset=scrollOffset((drawingOrigin-1.139+beat)*48);await Promise.all([waitWindow(base,offset,offset+windowWidth),waitWindow(rhythm,offset,offset+windowWidth)]);draw();}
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
    return {update,loadValues,getData(){return data;},displayBeat,getDisplayBeat:displayBeat,
      toggle(){if(!destroyed)playing||preparing?pause():resume();},destroy(){sizeObserver.disconnect();destroyed=true;playVersion++;updateVersion++;playing=false;preparing=false;if(realtime)realtime.destroy();mediaOutput.destroy();cancelAnimationFrame(frame);audio.pause();audio.removeAttribute('src');audio.load();releaseSvgSource(rhythm);releaseSvgSource(base);canvas.remove();controls.remove();editing.remove();panel.remove();hint.remove();shell.remove();}};
  }
  function svg(data,parent){
    const urls=[],shell=element('div',null,parent);shell.className='svg-viewer';const tools=element('div',null,shell);tools.className='svg-tools';element('label','缩放',tools);const zoom=element('input',null,tools);zoom.type='range';zoom.min=1;zoom.max=6;zoom.step=.25;zoom.value=3;zoom.setAttribute('aria-label','SVG 缩放');const value=element('span','3倍',tools),viewport=element('div',null,shell);viewport.className='svg-viewport';let image,observer=null;
    if(Array.isArray(data.tiles)&&data.tiles.length){
      const strip=element('div',null,viewport);strip.style.display='flex';strip.style.width='max-content';const tileUrls=new Map();
      const scale=()=>Number(zoom.value);
      observer=new IntersectionObserver(items=>{for(const item of items){const img=item.target,index=Number(img.dataset.tileIndex);if(item.isIntersecting){if(tileUrls.has(index))continue;const tile=data.tiles[index],url=URL.createObjectURL(new Blob([tile.svg],{type:'image/svg+xml'}));tileUrls.set(index,url);urls.push(url);img.src=url;}else if(tileUrls.has(index)){const url=tileUrls.get(index);tileUrls.delete(index);const at=urls.indexOf(url);if(at>=0)urls.splice(at,1);URL.revokeObjectURL(url);img.removeAttribute('src');}}}, {root:viewport,rootMargin:'256px'});
      data.tiles.forEach((tile,index)=>{const img=element('img',null,strip);img.alt=`节奏图分块 ${index+1}`;img.dataset.tileIndex=index;img.style.width=tile.width*scale()+'px';img.style.height=48*scale()+'px';observer.observe(img);});
      image={resize(){for(const child of strip.children){const tile=data.tiles[Number(child.dataset.tileIndex)];child.style.width=tile.width*scale()+'px';child.style.height=48*scale()+'px';}}};
    }else{
      image=element('img',null,viewport);image.alt='节奏图 SVG';const url=URL.createObjectURL(new Blob([data.svg??data.rhythm],{type:'image/svg+xml'}));urls.push(url);image.src=url;image.style.height='144px';
    }
    zoom.oninput=()=>{image.resize?image.resize():image.style.height=48*Number(zoom.value)+'px';value.textContent=zoom.value+'倍';};
    return {destroy(){observer?.disconnect();for(const u of urls)URL.revokeObjectURL(u);shell.remove();}};
  }
  return {create,svg,beatAt};
})();
