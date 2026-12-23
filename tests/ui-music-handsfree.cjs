'use strict';
// Synthetic browser autoplay gesture gate and microphone; no actual audio/services.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64);
async function scenario(browser,base,mobile){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900},...(mobile?{userAgent:'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1'}:{})}),errors=[],posts=[];let status='idle';
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{
  window.musicGesture=false;window.mediaAttempts=[];window.players=[];window.activeMic=0;window.liveMic=0;window.microphoneOpens=0;window.audibleOverMic=false;window.musicWithLiveMic=false;
  const paused=new WeakMap(),authorized=new WeakSet();
  Object.defineProperty(HTMLMediaElement.prototype,'paused',{get(){return paused.get(this)!==false;}});
  HTMLMediaElement.prototype.play=function(){
   window.mediaAttempts.push({gesture:window.musicGesture,muted:this.muted,microphone:window.activeMic});
   if(!window.players.includes(this))window.players.push(this);
   if(!authorized.has(this)&&!window.musicGesture)return Promise.reject(Error('NotAllowedError: user gesture required'));
   authorized.add(this);paused.set(this,false);
   if(!this.muted&&window.activeMic)window.audibleOverMic=true;
   if(!this.muted&&window.liveMic)window.musicWithLiveMic=true;
   this.dispatchEvent(new Event('play'));return Promise.resolve();
  };
  HTMLMediaElement.prototype.pause=function(){paused.set(this,true);};HTMLMediaElement.prototype.load=function(){};
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
   if(window.holdMic)await new Promise(resolve=>window.releaseMic=resolve);
   let enabled=true,stopped=false;window.activeMic++;window.liveMic++;window.microphoneOpens++;
   const track={readyState:'live',get enabled(){return enabled;},set enabled(value){value=Boolean(value);if(value!==enabled&&!stopped)window.activeMic+=value?1:-1;enabled=value;},stop(){if(stopped)return;if(enabled)window.activeMic--;window.liveMic--;stopped=true;this.readyState='ended';}};
   return{getTracks:()=>[track],getAudioTracks:()=>[track]};
  }});
  window.MediaRecorder=class{static isTypeSupported(){return true;}start(){this.state='recording';}stop(){this.state='inactive';this.ondataavailable?.({data:new Blob(['fixture'])});setTimeout(()=>this.onstop?.(),0);}};
  window.AudioContext=class{constructor(){this.state='running';}resume(){return Promise.resolve();}close(){this.state='closed';return Promise.resolve();}createAnalyser(){return{fftSize:256,getByteTimeDomainData(data){data.fill(128);}};}createMediaStreamSource(){return{connect(){}};}};
  window.SpeechSynthesisUtterance=class{constructor(text){this.text=text;}};
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{localService:true,name:'Fixture',lang:'en-US'}],addEventListener(){},cancel(){},resume(){},speak(u){u.onstart?.();setTimeout(()=>u.onend?.(),10);}}});
 });
 await page.route('**/api/**',route=>{
  if(route.request().method()!=='GET'){posts.push(route.request().url());return route.fulfill({json:{}});}
  const p=new URL(route.request().url()).pathname;
  const data=p==='/api/health'?{server_version:'0.4.0',protocol_version:1}:p==='/api/threads'?{threads:[{id,title:'Music gesture fixture',project:'/fixture',cli:'claude',status}]}:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[{id:'local',configured:true,local:true,has_cost:false}]}:{messages:[]};
  return route.fulfill({json:data});
 });
 await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected)&&dictProviders.length);
 await page.locator('#settings-trigger').click();await page.locator('#settings-tab-voice').click();
 await page.locator('#waiting-music-file').setInputFiles({name:'Local song.mp3',mimeType:'audio/mpeg',buffer:Buffer.from('fixture')});
 await page.evaluate(()=>{const b=document.getElementById('waiting-music-play'),handler=b.onclick;b.onclick=e=>{window.musicGesture=e.isTrusted;try{return handler.call(b,e);}finally{window.musicGesture=false;}};});
 // Actual hands-free recorder first, then a trusted music-button tap while idle.
 await page.evaluate(()=>document.getElementById('handsfree').click());await page.waitForFunction(()=>dictRecorder?.state==='recording');
 assert.equal(await page.evaluate(()=>window.activeMic),1);
 await page.locator('#waiting-music-play').click();
 await page.waitForTimeout(30);
 status='working';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy&&!dictRecorder);
 // The first audible start is delayed until work, so it only succeeds if the
 // button gesture activated this exact media element earlier while muted.
 await page.waitForFunction(()=>window.players.some(p=>!p.paused&&!p.muted),null,{timeout:3000});
 assert.equal(await page.evaluate(()=>handsfree),true);assert.equal(await page.evaluate(()=>window.activeMic),0);
 assert.equal(await page.evaluate(()=>window.audibleOverMic),false);
 if(mobile){
  assert.equal(await page.evaluate(()=>window.liveMic),0,'iPhone releases the paused microphone before music');
  assert.equal(await page.evaluate(()=>window.musicWithLiveMic),false,'No music starts in a retained microphone session');
 }else assert.equal(await page.evaluate(()=>window.liveMic),1,'Desktop retains existing microphone reuse');
 const beforeVAD=await page.evaluate(()=>({voice:vadVoice,last:vadLast,state:document.getElementById('voice-state').textContent}));
 await page.evaluate(()=>{for(let i=0;i<25;i++)vadStep(0.8);});
 assert.deepEqual(await page.evaluate(()=>({voice:vadVoice,last:vadLast,state:document.getElementById('voice-state').textContent})),beforeVAD,'Late ambient levels cannot update paused capture or cues');
 const opens=await page.evaluate(()=>window.microphoneOpens);
 for(let i=0;i<3;i++){await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());}
 assert.equal(await page.evaluate(()=>window.microphoneOpens),opens,'Working polls never reopen microphone');
 assert(await page.evaluate(()=>window.players.some(p=>!p.paused&&!p.muted)),'Ambient levels leave music playing');
 assert(await page.evaluate(()=>window.mediaAttempts.some(a=>a.gesture&&a.muted&&a.microphone===1)),'Trusted music tap primes silently while listening');
 assert.equal(posts.length,0,'No transcription/send during enable or work transition');
 status='done';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await page.waitForFunction(()=>dictRecorder?.state==='recording');
 assert.equal(await page.evaluate(()=>window.activeMic),1);assert(await page.evaluate(()=>window.players.every(p=>p.paused)),'Capture resumes only after music pauses');
 assert.equal(await page.evaluate(()=>window.microphoneOpens),mobile?opens+1:opens,'iPhone reacquires at ready, desktop reuses');
 if(mobile){
  await page.evaluate(()=>stopHandsfree());await page.waitForFunction(()=>!dictRecorder&&!dictStarting&&!dictStopping);
  await page.evaluate(()=>{window.holdMic=true;window.releaseMic=null;document.getElementById('handsfree').click();});
  await page.waitForFunction(()=>dictStarting&&Boolean(window.releaseMic));
  status='working';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
  await page.evaluate(()=>{window.holdMic=false;window.releaseMic();});await page.waitForFunction(()=>!busy&&!dictStarting&&!dictRecorder);
  await page.waitForFunction(()=>window.players.some(p=>!p.paused&&!p.muted));
  assert.equal(await page.evaluate(()=>window.liveMic),0,'Late paused permission grant is released before resumed music');
 }
 assert.deepEqual(errors,[]);
 await page.evaluate(()=>{stopHandsfree();document.getElementById('waiting-music-stop').click();});await page.close();
 console.log('PASS: enable music after active hands-free, trusted silent activation, later work playback and no audible mic overlap ('+(mobile?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-music-gesture-'));let browser;try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false);await scenario(browser,base,true);}finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
