'use strict';
// Mock local File/media, speech, microphone and server only. No actual music upload.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64);
async function scenario(browser,base,{mobile=false,native=false}={}){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],posts=[];
 let status='working',otherStatus='idle',messages=[{id:'old',role:'assistant',text:'Old reply'}],fail=false,nativeMusicFinish=null;
 await page.addInitScript(()=>{
  window.musicPlayers=[];window.musicRevoked=[];window.musicNow=1000;window.holdMusic=false;window.rejectMusic=false;
  Object.defineProperty(performance,'now',{value:()=>window.musicNow});
  const paused=new WeakMap(),sources=new WeakMap(),positions=new WeakMap();
  Object.defineProperty(HTMLMediaElement.prototype,'currentTime',{get(){return positions.get(this)||0;},set(value){positions.set(this,value);}});
  Object.defineProperty(HTMLMediaElement.prototype,'paused',{get(){return paused.get(this)!==false;}});
  Object.defineProperty(HTMLMediaElement.prototype,'src',{get(){return sources.get(this)||'';},set(value){sources.set(this,value);}});
  HTMLMediaElement.prototype.play=function(){
   if(!window.musicPlayers.includes(this))window.musicPlayers.push(this);
   this.fixturePlays=(this.fixturePlays||0)+1;
   if(window.rejectMusic)return Promise.reject(Error('Autoplay blocked'));
   const start=()=>{paused.set(this,false);this.dispatchEvent(new Event('play'));};
   if(window.holdMusic)return new Promise(resolve=>{this.fixtureRelease=()=>{start();resolve();};});
   start();return Promise.resolve();
  };
  HTMLMediaElement.prototype.pause=function(){paused.set(this,true);};HTMLMediaElement.prototype.load=function(){};
  const revoke=URL.revokeObjectURL.bind(URL);URL.revokeObjectURL=url=>{window.musicRevoked.push(url);revoke(url);};
  window.SpeechSynthesisUtterance=class{constructor(text){this.text=text;}};
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{localService:true,name:'Fixture',lang:'en-US',voiceURI:'fixture'}],addEventListener(){},resume(){},cancel(){},speak(u){window.fixtureSpeech=u;u.onstart?.();}}});
  window.MediaRecorder=class{constructor(){throw Error('Fixture denies access before recording');}};
  Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{
   window.musicPausedAtMic=window.musicPlayers.every(p=>p.paused);throw Error('Fixture denied microphone');
  }}});
 });
 page.on('pageerror',e=>errors.push(e.message));
 function read(url){const p=new URL(url,base).pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{threads:[{id,number:1,title:'Music fixture',project:'/fixture',cli:'claude',status},{id:other,number:2,title:'Other',project:'/other',cli:'claude',status:otherStatus}]};
  if(p==='/api/submission')return{submission:null};
  if(p==='/api/dictation/providers')return{providers:[{id:'local',configured:true,local:true,has_cost:false}]};
  return{messages};
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{
  if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};
  if(command==='get_json'){if(fail)throw Error('Disconnected');return read(args.path);}
  if(command==='native_voices')return{voices:[{name:'Fixture native voice',lang:'en-US'}]};
  if(command==='native_speak')return new Promise(resolve=>page.evaluate(()=>window.musicPausedAtNativeSpeech=window.musicPlayers.every(p=>p.paused)).then(()=>{nativeMusicFinish=resolve;}));
  if(command==='native_speak_stop')return{};
  if(command==='native_stt_status')throw Error('Not in fixture');
  throw Error('Unexpected IPC '+command);
 });await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',route=>{
  if(route.request().method()!=='GET'){posts.push(route.request().url());return route.fulfill({json:{}});}
  if(fail)return route.abort();return route.fulfill({json:read(route.request().url())});
 });
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected)&&dictProviders.length);
 async function refresh(ms=0){await page.evaluate(async ms=>{
  while(busy)await new Promise(requestAnimationFrame);
  window.musicNow+=ms;await refresh();
 },ms);}
 async function playing(){return page.evaluate(()=>window.musicPlayers.some(p=>!p.paused));}
 async function play(){await page.evaluate(()=>document.getElementById('waiting-music-play').click());await refresh();await page.waitForFunction(()=>window.musicPlayers.some(p=>!p.paused));}
 async function choose(name='My song.mp3'){await page.locator('#waiting-music-file').setInputFiles({name,mimeType:'audio/mpeg',buffer:Buffer.from('synthetic media')});}
 await page.locator('#settings-trigger').click();await page.locator('#settings-tab-voice').click();
 await choose();assert.match(await page.locator('#waiting-music-status').textContent(),/My song.mp3.*Selected locally/);assert.equal(await playing(),false,'Choose does not autoplay');
 await page.locator('#waiting-music-play').click();await page.waitForFunction(()=>window.musicPlayers.some(p=>!p.paused));
 assert(await page.evaluate(()=>window.musicPlayers[0].loop));assert.equal(await page.evaluate(()=>window.musicPlayers[0].volume),0.25);
 await page.locator('#waiting-music-volume').fill('0.5');assert.equal(await page.evaluate(()=>window.musicPlayers[0].volume),0.5);
 // An audible user-gesture test isolates decoding/output from CLI state.
 status='idle';await refresh();await page.locator('#waiting-music-test').click();await page.waitForFunction(()=>window.musicPlayers.some(p=>!p.paused&&!p.muted));
 assert.match(await page.locator('#waiting-music-status').textContent(),/Song test playing/);
 await page.evaluate(()=>{dictStarting=true;waitingMusic.guard();});assert.equal(await playing(),false,'Song test yields synchronously to microphone startup');await page.evaluate(()=>dictStarting=false);
 await page.evaluate(()=>window.rejectMusic=true);await page.locator('#waiting-music-test').click();await page.waitForTimeout(20);
 assert.match(await page.locator('#waiting-music-status').textContent(),/Song test failed.*Autoplay blocked/,'Browser playback details remain visible');
 await page.evaluate(()=>window.rejectMusic=false);await page.locator('#waiting-music-test').click();await page.waitForFunction(()=>window.musicPlayers.some(p=>!p.paused));
 await page.evaluate(()=>{handsfree=true;voiceThread=selected;});await page.locator('#waiting-music-test').click();assert.match(await page.locator('#waiting-music-status').textContent(),/stop hands-free/);await page.evaluate(()=>stopHandsfree());
 await page.evaluate(()=>document.getElementById('waiting-music-stop').click());status='working';await refresh();await play();
 await page.locator('#settings-close').click();
 await page.evaluate(()=>setAutoRead(true));messages.push({id:'reply',role:'assistant',text:'A real response'});await refresh();
 assert.equal(await playing(),false,'Real response preempts music');assert.equal(await page.evaluate(()=>speaking),true);
 if(native){while(!nativeMusicFinish)await new Promise(r=>setTimeout(r,5));assert(await page.evaluate(()=>window.musicPausedAtNativeSpeech));nativeMusicFinish({ok:true});nativeMusicFinish=null;await page.waitForFunction(()=>!speaking);}else await page.evaluate(()=>window.fixtureSpeech.onend());
 await refresh();assert(await playing(),'Working after speech resumes music');
 // Change to idle locally without a UI refresh: microphone startup itself must
 // pause the still-playing music before getUserMedia is called.
 await page.evaluate(()=>{threads.find(t=>t.id===selected).status='idle';return startDictation();});assert.equal(await page.evaluate(()=>window.musicPausedAtMic),true);assert.equal(await playing(),false);
 status='idle';await refresh();assert.equal(await playing(),false,'Completion stops playback');
 status='blocked';await refresh();assert.equal(await playing(),false);assert.match(await page.locator('#waiting-music-status').textContent(),/check the terminal/);
 await page.evaluate(()=>{handsfree=true;voiceThread=selected;voiceEpoch++;voiceWorkStatus=null;observeVoiceWorkStatus(threads.find(t=>t.id===selected),performance.now());window.musicNow+=30000;observeVoiceWorkStatus(threads.find(t=>t.id===selected),performance.now());});
 await page.waitForFunction(()=>voiceCueKind==='work-status');const warningGeneration=await page.evaluate(()=>voiceCueGeneration);
 await page.evaluate(()=>document.getElementById('waiting-music-play').click());assert.equal(await page.evaluate(()=>voiceCueGeneration),warningGeneration,'Enable music preserves in-flight attention warning');
 if(native){while(!nativeMusicFinish)await new Promise(r=>setTimeout(r,5));nativeMusicFinish({ok:true});nativeMusicFinish=null;await page.waitForFunction(()=>!voiceCuePending);}else{assert.match(await page.evaluate(()=>window.fixtureSpeech.text),/needs attention/);await page.evaluate(()=>window.fixtureSpeech.onend());}
 await page.evaluate(()=>stopHandsfree());
 status='working';await refresh();assert(await playing());
 await page.evaluate(()=>{window.musicNow+=11000;waitingMusic.guard();});assert.equal(await playing(),false,'Stale status pauses without another successful poll');
 await refresh();assert(await playing());
 // Stop is sticky even if polls continue.
 await page.evaluate(()=>document.getElementById('waiting-music-stop').click());await refresh();assert.equal(await playing(),false);await play();
 // Hold a real working reply at the API boundary. The next read must see idle.
 await page.evaluate(async()=>{
  while(busy)await new Promise(requestAnimationFrame);
  const read=api;
  const held=new Promise(resolve=>{window.releaseMusicRead=resolve;});
  api=async(path,...args)=>{
   const reply=await read(path,...args);
   if(path==='/api/threads'){
    api=read;window.heldStatus=reply.threads.find(t=>t.id===selected).status;await held;
   }
   return reply;
  };
  window.musicRefresh=refresh();
 });
 await page.waitForFunction(()=>window.heldStatus==='working');
 async function visibility(hidden,waitForIdle=false){await page.evaluate(async ({hidden,waitForIdle})=>{
  // In the no-outstanding-read case, a hidden-tab poll can start between
  // the two visibility events. Finish it before dispatching the return.
  if(waitForIdle)while(busy)await new Promise(requestAnimationFrame);
  Object.defineProperty(document,'hidden',{configurable:true,value:hidden});
  Object.defineProperty(document,'visibilityState',{configurable:true,value:hidden?'hidden':'visible'});
  document.dispatchEvent(new Event('visibilitychange'));
 },{hidden,waitForIdle});}
 await visibility(true);assert.equal(await playing(),false);
 const plays=()=>page.evaluate(()=>window.musicPlayers.reduce((n,p)=>n+p.fixturePlays,0));
 const previousPlays=await plays();status='idle';await visibility(false);
 assert.equal(await playing(),false,'Visibility alone cannot resume from stale status');
 await page.evaluate(()=>{window.releaseMusicRead();return window.musicRefresh;});
 assert.equal(await plays(),previousPlays,'Pre-hide working reply must not start music after return');
 await refresh();assert.equal(await playing(),false,'Fresh idle keeps music paused');
 assert.equal(await plays(),previousPlays,'No transient playback between old and fresh reads');
 status='working';await refresh();assert(await playing(),'Fresh working status retains the opt-in');
 // With no outstanding read, the visibility listener itself starts the first
 // fresh poll. It must be sufficient, without waiting for another interval.
 await visibility(true,true);assert.equal(await playing(),false);
 await visibility(false,true);await page.waitForFunction(()=>!busy);
 assert(await playing(),'The first automatic working read after return resumes music');
 // A late play completion cannot revive a stopped player.
 await page.evaluate(()=>{document.getElementById('waiting-music-stop').click();window.holdMusic=true;document.getElementById('waiting-music-play').click();});await refresh();
 await page.waitForFunction(()=>typeof window.musicPlayers.at(-1).fixtureRelease==='function');
 await page.evaluate(()=>{document.getElementById('waiting-music-stop').click();window.holdMusic=false;window.musicPlayers.at(-1).fixtureRelease();});await page.waitForTimeout(30);assert.equal(await playing(),false,'Late play after Stop remains paused');
 // Autoplay failures require another explicit tap, never retry on every poll.
 await page.evaluate(()=>window.rejectMusic=true);await page.evaluate(()=>document.getElementById('waiting-music-play').click());await refresh();await page.waitForTimeout(30);
 const attempts=await page.evaluate(()=>window.musicPlayers.at(-1).fixturePlays);await refresh();await refresh();assert.equal(await page.evaluate(()=>window.musicPlayers.at(-1).fixturePlays),attempts);
 assert.match(await page.locator('#waiting-music-status').textContent(),/blocked or unsupported/);await page.evaluate(()=>window.rejectMusic=false);await play();
 // Enabled music suppresses repetitive work cues, not actual response speech.
 await page.evaluate(()=>{handsfree=true;voiceThread=selected;voiceEpoch++;voiceNeedsReady=true;});await refresh();await refresh(30000);assert.notEqual(await page.evaluate(()=>voiceCueKind),'work-status');
 await page.evaluate(()=>stopHandsfree());
 const retainedSong=await page.locator('#waiting-music-track').inputValue();
 await page.evaluate(()=>{window.musicPlayers.at(-1).currentTime=17;});
 await page.evaluate(id=>selectThread(id),other);await page.waitForFunction(()=>!busy);assert.equal(await playing(),false,'Idle destination remains paused');
 assert.equal(await page.locator('#waiting-music-play').textContent(),'Music enabled','Navigation preserves opt-in');
 assert.equal(await page.locator('#waiting-music-track').inputValue(),retainedSong,'Current song stays selected');
 otherStatus='working';await refresh();assert(await playing(),'Destination working status resumes without another tap');
 assert.equal(await page.evaluate(()=>window.musicPlayers.at(-1).currentTime),17,'Navigation preserves song position');
 assert.equal(await page.evaluate(()=>window.musicPlayers.at(-1).volume),0.5,'Navigation preserves volume');
 otherStatus='blocked';await refresh();assert.equal(await playing(),false,'Destination attention still pauses');
 await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy);await refresh();assert(await playing(),'Return to working thread resumes automatically');
 // A pre-navigation status sample cannot authorize playback, even with the
 // same timestamp or after a rapid A -> B -> A round trip.
 await page.evaluate(other=>{window.oldMusicEpoch=waitingMusic.readEpoch();window.oldMusicSample=performance.now();selectThread(other);},other);
 await page.waitForFunction(()=>!busy);assert(await page.evaluate(id=>{selectThread(id);waitingMusic.sample(threads.find(t=>t.id===id),window.oldMusicSample,window.oldMusicEpoch);return window.musicPlayers.every(p=>p.paused);},id),'Old navigation epoch cannot resume audio');
 await page.waitForFunction(()=>!busy);await refresh();assert(await playing());
 // Stop must stay off across navigation, not merely pause the current player.
 await page.evaluate(()=>document.getElementById('waiting-music-stop').click());
 await page.evaluate(id=>selectThread(id),other);await page.waitForFunction(()=>!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy);await refresh();
 assert.equal(await playing(),false,'Explicit Stop remains off across threads');await play();
 // A held play from the previous thread is invalidated before switching.
 await page.evaluate(()=>{document.getElementById('waiting-music-stop').click();window.holdMusic=true;});await refresh();
 await page.evaluate(()=>document.getElementById('waiting-music-play').click());await page.waitForFunction(()=>typeof window.musicPlayers.at(-1).fixtureRelease==='function');
 await page.evaluate(other=>{selectThread(other);window.holdMusic=false;window.musicPlayers.at(-1).fixtureRelease();},other);await page.waitForFunction(()=>!busy);
 assert.equal(await playing(),false,'Late old play cannot override blocked destination');
 await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy);await refresh();assert(await playing());
 fail=true;await refresh();assert.equal(await playing(),false,'Disconnected session stops music');fail=false;await refresh();assert.equal(await playing(),false,'Reconnect does not resurrect music');
 await page.locator('#waiting-music-file').setInputFiles({name:'bad.txt',mimeType:'text/plain',buffer:Buffer.from('not audio')});assert.match(await page.locator('#waiting-music-status').textContent(),/Previous playlist unchanged/);
 const revoked=await page.evaluate(()=>window.musicRevoked.length);await choose('Replacement.m4a');assert.equal(await page.evaluate(()=>window.musicRevoked.length),revoked+1,'Replacement revokes old blob');
 // Multiple local Files become an ordered, wrapping playlist, not uploads.
 await page.locator('#settings-trigger').click();await page.locator('#settings-tab-voice').click();
 const songs=['First.mp3','Second.m4a','Third.wav'].map(name=>({name,mimeType:'audio/mpeg',buffer:Buffer.from('fixture '+name)}));
 await page.locator('#waiting-music-file').setInputFiles(songs);
 assert.equal(await page.locator('#waiting-music-file').getAttribute('multiple'),'');
 assert.deepEqual(await page.locator('#waiting-music-track option').allTextContents(),['1. First.mp3','2. Second.m4a','3. Third.wav']);
 await play();assert.equal(await page.evaluate(()=>window.musicPlayers.at(-1).loop),false);
 // Ignore late ended/error/play callbacks from a replaced player.
 await page.evaluate(()=>{window.previousTrack=window.musicPlayers.at(-1);document.getElementById('waiting-music-next').click();});
 await page.waitForFunction(()=>window.musicPlayers.some(p=>!p.paused));assert.equal(await page.locator('#waiting-music-track').inputValue(),'1');
 await page.evaluate(()=>{window.previousTrack.dispatchEvent(new Event('ended'));window.previousTrack.dispatchEvent(new Event('error'));});
 assert.equal(await page.locator('#waiting-music-track').inputValue(),'1');
 await page.evaluate(()=>window.musicPlayers.at(-1).dispatchEvent(new Event('ended')));assert.equal(await page.locator('#waiting-music-track').inputValue(),'2');
 await page.evaluate(()=>window.musicPlayers.at(-1).dispatchEvent(new Event('ended')));assert.equal(await page.locator('#waiting-music-track').inputValue(),'0','Last song wraps to first');
 await page.locator('#waiting-music-track').selectOption('2');assert.match(await page.locator('#waiting-music-status').textContent(),/Third.wav/);
 await page.evaluate(()=>document.getElementById('waiting-music-previous').click());assert.equal(await page.locator('#waiting-music-track').inputValue(),'1');
 // Add retains current track and opt-in; unsupported batches leave all intact.
 await page.evaluate(()=>document.getElementById('waiting-music-add').click());await page.locator('#waiting-music-file').setInputFiles({name:'Added.mp3',mimeType:'audio/mpeg',buffer:Buffer.from('added')});
 assert.equal(await page.locator('#waiting-music-track option').count(),4);assert.equal(await page.locator('#waiting-music-track').inputValue(),'1');
 await page.locator('#waiting-music-file').setInputFiles([songs[0],{name:'bad.txt',mimeType:'text/plain',buffer:Buffer.from('bad')}]);
 assert.equal(await page.locator('#waiting-music-track option').count(),4);assert.match(await page.locator('#waiting-music-status').textContent(),/Previous playlist unchanged/);
 await page.locator('#waiting-music-file').setInputFiles(Array.from({length:51},(_,index)=>({name:'Song '+index+'.mp3',mimeType:'audio/mpeg',buffer:Buffer.from('fixture')})));
 assert.equal(await page.locator('#waiting-music-track option').count(),4,'Oversized playlist rejected atomically');
 await page.locator('#waiting-music-file').setInputFiles([]);assert.equal(await page.locator('#waiting-music-track option').count(),4,'Canceled selection preserves playlist');
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Playlist controls fit phone width');
 // Switching tracks while speech is active must not start playback.
 await page.evaluate(()=>{window.speechWas=speaking;speaking=true;document.getElementById('waiting-music-next').click();});
 assert.equal(await playing(),false);await page.evaluate(()=>speaking=window.speechWas);await refresh();assert(await playing());
 // A pending play from the old track cannot revive it after Next.
 await page.evaluate(()=>{document.getElementById('waiting-music-stop').click();window.holdMusic=true;});await refresh();
 await page.evaluate(()=>document.getElementById('waiting-music-play').click());await page.waitForFunction(()=>typeof window.musicPlayers.at(-1).fixtureRelease==='function');
 await page.evaluate(()=>{window.pendingOldTrack=window.musicPlayers.at(-1);document.getElementById('waiting-music-next').click();window.holdMusic=false;window.pendingOldTrack.fixtureRelease();});
 await page.waitForTimeout(30);assert.equal(await page.evaluate(()=>window.pendingOldTrack.paused),true);
 await page.evaluate(()=>{document.getElementById('waiting-music-stop').click();const p=window.musicPlayers.at(-1);p.fixtureRelease?.();});await page.waitForTimeout(20);
 assert.equal(await playing(),false);
 await page.evaluate(()=>document.getElementById('waiting-music-remove').click());assert.equal(await playing(),false);assert.match(await page.locator('#waiting-music-status').textContent(),/No song selected/);
 assert.equal(await page.locator('#waiting-music-track option').count(),0);
 assert.equal(await page.locator('#waiting-music-play').isDisabled(),true);assert.equal(posts.length,0,'Music selection/playback never uploads or sends');
 assert.equal(await page.locator('article.assistant').count(),2,'Song never enters assistant history');assert.deepEqual(errors,[]);
 await page.close();console.log('PASS: local waiting music picker, loop, response/mic priority, status freshness, late play, lifecycle and no upload ('+(native?'mocked native':mobile?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-music-'));let browser;try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base);await scenario(browser,base,{mobile:true});await scenario(browser,base,{native:true});}finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
