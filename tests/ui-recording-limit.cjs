'use strict';
// Synthetic clock, media and transports. Never records real audio or sends CLI input.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64);
async function scenario(browser,base,{handsfreeMode=false,native=false,mobile=false}={}){
 const context=await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1280,height:900},isMobile:mobile,hasTouch:mobile}),page=await context.newPage();
 const errors=[],posts=[];let release=null;
 page.on('pageerror',error=>errors.push(error.message));
 await context.addInitScript(()=>{
  window.timeOffset=0;const now=Date.now;Date.now=()=>now()+window.timeOffset;window.stoppedAt=[];
  const track={enabled:true,stop(){this.readyState='ended';},readyState:'live'};
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>({getTracks:()=>[track]})});
  window.MediaRecorder=class{static isTypeSupported(){return true;}start(){this.state='recording';window.clipStart=Date.now();}stop(){this.state='inactive';window.stoppedAt.push(Date.now()-window.clipStart);this.ondataavailable({data:new Blob(['synthetic'])});setTimeout(()=>this.onstop(),0);}};
  window.AudioContext=class{constructor(){this.state='running';}createAnalyser(){return{fftSize:256,getByteTimeDomainData(values){values.fill(128);}};}createMediaStreamSource(){return{connect(){}};}resume(){return Promise.resolve();}close(){return Promise.resolve();}};
 });
 function read(url){const p=new URL(url,base).pathname;if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};if(p==='/api/threads')return{threads:[{id,number:1,title:'Duration fixture',project:'/fixture',cli:'claude',status:'idle'}]};if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[{id:'local',configured:true,local:true,has_cost:false,model:'fixture'}]};return{messages:[]};}
 async function transcribe(payload){posts.push(payload);await new Promise(resolve=>release=resolve);return{provider:'local',model:'fixture',text:'Clip finished'};}
 if(native){await context.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);if(command==='dictation_transcribe')return transcribe(args.payload);throw Error('Unexpected native mutation '+command);});await context.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await context.route('**/api/**',async route=>{const request=route.request(),p=new URL(request.url()).pathname;if(request.method()==='GET')return route.fulfill({json:read(request.url())});assert.equal(p,'/api/dictation','No CLI send at recording limit');await route.fulfill({json:await transcribe(request.postDataJSON())}).catch(()=>{});});
 try{
  await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
  await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected)&&dictProviders.length);
  await page.locator(handsfreeMode?'#handsfree':'#dict-record').click();await page.waitForFunction(()=>dictRecorder?.state==='recording'&&!dictStarting);
  await page.evaluate(()=>{window.timeOffset=29000;vadVoice=150;vadLast=Date.now();});
  await page.waitForFunction(()=>recordingClock.textContent==='0:29');
  assert.equal(await page.evaluate(()=>dictRecorder.state),'recording','Clip remains active before 30 seconds');assert.equal(posts.length,0);
  await page.evaluate(()=>{window.timeOffset=30000;vadLast=Date.now();});await page.waitForFunction(()=>dictPending&&dictRecorder===null);
  while(!release)await new Promise(resolve=>setTimeout(resolve,5));
  assert.equal(posts.length,1,'Exactly one transcription when clip reaches 30 seconds');
  assert.equal(await page.evaluate(()=>window.stoppedAt.length),1);
  assert.equal(await page.evaluate(()=>window.stoppedAt[0]>=30000&&window.stoppedAt[0]<31000),true,'Capture stops at 30 seconds, not 60');
  assert.equal(await page.locator('#recording-progress').isVisible(),false);
  await page.evaluate(()=>window.timeOffset=0);await page.locator('#dict-record').click();release();release=null;
  await page.waitForFunction(()=>!dictPending&&!dictRecorder&&!dictStarting);assert.deepEqual(errors,[]);
  console.log('PASS: 30-second automatic clip limit '+JSON.stringify({handsfreeMode,native,mobile}));
 }finally{if(release)release();await context.close();}
}
(async()=>{
 const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-recording-limit-'));let browser;
 try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{handsfreeMode:true},{handsfreeMode:true,mobile:true},{native:true},{native:true,handsfreeMode:true}])await scenario(browser,base,options);}
 finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
