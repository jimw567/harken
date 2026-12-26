'use strict';
// Actual repository UI, synthetic APIs only; never invokes a real model or CLI.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64);
const before='2026-12-01T00:00:00.000Z',commandAt='2026-12-01T00:00:10.000Z',after='2026-12-01T00:00:20.000Z';
async function scenario(browser,base,width,native,cli){
 const page=await browser.newPage({viewport:{width,height:950}}),errors=[],writes=[];
 let submission=null,replyMode='accepted',held=null,release=null,model='fixture-old',stamp=before;
 let messages=[{id:'old',role:'assistant',text:'Previous response',timestamp:before}],project='/fixture',pendingMessages=null,releaseMessages=null;
 const source=cli==='claude'?'last-assistant-response':'last-turn-context';
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{const original=window.setInterval;window.setInterval=(fn,...args)=>fn.name==='refresh'?0:original(fn,...args);});
 async function read(endpoint){const u=new URL(endpoint,base),p=u.pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{threads:[{id,title:'Model request fixture',project,server:'fixture',pane:'p1',cli,status:'idle',codex_send:true,capabilities:{structured_messages:true,change_model:true,commands:[]}},{id:other,title:'Other thread',project:'/other',server:'fixture',pane:'p2',cli:'claude',status:'idle'}]};
  if(p==='/api/submission')return{submission:u.searchParams.get('thread')===id?submission:null};
  if(p==='/api/models')return{options:[{model:'fixture-old',label:'Old model'},{model:'fixture-next',label:'Next model'}]};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/messages'){
   const data={messages:structuredClone(messages),model,model_timestamp:stamp,model_source:source,...(cli==='codex'?{structured_messages:true,turn:{id:'fixture-turn',complete:true,user_ids:[]}}:{})};
   if(pendingMessages){pendingMessages=false;await new Promise(r=>releaseMessages=r);}
   return data;
  }
  return{messages:[]};
 }
 async function write(payload){
  writes.push(payload);assert.equal(payload.thread,id);assert.equal(payload.model,'fixture-next');
  if(replyMode==='failure')throw Error('Synthetic delivery failure');
  submission={thread:id,request_id:payload.request_id,requested_model:payload.model,state:replyMode==='rejected'?'rejected':'accepted',detail:replyMode==='rejected'?'Native session changed; nothing sent.':'Forwarded',model_change_state:'unverified'};
  const value={submission:structuredClone(submission)};
  if(replyMode==='held'){held=true;await new Promise(r=>release=r);}
  return value;
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(c,a)=>{
  if(c==='native_stt_status'||c==='native_voices')throw Error('Outside fixture');
  if(c==='app_info')return{version:'0.4.0',protocol_version:1};if(c==='connect')return{};
  if(c==='get_json')return read(a.path);
  if(c==='model_select')return write({thread:a.thread,request_id:a.requestId,model:a.model});
  if(c==='disconnect')return{};
  throw Error('Unexpected native operation '+c);
 });await page.addInitScript(()=>window.__TAURI__={core:{invoke:(c,a)=>window.fixtureInvoke(c,a)}});}
 await page.route('**/api/**',async route=>{
  const req=route.request();if(req.method()==='GET')return route.fulfill({json:await read(req.url())});
  assert.equal(new URL(req.url()).pathname,'/api/model','No send/retry/other mutation');
  try{return await route.fulfill({json:await write(req.postDataJSON())});}catch{return route.abort();}
 });
 async function refresh(){await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);}
 async function request(){await page.evaluate(()=>selectModel('fixture-next'));assert.equal(await page.locator('#prompt').inputValue(),'Keep this draft');}
 async function label(){return page.locator('#model-label').textContent();}
 async function reset(){
  submission=null;replyMode='accepted';model='fixture-old';stamp=before;
  messages=[{id:'old',role:'assistant',text:'Previous response',timestamp:before}];
  await page.evaluate(()=>{modelChanges.clear();submissions.clear();save('submission',selected,null);});await refresh();
 }
 function observe(){
  submission={...submission,state:'observed',observed_uuid:'command-'+writes.length};
  messages.push({id:submission.observed_uuid,role:'system',kind:'command',text:'/model fixture-next',timestamp:commandAt});
 }
 try{
  await page.goto(base+'/#token=fixture');
  if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
  await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
  await page.locator('#prompt').fill('Keep this draft');
  // Picker click creates the same request as the composer /model route.
  await page.locator('#model-trigger').click();await page.waitForFunction(()=>modelCatalogs.get(selected)?.options?.length===2);
  await page.locator('.model-choice').filter({hasText:'Next model'}).click();assert.equal(writes.length,0,'Picker choice is not a model-change confirmation');
  await page.locator('#picker-apply').click();await page.waitForFunction(()=>!switchingModel);
  assert.equal(await label(),'fixture-next (requested)');await page.evaluate(()=>closePicker(false));
  observe();await refresh();assert.equal(await label(),'fixture-next (requested)','Command receipt alone is not response usage');
  model='fixture-next';stamp=before;await refresh();assert.equal(await label(),'fixture-next (requested)','An old matching model is not a new response');
  stamp='invalid';await refresh();assert.equal(await label(),'fixture-next (requested)','Malformed timestamp never resolves a request');
  if(cli==='codex')submission={...submission,model_change_state:'confirmed'};
  stamp=after;messages.push({id:'new',role:'assistant',text:'New response',timestamp:after});await refresh();
  assert.equal(await label(),'Next model','Fresh response removes requested/confirmed suffix');
  assert.match(await page.locator('#picker-status').textContent(),/Last response used fixture-next/);
  await refresh();assert.equal(await label(),'Next model','Repeated observed receipt cannot rearm settled state');
  await page.reload();
  if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
  await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
  assert.equal(await page.evaluate(id=>modelChanges.has(id),id),false,'Historical confirmed receipt cannot recreate a marker after reload');
  assert.doesNotMatch(await label(),/requested|confirmed/);assert.equal(await page.locator('#prompt').inputValue(),'Keep this draft');
  await page.evaluate(()=>loadModelCatalog());
  assert.equal(writes.length,1,'Refresh/reload never resends a model change');
  await page.screenshot({path:path.join(process.env.TEST_OUTPUT_DIR||os.tmpdir(),'model-settled-'+width+'-'+cli+'-'+native+'.png')});
  // A post-command response from another model clears the pending label honestly.
  await reset();await request();observe();if(cli==='codex')submission={...submission,model_change_state:'confirmed'};
  model='fixture-old';stamp=after;messages.push({id:'override',role:'assistant',text:'Response with another model',timestamp:after});await refresh();
  assert.equal(await label(),'Old model');assert.match(await page.locator('#picker-status').textContent(),/not the requested fixture-next/);
  // Rejection is terminal, while delivery uncertainty is not success.
  await reset();replyMode='rejected';await request();assert.equal(await label(),'Old model');assert.match(await page.locator('#picker-status').textContent(),/rejected/);
  await reset();replyMode='failure';await request();assert.equal(await label(),'fixture-next (unconfirmed)');
  assert.match(await page.locator('#picker-status').textContent(),/No automatic retry/);const count=writes.length;
  await refresh();assert.equal(writes.length,count);assert.match(await label(),/unconfirmed/);
  // A discarded receipt must not be mistaken for native rejection or success.
  await reset();await request();submission={...submission,state:'discarded',detail:'Receipt expired; delivery unproven'};await refresh();assert.match(await label(),/unconfirmed/);
  // Poll/POST order cannot resurrect the requested suffix after usage was seen.
  await reset();replyMode='held';await page.evaluate(()=>{void selectModel('fixture-next');});
  for(let n=0;!held&&n<1000;n++)await new Promise(r=>setTimeout(r,2));assert(held);
  observe();if(cli==='codex')submission={...submission,model_change_state:'confirmed'};
  model='fixture-next';stamp=after;messages.push({id:'racing',role:'assistant',text:'Response before POST returns',timestamp:after});await refresh();
  assert.equal(await label(),'Next model');release();await page.waitForFunction(()=>!switchingModel);assert.equal(await label(),'Next model');
  assert.equal(await page.evaluate(()=>submissions.get(selected).state),'observed','Late POST cannot regress an observed receipt to accepted');
  // A later response with no observed command is insufficient for Claude.
  if(cli==='claude'){
   await reset();await request();model='fixture-next';stamp=after;messages.push({id:'unpaired',role:'assistant',text:'No command provenance',timestamp:after});await refresh();
   assert.match(await label(),/requested/);
   observe();await refresh();assert.equal(await label(),'Next model');
  }
  // Server request time settles hidden/missing command envelopes without using
  // the phone clock; later different-model responses also resolve uncertainty.
  await reset();await request();submission={...submission,requested_model_at:Date.parse(commandAt)/1000};
  model='fixture-next';stamp=before;await refresh();assert.match(await label(),/requested/);
  stamp=after;messages.push({id:'native-hidden',role:'assistant',text:'Response after hidden model command',timestamp:after});await refresh();assert.equal(await label(),'Next model');
  await reset();await request();submission={...submission,requested_model_at:Date.parse(commandAt)/1000,state:'discarded'};
  model='fixture-old';stamp=after;messages.push({id:'native-override',role:'assistant',text:'Later response despite unknown command delivery',timestamp:after});await refresh();
  assert.equal(await label(),'Old model');assert.match(await page.locator('#picker-status').textContent(),/not the requested/);
  // A settings receipt alone confirms Codex selection, not any response's usage.
  if(cli==='codex'){
   await reset();await request();submission={...submission,state:'observed',model_change_state:'confirmed',observed_uuid:'settings-confirmed'};await refresh();
   assert.equal(await label(),'fixture-next (confirmed)');await refresh();assert.equal(await label(),'fixture-next (confirmed)');
  }
  // Other-thread responses/late navigation cannot settle or retarget this request.
  await reset();await request();pendingMessages=true;await page.evaluate(()=>{void refresh();});
  for(let n=0;!releaseMessages&&n<1000;n++)await new Promise(r=>setTimeout(r,2));assert(releaseMessages);
  await page.evaluate(other=>selectThread(other),other);releaseMessages();await page.waitForFunction(()=>!busy);
  assert.equal(await page.evaluate(id=>modelChanges.get(id).settled===true,id),false);
  await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));assert.equal(await label(),'fixture-next (requested)');
  project='/replaced-fixture';await refresh();assert.equal(await page.evaluate(id=>modelChanges.has(id),id),false,'Binding replacement drops prior request presentation');
  assert.deepEqual(errors,[]);console.log('PASS: model request auto-settlement, response/receipt freshness, mismatch, reject, uncertainty, races and binding ('+width+', '+(native?'mock-native':'browser')+', '+cli+')');
 }finally{await page.close();}
}
(async()=>{
 const server=http.createServer((req,res)=>{const file=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','code-viewer.js','style.css','vendor/marked.js','vendor/purify.js','vendor/highlight.js','vendor/highlight.css'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-model-settlement-'));let browser;
 try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;
  for(const cli of ['claude','codex']){await scenario(browser,base,1280,false,cli);await scenario(browser,base,390,false,cli);await scenario(browser,base,1280,true,cli);}
 }finally{if(browser)await browser.close();await new Promise(r=>server.close(r));fs.rmSync(home,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
