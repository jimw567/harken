'use strict';
// Synthetic clock, media and transports. Never records real audio or sends CLI input.
const playwright=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const engine=process.env.HARKEN_BROWSER??'chromium';
if(!['chromium','webkit'].includes(engine))throw Error('Unsupported HARKEN_BROWSER: '+engine);
if(engine==='webkit'&&process.env.CHROME_BIN)throw Error('Unset CHROME_BIN for WebKit');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64);
async function scenario(browser,base,{handsfreeMode=false,native=false,width=0,hung=false,interrupt=false}={}){
 const mobile=Boolean(width);
 const context=await browser.newContext({viewport:mobile?{width,height:844}:{width:1280,height:900},isMobile:mobile,hasTouch:mobile}),page=await context.newPage();
 const errors=[],posts=[];let release=null;
 page.on('pageerror',error=>errors.push(error.message));
 await context.addInitScript(()=>{
  window.timeOffset=0;const now=Date.now;Date.now=()=>now()+window.timeOffset;window.stoppedAt=[];
  window.tracks=[];window.resumes=[];
  Object.defineProperty(navigator,'mediaDevices',{value:{async getUserMedia(){
   const track={enabled:true,stop(){this.readyState='ended';},readyState:'live'};
   window.tracks.push(track);return{getTracks:()=>[track]};
  }}});
  window.MediaRecorder=class{static isTypeSupported(){return true;}start(){this.state='recording';window.clipStart=Date.now();}stop(){this.state='inactive';window.stoppedAt.push(Date.now()-window.clipStart);this.ondataavailable({data:new Blob(['synthetic'])});setTimeout(()=>this.onstop(),0);}};
  window.AudioContext=class{constructor(){this.state='running';}createAnalyser(){return{fftSize:256,getByteTimeDomainData(values){values.fill(128);}};}createMediaStreamSource(){return{connect(){}};}resume(){if(!window.holdResume)return Promise.resolve();this.state='suspended';return new Promise((resolve,reject)=>window.resumes.push({context:this,resolve,reject}));}close(){this.state='closed';return Promise.resolve();}};
 });
 function read(url){const p=new URL(url,base).pathname;if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};if(p==='/api/threads')return{threads:[{id,number:1,title:'Duration fixture',project:'/fixture',cli:'claude',status:'idle'}]};if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[{id:'local',configured:true,local:true,has_cost:false,model:'fixture'}]};return{messages:[]};}
 async function transcribe(payload){posts.push(payload);await new Promise(resolve=>release=resolve);return{provider:'local',model:'fixture',text:'Clip finished'};}
 if(native){await context.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);if(command==='dictation_transcribe')return transcribe(args.payload);throw Error('Unexpected native mutation '+command);});await context.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await context.route('**/api/**',async route=>{const request=route.request(),p=new URL(request.url()).pathname;if(request.method()==='GET')return route.fulfill({json:read(request.url())});assert.equal(p,'/api/dictation','No CLI send at recording limit');await route.fulfill({json:await transcribe(request.postDataJSON())}).catch(()=>{});});
 try{
  await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
  await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected)&&dictProviders.length);
  const progress=page.locator('.composer #transcription-progress');
  const draft=handsfreeMode&&!interrupt?'':'Keep this draft';
  if(draft) await page.locator('#prompt').fill(draft);
  assert.equal(await progress.isVisible(),false);
  const start=page.locator(handsfreeMode?'#handsfree':'#dict-record');
  if(interrupt){
   for(const phase of ['startup','active','pending','ended'])for(const state of ['interrupted','closed']){
    const starting=phase==='startup'||phase==='pending';
    const count=await page.evaluate(hold=>{window.holdResume=hold;return window.tracks.length;},starting);
    await start.click();
    await page.waitForFunction(hold=>dictRecorder?.state==='recording'&&audioContext&&dictStarting===hold,starting);
    await page.evaluate(({phase,state})=>{
     // A captured phrase must be discarded, even at the clip deadline.
     vadVoice=200;vadLast=Date.now();audioContext.state=state;
     if(phase==='startup')window.resumes.at(-1).resolve();
     if(phase==='pending'&&state==='interrupted')audioContext.onstatechange?.();
     if(phase==='active')window.timeOffset=30000;
     if(phase==='ended')dictRecorder.stop(); // Input ended before the next meter tick.
    },{phase,state});
    await page.waitForFunction(()=>!handsfree&&!dictRecorder&&!dictStarting&&!dictPending,null,{timeout:2000});
    await page.evaluate(phase=>{if(phase==='pending')window.resumes.at(-1).resolve();window.timeOffset=0;},phase);
    await page.evaluate(()=>refresh());
    assert.equal(await start.getAttribute('aria-pressed'),'false');
    assert.equal(await page.locator('#recording-progress').isVisible(),false);
    assert.equal(await progress.isVisible(),false);
    assert(await page.evaluate(n=>window.tracks.length===n+1&&window.stoppedAt.length===n+1&&window.tracks[n].readyState==='ended'&&!window.tracks[n].enabled,count));
    assert.equal(posts.length,0,phase+' '+state+' must not transcribe');
    assert.equal(await page.locator('#prompt').inputValue(),draft);assert.deepEqual(errors,[]);
   }
   return;
  }
  if(hung)await page.evaluate(()=>window.holdResume=true);
  await start.click();
  if(hung){
   await page.waitForFunction(()=>window.resumes.length===1);
   await page.evaluate(()=>window.timeOffset=30000);
   await page.waitForFunction(()=>window.stoppedAt.length===1,null,{timeout:2000});
   await page.waitForFunction(()=>!dictRecorder&&!dictStarting);
   assert(await page.evaluate(()=>window.stoppedAt[0]>=30000&&window.stoppedAt[0]<31000&&window.tracks[0].readyState==='ended'&&window.resumes[0].context.state==='closed'));
   assert.equal(await page.locator('#recording-progress').isVisible(),false);
   if(handsfreeMode){assert.equal(await start.getAttribute('aria-pressed'),'false');assert.equal(posts.length,0);}
   else{
    await page.waitForFunction(()=>dictPending);for(let i=0;i<200&&!release;i++)await page.waitForTimeout(5);
    assert.equal(posts.length,1);await start.click();release();release=null;await page.waitForFunction(()=>!dictPending);
   }
   await page.evaluate(()=>window.timeOffset=0);await start.click();await page.waitForFunction(()=>window.resumes.length===2);
   await page.locator('#dict-record').click();await page.waitForFunction(()=>!dictRecorder&&!dictStarting,null,{timeout:2000});
   await page.evaluate(()=>window.holdResume=false);await start.click();await page.waitForFunction(()=>dictRecorder?.state==='recording'&&!dictStarting);
   await page.evaluate(()=>{window.resumes[0].reject(Error('late'));window.resumes[1].resolve();window.timeOffset=1500;});
   await page.waitForFunction(()=>recordingClock.textContent==='0:01',null,{timeout:2000});
   assert(await page.evaluate(()=>window.tracks[1].readyState==='ended'&&window.resumes[1].context.state==='closed'&&window.tracks[2].enabled&&audioContext.state==='running'&&dictRecorder.state==='recording'));
   assert(await page.locator('#recording-progress').isVisible());await page.keyboard.press('Escape');
   await page.waitForFunction(()=>!dictRecorder&&!dictStarting&&!dictPending);
   assert.equal(posts.length,handsfreeMode?0:1);assert.equal(await page.locator('#prompt').inputValue(),draft);assert.deepEqual(errors,[]);
   console.log('PASS: stalled meter deadline, cancellation and late resume '+JSON.stringify({handsfreeMode,mobile}));return;
  }
  await page.waitForFunction(()=>dictRecorder?.state==='recording'&&!dictStarting);
  assert.equal(await progress.isVisible(),false);
  await page.evaluate(()=>{window.timeOffset=29000;vadVoice=150;vadLast=Date.now();});
  await page.waitForFunction(()=>recordingClock.textContent==='0:29');
  assert.equal(await page.evaluate(()=>dictRecorder.state),'recording','Clip remains active before 30 seconds');assert.equal(posts.length,0);
  await page.evaluate(()=>{window.timeOffset=30000;vadLast=Date.now();});await page.waitForFunction(()=>dictPending&&dictRecorder===null);
  while(!release)await new Promise(resolve=>setTimeout(resolve,5));
  assert.equal(posts.length,1,'Exactly one transcription when clip reaches 30 seconds');
  assert.equal(await page.evaluate(()=>window.stoppedAt.length),1);
  assert.equal(await page.evaluate(()=>window.stoppedAt[0]>=30000&&window.stoppedAt[0]<31000),true,'Capture stops at 30 seconds, not 60');
  assert.equal(await page.locator('#recording-progress').isVisible(),false);
  const status=handsfreeMode?page.locator('#voice-readiness'):progress;
  assert.equal(await page.locator('#settings-dialog').isVisible(),false);
  assert.equal(await status.isVisible(),true,'Auto-stop must show transcription in the composer');
  assert.match(await status.innerText(),/^Transcribing/);
  assert.equal(await progress.isVisible(),!handsfreeMode,'No duplicate hands-free status');
  await page.evaluate(()=>window.timeOffset=0);await page.locator('#dict-record').click();
  assert.equal(await status.isVisible(),false,'Cancel immediately, even before native IPC finishes');
  release();release=null;
  await page.waitForFunction(()=>!dictPending&&!dictRecorder&&!dictStarting);assert.deepEqual(errors,[]);
  assert.equal(await page.locator('#prompt').inputValue(),draft,'Canceled result must not change the draft');
  console.log('PASS: 30-second automatic clip limit '+JSON.stringify({handsfreeMode,native,mobile}));
 }finally{if(release)release();await context.close();}
}
(async()=>{
 const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-recording-limit-'));let browser;
 try{
  const executablePath=process.env.CHROME_BIN||(!process.env.HARKEN_BROWSER?'/usr/bin/google-chrome':undefined);
  browser=await playwright[engine].launch({headless:true,executablePath,env:{...process.env,HOME:home}});
  const base='http://127.0.0.1:'+server.address().port;
  for(const options of [{hung:true},{},{handsfreeMode:true},{native:true},{native:true,handsfreeMode:true}])await scenario(browser,base,options);
  for(const width of [320,390,430]){
   for(const handsfreeMode of [false,true]){
    await scenario(browser,base,{width,handsfreeMode});
    await scenario(browser,base,{width,handsfreeMode,hung:true});
   }
   await scenario(browser,base,{width,handsfreeMode:true,interrupt:true});
   console.log(`PASS: ${engine} ${width}px clip deadline, stalled startup, cancellation, late resume and interruption`);
  }
 }
 finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
