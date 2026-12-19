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
    let releaseStop = null;
    const fixture = url => {
      const endpoint = new URL(url, 'http://x').pathname;
      if (endpoint === '/api/health') return {status:'ok',server_version:'0.2.2',protocol_version:1};
      if (endpoint === '/api/threads') return {send_enabled:true,threads:[{id:thread,title:'Stop fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]};
      if (endpoint === '/api/submission') return {submission:null};
      if (endpoint === '/api/models') return {options:[]};
      if (endpoint === '/api/dictation/providers') return {providers:[]};
      if (endpoint === '/api/messages') return {messages:[]};
      throw Error('Unexpected fixture path ' + endpoint);
    };
    await context.exposeFunction('fixtureInvoke', async (command,args) => {
      if (command === 'app_info') return {version:'0.2.2',protocol_version:1};
      if (command === 'connect') return {};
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
    await mic.click();
    await page.waitForFunction(() => Boolean(dictRecorder));
    assert.equal(calls.filter(c => c === 'native_stt_start').length, 1);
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
    assert.deepEqual(other, []); assert.deepEqual(errors, []);
    console.log('PASS: native recording stays busy while Stop finalizes; no second capture starts');
  } finally {await browser.close(); fs.rmSync(home,{recursive:true,force:true}); await new Promise(resolve => server.close(resolve));}
})().catch(error => {console.error(error);process.exitCode=1;});
