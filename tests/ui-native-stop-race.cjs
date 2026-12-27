'use strict';
// Desktop-app native dictation: while Stop is still finalizing the clip in the Rust recorder, a second microphone
// click (or shortcut) must not start another capture, or its Start would discard the clip being finalized.
// Synthetic bridge only: the native commands are faked and no microphone or provider is used.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), http = require('node:http'), os = require('node:os');
const root = path.resolve(__dirname, '../ui'), thread = 'c'.repeat(64);
(async () => {
  const server = http.createServer((req,res) => {
    const name = req.url === '/' ? 'index.html' : req.url.slice(1);
    if (!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name)) return res.writeHead(404).end();
    res.setHeader('Content-Type',name.endsWith('.js') ? 'application/javascript' : name.endsWith('.css') ? 'text/css' : 'text/html');
    res.end(fs.readFileSync(path.join(root,name)));
  });
  await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
  const home = fs.mkdtempSync(path.join(os.tmpdir(),'harken-native-stop-'));
  const browser = await chromium.launch({executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
  try {
    const context = await browser.newContext(), errors = [], calls = [], other = [];
    let releaseStop = null, releaseWav = null, failDiscovery = true;
    let instance='b'.repeat(32), holdDiscovery=false, deliver;
    const fixture = url => {
      const endpoint = new URL(url, 'http://x').pathname;
      if (endpoint === '/api/health') return {status:'ok',server_version:'0.4.0',protocol_version:1};
      if (endpoint === '/api/threads') return {voice_instance:instance,send_enabled:true,threads:[{id:thread,title:'Stop fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]};
      if (endpoint === '/api/submission') return {submission:null};
      if (endpoint === '/api/models') return {options:[]};
      if (endpoint === '/api/dictation/providers') return {voice_instance:instance,providers:[{id:'gateway',name:'Test gateway',configured:true,local:false,has_cost:true,speech:true,model:'fixture'}]};
      if (endpoint === '/api/messages') return {messages:[]};
      throw Error('Unexpected fixture path ' + endpoint);
    };
    await context.exposeFunction('fixtureInvoke', async (command,args) => {
      if (command === 'app_info') return {version:'0.4.0',protocol_version:1};
      if (command === 'connect' && (!args.target || !args.token)) {
        calls.push('invalid-pairing');
        throw Error('Invalid pairing fixture');
      }
      if (command === 'connect' || command === 'disconnect') return {};
      if (command === 'native_stt_wav') {
        await new Promise(resolve => { releaseWav = resolve; });
        return {audio_base64:'Y2xpcA==',mime:'audio/wav'};
      }
      if (command === 'get_json' && args.path === '/api/dictation/providers') {
        if (failDiscovery) throw Error('Temporary server error');
        const reply=fixture(args.path);
        if (instance===undefined) reply.providers.push({id:'local',model:'Fixture CPU',configured:true,local:true,has_cost:false});
        if (holdDiscovery) await new Promise(resolve=>{deliver=resolve;});
        return reply;
      }
      if (command === 'get_json') return fixture(args.path);
      if (command === 'native_voices') return {voices:[]};
      if (command === 'native_stt_status') return {available:true,recorder:true,model:'fixture'};
      if (command === 'native_stt_devices') return {default:'Fixture mic',devices:[]};
      if (command === 'native_stt_prepare') return null;
      if (command === 'native_stt_discard') { calls.push(command); return null; }
      if (command === 'native_stt_start') { calls.push(command); return null; }
      if (command === 'native_stt_level') return 0;
      if (command === 'native_stt_stop') {
        calls.push(command);
        await new Promise(resolve => {releaseStop = resolve;}); // the recorder is still exporting the clip
        return {seconds:2,wall_seconds:2,peak:0.3,input_rate:48000,device:'Fixture mic'};
      }
      if (command === 'native_stt_transcribe') { calls.push(command); return {provider:'mac',model:'fixture',text:'First clip'}; }
      other.push(command); throw Error('Unexpected native command ' + command);
    });
    await context.addInitScript(() => { window.__TAURI__ = {core:{invoke:(command,args) => window.fixtureInvoke(command,args)}}; });
    await context.route('**/api/**', async route => {
      const request = route.request();
      if (request.method() !== 'GET') {other.push(request.url()); return route.fulfill({status:400,json:{error:'Unexpected mutation'}});}
      await route.fulfill({json:fixture(request.url())});
    });
    const page = await context.newPage(); page.on('pageerror', error => errors.push(error.message));
    await page.goto('http://127.0.0.1:' + server.address().port + '/#token=fixture');
    await page.locator('#ssh-target').fill('fixture.example'); await page.locator('#server-token').fill('fixture');
    await page.locator('#connect-button').click();
    await page.locator('button.thread').filter({hasText:'Stop fixture'}).click();
    await page.waitForFunction(() => nativeRecorder === true && dictProviders.some(p => p.native && p.configured));
    await page.evaluate(() => { const settings = document.getElementById('settings-dialog'); if (settings?.open) document.getElementById('settings-close').click(); });
    const mic = page.locator('#dict-record');
    const routes = page.locator('#settings-panel-voice #voice-provider');
    assert.equal(await routes.textContent(),'Dictation: On this Mac | Readback: On device');
    assert.equal(await routes.isVisible(),false);
    await mic.click();
    await page.waitForFunction(() => Boolean(dictRecorder));
    assert.equal(calls.filter(c => c === 'native_stt_start').length, 1);
    // Recover server discovery without touching ongoing on-device capture.
    assert.equal(await page.evaluate(()=>Boolean(speechProvider())),false);
    failDiscovery=false;holdDiscovery=true;
    await page.evaluate(()=>{const now=Date.now;window.offset=0;Date.now=()=>now()+window.offset;});
    // Do not let an older scheduled poll consume a simulated retry deadline.
    const retryPoll=ms=>page.evaluate(async advance=>{
      while(busy)await new Promise(requestAnimationFrame);
      window.offset+=advance;await refresh();
    },ms);
    await retryPoll(5000);
    for(let i=0;i<200&&!deliver;i++)await page.waitForTimeout(5);
    assert(deliver,'Expected held retry for old instance');
    // Remember if an obsolete gateway is installed even for a single update.
    await page.evaluate(()=>{
      window.installed=[];const update=updateSpeechEngine;
      updateSpeechEngine=(...args)=>{if(speechProvider())window.installed.push(voiceInstance);return update(...args);};
    });
    instance='c'.repeat(32);holdDiscovery=false;await retryPoll(0);deliver();
    await page.waitForFunction(()=>window.installed.length||providerRetryAt>Date.now(),null,{timeout:3000});
    assert(!await page.evaluate(()=>window.installed.includes('b'.repeat(32))),'Late instance must never supply the gateway');
    const beforeRetry=calls.slice();
    // Advance through the 6s and 12s backoffs without crossing the 30s clip limit.
    instance=undefined;
    await retryPoll(6500);
    await page.waitForFunction(()=>providerRetryAt>Date.now()&&dictProviders.some(p=>p.id==='local'),null,{timeout:3000});
    assert.equal(await page.locator('#dict-provider').inputValue(),'mac');
    assert.equal(await page.locator('#dict-provider option[value=local]:enabled').count(),1);
    assert.equal(await page.locator('#dict-provider option[value=gateway]:enabled').count(),0);
    assert.equal(await mic.getAttribute('aria-label'),'Stop recording and transcribe');
    instance='c'.repeat(32);
    await retryPoll(12500);
    await page.waitForFunction(id=>voiceInstance===id&&speechProvider(),instance,{timeout:3000});
    assert.deepEqual(calls,beforeRetry,'Provider recovery cannot stop, discard or restart native capture');
    assert.equal(await page.locator('#dict-provider').inputValue(),'mac');
    assert.equal(await mic.getAttribute('aria-label'),'Stop recording and transcribe');
    assert.equal(calls.filter(c=>c==='native_stt_stop').length,0);
    await mic.click(); // Stop: finalization is now waiting on the recorder
    await page.waitForFunction(() => dictStopping === true);
    while (!releaseStop) await new Promise(resolve => setTimeout(resolve, 10));
    // A second Start while the clip is finalizing must be refused (hands-free resume takes this path).
    await page.evaluate(() => startDictation());
    await page.waitForTimeout(100);
    assert.equal(calls.filter(c => c === 'native_stt_start').length, 1, 'a second capture started during finalization');
    assert.equal(await page.evaluate(() => dictRecorder === null), true);
    releaseStop();
    await page.waitForFunction(() => document.getElementById('prompt').value === 'First clip');
    assert.equal(await page.evaluate(() => dictStopping), false);
    assert.equal(calls.filter(c => c === 'native_stt_transcribe').length, 1);
    assert.equal(await page.locator('#prompt').inputValue(), 'First clip');
    // Once finalization is done the microphone starts again normally.
    await page.evaluate(() => startDictation());
    await page.waitForFunction(() => Boolean(dictRecorder));
    assert.equal(calls.filter(c => c === 'native_stt_start').length, 2);
    // Clicking the microphone while the clip is finalizing cancels it, as it does during transcription: nothing is
    // transcribed, the clip is discarded, and no new capture starts.
    await page.waitForFunction(() => Boolean(dictRecorder));
    releaseStop = null; const transcribes = calls.filter(c => c === 'native_stt_transcribe').length, discards = calls.filter(c => c === 'native_stt_discard').length;
    await mic.click();
    await page.waitForFunction(() => dictStopping === true);
    while (!releaseStop) await new Promise(resolve => setTimeout(resolve, 10));
    await mic.click();
    await page.waitForFunction(() => dictCancelled === true);
    releaseStop();
    await page.waitForFunction(() => !dictStopping);
    assert.equal(calls.filter(c => c === 'native_stt_transcribe').length, transcribes);
    assert(calls.filter(c => c === 'native_stt_discard').length > discards, 'the canceled clip was not discarded');
    assert.equal(calls.filter(c => c === 'native_stt_start').length, 2);
    // Reconnect during WAV conversion. Even the same provider ID at the same target needs fresh grants.
    await page.evaluate(()=>openVoiceSettings());
    assert.equal(await page.locator('#dict-provider').inputValue(),'mac');
    await page.locator('#dict-provider').selectOption('gateway');
    await page.locator('#dict-consent').check();
    await page.locator('#speech-engine').selectOption('gateway');
    await page.locator('#speech-consent').check();
    await page.locator('#dict-vocab').fill('previous connection');
    await page.locator('#dict-context').check();
    await page.locator('#settings-close').click();
    releaseStop = null;
    await mic.click(); await page.waitForFunction(()=>dictRecorder && !dictStarting);
    await mic.click();
    while (!releaseStop) await new Promise(resolve => setTimeout(resolve, 10));
    releaseStop();
    while (!releaseWav) await new Promise(resolve => setTimeout(resolve, 10));
    await page.locator('#disconnect-button').click();
    await page.locator('#server-token').fill('fixture'); await page.locator('#connect-button').click();
    await page.waitForFunction(()=>desktopConnected && speechProvider());
    releaseWav(); await page.waitForFunction(()=>!dictPending);
    await page.evaluate(()=>openVoiceSettings());
    assert.equal(await page.locator('#speech-engine').inputValue(),'local');
    assert.equal(await page.locator('#dict-vocab').inputValue(),'');
    assert.equal(await page.locator('#dict-context').isChecked(),false);
    await page.locator('#dict-provider').selectOption('gateway');
    assert.equal(await page.locator('#dict-consent').isChecked(),false);
    assert(await page.locator('#dict-compare').isDisabled());
    assert.deepEqual(other, []); assert.deepEqual(errors, []);
    console.log('PASS: native Stop serialization, cancellation and reconnect during WAV export without upload');
    await page.locator('#settings-close').click();
    assert.equal(await page.locator('#server-token').inputValue(), '');
    await page.locator('#connect-button').click();
    await page.waitForFunction(() => !document.getElementById('connect-button').disabled);
    assert.equal(calls.filter(c => c === 'invalid-pairing').length, 1, 'empty code must reach native pairing to drop the old tunnel');
    assert.equal(await page.evaluate(() => !desktopConnected && !connectionReady && !selected && !threads.length && !voiceInstance), true);
    assert.deepEqual(other, []); assert.deepEqual(errors, []);
    console.log('PASS: incomplete desktop pairing disconnects and clears the previous session');
  } finally {await browser.close(); fs.rmSync(home,{recursive:true,force:true}); await new Promise(resolve => server.close(resolve));}
})().catch(error => {console.error(error);process.exitCode=1;});
