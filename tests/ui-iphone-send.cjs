'use strict';
// Playwright exercises the edit, not the native iOS inline prediction overlay.
const assert = require('node:assert/strict');
const path = require('node:path');
const {EventEmitter, once} = require('node:events');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assets = new Set(['index.html', 'app.js', 'style.css', 'favicon.svg', 'favicon.png',
  'vendor/marked.js', 'vendor/purify.js', 'vendor/highlight.min.js', 'code-viewer.js']);
const id = 'a'.repeat(64);

async function scenario(browser, engine, width) {
  const page = await browser.newPage({viewport: {width, height: 844}, isMobile: true, hasTouch: true,
    userAgent: playwright.devices['iPhone 13'].userAgent});
  page.setDefaultTimeout(10000);
  const errors = [], sends = [], transport = new EventEmitter();
  let receipt = null;
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const request = route.request(), url = new URL(request.url()), name = url.pathname.slice(1) || 'index.html';
    if (engine === 'webkit' && request.method() === 'GET' && request.resourceType() === 'image' &&
        /^blob:https:\/\/fixture\.invalid\/[a-f0-9-]+$/.test(url.href)) return route.continue();
    if (url.protocol === 'https:' && url.origin === 'https://fixture.invalid') {
      if (request.method() === 'POST' && name === 'api/send') {
        sends.push({route, body: request.postDataJSON()}); // Withhold the receipt until the next draft exists.
        transport.emit('send');
        return;
      }
      if (request.method() === 'GET') {
        if (assets.has(name)) return route.fulfill({path: path.resolve(__dirname, '../ui', name)});
        const responses = {
          'api/health': {status: 'ok', server_version: '0.4.0', protocol_version: 1},
          'api/threads': {threads: [{id, title: 'Fixture', project: '/fixture', server: 'fixture', cli: 'claude', status: 'idle'}]},
          'api/submission': {submission: receipt}, 'api/messages': {messages: []},
          'api/models': {options: []}, 'api/dictation/providers': {providers: []},
        };
        if (Object.hasOwn(responses, name)) return route.fulfill({json: responses[name]});
      }
    }
    errors.push(`${request.method()} ${name}`);
    return route.abort();
  });
  await page.addInitScript(thread => localStorage.setItem('harken.selectedThread', thread), id);
  await page.goto('https://fixture.invalid/#token=synthetic');
  await page.waitForFunction(() => selected && !busy && !document.getElementById('prompt').disabled);
  assert.equal(await page.evaluate(() => innerWidth), width);
  const prompt = page.locator('#prompt'), send = page.locator('#send-button');
  await prompt.tap();
  await prompt.evaluate(input => {
    window.edits = [];
    window.blurs = 0;
    input.addEventListener('blur', () => window.blurs++);
    const replace = input.setRangeText;
    input.setRangeText = function(...args) {
      window.edits.push([this.value, ...args.slice(0, 3)]);
      return replace.apply(this, args);
    };
  });
  await page.keyboard.type('Go ahead');
  await prompt.dispatchEvent('keydown', {key: 'Enter', isComposing: true});
  assert.equal(await prompt.inputValue(), 'Go ahead');
  assert.equal(sends.length, 0);
  const second = 'Hello\n\u{1f44b}';
  for (const [index, text] of ['Go ahead', second].entries()) {
    assert.equal(await prompt.inputValue(), text);
    assert.equal(await send.isEnabled(), true);
    // Send the whole draft even with a partial selection.
    if (index) await prompt.evaluate(input => input.setSelectionRange(1, 3));
    if (index) {
      await send.evaluate(button => button.addEventListener('click', () => {
        window.focusAtClick = document.activeElement === document.getElementById('prompt');
        window.blursAtClick = window.blurs;
      }, {capture: true, once: true}));
      await send.tap();
    } else await page.keyboard.press('Enter');
    if (sends.length === index) await once(transport, 'send', {signal: AbortSignal.timeout(10000)});
    assert.equal(await prompt.isVisible(), true);
    assert.equal(await prompt.inputValue(), '');
    assert.equal(await page.evaluate(() => saved('draft', selected)), '');
    assert.equal(await send.isDisabled(), true);
    assert.equal(sends.length, index + 1);
    const {body, route} = sends[index];
    assert.equal(body.thread, id);
    assert.equal(body.text, text);
    if (!index) {
      assert.equal(await page.evaluate(() => window.blurs), 0, 'Return must keep the keyboard focus');
      assert.equal(await prompt.evaluate(node => node === document.activeElement), true);
    } else {
      // A native tap can blur before click. The clear must not steal focus or
      // cause another blur. Keyboard visibility requires the physical check.
      assert.equal(await prompt.evaluate(node => window.blurs === window.blursAtClick &&
        (node === document.activeElement) === window.focusAtClick), true, 'Send must not change focus during the clear');
      if (!await page.evaluate(() => window.focusAtClick)) await prompt.tap();
    }
    await page.keyboard.insertText(second); // Intentionally identical to the second submission.
    assert.equal(await prompt.inputValue(), second);
    receipt = {thread: id, request_id: body.request_id, state: 'observed'};
    await route.fulfill({json: {submission: receipt}});
    await page.waitForFunction(request => !sending && !busy && submissions.get(selected)?.request_id === request &&
      submissions.get(selected)?.state === 'observed', body.request_id);
    await page.evaluate(() => refresh());
    assert.equal(await prompt.inputValue(), second);
    assert.equal(await page.evaluate(() => saved('draft', selected)), second);
    assert.equal(await prompt.evaluate(node => node === document.activeElement), true);
  }
  await prompt.fill('<blocked');
  await page.keyboard.press('Enter');
  await page.locator('.send-rejection').filter({hasText: 'Draft preserved'}).waitFor();
  assert.equal(await prompt.inputValue(), '<blocked');
  assert.equal(await prompt.evaluate(node => node.closest('[writingsuggestions="false" i], [autocorrect="off" i]') === null), true);
  assert.equal(sends.length, 2);
  assert.deepEqual(errors, []);
  assert.deepEqual(await page.evaluate(() => window.edits), [['Go ahead', '', 0, 8], [second, '', 0, second.length]]);
  await page.close();
  console.log(`PASS: ${engine} ${width}px iPhone range edit, Return, Send, rejection and delayed receipts`);
}

(async () => {
  for (const engine of ['chromium', 'webkit']) {
    const browser = await playwright[engine].launch({headless: true});
    try { for (const width of [320, 390, 430]) await scenario(browser, engine, width); }
    finally { await browser.close(); }
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
