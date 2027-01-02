(() => {
  let fontsReady;
  const own = Object.prototype.hasOwnProperty;
  const gcd = (a,b) => { a=a<0n?-a:a; b=b<0n?-b:b; while(b){const r=a%b;a=b;b=r;} return a||1n; };
  const rat = (n,d=1n) => { n=BigInt(n);d=BigInt(d);if(d<0n){n=-n;d=-d;}const g=gcd(n,d);return {n:n/g,d:d/g}; };
  const add = (a,b) => rat(a.n*b.d+b.n*a.d,a.d*b.d);
  const sub = (a,b) => rat(a.n*b.d-b.n*a.d,a.d*b.d);
  const mul = (a,b) => rat(a.n*b.n,a.d*b.d);
  const div = (a,b) => rat(a.n*b.d,a.d*b.n);
  const num = a => Number(a.n)/Number(a.d);
  const parseNumeric = text => {
    if(text.includes('/')) {const [a,b]=text.split('/');const denominator=parseNumeric(b);if(denominator.n===0n)throw new Error('时值分母不能为零');return div(parseNumeric(a),denominator);}
    const match=/^(\d+)(?:\.(\d+))?$/.exec(text);
    if(!match)throw new Error('时值格式无效');
    const digits=match[2]||'';return rat(BigInt(match[1]+digits),10n**BigInt(digits.length));
  };
  const parsedValues=new Map();
  const parseValue = value => {
    if(parsedValues.has(value))return parsedValues.get(value);
    const result=readValue(value);
    if(parsedValues.size>=512)parsedValues.clear();
    parsedValues.set(value,result);
    return result;
  };
  const readValue = value => {
    let text = String(value).trim(), graceSide = '', dashed = false;
    if (text.endsWith('!')) { dashed = true; text = text.slice(0, -1); }
    if (text.startsWith('@')) { graceSide = 'after'; text = text.slice(1); }
    else if (text.endsWith('@')) { graceSide = 'before'; text = text.slice(0, -1); }
    if (text === '-') return {number:'-', dotted:false, graceSide:'', dashed, duration:rat(0)};
    const dotted = text.endsWith('.');
    const number = dotted ? text.slice(0, -1) : text;
    const numeric=parseNumeric(number);
    if(numeric.n<=0n)throw new Error('时值必须大于零');
    const duration = div(rat(dotted?6:4),numeric);
    if (duration.n <= 0n) throw new Error('时值无效');
    return {number, dotted, graceSide, dashed, duration, numeric};
  };
  const key = style => style.map(value => value == null ? '' : value === true ? '1' : value === false ? '0' : String(value)).join('|');
  const baseValue = note => `${note.value || '1'}${note.dashed ? '!' : ''}`;
  const durationOf = value => parseValue(value).duration;
  const noteFraction = (value,dotted=false) => {
    if(String(value).replace(/[!@]/g,'')==='-')return rat(1);
    const parsed=parseValue(value),numeric=parsed.numeric;
    return dotted&&parsed.dotted?div(mul(numeric,rat(2)),rat(3)):numeric;
  };
  const tupleNumber = parsed => {
    if(parsed.number==='-')return 1;
    const doubled=mul(parsed.numeric,rat(2));
    if(doubled.d!==1n)return 1;
    let n=Number(doubled.n);while(n%2===0&&n>1)n/=2;
    return n;
  };
  const formatDuration = duration => {
    if(duration.n<=0n) throw new Error('移动后音符时值必须大于零');
    const value=div(rat(4),duration);
    if(value.d===3n&&value.n%2n===0n)return `${value.n/2n}.`;
    return value.d===1n?String(value.n):`${value.n}/${value.d}`;
  };
  const withMarkers = (value, previous) => {
    const a=parseValue(value),b=parseValue(previous);
    return `${b.graceSide==='after'?'@':''}${a.number}${a.dotted?'.':''}${b.graceSide==='before'?'@':''}`;
  };
  const colorFor = (data,value) => {
    const colors=data.note_colors||{};
    const v=String(value).replace(/[!~@]/g,'').replace(/\.$/,'');
    if (colors[v]) return colors[v];
    try{const {n,d}=parseNumeric(v);return n>2n*d?'gray':'#393939';}catch{return '#393939';}
  };
  const mainParts = (scene,data,note,value,adjusted,priorLabel,spacing,owner) => {
      const color=colorFor(data,adjusted);
      const adjustedParsed=parseValue(adjusted);
      const main=adjustedParsed.dotted
        ? {layer:0,key:key(['diamond',color,note.dashed]),dx:0,y:12}
        : {layer:0,key:key(['circle',color,note.dashed,owner?'grace':'plain']),dx:0,y:12};
      const parts=[main],tuplet=tupleNumber(adjustedParsed);
      const override=note.display_override||{},internalTuplet=own.call(override,'tuplet')?override.tuplet:tuplet;
      if(internalTuplet>1)parts.push({layer:0,key:key(['text',String(internalTuplet),'edwin',6.4,0,true,'white']),dx:0,y:14.4});
      const labelValue=data.version?adjusted:value,labelParsed=labelValue===adjusted?adjustedParsed:parseValue(labelValue);
      let label=labelParsed.number+(labelParsed.dotted?'.':''),labelSize=labelValue!=='-'&&num(noteFraction(adjusted))>=25&&adjusted!=='32.'?4.8:5.7;
      let weight=labelParsed.dotted?600:500,fill=labelParsed.dotted?'#dd1313':labelParsed.number.includes('/')?'#7f7f7f':'black';
      let y=labelSize===4.8?29.85:30.05;
      const currentLabel=String(labelValue).replace(/[!@]/g,'');
      const priorFraction=noteFraction(priorLabel);
      if(currentLabel.includes('/')&&priorFraction.n*priorFraction.d>0n) {
        const [numerator,denominator]=currentLabel.split('/').map(Number),prior=num(priorFraction);
        if(prior>=17&&(numerator>=17||(numerator>=10&&denominator>=10)))label='　'+currentLabel;
        if(numerator>=33&&prior>=33)label='　　'+currentLabel;
        if(numerator>=25&&(numerator>=56||prior>=17)){labelSize=4.8;y=29.85;}
      }
      if(currentLabel.includes('.')&&!labelParsed.dotted) {
        const numeric=Number(currentLabel);
        label=numeric<9.995?numeric.toFixed(2):numeric.toFixed(1);
        if(numeric<1.4||numeric>15){labelSize=5.4;y=29.98;}
        if(numeric>18){labelSize=4.8;y=29.85;}
        if(numeric>20){labelSize=4.2;y=29.72;}
        if(numeric<1)label=`4/${(4/numeric).toFixed(2)}`;
        fill='#7f7f7f';
      }
      const labelTuplet=labelParsed===adjustedParsed?tuplet:tupleNumber(labelParsed);
      if(labelTuplet!==1){weight=600;fill=labelTuplet===3?'#2020ff':labelTuplet===5?'#8F2874':labelTuplet===7?'#7C3ED3':labelTuplet===9?'#396E72':'#7f7f7f';}
      if(labelParsed.dotted&&(label==='32.'||label==='28.')&&num(noteFraction(adjusted,true))<=32){labelSize=5.4;y=29.98;}
      if(spacing>48&&num(noteFraction(value,true))<=32)label=' '+label;
      const autoLabel=label,autoIndent=label.startsWith('　　')?2:label.startsWith('　')||label.startsWith(' ')?1:0;
      note.auto_display={below_size:labelSize,below_indent:autoIndent,tuplet};
      if(own.call(override,'below_indent')){
        const text=autoLabel.trimStart();
        label=override.below_indent===-1?text+'　':'　'.repeat(override.below_indent)+text;
      }
      const displaySize=own.call(override,'below_size')?override.below_size:labelSize;
      if(own.call(override,'below_size'))y=displaySize===4.8?29.85:displaySize===5.4?29.98:30.05;
      const labelPart=owner&&label.trimStart()==='8'&&!own.call(override,'below_indent')&&!own.call(override,'below_size')
        ?{layer:2,key:'ref|6||0|0',dx:label.startsWith(' ')?scene.measureLabel(' ',displaySize,500)/2:0,y:data.grace_layout.anchors[6][1]}
        :{layer:2,key:key(['text',label,'exo',displaySize,weight,note.dashed,fill]),dx:0,y};
      return [...parts,labelPart];
  };
  const msAtBeat=(events,beat)=>window.RhythmStrip.msAtBeat(events,beat);
  const noteEndMs = (events,note) => msAtBeat(events,note.beat+num(durationOf(note.value)));
  const moveNote = (data,note,beat) => {
    const delta=beat-note.beat, x=note.x;
    note.beat=beat; note.x=x+delta*48; note.display_x=(note.display_x??x)+delta*48;
    if (Number.isFinite(note.source_ms)) note.delta_ms=(msAtBeat(data.events,beat)??note.source_ms)-note.source_ms;
  };
  const setSolidParts = (scene,index,dashed) => {
    const parts=scene.partsByRow[index]||[];
    for(const part of parts) {
      const fields=part.key.split('|');
      if(['circle','diamond','grace'].includes(fields[0]))fields[2]=dashed?'1':'0';
      else if(part.layer===2&&fields[0]==='text')fields[5]=dashed?'1':'0';
      else continue;
      part.key=fields.join('|');
    }
  };
  const sourceDuration=(data,beats,total)=>{
    if(data.source==='phi'||data.source==='maimai')return beats;
    const target=beats/4;let best=null,error=Infinity;
    for(const denominator of [56,64,72,80,96]){
      const numerator=Math.max(1,Math.round(target*denominator)),difference=Math.abs(target-numerator/denominator);
      if(difference<error){error=difference;best=rat(4*numerator,denominator);}
    }
    const snapped=num(best);return snapped>0&&snapped<total?snapped:beats;
  };
  const updateCandidates=data=>{
    const notes=data.editor_notes||[];
    for(const candidate of data.candidates||[]){
      if(!Number.isFinite(candidate.beat)||!notes.length)continue;
      const left=notes[candidate.anchor_index],right=Number.isInteger(candidate.right_index)?notes[candidate.right_index]:null;
      if(!left)continue;
      let beat;
      if(right&&data.source==='phi'&&candidate.type==='hidden'&&Number.isFinite(candidate.formal_left_duration)&&Number.isFinite(candidate.formal_right_duration)){
        const total=right.beat-left.beat;
        const gap=candidate.formal_left_duration,rightSegment=candidate.formal_right_duration;
        const offset=gap>0&&gap<total?gap:rightSegment>0&&rightSegment<total?total-rightSegment:total/2;
        beat=left.beat+offset;
      } else if(right&&Number.isFinite(candidate.source_ratio)){
        const total=right.beat-left.beat,raw=total*candidate.source_ratio;
        beat=left.beat+sourceDuration(data,raw,total);
      } else beat=left.beat+(candidate.anchor_gap||0);
      candidate.beat=beat;candidate.x=(data.drawing_origin+beat-data.first_note_beat)*48;candidate.display_x=candidate.x;
      candidate.delta_ms=(msAtBeat(data.events,beat)??candidate.time)-candidate.time;
    }
  };
  // Include neighbouring main notes for duration, colour and label spacing.
  const layoutPlan=(notes,index=null,changes=new Map(),end=index)=>{
    let first=index===null?0:Math.max(0,index-1),last=index===null?notes.length-1:end;
    for(let count=0;first>0&&count<4;)if(!notes[--first].value.includes('@'))count++;
    for(let count=0;last+1<notes.length&&count<4;)if(!notes[++last].value.includes('@'))count++;
    const entries=notes.slice(first,last+1);
    const parsed=entries.map((e,i)=>parseValue(changes.get(first+i)??e.value));
    const kinds=parsed.map(p=>p.graceSide),owners=entries.map((_,i)=>i);
    const attach=(i,step)=>{
      const j=i+step;
      if(!entries[i].selected||!entries[j]?.selected||parsed[j].number==='-')
        throw new Error('倚音不能跨越隐藏或结束标记，且必须依附主音符');
      const gap=parsed[Math.min(i,j)].duration;
      if(gap.n*4n>gap.d)throw new Error('相邻倚音连接间隔不能超过十六分音符');
      if(kinds[j]&&kinds[j]!==kinds[i])throw new Error('不同方向倚音之间必须有主音符');
      owners[i]=owners[j];
    };
    for(let i=0;i<entries.length;i++)if(kinds[i]==='after')attach(i,-1);
    for(let i=entries.length-1;i>=0;i--)if(kinds[i]==='before')attach(i,1);
    const totals=parsed.map(p=>p.duration);
    for(let i=0;i<entries.length;i++)if(owners[i]!==i){
      const receiver=kinds[i]==='after'||i===0?owners[i]:i-1;
      let target=receiver;while(target>0&&owners[target]!==target)target--;
      if(owners[target]!==target)target=owners[i];
      totals[target]=add(totals[target],totals[i]);totals[i]=rat(0);
    }
    const values=totals.map((total,i)=>{
      const d=kinds[i]?parsed[kinds[i]==='after'?i-1:i].duration:total;
      return d.n?formatDuration(d):'-';
    });
    return {first,entries,owners,kinds,values};
  };
  const renderPlan=(data,scene,{first,entries,owners,kinds,values})=>{
    const edges=new Map(),graces=[],hosts=new Set();
    let previous=values[0],priorLabel=previous,spacing=0;
    for(let i=0;i<entries.length;i++){
      const note=entries[i],kind=kinds[i];
      note.grace=kind||null;
      note.display_y=kind?9.76995:12;
      const inset=Math.min(.027,Math.abs(note.x-entries[owners[i]].x));
      note.display_x=note.x+(kind==='before'?inset:-inset);
      if(kind){graces.push(i);hosts.add(owners[i]);}
    }
    for(let i=0;i<entries.length;i++){
      if(kinds[i])continue;
      const note=entries[i],value=values[i];
      const a=noteFraction(value,true),b=noteFraction(previous,true);
      let adjusted=a.n*b.d<b.n*a.d?previous:value;
      if(adjusted==='-')adjusted='1';
      previous=value;
      if(!note.selected)continue;
      if((!first||i>1)&&(first+entries.length===data.editor_notes.length||i<entries.length-1))
        scene.partsByRow[first+i]=mainParts(scene,data,note,value,adjusted,priorLabel,spacing,hosts.has(i));
      priorLabel=data.version?adjusted:value;
      spacing=num(a);
    }
    const distance=i=>Math.abs(entries[i].display_x-entries[owners[i]].x);
    for(const i of graces.sort((a,b)=>distance(a)-distance(b))){
        const note=entries[i],parts=[],base=values[i],x=note.display_x,dashed=note.dashed;
        const half=div(noteFraction(base),rat(2));
        const color=colorFor(data,half.d===1n?String(half.n):half.n+'/'+half.d);
        const symbol=base.endsWith('.')?['diamond',color,dashed,'grace']:['grace',color,dashed];
        parts.push({layer:1,key:key(symbol),dx:0,y:9.76995});
        const override=note.display_override||{},tuplet=tupleNumber(parseValue(base));
        note.auto_display={below_size:3.6,below_indent:0,tuplet};
        const internalTuplet=own.call(override,'tuplet')?override.tuplet:tuplet;
        if(internalTuplet===3)parts.push({layer:1,key:'ref|4||0|0',dx:-927.935+(data.grace_layout?.anchors?.['4']?.[0]||0),y:data.grace_layout?.anchors?.['4']?.[1]||0});
        else if(internalTuplet>1)parts.push({layer:1,key:key(['text',String(internalTuplet),'edwin',4.3,0,true,'white']),dx:0,y:11.26995});
        const before=kinds[i]==='before',owner=owners[i],ownerNote=entries[owner],ownerValue=values[owner];
        const ownerSize=ownerNote.display_override?.below_size??ownerNote.auto_display?.below_size??5.7;
        const mainWidth=scene.measureLabel(ownerValue,ownerSize,ownerValue.endsWith('.')?600:500);
        const glyph=data.grace_layout.value_glyphs[base],width=glyph?glyph[2]:scene.measureLabel(base,3.6,500);
        const edge=edges.get(`${owner}|${before}`)??(Number(ownerNote.x)+(before?-mainWidth/2:mainWidth/2));
        let tx=x+(927.912-927.935);
        if(before){tx=Math.min(tx,edge-.4-width/2);edges.set(`${owner}|${before}`,tx-width/2);}
        else{tx=Math.max(tx,edge+.4+width/2);edges.set(`${owner}|${before}`,tx+width/2);}
        if(glyph){const anchor=data.grace_layout.anchors[String(glyph[0])];parts.push({layer:1,key:`ref|${glyph[0]}||0|0`,dx:tx-glyph[1]+anchor[0]-x,y:anchor[1]});}
        else parts.push({layer:1,key:key(['text',base,'exo',3.6,500,false,'#7F7F7F']),dx:tx-x,y:27.96});
        const anchor=data.grace_layout.anchors['5'];
        if(before)parts.push({layer:1,key:'ref|5||0|1',dx:tx+.023+927.935-anchor[0]-x,y:anchor[1]});
        else parts.push({layer:1,key:'ref|5||0|0',dx:tx+.023-927.935+anchor[0]-x,y:anchor[1]});
        scene.partsByRow[first+i]=parts;
    }
  };
  const apply = (data,scene,index,changes) => {
    const note=data.editor_notes?.[index];
    if(!note||!note.selected) throw new Error('目标音符不可编辑');
    const parsed=own.call(changes,'value')?parseValue(changes.value):null;
    if(parsed?.number==='-') throw new Error('不能把普通音符改为结束标记');
    let moveRat=rat(0);
    if(own.call(changes,'move')) {
      const direction=Math.sign(Number(changes.move));
      if(!direction)throw new Error('移动方向无效');
      const movement=durationOf(changes.move_value||'96'),count=parseNumeric(String(changes.move_count||1));
      if(count.n<=0n)throw new Error('移动距离无效');
      moveRat=mul(movement,rat(count.n*BigInt(direction),count.d));
    }
    const previous= index>0 ? data.editor_notes[index-1] : null;
    let nextValue=null;
    if(parsed){
      const old=parseValue(baseValue(note)),side=parsed.graceSide||old.graceSide;
      nextValue=`${side==='after'?'@':''}${formatDuration(parsed.duration)}${side==='before'?'@':''}`;
    }
    if(own.call(changes,'grace')){
      const raw=baseValue(note),p=parseValue(raw),kind=changes.grace==='before'?'before':changes.grace==='after'?'after':'';
      nextValue=`${kind==='after'?'@':''}${p.number}${p.dotted?'.':''}${kind==='before'?'@':''}`;
    }
    if(nextValue?.includes('-'))throw new Error('结束标记不能作为倚音');
    let previousValue=null,currentValue=null;
    if(moveRat.n!==0n&&previous) {
      const before=add(durationOf(baseValue(previous)),moveRat),current=durationOf(baseValue(note));
      if(before.n<=0n)throw new Error('移动距离超过前一音符时值');
      previousValue=withMarkers(formatDuration(before),baseValue(previous));
      if(note.value.replace(/[!@]/g,'')!=='-') {
        const after=sub(current,moveRat);if(after.n<=0n)throw new Error('移动距离超过当前音符时值');
        currentValue=withMarkers(formatDuration(after),baseValue(note));
      }
    } else if(moveRat.n!==0n&&index===0) {
      const after=sub(durationOf(baseValue(note)),moveRat);
      if(after.n<=0n)throw new Error('移动距离超过当前音符时值');
      currentValue=withMarkers(formatDuration(after),baseValue(note));
    }
    const edits=new Map();
    if(previousValue)edits.set(index-1,previousValue);
    if(currentValue||nextValue)edits.set(index,currentValue||nextValue);
    const plan=edits.size?layoutPlan(data.editor_notes,index,edits):null;
    const rows=[];
    if(own.call(changes,'solid')) {note.dashed=!changes.solid;setSolidParts(scene,index,note.dashed);rows.push({index,source_id:note.source_id,solid:!!changes.solid});}
    const shift=parsed?num(sub(parsed.duration,durationOf(note.value))):0;
    if(shift)for(let row=index+1;row<data.editor_notes.length;row++){
      const later=data.editor_notes[row];moveNote(data,later,later.beat+shift);
    }
    let lead_delta;
    if(moveRat.n!==0n) {
      const delta=num(moveRat);
      if(!previous)lead_delta=delta;
      moveNote(data,note,note.beat+delta);
    }
    for(const [row,value] of edits){
      const edited=data.editor_notes[row];
      edited.value=value;
      edited.color=colorFor(data,value);
      rows.push({index:row,source_id:edited.source_id,value});
    }
    if(!rows.length) throw new Error('没有可应用的更改');
    if(plan)renderPlan(data,scene,plan);
    if(shift||moveRat.n!==0n)updateCandidates(data);
    return {rows,...(lead_delta?{lead_delta}:{})};
  };
  const applyDisplay=(data,scene,index,changes)=>{
    const note=data.editor_notes?.[index];
    if(!note||!note.selected)throw new Error('目标音符不可编辑');
    const next={...(note.display_override||{})};
    for(const [name,value] of Object.entries(changes)){
      if(value===null)delete next[name];
      else next[name]=value;
    }
    if(Object.keys(next).length)note.display_override=next;else delete note.display_override;
    layout(data,scene,index,index);
  };
  const ready=()=>{
    if(!fontsReady)fontsReady=!document.fonts?.load?Promise.resolve():Promise.all([
      document.fonts.load('500 34px "Rhythm Exo"'),
      document.fonts.load('italic 600 34px "Rhythm Exo Italic"'),
      document.fonts.load('italic 700 38px "Rhythm Edwin"')
    ]);
    return fontsReady;
  };
  const textFont=key=>{
    const p=key.split('|'),family=p[2]==='edwin'?'Rhythm Edwin':p[5]==='1'?'Rhythm Exo Italic':'Rhythm Exo';
    const size=String(Number(((Number(p[3])||5.7)*6).toFixed(3)));
    const weight=p[2]==='edwin'?'700':String(Number(p[4])||500),style=p[5]==='1'?'italic':'normal';
    return `${style} ${weight} ${size}px "${family}"`;
  };
  const paint=(context,part,x)=>{
    const p=part.key.split('|');if(p[0]!=='text')return;
    context.save();context.translate(x+(Number(part.dx)||0)*6,(Number(part.y)||0)*6);
    context.fillStyle=p[6]||'#2020ff';context.font=textFont(part.key);context.textAlign='center';context.textBaseline='alphabetic';context.fillText(p[1],0,0);
    context.restore();
  };
  function layout(data,scene,first=null,end=first){
    renderPlan(data,scene,layoutPlan(data.editor_notes,first,new Map(),end));
  }
  function createEditor(getData,options,status){
    const dirty=new Map();
    const displayDirty=new Map();
    let lead=0,timer=0,saving=null,version=0;
    function merge(rows,delta=0,retry=false){
      for(const row of rows){
        const previous=dirty.get(row.index);
        dirty.set(row.index,retry?{...row,...previous}:{...previous,...row});
      }
      lead+=delta;
    }
    function mergeDisplay(items){
      for(const item of items){
        const key=`${item.index}|${item.source_id||''}`,previous=displayDirty.get(key);
        displayDirty.set(key,{...item,overrides:{...item.overrides,...previous?.overrides}});
      }
    }
    async function persist(){
      while(dirty.size||displayDirty.size||lead){
        const data=getData(),rows=[...dirty.values()],delta=lead;
        let displayItems=[];
        let rowsToRetry=rows,deltaToRetry=delta;
        dirty.clear();lead=0;
        try{
          if(rows.length||delta){
            const result=await options.saveRows({revision:data.revision,rows,...(delta?{lead_delta:delta}:{})});
            data.revision=result.revision;
            rowsToRetry=[];deltaToRetry=0;
          }
          if(displayDirty.size){
            displayItems=[...displayDirty.values()];displayDirty.clear();
            await options.saveDisplay({items:displayItems});
          }
        }catch(error){
          merge(rowsToRetry,deltaToRetry,true);
          mergeDisplay(displayItems);
          status.textContent='保存失败，修改已保留，点击重试';
          status.title=error.message||String(error);status.style.cursor='pointer';status.onclick=flush;
          return false;
        }
      }
      status.textContent='已保存';status.onclick=null;status.title='';status.style.cursor='';
      return true;
    }
    function flush(){
      clearTimeout(timer);
      if(saving)return saving;
      if(!dirty.size&&!displayDirty.size&&!lead)return true;
      saving=persist().finally(()=>{saving=null;});
      return saving;
    }
    return {
      edit(scene,index,changes){
        const result=apply(getData(),scene,index,changes);
        merge(result.rows,result.lead_delta);version++;
        status.textContent='已修改，保存中…';status.onclick=null;status.title='';status.style.cursor='';
        clearTimeout(timer);timer=setTimeout(flush,160);
      },
      display(scene,index,changes){
        applyDisplay(getData(),scene,index,changes);const note=getData().editor_notes[index];
        const key=`${index}|${note.source_id||''}`,previous=displayDirty.get(key);
        displayDirty.set(key,{index,source_id:note.source_id||null,overrides:{...previous?.overrides,...changes}});
        version++;status.textContent='已修改，保存中…';status.onclick=null;status.title='';status.style.cursor='';
        clearTimeout(timer);timer=setTimeout(flush,160);
      },
      flush,get version(){return version;},pending:()=>!!(saving||dirty.size||displayDirty.size||lead),
      destroy(){clearTimeout(timer);if(dirty.size||lead)options.onUnsavedEdits?.({rows:dirty.size});}
    };
  }
  window.RhythmNoteEdit={apply,createEditor,layout,paint,ready,textFont,noteEndMs};
})();
