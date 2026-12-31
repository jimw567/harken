'use strict';
// Synthetic status, speech and Tauri only; no live CLI, microphone or services.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64);
async function scenario(browser,base,{native=false,mobile=false}={}){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],posts=[],nativeSpeech=[];
 let status='working',messages=[{id:'old',role:'assistant',text:'Historical answer'}],fail=false;
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{
  window.statusNow=1000;Object.defineProperty(performance,'now',{value:()=>window.statusNow});
  window.statusSpeech=[];window.micOpens=0;window.failStatusSpeech=false;
  window.SpeechSynthesisUtterance=class{constructor(text){this.text=text;}};
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{localService:true,lang:'en-US',name:'Fixture',voiceURI:'fixture'}],addEventListener(){},resume(){},cancel(){},speak(u){
   window.statusSpeech.push(u);if(window.failStatusSpeech)throw Error('Blocked fixture');u.onstart?.();
  }}});
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{window.micOpens++;throw Error('No microphone expected');}});
 });
 function read(url){const p=new URL(url,base).pathname;
  if(p==='/api/health')return{server_version:'0.5.0',protocol_version:1};
  if(p==='/api/threads')return{threads:[{id,title:'Work fixture',project:'/fixture',cli:'claude',status},{id:other,title:'Other',project:'/other',cli:'claude',status:'idle'}]};
  if(p==='/api/submission')return{submission:null};
  if(p==='/api/dictation/providers')return{providers:[{id:'local',configured:true,local:true,has_cost:false}]};
  return{messages};
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{
  if(command==='app_info')return{version:'0.5.0',protocol_version:1};if(command==='connect')return{};
  if(command==='native_voices')return{voices:[{name:'Fixture system voice',lang:'en-US'}]};
  if(command==='native_stt_status')throw Error('Not configured');
  if(command==='get_json'){if(fail)throw Error('Fixture disconnected');return read(args.path);}
  if(command==='native_speak')return new Promise(resolve=>nativeSpeech.push({text:args.text,resolve}));
  if(command==='native_speak_stop')return{};
  throw Error('Unexpected IPC '+command);
 });await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',route=>{
  if(route.request().method()!=='GET'){posts.push(route.request().url());return route.fulfill({json:{}});}
  if(fail)return route.abort();return route.fulfill({json:read(route.request().url())});
 });
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);
 await page.waitForFunction(()=>!busy&&statusReady.has(selected)&&dictProviders.length);
 if(native)await page.waitForFunction(()=>nativeVoiceList.length===1);
 async function refresh(ms=0){await page.waitForFunction(()=>!busy);await page.evaluate(ms=>{window.statusNow+=ms;return refresh();},ms);}
 async function arm(){await page.evaluate(()=>{handsfree=true;voiceThread=selected;voiceEpoch++;voiceNeedsReady=true;setAutoRead(true);});await refresh();}
 async function texts(){return native?nativeSpeech.map(s=>s.text):page.evaluate(()=>window.statusSpeech.map(s=>s.text));}
 async function finish(index=-1){if(native){nativeSpeech.at(index).resolve({ok:true});}else await page.evaluate(index=>window.statusSpeech.at(index).onend?.(),index);await page.waitForFunction(()=>!voiceCuePending&&!speaking);}
 const working='Harken status: the CLI still reports working.';
 const blocked='Harken status: the CLI reports that it needs attention. Check the terminal.';
 await arm();await refresh(29999);assert.deepEqual(await texts(),[],'No early cue');
 await refresh(1);assert.deepEqual(await texts(),[working]);
 assert.equal(await page.evaluate(()=>voiceCueKind),'work-status');
 assert.equal(await page.evaluate(()=>window.micOpens),0);await finish();
 await refresh(59999);assert.equal((await texts()).length,1,'Rate limited');
 await refresh(1);assert.deepEqual(await texts(),[working,working]);await finish();
 // No real answer may be interrupted by reassurance, and it resets silence.
 messages.push({id:'answer',role:'assistant',text:'Actual response prose'});await refresh(60000);
 assert.equal((await texts()).at(-1),'Actual response prose');assert.equal((await texts()).length,3);
 await refresh(60000);assert.equal((await texts()).length,3,'No cue over response playback');
 // Playback ends between polls, not at the last speaking sample.
 await page.evaluate(()=>window.statusNow+=2900);await finish();
 await refresh(27100);assert.equal((await texts()).length,3,'Last speaking poll is not silence start');
 await refresh(2899);assert.equal((await texts()).length,3,'Full 30 seconds required after actual playback end');
 await refresh(1);assert.equal((await texts()).at(-1),working);
 // Actual response preempts a held cue; late completion cannot resume capture.
 const oldCue=(await texts()).length-1;
 messages.push({id:'answer2',role:'assistant',text:'Priority response'});await refresh();
 assert.equal((await texts()).at(-1),'Priority response');
 if(native)nativeSpeech[oldCue].resolve({stopped:true});else await page.evaluate(i=>window.statusSpeech[i].onend?.(),oldCue);
 await page.waitForTimeout(20);assert.equal(await page.evaluate(()=>speaking),true);assert.equal(await page.evaluate(()=>window.micOpens),0);await finish();
 status='blocked';await refresh(60000);assert.equal((await texts()).at(-1),blocked);await finish();
 const blockedCount=(await texts()).length;await refresh(180000);assert.equal((await texts()).length,blockedCount,'Attention cue only once per continuous blocked period');
 // No status speech from stale/unverified samples, hidden pages or failed polls.
 await page.evaluate(()=>{observeVoiceWorkStatus(threads.find(t=>t.id===selected),performance.now()-11000);});
 assert.equal(await page.evaluate(()=>voiceWorkStatus),null);
 status='working';await refresh();await page.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'hidden'});});
 await refresh(60000);assert.equal((await texts()).length,blockedCount);await page.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=> 'visible'});});
 await refresh();await refresh(30000);assert.equal((await texts()).at(-1),working);
 // Stop invalidates a late status callback, never sends, and clears scheduling.
 await page.evaluate(()=>stopHandsfree());if(native)nativeSpeech.at(-1).resolve({stopped:true});else await page.evaluate(()=>window.statusSpeech.at(-1).onend?.());
 await refresh(180000);const stoppedCount=(await texts()).length;assert.equal(await page.evaluate(()=>voiceWorkStatus),null);
 await arm();await refresh(30000);assert.equal((await texts()).length,stoppedCount+1);await finish();
 await page.evaluate(id=>selectThread(id),other);await page.waitForFunction(()=>!busy);await refresh(180000);
 assert.equal((await texts()).length,stoppedCount+1,'Thread switch never speaks old status');
 await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy);await arm();
 fail=true;await refresh(30000);assert.deepEqual((await texts()).slice(stoppedCount+1),['Connection lost'],'Failed poll never says still working');assert.equal(await page.evaluate(()=>handsfree),true);
 await finish();await refresh(30000);await refresh(30000);assert.equal((await texts()).length,stoppedCount+2,'A continuing outage is announced once, with no work status');
 fail=false;await refresh();assert.equal((await texts()).at(-1),'Reconnected.');await finish();
 await refresh();await refresh(30000);assert.equal((await texts()).at(-1),working,'Work status returns after the connection');await finish();
 await page.evaluate(()=>stopHandsfree());
 if(!native){
  await arm();await page.evaluate(()=>window.failStatusSpeech=true);
  const feedback=await page.locator('#voice-feedback').textContent();await refresh(30000);
  assert.equal(await page.locator('#voice-readiness').innerText(),working);
  const count=(await texts()).length;await refresh();await refresh(1000);assert.equal((await texts()).length,count,'Failed audio not retried each poll');
  assert.equal(await page.locator('#voice-feedback').textContent(),feedback,'No warning for optional status speech');
  await page.evaluate(()=>{window.failStatusSpeech=false;stopHandsfree();});
 }
 assert.equal(posts.length,0,'Status announcements never mutate the CLI');
 assert.equal(await page.locator('.sent-prompt').count(),0,'No invented user history');
 assert.equal(await page.locator('article.assistant').count(),3,'Status cues are not assistant messages');
 assert.equal(await page.evaluate(()=>window.micOpens),0,'Status speech never starts capture');
 assert.deepEqual(errors,[]);await page.close();console.log('PASS: quiet-work status cues, freshness, cadence, response priority, cancellation and no input ('+(native?'native system voice':mobile?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-work-status-'));let browser;try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base);await scenario(browser,base,{mobile:true});await scenario(browser,base,{native:true});}finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
