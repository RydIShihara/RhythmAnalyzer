'use strict';
window.CoverPanel=(()=>{
  let current=null;
  async function open({api,selection,onSaved,onSideChange,onTitleChange,onClose}){
    if(current)return;
    const data=await api('/api/cover?'+new URLSearchParams(selection));
    const dialog=document.createElement('dialog');dialog.className='cover-dialog';document.body.append(dialog);
    let busy=false,saveTimer=0,pendingSave=Promise.resolve(),generation=0,closed=false;
    function el(tag,text,host=dialog){return WorkbenchUI.element(tag,text,host);}
    const heading=el('div',null);heading.className='section-title';
    el('h2','生成封面 · '+selection.folder,heading);const close=el('button','关闭',heading);
    const fields=el('div',null);fields.className='fields';
    function field(text,type,value){const label=el('label',text,fields),input=el('input',null,label);input.type=type;input.value=value;return input;}
    const title=field('曲名','text',data.options.title);title.maxLength=180;
    const sideLabel=el('label','侧',fields),side=el('select',null,sideLabel);
    for(const [value,text] of [['light','光侧'],['dark','暗侧'],['colorless','消色侧']])side.add(new Option(text,value));side.value=data.options.side;sideLabel.hidden=data.source!=='arcaea';
    const backgroundLabel=el('label','背景',fields),background=el('select',null,backgroundLabel);
    backgroundLabel.hidden=data.source!=='arcaea';
    function setBackgrounds(names,selected){background.replaceChildren();for(const name of names)background.add(new Option(name==='@local'?'使用当前文件夹背景':name,name));background.value=names.includes(selected)?selected:(names[0]||'');}
    setBackgrounds(data.backgrounds,data.options.background);
    const sourceLabel=el('label','节奏视频',fields),source=el('select',null,sourceLabel);
    for(const item of data.videos)source.add(new Option('output_'+item.chart+'.mp4',item.chart));source.value=data.options.video_chart;
    const media=el('div',null);media.className='cover-sources';
    const jacketBox=el('div',null,media),jacketLabel=el('span',null,jacketBox),jacket=el('img',null,jacketBox);
    jacket.alt='当前谱面曲绘';
    function showJacket(){jacketLabel.textContent='曲绘 · '+(data.jacket||'未导入');jacket.hidden=!data.jacket_url;if(data.jacket_url)jacket.src=data.jacket_url;}
    showJacket();
    const bgBox=el('div',null,media);bgBox.hidden=data.source!=='arcaea';el('span','背景',bgBox);const bgImage=el('img',null,bgBox);bgImage.alt='选中的封面背景';
    function showBackground(refresh=false){bgImage.hidden=!background.value;if(background.value)bgImage.src='/cover-background?'+new URLSearchParams({...selection,name:background.value,...(refresh?{v:Date.now()}:{})});}
    showBackground();
    const wiki=el('details',null);wiki.className='cover-wiki';wiki.hidden=data.source!=='arcaea';
    wiki.open=!wiki.hidden;
    el('summary','导入曲绘和背景',wiki);
    const wikiActions=el('div',null,wiki);wikiActions.className='button-row';
    const wikiLink=el('a','在 Arcaea Wiki 搜索',wikiActions);
    wikiLink.target='_blank';wikiLink.rel='noopener noreferrer';
    function updateWikiLink(){wikiLink.href='https://wiki.arcaea.cn/index.php?'+new URLSearchParams({search:title.value.trim()||selection.folder,go:'Go'});}
    updateWikiLink();
    const kindLabel=el('label','导入用途',wiki),wikiKind=el('select',null,kindLabel);
    wikiKind.add(new Option('曲绘','jacket'));wikiKind.add(new Option('背景','background'));
    wikiKind.value=data.jacket?'background':'jacket';
    const wikiPaste=el('button','从剪贴板导入图片',wiki);
    const wikiStatus=el('p','',wiki);wikiStatus.setAttribute('role','status');
    const difficultyBox=el('fieldset',null);difficultyBox.className='cover-difficulties';
    el('legend',data.source==='arcaea'?'FTR 可与一个高难度组合，BYD / INS / ETR 互斥':'选择封面难度（最多两个）',difficultyBox);
    const difficulties=[];
    for(const [id,number] of Object.entries(data.difficulty_choices)){
      const row=el('div',null,difficultyBox),label=el('label',null,row),check=el('input',null,label);check.type='checkbox';
      label.append(document.createTextNode(id.toUpperCase()+' ('+number+')'));
      const level=el('input',null,row);level.type='text';level.placeholder='等级（可留空）';level.maxLength=5;level.setAttribute('aria-label',id.toUpperCase()+' 等级');
      const saved=data.options.difficulties.find(item=>item.id===id);check.checked=!!saved;level.value=saved?.level??data.level_defaults?.[id]??'';level.disabled=!check.checked;
      difficulties.push({id,check,level});
      check.onchange=()=>{
        if(data.source==='maimai'&&check.checked&&difficulties.filter(d=>d.check.checked).length>2){
          check.checked=false;toast('封面最多显示两个难度');return;
        }
        if(data.source==='arcaea'&&check.checked&&id!=='ftr')for(const other of difficulties)if(other.id!=='ftr'&&other.id!==id){other.check.checked=false;other.level.disabled=true;}
        level.disabled=!check.checked;scheduleSave();
      };
      level.oninput=scheduleSave;
    }
    const clipBox=el('section',null);clipBox.className='cover-clip';el('h3','选择封面中的节奏条画面',clipBox);
    const video=el('video',null,clipBox);video.preload='auto';video.playsInline=true;video.setAttribute('aria-label','节奏视频截取预览');
    const {controls,play,seek,speed,updateTime}=WorkbenchUI.playbackBar(clipBox,0,true);
    const clipControls=el('div',null,clipBox);clipControls.className='cover-clip-controls';
    function clipField(text,value){return WorkbenchUI.numberField(clipControls,text,value);}
    const seconds=clipField('截取：第几秒',data.options.strip_seconds),frame=clipField('该秒内第几帧',data.options.strip_frame),rate=el('span','',clipControls);
    const choose=el('button','选中当前画面',clipControls);
    const actual=el('p','',clipBox);actual.className='hint';
    const actions=el('div',null);actions.className='button-row';
    const upload=el('button','导入共享背景',actions),file=el('input',null,actions);file.type='file';file.accept='image/png,image/jpeg,image/webp';file.hidden=true;upload.onclick=()=>file.click();
    upload.hidden=data.source!=='arcaea';
    const saveLabel=el('p','设置自动保存到本曲目 config.txt。');saveLabel.setAttribute('role','status');
    const preview=el('button','预览两套封面',actions),generate=el('button','生成并保存两套封面',actions);generate.className='primary';
    const status=el('p','');status.setAttribute('role','status');
    el('p','输出到本曲目文件夹：cover_4_3.png（1440×1080）和 cover_16_9.png（1920×1080）。4:3 按 PPT 中央区域裁剪。').className='hint';
    const results=el('div',null);results.className='cover-results';
    function info(){return data.videos.find(item=>item.chart===Number(source.value));}
    function fps(){return 60;}
    function currentFrame(){
      const last=Math.max(0,Math.ceil((info()?.duration||0)*fps()-1e-4)-1);
      return Math.min(last,Math.floor(video.currentTime*fps()+1e-4));
    }
    function selectedIndex(){return Number(seconds.value)*fps()+Number(frame.value);}
    function payload(){return {...selection,source:data.source,title:title.value,side:side.value,background:background.value,video_chart:Number(source.value)||selection.chart,
      strip_seconds:Number(seconds.value),strip_frame:Number(frame.value),
      difficulties:difficulties.filter(item=>item.check.checked).map(item=>({id:item.id,level:item.level.value}))};}
    async function persist(){
      clearTimeout(saveTimer);const values=payload(),revision=++generation;
      const request=pendingSave.catch(()=>{}).then(()=>api('/api/cover-settings',values));pendingSave=request;
      try{await request;if(revision===generation&&!closed){saveLabel.textContent='已保存到本曲目 config.txt';onTitleChange?.(values.title.trim());}onSideChange?.(values.side);}
      catch(error){if(!closed)saveLabel.textContent='设置保存失败：'+error.message;throw error;}
    }
    function scheduleSave(){clearTimeout(saveTimer);saveLabel.textContent='正在保存设置…';saveTimer=setTimeout(()=>persist().catch(()=>{}),450);}
    function setIndex(index,save=true){
      const item=info();
      if(!item)return;
      index=Math.max(0,Math.min(Math.max(0,Math.ceil(item.duration*fps()-1e-4)-1),Math.round(index)));
      const pair=WorkbenchUI.frameParts(index);seconds.value=pair.seconds;frame.value=pair.frame;
      video.pause();
      video.currentTime=Math.min(WorkbenchUI.frameSampleTime(index),(index/fps()+item.duration)/2);
      if(save)scheduleSave();
    }
    function loadVideo(){const item=info();controls.hidden=video.hidden=!item;rate.textContent=fps()+' fps';frame.max=fps()-1;
      if(item){seek.max=item.duration;updateTime(0,item.duration);video.src=item.url;video.load();}setBusy(false);}
    video.onloadedmetadata=()=>{video.playbackRate=Number(speed.value);setIndex(selectedIndex(),false);};
    video.ontimeupdate=()=>{
      updateTime(video.currentTime,info()?.duration||0);
      const count=currentFrame();
      actual.textContent='当前画面：'+Math.floor(count/fps())+' 秒 '+count%fps()+' 帧';
    };
    video.onplay=()=>{play.textContent='暂停';};
    video.addEventListener('pause',()=>{play.textContent='播放';});
    video.onemptied=()=>{play.textContent='播放';};
    play.onclick=()=>current?.toggle();
    speed.onchange=()=>{video.playbackRate=Number(speed.value);};
    seek.oninput=()=>{if(info())setIndex(Number(seek.value)*fps());};
    video.onpause=()=>{
      if(!video.paused||video.seeking||busy||video.readyState<1)return;
      const count=currentFrame();
      seconds.value=Math.floor(count/fps());frame.value=count%fps();scheduleSave();
    };
    for(const input of [seconds,frame])input.onchange=()=>{if(!Number.isInteger(Number(input.value))||Number(input.value)<0){status.textContent='秒和帧请填写非负整数';return;}setIndex(selectedIndex());};
    controls.step=delta=>{
      if(!busy&&info())setIndex((video.paused?selectedIndex():currentFrame())+delta);
    };
    choose.onclick=()=>setIndex(currentFrame());
    source.onchange=()=>{seconds.value=0;frame.value=0;loadVideo();scheduleSave();};
    background.onchange=()=>{showBackground();setBusy(false);scheduleSave();};title.oninput=()=>{updateWikiLink();scheduleSave();};side.onchange=scheduleSave;
    function setBusy(value){busy=value;close.disabled=upload.disabled=value;for(const input of [title,side,background,source,seconds,frame,difficultyBox,choose,wikiKind,wikiPaste,...controls.children])input.disabled=value;
      preview.disabled=generate.disabled=value||!data.jacket||!data.ready||(data.source==='arcaea'&&!background.value);}
    function readImage(file){
      if(file.size>16*1024*1024)throw new Error('图片不能超过 16 MiB');
      return new Promise((resolve,reject)=>{
        const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);
        reader.onerror=()=>reject(new Error('无法读取图片'));reader.readAsDataURL(file);
      });
    }
    async function importClipboardImage(getImage){
      if(busy)return;
      const kind=wikiKind.value;
      setBusy(true);wikiStatus.textContent='正在导入图片…';
      try{
        const file=await getImage();
        const result=await api('/api/cover-image',{...selection,kind,data:await readImage(file)});
        if(kind==='jacket'){data.jacket=result.name;data.jacket_url=result.url+'&v='+Date.now();showJacket();wikiKind.value='background';}
        else{setBackgrounds(result.backgrounds,result.name);showBackground(true);await persist();}
        wikiStatus.textContent=kind==='jacket'?'曲绘已保存到当前文件夹。':'背景已保存到当前文件夹并选中。';
        if(!data.ready)status.textContent='请先生成滚动节奏视频。';else if(data.jacket)status.textContent='';
      }catch(error){wikiStatus.textContent=error.message;}
      finally{setBusy(false);wikiPaste.focus({preventScroll:true});}
    }
    wikiPaste.onclick=()=>importClipboardImage(async()=>{
      let items;
      try{items=await navigator.clipboard.read();}
      catch{throw new Error('浏览器未允许读取剪贴板，请在封面面板按 Ctrl+V 粘贴图片。');}
      for(const item of items){
        const type=item.types.find(value=>value.startsWith('image/'));
        if(type)return await item.getType(type);
      }
      throw new Error('剪贴板里没有图片，请在 Wiki 右键复制图片。');
    });
    dialog.addEventListener('paste',event=>{
      if(wiki.hidden)return;
      const file=Array.from(event.clipboardData.files).find(item=>item.type.startsWith('image/'));
      if(file){event.preventDefault();importClipboardImage(()=>file);}
    });
    function showFiles(files,saved){results.replaceChildren();for(const item of files){const figure=el('figure',null,results),image=el('img',null,figure);image.src=item.url+(saved?'&v='+Date.now():'');image.alt=item.name;el('figcaption',item.name,figure);if(saved){const link=el('a','下载',figure);link.href=item.url;link.download=item.name;}}}
    async function render(save){video.pause();setBusy(true);status.textContent=save?'正在生成两套封面…':'正在绘制预览…';
      try{await persist();const result=await api(save?'/api/cover-render':'/api/cover-preview',payload());showFiles(result.files,save);status.textContent=save?'两套封面已保存。':'预览已更新。';if(save)await onSaved();}
      catch(error){status.textContent=error.message;}finally{setBusy(false);}}
    preview.onclick=()=>render(false);generate.onclick=()=>render(true);
    file.onchange=async()=>{const selected=file.files[0];if(!selected)return;if(selected.size>16*1024*1024){status.textContent='背景文件不能超过 16 MB';file.value='';return;}
      setBusy(true);status.textContent='正在导入背景…';
      try{const encoded=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=()=>reject(new Error('无法读取背景文件'));reader.readAsDataURL(selected);});
        const result=await api('/api/cover-background',{name:selected.name,data:encoded});setBackgrounds([...(background.querySelector('option[value="@local"]')?['@local']:[]),...result.backgrounds],result.name);showBackground();await persist();status.textContent='背景已保存到 assets/background。';
      }catch(error){status.textContent=error.message;}finally{file.value='';setBusy(false);}};
    async function finish(){if(busy)return;try{await persist();dialog.close();}catch(error){status.textContent=error.message;}}
    close.onclick=finish;dialog.oncancel=event=>{event.preventDefault();finish();};
    dialog.onclose=()=>{closed=true;clearTimeout(saveTimer);video.onpause=video.onseeked=null;video.pause();video.removeAttribute('src');video.load();current=null;dialog.remove();onClose?.();};
    current={toggle(){if(!busy&&info())video.paused?video.play().catch(error=>{status.textContent=error.message;}):video.pause();}};
    if(!data.jacket)status.textContent=data.source==='arcaea'?'请先导入曲绘。':'请先将 base.jpg 或 base.png 放到当前谱面文件夹。';else if(!data.ready)status.textContent='请先生成滚动节奏视频。';
    showFiles(data.files,true);loadVideo();dialog.showModal();
  }
  return {open,isOpen:()=>!!current,toggle:()=>current?.toggle()};
})();
