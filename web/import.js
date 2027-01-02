'use strict';
window.ChartImport=(()=>{
  const dialog=$('import-dialog'),source=$('import-source'),file=$('import-file');
  const song=$('import-song'),difficulty=$('import-difficulty'),submit=$('import-submit');
  const search=$('import-search'),status=$('import-status');
  let results=[],busy=false,onImported;

  function update(){
    const phi=source.value==='phi',mai=source.value==='maimai';
    $('import-maimai-hint').hidden=!mai;
    $('import-arc-hint').hidden=mai;
    file.accept=mai?'.adx,.zip,application/zip':'.arc,.zip,application/zip';
    $('import-arc').hidden=phi;$('import-phi').hidden=!phi;
    submit.textContent=phi?'下载并导入':'导入压缩包';
    submit.disabled=busy||(phi?!results[song.selectedIndex]||!difficulty.value:!file.files.length);
    for(const control of dialog.querySelectorAll('input, select, button:not(#import-submit)'))control.disabled=busy;
  }
  function updateDifficulty(){
    const selected=results[song.selectedIndex],levels=Object.entries(selected?.levels||{});
    difficulty.replaceChildren();
    for(const [name,level] of levels)difficulty.add(new Option(name+' · '+level,name));
    if(levels.length>1)difficulty.add(new Option('全部可用难度','all'),0);
    if(difficulty.options.length)difficulty.selectedIndex=0;
    update();
  }
  function report(text,error=false){status.textContent=text;status.classList.toggle('error',error);}

  async function upload(archive){
    const send=async()=>{
      const response=await fetch('/api/import/'+source.value,{method:'POST',headers:{
        'Content-Type':'application/octet-stream','X-Workbench-Token':WorkbenchUI.token
      },body:archive});
      return {ok:response.ok,data:await response.json()};
    };
    let result=await send();
    if(result.data.code==='stale-token'){
      WorkbenchUI.token=(await api('/api/state?summary=1')).token;result=await send();
    }
    if(!result.ok)throw new Error(result.data.error||'压缩包导入失败');
    return result.data;
  }

  source.onchange=()=>{file.value='';report('');update();};
  file.onchange=()=>{report('');update();};
  song.onchange=updateDifficulty;
  search.onsubmit=async event=>{
    event.preventDefault();if(busy)return;
    const query=$('import-query').value.trim();if(!query)return;
    busy=true;results=[];song.replaceChildren();updateDifficulty();report('正在搜索 Phigros 曲库…');
    try{
      results=await api('/api/import/phi?'+new URLSearchParams({q:query}));
      song.replaceChildren(...results.map((item,index)=>new Option(
        (item.artist?item.title+' · '+item.artist:item.title)+' · '+Object.keys(item.levels).join(' / '),String(index))));
      if(results.length)song.selectedIndex=0;
      report(results.length?'选择曲目和难度。':'没有找到可导入的 IN 或 AT 谱面。');
    }catch(error){report(error.message,true);}
    finally{busy=false;updateDifficulty();}
  };
  submit.onclick=async()=>{
    if(busy||submit.disabled)return;
    busy=true;update();
    const phi=source.value==='phi',selected=results[song.selectedIndex];
    report(phi?'正在下载音频和谱面…':'正在读取和导入压缩包…');
    try{
      const result=phi?await api('/api/import/phi',{id:selected.id,
        difficulties:difficulty.value==='all'?Object.keys(selected.levels):[difficulty.value]}):await upload(file.files[0]);
      file.value='';
      const names=result.imported.slice(0,4).map(item=>item.folder).join('、');
      const summary='已导入 '+result.imported.length+' 首：'+names+(result.imported.length>4?' 等':'');
      report(summary);
      try{await onImported?.();}catch{report(summary+'。刷新页面后可在谱面库查看。');}
    }catch(error){report(error.message,true);}
    finally{busy=false;update();}
  };
  $('import-close').onclick=()=>dialog.close();
  dialog.addEventListener('cancel',event=>{if(busy)event.preventDefault();});
  return {open(refresh){onImported=refresh;report('');update();if(!dialog.open)dialog.showModal();}};
})();
