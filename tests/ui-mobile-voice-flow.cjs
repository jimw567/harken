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
      case 'GET /api/health': return json({status: 'ok', protocol_version: 1, server_version: '0.5.0'});
      case 'GET /api/threads': return json({threads: [{id, number: 1, title: 'Fixture', project: '/fixture',
        server: 'main', cli: 'claude', status: submission && !fixture.answer ? 'working' : 'idle'}]});
      case 'GET /api/models': return json({options: []});
      case 'GET /api/dictation/providers': return json({providers: [
        {id: 'local', configured: true, local: true, has_cost: false, model: 'fixture'},
      ]});
      case 'GET /api/submission':
        await delay(135);
        // The first prompt is observed as soon as its saved answer arrives,
        // before hands-free starts recording and pins the next enabled button.
        if (fixture.step && fixture.answer && submission?.state === 'accepted') {
          submission = {...submission,state:'observed',observed_uuid:'echo'};
        }
        return json({submission});
      case 'GET /api/messages': {
        if (fixture.step) {
          if (fixture.hold && !searchParams.has('revision')) await new Promise(resolve => { fixture.release = resolve; });
          if (fixture.step.id === 'second') {
            // The latest recommendation survived compaction; its prompt is no
            // longer in the fresh transcript, including at spoken preflight.
            return json({messages:[fixture.step], proceed_id:fixture.proceedId, final_response:'second',
              revision:'second'});
          }
          const rows = messages.concat(fixture.step);
          if (fixture.step.id === 'raise') return json({messages:rows, final_response:'raise',
            raise_pr_id:'00000000-0000-8000-8000-000000000005', revision:'raise'});
          if (fixture.step.id === 'restart') return json({messages:rows, final_response:'restart',
            restart_id:'00000000-0000-8000-8000-000000000004', revision:'restart'});
          return json({messages: rows, proceed_id: fixture.proceedId, revision: rows.at(-1).id});
        }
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
        if (fixture.silent) {
          submission = {...submission, state:'observed', observed_uuid:'quiet'};
          fixture.step.push({role:'user',id:'quiet',text:body.text,silent_turn:true});
          fixture.proceedId = null;
        }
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
      const hint = utterance.text.includes('You can say proceed.');
      if (utterance.text === fixture.answer) fixture.finishReading = () => utterance.onend();
      else if (hint && fixture.failHint) setTimeout(() => utterance.onerror?.(), 20);
      else if (hint && fixture.holdHint) fixture.finishHint = () => { fixture.finishHint = null; utterance.onend?.(); };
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

const PROCEED_HINT = 'You can say proceed.';

async function proceedScenario(page) {
  const lastCue = () => page.evaluate(() => fixture.speech.at(-1));
  const hints = () => page.evaluate(hint => fixture.speech.filter(t => t.includes(hint)).length, PROCEED_HINT);
  const draft = page.locator('#prompt'), mic = page.locator('#dict-record');
  const proceed = page.getByRole('button', {name:'Proceed', exact:true});
  const recording = () => page.locator('#dict-record.recording').waitFor();
  const phrase = async text => {
    await recording();
    await page.evaluate(() => { vadVoice = 150; dictStop(); });
    await page.waitForFunction(() => Boolean(fixture.reply));
    await page.evaluate(value => fixture.reply(value), text);
  };
  const first = '00000000-0000-8000-8000-000000000001';
  for (const [id, text] of [['user-step','Your turn: Reload the page.'],
      ['permission','Authorization required: Reply restart to restart the service.'],
      ['raise','PR scope: forge.example/dev/sample:topic -> forge.example/team/sample:main\n\n' +
        'Authorization required: Reply "raise PR" to commit, push and raise the prepared PR against the specified fork using the PR skill.'],
      ['restart','Authorization required: Reply rhs to restart the Harken backend with its existing settings.']]) {
    await page.evaluate(step => { fixture.step = step; }, {id, role:'assistant', text});
    const row = page.locator(`article[data-message-id="${id}"]`);
    await row.locator('.markdown strong').waitFor();
    if (id==='restart') await row.getByRole('button',{name:'Restart Harken Server',exact:true}).waitFor();
    if (id==='raise') await row.getByRole('button',{name:'Raise PR',exact:true}).waitFor();
    assert.equal(await proceed.count(),0);
    await row.getByRole('button',{name:'Read aloud'}).click();
    // Paragraphs in the rendered Markdown are separated by one newline.
    await page.waitForFunction(value => fixture.speech.at(-1) === value && !speaking, text.replace('\n\n', '\n'));
    await page.locator('#handsfree').tap(); await phrase('Proceed'); await recording();
    assert(await page.locator('#pr-confirm-dialog').isHidden());
    assert.deepEqual(await page.evaluate(() => fixture.sends),[]);
    assert.equal(await draft.inputValue(),'');
    await page.locator('#handsfree').tap();
    await page.waitForFunction(() => !handsfree && !dictPending && !voiceCuePending);
  }
  assert.equal(await hints(), 0, 'Only Proceed may be announced');
  await page.evaluate(id => {
    fixture.proceedId = id;
    fixture.step = {id:'first',role:'assistant',text:'Next: Inspect the sample.'};
  }, first);
  await proceed.waitFor();
  await mic.tap(); await recording(); await mic.tap();
  await page.waitForFunction(() => Boolean(fixture.reply));
  await page.evaluate(() => fixture.reply('Proceed'));
  await page.waitForFunction(() => document.querySelector('#prompt').value === 'Proceed' && !dictPending && !voiceCuePending);
  assert.equal(await hints(), 0, 'Hands-free is off');
  await page.locator('#handsfree').tap();
  await recording();
  assert.equal(await lastCue(), `Draft ready. ${PROCEED_HINT}`);
  for (const text of ['Please proceed', 'How should we proceed?', 'Next']) await phrase(text);
  await recording();
  assert.equal(await lastCue(), 'Draft ready');
  assert.equal(await hints(), 1, 'One suggestion is announced once');
  const expected = 'Proceed\nPlease proceed\nHow should we proceed?\nNext';
  assert.equal(await draft.inputValue(),expected);
  assert.deepEqual(await page.evaluate(() => fixture.sends),[]);
  // Replace the recommendation while a clip is being transcribed. Same text,
  // different turn: not an authorization for the replacement.
  await page.evaluate(() => { vadVoice = 150; dictStop(); });
  await page.waitForFunction(() => Boolean(fixture.reply));
  await page.evaluate(() => { fixture.step.id='second'; fixture.proceedId=fixture.proceedId.slice(0,-1)+'2'; });
  await page.locator('article[data-message-id="second"] .proceed-action').waitFor();
  await page.evaluate(() => fixture.reply('Proceed.'));
  await recording();
  assert.equal(await lastCue(), `Draft ready. ${PROCEED_HINT}`, 'A new suggestion is announced');
  assert.equal(await hints(), 2);
  assert.deepEqual(await page.evaluate(() => fixture.sends),[]);
  assert.equal(await draft.inputValue(),expected);
  await page.evaluate(() => { fixture.hold = true; });
  await phrase('Proceed');
  await page.waitForFunction(() => Boolean(fixture.release));
  await page.locator('#handsfree').tap();
  await page.evaluate(() => { fixture.hold = false; fixture.release(); });
  await page.waitForFunction(() => !dictPending && !resultCheck && !handsfree);
  assert.deepEqual(await page.evaluate(() => fixture.sends),[]);
  await page.locator('#handsfree').tap(); await phrase('Proceed.');
  await page.waitForFunction(() => fixture.speech.includes('Over and out'));
  const body = {thread, request_id:first.slice(0,-1)+'2', text:'Proceed with the suggested next step in your preceding response.'};
  assert.deepEqual(await page.evaluate(() => fixture.sends),[body]);
  assert.equal(await draft.inputValue(),expected);
  assert.equal(await page.locator('#recording-progress').isVisible(),false);
  await page.evaluate(() => {
    fixture.answer = 'Next: Compare the results.';
    fixture.step = [{...fixture.step}, {id:'echo',role:'user',text:fixture.sends[0].text},
      {id:'next',role:'assistant',text:fixture.answer}];
    fixture.proceedId=fixture.proceedId.slice(0,-1)+'3';
  });
  await page.waitForFunction(() => Boolean(fixture.finishReading));
  assert.equal(await page.evaluate(() => fixture.speech.at(-1)), 'Next: Compare the results.');
  await page.evaluate(() => fixture.finishReading()); await recording();
  assert.equal(await draft.inputValue(),expected);
  assert.equal(await lastCue(), `Draft ready. ${PROCEED_HINT}`);
  assert.equal(await page.evaluate(() => fixture.speech.filter(t => t === 'Over and out').length), 1);
  assert.equal(await page.evaluate(() => fixture.sends.length),1);
  // The next request ends entirely between idle polls. No new assistant
  // signature or busy sample can release hands-free for this one.
  await page.evaluate(() => { fixture.silent = true; });
  await page.waitForFunction(() => document.querySelector('.proceed-action button:enabled'));
  if (page.viewportSize().width === 390) await proceed.click();
  else await phrase('Proceed.');
  await page.waitForFunction(() => fixture.sends.length === 2);
  assert.deepEqual(await page.evaluate(() => fixture.sends[1]), {...body,request_id:first.slice(0,-1)+'3'});
  await page.locator('article[data-message-id="quiet"] .silent-turn').waitFor();
  await recording();
  assert.equal(await draft.inputValue(),expected);
  assert.equal(await proceed.count(),0);
  assert.equal(await page.evaluate(() => fixture.sends.length),2);
  assert.equal(await page.evaluate(() => fixture.speech.at(-1)), 'Draft ready');
  // A suggestion that becomes available while listening is announced too, and
  // the capture that follows can use it.
  await page.evaluate(() => { fixture.step.push({id:'late',role:'assistant',text:'Next: Check the late result.'}); });
  await page.locator('article[data-message-id="late"]').waitFor();
  await page.waitForFunction(() => dictRecorder && !speaking && !voiceCuePending && !dictStarting);
  let before = await hints();
  await page.evaluate(id => { fixture.proceedId = id; }, first.slice(0,-1)+'4');
  await proceed.waitFor();
  await page.waitForFunction(([hint, count]) => fixture.speech.filter(t => t.includes(hint)).length === count,
    [PROCEED_HINT, before + 1]);
  await recording();
  assert.equal(await draft.inputValue(),expected);
  assert.equal(await page.evaluate(() => fixture.sends.length),2);
  // Never cut into speech: keep that clip, then announce at the next cue.
  before = await hints();
  await page.evaluate(() => { fixture.talking = true; });
  await page.waitForFunction(() => vadVoice > 0);
  await page.evaluate(id => { window.speechClip = dictRecorder; fixture.proceedId = id; }, first.slice(0,-1)+'5');
  await page.waitForFunction(id => document.querySelector('.proceed-action button:enabled')?.dataset.followUpId === id,
    first.slice(0,-1)+'5');
  await page.waitForTimeout(300);
  assert(await page.evaluate(() => dictRecorder === speechClip && speechClip.state === 'recording'));
  assert.equal(await hints(), before);
  await page.evaluate(() => { fixture.talking = false; dictStop(); });
  await page.waitForFunction(() => Boolean(fixture.reply));
  await page.evaluate(() => fixture.reply('Kept words'));
  await recording();
  assert.equal(await draft.inputValue(),expected+'\nKept words');
  assert.equal(await lastCue(), `Draft ready. ${PROCEED_HINT}`);
  assert.equal(await hints(), before + 1);
  // One short sound is too brief to count as speech, but may be a first word.
  // Wait as long as the pause that ends a phrase before discarding that clip.
  const shortSound = id => page.evaluate(id => new Promise(resolve => {
    window.speechClip = dictRecorder;
    new MutationObserver((_, onset) => {
      if (document.querySelector('.proceed-action button')?.dataset.followUpId !== id) return;
      onset.disconnect(); vadStep(0.2); window.soundAt = performance.now(); resolve(vadVoice);
    }).observe(document.querySelector('#messages'), {childList:true, subtree:true, attributes:true});
    fixture.proceedId = id;
  }), id);
  before = await hints();
  let voiced = await shortSound(first.slice(0,-1)+'a');
  assert(voiced > 0 && voiced < 100, 'The sound must be shorter than speech: ' + voiced);
  await page.waitForTimeout(1000);
  assert(await page.evaluate(() => dictRecorder === speechClip && speechClip.state === 'recording'), 'A short first word was discarded');
  assert.equal(await hints(), before);
  await page.evaluate(() => { fixture.talking = true; });
  await page.waitForFunction(() => vadVoice >= 100);
  assert(await page.evaluate(() => dictRecorder === speechClip));
  await page.evaluate(() => { fixture.talking = false; dictStop(); });
  await page.waitForFunction(() => Boolean(fixture.reply));
  await page.evaluate(() => fixture.reply('Short word kept'));
  await recording();
  assert.equal(await draft.inputValue(),expected+'\nKept words\nShort word kept');
  assert.equal(await hints(), before + 1);
  voiced = await shortSound(first.slice(0,-1)+'b');
  assert(voiced > 0 && voiced < 100, 'The sound must be shorter than speech: ' + voiced);
  await page.waitForFunction(([hint, count]) => fixture.speech.filter(t => t.includes(hint)).length === count,
    [PROCEED_HINT, before + 2], {polling:20});
  assert(await page.evaluate(() => performance.now() - soundAt) >= 2000, 'The announcement did not wait for a full pause');
  await recording();
  // Speech that starts as the button appears is not measured yet. Keep it.
  const button = id => page.waitForFunction(value =>
    (document.querySelector('.proceed-action button:enabled')?.dataset.followUpId || null) === value, id);
  before = await hints();
  await page.evaluate(id => {
    window.speechClip = dictRecorder;
    window.onset = new MutationObserver(() => {
      if (document.querySelector('.proceed-action button')?.dataset.followUpId !== id) return;
      onset.disconnect(); fixture.talking = true; window.atOnset = vadVoice;
    });
    onset.observe(document.querySelector('#messages'), {childList:true, subtree:true, attributes:true});
    fixture.proceedId = id;
  }, first.slice(0,-1)+'6');
  await page.waitForFunction(() => vadVoice >= 100);
  assert.equal(await page.evaluate(() => atOnset), 0, 'The suggestion must arrive before any measured speech');
  assert(await page.evaluate(() => dictRecorder === speechClip && speechClip.state === 'recording'));
  assert.equal(await hints(), before);
  await page.evaluate(() => { fixture.holdHint = true; fixture.talking = false; dictStop(); });
  await page.waitForFunction(() => Boolean(fixture.reply));
  await page.evaluate(() => fixture.reply('First word kept'));
  await page.waitForFunction(() => Boolean(fixture.finishHint));
  assert.equal(await draft.inputValue(),expected+'\nKept words\nShort word kept\nFirst word kept');
  // The suggestion changes while it is being announced: announce the new one.
  await page.evaluate(id => { fixture.proceedId = id; }, first.slice(0,-1)+'7');
  await button(first.slice(0,-1)+'7');
  before = await hints();
  await page.evaluate(() => fixture.finishHint());
  await page.waitForFunction(() => Boolean(fixture.finishHint));
  assert.equal(await hints(), before + 1);
  assert.equal(await page.evaluate(() => Boolean(dictRecorder)), false, 'No recording between the two announcements');
  // It disappears while being announced: say only that the draft is ready.
  await page.evaluate(() => { fixture.proceedId = null; });
  await button(null);
  await page.evaluate(() => fixture.finishHint());
  await recording();
  assert.equal(await lastCue(), 'Draft ready');
  // Stop during the announcement starts no recording.
  await page.evaluate(id => { fixture.proceedId = id; }, first.slice(0,-1)+'8');
  await page.waitForFunction(() => Boolean(fixture.finishHint));
  await page.locator('#handsfree').tap();
  await page.evaluate(() => { fixture.finishHint?.(); fixture.holdHint = false; });
  await page.waitForTimeout(300);
  assert.equal(await page.evaluate(() => handsfree || Boolean(dictRecorder)), false);
  // Failed speech does not count as announced and does not repeat by itself.
  await page.evaluate(() => { fixture.failHint = true; });
  before = await hints();
  await page.locator('#handsfree').tap(); await recording();
  await page.waitForTimeout(1500);
  assert.equal(await hints(), before + 1);
  await page.evaluate(() => { fixture.failHint = false; });
  await phrase('Next again'); await recording();
  assert.equal(await lastCue(), `Draft ready. ${PROCEED_HINT}`);
  await phrase('Proceed');
  await page.waitForFunction(() => fixture.sends.length === 3);
  assert.equal(await page.evaluate(() => fixture.sends[2].request_id), first.slice(0,-1)+'8');
  await mic.tap();
}

async function scenario(browser, width, proceedOnly = false) {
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
  await page.locator('#messages article[data-message-id="m31"]').waitFor();
  assert.equal(await page.locator('#messages article').count(),20);
  // Let the initial bottom-follow frame finish before the simulated scroll up.
  await page.locator('#messages').evaluate(async view => {
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    view.scrollTop = 0;
  });
  await page.locator('#messages article').nth(31).waitFor();
  await page.locator('#messages').evaluate(view => { view.scrollTop = view.scrollHeight; view.dispatchEvent(new Event('scroll')); });
  assert.equal(await page.evaluate(() => innerWidth), width);
  if (proceedOnly) {
    await proceedScenario(page);
    assert.deepEqual([...errors, ...await page.evaluate(() => fixture.errors)], []);
    await page.close(); console.log(`PASS: Proceed ${engine} ${width}px voice, late results, cancellation and readback`);
    return;
  }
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
    await mic.tap();
    await mic.locator('.dict-stop').waitFor();
    await recording(autoStop ? 'Original' : '', false);
    assert.equal(await mic.getAttribute('aria-label'), 'Stop recording and transcribe');
    assert.equal(await progress.isVisible(), false);
    if (autoStop) {
      await page.evaluate(() => { fixture.offset = 30000; });
    } else {
      await mic.tap();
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
      await mic.tap();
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
  await page.locator('#handsfree').tap();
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
  await mic.tap();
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
    for (const width of [320, 390, 430]) await scenario(browser, width, true);
    for (const width of [320, 390, 430]) await scenario(browser, width);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
