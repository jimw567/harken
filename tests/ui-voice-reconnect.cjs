'use strict';
// HARKEN_BROWSER=chromium|webkit node tests/ui-voice-reconnect.cjs
// A lost connection pauses hands-free and readback, then both continue. Only the
// transport, microphone, speech engine and clock are synthetic. The normal
// refresh timer runs, ten times faster.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const engine = process.env.HARKEN_BROWSER ?? 'chromium';
assert(['chromium', 'webkit'].includes(engine), `Unsupported HARKEN_BROWSER: ${engine}`);
const assets = new Set(['index.html', 'favicon.svg', 'favicon.png', 'style.css', 'app.js',
  'vendor/marked.js', 'vendor/purify.js', 'vendor/highlight.min.js', 'code-viewer.js']);
const BUNDLE = 'd'.repeat(64);
const thread = 'a'.repeat(64), OFF = ' Hands-free is off.', REPEAT = 'Please repeat what you said.';

function installFixture({id, bundle, empty}) {
  localStorage.setItem('harken.selectedThread', id);
  const local = {id:'local', configured:true, local:true, has_cost:false, model:'fixture'};
  const f = window.fixture = {fail:null, polls:0, failures:0, clips:0, sends:[], speech:[], errors:[], offset:0, tracks:[],
    instance:'1'.repeat(32), providers:[local], failProviders:false, gone:false, status:'idle', submission:null, bundle,
    messages:[{id:'q', role:'user', text:'Question'}, ...(empty ? [] : [{id:'a', role:'assistant', text:'Earlier answer.'}])]};
  const timer = window.setInterval;
  const once = window.setTimeout; // The upload limit, shortened on request.
  window.setTimeout = (run, ms, ...rest) => once(run, ms === 110000 && f.shortUpload ? 60 : ms, ...rest);
  window.setInterval = (run, ms, ...rest) => timer(run, ms === 3000 ? 300 : ms, ...rest);
  const json = (data, status = 200) => new Response(JSON.stringify(data), {status,
    headers:{'Content-Type':'application/json', ...(f.bundle ? {'X-Harken-UI-Bundle':f.bundle} : {})}});
  const down = () => {
    if (f.fail === 'network') throw new TypeError('Failed to fetch');
    if (f.fail === 'proxy') return new Response('<h1>Bad gateway</h1>', {status:502});
    return json({error:'Synthetic failure'}, f.fail);
  };
  window.fetch = async (url, options = {}) => {
    const request = `${options.method || 'GET'} ${new URL(url, location.href).pathname}`;
    if (request === 'POST /api/send') {
      f.sends.push(JSON.parse(options.body));
      if (f.cutOnSend) { f.fail = f.cutOnSend; f.cutOnSend = null; } // The connection drops with the send, never before it.
      if (f.fail) return down();
      f.submission = {thread:id, request_id:f.sends.at(-1).request_id, state:'accepted'};
      return json({submission:f.submission});
    }
    if (request === 'POST /api/dictation') {
      f.clips++;
      return new Promise((resolve, reject) => {
        // Otherwise a late answer may still arrive after an abort.
        if (f.shortUpload) options.signal.addEventListener('abort', () => { f.reply = null; reject(new DOMException('The operation was aborted.', 'AbortError')); });
        const provider = JSON.parse(options.body).provider;
        f.respond = (data, status) => { f.reply = null; resolve(json(data, status)); };
        f.reply = text => f.respond({provider, model:'fixture', text});
        f.drop = kind => { f.reply = null; f.fail = kind; try { resolve(down()); } catch (error) { reject(error); } f.fail = null; };
      });
    }
    if (f.fail) { if (request === 'GET /api/threads') f.failures++; return down(); }
    switch (request) {
      case 'GET /api/health': return json({status:'ok', protocol_version:1, server_version:'0.5.0', ui_bundle_revision:f.bundle});
      case 'GET /api/threads': return json({send_enabled:true, voice_instance:f.instance, threads:f.gone ? [] : [{id, number:1, title:'Fixture',
        project:'/fixture', server:'main', cli:'claude', status:f.status, ...(f.shells ? {background_shells:f.shells} : {})},
        {id:'b'.repeat(64), number:2, title:'Other', project:'/other', server:'main', cli:'claude', status:'idle'}]});
      case 'GET /api/models': return json({options:[]});
      case 'GET /api/dictation/providers':
        return f.failProviders ? json({error:'Not ready'}, 503) : json({voice_instance:f.instance, providers:f.providers});
      case 'GET /api/submission': return json({submission:f.submission});
      case 'GET /api/messages': f.polls++; return json({messages:f.messages, ...(f.proceed ? {proceed_id:f.proceed} : {})});
    }
    f.errors.push(request); throw Error('Unexpected request: ' + request);
  };
  const now = Date.now;
  Date.now = () => now() + f.offset;
  Object.defineProperty(navigator, 'mediaDevices', {value:{async getUserMedia() {
    const track = {enabled:true, readyState:'live', stop() { this.readyState = 'ended'; }};
    f.tracks.push(track);
    return {getTracks:() => [track], getAudioTracks:() => [track]};
  }}});
  window.MediaRecorder = class {
    static isTypeSupported() { return true; }
    start() { this.state = 'recording'; }
    stop() { this.state = 'inactive'; this.ondataavailable({data:new Blob(['synthetic clip'])}); setTimeout(() => this.onstop(), 0); }
  };
  window.AudioContext = class {
    createMediaStreamSource() { return {connect() {}}; }
    createAnalyser() { return {getByteTimeDomainData(samples) { samples.fill(f.talking ? 150 : 128); }}; }
    async resume() { this.state = 'running'; }
    async close() {}
  };
  window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
  Object.defineProperty(window, 'speechSynthesis', {value:{
    getVoices:() => [{name:'Test', lang:'en-US', localService:true}], cancel() {}, resume() {},
    speak(utterance) {
      f.speech.push(utterance.text); utterance.onstart?.();
      if (utterance.text === f.holdSpeech) f.finishSpeech = () => { f.finishSpeech = null; utterance.onend?.(); };
      else setTimeout(() => utterance.onend?.(), 20);
    },
  }});
}

async function open(browser, width, empty) {
  const page = await browser.newPage({viewport:{width, height:844}, isMobile:true, hasTouch:true});
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const request = route.request(), url = new URL(request.url());
    if (engine === 'webkit' && url.href.startsWith('blob:https://fixture.invalid/')) return route.continue();
    const name = url.pathname.slice(1) || 'index.html';
    if (url.origin !== 'https://fixture.invalid' || !assets.has(name) || request.method() !== 'GET') {
      errors.push(`Unexpected ${request.method()} ${url.href}`); return route.abort();
    }
    const file = path.resolve(__dirname, '../ui', name);
    // The server puts its bundle revision into the page and into every answer.
    if (name === 'index.html') return route.fulfill({contentType:'text/html', body:fs.readFileSync(file, 'utf8').replace('<head>', `<head><meta name="harken-ui-bundle" content="${BUNDLE}">`)});
    return route.fulfill({path:file});
  });
  await page.addInitScript(installFixture, {id:thread, bundle:BUNDLE, empty});
  await page.goto('https://fixture.invalid/#token=synthetic');
  await page.locator(`#messages article[data-message-id="${empty ? 'q' : 'a'}"]`).waitFor();
  await page.waitForFunction(() => dictProviders.length && listedVoiceInstance);
  const h = {page, draft:page.locator('#prompt'), hf:page.locator('#handsfree'),
    set:values => page.evaluate(v => { Object.assign(fixture, v); }, values),
    recording:() => page.waitForFunction(() => handsfree && dictRecorder?.state === 'recording' && !voiceCuePending && !speaking && !dictPending),
    mark:() => page.evaluate(() => { fixture.speech.length = 0; }),
    spoken:() => page.evaluate(() => fixture.speech),
    says:text => page.waitForFunction(t => fixture.speech.includes(t), text),
    // Wait for complete polls that started after this call.
    polls:async (count = 2) => { const from = await page.evaluate(() => fixture.polls); await page.waitForFunction(n => fixture.polls > n, from + count); },
    failures:async (count = 3) => { const from = await page.evaluate(() => fixture.failures); await page.waitForFunction(n => fixture.failures > n, from + count); },
    talk:async () => { await h.set({talking:true}); await page.waitForFunction(() => vadVoice >= 100); },
    phrase:async text => {
      await h.recording();
      await page.evaluate(() => { vadVoice = 150; dictStop(); });
      await page.waitForFunction(() => Boolean(fixture.reply));
      if (text !== undefined) await page.evaluate(value => fixture.reply(value), text);
    },
    start:async () => { await h.hf.tap(); await h.recording(); await h.mark(); },
    paused:async () => {
      assert.equal(await h.hf.getAttribute('aria-pressed'), 'true', 'Hands-free must stay on');
      assert.deepEqual(await page.evaluate(() => [Boolean(dictRecorder), fixture.tracks.length, fixture.tracks[0].enabled, fixture.tracks[0].readyState, autoReadEnabled]),
        [false, 1, false, 'live', true], 'The granted microphone stays muted and readback stays on');
    },
    stopped:async () => {
      assert.equal(await h.hf.getAttribute('aria-pressed'), 'false');
      assert.deepEqual(await page.evaluate(() => [Boolean(dictRecorder), fixture.tracks.every(t => t.readyState === 'ended'), voiceOutage]), [false, true, null]);
    },
    close:async () => { assert.deepEqual([...errors, ...await page.evaluate(() => fixture.errors)], []); await page.close(); }};
  return h;
}
const reply = (id, text) => ({messages:[{id:'q', role:'user', text:'Question'}, {id:'a', role:'assistant', text:'Earlier answer.'}, {id, role:'assistant', text}]});

const EMPTY = 'pause listening before the first reply', UNCONFIRMED = 'Your last message was not confirmed. Check the screen.' + OFF;
async function unconfirmed(h, submission) {
  await h.set({submission}); await h.polls(); await h.draft.fill('Send this once'); await h.start();
  await h.set({cutOnSend:'network'}); await h.phrase('Over and out');
  await h.page.waitForFunction(() => fixture.sends.length === 1); await h.says('Connection lost');
  await h.set({fail:null}); await h.says('Reconnected.'); await h.polls(3); await h.paused();
  await h.set({offset:31000}); await h.says(UNCONFIRMED); await h.stopped(); await h.polls(3);
  assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected.', UNCONFIRMED]);
  await h.page.waitForTimeout(6500); // Longer than a temporary notice stays.
  assert.equal(await h.page.locator('#voice-feedback').isVisible(), true);
  assert.equal(await h.page.locator('#voice-feedback').innerText(), 'Hands-free stopped: your last message was not confirmed. Check the CLI before sending it again.');
  assert.equal(await h.page.evaluate(() => fixture.sends.length), 1, 'Never send it again');
}
const CLOUD = {instance:'6'.repeat(32), providers:[{id:'cloud', name:'Test cloud', configured:true, local:false, has_cost:true, handsfree:true, model:'fixture'}]};
// A paid clip is uploaded and its answer is still outstanding.
async function paidClip(h) {
  await h.set(CLOUD); await h.page.waitForFunction(() => dictProviders.some(p => p.id === 'cloud'));
  await h.page.evaluate(() => { document.querySelector('#dict-provider').value = 'cloud'; window.grant = dictConsent = voiceOwner(dictProvider()); });
  await h.draft.fill('Keep this'); await h.start(); await h.phrase();
}
// Automatic readback was on before hands-free, so a reply outlives the stop.
async function warned(h, then) {
  await h.page.evaluate(() => { const box = document.querySelector('#auto-read'); box.checked = true; box.onchange(); });
  await h.polls(1); await h.draft.fill('Send this once'); await h.start();
  await h.set({cutOnSend:'network'}); await h.phrase('Over and out');
  await h.page.waitForFunction(() => fixture.sends.length === 1); await h.says('Connection lost');
  await h.set({fail:null}); await h.says('Reconnected.'); await h.polls(2); await h.mark();
  await h.set({holdSpeech:'Long reply.', ...reply('long', 'Long reply.')}); await h.says('Long reply.');
  await h.set({offset:31000}); await h.page.waitForFunction(() => !handsfree); await h.polls(3);
  assert.deepEqual(await h.spoken(), ['Long reply.'], 'Never talk over a reply');
  assert.equal(await h.page.evaluate(() => fixture.tracks.every(t => t.readyState === 'ended')), true);
  await then(() => h.page.evaluate(() => fixture.finishSpeech()));
  assert.equal(await h.page.evaluate(() => fixture.sends.length), 1);
}
const cases = {
  async 'silence, a missed reply and a second outage'(h) {
    await h.draft.fill('Keep this'); await h.start();
    for (const fail of ['network', 'proxy', 503]) {
      const answer = `Answer after ${fail}.`;
      await h.set({fail}); await h.says('Connection lost'); await h.failures();
      await h.paused();
      assert.deepEqual(await h.spoken(), ['Connection lost'], 'Say it once per outage');
      await h.set({fail:null, ...reply('r' + fail, answer)});
      await h.says('Draft ready'); await h.recording(); await h.polls();
      assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected.', answer, 'Draft ready']);
      await h.mark();
    }
    await h.phrase('Added later'); await h.recording();
    assert.equal(await h.draft.inputValue(), 'Keep this\nAdded later');
    assert.deepEqual(await h.page.evaluate(() => [fixture.tracks.length, fixture.sends.length, fixture.clips]), [1, 0, 1]);
  },
  async 'a phrase cut off while speaking'(h) {
    await h.start(); await h.talk();
    await h.set({fail:'network'}); await h.says('Connection lost'); await h.set({talking:false, fail:null});
    await h.says('Ready for prompt'); await h.recording();
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected. ' + REPEAT, 'Ready for prompt']);
    assert.equal(await h.page.evaluate(() => fixture.clips), 0, 'A cut-off clip is never transcribed');
    await h.phrase('Said again'); await h.recording();
    assert.equal(await h.draft.inputValue(), 'Said again');
  },
  async 'loss during transcription'(h) {
    await h.start(); await h.phrase();
    await h.set({fail:'network'}); await h.says('Connection lost'); await h.paused();
    await h.page.evaluate(() => fixture.reply('Late words'));
    await h.set({fail:null}); await h.says('Ready for prompt'); await h.recording();
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected. ' + REPEAT, 'Ready for prompt']);
    // The upload can fail while every poll succeeds. Nothing was announced as lost.
    for (const kind of ['network', 'proxy']) {
      await h.mark(); await h.phrase(); await h.page.evaluate(k => fixture.drop(k), kind);
      await h.says('Ready for prompt'); await h.recording();
      assert.deepEqual(await h.spoken(), [REPEAT, 'Ready for prompt']);
    }
    assert.equal(await h.draft.inputValue(), '', 'A late result must not be added');
    assert.equal(await h.page.locator('#settings-dialog').isVisible(), false);
    await h.phrase(); await h.page.evaluate(() => fixture.drop(503));
    await h.page.waitForFunction(() => !handsfree && !dictPending); // Harken itself reported a failure
    await h.stopped();
  },
  async 'readback continues and is not repeated'(h) {
    await h.start();
    await h.set({holdSpeech:'Long answer.', ...reply('long', 'Long answer.')}); await h.page.waitForFunction(() => fixture.finishSpeech);
    await h.set({fail:'network'}); await h.failures(2); await h.set({fail:null}); await h.polls();
    assert.deepEqual(await h.spoken(), ['Long answer.'], 'A short loss behind a reply needs no announcement');
    await h.set({fail:'network'}); await h.failures(2);
    await h.page.evaluate(() => fixture.finishSpeech()); await h.says('Connection lost');
    await h.set({fail:null}); await h.recording(); await h.polls();
    assert.deepEqual(await h.spoken(), ['Long answer.', 'Connection lost', 'Reconnected.', 'Ready for prompt']);
  },
  async 'server restart'(h) {
    await h.start();
    await h.set({fail:'network'}); await h.says('Connection lost');
    await h.set({fail:null, instance:'2'.repeat(32), failProviders:true}); await h.polls(3);
    await h.paused(); assert.deepEqual(await h.spoken(), ['Connection lost'], 'Wait for the local provider');
    await h.set({failProviders:false, offset:60000}); await h.recording();
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected.', 'Ready for prompt']);
    assert.equal(await h.page.evaluate(() => voiceInstance), '2'.repeat(32));
    await h.phrase('Works again'); await h.recording(); await h.mark();
    // A restart that no poll noticed: silent when nothing was being said.
    await h.set({instance:'3'.repeat(32)}); await h.page.waitForFunction(() => voiceInstance === '3'.repeat(32)); await h.recording();
    assert.deepEqual(await h.spoken(), ['Draft ready']);
    await h.mark(); await h.talk(); await h.set({instance:'4'.repeat(32)}); await h.says(REPEAT); await h.set({talking:false}); await h.recording();
    assert.deepEqual(await h.spoken(), [REPEAT, 'Draft ready']);
    await h.mark(); await h.set({instance:'5'.repeat(32), providers:[]});
    await h.says('Local transcription is unavailable.' + OFF); await h.stopped();
    assert.equal(await h.draft.inputValue(), 'Works again');
  },
  async 'five minute limit'(h) {
    await h.start();
    await h.set({fail:'network'}); await h.says('Connection lost'); await h.set({offset:290000}); await h.failures(); await h.paused();
    await h.set({fail:null}); await h.recording(); await h.mark();
    await h.set({fail:'network'}); await h.says('Connection lost'); await h.set({offset:600000});
    await h.says('Still disconnected.' + OFF); await h.failures(); await h.stopped();
    await h.set({fail:null}); await h.polls(3);
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Still disconnected.' + OFF], 'It must not resume later');
    await h.stopped();
    await h.page.waitForFunction(() => dictProviders.length); await h.start();
    // A suspended page may find the connection back only after the limit.
    await h.set({fail:'network'}); await h.says('Connection lost'); await h.set({offset:1000000, fail:null});
    await h.page.waitForFunction(() => !handsfree); await h.polls(); await h.stopped();
    assert.equal((await h.spoken()).length, 2); assert(!(await h.spoken()).includes('Reconnected.'));
  },
  async 'rejected sign-in'(h) {
    await h.start(); await h.set({fail:'network'}); await h.says('Connection lost');
    await h.set({fail:401}); await h.says('Sign-in was rejected.' + OFF); await h.failures(); await h.stopped();
    assert.equal((await h.spoken()).length, 2, 'Say it once');
    assert.equal(await h.page.evaluate(() => autoReadEnabled), false);
  },
  async 'ended session'(h) {
    await h.start(); await h.set({fail:'network'}); await h.says('Connection lost'); await h.set({gone:true, fail:null});
    await h.says('Session ended.' + OFF); await h.stopped();
    await h.page.waitForTimeout(700); assert.equal((await h.spoken()).length, 2);
  },
  async 'updated server'(h) {
    await h.start();
    await h.set({bundle:'c'.repeat(64)});
    await h.says('Harken was updated. Reload the page.' + OFF); await h.stopped();
  },
  async 'paid service still stops'(h) {
    await h.set({instance:'6'.repeat(32), providers:[{id:'cloud', name:'Test cloud', configured:true, local:false, has_cost:true, handsfree:true, model:'fixture'}]});
    await h.page.waitForFunction(() => dictProviders.some(p => p.id === 'cloud'));
    await h.page.evaluate(() => { document.querySelector('#dict-provider').value = 'cloud'; dictConsent = voiceOwner(dictProvider()); });
    await h.start(); await h.set({fail:'network'}); await h.says('Connection lost.' + OFF); await h.stopped();
    await h.set({fail:null}); await h.polls(3);
    assert.deepEqual(await h.spoken(), ['Connection lost.' + OFF]);
    assert.deepEqual(await h.page.evaluate(() => [dictConsent, fixture.clips]), [null, 0]);
  },
  async 'paid upload failure needs a new opt-in'(h) {
    await h.set(CLOUD);
    for (const kind of ['network', 'proxy']) {
      await h.page.waitForFunction(() => dictProviders.some(p => p.id === 'cloud'));
      await h.page.evaluate(() => { document.querySelector('#dict-provider').value = 'cloud'; dictConsent = voiceOwner(dictProvider()); });
      await h.start(); await h.phrase(); await h.page.evaluate(k => fixture.drop(k), kind); // Every poll still succeeds.
      await h.says('Connection lost.' + OFF); await h.stopped(); await h.polls(3);
      assert.deepEqual(await h.spoken(), ['Connection lost.' + OFF]);
      assert.equal(await h.page.evaluate(() => dictConsent), null);
    }
    // The 110-second upload limit ends it too, while every poll still succeeds.
    await h.page.waitForFunction(() => dictProviders.some(p => p.id === 'cloud'));
    await h.page.evaluate(() => { document.querySelector('#dict-provider').value = 'cloud'; dictConsent = voiceOwner(dictProvider()); });
    await h.start(); await h.set({shortUpload:true}); await h.recording(); await h.page.evaluate(() => { vadVoice = 150; dictStop(); });
    await h.says('Transcription did not finish.' + OFF); await h.stopped(); await h.polls(3);
    assert.equal(await h.page.evaluate(() => dictConsent), null);
    await h.page.evaluate(() => document.querySelector('#handsfree').click()); await h.polls(); await h.stopped();
    assert.equal(await h.page.evaluate(() => fixture.clips), 3, 'No paid call without a new opt-in');
  },
  async 'a reply waits for a paid upload'(h) {
    await paidClip(h); await h.set(reply('during', 'Reply during upload.')); await h.polls(3);
    assert.deepEqual(await h.spoken(), [], 'A reply must not discard the phrase');
    await h.page.evaluate(() => fixture.reply('Kept words')); await h.says('Reply during upload.'); await h.recording();
    assert.equal(await h.draft.inputValue(), 'Keep this\nKept words');
    assert.deepEqual(await h.spoken(), ['Reply during upload.', 'Draft ready']);
    assert.deepEqual(await h.page.evaluate(() => [dictConsent === grant, fixture.clips, fixture.sends.length]), [true, 1, 0], 'A complete answer keeps the opt-in');
  },
  async 'an interrupted paid upload needs a new opt-in'(h) {
    await paidClip(h); await h.set({holdSpeech:'Read this.'}); await h.page.evaluate(() => { speakText('Read this.'); fixture.reply('Late words'); });
    await h.page.waitForFunction(() => !handsfree); await h.polls(2);
    assert.deepEqual(await h.spoken(), ['Read this.']);
    assert.equal(await h.page.evaluate(() => dictConsent), null);
    await h.page.evaluate(() => fixture.finishSpeech()); await h.says('Transcription did not finish.' + OFF); await h.stopped(); await h.polls(3);
    assert.deepEqual(await h.spoken(), ['Read this.', 'Transcription did not finish.' + OFF]);
    assert.equal(await h.draft.inputValue(), 'Keep this');
    await h.page.evaluate(() => document.querySelector('#handsfree').click()); await h.polls(); await h.stopped();
    assert.equal(await h.page.evaluate(() => fixture.clips), 1);
  },
  async 'a paid answer without a transcript needs a new opt-in'(h) {
    for (const [data, status] of [[{}, 200], [null, 200], [{provider:'other', text:'Wrong provider'}, 200], [{}, 503]]) {
      await paidClip(h); await h.page.evaluate(args => fixture.respond(...args), [data, status]);
      await h.says('Transcription did not finish.' + OFF); await h.stopped(); await h.polls(2);
      assert.deepEqual(await h.spoken(), ['Transcription did not finish.' + OFF]);
      assert.equal(await h.page.evaluate(() => dictConsent), null);
      assert.equal(await h.draft.inputValue(), 'Keep this');
    }
    assert.equal(await h.page.evaluate(() => fixture.clips), 4);
  },
  async 'a waiting reply is read after a paid upload fails'(h) {
    await h.page.evaluate(() => { const box = document.querySelector('#auto-read'); box.checked = true; box.onchange(); });
    await paidClip(h); await h.set(reply('during', 'Reply during upload.')); await h.polls(3);
    assert.deepEqual(await h.spoken(), []);
    await h.page.evaluate(() => fixture.respond({error:'Provider refused'}, 503)); await h.says('Reply during upload.'); await h.polls(4);
    await h.stopped(); assert.deepEqual(await h.spoken(), ['Reply during upload.'], 'Read it exactly once');
    assert.deepEqual(await h.page.evaluate(() => [autoReadEnabled, dictConsent === grant, fixture.clips]), [true, true, 1]);
  },
  async 'turning hands-free off keeps the paid opt-in'(h) {
    await paidClip(h); await h.page.evaluate(() => { document.querySelector('#handsfree').click(); fixture.reply('Late words'); });
    await h.page.waitForFunction(() => !dictPending); await h.polls(2); await h.stopped();
    assert.deepEqual(await h.page.evaluate(() => [dictConsent === grant, fixture.clips]), [true, 1]);
    assert.equal(await h.draft.inputValue(), 'Keep this');
  },
  async 'delivery and its reply arrive together'(h) {
    await h.draft.fill('Send this once'); await h.start();
    await h.set({cutOnSend:'network'}); await h.phrase('Over and out');
    await h.page.waitForFunction(() => fixture.sends.length === 1); await h.says('Connection lost');
    await h.page.evaluate(next => { const sent = fixture.sends[0]; Object.assign(fixture, next, {submission:{thread:sent.thread, request_id:sent.request_id, state:'observed'}, fail:null}); }, reply('both', 'Finished.'));
    await h.recording(); await h.talk(); await h.page.evaluate(() => { window.clip = dictRecorder; }); await h.polls(3);
    assert(await h.page.evaluate(() => dictRecorder === clip && clip.state === 'recording'), 'The next phrase must not be discarded');
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected.', 'Finished.', 'Ready for prompt']);
    assert.equal(await h.page.evaluate(() => fixture.sends.length), 1);
  },
  'a send the server never received':h => unconfirmed(h, null),
  'a send missing after an earlier receipt':h => unconfirmed(h, {thread, request_id:'00000000-0000-4000-8000-000000000009', state:'observed'}),
  'the unconfirmed warning waits for a reply':h => warned(h, async finish => {
    await finish(); await h.says(UNCONFIRMED); await h.polls(3);
    await h.set(reply('later', 'Later reply.')); await h.says('Later reply.'); await h.polls(2);
    assert.deepEqual(await h.spoken(), ['Long reply.', UNCONFIRMED, 'Later reply.'], 'Say it once');
  }),
  'Stop drops a waiting warning':h => warned(h, async () => {
    await h.page.evaluate(() => document.querySelector('#speech-stop').click()); await h.polls(3);
    assert.deepEqual(await h.spoken(), ['Long reply.']);
  }),
  'a new hands-free session drops a waiting warning':h => warned(h, async finish => {
    await h.page.evaluate(() => document.querySelector('#handsfree').click()); await finish(); await h.recording(); await h.polls(3);
    assert.equal((await h.spoken()).includes(UNCONFIRMED), false);
  }),
  // Both happen between two polls, so only an immediate reset can drop it.
  'a quick thread switch and back drops a waiting warning':h => warned(h, async () => {
    await h.page.evaluate(() => { const from = selected; selectThread('b'.repeat(64)); selectThread(from); }); await h.polls(4);
    assert.equal(await h.page.evaluate(() => selected), thread);
    assert.equal((await h.spoken()).includes(UNCONFIRMED), false);
  }),
  'a quick hands-free restart and stop drops a waiting warning':h => warned(h, async finish => {
    await h.page.evaluate(() => { const button = document.querySelector('#handsfree'); button.click(); button.click(); });
    if (await h.page.evaluate(() => Boolean(fixture.finishSpeech))) await finish();
    await h.polls(4);
    assert.equal((await h.spoken()).includes(UNCONFIRMED), false);
  }),
  async [EMPTY](h) {
    await h.set({shells:1}); await h.start(); await h.polls();
    await h.phrase('pause listening'); await h.says('Paused until the next reply'); await h.polls(3); await h.paused(); await h.mark();
    await h.set({fail:'network'}); await h.says('Connection lost');
    await h.set({fail:null, messages:[{id:'q', role:'user', text:'Question'}, {id:'first', role:'assistant', text:'First reply.'}]}); await h.recording();
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected.', 'First reply.', 'Ready for prompt']);
  },
  async 'Stop during an outage'(h) {
    await h.start(); await h.set({fail:'network'}); await h.says('Connection lost');
    await h.hf.tap(); await h.stopped(); await h.set({fail:null}); await h.polls(3);
    assert.deepEqual(await h.spoken(), ['Connection lost']); await h.stopped();
    assert.equal(await h.page.evaluate(() => autoReadEnabled), false, 'Readback returns to its setting before hands-free');
  },
  async 'uncertain send is never repeated'(h) {
    await h.draft.fill('Send this once'); await h.start();
    await h.set({cutOnSend:'network'}); await h.phrase('Over and out');
    await h.page.waitForFunction(() => fixture.sends.length === 1); await h.says('Connection lost');
    await h.page.evaluate(() => { const id = fixture.sends[0].request_id; fixture.submission = {thread:fixture.sends[0].thread, request_id:id, state:'accepted'}; fixture.status = 'working'; fixture.fail = null; });
    await h.says('Over and out'); await h.polls();
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected.', 'Over and out'], 'Never ask to repeat a command that was heard');
    await h.set({status:'idle', ...reply('done', 'Finished.')}); await h.recording();
    assert.deepEqual((await h.spoken()).slice(3), ['Finished.', 'Ready for prompt']);
    assert.equal(await h.page.evaluate(() => fixture.sends.length), 1);
  },
  async 'Proceed is announced again'(h) {
    await h.set({proceed:'00000000-0000-8000-8000-000000000001', ...reply('n', 'Next: Check the sample.')});
    await h.page.locator('.proceed-action button:enabled').waitFor(); await h.start();
    await h.set({fail:'network'}); await h.says('Connection lost'); await h.set({fail:null}); await h.recording();
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected.', 'Ready for prompt. You can say proceed.']);
    await h.phrase('Proceed'); await h.page.waitForFunction(() => fixture.sends.length === 1);
  },
  async 'automatic readback without hands-free'(h) {
    await h.page.evaluate(() => { const box = document.querySelector('#auto-read'); box.checked = true; box.onchange(); });
    await h.polls(1); await h.mark();
    await h.set({fail:'network'}); await h.failures(); await h.set({fail:null, ...reply('auto', 'Read this.')});
    await h.says('Read this.'); await h.polls();
    assert.deepEqual(await h.spoken(), ['Read this.']);
    assert.equal(await h.page.evaluate(() => fixture.tracks.length), 0);
  },
  async 'pause listening until the next reply'(h) {
    const PAUSED = 'Paused until the next reply', state = h.page.locator('#voice-readiness');
    await h.set({shells:1}); await h.draft.fill('Keep this'); await h.start(); await h.polls();
    await h.phrase('Pause the listening.'); await h.says(PAUSED); await h.polls(3); await h.paused();
    assert.deepEqual(await h.spoken(), [PAUSED], 'Unchanged polls stay silent');
    assert.equal(await state.innerText(), 'Listening paused until the next reply.');
    assert.equal(await h.hf.getAttribute('aria-label'), 'Resume listening');
    assert.equal(await h.page.locator('#dict-record').getAttribute('aria-label'), 'Stop hands-free');
    // Work without a reply does not resume. The first prose resumes only after the work ends.
    await h.set({status:'working'}); await h.polls(); await h.set({status:'idle'}); await h.polls(); await h.paused();
    await h.set({status:'working', ...reply('p1', 'Tests passed.')}); await h.says('Tests passed.'); await h.polls(); await h.paused();
    await h.set({status:'idle'}); await h.recording();
    assert.deepEqual(await h.spoken(), [PAUSED, 'Tests passed.', 'Draft ready']);
    assert.equal(await h.hf.getAttribute('aria-label'), 'Stop listening');
    // Tapping the hands-free button resumes sooner, even during the confirmation.
    for (const hold of [null, PAUSED]) {
      await h.mark(); await h.set({holdSpeech:hold}); await h.phrase('pause listening');
      if (hold) await h.page.waitForFunction(() => fixture.finishSpeech); else { await h.says(PAUSED); await h.polls(); }
      await h.hf.tap(); await h.recording(); await h.page.evaluate(() => fixture.finishSpeech?.()); await h.polls(); await h.recording();
      assert.deepEqual(await h.spoken(), [PAUSED, 'Draft ready']);
    }
    // A pause outlives a lost connection.
    await h.set({holdSpeech:null}); await h.phrase('pause listening'); await h.says(PAUSED); await h.polls(); await h.mark();
    await h.set({fail:'network'}); await h.says('Connection lost'); await h.set({fail:null}); await h.says('Reconnected.'); await h.polls(3); await h.paused();
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected.']);
    await h.set(reply('p2', 'Second reply.')); await h.recording();
    assert.deepEqual(await h.spoken(), ['Connection lost', 'Reconnected.', 'Second reply.', 'Draft ready']);
    // Stop still ends hands-free, and a new session does not start paused.
    await h.phrase('pause listening'); await h.polls(); await h.page.locator('#dict-record').tap(); await h.stopped(); await h.start();
    await h.phrase('Please pause listening now'); await h.recording();
    assert.equal(await h.draft.inputValue(), 'Keep this\nPlease pause listening now', 'Words inside a sentence are not a command');
    assert.equal(await h.page.evaluate(() => fixture.sends.length), 0);
  },
  async 'misheard pause listening'(h) {
    const PAUSED = 'Paused until the next reply';
    await h.set({shells:1}); await h.draft.fill('Keep this'); await h.start(); await h.polls();
    for (const phrase of ['Ask Listening', 'Paws listening.', 'pose the listening']) {
      await h.mark(); await h.phrase(phrase); await h.says(PAUSED); await h.polls(); await h.paused();
      assert.equal(await h.draft.inputValue(), 'Keep this', phrase + ' must not enter the draft');
      await h.hf.tap(); await h.recording();
    }
    await h.phrase('Ask listening users what they hear'); await h.recording();
    assert.equal(await h.draft.inputValue(), 'Keep this\nAsk listening users what they hear', 'Words inside a sentence are not a command');
    assert.equal(await h.page.evaluate(() => fixture.sends.length), 0);
  },
  async 'pause listening ends without a reply'(h) {
    const UNSURE = 'Paused. A reply may not come. Listening resumes in 10 minutes.', PAUSED = 'Paused until the next reply';
    // No sign of work: say so, and listen again after ten minutes, not sooner.
    await h.start(); await h.phrase('pause listening'); await h.says(UNSURE);
    await h.set({offset:590000}); await h.polls(3); await h.paused(); assert.deepEqual(await h.spoken(), [UNSURE]);
    await h.set({offset:601000}); await h.recording(); await h.polls();
    assert.deepEqual(await h.spoken(), [UNSURE, 'No reply yet', 'Ready for prompt']);
    // Known work that ends quietly: allow a minute for its reply.
    await h.mark(); await h.set({shells:2}); await h.polls(); await h.phrase('pause listening'); await h.says(PAUSED);
    await h.set({offset:900000}); await h.polls(); await h.set({shells:0}); await h.polls(); await h.set({offset:950000}); await h.polls(3); await h.paused();
    await h.set({shells:1}); await h.polls(); await h.set({offset:1000000}); await h.polls(); await h.paused(); // Work seen again restarts that minute.
    await h.set({shells:0}); await h.polls(); await h.set({offset:1065000}); await h.recording();
    assert.deepEqual(await h.spoken(), [PAUSED, 'No reply yet', 'Ready for prompt']);
    // The limit never interrupts work. Its reply then ends the pause as usual.
    await h.mark(); await h.set({shells:1}); await h.polls(); await h.phrase('pause listening'); await h.says(PAUSED); await h.set({status:'working'}); await h.polls();
    await h.set({offset:2000000}); await h.polls(3); await h.paused(); assert(!(await h.spoken()).includes('No reply yet'));
    await h.set({status:'idle', ...reply('late', 'Late reply.')}); await h.recording();
    assert.deepEqual((await h.spoken()).filter(text => !text.startsWith('Harken status')), [PAUSED, 'Late reply.', 'Ready for prompt']);
  },
};

(async () => {
  const browser = await playwright[engine].launch({headless:true});
  let failed = 0;
  const run = async (name, width) => {
    const h = await open(browser, width, name === EMPTY);
    try { await cases[name](h); await h.close(); console.log(`PASS: ${engine} ${width}px ${name}`); }
    catch (error) {
      failed++; const heard = await h.page.evaluate(() => fixture.speech).catch(() => []);
      console.error(`FAIL: ${engine} ${width}px ${name}\n`, error, '\nSpoken:', heard); await h.page.close().catch(() => {});
    }
  };
  try {
    const names = Object.keys(cases), jobs = names.flatMap(name => ([names[0], 'pause listening until the next reply'].includes(name) ? [320, 390, 430] : [390]).map(width => [name, width]));
    // A few pages at a time keeps this short without starving their timers.
    await Promise.all(Array.from({length:3}, async () => { for (let job; (job = jobs.shift());) await run(...job); }));
  } finally { await browser.close(); }
  if (failed) process.exitCode = 1;
})().catch(error => { console.error(error); process.exitCode = 1; });
