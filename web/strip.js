'use strict';
window.RhythmStrip=(()=>{
  let palette,borderAssets;
  function upperBound(items,value,column){
    let low=0,high=items.length;
    while(low<high){
      const mid=(low+high)>>>1,item=items[mid];
      if((column===undefined?item:item[column])<=value)low=mid+1;else high=mid;
    }
    return low;
  }
  function msAtBeat(events,beat){
    if(!events?.length)return null;
    const [time,bpm,speed,start]=events[Math.max(0,upperBound(events,beat,3)-1)];
    return time+(beat-start)*60000/(bpm*speed);
  }
  function beatAt(events,time,i=Math.max(0,upperBound(events,time,0)-1)){
    if(!events.length)return 0;
    const [start,bpm,speed,beat]=events[i];
    return beat+(time-start)*bpm*speed/60000;
  }
  function noteX(note){return note.display_x??note.x;}
  const ease=[0,.05,.153,.295,.445,.576,.683,.767,.834,.885,.925,.954,.976,.99,.998,1];
  async function loadBorders(source){
    const load=async name=>{
      const image=new Image();
      image.src=source?source.frame(name):'/frame/'+name;
      await image.decode();
      return image;
    };
    const borders=await Promise.all(Array.from({length:30},(_,i)=>load('frame_'+String(i).padStart(2,'0')+'.png')));
    const actual=await load('actual_bpm.png');
    await document.fonts?.load('65px "Video BPM"');
    return {borders,actual};
  }
  function create(canvas,context,source){
    const bg=document.createElement('canvas');
    bg.width=323;bg.height=192;
    const b=bg.getContext('2d'),gradient=b.createLinearGradient(245,0,322,0);
    gradient.addColorStop(0,'black');gradient.addColorStop(1,'transparent');
    function decodeGlyphs(definitions){
      return Promise.all(Object.entries(definitions).map(async ([key,{png,ax,ay,w,h}])=>{
        const image=new Image();
        await new Promise((resolve,reject)=>{
          image.onload=resolve;image.onerror=()=>reject(new Error('音符小图解码失败'));image.src=png;
        });
        return [key,{image,ax,ay,w,h}];
      }));
    }
    function prepareBackground(background){
      if(!background)return null;
      const lines=(Array.isArray(background.lines)?background.lines:[]).flatMap(line=>{
        const x=line?.x??line?.world_x;
        if(!Number.isFinite(Number(x)))return [];
        const color=line?.color||'#fff',width=Number(line?.width??1);
        const segments=Array.isArray(line?.segments)&&line.segments.length?
          line.segments:Number.isFinite(Number(line?.y0??line?.top))?[[line?.y0??line?.top,line?.y1??line?.bottom??32]]:[[0,32]];
        return segments.map(pair=>({x:Number(x),y0:Number(pair?.[0]??0),y1:Number(pair?.[1]??32),color,width}));
      });
      lines.sort((a,b)=>a.x-b.x);
      const dots=background.dots?{
        period:Number(background.dots.period)||12,y:Number(background.dots.y??12),
        radius:Number(background.dots.radius??background.dots.r??0.4),start:Number(background.dots.start??0),
        color:background.dots.color||'#fff',
        leftExtension:Number.isFinite(Number(background.dots.left_extension))?Number(background.dots.left_extension):null,
        excludeList:(Array.isArray(background.dots.exclude)?background.dots.exclude:[]).map(Number).filter(Number.isFinite).sort((a,b)=>a-b),
        excludeBeats:new Set((Array.isArray(background.dots.exclude)?background.dots.exclude:[]).map(Number).filter(Number.isFinite)),
        excludeIndices:new Set((Array.isArray(background.dots.exclude_indices)?background.dots.exclude_indices:[]).map(Number).filter(Number.isFinite))
      }:null;
      return {lines,xs:lines.map(line=>line.x),dots,
        x0:Number(background.x0),x1:Number(background.x1),
        black:{y0:Number(background.black?.y0??0),y1:Number(background.black?.y1??24)},
        white:{y0:Number(background.white?.y0??24),y1:Number(background.white?.y1??32)},
        bottomLine:background.bottom_line?{y:Number(background.bottom_line.y??32.4),
          width:Number(background.bottom_line.width??0.4),color:background.bottom_line.color||'#000'}:null};
    }
    function measureLabel(value,size,weight){
      context.save();context.font=`${weight} ${size*6}px "Rhythm Exo"`;
      const width=context.measureText(value).width/6;context.restore();return width;
    }
    async function prepareScene(next,accept=()=>true){
      borderAssets??=loadBorders(source).catch(error=>{borderAssets=null;throw error;});
      const strip=next.strip;
      const url=strip.palette_url;
      if(palette?.url!==url){
        const pending=(source?Promise.resolve(source.palette()):fetch(url).then(response=>{
          if(!response.ok)throw new Error('音符图形资源加载失败');
          return response.json();
        })).then(decodeGlyphs).then(entries=>new Map(entries));
        palette={url,pending};
        pending.catch(()=>{if(palette?.pending===pending)palette=null;});
      }
      const [glyphs,frames]=await Promise.all([palette.pending,borderAssets,window.RhythmNoteEdit.ready()]);
      if(!accept())return null;
      const partsByRow=[];
      window.RhythmNoteEdit.layout(next,{partsByRow,measureLabel});
      const widths=new Map();
      let maxLeft=0,maxRight=0;
      for(const parts of partsByRow)for(const part of parts||[]){
        const dx=(Number(part?.dx)||0)*6;
        if(part?.key?.startsWith('text|')){
          let measure=widths.get(part.key);
          if(!measure){
            context.save();context.font=window.RhythmNoteEdit.textFont(part.key);context.textAlign='center';context.textBaseline='alphabetic';
            measure=context.measureText?.(part.key.split('|')[1]||'')||{width:0};context.restore();
            widths.set(part.key,measure);
          }
          const left=Number(measure.actualBoundingBoxLeft)||measure.width/2,right=Number(measure.actualBoundingBoxRight)||measure.width/2;
          maxLeft=Math.max(maxLeft,left-dx);maxRight=Math.max(maxRight,right+dx);continue;
        }
        const glyph=glyphs.get(part?.key);
        const w=glyph?(Number(glyph.w)||glyph.image.naturalWidth||0):0;
        const ax=glyph?(Number(glyph.ax)||0):0;
        if(ax-dx>maxLeft)maxLeft=ax-dx;
        if(w-ax+dx>maxRight)maxRight=w-ax+dx;
      }
      let last=-1;
      const changes=next.events.map((event,i)=>i&&event[1]!==next.events[i-1][1]?(last=i):last);
      return {background:prepareBackground(strip.background),partsByRow,glyphs,data:next,frames,changes,
        measureLabel,
        leftExtent:Math.max(maxLeft,288),rightExtent:Math.max(maxRight,288)};
    }
    function drawBackground(background,offset,windowUnits){
      const blackY0=Number(background?.black?.y0??0)*6,blackY1=Number(background?.black?.y1??24)*6;
      context.fillStyle='#000';context.fillRect(0,blackY0,canvas.width,blackY1-blackY0);
      const dots=background?.dots;
      if(dots){
        const x0=Number(background?.x0),x1=Number(background?.x1);
        const lo=Math.max(Number.isFinite(x0)?x0:-Infinity,offset);
        const hi=Math.min(Number.isFinite(x1)?x1:Infinity,offset+windowUnits);
        const first=Math.ceil((lo-dots.start)/dots.period),last=Math.floor((hi-dots.start)/dots.period);
        context.fillStyle=dots.color;context.beginPath();
        for(let k=first;k<=last;k++){
          const world=dots.start+k*dots.period;
          if(dots.excludeIndices.has(k))continue;
          if(dots.leftExtension!==null){
            // 排除项为小节拍位：x/48-left_extension 精确相等（与旧 SVG 同相位）。
            if(dots.excludeBeats.has(world/48-dots.leftExtension))continue;
          }else{
            let lowEx=0,highEx=dots.excludeList.length;
            while(lowEx<highEx){const middle=(lowEx+highEx)>>>1;if(dots.excludeList[middle]<world-1e-4)lowEx=middle+1;else highEx=middle;}
            if(lowEx<dots.excludeList.length&&Math.abs(dots.excludeList[lowEx]-world)<1e-4)continue;
          }
          const sx=(world-offset)*6;
          context.moveTo(sx+dots.radius*6,dots.y*6);
          context.arc(sx,dots.y*6,dots.radius*6,0,Math.PI*2);
        }
        context.fill();
      }
      const lines=background?.lines,xs=background?.xs;
      if(lines&&lines.length){
        const left=offset-2,right=offset+windowUnits+2;
        let low=0,high=lines.length;
        while(low<high){const middle=(low+high)>>>1;if(xs[middle]<left)low=middle+1;else high=middle;}
        let runColor=null,runWidth=0,runOpen=false;
        const flushRun=()=>{if(runOpen){context.stroke();runOpen=false;}};
        for(let i=low;i<lines.length&&xs[i]<=right;i++){
          const line=lines[i];
          if(line.color!==runColor||line.width!==runWidth){
            flushRun();runColor=line.color;runWidth=line.width;
            context.strokeStyle=runColor;context.lineWidth=Math.max(.1,runWidth)*6;context.beginPath();runOpen=true;
          }
          const sx=(line.x-offset)*6;
          context.moveTo(sx,line.y0*6);context.lineTo(sx,line.y1*6);
        }
        flushRun();
      }
      const whiteY0=Number(background?.white?.y0??24)*6,whiteY1=Number(background?.white?.y1??32)*6;
      context.fillStyle='#fff';context.fillRect(0,whiteY0,canvas.width,whiteY1-whiteY0);
      const bottom=background?.bottomLine;
      if(bottom){
        context.strokeStyle=bottom.color;context.lineWidth=Math.max(.1,bottom.width)*6;
        context.beginPath();const by=bottom.y*6;context.moveTo(0,by);context.lineTo(canvas.width,by);context.stroke();
      }
    }
    function bpmText(value){return String(Number((Math.round(value*10+1e-7)/10).toFixed(1)));}
    function bpmWidth(value,integerSize,fractionSize){
      const text=bpmText(value),point=text.indexOf('.');
      context.font=`${integerSize}px "Video BPM"`;
      if(point<0)return context.measureText(text).width;
      const whole=context.measureText(text.slice(0,point)).width;
      context.font=`${fractionSize}px "Video BPM"`;
      return whole+context.measureText(text.slice(point)).width;
    }
    function drawBpm(value,x,baseline,integerSize,fractionSize){
      const text=bpmText(value),point=text.indexOf('.');
      if(point<0){context.font=`${integerSize}px "Video BPM"`;context.textAlign='center';context.fillText(text,x,baseline);return;}
      const whole=text.slice(0,point),fraction=text.slice(point);
      context.font=`${integerSize}px "Video BPM"`;const wholeWidth=context.measureText(whole).width;
      context.font=`${fractionSize}px "Video BPM"`;const fractionWidth=context.measureText(fraction).width;
      let left=x-(wholeWidth+fractionWidth)/2;
      context.textAlign='left';context.font=`${integerSize}px "Video BPM"`;context.fillText(whole,left,baseline);
      left+=wholeWidth;context.font=`${fractionSize}px "Video BPM"`;context.fillText(fraction,left,baseline);
    }
    function drawActualBpm(value,x,baseline){
      const label='Actual BPM: ',text=bpmText(value),point=text.indexOf('.');
      if(point<0){context.font='28px "Video BPM"';context.textAlign='center';context.fillText(label+text,x,baseline);return;}
      const whole=text.slice(0,point),fraction=text.slice(point);
      context.font='28px "Video BPM"';const labelWidth=context.measureText(label).width,wholeWidth=context.measureText(whole).width;
      context.font='20px "Video BPM"';const fractionWidth=context.measureText(fraction).width;
      let left=x-(labelWidth+wholeWidth+fractionWidth)/2;context.textAlign='left';context.font='28px "Video BPM"';
      context.fillText(label,left,baseline);left+=labelWidth;context.fillText(whole,left,baseline);
      left+=wholeWidth;context.font='20px "Video BPM"';context.fillText(fraction,left,baseline);
    }
    function visibleRange(index,offset,left=200,right=canvas.width+35){
      let low=0,high=index.length;
      while(low<high){
        const middle=(low+high)>>>1;
        if((noteX(index[middle])-offset)*6<left)low=middle+1;else high=middle;
      }
      let end=low;
      while(end<index.length&&(noteX(index[end])-offset)*6<=right)end++;
      return [low,end];
    }
    const flickColor='#F9556A',multiColor='#FFE000';
    function ringFlags(note,mask){
      const override=note.display_override;
      let flags=note.ring;
      if(override?.ring!=null)flags=(flags&~3)|override.ring;
      if(override?.sweep!=null)flags=override.sweep?flags|16:flags&~16;
      return flags&mask;
    }
    function boldRing(ctx,key,glyph,flags){
      // Match the source paths and dash origins in tools/build_note_glyphs.py.
      const [kind,,dashed,variant]=key.split('|');
      const diamond=kind==='diamond',reference=kind==='grace'||(!diamond&&variant==='grace');
      const scale=kind==='grace'||(diamond&&variant==='grace') ? .75 : 1;
      ctx.translate(glyph.ax,glyph.ay);
      ctx.lineWidth=3*scale*1.5;
      const colors=[];
      if(flags&4)colors.push('#FF7827');
      if(flags&16)colors.push('#46E28D');
      if(flags&2)colors.push(flickColor);
      if(flags&1)colors.push(multiColor);
      if(colors.length>1){
        const split=ctx.createLinearGradient(0,-34.5*scale,0,34.5*scale);
        colors.forEach((color,i)=>{
          split.addColorStop(i/colors.length,color);
          split.addColorStop((i+1)/colors.length,color);
        });
        ctx.strokeStyle=split;
      }else ctx.strokeStyle=colors[0]||'white';
      if(dashed==='1')ctx.setLineDash(diamond?[6*scale,6*scale]:reference?[6,6]:[6.024,6.018]);
      ctx.beginPath();
      if(diamond){
        const r=27.6*Math.SQRT2*scale;
        ctx.moveTo(0,-r);ctx.lineTo(r,0);ctx.lineTo(0,r);ctx.lineTo(-r,0);ctx.closePath();
      }else{
        const start=reference?Math.PI/2:0;
        ctx.arc(0,0,34.5*scale,start,start+(reference?-2:2)*Math.PI,reference);
      }
      ctx.stroke();
      if(flags&8){
        // A second, dashed cyan ring leaves the solid/dashed rhythm notation intact.
        ctx.scale(.79,.79);
        ctx.strokeStyle='#79F5FF';ctx.lineWidth=3.4*scale;ctx.setLineDash([7*scale,5*scale]);
        ctx.beginPath();
        if(diamond){
          const r=27.6*Math.SQRT2*scale;
          ctx.moveTo(0,-r);ctx.lineTo(r,0);ctx.lineTo(0,r);ctx.lineTo(-r,0);ctx.closePath();
        }else ctx.arc(0,0,34.5*scale,0,Math.PI*2);
        ctx.stroke();
      }
    }
    function ringImage(glyphs,key,glyph,flags){
      glyph.rings??=[];
      if(glyph.rings[flags])return glyph.rings[flags];
      const canvas=document.createElement('canvas');
      canvas.width=glyph.w;canvas.height=glyph.h;
      const ctx=canvas.getContext('2d',{willReadFrequently:true});
      if(!flags||flags>=4){
        ctx.drawImage(glyph.image,0,0);
        boldRing(ctx,key,glyph,flags);
        return glyph.rings[flags]=canvas;
      }
      // The red variant has no blue in its fill. Its blue channel isolates
      // the white outline, including antialiasing and gaps in dashed rings.
      const template=glyphs.get(key.replace(/\|[^|]+\|/,'|red|'));
      ctx.drawImage(template.image,0,0);
      const mask=ctx.getImageData(0,0,glyph.w,glyph.h).data;
      ctx.clearRect(0,0,glyph.w,glyph.h);
      ctx.drawImage(glyph.image,0,0);
      const pixels=ctx.getImageData(0,0,glyph.w,glyph.h),rgba=pixels.data;
      const tint=color=>[1,3,5].map(i=>1-parseInt(color.slice(i,i+2),16)/255);
      const redTint=tint(flickColor),yellowTint=tint(multiColor);
      for(let i=0;i<rgba.length;i+=4){
        const white=mask[i+2];
        if(!white)continue;
        const red=flags===2||(flags===3&&i<4*glyph.w*Math.floor(glyph.h/2));
        const ink=red?redTint:yellowTint;
        for(let channel=0;channel<3;channel++)rgba[i+channel]-=white*ink[channel];
      }
      ctx.putImageData(pixels,0,0);
      boldRing(ctx,key,glyph,flags);
      return glyph.rings[flags]=canvas;
    }
    function drawNotes(scene,editorIndex,[low,end],offset){
      for(let layer=0;layer<3;layer++){
        for(let i=low;i<end;i++){
          const note=editorIndex[i];
          if(!note.selected)continue;
          const parts=scene.partsByRow[note.index];
          if(!parts)continue;
          const x=(noteX(note)-offset)*6;
          for(const part of parts){
            if(part.layer!==layer)continue;
            const glyph=scene.glyphs.get(part.key);
            if(glyph){
              const mask=scene.data.ring_mask;
              const flags=ringFlags(note,mask);
              const image=part===parts[0]&&mask?ringImage(scene.glyphs,part.key,glyph,flags):glyph.image;
              context.drawImage(image,x+part.dx*6-glyph.ax,part.y*6-glyph.ay);
            }
            else window.RhythmNoteEdit.paint(context,part,x);
          }
        }
      }
    }
    function drawFrame(scene,index,seconds,frame=Math.round(seconds*60),overlay){
      const {data,frames,changes}=scene,{events}=data,ms=seconds*1000;
      const event=Math.max(0,upperBound(events,ms,0)-1),change=changes[event];
      const beat=beatAt(events,ms,event)-data.first_note_beat;
      const offset=Math.round((data.drawing_origin-1.139+beat)*288)/6;
      const number=Math.max(0,upperBound(data.measures,data.measure_origin+beat+1e-6)-data.measure_base+1);
      drawBackground(scene.background,offset,canvas.width/6);
      const range=visibleRange(index,offset,-scene.rightExtent,canvas.width+scene.leftExtent);
      b.globalCompositeOperation='copy';b.drawImage(canvas,0,0);
      b.globalCompositeOperation='destination-in';b.fillStyle=gradient;b.fillRect(0,0,bg.width,bg.height);
      drawNotes(scene,index,range,offset);
      if(overlay)overlay(range,offset);
      context.drawImage(bg,0,0);
      // Keep both caps at native scale when the preview viewport changes width.
      const border=frames.borders[frame%frames.borders.length];
      context.drawImage(border,0,0,384,192,0,0,384,192);
      context.drawImage(border,1824,0,96,192,canvas.width-96,0,96,192);
      const [,bpm,speed]=events[event],tempo=bpm*speed;
      if(tempo!==bpm)context.drawImage(frames.actual,0,0);
      context.save();context.fillStyle='white';context.textBaseline='alphabetic';context.textAlign='left';
      context.font='500 28px "Rhythm Exo"';context.fillText(data.signatures[event],10,31);
      context.textAlign='right';if(number>0)context.fillText(String(number),198,31);
      context.textAlign='center';context.font='28px "Video BPM"';
      if(tempo!==bpm)drawActualBpm(bpm,106,175);
      let scale=1;
      const tick=change<0?0:Math.floor((ms-events[change][0])*60/1000)+1;
      if(tick>0&&tick<=30){
        const up=events[change][1]>events[change-1][1],p=tick<=15?0:ease[tick-15];
        scale=1+.1*(tick<=15?ease[tick]:1-p);
        context.fillStyle=up?`rgb(255,${255*p},${255*p})`:`rgb(${255*p},${128+127*p},255)`;
      }
      const fit=Math.min(1,116/(bpmWidth(tempo,65,46)*scale));
      context.translate(106,101);context.scale(scale*fit,scale*fit);
      drawBpm(tempo,0,22,65,46);context.restore();
      return {beat,measure:number};
    }
    return {prepareScene,visibleRange,drawFrame};
  }
  return {create,msAtBeat,noteX};
})();
