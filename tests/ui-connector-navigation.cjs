'use strict';
// Event-driven local snapshot reads only: no forge, real CLI, or external writes.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),first='a'.repeat(64),same='b'.repeat(64),other='d'.repeat(64),generation='e'.repeat(32),repo='forge.example/team/project';
async function scenario(browser,base,{native=false,width=1280}={}){
 const context=await browser.newContext({viewport:{width,height:844}}),page=await context.newPage(),errors=[],reads=[],writes=[];
 let version=1,seen=0,review='pending 0/1',held=false,release=null;
 const rows=[{id:first,project:'/fixture/project',title:'First'},{id:same,project:'/fixture/project',title:'Same project'},{id:other,project:'/fixture/other',title:'Other project'}].map((r,i)=>({...r,number:i+1,server:'fixture',cli:'claude',status:'idle'}));
 page.on('pageerror',e=>errors.push(e.message));
 function snapshot(thread){
  if(thread===other)return{repository:'forge.example/team/other',status:'ok',stale:false,truncated:false,snapshot_id:'f'.repeat(64),items:[]};
  return{repository:repo,status:'ok',stale:false,truncated:false,snapshot_id:String(version).repeat(64),updated_at:'2026-12-21T00:00:00Z',change_tracking:{generation,version},seen_version:seen,update_unseen:version>seen,items:[{number:5,url:'https://'+repo+'/pull/5',title:'Synthetic PR',author:'contributor',base:'main',state:'OPEN',review,my_review:'-',ci:'-',viewer_is_author:true,field_versions:{review:version},updated_fields:version>seen?['review']:[]}]};
 }
 async function read(endpoint){
  const url=new URL(endpoint,base),p=url.pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{threads:rows,project_prs_enabled:true,project_pr_updates:Object.fromEntries(['/fixture/project'].map(project=>[project,{repository:repo,generation,version,unseen:version>seen}]))};
  if(p==='/api/project-prs'){
   const thread=url.searchParams.get('thread');reads.push(thread);const data=snapshot(thread);
   if(held){held=false;await new Promise(resolve=>release=resolve);}return data;
  }
  if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[]};return{messages:[]};
 }
 function acknowledge(payload){
  writes.push(payload);assert.notEqual(payload.thread,other);assert.equal(payload.version,version);assert.equal(payload.generation,generation);seen=Math.max(seen,payload.version);
  return{repository:repo,change_tracking:{generation,version},seen_version:seen,update_unseen:false};
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);if(command==='project_prs_seen')return acknowledge(args.payload);throw Error('Unexpected mutation '+command);});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',async route=>{const req=route.request();if(req.method()==='GET')return route.fulfill({json:await read(req.url())});assert.equal(new URL(req.url()).pathname,'/api/project-prs/seen');return route.fulfill({json:acknowledge(req.postDataJSON())});});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length===3&&!busy);
 const choose=async id=>{await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected)&&!projectPrsRequest);};
 const refresh=async()=>{await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);};
 const open=async()=>{await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);};
 const reviewCell=page.locator('.project-pr-data-row td[data-label=Review]');
 await choose(first);await choose(other);await choose(first);assert.equal(reads.length,0,'Closed-panel thread switches never fetch snapshots');
 await page.locator('#prompt').fill('Preserve this draft');await open();
 assert.equal(reads.length,1);assert.match(await reviewCell.textContent(),/pending 0\/1/);assert.equal(seen,0,'Navigation views do not acknowledge producer updates');
 // A newer producer marker may highlight the header, but never reload the open rows.
 version=2;review='approved 1/1';const beforePoll=reads.length;
 await refresh();await refresh();assert.equal(reads.length,beforePoll,'Ordinary polls do not refresh open table');
 assert.match(await reviewCell.textContent(),/pending 0\/1/);assert.equal(await page.locator('#project-prs-toggle').getAttribute('data-updated'),'true');
 if(width<=650){
  await choose(same);assert.equal(await page.evaluate(()=>projectPrsIsOpen()),false,'Phone switch closes dialog');assert.equal(reads.length,beforePoll,'Closed destination waits until open');
  await open();assert.equal(reads.length,beforePoll+1);
 }else{
  await choose(same);assert.equal(await page.evaluate(()=>projectPrsIsOpen()),true);assert.equal(reads.length,beforePoll+1,'Same-project thread switch reads one fresh snapshot');
 }
 assert.match(await reviewCell.textContent(),/approved 1\/1/);assert.equal(await reviewCell.locator('.project-field-updated').count(),1);assert.equal(writes.length,0,'Thread switching never clears status');
 assert.equal(await page.locator('#prompt').inputValue(),'','Destination draft remains separate');
 const beforeSame=reads.length;await choose(same);assert.equal(reads.length,beforeSame,'Reselecting current thread is not a refresh event');
 await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);assert.equal(reads.length,beforeSame+1,'Manual refresh remains supported');assert.equal(await reviewCell.locator('.project-field-updated').count(),1,'Manual refresh does not clear status');
 if(width<=650){
  await choose(first);assert.equal(await page.evaluate(()=>projectPrsIsOpen()),false);await open();
 }else{
  // Hold an old-thread read, then switch projects. Late data must not replace
  // the destination or acknowledge an unseen old snapshot.
  held=true;release=null;await page.locator('#project-prs-refresh').click();while(!release)await new Promise(resolve=>setTimeout(resolve,5));
  await choose(other);assert.equal(await page.locator('#project-prs-repo').textContent(),'forge.example/team/other');const beforeLate=writes.length;release();await refresh();
  assert.equal(await page.locator('#project-prs-repo').textContent(),'forge.example/team/other');assert.equal(writes.length,beforeLate,'Late old view cannot acknowledge after switch');
  await choose(first);assert.equal(reads.at(-1),first);
 }
 assert.equal(await page.locator('#prompt').inputValue(),'Preserve this draft');
 assert.deepEqual(writes,[],'No action buttons were used, so no acknowledgments are allowed');assert.deepEqual(errors,[]);await context.close();console.log('PASS: event-driven connector refresh on distinct thread switches, same-project updates, no poll/reselect refresh, hidden-panel and stale-response guards ('+(native?'native':width<=650?'phone':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const file=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-connector-nav-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{width:390},{native:true}])await scenario(browser,base,options);}finally{if(browser)await browser.close();await new Promise(r=>server.close(r));fs.rmSync(home,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exitCode=1;});
