'use strict';
// Only loaded by Node. Both the browser and this worker draw through the same scripts.
const fs=require('node:fs');
const {once}=require('node:events');
const {createCanvas,Image,GlobalFonts}=require('@napi-rs/canvas');
const payload=JSON.parse(fs.readFileSync(0,'utf8'));
const {data,fps,preroll}=payload;
const start=Number(process.argv[2]??0),frames=Number(process.argv[3]??payload.frames);

global.window=global;
global.document={
  createElement(){return Object.assign(createCanvas(1,1),{style:{setProperty(){}}});},
  body:{append(){}}
};
global.Image=Image;
if(data.material){
  require('./topview.js');
}else{
  for(const [name,alias] of [['Exo-VariableFont_wght.ttf','Rhythm Exo'],
      ['Exo-Italic-VariableFont_wght.ttf','Rhythm Exo Italic'],['Edwin-BdIta.otf','Rhythm Edwin'],
      ['noto-sans-extracondensed.ttf','Video BPM']]){
    if(!GlobalFonts.registerFromPath('assets/fonts/'+name,alias))throw Error('无法加载字体 '+name);
  }
  require('./note-edit.js');
  require('./strip.js');
}

async function main(){
  let canvas,draw;
  if(data.material){
    const view=await TopviewPreview.create(data,document.body,true);
    canvas=view.canvas;
    draw=view.sync;
  }else{
    canvas=createCanvas(data.options.width,data.options.height);
    const strip=RhythmStrip.create(canvas,canvas.getContext('2d'),{
      palette:()=>JSON.parse(fs.readFileSync('assets/note-glyphs.json','utf8')),
      frame:name=>fs.readFileSync('assets/frame/'+name)
    });
    const scene=await strip.prepareScene(data);
    const index=data.editor_notes.slice().sort((a,b)=>RhythmStrip.noteX(a)-RhythmStrip.noteX(b));
    draw=(seconds,frame)=>strip.drawFrame(scene,index,seconds,frame);
  }
  for(let i=0;i<frames;i++){
    const frame=start+i;
    draw(frame/fps-preroll,frame);
    if(!process.stdout.write(canvas.data()))await once(process.stdout,'drain');
    // Native RGBA buffers can outgrow the JS heap before V8 triggers collection.
    if((i+1)%60===0){
      global.gc();
      await new Promise(setImmediate);
    }
    if((i+1)%15===0||i+1===frames)console.error('frame '+(i+1));
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
