'use strict';
// Synthetic browser wake locks/media only. No device settings or live services.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64);
async function scenario(browser,base,mobile){
 const context=await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1280,height:900},isMobile:mobile,hasTouch:mobile}),page=await context.newPage(),errors=[],writes=[];
 page.on('pageerror',error=>errors.push(error.message));
 await context.addInitScript(()=>{
  window.fixtureVisibility='visible';window.wakeRequests=[];window.wakeLocks=[];window.wakeMode='ok';window.micFail=false;
  Object.defineProperty(document,'visibilityState',{get:()=>window.fixtureVisibility,configurable:true});
  window.fixtureWakeLock={request:async type=>{
   window.wakeRequests.push(type);
   const mode=window.wakeMode;
   if(mode==='denied')throw new DOMException('Fixture rejection','NotAllowedError');
   if(mode==='held')await new Promise(resolve=>window.resolveWake=resolve);
   const callbacks=[];
   const lock={released:mode==='released',releaseCalls:0,addEventListener(type,callback){if(type==='release')callbacks.push(callback);},
    async release(){this.releaseCalls++;if(!this.released){this.released=true;callbacks.forEach(callback=>callback());}},
    revoke(){this.released=true;callbacks.forEach(callback=>callback());}};
   window.wakeLocks.push(lock);return lock;
  }};
  Object.defineProperty(navigator,'wakeLock',{value:window.fixtureWakeLock,writable:true,configurable:true});
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{if(window.micFail)throw Error('Fixture mic rejection');const track={enabled:true,readyState:'live',stop(){this.readyState='ended';}};return{getTracks:()=>[track]};}});
  window.MediaRecorder=class{static isTypeSupported(){return true;}start(){this.state='recording';}stop(){this.state='inactive';this.ondataavailable({data:new Blob(['fixture'])});setTimeout(()=>this.onstop(),0);}};
  window.AudioContext=class{constructor(){this.state='running';this.currentTime=0;this.destination={};}resume(){return Promise.resolve();}close(){this.state='closed';return Promise.resolve();}createAnalyser(){return{fftSize:256,getByteTimeDomainData(values){values.fill(128);}};}createMediaStreamSource(){return{connect(){}};}createGain(){return{gain:{setValueAtTime(){},linearRampToValueAtTime(){}},connect(){},disconnect(){}};}createOscillator(){return{frequency:{setValueAtTime(){}},connect(){},disconnect(){},start(){},stop(){setTimeout(()=>this.onended?.(),10);}};}};
  window.SpeechSynthesisUtterance=class{constructor(text){this.text=text;}};
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{localService:true,lang:'en-US'}],addEventListener(){},cancel(){},resume(){},speak(utterance){window.fixtureUtterance=utterance;if(['Draft ready','Ready for prompt','Over and out','Discarded','Stopped listening'].includes(utterance.text)){utterance.onstart?.();setTimeout(()=>utterance.onend?.(),10);}}}});
 });
 await context.route('**/api/**',route=>{
  const req=route.request(),p=new URL(req.url()).pathname;
  if(req.method()!=='GET'){writes.push(req.url());return route.abort();}
  const data=p==='/api/health'?{server_version:'0.4.0',protocol_version:1}:p==='/api/threads'?{threads:[{id,number:1,title:'Wake lock fixture',project:'/fixture',cli:'claude',status:'idle'}]}:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[{id:'local',local:true,configured:true,has_cost:false,model:'fixture'}]}:{messages:[]};
  return route.fulfill({json:data});
 });
 await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>threads.length&&!busy);
 await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&dictProviders.length&&statusReady.has(selected));
 async function start(){await page.locator('#handsfree').click();await page.waitForFunction(()=>handsfree&&!dictStarting);}
 async function stop(){await page.locator('#handsfree').click();await page.waitForFunction(()=>!handsfree&&!dictRecorder&&!dictStarting);}
 async function visibility(value){await page.evaluate(value=>{window.fixtureVisibility=value;document.dispatchEvent(new Event('visibilitychange'));},value);}
 assert.equal(await page.evaluate(()=>window.wakeRequests.length),0,'No keep-awake request on page load');
 assert.equal(await page.locator('#screen-awake-status').isVisible(),false);
 await start();await page.waitForFunction(()=>Boolean(voiceWakeLock));
 assert.deepEqual(await page.evaluate(()=>window.wakeRequests),['screen']);
 assert.match(await page.locator('#screen-awake-status').textContent(),/Screen kept awake/);
 await page.evaluate(()=>{threads.find(thread=>thread.id===selected).status='working';syncVoiceCapture(false);});
 assert.equal(await page.evaluate(()=>voiceWakeLock.released),false,'Keep screen awake during CLI work');
 await page.evaluate(()=>speakText('Fixture readback'));
 assert.equal(await page.evaluate(()=>voiceWakeLock.released),false,'Keep screen awake during readback');
 await page.evaluate(()=>stopSpeech(false));
 await visibility('hidden');await page.waitForFunction(()=>voiceWakeLock===null);
 assert.equal(await page.evaluate(()=>window.wakeLocks[0].released),true,'Background releases lock');
 await visibility('visible');await page.waitForFunction(()=>window.wakeRequests.length===2&&Boolean(voiceWakeLock));
 assert.equal(await page.evaluate(()=>handsfree),true,'Return reacquires only for ongoing hands-free session');
 await page.evaluate(()=>window.wakeLocks.at(-1).revoke());
 assert.match(await page.locator('#screen-awake-status').textContent(),/Screen may lock.*released/);
 await page.evaluate(()=>{for(let i=0;i<3;i++)syncVoiceCapture(false);});
 assert.equal(await page.evaluate(()=>window.wakeRequests.length),2,'OS revocation is not retried by polls');
 await stop();assert.equal(await page.locator('#screen-awake-status').isVisible(),false);
 await page.evaluate(()=>threads.find(thread=>thread.id===selected).status='idle');
 // A pending lock must be released if Stop wins its asynchronous request.
 await page.evaluate(()=>window.wakeMode='held');await start();
 await page.waitForFunction(()=>Boolean(window.resolveWake));await stop();
 await page.evaluate(()=>{window.wakeMode='ok';window.resolveWake();});
 await page.waitForFunction(()=>window.wakeLocks.at(-1).released);
 assert.equal(await page.evaluate(()=>voiceWakeLock),null);
 assert.equal(await page.locator('#screen-awake-status').isVisible(),false,'Late grant cannot restore stopped UI');
 // An older pending request cannot replace a new session's active lock.
 await page.evaluate(()=>{window.wakeMode='held';window.resolveWake=null;});await start();
 await page.waitForFunction(()=>Boolean(window.resolveWake));await stop();
 await page.evaluate(()=>window.wakeMode='ok');await start();await page.waitForFunction(()=>Boolean(voiceWakeLock));
 const newLock=await page.evaluate(()=>window.wakeLocks.indexOf(voiceWakeLock));
 await page.evaluate(()=>window.resolveWake());await page.waitForFunction(()=>window.wakeLocks.at(-1).released);
 assert.equal(await page.evaluate(()=>window.wakeLocks.indexOf(voiceWakeLock)),newLock,'Late old grant does not replace the current lock');
 await stop();assert.equal(await page.evaluate(index=>window.wakeLocks[index].released,newLock),true);
 await page.evaluate(()=>window.wakeMode='denied');await start();await page.waitForFunction(()=>!voiceWakeRequest);
 assert.match(await page.locator('#screen-awake-status').textContent(),/Screen may lock.*blocked/);
 assert.equal(await page.evaluate(()=>handsfree),true,'Denied keep-awake does not disable hands-free');await stop();
 await page.evaluate(()=>navigator.wakeLock=undefined);await start();
 assert.match(await page.locator('#screen-awake-status').textContent(),/Screen may lock.*unavailable/);await stop();
 await page.evaluate(()=>{navigator.wakeLock=window.fixtureWakeLock;window.wakeMode='released';});await start();await page.waitForFunction(()=>!voiceWakeRequest);
 assert.match(await page.locator('#screen-awake-status').textContent(),/Screen may lock.*released/);await stop();
 for(const exit of ['thread','disconnect','pagehide']){
  await page.evaluate(()=>window.wakeMode='ok');await start();await page.waitForFunction(()=>Boolean(voiceWakeLock));
  await page.evaluate(exit=>{if(exit==='thread')selectThread(selected);if(exit==='disconnect')clearConnectionView();if(exit==='pagehide')window.dispatchEvent(new Event('pagehide'));},exit);
  await page.waitForFunction(()=>!handsfree&&voiceWakeLock===null&&!dictRecorder);
  assert.equal(await page.evaluate(()=>window.wakeLocks.at(-1).released),true,exit+' releases wake lock');
  const count=await page.evaluate(()=>window.wakeRequests.length);await visibility('hidden');await visibility('visible');
  assert.equal(await page.evaluate(()=>window.wakeRequests.length),count,'Visibility cannot restart stopped hands-free');
  if(exit==='disconnect'){await page.evaluate(()=>{void loadDictationProviders();void refresh();});await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>dictProviders.length&&statusReady.has(selected)&&!busy);}
 }
 await page.evaluate(()=>window.micFail=true);await page.locator('#handsfree').click();await page.waitForFunction(()=>!handsfree&&!dictStarting&&voiceWakeLock===null);
 assert.equal(await page.evaluate(()=>window.wakeLocks.at(-1).released),true,'Microphone startup failure releases wake lock');
 assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);await context.close();
 console.log('PASS: hands-free screen wake-lock acquire/release, visibility, late grants, rejection, unsupported, OS revocation and lifecycle ('+(mobile?'phone':'desktop')+')');
}
(async()=>{
 const server=http.createServer((req,res)=>{const file=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-wake-lock-'));let browser;
 try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,true);await scenario(browser,base,false);}
 finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
