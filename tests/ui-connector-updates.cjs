'use strict';
// Synthetic per-PR action receipts; no forge, coding agent, or producer writes.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const {waitForPrConfirmation}=require('./pr-confirmation.cjs');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64),generation='c'.repeat(32),repo='forge.example/team/project';
async function scenario(browser,base,{native=false,width=1280}={}){
 const context=await browser.newContext({viewport:{width,height:844}}),page=await context.newPage(),errors=[],acks=[],sends=[],handled=new Map();
 let version=3,snapshotId='1'.repeat(64),stale=false,legacy=false,replyState='accepted',uncertain=false,hold=false,release=null,submission=null,ackFails=false,attention;
 let fields={number:1,title:1,author:2,base:3,state:1,review:2,my_review:3,ci:3,created:1,updated:3,p0:1};
 const unseen=()=>[42,43].some(number=>Object.entries(fields).some(([field,value])=>(!Array.isArray(attention)||attention.includes(field))&&value>(handled.get(number)||0)));
 const snapshot=()=>({repository:repo,status:stale?'stale':'ok',stale,truncated:false,snapshot_id:snapshotId,updated_at:'2026-12-21T00:00:00Z',
  ...(legacy?{}:{ack_policy:'action',change_tracking:{generation,version},seen_version:0,update_unseen:unseen()}),
  items:[42,43].map(number=>({number,url:'https://'+repo+'/pull/'+number,title:'Producer title',author:'contributor',base:'main',state:'OPEN',review:'changes 0/1',my_review:'-',ci:'running',created:'12-01',updated:'12-21',viewer_is_author:true,
   ...(attention===undefined?{}:{attention_fields:attention}),
   ...(legacy?{}:{field_versions:fields,handled_version:handled.get(number)||0,updated_fields:Object.keys(fields).filter(key=>fields[key]>(handled.get(number)||0))})}))});
 page.on('pageerror',e=>errors.push(e.message));
 function read(endpoint){const p=new URL(endpoint,base).pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{project_prs_enabled:true,project_pr_counts:{'/fixture':2,'/other':2},project_pr_updates:legacy?{}:Object.fromEntries(['/fixture','/other'].map(project=>[project,{repository:repo,generation,version,unseen:unseen()}])),threads:[{id,title:'Connector fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'},{id:other,title:'Other',project:'/other',server:'fixture',cli:'claude',status:'idle'}]};
  if(p==='/api/project-prs')return snapshot();if(p==='/api/submission')return{submission};if(p==='/api/dictation/providers')return{providers:[]};return{messages:[]};
 }
 async function send(payload){sends.push(payload);if(hold){hold=false;await new Promise(resolve=>release=resolve);}if(uncertain)throw Error('Synthetic delivery unknown');submission={thread:payload.thread,request_id:payload.request_id,state:replyState};return{submission};}
 function ack(payload){acks.push(payload);assert.deepEqual(Object.keys(payload).sort(),['action','generation','number','request_id','snapshot_id','thread','version']);assert.equal(payload.thread,id);
  const sent=sends.find(send=>send.request_id===payload.request_id);assert(sent);assert.deepEqual(sent.pr_action,{generation:payload.generation,version:payload.version,snapshot_id:payload.snapshot_id,number:payload.number,action:payload.action});
  if(ackFails||payload.version!==version||payload.snapshot_id!==snapshotId||stale)throw Error('Snapshot changed or ack unavailable');handled.set(payload.number,Math.max(handled.get(payload.number)||0,payload.version));
  return{ack_policy:'action',repository:repo,change_tracking:{generation,version},number:payload.number,handled_version:handled.get(payload.number),update_unseen:unseen()};
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);if(command==='send_prompt')return send({thread:args.thread,request_id:args.requestId,text:args.text,...(args.prAction?{pr_action:args.prAction}:{})});if(command==='project_prs_seen')return ack(args.payload);throw Error('Unexpected mutation '+command);});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',async route=>{const req=route.request(),p=new URL(req.url()).pathname;if(req.method()==='GET')return route.fulfill({json:read(req.url())});if(p==='/api/send'){try{return route.fulfill({json:await send(req.postDataJSON())});}catch{return route.abort();}}assert.equal(p,'/api/project-prs/action','View acknowledgment endpoint is never called');try{return route.fulfill({json:ack(req.postDataJSON())});}catch{return route.fulfill({status:409,json:{error:'Snapshot changed'}});}});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 const sidebarCounts=page.locator('button.thread .thread-pr-count');
 const button=page.locator('#project-prs-toggle');const row=number=>page.locator('.project-pr-data-row[data-pr-number="'+number+'"]');const highlights=number=>row(number).locator('.project-field-updated');
 const open=async()=>{await button.click();await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);};
 const refreshPanel=async()=>{await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);};
 const refreshCore=async()=>{await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);};
 // The send finishes before the action receipt is applied. Wait for the real
 // click handler's full operation, including failed or inapplicable receipts.
 await page.evaluate(()=>{
  const submit=submitProjectPrAction;
  submitProjectPrAction=button=>(window.actionDone=submit(button));
 });
 const act=async(number=42,action='show-comments')=>{
  await page.evaluate(()=>{window.actionDone=null;});
  await page.locator('.project-pr-data-row[data-pr-number="'+number+'"] + .project-pr-action-row [data-pr-action="'+action+'"]').click();
  await page.evaluate(()=>{if(!window.actionDone)throw Error('Action did not start');return window.actionDone;});
  assert.equal(await page.evaluate(()=>sending),false);
 };
 await page.locator('#prompt').fill('Preserve unsent draft');await open();assert.equal(await highlights(42).count(),3);assert.equal(await highlights(43).count(),3);assert.equal(acks.length,0,'Opening is not an action');
 assert.equal(await button.evaluate(node=>getComputedStyle(node).color),'rgb(255, 230, 0)');assert.equal(await page.locator('.project-update-dot').count(),0);
 assert.deepEqual(await sidebarCounts.evaluateAll(nodes=>nodes.map(n=>n.dataset.updated)),['true','true'],'All project mappings for this repository show pending work');
 for(let column=0;column<10;column++)assert.equal(await row(42).locator('td').nth(column).locator('.project-field-updated').count(),[5,6,7].includes(column)?1:0);
 await refreshPanel();await refreshCore();await page.evaluate(()=>{document.dispatchEvent(new Event('visibilitychange'));window.dispatchEvent(new Event('focus'));});
 assert.equal(acks.length,0);assert.equal(await highlights(42).count(),3,'Refresh/focus/polling never clear highlights');
 await page.locator('#project-prs-close').click();await open();assert.equal(acks.length,0,'Reopening never acknowledges');
 await act();assert.equal(acks.length,1);assert.equal(await highlights(42).count(),0);assert.equal(await highlights(43).count(),3,'Other PR remains yellow');
 assert.equal(await button.getAttribute('data-updated'),'true','Other PR keeps header yellow');assert.deepEqual(await sidebarCounts.evaluateAll(nodes=>nodes.map(n=>n.dataset.updated)),['true','true'],'Remaining PR keeps shared sidebar counts yellow');assert.equal(await page.locator('#prompt').inputValue(),'Preserve unsent draft');
 // An earlier listing can finish after the action ack; it cannot restore yellow.
 await page.evaluate(()=>{window.releaseOldPrListing=null;const original=api;api=function(path,...args){if(path==='/api/threads'){return Promise.resolve(original(path,...args)).then(value=>{window.api=original;return new Promise(resolve=>window.releaseOldPrListing=()=>resolve(value));});}return original(path,...args);};void refresh();});
 await page.waitForFunction(()=>typeof window.releaseOldPrListing==='function');
 await act(43);assert.equal(acks.length,2);assert.equal(await highlights(43).count(),0);assert.equal(await button.getAttribute('data-updated'),'false');
 await page.evaluate(()=>window.releaseOldPrListing());await page.waitForFunction(()=>!busy);
 assert.equal(await button.getAttribute('data-updated'),'false','Pre-ack listing cannot restore old header highlight');
 assert.deepEqual(await sidebarCounts.evaluateAll(nodes=>nodes.map(n=>n.dataset.updated)),['false','false'],'Action acknowledgment clears all same-repository count indicators, including stale poll race');
 assert.notEqual(await sidebarCounts.first().evaluate(n=>getComputedStyle(n).color),'rgb(255, 230, 0)');
 await refreshPanel();assert.equal(await highlights(42).count(),0,'Handled versions survive fresh display');
 // New producer update re-arms only changed columns. Rejected/canceled sends do not handle it.
 version=4;fields={...fields,review:4};snapshotId='2'.repeat(64);await refreshCore();await refreshPanel();assert.equal(await highlights(42).count(),1);
 replyState='rejected';await act();assert.equal(acks.length,2);assert.equal(await highlights(42).count(),1);submission=null;await refreshCore();replyState='accepted';
 const confirm=waitForPrConfirmation(page),clicked=page.locator('.project-pr-data-row[data-pr-number="42"] + .project-pr-action-row [data-pr-action=commit-push]').click();await(await confirm).dismiss();await clicked;assert.equal(acks.length,2);
 // An old accepted action never clears a newer export, even when values match.
 hold=true;release=null;const sending=act();while(!release)await new Promise(resolve=>setTimeout(resolve,5));version=5;fields={...fields,review:5};snapshotId='3'.repeat(64);release();await sending;
 assert.equal(acks.length,3);assert.equal(handled.get(42),3);await refreshPanel();assert.equal(await highlights(42).count(),1);
 ackFails=true;const sentBefore=sends.length;await act();assert.equal(sends.length,sentBefore+1);assert.equal(await highlights(42).count(),1);await refreshCore();assert.equal(sends.length,sentBefore+1,'Failed ack never retries prompt');ackFails=false;
 await act();assert.equal(await highlights(42).count(),0);assert.equal(handled.get(42),5);
 // Uncertain delivery never generates an action acknowledgment.
 uncertain=true;const beforeUnknown=acks.length;await act(43);assert.equal(acks.length,beforeUnknown);assert.equal(await highlights(43).count(),1);uncertain=false;submission=null;await refreshCore();
 // Producer waiting-only metadata suppresses presentation, never action/history watermarks.
 version=6;fields={...fields,review:6,my_review:6,ci:6};snapshotId='4'.repeat(64);attention=[];
 const beforeAttention={acks:acks.length,sends:sends.length,handled:[...handled]};
 await refreshCore();await refreshPanel();
 assert.equal(await highlights(42).count(),0);assert.equal(await highlights(43).count(),0);
 assert.equal(await button.getAttribute('data-updated'),'false');assert.deepEqual(await sidebarCounts.evaluateAll(nodes=>nodes.map(n=>n.dataset.updated)),['false','false']);
 assert.equal(await row(42).locator('[data-label=Review]').textContent(),'changes 0/1','Harken does not reinterpret labels to override the producer');
 attention=['my_review'];await refreshCore();await refreshPanel();
 assert.equal(await highlights(42).count(),1);assert.equal(await row(42).locator('[data-label="My Review"] .project-field-updated').count(),1);
 assert.equal(await button.getAttribute('data-updated'),'true');assert.deepEqual(await sidebarCounts.evaluateAll(nodes=>nodes.map(n=>n.dataset.updated)),['true','true']);
 attention=[];await refreshCore();await refreshPanel();assert.equal(await highlights(42).count(),0);
 attention=undefined;await refreshCore();await refreshPanel();assert.equal(await highlights(42).count(),3,'Legacy unknown attention keeps existing highlights');
 for(const invalid of [null,false,'review',['title'],['review','review']]){attention=invalid;await refreshPanel();assert.equal(await highlights(42).count(),3,'Malformed attention cannot hide field updates');}
 assert.equal(acks.length,beforeAttention.acks);assert.equal(sends.length,beforeAttention.sends);assert.deepEqual([...handled],beforeAttention.handled,'Attention changes never acknowledge');
 assert.equal(await page.locator('#prompt').inputValue(),'Preserve unsent draft');
 assert.deepEqual(errors,[]);await context.close();console.log('PASS: producer attention filters field/header/sidebar yellow, preserves raw labels/history and action-only acknowledgments, isolates newer/other PRs, preserves drafts and never retries ('+(native?'native':width<=650?'phone':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-action-ack-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{width:390},{native:true}])await scenario(browser,base,options);}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}})().catch(error=>{console.error(error);process.exitCode=1;});
