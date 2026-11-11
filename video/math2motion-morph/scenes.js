// Landscape master. Key geometry is interpolated in canvas so the same path
// travels through the film as a parabola, a connection, and a brand mark.
const ink = '#eff2fb', muted = '#a3adc2', dim = '#71809c';
const lime = '#d5fa75', violet = '#a99aff', cyan = '#69b0ff', bg = '#0a0e19';
const lerp = (a,b,p) => a+(b-a)*p;
const clamp = (p) => Math.min(1,Math.max(0,p));
const smooth = (p) => { p=clamp(p); return p*p*(3-2*p); };
const cue = (s,at,d=0.7) => smooth((s.t-(typeof at==='number'?at:s.time(at)))/d);
const fade = (c,a,fn) => { if(a<=0) return; c.save(); c.globalAlpha*=a; fn(); c.restore(); };
function text(c,t,x,y,{size=28,color=ink,weight=600,font='Inter, Arial',align='left',tracking=0}={}) {
  c.font=weight+' '+size+'px '+font;
  c.fillStyle=color; c.textAlign=align; c.textBaseline='middle';
  if ('letterSpacing' in c) c.letterSpacing=tracking+'px';
  c.fillText(t,x,y);
  if ('letterSpacing' in c) c.letterSpacing='0px';
}
const mono=(c,t,x,y,o={})=>text(c,t,x,y,{size:24,color:muted,font:'Consolas, monospace',tracking:1.5,...o});
function box(c,x,y,w,h,{r=20,fill='#111929',stroke='#28344e',lw=1.5}={}) {
  c.beginPath(); c.roundRect(x,y,w,h,r);
  if(fill){c.fillStyle=fill;c.fill();}
  if(stroke){c.strokeStyle=stroke;c.lineWidth=lw;c.stroke();}
}
function line(c,x,y,x2,y2,color,w=1) {
  c.beginPath();c.moveTo(x,y);c.lineTo(x2,y2);c.strokeStyle=color;c.lineWidth=w;c.stroke();
}
function dot(c,x,y,r,color) {
  c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.fillStyle=color;c.fill();
}
const points = (fn) => Array.from({length:81},(_,i)=>fn(i/80));
function curve(cx,base,scale,shift=0) {
  return points(t=>{const x=(t-.5)*4.5;return [cx+x*scale,base-(x*x+shift)*scale];});
}
const mix=(a,b,p)=>a.map(([x,y],i)=>[lerp(x,b[i][0],p),lerp(y,b[i][1],p)]);
function path(c,pts,color,w=7) {
  c.beginPath();pts.forEach(([x,y],i)=>i?c.lineTo(x,y):c.moveTo(x,y));
  c.lineWidth=w;c.lineCap='round';c.lineJoin='round';c.strokeStyle=color;c.stroke();
}
function draw(s,fn,o={}) {
  s.draw({at:0,...o},c=>{c.save();c.scale(s.W/1920,s.H/1080);fn(c);c.restore();});
}
function backing(c,hotX=1510,hotY=500) {
  c.fillStyle=bg;c.fillRect(0,0,1920,1080);
  const g=c.createRadialGradient(hotX,hotY,10,hotX,hotY,1120);
  g.addColorStop(0,'#192342');g.addColorStop(.56,'#10172c');g.addColorStop(1,bg);
  c.fillStyle=g;c.fillRect(0,0,1920,1080);
  for(let x=32;x<1920;x+=34) for(let y=24;y<1080;y+=34) dot(c,x,y,1.05,'#29344b');
}
function brand(c,x=104,y=87) {
  box(c,x,y-18,36,36,{r:9,fill:lime,stroke:null});
  path(c,points(t=>[x+7+t*22,y+7-19*(t*2-1)**2]),bg,2.7);
  text(c,'Manim Studio',x+50,y,{size:29,weight:750});
}
function rail(c,num,label) {
  brand(c); mono(c,num+' / 05   '+label,1814,87,{align:'right'});
  line(c,104,128,1816,128,'#33405a');
}
function footer(c,num,label) {
  line(c,104,1004,1816,1004,'#33405a');
  mono(c,'MATH2MOTION  /  PROJECT DEMO',104,1031,{size:18,color:dim});
  mono(c,num+'   '+label,1816,1031,{size:18,color:dim,align:'right'});
}
function stage(c,x,y,w,h) {
  box(c,x,y,w,h,{fill:'#0b1020',stroke:'#354361',r:20,lw:2});
}
function highlight(c,x,y,w,h,color=lime) {
  const k=1289/1600;
  box(c,105+x*k,227+y*k,w*k,h*k,{r:8,fill:null,stroke:color,lw:3});
}
function media(s,name,x,y,w,h,opts={}) {
  const sx=s.W/1920,sy=s.H/1080;
  const o={x:(x+w/2)*sx,y:(y+h/2)*sy,w:w*sx,h:h*sy,radius:13,fit:'contain',shadow:false,at:0,enter:'none',sfx:false,...opts};
  return name.endsWith('.mp4')?s.clip('assets/'+name,o):s.image('assets/'+name,o);
}
function chapter(s,number,label,heading,sub) {
  draw(s,c=>{backing(c,1280,565);rail(c,number,label);
    text(c,heading,104,179,{size:57,weight:780});
    mono(c,sub,1816,183,{align:'right',color:lime});
    footer(c,number,label);
  });
}
function callout(c,x,y,tag,title,copy,color=lime) {
  mono(c,tag,x,y,{size:21,color});
  text(c,title,x,y+61,{size:42,weight:780});
  copy.forEach((t,i)=>text(c,t,x,y+109+i*34,{size:24,color:muted,weight:500}));
}
function cubic(t,p0,p1,p2,p3) {
  return (1-t)**3*p0+3*(1-t)**2*t*p1+3*(1-t)*t*t*p2+t**3*p3;
}
const cable = points(t=>[cubic(t,1054,1220,1350,1510),cubic(t,581,581,732,732)]);
function cardLabel(c,x,y,tag,label,color) {
  box(c,x,y,314,134,{r:16,fill:'#141e32',stroke:'#3c4c6a',lw:2});
  box(c,x+23,y+20,8,22,{r:4,fill:color,stroke:null});
  mono(c,tag,x+44,y+31,{size:17,color});
  text(c,label,x+23,y+82,{size:33,weight:720});
}

export default {
  hook(s) {
    s.camera([]);
    const lift=cue(s,'#lift',1.1), name=cue(s,'#name',.48);
    const morph=cue(s,5.86,.9);
    draw(s,c=>{
      backing(c,1450,550);rail(c,'01','THE QUESTION');footer(c,'01','VERTICAL TRANSLATION');
      fade(c,1-.94*morph,()=>{
        mono(c,'THE PARABOLA EXPERIMENT',104,287,{color:lime});
        text(c,'What does',100,391,{size:114,weight:820});
        text(c,'+2 look like?',100,512,{size:114,weight:820,color:lime});
        line(c,104,616,661,616,'#33405a');
        mono(c,'y = x²',104,677,{size:37,color:ink});
        fade(c,lift,()=>mono(c,'+ 2',260,677,{size:37,color:lime}));
        fade(c,name,()=>text(c,'Build the answer as an animation.',104,798,{size:31,weight:550,color:muted}));
      });
      fade(c,1-morph,()=>{
        box(c,926,201,889,717,{fill:'#111a2c',stroke:'#354465',r:26,lw:2});
        mono(c,'01   /   FUNCTION VIEW',965,251,{size:21,color:muted});
        const cx=1382, base=770, sc=64;
        c.save();c.beginPath();c.rect(958,287,824,565);c.clip();
        for(let i=-6;i<=6;i++) line(c,cx+i*sc,288,cx+i*sc,852,'#26344d');
        for(let i=-1;i<=8;i++) line(c,958,base-i*sc,1783,base-i*sc,'#26344d');
        line(c,cx,291,cx,852,'#536381',2);line(c,958,base,1783,base,'#536381',2);
        fade(c,lift*.67,()=>{c.setLineDash([10,10]);path(c,curve(cx,base,sc),'#7d8aac',3);c.setLineDash([]);});
        c.restore();
        mono(c,'0',cx-24,base+23,{size:18});
        fade(c,lift,()=>{
          mono(c,'2',cx-24,base-2*sc,{size:18,color:lime});
          line(c,cx+208,base,cx+208,base-2*sc*lift,lime,2);
          line(c,cx+199,base-2*sc*lift+12,cx+208,base-2*sc*lift,lime,2);
          line(c,cx+217,base-2*sc*lift+12,cx+208,base-2*sc*lift,lime,2);
          mono(c,'+2',cx+224,base-67,{size:24,color:lime});
        });
      });
      const pts=mix(curve(1382,770,64,2*lift),cable,morph);
      path(c,pts,lime,7);
      fade(c,1-morph,()=>dot(c,pts[40][0],pts[40][1],8,ink));
      fade(c,morph,()=>{
        cardLabel(c,740,514,'GEOMETRY','Function Graph',violet);
        cardLabel(c,1510,665,'ANIMATION','Shift',lime);
        dot(c,1054,581,8,lime);dot(c,1510,732,8,lime);
      });
    });
    s.sfx('rise','#lift',{gain:.2,dur:.75});
  },

  graph(s) {
    s.camera([]);
    const reveal=cue(s,.12,.62), plot=cue(s,'#plot',.46), shift=cue(s,'#shift',.42), target=cue(s,'#target',.55);
    chapter(s,'02','THE GRAPH','Build the graph','01 / CONNECT');
    draw(s,c=>stage(c,103,225,1293,728));
    media(s,'editor-graph.png',105,227,1289,724,{at:.15});
    media(s,'editor-interaction.mp4',105,227,1289,724,{at:'#shift',out:s.time('#shift')+2.85,speed:'fit'});
    media(s,'editor-shift.png',105,227,1289,724,{at:s.time('#shift')+2.85});
    draw(s,c=>{
      fade(c,1-reveal,()=>{
        c.fillStyle=bg;c.fillRect(0,0,1920,1080);backing(c,1450,550);
        rail(c,'01','THE QUESTION');footer(c,'01','VERTICAL TRANSLATION');
        path(c,cable,lime,7);cardLabel(c,740,514,'GEOMETRY','Function Graph',violet);
        cardLabel(c,1510,665,'ANIMATION','Shift',lime);
        dot(c,1054,581,8,lime);dot(c,1510,732,8,lime);
      });
      fade(c,reveal,()=>{
        fade(c,plot*(1-shift),()=>highlight(c,552,120,280,165,violet));
        fade(c,target,()=>highlight(c,1434,516,145,32));
        callout(c,1438,311,'01  /  OBJECT','Function graph',['Plot the equation','y = x².'],violet);
        line(c,1438,474,1816,474,'#33405a');
        fade(c,shift,()=>callout(c,1438,535,'02  /  ANIMATION','Shift',['Move the curve','up two units.']));
        fade(c,target,()=>{
          box(c,1438,773,378,99,{r:15,fill:'#202b29',stroke:'#546b3b'});
          mono(c,'VERTICAL DISTANCE',1456,801,{size:17,color:muted});
          mono(c,'y  =  +2',1456,838,{size:30,color:lime});
        });
      });
    });
    s.sfx('click','#shift',{gain:.24});
  },

  timing(s) {
    s.camera([]);
    const python=cue(s,'#python',.6), flip=s.time('#python');
    chapter(s,'03','THE TIMING','Set the timing','02 / COMPILE');
    draw(s,c=>stage(c,103,225,1293,728));
    media(s,'editor-timeline.png',105,227,1289,724,{out:flip+.42,exit:'fade'});
    media(s,'editor-code.png',105,227,1289,724,{at:flip,enter:'fade',dur:.42});
    draw(s,c=>{
      fade(c,1-python,()=>{
        fade(c,cue(s,'#timeline',.45),()=>highlight(c,842,755,306,31));
        callout(c,1438,324,'TIMELINE','Shift timing',['Starts at 3.5 s.','Runs for 1.5 s.'],violet);
        line(c,1440,572,1800,572,'#455273',3);
        for(let i=0;i<=6;i++) line(c,1440+60*i,563,1440+60*i,580,'#63708c',2);
        line(c,1650,572,1740,572,lime,12);
        mono(c,'3.5 s',1650,618,{size:22,align:'center',color:lime});
        mono(c,'5 s',1740,618,{size:22,align:'center',color:lime});
      });
      fade(c,python,()=>{
        highlight(c,15,686,379,172,violet);
        callout(c,1438,324,'CODE','Generated Python',['Compile to see the','scene Manim runs.']);
        box(c,1438,551,378,82,{r:15,fill:'#121b2e',stroke:'#3b4a65'});
        mono(c,'GeneratedScene',1460,592,{size:25,color:violet});
      });
    });
    s.sfx('blip','#python',{gain:.17});
  },

  render(s) {
    s.camera([]);
    const shape=cue(s,'#shape',.65), vertex=cue(s,'#vertex',.6);
    chapter(s,'04','THE OUTPUT','Watch the curve rise','03 / RENDER');
    draw(s,c=>stage(c,103,225,1293,728));
    media(s,'parabola-demo.mp4',105,227,1289,724,{speed:'fit'});
    draw(s,c=>{
      mono(c,'MANIM RENDER',1438,296,{color:lime});
      text(c,'y = x² + 2',1438,361,{size:54,weight:750});
      box(c,1438,440,378,331,{r:19,fill:'#101a2b',stroke:'#364564'});
      const x=1627,y=714,sc=36;
      line(c,1471,y,1780,y,'#4c5e7d',2);line(c,x,465,x,739,'#4c5e7d',2);
      fade(c,shape,()=>{c.setLineDash([8,8]);path(c,curve(x,y,sc),'#74839f',3);c.setLineDash([]);});
      path(c,curve(x,y,sc,2*vertex),lime,5);
      dot(c,x,y-2*sc*vertex,7,ink);
      fade(c,vertex,()=>mono(c,'(0, 0)  →  (0, 2)',1438,838,{size:25,color:lime}));
    });
    s.sfx('chime','#vertex',{gain:.15});
  },

  end(s) {
    s.camera([]);
    const lock=cue(s,'#lockup',1.15);
    const before=curve(1490,751,65,1.35);
    const mark=points(t=>[1514+(t-.5)*236,546-146*(t*2-1)**2]);
    draw(s,c=>{
      backing(c,1485,510);rail(c,'05','THE TAKEAWAY');footer(c,'05','MANIM STUDIO');
      fade(c,1-lock,()=>{
        mono(c,'TAKE IT WITH YOU',104,334,{color:lime});
        text(c,'Export Python',104,449,{size:91,weight:780});
        text(c,'Download MP4',104,569,{size:91,weight:780,color:lime});
        mono(c,'.PY   /   .MP4',104,705,{color:muted});
        box(c,1160,293,653,537,{r:35,fill:'#121b2e',stroke:'#37486c'});
        line(c,1202,714,1771,714,'#425473',2);line(c,1490,348,1490,774,'#425473',2);
      });
      fade(c,lock,()=>{
        mono(c,'MATH2MOTION',104,337,{color:lime,size:30});
        text(c,'Put math',99,465,{size:141,weight:820});
        text(c,'in motion.',99,615,{size:141,weight:820,color:lime});
        text(c,'Build and render with Manim Studio.',107,764,{size:32,color:muted,weight:520});
        box(c,1304,310,420,420,{r:84,fill:lime,stroke:null});
        box(c,1287,293,454,454,{r:100,fill:null,stroke:'#70864d',lw:2});
      });
      fade(c,1-lock*.95,()=>path(c,mix(before,mark,lock),lime,lerp(7,23,lock)));
      fade(c,lock,()=>path(c,mix(before,mark,lock),bg,lerp(7,23,lock)));
    });
    draw(s,c=>{
      box(c,106,831,461,58,{r:16,fill:'#151f32',stroke:'#445574'});
      mono(c,'BLOCKS  →  PYTHON  →  MP4',128,861,{size:21,color:lime});
    },{at:'share',enter:'fade',dur:.5});
    s.sfx('whoosh','#lockup',{gain:.18});
  },
};
