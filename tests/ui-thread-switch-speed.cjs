'use strict';
// Delayed synthetic GETs only; no real CLI input, credentials, or network services.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),first='a'.repeat(64),second='b'.repeat(64);
async function scenario(browser,base,{native=false,width=1280}={}){
 const page=await browser.newPage({viewport:{width,height:844}}),errors=[],writes=[],reads=[];
 let holdStatus=null,releaseStatus=null,holdMessages=null,releaseMessages=null;
 let failOld=false,heldListing=false,releaseListing=null,statusReceipt=null,failStatus=false;
 const rows=[{id:first,number:1,title:'Fast first',project:'/fixture/first',server:'fixture',cli:'claude',status:'idle'},
 {id:second,number:2,title:'Fast second',project:'/fixture/second',server:'fixture',cli:'claude',status:'idle'}];
 page.on('pageerror',e=>errors.push(e.message));
 async function read(endpoint){
  const url=new URL(endpoint,base),p=url.pathname,id=url.searchParams.get('thread');reads.push({p,id});
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads'){if(heldListing){heldListing=false;await new Promise(resolve=>releaseListing=resolve);}return{threads:rows};}
  if(p==='/api/submission'){
   if(id===holdStatus){holdStatus=null;await new Promise(resolve=>releaseStatus=resolve);if(failOld)throw Error('Old thread failed');}
   if(failStatus)throw Error('Status unavailable');
   return{submission:statusReceipt};
  }
  if(p==='/api/messages'){
   if(id===holdMessages){holdMessages=null;await new Promise(resolve=>releaseMessages=resolve);}
   return{messages:[{id:'answer-'+id,role:'assistant',text:'Saved answer '+(id===first?'one':'two')}]};
  }
  if(p==='/api/dictation/providers')return{providers:[]};
  return{options:[]};
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Not configured');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);writes.push(command);throw Error('No mutations');});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',async route=>{const req=route.request();if(req.method()!=='GET'){writes.push(req.method());return route.abort();}try{return await route.fulfill({json:await read(req.url())});}catch{return route.fulfill({status:503,json:{error:'Old thread failed'}});}});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length&&!busy);
 const choose=async id=>{await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));};
 const waitRelease=async fn=>{const until=Date.now()+4000;while(!fn()){if(Date.now()>until)throw Error('Fixture request never reached hold');await new Promise(resolve=>setTimeout(resolve,5));}};
 await choose(first);await page.locator('#prompt').fill('Keep first draft');
 await choose(second);await page.locator('#prompt').fill('Keep second draft');
 // Warm history is shown synchronously, even while fresh verification is held.
 heldListing=true;const start=Date.now();await page.evaluate(id=>selectThread(id),first);
 assert.equal(await page.locator('#title').textContent(),'Fast first','Selected title changes immediately');
 assert.match(await page.locator('#messages').textContent(),/Saved answer one/,'Previously viewed history renders before listing finishes');
 assert.equal(await page.locator('#prompt').inputValue(),'Keep first draft');
 assert.equal(await page.locator('#send-button').isDisabled(),true,'Cached history cannot grant fresh send readiness');
 assert.equal(await page.locator('#messages .read-aloud').isDisabled(),true,'Cached output cannot speak before verification');
 await page.evaluate(()=>{window.cacheSpeakCalls=[];window.originalSpeakText=speakText;speakText=(...args)=>window.cacheSpeakCalls.push(args[0]);window.cachedReadButton=document.querySelector('#messages .read-aloud');window.cachedReadButton.onclick();});
 assert.deepEqual(await page.evaluate(()=>window.cacheSpeakCalls),[],'Programmatic callback also rejects unverified cache');
 const immediateMs=Date.now()-start;
 await waitRelease(()=>releaseListing);releaseListing();await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 assert.equal(await page.locator('#messages .read-aloud').isEnabled(),true,'Unchanged fresh content enables existing Read aloud control');
 await page.locator('#messages .read-aloud').click();
 assert.deepEqual(await page.evaluate(()=>window.cacheSpeakCalls),['Saved answer one']);
 await page.evaluate(()=>{speakText=window.originalSpeakText;});
 // Message fetch starts without waiting for the receipt/status request.
 holdStatus=second;releaseStatus=null;const beforeReads=reads.length;await page.evaluate(id=>selectThread(id),second);
 await waitRelease(()=>releaseStatus);
 await page.evaluate(()=>{window.originalSpeakText=speakText;speakText=(...args)=>window.cacheSpeakCalls.push(args[0]);window.cachedReadButton.disabled=false;window.cachedReadButton.onclick();speakText=window.originalSpeakText;});
 assert.deepEqual(await page.evaluate(()=>window.cacheSpeakCalls),['Saved answer one'],'Detached old-thread control cannot speak after navigation');
 await page.waitForTimeout(100);
 assert(reads.slice(beforeReads).some(r=>r.p==='/api/messages'&&r.id===second),'Message GET overlaps pending status GET');
 releaseStatus();await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 // A switch while an older poll waits starts its own refresh immediately when
 // that poll retires, without needing a three-second interval/focus event.
 holdMessages=second;releaseMessages=null;await page.evaluate(()=>{void refresh();});await waitRelease(()=>releaseMessages);
 const turnReads=reads.length;
 await page.evaluate(id=>selectThread(id),first);assert.match(await page.locator('#messages').textContent(),/Saved answer one/);
 releaseMessages();
 await page.waitForFunction(()=>!busy&&statusReady.has(selected),null,{timeout:2000});
 assert(reads.slice(turnReads).some(r=>r.p==='/api/messages'&&r.id===first),'Switch is not lost behind in-flight poll');
 assert.doesNotMatch(await page.locator('#messages').textContent(),/Saved answer two/,'Old-thread output cannot replace selected history');
 // Stale status failures must not disconnect the destination or clear its draft.
 holdStatus=first;releaseStatus=null;failOld=true;await page.evaluate(()=>{void refresh();});await waitRelease(()=>releaseStatus);
 await page.evaluate(id=>selectThread(id),second);releaseStatus();
 await page.waitForFunction(()=>!busy&&statusReady.has(selected),null,{timeout:2000});
 assert.equal(await page.evaluate(()=>connectionReady),true);assert.equal(await page.locator('#prompt').inputValue(),'Keep second draft');
 assert.match(await page.locator('#messages').textContent(),/Saved answer two/);failOld=false;
 // Repeated A -> B -> A navigation rejects older A responses by selection epoch.
 holdMessages=second;releaseMessages=null;await page.evaluate(()=>{void refresh();});await waitRelease(()=>releaseMessages);
 await page.evaluate(ids=>{selectThread(ids[0]);selectThread(ids[1]);},[first,second]);releaseMessages();
 await page.waitForFunction(()=>!busy&&statusReady.has(selected),null,{timeout:2000});
 assert.equal(await page.locator('#title').textContent(),'Fast second');assert.match(await page.locator('#messages').textContent(),/Saved answer two/);
 // An already-ready poll applies another client's pending receipt before a
 // slow message read completes, rather than leaving Send armed behind it.
 for(const state of ['unknown','submitted']){
  holdMessages=second;releaseMessages=null;statusReceipt={thread:second,request_id:'peer-'+state,state};
  await page.evaluate(()=>{void refresh();});await waitRelease(()=>releaseMessages);
  await page.waitForFunction(state=>submissions.get(selected)?.state===state,state,{timeout:1500});
  assert.equal(await page.locator('#send-button').isDisabled(),true,'Pending '+state+' immediately disarms Send');
  assert.equal(await page.evaluate(()=>busy),true,'Receipt is applied while message read still waits');
  releaseMessages();await page.waitForFunction(()=>!busy);
  statusReceipt=null;await page.evaluate(()=>{submissions.delete(selected);save('submission',selected,null);});
  await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 }
 holdMessages=second;releaseMessages=null;failStatus=true;await page.evaluate(()=>{void refresh();});await waitRelease(()=>releaseMessages);
 await page.waitForFunction(()=>!connectionReady,null,{timeout:1500});
 assert.equal(await page.locator('#send-button').isDisabled(),true,'Status failure blocks without waiting for transcript');
 releaseMessages();failStatus=false;await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 const cacheChecks=await page.evaluate(()=>{
  const endpoint=scope(),generation=connectionGeneration;
  const before=document.getElementById('messages').textContent;
  const other={...threads[0],id:'f'.repeat(64)};
  cacheConversation(endpoint+':'+(generation-1)+':'+other.id,{messages:[{role:'assistant',text:'Wrong generation'}]});
  showCachedConversation(other);
  const isolated=document.getElementById('messages').textContent===before;
  for(let index=0;index<12;index++)cacheConversation('capacity:'+index,{messages:[{role:'assistant',text:'Entry '+index}]});
  const boundedCount=conversationCache.size<=8;
  cacheConversation('oversized',{messages:[{role:'assistant',text:'x'.repeat(5*1024*1024)}]});
  const oversized=!conversationCache.has('oversized'),boundedBytes=conversationCacheBytes<=8*1024*1024;
  clearConnectionView();
  return{isolated,boundedCount,oversized,boundedBytes,cleared:conversationCache.size===0&&conversationCacheBytes===0};
 });
 assert.deepEqual(cacheChecks,{isolated:true,boundedCount:true,oversized:true,boundedBytes:true,cleared:true});
 assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
 console.log('PASS: immediate warm history ('+immediateMs+'ms), parallel reads, pending-switch refresh, stale failure/ABA guards and draft isolation ('+(native?'native bridge':width<=650?'mobile':'browser')+')');
 await page.close();
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-switch-speed-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{width:390},{native:true}])await scenario(browser,base,options);}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}})().catch(error=>{console.error(error);process.exitCode=1;});
