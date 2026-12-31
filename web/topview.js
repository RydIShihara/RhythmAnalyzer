'use strict';
window.TopviewPreview={async create(data,parent,offline=false){
  const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d',{willReadFrequently:offline});
  canvas.className='topview-canvas';canvas.width=data.options.width;canvas.height=data.options.height;
  canvas.style.setProperty('--track-ratio',canvas.width/canvas.height);
  parent.append(canvas);
  const ground=document.createElement('canvas'),groundCtx=ground.getContext('2d');
  let position=0,destroyed=false,textures={},arcImages=new Map(),arcHeads=new Map(),arcConnectors=new Map(),arcPixels={},arcBytes=0,prefetchAfter=0,prefetchRunning=false,opaqueTrack=null,redrawFrame=0;
  let visibleArcKeys=new Set();
  const ARC_CACHE_BUDGET=128*1024*1024,colorCache=new Map();
  const current=()=>position;
  let request=0;
  const message=text=>toast(text,true);
  function makeIntervalTree(items){
    if(!items.length)return null;
    const endpoints=items.flatMap(item=>[item.minScroll,item.maxScroll]).sort((a,b)=>a-b),center=endpoints[endpoints.length>>1];
    const left=[],right=[],cross=[];
    for(const item of items){if(item.maxScroll<center)left.push(item);else if(item.minScroll>center)right.push(item);else cross.push(item);}
    return {center,byMin:[...cross].sort((a,b)=>a.minScroll-b.minScroll),
      byMax:[...cross].sort((a,b)=>b.maxScroll-a.maxScroll),left:makeIntervalTree(left),right:makeIntervalTree(right)};
  }
  function queryIntervalTree(node,low,high,result){
    if(!node)return;
    if(high<node.center){for(const event of node.byMin){if(event.minScroll>high)break;result.push(event);}queryIntervalTree(node.left,low,high,result);}
    else if(low>node.center){for(const event of node.byMax){if(event.maxScroll<low)break;result.push(event);}queryIntervalTree(node.right,low,high,result);}
    else{result.push(...node.byMin);queryIntervalTree(node.left,low,high,result);queryIntervalTree(node.right,low,high,result);}
  }
  const eventsByGroup=data.groups.map(()=>[]);
  for(const event of data.events){
    const points=event.scroll_points||[];
    let minScroll=0,maxScroll=0;
    if(points.length){minScroll=maxScroll=points[0][1];for(let index=1;index<points.length;index++){minScroll=Math.min(minScroll,points[index][1]);maxScroll=Math.max(maxScroll,points[index][1]);}}
    event.minScroll=minScroll;event.maxScroll=maxScroll;event.hasScrollPoints=points.length>0;
    eventsByGroup[event.group].push(event);
  }
  const eventTrees=eventsByGroup.map(makeIntervalTree);
  await Promise.all(Object.entries(data.material.urls).map(async([key,url])=>{const texture=new Image();texture.src=url;await texture.decode();textures[key]=texture;}));
  const highlighted=(event,now)=>event.highlight_start<=now&&now<event.highlight_end;
  function trackTexture(){
    if(opaqueTrack)return opaqueTrack;
    const source=textures.track,border=data.material.layout.track_border_pixels;
    const surface=document.createElement('canvas');surface.width=source.width;surface.height=source.height;
    const c=surface.getContext('2d',{willReadFrequently:true});c.drawImage(source,0,0);
    const pixels=c.getImageData(0,0,surface.width,surface.height);
    for(let y=0;y<surface.height;y++)for(let x=border.left;x<surface.width-border.right;x++)pixels.data[(y*surface.width+x)*4+3]=255;
    c.putImageData(pixels,0,0);return opaqueTrack=surface;
  }
  function scrollPosition(group,time){
    const table=group.scroll;if(!table.length)return 0;let lo=0,hi=table.length;
    while(lo<hi){const mid=(lo+hi)>>1;if(table[mid][0]<=time)lo=mid+1;else hi=mid;}
    const [start,rate,position]=table[Math.max(0,lo-1)];return position+(time-start)*rate;
  }
  const beatlinePositions=(data.beatlines||[]).map((time,index)=>[scrollPosition(data.groups[0],Math.trunc(time)),index]).sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
  function inView(event,now,ahead=0,origin){
    const group=data.groups[event.group];if(!event.hasScrollPoints||event.end<=now||Math.abs(group.depth)<1e-8)return false;
    origin=origin??scrollPosition(group,now);
    const first=(event.minScroll-origin)*group.depth,last=(event.maxScroll-origin)*group.depth;
    return Math.min(first,last)<=data.window_ms*1.1+ahead&&Math.max(first,last)>=-data.window_ms*.1;
  }
  function visibleEvents(now,ahead=0){
    const result=[],origins=data.groups.map(group=>scrollPosition(group,now));
    for(let index=0;index<data.groups.length;index++){
      const group=data.groups[index],origin=origins[index],depth=group.depth;
      if(Math.abs(depth)<1e-8)continue;
      const distanceLow=-data.window_ms*.1,distanceHigh=data.window_ms*1.1+ahead;
      const a=origin+distanceLow/depth,b=origin+distanceHigh/depth,low=Math.min(a,b),high=Math.max(a,b),found=[];
      queryIntervalTree(eventTrees[index],low,high,found);
      for(const event of found)if(inView(event,now,ahead,origin))result.push(event);
    }
    return {events:result,origins};
  }
  function arcHeight(event,time){
    const point=meshPoint(event,time);if(point)return point[2];
    const t=event.end===event.time?.5:Math.max(0,Math.min(1,(time-event.time)/(event.end-event.time))),shape=event.curve;
    const kind=shape.length>2&&shape.endsWith('si')?'i':shape.length>2&&shape.endsWith('so')?'o':shape==='b'?'b':'s';
    return event.y+(event.y2-event.y)*ease(t,kind);
  }
  function meshPoint(event,time){
    const points=event.mesh_points;if(!points?.length)return null;
    if(event.end===event.time)return [time,(event.x+event.x2)/2,(event.y+event.y2)/2,points[0][3],0];
    if(points.length===1)return points[0];
    let lo=0,hi=points.length;while(lo<hi){const mid=(lo+hi)>>1;if(points[mid][0]<=time)lo=mid+1;else hi=mid;}
    const index=Math.max(0,Math.min(points.length-2,lo-1)),a=points[index],b=points[index+1],t=Math.max(0,Math.min(1,(time-a[0])/(b[0]-a[0])));
    return [time,...[1,2,3].map(channel=>a[channel]+(b[channel]-a[channel])*t),t];
  }
  function meshTimes(event,start,end){
    if(event.mesh_times){
      const values=event.mesh_times;let lo=0,hi=values.length;
      while(lo<hi){const mid=(lo+hi)>>1;if(values[mid]<=start)lo=mid+1;else hi=mid;}
      const first=lo;lo=0;hi=values.length;
      while(lo<hi){const mid=(lo+hi)>>1;if(values[mid]<end)lo=mid+1;else hi=mid;}
      const last=lo,result=[start];for(let index=first;index<last;index++)result.push(values[index]);result.push(end);return result;
    }
    const count=Math.max(1,Math.min(4096,Math.ceil((end-start)/8)));
    return Array.from({length:count+1},(_,index)=>start+(end-start)*index/count);
  }
  function localRenderOrder(now,hidden,visible){
    const commands=[],span=data.window_ms,origins=visible.origins;
    for(const event of visible.events){
      if(hidden.has(event.group))continue;
      const kind=event.kind,group=data.groups[event.group],origin=origins[event.group];
      if(['arc','trace'].includes(kind)&&event.end>event.time){
        const points=event.render_scroll_points||event.scroll_points;
        for(let i=1;i<points.length;i++){
          let start=Math.max(now,points[i-1][0]),end=points[i][0];if(start>=end)continue;
          const da=((meshPoint(event,start)?.[3]??scrollPosition(group,start))-origin)*group.depth,db=(points[i][1]-origin)*group.depth;
          if(da===db){if(da< -span*.1||da>span*1.1)continue;}
          else{
            const a=(-span*.1-da)/(db-da),b=(span*1.1-da)/(db-da),lo=Math.max(0,Math.min(a,b)),hi=Math.min(1,Math.max(a,b));
            if(lo>=hi)continue;const duration=end-start;end=start+duration*hi;start+=duration*lo;
          }
          commands.push({event,start,end,ground:1,height:arcHeight(event,(start+end)/2),tap:0});
        }
      }else commands.push({event,start:event.time,end:event.end,ground:['tap','hold'].includes(kind)?0:1,height:['tap','hold'].includes(kind)?0:event.y??0,tap:Number(kind==='arctap')});
    }
    commands.sort((a,b)=>a.ground-b.ground||a.height-b.height||a.tap-b.tap||a.event.id-b.event.id);
    return {commands,origins};
  }
  function renderOrder(now,g,visible){
    const ordered=localRenderOrder(now,g.hidden,visible),commands=ordered.commands,segments=[],taps=new Map();
    const origins=ordered.origins;
    for(const command of commands)if(['arc','trace'].includes(command.event.kind))command.start=Math.max(now,command.start);
    const project=(event,time)=>{
      const group=data.groups[event.group],point=['arc','trace'].includes(event.kind)?meshPoint(event,time):null;
      const distance=((point?point[3]:scrollPosition(group,time))-origins[event.group])/data.window_ms*g.bottom;
      let x=event.x;
      if(point)x=point[1];
      else if(['arc','trace'].includes(event.kind)){
        const t=event.end===event.time?.5:Math.max(0,Math.min(1,(time-event.time)/(event.end-event.time))),shape=event.curve;
        x=event.x+(event.x2-event.x)*ease(t,shape.startsWith('si')?'i':shape.startsWith('so')?'o':shape);
      }
      return [g.left+x*g.tw-group.shear*distance,g.bottom-group.depth*distance];
    };
    const height=(event,time)=>['arc','trace'].includes(event.kind)?arcHeight(event,time):event.y??0;
    for(const command of commands){
      const {event,start,end}=command;
      if(event.kind==='arctap')taps.set(event.id,event);
      if(!['arc','trace'].includes(event.kind))continue;
      const times=meshTimes(event,start,end);
      for(let i=1;i<times.length;i++){
        const a=times[i-1],b=times[i];
        const pa=project(event,a),pb=project(event,b);
        if(Math.max(pa[1],pb[1])< -32||Math.min(pa[1],pb[1])>g.bottom+32||Math.max(pa[0],pb[0])< -64||Math.min(pa[0],pb[0])>canvas.width+64)continue;
        segments.push({event,start:a,end:b,a:pa,b:pb});
      }
    }
    const crossings=[],seen=new Set(),buckets=new Map(),checked=new Set();
    function record(a,b,ta,tb){
      const key=`${a.id}:${b.id}:${ta.toFixed(3)}:${tb.toFixed(3)}`;
      if(!seen.has(key)){seen.add(key);crossings.push({a,b,ta,tb,ha:height(a,ta),hb:height(b,tb)});}
    }
    for(let index=0;index<segments.length;index++){
      const {event,start,end,a,b}=segments[index];
      const horizontal=Math.abs(b[1]-a[1])<1e-9;
      for(let gx=Math.floor(Math.min(a[0],b[0])/32);gx<=Math.floor(Math.max(a[0],b[0])/32);gx++)for(let gy=Math.floor(Math.min(a[1],b[1])/32);gy<=Math.floor(Math.max(a[1],b[1])/32);gy++){
        const key=`${gx}:${gy}`,bucket=buckets.get(key)||[[],[]];
        for(const other of horizontal?bucket[1]:[...bucket[0],...bucket[1]]){
          const pair=`${other}:${index}`;if(checked.has(pair))continue;checked.add(pair);
          const prior=segments[other],c=prior.a,d=prior.b;if(prior.event.id===event.id)continue;
          const rx=b[0]-a[0],ry=b[1]-a[1],sx=d[0]-c[0],sy=d[1]-c[1],denominator=rx*sy-ry*sx;
          const qx=c[0]-a[0],qy=c[1]-a[1];
          if(Math.abs(denominator)<1e-10){
            const rr=rx*rx+ry*ry,ss=sx*sx+sy*sy;
            if(rr>1e-12&&ss>1e-12&&Math.abs(qx*ry-qy*rx)<1e-7){
              const u0=(qx*rx+qy*ry)/rr,u1=((d[0]-a[0])*rx+(d[1]-a[1])*ry)/rr,lo=Math.max(0,Math.min(u0,u1)),hi=Math.min(1,Math.max(u0,u1));
              if(lo<hi){const u=(lo+hi)/2,v=((a[0]+rx*u-c[0])*sx+(a[1]+ry*u-c[1])*sy)/ss;record(event,prior.event,start+(end-start)*u,prior.start+(prior.end-prior.start)*v);}
            }
            continue;
          }
          const u=(qx*sy-qy*sx)/denominator,v=(qx*ry-qy*rx)/denominator;
          if(u>=-1e-9&&u<=1+1e-9&&v>=-1e-9&&v<=1+1e-9)record(event,prior.event,start+(end-start)*u,prior.start+(prior.end-prior.start)*v);
        }
        bucket[horizontal?0:1].push(index);buckets.set(key,bucket);
      }
    }
    for(const tap of taps.values()){
      const [px,py]=project(tap,tap.time);
      const radius=g.tw*(.13125*(tap.scale??1)+.9/17),candidates=new Set();
      for(let gx=Math.floor((px-radius)/32);gx<=Math.floor((px+radius)/32);gx++)for(let gy=Math.floor((py-1)/32);gy<=Math.floor((py+1)/32);gy++){
        const bucket=buckets.get(`${gx}:${gy}`);if(bucket)for(const index of [...bucket[0],...bucket[1]])candidates.add(index);
      }
      for(const index of [...candidates].sort((a,b)=>a-b)){
        const {event,start,end,a,b}=segments[index];
        let u;if(Math.abs(b[1]-a[1])<1e-9){if(Math.abs(py-a[1])>1)continue;u=b[0]===a[0]?0:Math.max(0,Math.min(1,(px-a[0])/(b[0]-a[0])));}
        else u=(py-a[1])/(b[1]-a[1]);
        const radius=g.tw*(.13125*(tap.scale??1)+(event.kind==='trace'?.15:.9)/17);
        if(u>=0&&u<=1&&Math.abs(a[0]+(b[0]-a[0])*u-px)<=radius)record(event,tap,start+(end-start)*u,tap.time);
      }
    }
    const times=new Map(),cuts=new Map();
    for(const {a,b,ta,tb} of crossings)for(const [event,time] of [[a,ta],[b,tb]]){if(!times.has(event.id))times.set(event.id,new Set());times.get(event.id).add(time);}
    for(const [id,set] of times){const values=[...set].sort((a,b)=>a-b),middle=[];for(let i=1;i<values.length;i++)if(values[i]-values[i-1]>.001)middle.push((values[i]+values[i-1])/2);cuts.set(id,middle);}
    const nodes=[],byId=new Map();
    for(const command of commands){
      const points=[command.start,...(cuts.get(command.event.id)||[]).filter(time=>time>command.start&&time<command.end),...(command.end===command.start?[]:[command.end])];
      for(let i=0;i<Math.max(1,points.length-1);i++){
        if(!byId.has(command.event.id))byId.set(command.event.id,[]);byId.get(command.event.id).push(nodes.length);
        nodes.push({...command,start:points[i],end:points[i+1]??points[i]});
      }
    }
    const edges=nodes.map(()=>new Set()),degree=nodes.map(()=>0);
    const nodeAt=(event,time)=>(byId.get(event.id)||[]).find(index=>nodes[index].start-1e-6<=time&&time<=nodes[index].end+1e-6);
    for(const {a,b,ta,tb,ha,hb} of crossings){
      let ia=nodeAt(a,ta),ib=nodeAt(b,tb);if(ia===undefined||ib===undefined)continue;
      if(Math.abs(ha-hb)<.01-1e-12){if(a.kind==='arctap'||(b.kind!=='arctap'&&a.id>b.id))[ia,ib]=[ib,ia];}
      else if(ha>hb)[ia,ib]=[ib,ia];
      if(!edges[ia].has(ib)){edges[ia].add(ib);degree[ib]++;}
    }
    const ready=[],remaining=new Set(nodes.map((_,index)=>index)),result=[];
    function insert(index){let lo=0,hi=ready.length;while(lo<hi){const mid=(lo+hi)>>1;if(ready[mid]<index)lo=mid+1;else hi=mid;}ready.splice(lo,0,index);}
    degree.forEach((count,index)=>{if(!count)insert(index);});
    while(remaining.size){
      if(!ready.length)insert(Math.min(...remaining));const index=ready.shift();if(!remaining.delete(index))continue;result.push(nodes[index]);
      for(const other of edges[index]){degree[other]--;if(!degree[other])insert(other);}
    }
    return {commands:result,origins};
  }
  function texturePixels(role){
    if(arcPixels[role])return arcPixels[role];
    const texture=textures[role],surface=document.createElement('canvas');surface.width=texture.width;surface.height=texture.height;
    const c=surface.getContext('2d',{willReadFrequently:true});c.drawImage(texture,0,0);
    return arcPixels[role]=c.getImageData(0,0,surface.width,surface.height);
  }
  function rgb(color){
    if(colorCache.has(color))return colorCache.get(color);
    const surface=document.createElement('canvas');surface.width=surface.height=1;const c=surface.getContext('2d',{willReadFrequently:true});
    c.fillStyle=color;c.fillRect(0,0,1,1);const result=c.getImageData(0,0,1,1).data;colorCache.set(color,result);return result;
  }
  function arcConnector(event,active){
    const key=`${event.id}:${Number(active)}`;if(arcConnectors.has(key))return arcConnectors.get(key);
    const image=document.createElement('canvas');image.width=256;image.height=32;
    const c=image.getContext('2d'),pixels=c.createImageData(256,32),src=texturePixels(active?'arc_highlight':'arc'),colors=data.material.arc_colors[event.color>=0&&event.color<=2?event.color:3],low=rgb(colors[0]),high=rgb(colors[1]);
    for(let row=0;row<32;row++)for(let col=0;col<256;col++){
      let t=(col+.5)/256;if(event.x2<event.x)t=1-t;
      const height=Math.min(1,Math.abs(event.y+(event.y2-event.y)*t));
      const tx=Math.floor(Math.abs(2*(row+.5)/32-1)*(src.width-1)),ty=Math.floor((1-t)*(src.height-1)),from=(ty*src.width+tx)*4,to=(row*256+col)*4;
      for(let channel=0;channel<3;channel++)pixels.data[to+channel]=Math.round(src.data[from+channel]*(low[channel]+(high[channel]-low[channel])*height)/255);
      pixels.data[to+3]=Math.round(src.data[from+3]*(data.material.arc_opacity?.arc??.9));
    }
    c.putImageData(pixels,0,0);arcConnectors.set(key,image);return image;
  }
  function arcHead(event,active){
    const key=`${event.id}:${Number(active)}`;
    if(arcHeads.has(key))return arcHeads.get(key);
    // Arcade-plus BuildHead: project its ArcBody UV triangles onto the ground plane.
    const image=document.createElement('canvas');image.width=82;image.height=41;
    const c=image.getContext('2d'),pixels=c.createImageData(image.width,image.height),src=texturePixels(active?'arc_highlight':'arc');
    const colors=data.material.arc_colors[event.color>=0&&event.color<=2?event.color:3],low=rgb(colors[0]),high=rgb(colors[1]);
    const height=Math.min(1,Math.abs(event.y)),opacity=data.material.arc_opacity?.arc??.9;
    const tint=[0,1,2].map(channel=>(low[channel]+(high[channel]-low[channel])*height)/255);
    for(let row=0;row<image.height;row++)for(let col=0;col<image.width;col++){
      const f=(row+.5)/image.height,q=2*(col+.5)/image.width-1;
      if(f+Math.abs(q)>1)continue;
      const u=Math.min(1,f+Math.abs(q)),v=q>=0?f:u;
      const from=(Math.floor((1-v)*(src.height-1))*src.width+Math.floor(u*(src.width-1)))*4,to=(row*image.width+col)*4;
      for(let channel=0;channel<3;channel++)pixels.data[to+channel]=Math.round(src.data[from+channel]*tint[channel]);
      pixels.data[to+3]=Math.round(src.data[from+3]*opacity);
    }
    c.putImageData(pixels,0,0);
    if(arcHeads.size>=64)arcHeads.delete(arcHeads.keys().next().value);
    arcHeads.set(key,image);return image;
  }
  function ease(t,kind){return kind==='i'?Math.sin(t*Math.PI/2):kind==='o'?1-Math.cos(t*Math.PI/2):kind==='b'?3*t*t-2*t*t*t:t;}
  function arcBounds(event){
    if(event.render_bounds)return event.render_bounds;
    const half=event.kind==='trace'?.15/17:.9/17;return [Math.min(event.x,event.x2)-half,Math.max(event.x,event.x2)+half];
  }
  function* arcRaster(event,active,heightLimit=4096){
    // Same mirrored UVs and AFF easing as materials.bake_arc, without a per-note HTTP request.
    const half=event.kind==='trace'?.15/17:.9/17,[left,right]=arcBounds(event);
    const image=document.createElement('canvas');image.width=Math.max(2,Math.min(2048,Math.ceil((right-left)*768)));
    image.height=Math.max(2,Math.min(heightLimit,Math.ceil((event.end-event.time)*.6)));
    const c=image.getContext('2d'),pixels=c.createImageData(image.width,image.height),src=texturePixels(active?'arc_highlight':'arc');
    const opacity=data.material.arc_opacity?.[event.kind]??(event.kind==='trace'?.45:.9);
    const colors=event.kind==='trace'?[data.material.trace_color,data.material.trace_color]:data.material.arc_colors[event.color>=0&&event.color<=2?event.color:3];
    const low=rgb(colors[0]),high=rgb(colors[1]),shape=event.curve;
    const xe=shape.startsWith('si')?'i':shape.startsWith('so')?'o':shape;
    const ye=shape.length>2&&shape.endsWith('si')?'i':shape.length>2&&shape.endsWith('so')?'o':shape==='b'?'b':'s';
    const step=(right-left)/image.width;
    for(let row=0;row<image.height;row++){
      const t=1-(row+.5)/image.height,point=meshPoint(event,event.time+t*(event.end-event.time)),center=point?point[1]:event.x+(event.x2-event.x)*ease(t,xe);
      const height=Math.min(1,Math.abs(point?point[2]:event.y+(event.y2-event.y)*ease(t,ye))),v=point?.[4]??t,ty=Math.floor((1-Math.max(0,Math.min(1,v)))*(src.height-1));
      const tint=[0,1,2].map(channel=>(low[channel]+(high[channel]-low[channel])*height)/255);
      const first=Math.max(0,Math.ceil((center-half-left)/step-.5)),last=Math.min(image.width-1,Math.floor((center+half-left)/step-.5));
      for(let col=first;col<=last;col++){
        const u=Math.min(1,Math.abs(left+(col+.5)*step-center)/half),from=(ty*src.width+Math.floor(u*(src.width-1)))*4,to=(row*image.width+col)*4;
        for(let channel=0;channel<3;channel++)pixels.data[to+channel]=Math.round(src.data[from+channel]*tint[channel]);
        pixels.data[to+3]=Math.round(src.data[from+3]*opacity);
      }
      if(row%16===15)yield;
    }
    c.putImageData(pixels,0,0);return image;
  }
  function bakeArc(event,active,heightLimit=4096){
    const raster=arcRaster(event,active,heightLimit);let step;
    do{step=raster.next();}while(!step.done);return step.value;
  }
  function idleTask(callback){return window.requestIdleCallback?window.requestIdleCallback(callback,{timeout:200}):setTimeout(callback,16);}
  function trimArcCache(bytes=0){
    for(const [key,entry] of arcImages){
      if(arcBytes+bytes<=ARC_CACHE_BUDGET)break;
      if(visibleArcKeys.has(key))continue;
      arcBytes-=entry.bytes;arcImages.delete(key);
    }
  }
  function arcImage(event,active=false,preload=false){
    const key=`${event.id}:${Number(active)}`;
    if(arcImages.has(key)){const entry=arcImages.get(key);arcImages.delete(key);arcImages.set(key,entry);return entry;}
    // Always show a coarse sprite immediately; refine long arcs in short idle tasks.
    const [left,right]=arcBounds(event),fullWidth=Math.max(2,Math.min(2048,Math.ceil((right-left)*768)));
    const fullHeight=Math.max(2,Math.min(4096,Math.ceil((event.end-event.time)*.6))),bytes=fullWidth*fullHeight*4;
    trimArcCache(bytes);
    if(preload&&arcBytes+bytes>ARC_CACHE_BUDGET)return null;
    // The active working set must never evict itself. The budget limits retained
    // history/prefetch; visible ribbons may temporarily exceed it until they leave.
    const image=bakeArc(event,active,offline?4096:64);
    const entry={image,ready:true,bytes};arcBytes+=bytes;arcImages.set(key,entry);
    if(offline||fullHeight<=64)entry.promise=Promise.resolve(image);
    else{
      const generation=request,raster=arcRaster(event,active);
      entry.promise=new Promise((resolve,reject)=>{
        function refine(){
          if(generation!==request||arcImages.get(key)!==entry){resolve(image);return;}
          try{
            const started=performance.now();
            for(let chunks=0;chunks<4;chunks++){
              const step=raster.next();
              if(step.done){entry.image=step.value;resolve(entry.image);if(generation===request&&arcImages.get(key)===entry&&!offline&&!destroyed&&!redrawFrame)redrawFrame=requestAnimationFrame(()=>{redrawFrame=0;if(!destroyed&&generation===request)draw();});return;}
              if(performance.now()-started>=4)break;
            }
            idleTask(refine);
          }catch(error){resolve(image);message('Arc 细化失败：'+error.message,true);}
        }
        idleTask(refine);
      });
    }
    return entry;
  }
  async function prepareArcWindow(){
    if(!data)return;
    const now=position*1000,images=[],events=visibleEvents(now).events.filter(event=>['arc','trace'].includes(event.kind)&&event.end>event.time);
    visibleArcKeys=new Set(events.map(event=>`${event.id}:${Number(highlighted(event,now))}`));trimArcCache();
    for(const event of events){
      const active=highlighted(event,now);images.push(arcImage(event,active).promise);
      if(event.highlight_start!==undefined){const other=arcImage(event,!active,true);if(other)images.push(other.promise);}
    }
    if((await Promise.all(images)).some(image=>!image))throw new Error('Arc 材质加载失败，请检查 skin 目录');
  }
  function prefetchArcs(now){
    if(prefetchRunning||performance.now()<prefetchAfter)return;
    prefetchAfter=performance.now()+500;
    const generation=request,queue=[];
    for(const event of visibleEvents(now,5000).events){
      if(!['arc','trace'].includes(event.kind)||event.end===event.time)continue;
      for(const active of event.highlight_start===undefined?[false]:[false,true])if(!arcImages.has(`${event.id}:${Number(active)}`))queue.push([event,active]);
      if(queue.length>=48)break;
    }
    if(!queue.length)return;prefetchRunning=true;
    let index=0;
    function next(){
      if(generation!==request)return;
      const [event,active]=queue[index++];
      if(event.end>current()*1000)arcImage(event,active,true);
      if(index<queue.length)idleTask(next);else prefetchRunning=false;
    }
    idleTask(next);
  }
  function sceneState(now){
    const state={camera:0,lanes:0,hidden:new Set()};
    for(const control of data.scenecontrols){if(control.time>now)break;
      if(control.type==='hidegroup'){if(control.group!==0)state.hidden[control.target?'add':'delete'](control.group);}
      else{const p=control.duration?Math.max(0,Math.min(1,(now-control.time)/control.duration)):1;state[control.type==='enwidencamera'?'camera':'lanes']=control.from+(control.target-control.from)*p;}}
    return state;
  }
  function geometry(now){
    const w=canvas.width,h=canvas.height,state=sceneState(now),ratio=state.camera;
    const viewportWidth=data.has_six?w*(.8+.2*ratio):w,viewportLeft=(w-viewportWidth)/2;
    const layout=data.material.layout,border=layout.track_border_pixels,borderRatio=(border.left+border.right)/layout.track_usable_width;
    const fourWidth=(data.has_six?w*.8:w)/(1+borderRatio),sixWidth=w/(1.5+borderRatio),tw=fourWidth+(sixWidth-fourWidth)*ratio,extraWidth=tw/4;
    const borderLeftWidth=tw*border.left/layout.track_usable_width,borderRightWidth=tw*border.right/layout.track_usable_width;
    const left=(w-tw+borderLeftWidth-borderRightWidth)/2,trackLeft=left-extraWidth,trackWidth=tw+extraWidth*2;
    return {ratio,lanes:state.lanes,hidden:state.hidden,viewportWidth,viewportLeft,tw,left,trackLeft,trackWidth,borderLeftWidth,borderRightWidth,top:0,bottom:h*.97};
  }
  let repeatingTrack=null;
  function drawGround(now,g,w,h,root){
    const b=groundCtx,{left,tw,top,bottom}=g,span=data.window_ms;
    if(ground.width!==w||ground.height!==h){ground.width=w;ground.height=h;}
    b.clearRect(0,0,w,h);
    const track=trackTexture(),layout=data.material.layout,border=layout.track_border_pixels;
    const cutLeft=border.left,usable=track.width-border.left-border.right,period=layout.track_repeat_height;
    if(!repeatingTrack||repeatingTrack.track!==track||repeatingTrack.w!==w||repeatingTrack.period!==period){
      const stripe=document.createElement('canvas');stripe.width=w;stripe.height=period;
      const c=stripe.getContext('2d');
      c.drawImage(track,cutLeft,0,usable,track.height,0,0,w,period);
      repeatingTrack={track,w,period,stripe};
    }
    const phase=((root/span*bottom*.85%period)+period)%period;
    // Use one fixed six-lane period. Lane transitions alter only its clip.
    function fill(a,z,opacity){
      if(opacity<=0||z<=a)return;
      b.save();b.globalAlpha=opacity;b.beginPath();b.rect(a,top,z-a,h-top);b.clip();
      for(let y=Math.floor(phase)-period;y<h;y+=period)b.drawImage(repeatingTrack.stripe,0,y);
      b.restore();
    }
    fill(left,left+tw,1);fill(g.trackLeft,left,g.lanes);fill(left+tw,g.trackLeft+g.trackWidth,g.lanes);
    for(let y=Math.floor(phase)-period;y<h;y+=period){
      for(const [a,z,opacity] of [[left,left+tw,1-g.lanes],[g.trackLeft,g.trackLeft+g.trackWidth,g.lanes]]){
        if(opacity<=0)continue;b.globalAlpha=opacity;
        if(cutLeft)b.drawImage(track,0,0,cutLeft,track.height,a-g.borderLeftWidth,y,g.borderLeftWidth,period);
        if(border.right)b.drawImage(track,track.width-border.right,0,border.right,track.height,z,y,g.borderRightWidth,period);
      }
    }
    b.globalAlpha=1;
    const dividerWidth=tw*textures.divider.width/layout.track_usable_width;
    for(let i=1;i<4;i++)b.drawImage(textures.divider,left+i*tw/4-dividerWidth/2,top,dividerWidth,h-top);
    b.globalAlpha=g.lanes;for(const x of [left,left+tw])b.drawImage(textures.divider,x-dividerWidth/2,top,dividerWidth,h-top);b.globalAlpha=1;
    b.save();b.beginPath();b.rect(0,0,w,bottom);b.clip();b.fillStyle='rgba(120,120,120,0.27450980392156865)';
    let lo=0,hi=beatlinePositions.length;while(lo<hi){const mid=(lo+hi)>>1;if(beatlinePositions[mid][0]<root)lo=mid+1;else hi=mid;}
    const first=lo;lo=0;hi=beatlinePositions.length;while(lo<hi){const mid=(lo+hi)>>1;if(beatlinePositions[mid][0]<=root+span)lo=mid+1;else hi=mid;}
    const selected=beatlinePositions.slice(first,lo).sort((a,b)=>a[1]-b[1]);
    for(const [linePosition] of selected){
      const distance=linePosition-root;
      const y=bottom-distance/span*bottom,thickness=(20+distance*26.5/1000)*.01*bottom/(span*.0265),width=tw*(1+g.lanes*.5);
      b.fillRect(left+tw/2-width/2,y-thickness/2,width,thickness);
    }
    b.restore();
    const lineHeight=Math.max(2,tw*.025);b.drawImage(textures.line,left,bottom-lineHeight/2,tw,lineHeight);
    if(g.lanes){b.globalAlpha=g.lanes;b.drawImage(textures.line,g.trackLeft,bottom-lineHeight/2,left-g.trackLeft,lineHeight);b.drawImage(textures.line,left+tw,bottom-lineHeight/2,g.trackLeft+g.trackWidth-left-tw,lineHeight);b.globalAlpha=1;}
  }
  function draw(){
    const w=canvas.width,h=canvas.height;
    if(!data){ctx.clearRect(0,0,w,h);return;}
    const now=current()*1000,span=data.window_ms,g=geometry(now),{left,tw,top,bottom}=g;
    const x=value=>left+value*tw;
    const layout=data.material.layout;
    const visible=visibleEvents(now),root=visible.origins[0]??scrollPosition(data.groups[0],now);
    drawGround(now,g,w,h,root);
    ctx.clearRect(0,0,w,h);ctx.fillStyle=data.background_color;ctx.fillRect(0,0,w,h);ctx.globalAlpha=layout.track_opacity;ctx.drawImage(ground,0,0);ctx.globalAlpha=1;
    ctx.save();ctx.beginPath();ctx.rect(g.lanes>0?0:g.viewportLeft,top,g.lanes>0?w:g.viewportWidth,bottom-top);ctx.clip();
    const ordered=renderOrder(now,g,visible),commands=ordered.commands;
    visibleArcKeys=new Set(commands.filter(({event})=>['arc','trace'].includes(event.kind)).map(({event})=>`${event.id}:${Number(highlighted(event,now))}`));trimArcCache();
    for(const {event,start:drawStart,end:drawEnd} of commands){
      const group=data.groups[event.group];
      const origin=ordered.origins[event.group],y=t=>bottom-((['arc','trace'].includes(event.kind)?meshPoint(event,t)?.[3]??scrollPosition(group,t):scrollPosition(group,t))-origin)/span*(bottom-top);
      ctx.save();ctx.transform(1,0,group.shear,group.depth,-group.shear*bottom,bottom*(1-group.depth));
      ctx.beginPath();ctx.rect(-w*100000,-h*100000,w*200000,h*100000+bottom);ctx.clip();
      function timedDraw(texture,left,width){
        if(event.end===event.time){ctx.drawImage(texture,left,y(event.time)-2,width,4);return;}
        const points=event.render_scroll_points||event.scroll_points;
        for(let i=1;i<points.length;i++){
          const start=Math.max(now,drawStart,points[i-1][0]),end=Math.min(drawEnd,points[i][0]);if(start>=end)continue;
          let top=y(end),bottom=y(start);const reverse=top>bottom;
          if(reverse)[top,bottom]=[bottom,top];if(bottom-top<1){top-=.5;bottom+=.5;}
          const sy=(event.end-end)/(event.end-event.time)*texture.height,sh=(end-start)/(event.end-event.time)*texture.height;
          ctx.save();if(reverse){ctx.translate(0,top+bottom);ctx.scale(1,-1);}
          ctx.drawImage(texture,0,sy,texture.width,sh,left,top,width,bottom-top);ctx.restore();
        }
      }
      const kind=event.kind,cx=x(event.x);
      if(kind==='arc'||kind==='trace'){
        if(kind==='arc'&&event.end===event.time){
          const half=tw*.15/17,cy=y(event.time);let xa=x(event.x),xb=x(event.x2);
          const edge=tw*.9/17;
          ctx.drawImage(arcConnector(event,highlighted(event,now)),Math.min(xa,xb)-edge,cy-half,Math.abs(xb-xa)+edge*2,half*2);
        }else if(event.mesh_segments!==0){
          const sprite=arcImage(event,highlighted(event,now));if(!sprite.ready){ctx.restore();continue;}
          const [lo,hi]=arcBounds(event);
          timedDraw(sprite.image,x(lo),(hi-lo)*tw);
        }
        if(event.render_head&&now<=event.time&&drawStart<=event.time+1e-6&&drawEnd>=event.time){
          const half=tw*.9/17,length=.9*(bottom-top)/(span*.0265);
          ctx.drawImage(arcHead(event,highlighted(event,now)),cx-half,y(event.time),half*2,length);
        }
      }else if(kind==='hold'){
        const half=tw/8*layout.hold_lane_fraction,texture=textures[highlighted(event,now)?'hold_highlight':'hold'];
        let top=y(event.end),bottom=y(Math.max(now,event.time));
        if(top>bottom){[top,bottom]=[bottom,top];ctx.translate(0,top+bottom);ctx.scale(1,-1);}
        if(bottom>top)ctx.drawImage(texture,cx-half,top,half*2,bottom-top);
      }else{
        const texture=textures[kind],half=kind==='arctap'?tw*.13125*(event.scale??1):tw/8*layout.tap_lane_fraction,cy=y(event.time),rh=tw*.6/17*(kind==='tap'?1.2:1);
        ctx.drawImage(texture,cx-half,cy-rh*2,half*2,rh*2);
      }
      ctx.restore();
    }
    ctx.restore();
    if(!offline)prefetchArcs(now);
  }

  function cancelRedraw(){if(redrawFrame){cancelAnimationFrame(redrawFrame);redrawFrame=0;}}
  if(!offline){await prepareArcWindow();cancelRedraw();draw();}
  return {canvas,sync(seconds){if(destroyed||!Number.isFinite(seconds))return;position=offline?seconds:Math.max(0,seconds);cancelRedraw();draw();},
    destroy(){destroyed=true;request++;cancelRedraw();canvas.remove();arcImages.clear();arcHeads.clear();arcConnectors.clear();}};
}};
