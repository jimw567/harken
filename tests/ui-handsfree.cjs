'use strict';
// Synthetic browser/media/HTTP only; never records or contacts a provider.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict'), http = require('node:http'), fs = require('node:fs'), path = require('node:path'), os = require('node:os');
(async () => {
 const server = http.createServer((req,res) => { const name = req.url === '/' ? 'index.html' : req.url.slice(1); if (!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name)) return res.writeHead(404).end(); res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'); res.end(fs.readFileSync(path.resolve(__dirname,'../ui',name))); });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const home = fs.mkdtempSync(path.join(os.tmpdir(), 'harken-handsfree-'));
 const browser = await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try {
 const page = await browser.newPage(), sends=[], errors=[]; let status='idle', messages=[{id:'old',role:'assistant',text:'Historical'}];
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{
  window.level=0; window.stops=0; window.spoken=[];
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>({getTracks:()=>[{stop(){window.stops++;}}]})});
  window.MediaRecorder=class { static isTypeSupported(){return true;} start(){this.state='recording';} stop(){this.state='inactive';this.ondataavailable({data:new Blob(['synthetic'])});setTimeout(()=>this.onstop(),0);} };
  window.AudioContext=class {constructor(){this.state='running';this.currentTime=0;this.destination={};}createAnalyser(){return {fftSize:256,getByteTimeDomainData(a){a.fill(128+window.level);}};}createMediaStreamSource(){return {connect(){}};}createGain(){return{gain:{setValueAtTime(){},linearRampToValueAtTime(){}},connect(){},disconnect(){}};}createOscillator(){return{frequency:{setValueAtTime(){}},connect(){},disconnect(){},start(){},stop(){setTimeout(()=>this.onended?.(),10);}};}resume(){return Promise.resolve();}close(){return Promise.resolve();}};
  window.SpeechSynthesisUtterance=class {constructor(text){this.text=text;}};
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{localService:true,lang:'en-US'}],cancel(){},speak(u){if(['Draft ready','Ready for prompt','Over and out','Discarded','Stopped listening','Not sent. Say over and out again.'].includes(u.text)){(window.cues||=[]).push(u.text);u.onstart?.();setTimeout(()=>u.onend?.(),10);}else{window.spoken.push(u.text);window.utterance=u;}}}});
 });
 await page.route('**/api/**',async route=>{
      if (new URL(route.request().url()).pathname === '/api/health') return route.fulfill({json:{status:'ok',server_version:'0.5.0',protocol_version:1}});const req=route.request(),url=new URL(req.url()); let data;
  if(req.method()==='POST'){
   if(url.pathname==='/api/dictation') data={provider:'local',model:'fixture',text:'VAD synthetic draft'};
   else {assert.equal(url.pathname,'/api/send');const body=req.postDataJSON();sends.push(body);data={submission:{state:'accepted',thread:body.thread,request_id:body.request_id}};}
  }
  else if(url.pathname==='/api/threads')data={threads:[{id:'fixture',title:'Voice fixture',project:'/fixture',server:'fixture',cli:'claude',status}]};
  else if(url.pathname==='/api/dictation/providers')data={providers:[{id:'local',configured:true,local:true,has_cost:false,model:'fixture'}]};
  else if(url.pathname==='/api/submission')data={submission:null};
  else data={messages,notice:'Synthetic'};
  await route.fulfill({json:data});
 });
 await page.goto(`http://127.0.0.1:${server.address().port}/#token=fixture`);
 await page.locator('button.thread').filter({hasText:'Voice fixture'}).click();
 await page.waitForFunction(()=>document.querySelector('article'));
 await page.locator('#settings-trigger').click();
 await page.locator('#settings-tab-voice').click();
 await page.locator('#auto-read').check(); await page.locator('#settings-close').click(); await page.evaluate(()=>refresh());
 assert.deepEqual(await page.evaluate(()=>window.spoken),[]);
 messages.push({id:'new',role:'assistant',text:'New answer\n\n```js\nsecretCode()\n```'});
 await page.evaluate(()=>refresh()); await page.waitForFunction(()=>window.spoken.length===1);
 assert(! (await page.evaluate(()=>window.spoken[0])).includes('secretCode'));
 await page.locator('#speech-stop').click();
 await page.evaluate(() => {
   readSnapshots.delete(selected);readPending.delete(selected);
   observeReadback(selected, 'working', [{id:'baseline',role:'assistant',text:'Old'}]);
   observeReadback(selected, 'working', [{id:'baseline',role:'assistant',text:'Old'}, {id:'progress',role:'assistant',text:'First progress'}]);
   observeReadback(selected, 'idle', [{id:'baseline',role:'assistant',text:'Old'}, {id:'progress',role:'assistant',text:'First progress'}, {id:'final',role:'assistant',text:'Then final'}]);
 });
 assert.equal(await page.evaluate(()=>window.spoken.at(-1)),'First progress','Readback starts while working');
 await page.evaluate(()=>window.utterance.onend());
 assert.equal(await page.evaluate(()=>window.spoken.at(-1)),'Then final','Later blocks follow immediately without repeating progress');
 await page.locator('#speech-stop').click();
 await page.locator('#handsfree').click();
 await page.waitForFunction(()=>dictRecorder?.state==='recording');
 assert.equal(await page.locator('#handsfree').getAttribute('aria-pressed'),'true');
 assert.equal(await page.locator('#handsfree svg').count(),1);
 assert.equal(await page.locator('#handsfree').textContent(),'');
 assert.equal(await page.locator('#prompt').isVisible(),false);
 assert.equal(await page.locator('#recording-progress').isVisible(),true);
 await page.evaluate(()=>voiceTranscript('First dictated line\nSecond dictated line\nThird dictated line\nFourth dictated line',voiceEpoch,selected));
 assert.equal(await page.locator('#prompt').isVisible(),true);
 assert((await page.locator('#prompt').boundingBox()).height > 60);
 await page.evaluate(()=>voiceTranscript('discard',voiceEpoch,selected));
 // Embedded commands and ordinary partial phrases never trigger sends.
 // Exact punctuation/spacing normalization is narrow.
 for (const text of ['hey harken over and out', 'hey harken discard', 'hey harken stop listening', 'okay buddy over and out', 'okay buddy discard', 'okay buddy stop listening', 'OK buddy over and out', 'please discard this', 'please stop listening now', 'send it', 'submit', 'over and outs', 'please over and out now', 'the oberand out', 'o-brand out now', 'open brand out', 'it is over and now we start', 'over. and out', 'over\nand out', 'over and\nout', 'stop\nlistening']) {
   await page.evaluate(text => {voiceTranscript('discard',voiceEpoch,selected);voiceTranscript(text,voiceEpoch,selected);},text);
   assert.equal(sends.length,0,text); assert.equal(await page.locator('#prompt').inputValue(),text);
   assert.equal(await page.evaluate(()=>handsfree),true,text);
 }
 for (const phrase of ['submit message','SUBMIT MESSAGE!','summit message','Summit message.','over n out','over & out','over and doubt']) {
   await page.evaluate(phrase=>{voiceTranscript('discard',voiceEpoch,selected);voiceTranscript('Keep this draft',voiceEpoch,selected);voiceTranscript(phrase,voiceEpoch,selected);},phrase);
   assert.equal(await page.locator('#prompt').inputValue(),'Keep this draft',phrase);
   assert.equal(sends.length,0,phrase);
   assert.match(await page.locator('#voice-feedback').textContent(),/NOT SENT:.*Draft unchanged/);
   assert.equal(await page.evaluate(()=>handsfree),true);
 }
 // A listener who cannot see the notice hears it once, then can speak again.
 await page.evaluate(()=>{window.cues=[];voiceTranscript('over and doubt',voiceEpoch,selected);});
 await page.waitForFunction(()=>dictRecorder?.state==='recording');
 assert.deepEqual(await page.evaluate(()=>window.cues),['Not sent. Say over and out again.']);
 await page.evaluate(()=>{voiceTranscript('discard',voiceEpoch,selected);window.cues=[];voiceTranscript('over and doubt',voiceEpoch,selected);});
 await page.waitForFunction(()=>dictRecorder?.state==='recording');
 assert(!(await page.evaluate(()=>window.cues)).includes('Not sent. Say over and out again.'),'Nothing to send without a draft');
 for (const phrase of ['discard', 'DISCARD!', '  discard.  ']) {
   await page.evaluate(phrase=>voiceTranscript(phrase,voiceEpoch,selected),phrase);
   assert.equal(await page.locator('#prompt').inputValue(),'');
   assert.match(await page.locator('#voice-feedback').textContent(),/discard/);
 }
 await page.evaluate(()=>voiceTranscript('okay buddy\nover and out',voiceEpoch,selected));
 await page.evaluate(()=>voiceTranscript('Oberand out. Over and out.',voiceEpoch,selected));
 assert.equal(sends.length,0); assert.equal(await page.evaluate(()=>handsfree),false);
 assert.equal(await page.locator('#prompt').inputValue(),'okay buddy\nover and out');
 if (await page.locator('#settings-dialog').isVisible()) await page.locator('#settings-close').click();
 await page.locator('#handsfree').click(); await page.waitForFunction(()=>Boolean(dictRecorder));
 await page.evaluate(()=>voiceTranscript('DISCARD!',voiceEpoch,selected)); assert.equal(await page.locator('#prompt').inputValue(),'');
 await page.evaluate(()=>{voiceTranscript('/clear',voiceEpoch,selected);voiceTranscript('over and out',voiceEpoch,selected);}); assert.equal(sends.length,0);
 assert.match(await page.locator('#voice-feedback').textContent(), /NOT SENT: Voice sending commands/);
 // The new phrase must still reject screenshots and stale thread/epoch input.
 await page.evaluate(()=>{
   voiceTranscript('discard',voiceEpoch,selected);voiceTranscript('Reviewed draft',voiceEpoch,selected);
   screenshotDrafts.set(selected,{});voiceTranscript('over and out',voiceEpoch,selected);screenshotDrafts.delete(selected);
 });
 assert.equal(sends.length,0);assert.match(await page.locator('#voice-feedback').textContent(), /Screenshot requires explicit/);
 await page.evaluate(()=>{
   voiceTranscript('over and out',voiceEpoch - 1,selected);
   voiceTranscript('over and out',voiceEpoch,'other-thread');
 });
 assert.equal(sends.length,0);assert.equal(await page.locator('#prompt').inputValue(),'Reviewed draft');
 status='working'; await page.waitForFunction(()=>!busy); await page.evaluate(()=>refresh());
 await page.evaluate(()=>voiceTranscript('over and out',voiceEpoch,selected));assert.equal(sends.length,0,'Voice never queues work while CLI is busy');
 status='idle';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 const sendPhrases = ['over and out', 'OVER AND OUT!', '  over   and   out.  ', 'OBERAND out.', 'O-Brand out.', 'o brand out', 'Over and now.'];
 for (const phrase of sendPhrases) {
   await page.evaluate(phrase=>{
     submissions.delete(selected);save('submission',selected,null);
     voiceTranscript('discard',voiceEpoch,selected);voiceTranscript('Reviewed draft',voiceEpoch,selected);
     voiceTranscript(phrase,voiceEpoch,selected);voiceTranscript(phrase,voiceEpoch,selected);
   },phrase);
   await page.waitForFunction(()=>!sending);assert.equal(sends.at(-1).text,'Reviewed draft');assert.equal(sends.length,sendPhrases.indexOf(phrase)+1,'Repeated control utterance must not duplicate a send');
   assert.equal(await page.locator('#voice-feedback').isVisible(), false);
   assert.equal(await page.evaluate(()=>voiceSendTracking),null);
   assert.equal(await page.evaluate(()=>submissions.get(selected).state),'accepted');
   status='working';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
   status='done';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 }
 assert.equal(sends.length,sendPhrases.length);
 await page.evaluate(()=>speakText('Read this')); assert.equal(await page.evaluate(()=>speaking),true);
 await page.waitForFunction(()=>!dictRecorder); await page.evaluate(()=>window.utterance.onend());
 await page.waitForFunction(()=>dictRecorder?.state==='recording');
 await page.evaluate(()=>{speakText('Again');voiceTranscript('STOP LISTENING!',voiceEpoch,selected);window.utterance.onend();});
 await page.waitForTimeout(100); assert.equal(await page.evaluate(()=>handsfree),false); assert.equal(await page.evaluate(()=>Boolean(dictRecorder)),false);
 assert.match(await page.locator('#voice-feedback').textContent(), /stop listening/);
 if (await page.locator('#settings-dialog').isVisible()) await page.locator('#settings-close').click();
 await page.locator('#handsfree').click(); await page.waitForFunction(()=>Boolean(dictRecorder)); await page.keyboard.press('Escape');
 await page.waitForTimeout(100); assert.equal(await page.evaluate(()=>handsfree),false);
 await page.locator('#prompt').fill('');
 if (await page.locator('#settings-dialog').isVisible()) await page.locator('#settings-close').click();
 await page.locator('#handsfree').click(); await page.waitForFunction(()=>Boolean(dictRecorder));
 // Real detector path: silent calibration, >=300ms voiced frames, then 1500ms silence.
 await page.waitForTimeout(200); await page.evaluate(()=>window.level=3);
 await page.waitForTimeout(180); await page.evaluate(()=>window.level=0);
 await page.waitForFunction(()=>document.getElementById('prompt').value==='VAD synthetic draft');
 await page.keyboard.press('Escape'); await page.waitForTimeout(100);
 assert.equal(sends.length,sendPhrases.length);
 // Pre-dispatch validation failures must not attach a voice cue to a later
 // manually typed send that happens to use this thread.
 await page.locator('#handsfree').click();await page.waitForFunction(()=>Boolean(dictRecorder));
 await page.evaluate(()=>{voiceTranscript('x'.repeat(33000),voiceEpoch,selected);voiceTranscript('over and out',voiceEpoch,selected);});
 await page.waitForTimeout(30);assert.equal(sends.length,sendPhrases.length);assert.equal(await page.evaluate(()=>voiceSendTracking),null);
 await page.keyboard.press('Escape');
 assert.deepEqual(errors,[]); console.log('Synthetic hands-free browser tests passed');
 } finally {await browser.close();server.close();fs.rmSync(home,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
