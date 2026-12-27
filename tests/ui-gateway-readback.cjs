'use strict';
// Gateway read-back failure with no local voice must not strand hands-free. Synthetic browser/media/HTTP only; never
// records, speaks or contacts a provider.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict'), http = require('node:http'), fs = require('node:fs'), path = require('node:path'), os = require('node:os');
(async () => {
 const server = http.createServer((req,res) => { const name = req.url === '/' ? 'index.html' : req.url.slice(1); if (!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name)) return res.writeHead(404).end(); res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'); res.end(fs.readFileSync(path.resolve(__dirname,'../ui',name))); });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const home = fs.mkdtempSync(path.join(os.tmpdir(), 'harken-gateway-readback-'));
 const browser = await chromium.launch({executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try {
 const page = await browser.newPage(), errors=[], speech=[], clips=[];
 let failSpeech;
 const speechResponse=new Promise(resolve=>{failSpeech=resolve;});
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{
  localStorage.setItem('harken.speechEngine','gateway');
  window.starts=0; window.spoken=[];
  Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>({getTracks:()=>[{stop(){}}]})}});
  window.MediaRecorder=class { static isTypeSupported(){return true;} start(){this.state='recording';window.starts++;} stop(){this.state='inactive';this.ondataavailable({data:new Blob(['synthetic'])});setTimeout(()=>this.onstop(),0);} };
  window.AudioContext=class {constructor(){this.state='running';}createAnalyser(){return {fftSize:256,getByteTimeDomainData(a){a.fill(128+window.level);}};}createMediaStreamSource(){return {connect(){}};}resume(){return Promise.resolve();}close(){return Promise.resolve();}};
  window.SpeechSynthesisUtterance=class {constructor(text){this.text=text;}};
  // No local voice at all: speakLocal() cannot speak, so the gateway fallback has nothing to fall back to.
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[],cancel(){},speak(u){window.spoken.push(u.text);},addEventListener(){}}});
 });
 let instance = 'b'.repeat(32), providerReads=0, unavailable=false, holdDiscovery=false, releaseDiscovery, override;
 const gateway={id:'gateway',name:'Test gateway',configured:true,local:false,has_cost:true,handsfree:true,speech:true,voice:'alloy',voices:['alloy','coral'],model:'fixture'};
 await page.route('**/api/**',async route=>{
  const req=route.request(),url=new URL(req.url());
  if (url.pathname === '/api/health') return route.fulfill({json:{status:'ok',mode:'read-only',server_version:'0.4.0',protocol_version:1}});
  if (url.pathname === '/api/speech') { speech.push(req.postDataJSON()); await speechResponse; return route.fulfill({status:503,json:{error:'gateway down'}}); }
  if (url.pathname === '/api/dictation') { clips.push(req.postDataJSON()); return route.fulfill({json:{provider:clips.at(-1).provider,model:'fixture',text:'Synthetic phrase'}}); }
  if(url.pathname==='/api/dictation/providers'){
   providerReads++;
   if(unavailable)return route.fulfill({status:503,json:{error:'Temporary failure'}});
   if(holdDiscovery)await new Promise(resolve=>{releaseDiscovery=resolve;});
  }
  let data;
  if(url.pathname==='/api/threads')data={voice_instance:instance,send_enabled:true,threads:[{id:'fixture',title:'Voice fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]};
  else if(url.pathname==='/api/dictation/providers')data=override??{voice_instance:instance,providers:[gateway]};
  else if(url.pathname==='/api/submission')data={submission:null};
  else data={messages:[{id:'old',role:'assistant',text:'Historical'}],notice:'Synthetic'};
  await route.fulfill({json:data});
 });
 await page.goto(`http://127.0.0.1:${server.address().port}/#token=fixture`);
 await page.locator('button.thread').filter({hasText:'Voice fixture'}).click();
 await page.waitForFunction(()=>document.querySelector('article'));
 await page.waitForFunction(()=>speechProvider() && statusReady.has(selected));
 assert.equal(await page.evaluate(()=>speechEngine()),'local','Ignore legacy browser-wide gateway preference');
 assert.equal(await page.locator('#dict-provider').inputValue(),'','Cloud-only list must not select a provider');
 const notice = page.locator('#settings-panel-voice #voice-provider');
 assert.equal(await notice.isVisible(),false);
 await page.locator('#dict-record').click();
 await notice.waitFor();
 assert.equal(await notice.innerText(),'Dictation: Off | Readback: On device');
 await page.locator('#dict-provider').selectOption('gateway');
 assert.match(await page.locator('#dict-consent-text').innerText(),/Test gateway.*billed.*each phrase/);
 await page.locator('#speech-engine').selectOption('gateway');
 assert.equal(await page.evaluate(()=>speechEngine()),'local');
 assert.match(await page.locator('#speech-consent-text').innerText(),/paid readback by Test gateway.*auto-read.*each chunk.*billed/);
 assert.equal(await notice.textContent(),'Dictation: Test gateway (gateway) / cloud off | Readback: On device');
 await page.locator('#speech-consent').check();
 assert.equal(await page.evaluate(()=>speechEngine()),'gateway');
 assert.equal(await notice.textContent(),'Dictation: Test gateway (gateway) / cloud off | Readback: Test gateway (gateway) / paid cloud');
 await page.locator('#settings-close').click();
 await page.locator('#handsfree').click();
 await page.locator('#dict-consent').waitFor();
 assert.equal(await page.evaluate(()=>window.starts),0,'Readback cannot authorize a recording');
 assert.equal(await page.locator('#dict-consent').isChecked(),false);
 assert.deepEqual([speech,clips],[[],[]]);
 await page.locator('#dict-consent').check();
 const originalSize = page.viewportSize();
 for (const width of [320,390,originalSize.width]) {
  await page.setViewportSize({...originalSize,width});
  assert.equal(await notice.innerText(),'Dictation: Test gateway (gateway) / paid cloud | Readback: Test gateway (gateway) / paid cloud');
  assert(await notice.evaluate(e=>e.clientWidth>0 && e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth));
 }
 await page.locator('#settings-close').click();
 assert.equal(await notice.isVisible(),false);
 await page.locator('#handsfree').click();
 await page.waitForFunction(()=>dictRecorder?.state==='recording');
 assert.equal(await page.locator('#dict-record').getAttribute('aria-label'),'Stop hands-free');
 assert.doesNotMatch(await page.locator('.composer-wrap').innerText(),/gateway|cloud|billed|provider|Dictation:|Readback:/i);
 const before = await page.evaluate(()=>window.starts);
 // Read-back stops the microphone, the gateway call fails, and there is no local voice to continue with.
 await page.evaluate(()=>speakText('Read this reply'));
 // Hold the failure until the browser has actually observed muted capture.
 // A fast fixture response could otherwise resume before the next frame.
 await page.waitForFunction(()=>speaking&&!dictRecorder);
 assert.equal(await page.locator('#recording-progress').isVisible(),false);
 failSpeech();
 await page.waitForFunction(count=>window.starts>count&&dictRecorder?.state==='recording',before);
 assert.equal(speech.length,1); assert.equal(speech[0].provider,'gateway'); assert.equal(speech[0].voice,'alloy');
 assert.deepEqual(await page.evaluate(()=>window.spoken),[]);
 assert.equal(await page.evaluate(()=>handsfree),true);
 assert.equal(await page.evaluate(()=>speaking),false);
 await page.evaluate(()=>{vadVoice=200;dictStop();});
 await page.waitForFunction(()=>!dictPending && document.getElementById('prompt').value==='Synthetic phrase');
 assert.equal(clips.length,1);assert.equal(clips[0].provider,'gateway');
 await page.locator('#handsfree').click();
 await page.evaluate(()=>openVoiceSettings());
 await page.locator('#dict-vocab').fill('old hint');
 await page.locator('#dict-context').check();
 assert.equal(clips[0].voice_instance,instance); assert.equal(speech[0].voice_instance,instance);
 // Miss the entire restart between polls: even the gateway name and server URL are unchanged.
 const initial=providerReads, starts=await page.evaluate(()=>window.starts);
 instance = 'c'.repeat(32);unavailable=true;
 await page.evaluate(()=>refresh());
 await page.waitForFunction(()=>document.getElementById('dict-status').textContent.includes('configuration unavailable'));
 assert.equal(await page.locator('#dict-provider').inputValue(),'');
 assert.equal(await page.locator('#speech-engine').inputValue(),'local');
 for(let i=0;i<3;i++)await page.evaluate(()=>refresh());
 assert.equal(providerReads,initial+1,'Rapid polls must not hammer failed discovery');
 unavailable=false;
 await page.evaluate(()=>{const now=Date.now;window.offset=0;Date.now=()=>now()+window.offset;});
 // refresh() skips concurrent reads. Advance the test clock and start the
 // requested poll together, after any scheduled read has finished.
 const retryPoll=(advance=31000)=>page.evaluate(async ms=>{
  while(busy)await new Promise(requestAnimationFrame);
  window.offset+=ms;await refresh();
 },advance);
 const invalid=[{providers:[gateway]},{voice_instance:'invalid',providers:[gateway]},
  {voice_instance:'a'.repeat(32),providers:[gateway]},{voice_instance:[instance],providers:[gateway]},
  ...[[null],[{}],[{...gateway,configured:'true'}],[{...gateway,id:' '}],[{...gateway,voices:[null]}],[gateway,gateway],
   [{...gateway,id:'local',local:true,has_cost:false},null]].map(providers=>({voice_instance:instance,providers}))];
 for(const bad of invalid){
  const before=providerReads;override=bad;
  await retryPoll();
  await page.waitForFunction(()=>!busy&&providerRetryAt>Date.now(),null,{timeout:2000});
  assert.equal(providerReads,before+1,'Invalid listing must remain retryable');
  assert.match(await page.locator('#dict-status').innerText(),/configuration unavailable/);
  assert.equal(await page.locator('#dict-provider option:not([disabled])').count(),0);
  assert(await page.locator('#speech-engine option[value=gateway]').evaluate(option=>option.disabled));
  assert.equal(await page.locator('#speech-engine').inputValue(),'local');
 }
 override=undefined;holdDiscovery=true;const beforeRecovery=providerReads;
 await retryPoll();
 for(let i=0;!releaseDiscovery&&i<200;i++)await page.waitForTimeout(5);
 assert(releaseDiscovery,'Successful refresh retries failed discovery');
 await page.evaluate(()=>refresh());assert.equal(providerReads,beforeRecovery+1,'Only one discovery in flight');
 holdDiscovery=false;releaseDiscovery();
 await page.waitForFunction(id=>voiceInstance===id && speechProvider(),instance,{timeout:3000});
 assert.doesNotMatch(await page.locator('#dict-status').textContent(),/configuration unavailable/);
 await page.evaluate(()=>refresh());assert.equal(providerReads,beforeRecovery+1,'Successful discovery ends retries');
 assert.equal(await page.evaluate(()=>window.starts),starts);assert.equal(clips.length,1);assert.equal(speech.length,1);
 assert.equal(await page.locator('#dict-provider').inputValue(),'');
 assert.equal(await page.locator('#dict-vocab').inputValue(),'');
 assert.equal(await page.locator('#dict-context').isChecked(),false);
 assert.equal(await page.locator('#capture-review audio').getAttribute('src'),null);
 assert.equal(await page.locator('#speech-engine').inputValue(),'local');
 assert.equal(await notice.textContent(),'Dictation: Off | Readback: On device');
 await page.locator('#dict-provider').selectOption('gateway');
 assert.equal(await page.locator('#dict-consent').isChecked(),false);
 await page.locator('#dict-consent').check();
 assert.equal(await page.evaluate(()=>speechEngine()),'local','Transcription cannot authorize reply uploads');
 await page.locator('#speech-engine').selectOption('gateway');
 await page.locator('#speech-consent').check();
 await page.locator('#speech-consent').uncheck();
 assert.equal(await notice.innerText(),'Dictation: Test gateway (gateway) / paid cloud | Readback: On device');
 assert.equal(await page.locator('#dict-consent').isChecked(),true);
 await page.evaluate(()=>speakText('Keep this local'));
 assert.equal(speech.length,1);
 // An authoritative empty listing or an unconfigured gateway is not a failure.
 for(const [key,providers] of [['d',[]],['e',[{...gateway,configured:false}]]]){
  instance=key.repeat(32);override={voice_instance:instance,providers};
  await page.evaluate(()=>refresh());await page.waitForFunction(id=>voiceInstance===id,instance);
  const finished=providerReads;await retryPoll();
  assert.equal(providerReads,finished,'Valid no-provider response must end retries');
  assert.doesNotMatch(await page.locator('#dict-status').textContent(),/configuration unavailable/);
  assert.equal(await page.locator('#dict-provider option:not([disabled])').count(),0);
  assert.equal(await page.locator('#dict-provider option').count(),providers.length+1);
 }
 assert.equal(clips.length,1);assert.equal(speech.length,1);
 const local={id:'local',model:'Fixture CPU',configured:true,local:true,has_cost:false};
 const choice=page.locator('#dict-provider');
 // Neither endpoint supplies an identity: only the independently valid local
 // entry is usable. A verified listing must still be able to restore options.
 for(const [threadId,providerId] of [['bad','bad'],[undefined,'bad'],['bad',undefined],[undefined,'a'.repeat(32)]]){
  instance=threadId;override={voice_instance:providerId,providers:[gateway,local]};
  await retryPoll();await page.waitForFunction(()=>providerRetryAt>Date.now(),null,{timeout:3000});
  assert.equal(await choice.locator('option:enabled').count(),0,'Malformed or mismatched identity cannot qualify as legacy');
  assert(await page.locator('#speech-engine option[value=gateway]').evaluate(o=>o.disabled));
 }
 // Start a new verified connection before losing both IDs so the first retry
 // uses the initial backoff rather than the cap from the failure cases.
 instance='2'.repeat(32);override={voice_instance:instance,providers:[]};await retryPoll();
 await page.waitForFunction(id=>voiceInstance===id,instance);
 instance=undefined;override={providers:[gateway,local]};
 await page.evaluate(()=>refresh());await page.waitForFunction(()=>providerRetryAt>Date.now(),null,{timeout:3000});
 assert.equal(await choice.inputValue(),'local','Missing identity must not drop local dictation');
 assert.equal(await choice.isEnabled(),true);
 assert.equal(await choice.locator('option[value=local]').evaluate(o=>o.disabled),false);
 assert.equal(await choice.locator('option[value=gateway]:enabled').count(),0);
 assert.equal(await notice.innerText(),'Dictation: Local on server | Readback: On device');
 assert(await page.locator('#speech-engine option[value=gateway]').evaluate(o=>o.disabled));
 const mixedReads=providerReads;await page.evaluate(()=>refresh());assert.equal(providerReads,mixedReads);
 await page.locator('#settings-close').click();await page.locator('#prompt').fill('Draft');
 const mic=page.locator('#dict-record');await mic.click();await page.waitForFunction(()=>dictRecorder?.state==='recording');
 await retryPoll(3500);await page.waitForFunction(()=>providerRetryAt>Date.now());
 assert.equal(providerReads,mixedReads+1);assert.equal(await choice.inputValue(),'local');
 assert.equal(await mic.getAttribute('aria-label'),'Stop recording and transcribe');assert.equal(clips.length,1);
 await mic.click();await page.waitForFunction(()=>!dictRecorder&&!dictPending&&document.getElementById('prompt').value.includes('Synthetic phrase'),null,{timeout:3000});
 assert.equal(await page.locator('#prompt').inputValue(),'Draft\nSynthetic phrase');
 assert.equal(clips.length,2);assert.equal(clips[1].provider,'local');assert.equal(clips[1].voice_instance,undefined);
 // A new identity during backoff must not inherit the old recording even
 // before a provider response can arrive. Stop cannot upload it anywhere.
 await mic.click();await page.waitForFunction(()=>dictRecorder?.state==='recording');
 instance='f'.repeat(32);override={voice_instance:instance,providers:[gateway,local]};
 holdDiscovery=true;releaseDiscovery=null;await retryPoll(0);
 if(await mic.getAttribute('aria-label')==='Stop recording and transcribe')await mic.click();
 await page.waitForFunction(()=>!dictRecorder&&!dictPending);
 assert.equal(clips.length,2,'A recording cannot cross a changed server identity');
 assert.equal(await page.locator('#prompt').inputValue(),'Draft\nSynthetic phrase');
 await page.evaluate(()=>openVoiceSettings());await retryPoll();
 for(let i=0;!releaseDiscovery&&i<200;i++)await page.waitForTimeout(5);
 assert(releaseDiscovery);holdDiscovery=false;releaseDiscovery();
 await page.waitForFunction(()=>Boolean(speechProvider()),null,{timeout:3000});
 assert.equal(await choice.inputValue(),'local');assert.equal(await page.locator('#speech-engine').inputValue(),'local');
 await choice.selectOption('gateway');assert.equal(await page.locator('#dict-consent').isChecked(),false);
 assert.equal(await page.locator('#speech-consent').isChecked(),false);
 // A no-ID empty response must not permanently end discovery.
 instance=undefined;override={providers:[]};await page.evaluate(()=>refresh());
 await page.waitForFunction(()=>!speechProvider()&&!busy&&providerRetryAt>Date.now(),null,{timeout:3000});
 const emptyReads=providerReads;
 instance='1'.repeat(32);override={voice_instance:instance,providers:[local]};await retryPoll();
 await page.waitForFunction(id=>voiceInstance===id&&dictProvider()?.id==='local',instance,{timeout:3000});
 assert.equal(providerReads,emptyReads+1,'Unverified empty discovery must recover');
 assert.equal(await choice.inputValue(),'local');assert.equal(await page.evaluate(()=>window.starts),starts+2);
 assert.equal(clips.length,2);assert.equal(speech.length,1);
 assert.deepEqual(errors,[]); console.log('PASS: separate connection-scoped gateway grants, hands-free capture and readback failure recovery');
 } finally {await browser.close();server.close();fs.rmSync(home,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
