'use strict';
// Mocked MediaRecorder/getUserMedia and HTTP only; never accesses a device/cloud.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert=require('node:assert/strict'), fs=require('node:fs'), path=require('node:path'), http=require('node:http'), os=require('node:os');
(async()=>{
  const server=http.createServer((req,res)=>{
    const name=req.url==='/'?'index.html':req.url.slice(1);
    if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name)) return res.writeHead(404).end();
    res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');
    res.end(fs.readFileSync(path.resolve(__dirname,'../ui',name)));
  });
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-dictation-'));
  const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
  try{
    const page=await browser.newPage(), calls=[], errors=[];
    let delayResponse=false, releaseResponse, transcriptOverride=null, failLocal=false, failPaid=null;
    // Readable answers: only the last one is a transcript, of silence.
    const answers={empty:{},nothing:null,untyped:{provider:'deepgram',text:7},other:{provider:'openai',text:'Wrong provider'},silence:{provider:'deepgram',model:'fixture',text:''}};
    page.on('pageerror',e=>errors.push(e.message));
    await page.addInitScript(()=>{
      window.micStops=0;
      const later=window.setTimeout;window.setTimeout=(run,ms,...rest)=>later(run,ms===110000&&window.shortUpload?60:ms,...rest);
      Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
        if(window.deferMic) await new Promise(resolve=>window.resolveMic=resolve);
        return {getTracks:()=>[{stop(){window.micStops++;}}]};
      }});
      window.MediaRecorder=class {
        static isTypeSupported(){return true;}
        start(){this.state='recording';}
        stop(){this.state='inactive';this.ondataavailable({data:new Blob(['synthetic-audio'])});setTimeout(()=>this.onstop(),0);}
      };
    });
    await page.route('**/api/**',async route=>{
      if (new URL(route.request().url()).pathname === '/api/health') return route.fulfill({json:{status:'ok',server_version:'0.5.0',protocol_version:1}});
      const req=route.request(), url=new URL(req.url());let data;
      if(req.method()==='POST'){
        assert.equal(url.pathname,'/api/dictation');const p=req.postDataJSON();calls.push(p);
        if(failLocal && p.provider==='local') return route.fulfill({status:503,json:{error:'Local failure'}});
        if(failPaid in answers) return route.fulfill({json:answers[failPaid]});
        if(failPaid==='unexplained') return route.fulfill({status:500,json:{}});
        if(failPaid==='network') return route.abort();
        if(failPaid==='gateway') return route.fulfill({status:504,contentType:'text/html',body:'<h1>Gateway timeout</h1>'});
        if(failPaid==='garbled') return route.fulfill({contentType:'application/json',body:'{"text":'});
        if(failPaid==='timeout') return; // Never answered.
        if(failPaid==='refused') return route.fulfill({status:400,json:{error:'Provider refused'}});
        if(delayResponse) await new Promise(resolve=>releaseResponse=resolve);
        data={provider:p.provider,model:'fixture',context:p.context,text:transcriptOverride ?? (p.context?'Hints transcript':'Raw transcript')};
      } else if(url.pathname==='/api/dictation/providers') data={voice_instance:'b'.repeat(32),providers:[{id:'local',model:'CPU int8',configured:true,local:true,has_cost:false},{id:'openai',model:'fixture',configured:true},{id:'deepgram',model:'fixture',configured:true}]};
      else if(url.pathname==='/api/threads') data={voice_instance:'b'.repeat(32),threads:[{id:'a'.repeat(64),title:'Dictation fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]};
      else if(url.pathname==='/api/submission') data={submission:null};
      else data={messages:[],notice:'Synthetic'};
      await route.fulfill({json:data});
    });
    const native = process.env.HARKEN_TEST_NATIVE === '1';
    if (native) {
      await page.route('**/api/**', route => {
      if (new URL(route.request().url()).pathname === '/api/health') return route.fulfill({json:{status:'ok',server_version:'0.5.0',protocol_version:1}}); throw new Error('Native voice must not use frontend HTTP: ' + route.request().url()); });
      await page.exposeFunction('nativeFixture', async (command, args) => {
        if (command === 'app_info') return {version:'0.5.0',protocol_version:1};
        if (command === 'get_json' && args.path === '/api/health') return {server_version:'0.5.0',protocol_version:1};
        if (command === 'connect' || command === 'disconnect') return null;
        if (command === 'dictation_transcribe') {
          calls.push(args.payload);
          if (failLocal && args.payload.provider==='local') throw Error('Local failure');
          if (failPaid in answers) return answers[failPaid];
          if (failPaid) return {rejected:failPaid}; // Tauri rejects with a plain string.
          if (delayResponse) await new Promise(resolve=>releaseResponse=resolve);
          return {provider:args.payload.provider, model:'fixture', text:transcriptOverride ?? (args.payload.context?'Hints transcript':'Raw transcript')};
        }
        assert.equal(command, 'get_json');
        if (args.path === '/api/dictation/providers') return {voice_instance:'b'.repeat(32),providers:[{id:'local',model:'CPU int8',configured:true,local:true,has_cost:false},{id:'deepgram',model:'fixture',configured:true}]};
        if (args.path === '/api/threads') return {voice_instance:'b'.repeat(32),threads:[{id:'a'.repeat(64),title:'Dictation fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]};
        if (args.path.startsWith('/api/submission')) return {submission:null};
        return {messages:[],notice:'Synthetic',items:[]};
      });
      await page.addInitScript(()=>{
        window.__TAURI__={core:{invoke:async(command,args)=>{const result=await window.nativeFixture(command,args);if(result?.rejected)throw result.rejected;return result;}}};
        window.spoken=[];
        Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{localService:true,lang:'en-US'}],cancel(){},speak(u){if(['Draft ready','Ready for prompt','Over and out','Discarded','Stopped listening'].includes(u.text)){u.onstart?.();setTimeout(()=>u.onend?.(),10);}else window.spoken.push(u.text);}}});
        window.SpeechSynthesisUtterance=class {constructor(text){this.text=text;}};
      });
    }
    await page.goto(`http://127.0.0.1:${server.address().port}/#token=synthetic`);
    if (native) {
      await page.locator('#ssh-target').fill('fixture');
      await page.locator('#server-token').fill('synthetic');
      await page.locator('#connect-button').click();
    }
    await page.locator('button.thread').filter({hasText:'Dictation fixture'}).click();
    if (!(await page.locator('#settings-dialog').isVisible())) await page.locator('#settings-trigger').click();
    await page.locator('#settings-tab-voice').click();
    await page.waitForFunction(()=>dictProvider()?.id==='local');
    const notice = page.locator('#settings-panel-voice #voice-provider');
    assert.equal(await notice.innerText(),'Dictation: Local on server | Readback: On device');
    assert.match(await page.locator('#settings-panel-voice #dict-privacy').innerText(),/Audio travels to the Harken server host/);
    await page.locator('#settings-close').click();
    assert.equal(await notice.isVisible(),false);
    assert.equal(await page.locator('.composer-wrap #voice-provider, [aria-describedby~="voice-provider"]').count(),0);
    await page.locator('#dict-record').click();
    await page.locator('#recording-progress').waitFor();
    assert.equal(await page.locator('#dict-record').getAttribute('aria-label'),'Stop recording and transcribe');
    assert.equal(calls.length,0);
    assert.equal(await page.locator('#dict-opt-in').evaluate(e=>e.hidden),true);
    await page.keyboard.press('Escape');
    await page.waitForTimeout(50);
    assert.equal(calls.length,0);
    const progress=page.locator('.composer #transcription-progress');
    const viewport=page.viewportSize();
    await page.setViewportSize({width:320,height:700});
    delayResponse=true;
    await page.keyboard.press('Control+Shift+D');
    await page.getByRole('button',{name:'Stop recording and transcribe',exact:true}).click();
    while(!releaseResponse) await new Promise(resolve=>setTimeout(resolve,10));
    assert.equal(await progress.isVisible(),true,'Pending transcription must be visible with settings closed');
    assert.equal(await progress.innerText(),'Transcribing...');
    assert.equal(await page.locator('#settings-dialog').isVisible(),false);
    assert.equal(await page.getByRole('button',{name:'Cancel transcription'}).isEnabled(),true);
    const bounds=await progress.boundingBox();
    assert(bounds.x>=0 && bounds.x+bounds.width<=320 && bounds.y+bounds.height<=700);
    await page.evaluate(async()=>{await refresh();await refresh();});
    assert.deepEqual(await progress.boundingBox(),bounds);
    delayResponse=false;releaseResponse();releaseResponse=null;
    await page.waitForFunction(()=>document.getElementById('dict-status').textContent.includes('Transcript added'));
    assert.equal(await progress.isVisible(),false);
    await page.setViewportSize(viewport);
    assert.equal(calls.length,1);
    assert.equal(await page.locator('#prompt').inputValue(),'Raw transcript');
    await page.locator('#prompt').fill('');
    await page.locator('#dict-results').evaluate(e=>e.replaceChildren());
    calls.length=0;
    if (!(await page.locator('#settings-dialog').isVisible())) await page.locator('#settings-trigger').click();
    await page.locator('#settings-tab-voice').click();
    assert(!(await page.locator('#dict-compare').isDisabled()));
    assert.equal(await page.locator('#dict-provider').inputValue(),'local');
    assert((await page.locator('#dict-compare').textContent()).includes('local runs'));
    assert((await page.locator('#dict-privacy').textContent()).includes('no cloud audio upload'));
    await page.locator('#dict-vocab').fill('Harken');
    await page.locator('#dict-compare').click();
    await page.waitForFunction(()=>document.querySelectorAll('#dict-results section').length===2);
    assert.equal(calls.length,2);assert.equal(calls[0].audio_base64,calls[1].audio_base64);
    assert.equal(calls[0].context,false);assert.equal(calls[0].vocabulary,'');assert.equal(calls[1].context,true);assert.equal(calls[1].vocabulary,'Harken');
    await page.locator('#dict-results button').first().click();
    assert.equal(await page.locator('#prompt').inputValue(),'Raw transcript');assert.equal(calls.length,2);
    assert.equal(calls[0].provider,'local');
    await page.locator('#dict-context').check();
    await page.locator('#dict-provider').selectOption('deepgram');
    assert.equal(await page.locator('#dict-vocab').inputValue(),'');
    assert.equal(await page.locator('#dict-context').isChecked(),false);
    assert.equal(await page.locator('#dict-results section').count(),0);
    assert.equal(await page.locator('#capture-review audio').getAttribute('src'),null);
    assert(await page.locator('#dict-transcribe').isDisabled());
    assert(await page.locator('#dict-compare').isDisabled());
    assert.match(await page.locator('#dict-consent-text').textContent(),/paid transcription by deepgram.*audio.*vocabulary.*billed/i);
    assert.equal(await page.locator('#dict-consent').isChecked(),false);
    await page.locator('#settings-close').click();
    await page.keyboard.press('Control+Shift+D');
    await page.locator('#dict-consent').waitFor();
    assert.equal(await page.evaluate(()=>Boolean(dictRecorder || dictStarting)),false);
    await page.locator('#dict-consent').check();
    assert(await page.locator('#dict-transcribe').isDisabled(),'Local clip cannot follow provider change');
    assert.equal(calls.length,2);
    assert.equal(await notice.innerText(),'Dictation: deepgram / paid cloud | Readback: On device');
    await page.locator('#settings-close').click();
    assert.equal(await notice.isVisible(),false);
    assert.doesNotMatch(await page.locator('.composer-wrap').innerText(),/deepgram|paid cloud/i);
    await page.keyboard.press('Control+Shift+D');
    await page.getByRole('button',{name:'Stop recording and transcribe',exact:true}).click();
    await page.waitForFunction(()=>!dictPending&&document.querySelectorAll('#dict-results section').length===1);
    assert.equal(calls[2].provider,'deepgram');assert.equal(calls[2].vocabulary,'');
    await page.locator('#prompt').fill('Raw transcript');
    await page.locator('#settings-trigger').click();
    await page.locator('#settings-tab-voice').click();
    assert((await page.locator('#dict-transcribe').textContent()).includes('paid call'));
    assert(!(await page.locator('#dict-transcribe').isDisabled()));
    // Revocation between comparison passes cannot send the second, hints-on request.
    await page.locator('#dict-vocab').fill('private hint');
    delayResponse=true;
    await page.locator('#dict-compare').click();
    while(!releaseResponse) await new Promise(resolve=>setTimeout(resolve,10));
    assert.equal(calls[3].provider,'deepgram');assert.equal(calls[3].vocabulary,'');
    await page.locator('#dict-consent').uncheck();
    delayResponse=false;releaseResponse();releaseResponse=null;
    await page.waitForFunction(()=>!dictPending);
    await page.evaluate(async()=>{await dictTranscribe(false);await dictTranscribe(true);});
    assert.equal(calls.length,4);
    assert(await page.locator('#dict-transcribe').isDisabled());
    assert.equal(await page.locator('#dict-vocab').inputValue(),'');
    await page.locator('#dict-consent').check();
    await page.locator('#dict-provider').selectOption('local');
    await page.locator('#dict-provider').selectOption('deepgram');
    assert.equal(await page.locator('#dict-consent').isChecked(),false,'Returning to the same provider requires fresh consent');
    await page.locator('#dict-delete').click();assert.equal(await page.locator('#dict-results section').count(),0);
    assert.equal(await page.evaluate(()=>voiceCuePending),false,'Deleting audio cancels any in-flight ready cue');
    assert(await page.locator('#dict-transcribe').isDisabled());assert(await page.evaluate(()=>window.micStops>0));
    await page.locator('#dict-provider').selectOption('local');
    assert.equal(calls.length,4); // Selecting a provider alone makes no requests.
    await page.locator('#settings-close').click();
    await page.evaluate(()=>window.deferMic=true);
    await page.keyboard.press('Control+Shift+D');
    await page.waitForFunction(()=>Boolean(window.resolveMic));
    await page.keyboard.press('Escape');
    await page.evaluate(()=>{window.deferMic=false;window.resolveMic();});
    await page.waitForTimeout(50);
    assert.equal(calls.length,4);
    assert.equal(await page.locator('#dict-record').getAttribute('aria-label'),'Start dictation');
    await page.keyboard.press('Control+Shift+D');
    await page.evaluate(()=>{ selected='b'.repeat(64); });
    await page.keyboard.press('Control+Shift+D');
    await page.waitForFunction(()=>document.querySelectorAll('#dict-results section').length===1);
    assert.equal(await page.locator('#prompt').inputValue(),'Raw transcript');
    assert.equal(calls.length,5);
    await page.evaluate(()=>{ selected='a'.repeat(64); });
    if (!(await page.locator('#settings-dialog').isVisible())) await page.locator('#settings-trigger').click();
    await page.locator('#settings-tab-voice').click();
    await page.locator('#dict-delete').click();
    await page.locator('#settings-close').click();
    await page.keyboard.press('Control+Shift+D');
    await page.screenshot({path:path.join(process.env.SCREENSHOT_DIR || home, 'harken-dictation-recording.png')});
    await page.keyboard.press('Escape');
    await page.waitForTimeout(30);
    delayResponse=true;
    await page.keyboard.press('Control+Shift+D');
    await page.keyboard.press('Control+Shift+D');
    while(!releaseResponse) await new Promise(resolve=>setTimeout(resolve,10));
    if (!(await page.locator('#settings-dialog').isVisible())) await page.locator('#settings-trigger').click();
    await page.locator('#settings-tab-voice').click();
    await page.locator('#dict-delete').click();
    releaseResponse();
    await page.waitForTimeout(100);
    assert.equal(await page.locator('#dict-results section').count(),0);
    assert.equal(await page.locator('#prompt').inputValue(),'Raw transcript');
    if (native) {
      if (await page.locator('#settings-dialog').isVisible()) await page.locator('#settings-close').click();
      assert.equal(await page.evaluate(()=>speakText('Synthetic native readback')),true);
      assert.deepEqual(await page.evaluate(()=>window.spoken),['Synthetic native readback']);
      await page.locator('#speech-stop').click();
    }
    // Ordinary dictation never executes the hands-free send phrase.
    if (await page.locator('#settings-dialog').isVisible()) await page.locator('#settings-close').click();
    delayResponse=false;transcriptOverride='over and out';
    await page.locator('#prompt').fill('Manual draft');
    await page.keyboard.press('Control+Shift+D');await page.keyboard.press('Control+Shift+D');
    await page.waitForFunction(()=>!dictPending&&document.getElementById('prompt').value==='Manual draft\nover and out');
    assert.equal(await page.evaluate(()=>handsfree),false);
    assert.match(await page.locator('#voice-feedback').textContent(),/ordinary dictation mode: NOT sent/);
    // Local failure must not retry the retained clip with any paid service.
    failLocal=true; calls.length=0;
    await page.evaluate(()=>openVoiceSettings());
    await page.locator('#dict-transcribe').click();
    await page.waitForFunction(()=>!dictPending && document.getElementById('dict-status').textContent.includes('Local failure'));
    assert.equal(await page.locator('#dict-provider').inputValue(),'local');
    assert.deepEqual(calls.map(p=>p.provider),['local']);
    assert.equal(await progress.isVisible(),false,'Failed transcription must clear progress');
    // A paid upload without a complete answer needs a new opt-in, in ordinary dictation too.
    transcriptOverride=null;
    await page.locator('#dict-provider').selectOption('deepgram');
    const record=async()=>{if(await page.locator('#settings-dialog').isVisible())await page.locator('#settings-close').click();await page.keyboard.press('Control+Shift+D');};
    const consent=page.locator('#dict-consent');
    for(const [failure,keeps] of [...Object.keys(answers).map(name=>[name,name==='silence']),...(native
      ? [['Transcription not confirmed; no automatic retry.',false],['Invalid transcription response; no automatic retry.',false],['Transcription failed; check Harken server provider configuration. No automatic retry.',true],['late',false]]
      : [['network',false],['gateway',false],['garbled',false],['timeout',false],['unexplained',false],['refused',true]])]){
      if(!await consent.isChecked())await consent.check();
      const draft=await page.locator('#prompt').inputValue();
      // Late: the desktop bridge answers after the page's own upload limit.
      const late=failure==='late';failPaid=late?null:failure;delayResponse=late;releaseResponse=null;calls.length=0;await page.evaluate(short=>{window.shortUpload=short;},late||failure==='timeout');
      await record();await page.waitForFunction(()=>dictRecorder?.state==='recording');await page.keyboard.press('Control+Shift+D');
      if(late){await page.waitForFunction(()=>dictAbort?.signal.aborted);releaseResponse();delayResponse=false;}
      await page.waitForFunction(()=>!dictPending&&document.getElementById('settings-dialog').open);
      assert.deepEqual(calls.map(p=>p.provider),['deepgram'],failure);
      assert.equal(await consent.isChecked(),keeps,failure);
      assert.equal(await page.locator('#prompt').inputValue(),draft);
      if(keeps)continue;
      assert.match(await page.locator('#dict-status').textContent(),/Allow it again to continue/);
      assert(await page.locator('#dict-transcribe').isDisabled());
      await record();await consent.waitFor(); // Opens the opt-in instead of recording.
      assert.equal(await page.evaluate(()=>Boolean(dictRecorder||dictStarting)),false,failure);
      assert.equal(calls.length,1,failure);
    }
    // A deliberate cancel is not a failure and keeps the opt-in.
    await page.evaluate(()=>{window.shortUpload=false;});if(!await consent.isChecked())await consent.check();
    failPaid=null;delayResponse=true;releaseResponse=null;
    await record();await page.waitForFunction(()=>dictRecorder?.state==='recording');await page.keyboard.press('Control+Shift+D');
    while(!releaseResponse)await new Promise(resolve=>setTimeout(resolve,10));
    await page.evaluate(()=>{document.getElementById('dict-record').click();});
    delayResponse=false;releaseResponse();await page.waitForFunction(()=>!dictPending);
    assert.equal(await page.evaluate(()=>dictAllowed()),true);
    assert.deepEqual(errors,[]);
    console.log('Mocked dictation ' + (native ? 'native IPC/readback' : 'browser') + ' tests passed');
  }finally{await browser.close();server.close();fs.rmSync(home,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
