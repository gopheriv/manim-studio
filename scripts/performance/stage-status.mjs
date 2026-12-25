// Compare retained production builds with: node scripts/performance/stage-status.mjs <dist-dir>
// Real browser/editor, synthetic geometry and an intentionally fixed 40 ms response latency.
// Active render remains running for 4.5 s; count status GETs and SSE connections separately.
// No materials or requests from an actual user account are used. Does not measure backend evaluation or FPS.
import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';
import http from 'node:http';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
const root=process.cwd(), req=createRequire(path.join(root,'package.json'));
const {chromium}=req('playwright');
const project=JSON.parse(readFileSync('examples/algebra_parabola.json'));
const components=JSON.parse(execFileSync(path.join(root,'services/api/.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python'),['-B','-c','import json; from app.registry import list_components; print(json.dumps(list_components()))'],{cwd:path.join(root,'services/api'),maxBuffer:32*1024*1024}));
const dir=path.resolve(process.argv[2]||'apps/web/dist'), sec=1.6;
const v={nodeId:'parabola',closed:false,position:[0,0],transform:[1,0,0,1,0,0],bounds:[-1,-1,1,1],color:'#fff',fillOpacity:0,strokeOpacity:1,visible:true,framePlacement:'inside',fidelity:'exact',paths:[[[-1,0],[0,1],[1,0]]]};
const frame=t=>({mode:'approximate',supported:true,partial:false,time:t,duration:12,irDigest:'fixture',frameWidth:14.22,frameHeight:8,background:'#000',objects:[v],warnings:[]});
const job={id:'job-123',status:'running',stage:'running',createdAt:'2026-01-01T00:00:00Z',updatedAt:'2026-01-01T00:00:01Z'};
const logs=[]; const now=()=>performance.now();
const server=http.createServer(async(req,res)=>{
  const u=new URL(req.url,'http://localhost'), p=u.pathname; const item={p,m:req.method,at:now()}; logs.push(item);
  const send=(obj,status=200)=>{if(!res.destroyed){res.writeHead(status,{'Content-Type':'application/json'});res.end(JSON.stringify(obj));}};
  if(p==='/api/renders/job-123/events') {res.writeHead(200,{'Content-Type':'text/event-stream','Cache-Control':'no-cache'});res.write('event: logs\ndata: '+JSON.stringify({text:'fixture progress',reset:true})+'\n\n');res.write('event: status\ndata: '+JSON.stringify(job)+'\n\n'); const tm=setInterval(()=>res.write(': keepalive\n\n'),800);res.on('close',()=>clearInterval(tm));return;}
  if(req.method==='POST'){const chunks=[];for await(const c of req)chunks.push(c);const b=JSON.parse(Buffer.concat(chunks)||'{}');
    if(p.startsWith('/api/graphs/evaluate')){item.times=b.times??[b.time];await delay(40);return send(b.times?{frames:b.times.map(frame)}:frame(b.time));}
    if(p==='/api/graphs/validate') return send({valid:true,issues:[],mathFindings:[]});
    if(p==='/api/renders') return send({...job,sceneId:b.sceneId,projectId:b.projectId,revision:b.revision});
    return send({});}
  if(p.startsWith('/api/')){const fixtures={'/api/session':{hosted:false,account:null,csrfToken:null},'/api/components':components,'/api/projects':[project],['/api/projects/'+project.id]:project,'/api/examples':[project],'/api/health':{manimCE:'fixture',ffmpeg:true,latex:true},'/api/renderer':{available:true,mode:'local',defaultBackend:'cairo'},'/api/account/storage':{usedBytes:0,assetBytes:0,renderBytes:0,limitBytes:null,renders:[]},'/api/renders/job-123':job};return send(fixtures[p]??[]);}
  const f=p==='/'?'index.html':/^\/assets\/[\w.-]+$/.test(p)?p.slice(1):null;if(!f)return send(null,404);
  try{res.writeHead(200,{'Content-Type':f.endsWith('.js')?'text/javascript':f.endsWith('.css')?'text/css':'text/html'});res.end(readFileSync(path.join(dir,f)));}catch{res.destroy();}
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));
const browser=await chromium.launch({channel:process.env.BENCH_BROWSER_CHANNEL ?? 'chrome'});const page=await browser.newPage({viewport:{width:1440,height:900}});page.setDefaultTimeout(10000);
page.on('pageerror',e=>console.error(e));
try{
  await page.goto('http://127.0.0.1:'+server.address().port);
  await page.locator('.react-flow__node[data-id="parabola"]').waitFor();
  await page.getByLabel('Preview mode').selectOption('approximate');
  await page.getByLabel('Approximate geometry at 0.00 seconds').waitFor();
  const start=now();await page.getByRole('button',{name:'Play timeline',exact:true}).click();
  await page.waitForFunction(s=>Number(document.querySelector('[aria-label="Timeline playhead"]').value)>=s,sec);
  const sample=await page.evaluate(()=>({playhead:Number(document.querySelector('[aria-label="Timeline playhead"]').value),stage:document.querySelector('.approximate-time').textContent}));
  const stop=now();await page.getByRole('button',{name:'Pause playback',exact:true}).click();
  const preview=logs.filter(x=>x.p.startsWith('/api/graphs/evaluate')&&x.at>=start&&x.at<=stop);
  await page.getByRole('button',{name:'Render scene',exact:true}).click();
  await page.getByRole('status',{name:'Render progress'}).waitFor();
  const rendStart=logs.find(x=>x.p==='/api/renders'&&x.m==='POST').at;
  await delay(Math.max(0,4500-now()+rendStart));
  const stat=logs.filter(x=>x.p==='/api/renders/job-123'&&x.at<rendStart+4500);
  const streams=logs.filter(x=>x.p.endsWith('/events')&&x.at<rendStart+4500);
  console.log(JSON.stringify({browser:browser.version(),sample,wallMs:Math.round(stop-start),previewRequests:preview.length,single:preview.filter(x=>x.p.endsWith('evaluate')).length,batch:preview.filter(x=>x.p.endsWith('-batch')).length,framesRequested:preview.flatMap(x=>x.times).length,statusGets:stat.length,sseConnections:streams.length,pollIntervalsMs:stat.slice(1).map((x,i)=>Math.round(x.at-stat[i].at))}));
  assert(preview.length>0);assert(stat.length+streams.length>0);
}finally{await browser.close();server.closeAllConnections();server.close();}
