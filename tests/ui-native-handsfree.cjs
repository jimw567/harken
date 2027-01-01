'use strict';
// Desktop-app hands-free with the native recorder: (1) a failed microphone start ends hands-free instead of leaving it
// "listening" with no recorder; (2) a read-back that interrupts a recording does not lose the restart when the native
// discard is slower than the playback-resume delay. Synthetic bridge only: no microphone, speech or provider is used.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), http = require('node:http'), os = require('node:os');
const root = path.resolve(__dirname, '../ui'), thread = 'd'.repeat(64);
(async () => {
  const server = http.createServer((req,res) => {
    const name = req.url === '/' ? 'index.html' : req.url.slice(1);
    if (!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name)) return res.writeHead(404).end();
    res.setHeader('Content-Type',name.endsWith('.js') ? 'application/javascript' : name.endsWith('.css') ? 'text/css' : 'text/html');
    res.end(fs.readFileSync(path.join(root,name)));
  });
  await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
  const home = fs.mkdtempSync(path.join(os.tmpdir(),'harken-native-hf-'));
  const browser = await chromium.launch({executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
  try {
    const context = await browser.newContext(), errors = [], calls = [], other = [];
    let level = 0, lost = null, readLevel = () => level, spoken = 'Proceed', failStart = false, discardDelay = 0, recommendation = null, holdStop = null;
    const sent = [], rid = '00000000-0000-8000-8000-000000000001';
    const count = name => calls.filter(c => c === name).length;
    const fixture = url => {
      const endpoint = new URL(url, 'http://x').pathname;
      if (endpoint === '/api/health') return {status:'ok',server_version:'0.5.0',protocol_version:1};
      if (endpoint === '/api/threads') return {send_enabled:true,threads:[{id:thread,title:'HF fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]};
      if (endpoint === '/api/submission') return {submission:null};
      if (endpoint === '/api/models') return {options:[]};
      if (endpoint === '/api/dictation/providers') return {providers:[]};
      if (endpoint === '/api/messages') return recommendation || {messages:[]};
      throw Error('Unexpected fixture path ' + endpoint);
    };
    await context.exposeFunction('fixtureInvoke', async (command,args) => {
      if (recommendation && ['native_stt_stop','native_stt_transcribe'].includes(command)) calls.push(command);
      if (command === 'app_info') return {version:'0.5.0',protocol_version:1};
      if (command === 'connect') return {};
      if (command === 'get_json') { if (lost) throw Error(lost); return fixture(args.path); }
      if (command === 'native_voices') return {voices:[]};
      if (command === 'native_stt_status') return {available:true,recorder:true,model:'fixture'};
      if (command === 'native_stt_devices') return {default:'Fixture mic',devices:[]};
      if (command === 'native_stt_prepare' || command === 'native_stt_level') return command === 'native_stt_level' ? readLevel() : null;
      if (command === 'native_stt_keep_warm') { calls.push(command + (args.on ? ':on' : ':off')); return null; }
      if (command === 'native_stt_start') { calls.push(command); if (failStart) throw Error('Microphone did not start.'); return null; }
      if (command === 'native_stt_discard') { calls.push(command); if (discardDelay) await new Promise(resolve => setTimeout(resolve, discardDelay)); return null; }
      if (recommendation && command === 'native_stt_stop' && holdStop) await holdStop;
      if (recommendation && command === 'native_stt_stop') return {seconds:1,wall_seconds:1,peak:0.1,input_rate:48000,device:'Fixture mic'};
      if (recommendation && command === 'native_stt_transcribe') return {provider:'native',model:'fixture',text:spoken};
      if (recommendation && command === 'send_prompt') {
        sent.push(args); return {submission:{thread,request_id:args.requestId,state:'accepted'}};
      }
      if (command === 'native_stt_stop') { calls.push(command); return {seconds:0.1,wall_seconds:0.1,peak:0,input_rate:48000,device:'Fixture mic'}; }
      other.push(command); throw Error('Unexpected native command ' + command);
    });
    await context.addInitScript(() => {
      window.__TAURI__ = {core:{invoke:(command,args) => window.fixtureInvoke(command,args)}};
      window.cues=[];
      window.SpeechSynthesisUtterance = class {constructor(text) {this.text = text;}};
      Object.defineProperty(window,'speechSynthesis',{value:{getVoices:() => [{localService:true,lang:'en-US',voiceURI:'web-basic',name:'Web Basic'}],cancel(){},speak(u){window.cues.push(u.text);setTimeout(() => u.onend && u.onend(),20);},addEventListener(){}}});
    });
    await context.route('**/api/**', async route => {
      const request = route.request();
      if (request.method() !== 'GET') {other.push(request.url()); return route.fulfill({status:400,json:{error:'Unexpected mutation'}});}
      await route.fulfill({json:fixture(request.url())});
    });
    const page = await context.newPage(); page.on('pageerror', error => errors.push(error.message));
    await page.goto('http://127.0.0.1:' + server.address().port + '/#token=fixture');
    await page.locator('#ssh-target').fill('fixture.example'); await page.locator('#server-token').fill('fixture');
    await page.locator('#connect-button').click();
    await page.locator('button.thread').filter({hasText:'HF fixture'}).click();
    await page.waitForFunction(() => nativeRecorder === true && dictProviders.some(p => p.native && p.configured));
    await page.evaluate(() => { if (document.getElementById('settings-dialog')?.open) document.getElementById('settings-close').click(); });
    // 1. A microphone that fails to start must end hands-free, release the warm microphone and say why.
    failStart = true;
    await page.locator('#handsfree').click();
    await page.waitForFunction(() => handsfree === false && dictStarting === false);
    assert.equal(await page.locator('#handsfree').getAttribute('aria-pressed'), 'false');
    assert(calls.includes('native_stt_keep_warm:off'), 'the warm microphone was not released');
    assert.match(await page.locator('#dict-status').textContent(), /did not start/);
    assert.match(await page.evaluate(() => document.getElementById('voice-feedback')?.textContent || voiceFeedback.textContent), /Hands-free OFF: Microphone did not start/);
    // 2. A read-back that interrupts a recording must not lose the hands-free restart when native discard is slow.
    failStart = false; calls.length = 0;
    await page.locator('#handsfree').click();
    await page.waitForFunction(() => Boolean(dictRecorder));
    assert.equal(count('native_stt_start'), 1);
    discardDelay = 900;
    await page.evaluate(() => { speakText('Reply read-back.'); });
    await page.waitForFunction(() => dictStopping === true);
    await page.waitForTimeout(500); // playback finished and its 300 ms resume already ran while finalization was still busy
    assert.equal(count('native_stt_start'), 1, 'restarted while the old capture was still being finalized');
    await page.waitForFunction(() => Boolean(dictRecorder) && !dictStopping, null, {timeout: 8000});
    assert.equal(count('native_stt_start'), 2, 'the hands-free restart was lost');
    assert.equal(await page.evaluate(() => handsfree), true);
    // CLI work discovered during native capture discards the clip, never transcribes it.
    const beforeBusy = count('native_stt_start');
    await page.evaluate(() => { threads.find(row=>row.id===selected).status='working';syncVoiceCapture(false); });
    await page.waitForFunction(() => !dictRecorder && !dictStopping);
    assert.equal(count('native_stt_stop'), 0, 'A paused native clip must go through discard, not transcription finalization');
    assert.equal(count('native_stt_start'), beforeBusy);
    await page.evaluate(() => { threads.find(row=>row.id===selected).status='idle';syncVoiceCapture(true); });
    await page.waitForFunction(() => Boolean(dictRecorder) && !dictStopping, null, {timeout:8000});
    assert.equal(count('native_stt_start'), beforeBusy + 1);
    // A direct discard can finish speaking before native recorder teardown.
    // Readiness must wait for teardown instead of being lost or recorded.
    const discardStart=await page.evaluate(()=>window.cues.length),beforeDiscard=count('native_stt_start');
    await page.evaluate(()=>{document.getElementById('prompt').value='Draft to discard';voiceTranscript('discard',voiceEpoch,selected);});
    await page.waitForFunction(()=>dictStopping===true);await page.waitForTimeout(100);
    assert.deepEqual(await page.evaluate(start=>window.cues.slice(start),discardStart),['Discarded'],'Native teardown delays Ready for prompt');
    assert.equal(count('native_stt_start'),beforeDiscard);
    await page.waitForFunction(()=>Boolean(dictRecorder)&&!dictStopping,null,{timeout:8000});
    assert.deepEqual(await page.evaluate(start=>window.cues.slice(start),discardStart),['Discarded','Ready for prompt']);
    assert.equal(count('native_stt_start'),beforeDiscard+1);
    await page.locator('#handsfree').click();
    await page.waitForFunction(() => !dictRecorder && !dictStopping);
    discardDelay = 0;
    // Proceed becoming available during native capture discards the silent clip,
    // says so once, then listens again.
    await page.locator('#prompt').fill('Unsent'); await page.locator('#handsfree').click();
    await page.waitForFunction(() => dictRecorder?.state === 'recording');
    // Load the answer and finish reading it first: only the button may pause this capture.
    recommendation = {messages:[{id:'q',role:'user',text:'Question'}, {id:'a',role:'assistant',text:'Next: Check the sample.'}],proceed_id:null};
    await page.waitForFunction(() => window.cues.includes('Next: Check the sample.'));
    await page.waitForFunction(() => dictRecorder?.state === 'recording' && !dictStopping && !speaking && !voiceCuePending);
    const hintStart = await page.evaluate(() => window.cues.length), beforeHint = count('native_stt_start'), callStart = calls.length;
    await page.evaluate(() => {
      window.silentClip = dictRecorder;
      new MutationObserver((_, seen) => {
        if (!document.querySelector('.proceed-action button:enabled')) return;
        seen.disconnect(); setTimeout(() => { window.stillListening = dictRecorder === silentClip; }, 300);
      }).observe(document.querySelector('#messages'), {childList:true, subtree:true, attributes:true});
    });
    recommendation = {...recommendation, proceed_id:rid};
    await page.waitForFunction(() => window.stillListening !== undefined);
    assert.equal(await page.evaluate(() => stillListening), true, 'Capture must continue until enough silence is measured');
    await page.waitForFunction(() => window.cues.at(-1) === 'Draft ready. You can say proceed.');
    await page.waitForFunction(() => dictRecorder?.state === 'recording' && !dictStopping && !voiceCuePending);
    assert.deepEqual(await page.evaluate(start => window.cues.slice(start).filter(t => t.includes('proceed')), hintStart), ['Draft ready. You can say proceed.']);
    assert.equal(count('native_stt_start'), beforeHint + 1);
    assert.deepEqual(calls.slice(callStart).filter(c => /_(start|stop|discard|transcribe)$/.test(c)),
      ['native_stt_discard','native_stt_discard','native_stt_start'], // the clip, then the reset before every start
      'The silent clip must be discarded, not transcribed');
    // Failed or late level readings say nothing about the gap before them, so they are not silence.
    let odd = false;
    for (const [suffix, read] of [['3', () => { odd = !odd; if (odd) throw Error('Level unavailable'); return 0; }],
        ['4', () => new Promise(resolve => setTimeout(resolve, 200, 0))]]) {
      const gapCues = await page.evaluate(() => window.cues.length);
      readLevel = read;
      await page.evaluate(() => { window.gapClip = dictRecorder; });
      const id = rid.slice(0,-1) + suffix;
      recommendation = {...recommendation, proceed_id:id};
      await page.waitForFunction(id => document.querySelector('.proceed-action button:enabled')?.dataset.followUpId === id, id);
      await page.waitForTimeout(1500);
      assert(await page.evaluate(() => dictRecorder === gapClip && gapClip.state === 'recording'), 'Unmeasured time counted as silence: ' + suffix);
      assert.equal(await page.evaluate(() => window.cues.length), gapCues);
      readLevel = () => level;
      await page.waitForFunction(count => window.cues.length === count + 1, gapCues);
      assert.equal(await page.evaluate(() => window.cues.at(-1)), 'Draft ready. You can say proceed.');
      await page.waitForFunction(() => dictRecorder?.state === 'recording' && !dictStopping && !voiceCuePending);
    }
    // One loud reading is not yet counted as speech. A new suggestion then must not discard the clip.
    const second = rid.slice(0,-1) + '2', onsetStart = calls.length, onsetCues = await page.evaluate(() => window.cues.length);
    await page.evaluate(id => {
      window.speechClip = dictRecorder;
      window.onset = new MutationObserver(() => {
        if (document.querySelector('.proceed-action button')?.dataset.followUpId !== id) return;
        onset.disconnect(); vadStep(0.2, true); window.atOnset = [vadHot, vadVoice]; syncVoiceCapture(true);
        window.keptClip = dictRecorder === speechClip && speechClip.state === 'recording';
      });
      onset.observe(document.querySelector('#messages'), {childList:true, subtree:true, attributes:true});
    }, second);
    recommendation = {...recommendation, proceed_id:second}; spoken = 'Kept words';
    await page.waitForFunction(() => window.atOnset); level = 0.2;
    assert.deepEqual(await page.evaluate(() => atOnset), [1, 0]);
    await page.waitForFunction(() => vadVoice >= 100);
    assert(await page.evaluate(() => keptClip && dictRecorder === speechClip));
    assert.equal(await page.evaluate(() => window.cues.length), onsetCues);
    level = 0;
    await page.waitForFunction(() => document.getElementById('prompt').value === 'Unsent\nKept words');
    await page.waitForFunction(() => dictRecorder?.state === 'recording' && !dictStopping && !voiceCuePending);
    assert.equal(calls.slice(onsetStart).filter(c => c === 'native_stt_transcribe').length, 1);
    assert.deepEqual(await page.evaluate(start => window.cues.slice(start), onsetCues), ['Draft ready. You can say proceed.']);
    spoken = 'Proceed';
    await page.evaluate(() => { vadVoice=150; dictStop(); });
    await page.waitForFunction(() => window.cues.includes('Over and out'), null, {timeout:5000});
    assert.deepEqual(sent,[{thread,requestId:second,text:'Proceed with the suggested next step in your preceding response.'}]);
    assert.equal(await page.locator('#prompt').inputValue(),'Unsent\nKept words');
    // A lost tunnel pauses capture and readback. The Mac microphone stays warm and both continue.
    recommendation = {messages:[{id:'after',role:'assistant',text:'Done with that.'}],proceed_id:null};
    await page.evaluate(() => { voiceTurn = null; syncVoiceCapture(true); });
    await page.waitForFunction(() => window.cues.includes('Done with that.'));
    await page.waitForFunction(() => dictRecorder?.state === 'recording' && !dictStopping && !voiceCuePending && !speaking);
    const lostCues = await page.evaluate(() => window.cues.length), lostCalls = calls.length;
    lost = 'Server unavailable.';
    await page.waitForFunction(() => window.cues.at(-1) === 'Connection lost');
    await page.waitForFunction(() => handsfree && !dictRecorder && !dictStopping);
    recommendation = {messages:[...recommendation.messages,{id:'missed',role:'assistant',text:'Missed reply.'}],proceed_id:null}; lost = null;
    await page.waitForFunction(() => window.cues.at(-1) === 'Draft ready' && dictRecorder?.state === 'recording' && !voiceCuePending);
    assert.deepEqual(await page.evaluate(start => window.cues.slice(start), lostCues), ['Connection lost','Reconnected.','Missed reply.','Draft ready']);
    assert(!calls.slice(lostCalls).some(c => /keep_warm|transcribe/.test(c)), 'The microphone must stay warm and nothing may be transcribed');
    // A clip still being handed over when the tunnel drops is never used, even after recovery.
    for (const words of ['Late words', 'Over and out']) {
      const from = await page.evaluate(() => window.cues.length), at = calls.length, sends = sent.length, draft = await page.locator('#prompt').inputValue();
      let release; holdStop = new Promise(resolve => { release = resolve; }); spoken = words;
      await page.evaluate(() => { vadVoice = 150; dictStop(); }); await page.waitForFunction(() => dictStopping);
      lost = 'Server unavailable.'; await page.waitForFunction(() => window.cues.at(-1) === 'Connection lost');
      lost = null; await page.waitForFunction(() => window.cues.at(-1) === 'Reconnected. Please repeat what you said.');
      release(); holdStop = null;
      await page.waitForFunction(() => window.cues.at(-1) === 'Draft ready' && dictRecorder?.state === 'recording' && !voiceCuePending);
      assert.deepEqual(await page.evaluate(start => window.cues.slice(start), from), ['Connection lost','Reconnected. Please repeat what you said.','Draft ready']);
      assert.deepEqual([calls.slice(at).filter(c => c === 'native_stt_transcribe').length, calls.slice(at).filter(c => c === 'native_stt_start').length, sent.length], [0, 1, sends]);
      assert.equal(await page.locator('#prompt').inputValue(), draft);
    }
    // A closed tunnel needs an explicit reconnect, so hands-free ends and says so.
    lost = 'SSH exited.';
    await page.waitForFunction(() => window.cues.at(-1) === 'Reconnect required. Hands-free is off.');
    assert.equal(await page.evaluate(() => handsfree || Boolean(dictRecorder) || autoReadEnabled), false);
    assert.equal(calls.filter(c => c === 'native_stt_keep_warm:off').length > 0 && sent.length, 1);
    assert.deepEqual(other, []); assert.deepEqual(errors, []);
    console.log('PASS: native hands-free stops on a failed microphone start and keeps its restart after an interrupted recording');
  } finally {await browser.close(); fs.rmSync(home,{recursive:true,force:true}); await new Promise(resolve => server.close(resolve));}
})().catch(error => {console.error(error);process.exitCode=1;});
