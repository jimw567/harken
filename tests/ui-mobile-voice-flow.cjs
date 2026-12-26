'use strict';
// HARKEN_BROWSER=chromium|webkit node tests/ui-mobile-voice-flow.cjs
// Only the fixture transport, microphone, clock for the clip limit, and speech
// engine are synthetic. Drive the shipped UI and its normal refresh timer.
const assert = require('node:assert/strict');
const path = require('node:path');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const engine = process.env.HARKEN_BROWSER ?? 'chromium';
assert(['chromium', 'webkit'].includes(engine), `Unsupported HARKEN_BROWSER: ${engine}`);
const assets = new Set(['index.html', 'favicon.svg', 'favicon.png', 'style.css', 'app.js',
  'vendor/marked.js', 'vendor/purify.js', 'vendor/highlight.min.js', 'code-viewer.js']);
const thread = 'a'.repeat(64);

function installFixture(id) {
  localStorage.setItem('harken.selectedThread', id);
  const fixture = window.fixture = {polls: 0, clips: 0, sends: [], speech: [], errors: [], offset: 0};
  const messages = Array.from({length: 32}, (_, i) => ({
    id: `m${i}`, role: i % 2 ? 'assistant' : 'user',
    text: `Message ${i}. ` + 'Sample text. '.repeat(i % 2 ? 22 : 9),
  }));
  let submission = null;
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const json = data => new Response(JSON.stringify(data), {headers: {'Content-Type': 'application/json'}});
  window.fetch = async (url, options = {}) => {
    const {pathname, searchParams} = new URL(url, location.href);
    const request = `${options.method || 'GET'} ${pathname}`;
    switch (request) {
      case 'GET /api/health': return json({status: 'ok', protocol_version: 1, server_version: '0.4.0'});
      case 'GET /api/threads': return json({threads: [{id, number: 1, title: 'Fixture', project: '/fixture',
        server: 'main', cli: 'claude', status: submission && !fixture.answer ? 'working' : 'idle'}]});
      case 'GET /api/models': return json({options: []});
      case 'GET /api/dictation/providers': return json({providers: [
        {id: 'local', configured: true, local: true, has_cost: false, model: 'fixture'},
      ]});
      case 'GET /api/submission': await delay(135); return json({submission});
      case 'GET /api/messages': {
        // Keep the receipt and history reads separated by several paint frames.
        await delay(400);
        const revision = fixture.answer ? 'b'.repeat(64) : id;
        if (searchParams.get('revision') === revision) {
          fixture.polls++;
          return json({unchanged: true});
        }
        return json({revision, messages: fixture.answer ? messages.concat(
          {id: 'echo', role: 'user', text: fixture.sends[0].text},
          {id: 'answer', role: 'assistant', text: fixture.answer}) : messages});
      }
      case 'POST /api/dictation': {
        const body = JSON.parse(options.body);
        if (body.provider !== 'local' || !body.audio_base64 || fixture.reply) break;
        fixture.clips++;
        // Deliberately ignore abort: the client must reject a late result itself.
        return new Promise(resolve => {
          fixture.reply = text => {
            fixture.reply = null;
            resolve(json({provider: 'local', model: 'fixture', text}));
          };
        });
      }
      case 'POST /api/send': {
        const body = JSON.parse(options.body);
        fixture.sends.push(body);
        submission = {thread: id, request_id: body.request_id, state: 'accepted'};
        return json({submission});
      }
    }
    fixture.errors.push(request);
    throw Error(`Unexpected request: ${request}`);
  };
  const now = Date.now;
  Date.now = () => now() + fixture.offset;
  Object.defineProperty(navigator, 'mediaDevices', {value: {async getUserMedia() {
    const track = {enabled: true, readyState: 'live', stop() { this.readyState = 'ended'; }};
    return {getTracks: () => [track], getAudioTracks: () => [track]};
  }}});
  window.MediaRecorder = class {
    static isTypeSupported() { return true; }
    start() { this.state = 'recording'; }
    stop() {
      this.state = 'inactive';
      this.ondataavailable({data: new Blob(['synthetic clip'])});
      setTimeout(() => this.onstop(), 0);
    }
  };
  window.AudioContext = class {
    createMediaStreamSource() { return {connect() {}}; }
    createAnalyser() { return {getByteTimeDomainData(samples) { samples.fill(fixture.talking ? 150 : 128); }}; }
    async resume() { this.state = 'running'; }
    async close() {}
  };
  window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
  Object.defineProperty(window, 'speechSynthesis', {value: {
    getVoices: () => [{name: 'Test', lang: 'en-US', localService: true}], cancel() {},
    speak(utterance) {
      fixture.speech.push(utterance.text);
      utterance.onstart?.();
      if (utterance.text === fixture.answer) fixture.finishReading = () => utterance.onend();
      else setTimeout(() => utterance.onend?.(), 20);
    },
  }});
}

// Sampling only after the poll resolves misses the one-row jump in WebKit.
async function sampleFrames({bottom, pending}) {
  const view = document.querySelector('#messages');
  const top = node => node.getBoundingClientRect().top;
  const frame = () => new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Error('Frame sampling stalled')), 3000);
    requestAnimationFrame(() => { clearTimeout(timer); resolve(); });
  });
  if (!pending) view.scrollTop = bottom ? view.scrollHeight : view.scrollHeight / 3;
  const wrap = document.querySelector('.composer-wrap');
  await frame(); await frame();
  const anchor = [...view.querySelectorAll('.markdown')].find(node => node.getBoundingClientRect().bottom > top(view));
  if (!anchor || top(anchor) >= view.getBoundingClientRect().bottom) throw Error('No visible message to track');
  const first = fixture.polls, start = performance.now(), positions = new Set();
  let frames = 0;
  do {
    await frame(); frames++;
    if (performance.now() - start > 12000) throw Error('Missing periodic history polls');
    if (!anchor.isConnected || document.querySelector('#settings-dialog').getClientRects().length) throw Error('Unexpected view change');
    const mic = document.querySelector('#dict-record'), label = document.querySelector('.composer #transcription-progress');
    const visible = Boolean(label?.getClientRects().length);
    if (visible !== pending) throw Error('Wrong Transcribing... visibility');
    if (pending) {
      const r = label.getBoundingClientRect(), m = mic.getBoundingClientRect();
      if (label.innerText !== 'Transcribing...' || r.top < 0 || r.bottom > innerHeight || r.left < 0 || r.right > innerWidth ||
          label.scrollWidth > label.clientWidth || getComputedStyle(label).visibility !== 'visible') throw Error('Transcribing... not readable');
      if (mic.disabled || mic.getAttribute('aria-label') !== 'Cancel transcription' ||
          document.elementFromPoint(m.x + m.width / 2, m.y + m.height / 2)?.closest('button') !== mic) throw Error('Stop unavailable');
    }
    positions.add([top(anchor), view.scrollTop, view.clientHeight, top(mic)].join(':'));
    if (positions.size !== 1) throw Error(`Conversation shifted: ${[...positions]}`);
  } while (fixture.polls - first < (pending ? 1 : 2) || performance.now() - start < (pending ? 3300 : 6500));
  if (!pending && Math.abs(top(wrap.querySelector('.composer')) - top(wrap) - parseFloat(getComputedStyle(wrap).paddingTop)) > 0.5) {
    throw Error('Unexpected space above the idle composer');
  }
  return {frames, polls: fixture.polls - first, bottom: view.scrollHeight - view.clientHeight - view.scrollTop <= 2};
}

// Verify the painted indicators, not just the recorder state or a visible wrapper.
async function sampleRecording({text, handsfree, poll, sends}) {
  const bar = document.querySelector('#recording-progress'), clock = bar.querySelector('span:not(.recording-dots)');
  const dots = [...bar.querySelectorAll('.recording-dots i')], stop = document.querySelector('#dict-record');
  const draft = document.querySelector('#prompt'), view = document.querySelector('#messages');
  const rect = node => node.getBoundingClientRect();
  const visible = node => {
    const r = rect(node), style = getComputedStyle(node);
    return r.width > 0 && r.height > 0 && r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight
      && style.visibility === 'visible' && Number(style.opacity) > 0;
  };
  const start = performance.now(), first = fixture.polls, ticks = new Set(), motion = new Set(), positions = new Set();
  let frames = 0;
  do {
    await new Promise(resolve => requestAnimationFrame(resolve)); frames++;
    if (performance.now() - start > 9000) {
      throw Error(`Recording sample timed out: ${frames} frames, ${fixture.polls - first} polls, ${ticks.size} ticks, ${motion.size} dot positions`);
    }
    if (!visible(clock) || clock.scrollWidth > clock.clientWidth || !/^0:\d\d$/.test(clock.innerText) ||
        dots.length !== 5 || !dots.every(visible)) {
      throw Error(`Recording indicators missing at ${innerWidth}px: clock=${visible(clock)}, dots=${dots.filter(visible).length}`);
    }
    const mic = rect(stop);
    if (stop.disabled || !visible(stop) || stop.getAttribute('aria-label') !== (handsfree ? 'Stop hands-free' : 'Stop recording and transcribe') ||
        document.elementFromPoint(mic.x + mic.width / 2, mic.y + mic.height / 2)?.closest('button') !== stop) throw Error('Stop unreachable');
    if (draft.value !== text || (text && (!visible(draft) || draft.scrollHeight > draft.clientHeight + 1))) throw Error('Draft lost or clipped');
    if (fixture.sends.length !== sends || document.querySelector('#settings-dialog').open) throw Error('Unexpected send or Settings');
    const controls = [...document.querySelectorAll('.composer-toolbar > *')].filter(node => node.getClientRects().length);
    for (const node of controls) {
      const r = rect(node), b = rect(bar);
      if (!visible(node) || (node !== bar && r.left < b.right && r.right > b.left && r.top < b.bottom && r.bottom > b.top)) {
        throw Error(`Recording progress overlaps or clips ${node.id || node.className}`);
      }
    }
    ticks.add(clock.innerText); motion.add(rect(dots[0]).top);
    positions.add([view.scrollTop, view.clientHeight, mic.x, mic.y, rect(draft).width, rect(clock).left].join(':'));
    if (positions.size !== 1) throw Error(`Recording layout shifted: ${[...positions]}`);
  } while (performance.now() - start < (poll ? 3300 : 1250) || (poll && fixture.polls === first) ||
           frames <= 20 || ticks.size < 2 || motion.size < 3);
  return {frames, polls: fixture.polls - first, ticks: ticks.size, motion: motion.size};
}

async function checkRotation(page, width) {
  const portrait = page.viewportSize(), landscape = {width: portrait.height, height: width};
  const draft = page.locator('#prompt');
  await draft.fill('Keep this draft');
  await draft.blur();
  const measure = () => page.evaluate(async () => {
    // Check the rendered response, not just the follow flag. A later poll can
    // repair a missed resize and hide the jump from a final-state assertion.
    await new Promise(requestAnimationFrame);
    await new Promise(requestAnimationFrame);
    const view = document.querySelector('#messages'), box = view.getBoundingClientRect();
    const last = view.querySelector('[data-message-id="m31"] .markdown').getBoundingClientRect();
    const older = view.querySelector('[data-message-id="m13"]').getBoundingClientRect();
    return {width: innerWidth, gap: view.scrollHeight - view.scrollTop - view.clientHeight,
      latest: last.bottom > box.top && last.bottom <= box.bottom, older: older.top - box.top};
  });
  await measure();
  await page.evaluate(() => {
    const view = document.querySelector('#messages');
    fixture.resizeGaps = [];
    // Sample after layout, before paint, so a later frame or poll cannot hide a jump.
    fixture.sampler = new ResizeObserver(() => {
      fixture.resizeGaps.push([innerWidth, view.scrollHeight - view.scrollTop - view.clientHeight]);
    });
    fixture.sampler.observe(view);
  });
  for (let cycle = 0; cycle < 3; cycle++) {
    for (const size of [landscape, portrait]) {
      await page.setViewportSize(size);
      const state = await measure();
      assert.equal(state.width, size.width);
      assert(state.latest && Math.abs(state.gap) <= 2, `Rotation ${cycle}: ${JSON.stringify(state)}`);
    }
  }
  const samples = await page.evaluate(() => { fixture.sampler.disconnect(); return fixture.resizeGaps; });
  for (const size of [landscape, portrait]) assert(samples.filter(([w]) => w === size.width).length >= 3);
  assert(samples.every(([, gap]) => Math.abs(gap) <= 2), JSON.stringify(samples));

  // Near the end of history, portrait may fit the remaining messages. That
  // layout clamp is not a user scroll to the bottom. Rotate back to check.
  await page.setViewportSize(landscape);
  await measure();
  await page.evaluate(() => {
    const view = document.querySelector('#messages');
    view.scrollTop = view.scrollHeight - view.clientHeight - 125;
  });
  assert(Math.abs((await measure()).gap - 125) <= 2);
  await page.setViewportSize(portrait);
  assert(Math.abs((await measure()).gap) <= 2);
  await page.setViewportSize(landscape);
  assert(Math.abs((await measure()).gap - 125) <= 2, 'Lost landscape reading position');
  await page.setViewportSize(portrait);
  await measure();
  // A deliberate scroll away from the bottom must still win on rotation.
  await page.evaluate(() => {
    const view = document.querySelector('#messages');
    view.scrollTop += view.querySelector('[data-message-id="m13"]').getBoundingClientRect().top
      - view.getBoundingClientRect().top - 12;
  });
  const before = await measure();
  assert(Math.abs(before.older - 12) <= 2);
  for (const size of [landscape, portrait]) {
    await page.setViewportSize(size);
    const state = await measure();
    assert(!state.latest && Math.abs(state.older - before.older) <= 2, `History: ${JSON.stringify(state)}`);
  }
  assert.equal(await draft.inputValue(), 'Keep this draft');
  assert.equal(await draft.evaluate(node => node === document.activeElement), false);
  await draft.fill('');
  await draft.blur();
}

async function scenario(browser, width) {
  const page = await browser.newPage({viewport: {width, height: 844}, isMobile: true, hasTouch: true, deviceScaleFactor: 3});
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const request = route.request(), url = new URL(request.url());
    // WebKit intercepts even browser-local audio control icons (image) and
    // recording previews (other). Only resume fixture object URLs, never HTTP.
    if (engine === 'webkit' && request.method() === 'GET' && ['image', 'other'].includes(request.resourceType()) &&
        /^blob:https:\/\/fixture\.invalid\/[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(url.href)) {
      return route.continue();
    }
    const name = url.pathname.slice(1) || 'index.html';
    if (url.protocol !== 'https:' || url.origin !== 'https://fixture.invalid' || !assets.has(name) || request.method() !== 'GET') {
      errors.push(`Unexpected ${request.method()} ${request.resourceType()} request: ${url.protocol}${url.pathname}`);
      return route.abort();
    }
    return route.fulfill({path: path.resolve(__dirname, '../ui', name)});
  });
  await page.addInitScript(installFixture, thread);
  await page.goto('https://fixture.invalid/#token=synthetic');
  await page.locator('#messages article').nth(31).waitFor();
  assert.equal(await page.evaluate(() => innerWidth), width);
  await checkRotation(page, width);
  const mic = page.locator('#dict-record'), draft = page.locator('#prompt');
  const timer = page.locator('#recording-progress'), progress = page.locator('.composer #transcription-progress');
  const ready = page.locator('#voice-readiness');
  let sends = 0;
  async function recording(text, handsfree, poll = false) {
    await page.locator('#dict-record.recording').waitFor();
    const result = await page.evaluate(sampleRecording, {text, handsfree, poll, sends});
    assert(result.frames > 20 && result.ticks >= 2 && result.motion > 2, 'Clock and dots must advance');
    console.log(engine, width, handsfree ? 'hands-free' : 'ordinary', text ? 'with draft' : 'empty', result);
  }
  for (const bottom of [true, false]) {
    const result = await page.evaluate(sampleFrames, {bottom, pending: false});
    assert.equal(result.bottom, bottom);
    assert(result.frames > 60, 'Too few painted frames to check scroll stability');
    console.log(engine, width, bottom ? 'bottom' : 'scrollback', result);
  }
  assert.equal(await page.locator('.composer-wrap #voice-provider').count(), 0, 'No idle provider row');
  await page.evaluate(() => { const view = document.querySelector('#messages'); view.scrollTop = view.scrollHeight; });
  await draft.fill('Original');
  for (const autoStop of [true, false]) {
    if (!autoStop) await draft.fill('');
    await mic.click();
    await mic.locator('.dict-stop').waitFor();
    await recording(autoStop ? 'Original' : '', false);
    assert.equal(await mic.getAttribute('aria-label'), 'Stop recording and transcribe');
    assert.equal(await progress.isVisible(), false);
    if (autoStop) {
      await page.evaluate(() => { fixture.offset = 30000; });
    } else {
      await mic.click();
    }
    await page.waitForFunction(() => Boolean(fixture.reply));
    await page.evaluate(() => { fixture.offset = 0; });
    assert.equal(await timer.isVisible(), false);
    assert.equal(await progress.isVisible(), true, 'Visible Transcribing... required with Settings closed');
    const result = await page.evaluate(sampleFrames, {bottom: true, pending: true});
    assert(result.frames > 30);
    console.log(engine, width, autoStop ? 'auto-stop' : 'manual stop', result);
    assert.equal(await draft.inputValue(), autoStop ? 'Original' : '');
    if (autoStop) {
      await mic.click();
      assert.equal(await progress.isVisible(), false, 'Cancel must not wait for the provider');
    }
    await page.evaluate(text => fixture.reply(text), autoStop ? 'Late result' : 'Review this');
    await page.waitForFunction(() => !document.querySelector('#dict-record').disabled && document.querySelector('#dict-record').getAttribute('aria-busy') === 'false');
    assert.equal(await progress.isVisible(), false);
    assert.equal(await draft.inputValue(), autoStop ? 'Original' : 'Review this');
  }
  assert.equal(await page.locator('#voice-feedback').isVisible(), false);
  const edited = 'Review this change.';
  await draft.fill(edited);
  await page.locator('#handsfree').click();
  await ready.filter({hasText: /^Draft ready/}).waitFor();
  assert.equal(await draft.inputValue(), edited);
  // Use the real speech/pause detector and recorder restart. The startup hint
  // expires independently; sample poll stability after its normal dismissal.
  await page.locator('#voice-feedback').waitFor({state: 'hidden'});
  let expected = edited;
  await recording(expected, true);
  async function say(phrase) {
    const toolbar = page.locator('.composer-toolbar');
    const height = (await toolbar.boundingBox()).height;
    await page.evaluate(() => { fixture.talking = true; });
    await ready.filter({hasText: 'Hearing speech'}).waitFor();
    await page.waitForFunction(() => vadVoice >= 150);
    await page.evaluate(() => { fixture.talking = false; });
    await page.waitForFunction(() => Boolean(fixture.reply));
    assert.equal(await timer.isVisible(), false);
    assert.match(await ready.innerText(), /Transcribing/);
    assert.equal((await toolbar.boundingBox()).height, height, 'No toolbar jump between phrases');
    await page.evaluate(text => fixture.reply(text), phrase);
    expected += (expected ? '\n' : '') + phrase;
    await ready.filter({hasText: /^Draft ready/}).waitFor();
    await recording(expected, true, true);
  }
  await say('Check the tests.');
  await say('Include the results.');
  assert.equal(await draft.inputValue(), expected);
  assert.deepEqual(await page.evaluate(() => fixture.sends), [], 'No automatic send');
  await page.getByRole('button', {name: 'Send', exact: true}).click();
  await page.waitForFunction(() => fixture.sends.length === 1);
  await ready.filter({hasText: /CLI is working/}).waitFor();
  assert.equal(await draft.inputValue(), '');
  assert.equal(await timer.isVisible(), false, 'No capture while working');
  const answer = 'Review complete.';
  await page.evaluate(text => { fixture.answer = text; }, answer);
  await page.locator('article.assistant').getByText(answer, {exact: true}).waitFor();
  await page.locator('#speech-stop').waitFor();
  assert.equal(await ready.innerText(), 'Speaking');
  assert.equal(await timer.isVisible(), false, 'No capture during readback');
  await page.evaluate(() => fixture.finishReading());
  await ready.filter({hasText: /^Ready for prompt$/}).waitFor();
  await timer.waitFor();
  assert.equal(await page.locator('#speech-stop').isVisible(), false);
  assert.equal(await page.locator('#settings-dialog').isVisible(), false);
  // Start from empty too: the first phrase must not hide the next capture.
  const sentText = expected;
  sends = 1;
  expected = '';
  await recording(expected, true);
  await say('Next');
  await say('One more phrase.');
  await mic.click();
  await timer.waitFor({state: 'hidden'});
  assert.equal(await draft.inputValue(), expected, 'Stop must preserve the entire unsent draft');
  const state = await page.evaluate(() => ({clips: fixture.clips, sends: fixture.sends, speech: fixture.speech, errors: fixture.errors}));
  assert.equal(state.clips, 6);
  assert.deepEqual(state.sends.map(({thread, text}) => ({thread, text})), [{thread, text: sentText}]);
  assert.deepEqual(state.speech.filter(text => text !== 'Read aloud enabled.'),
    ['Draft ready', 'Draft ready', 'Draft ready', answer, 'Ready for prompt', 'Draft ready', 'Draft ready']);
  assert.deepEqual([...errors, ...state.errors], []);
  await page.close();
  console.log(`PASS: ${engine} ${width}px real polls, delayed transcription, cancellation, edited send, readback and ready`);
}

(async () => {
  const browser = await playwright[engine].launch({headless: true});
  try {
    for (const width of [320, 390, 430]) await scenario(browser, width);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
