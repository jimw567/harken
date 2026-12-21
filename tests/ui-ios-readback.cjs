'use strict';
// Models WebKit's speech-only gesture gate. No real Safari/audio/microphone.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui'),thread='a'.repeat(64);
async function scenario(browser,base,tablet=false){
 const context=await browser.newContext({viewport:tablet?{width:1024,height:768}:{width:390,height:844},isMobile:true,hasTouch:true}),page=await context.newPage(),errors=[];
 let messages=[{id:'old',role:'assistant',text:'Historical response'}];page.on('pageerror',error=>errors.push(error.message));
 await context.addInitScript(tablet=>{
  Object.defineProperty(navigator,'userAgent',{value:tablet?'Mozilla/5.0 (Macintosh; Intel Mac OS X) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15':'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile Safari/604.1'});
  Object.defineProperty(navigator,'platform',{value:tablet?'MacIntel':'iPhone'});Object.defineProperty(navigator,'maxTouchPoints',{value:5});
  window.insideGesture=false;
  window.spoken=[];window.confirmations=[];window.announcements=[];window.denied=0;window.speechUnlocked=false;window.micOpens=0;window.micEnabled=false;
  window.SpeechSynthesisUtterance=class{constructor(text){this.text=text;}};
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{localService:true,lang:'en-US',voiceURI:'fixture'}],addEventListener(){},cancel(){},resume(){},speak(utterance){
   if(window.insideGesture)window.speechUnlocked=true;
   if(!window.speechUnlocked){window.denied++;return;}
   window.utterance=utterance;utterance.onstart?.();
   if(utterance.text==='Read aloud enabled.'){window.confirmations.push({text:utterance.text,gesture:window.insideGesture,mic:window.micEnabled});setTimeout(()=>utterance.onend?.(),30);}
   else if(['Draft ready','Ready for prompt','Over and out','Discarded','Stopped listening'].includes(utterance.text)){window.announcements.push({text:utterance.text,mic:window.micEnabled});setTimeout(()=>utterance.onend?.(),20);}
   else window.spoken.push(utterance.text);
  }}});
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{window.micOpens++;const track={get enabled(){return window.micEnabled;},set enabled(on){window.micEnabled=on;},stop(){window.micEnabled=false;},readyState:'live'};return{getTracks:()=>[track]};}});
  window.MediaRecorder=class{static isTypeSupported(){return true;}start(){this.state='recording';}stop(){this.state='inactive';this.ondataavailable({data:new Blob(['fixture'])});setTimeout(()=>this.onstop(),0);}};
  window.AudioContext=class{constructor(){this.state='running';this.currentTime=0;this.destination={};}resume(){return Promise.resolve();}close(){this.state='closed';return Promise.resolve();}createAnalyser(){return{fftSize:256,getByteTimeDomainData(values){values.fill(128);}};}createMediaStreamSource(){return{connect(){}};}createGain(){return{gain:{setValueAtTime(){},linearRampToValueAtTime(){}},connect(){},disconnect(){}};}createOscillator(){return{frequency:{setValueAtTime(){}},connect(){},disconnect(){},start(){},stop(){setTimeout(()=>this.onended?.(),10);}};}};
 },tablet);
 await context.route('**/api/**',route=>{assert.equal(route.request().method(),'GET');const p=new URL(route.request().url()).pathname;return route.fulfill({json:p==='/api/health'?{server_version:'0.4.0',protocol_version:1}:p==='/api/threads'?{threads:[{id:thread,number:1,title:'Safari speech fixture',project:'/fixture',cli:'claude',status:'idle'}]}:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[{id:'local',local:true,configured:true,has_cost:false,model:'fixture'}]}:{messages}});});
 async function refresh(){await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());}
 await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),thread);await page.waitForFunction(()=>!busy&&dictProviders.length&&Boolean(readSnapshots.get(selected)));
 await page.evaluate(()=>{
  const start=document.getElementById('handsfree'),activate=start.onclick;
  start.onclick=event=>{window.insideGesture=event.isTrusted;try{return activate.call(start,event);}finally{window.insideGesture=false;}};
  const option=document.getElementById('auto-read'),change=option.onchange;
  option.onchange=event=>{window.insideGesture=event.isTrusted;try{return change.call(option,event);}finally{window.insideGesture=false;}};
 });
 assert.equal(await page.evaluate(()=>window.speechUnlocked),false,'Page load never unlocks or plays speech');
 await page.locator('#handsfree').tap();await page.waitForFunction(()=>dictRecorder?.state==='recording'&&!speaking);
 assert.equal(await page.evaluate(()=>window.speechUnlocked),true,'Hands-free tap invokes speech synchronously');
 assert.deepEqual(await page.evaluate(()=>window.confirmations),[{text:'Read aloud enabled.',gesture:true,mic:false}]);
 assert.deepEqual(await page.evaluate(()=>window.spoken),[],'Activation does not backfill historical response');
 messages.push({id:'new',role:'assistant',text:'Automatic Safari response'});await refresh();
 assert.equal(await page.evaluate(()=>window.spoken.at(-1)),'Automatic Safari response','A later timer/poll can speak without a separate Read aloud tap');
 assert.equal(await page.evaluate(()=>window.denied),0);assert.equal(await page.evaluate(()=>window.micEnabled),false,'Capture mutes while automatic response plays');
 await page.evaluate(()=>{voiceNeedsReady=true;window.utterance.onend();});await page.waitForFunction(()=>dictRecorder?.state==='recording');
 assert.deepEqual(await page.evaluate(()=>window.announcements.at(-1)),{text:'Ready for prompt',mic:false},'Readiness is spoken locally with the mic muted');
 await page.evaluate(()=>{
  voiceSendTracking={thread:selected,requestId:'ios-confirmation',epoch:voiceEpoch,generation:connectionGeneration,endpoint:scope()};
  voiceDelivery(selected,{thread:selected,request_id:'ios-confirmation',state:'accepted'});
 });
 await page.waitForFunction(()=>!voiceCuePending);
 assert.deepEqual(await page.evaluate(()=>window.announcements.at(-1)),{text:'Over and out',mic:false},'Accepted delivery speaks Over and out using the activated iOS engine');
 assert.equal(await page.evaluate(()=>window.denied),0);
 await page.waitForFunction(()=>dictRecorder?.state==='recording');
 await page.evaluate(()=>voiceTranscript('discard',voiceEpoch,selected));
 await page.waitForFunction(()=>!voiceCuePending&&dictRecorder?.state==='recording');
 assert.deepEqual(await page.evaluate(()=>window.announcements.slice(-2)),[{text:'Discarded',mic:false},{text:'Ready for prompt',mic:false}],'Discard confirms cancellation, then readiness, with capture muted through both cues');
 await page.evaluate(()=>voiceTranscript('stop listening',voiceEpoch,selected));
 await page.waitForFunction(()=>!voiceCuePending&&!dictRecorder);
 assert.deepEqual(await page.evaluate(()=>window.announcements.at(-1)),{text:'Stopped listening',mic:false});
 assert.equal(await page.evaluate(()=>handsfree),false);
 assert.equal(await page.evaluate(()=>window.denied),0);
 assert.equal(await page.locator('#auto-read').isChecked(),false);
 // The separate Auto-read opt-in also supplies the speech gesture on iOS.
 await page.evaluate(()=>window.speechUnlocked=false);await page.locator('#settings-trigger').tap();await page.locator('#settings-tab-voice').tap();await page.locator('#auto-read').check();await page.locator('#settings-close').tap();
 await page.waitForFunction(()=>!speaking);assert.equal(await page.evaluate(()=>window.speechUnlocked),true);assert.equal(await page.evaluate(()=>window.confirmations.length),2);
 messages.push({id:'auto',role:'assistant',text:'Standalone auto-read response'});await refresh();assert.equal(await page.evaluate(()=>window.spoken.at(-1)),'Standalone auto-read response');
 assert.deepEqual(errors,[]);await context.close();console.log('PASS: iOS speech gesture activation, later automatic readback, muted mic and separate auto-read opt-in ('+(tablet?'iPad desktop UA':'iPhone Safari UA')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-ios-readback-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base);await scenario(browser,base,true);}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}})().catch(error=>{console.error(error);process.exitCode=1;});
