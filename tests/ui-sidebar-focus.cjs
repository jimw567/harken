'use strict';
// A refresh rebuilds the sidebar. Keyboard focus must stay on the same control.
// Synthetic API only; no live sessions or prompts.
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path'), http = require('node:http');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const engine = process.env.HARKEN_BROWSER || 'chromium';
assert(['chromium','webkit'].includes(engine));
const root = path.resolve(__dirname, '../ui');
const files = ['index.html','app.js','style.css','code-viewer.js','vendor/marked.js','vendor/purify.js','vendor/highlight.min.js'];
const ids = Array.from({length:30}, (_, i) => (i + 1).toString(16).padStart(64, '0'));
async function scenario(browser, base, width) {
  const page = await browser.newPage({viewport:{width, height:600}}), errors = [], writes = [];
  let order = [...ids], status = 'idle';
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/api/**', async route => {
    if (route.request().method() !== 'GET') { writes.push(route.request().url()); return route.abort(); }
    const name = new URL(route.request().url()).pathname;
    if (name === '/api/health') return route.fulfill({json:{server_version:'0.5.0', protocol_version:1}});
    if (name === '/api/threads') return route.fulfill({json:{order_revision:'1'.padStart(32, '0'), discovery_complete:true,
      threads:order.map((id, index) => ({id, number:index + 1, title:'Task ' + ids.indexOf(id), project:'/work/sample', server:'fixture', cli:'claude', status}))}});
    return route.fulfill({json:name === '/api/submission' ? {submission:null} : name === '/api/dictation/providers' ? {providers:[]} : {messages:[]}});
  });
  await page.goto(base + '/#token=fixture');
  await page.waitForFunction(() => document.querySelectorAll('.thread-row').length === 30 && !busy);
  if (await page.locator('#sidebar-toggle').isVisible()) await page.locator('#sidebar-toggle').click();
  const focused = () => page.evaluate(() => {
    const node = document.activeElement, box = node.getBoundingClientRect();
    return {thread:node.closest('.thread-row')?.dataset.threadId || null, control:node.classList[0] || node.id || node.tagName,
      ring:node.matches(':focus-visible'), scroll:$('projects').scrollTop, top:Math.round(box.top)};
  });
  const poll = async () => {
    await page.evaluate(() => { document.querySelector('.thread-row').dataset.old = 'yes'; });
    await page.evaluate(() => refresh());
    await page.waitForFunction(() => !busy && !document.querySelector('[data-old]'), null, {timeout:5000});
  };
  // WebKit scrolls to a newly focused control after focus() returns, even on a
  // plain page. Wait for that scroll to settle before measuring or moving it.
  const focusRow = async (index, control) => {
    await row(index).locator('.' + control).focus();
    await page.waitForFunction(() => {
      const box = document.activeElement.getBoundingClientRect(), list = $('projects').getBoundingClientRect();
      return box.top >= list.top - 1 && box.bottom <= list.bottom + 1;
    }, null, {timeout:5000});
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
  };
  const row = index => page.locator('.thread-row[data-thread-id="' + ids[index] + '"]');
  // Start from the keyboard so the visible focus ring is part of the check.
  await page.locator('#search').focus(); await page.keyboard.press('Shift');
  for (const control of ['thread', 'thread-drag', 'thread-actions']) {
    await focusRow(20, control);
    const before = await focused();
    assert.equal(before.thread, ids[20]); assert.equal(before.control, control); assert(before.scroll > 0, 'The list is scrolled');
    for (let count = 0; count < 3; count++) { await poll(); assert.deepEqual(await focused(), before, control + ' keeps focus on unchanged poll ' + (count + 1)); }
  }
  // Focus kept offscreen by the user must not pull the list back.
  await focusRow(20, 'thread');
  await page.evaluate(() => { $('projects').scrollTop = 0; }); await poll();
  assert.deepEqual([(await focused()).thread, (await focused()).scroll], [ids[20], 0], 'Refresh does not scroll to the focused row');
  // Same thread after its content and position change, not the same slot.
  status = 'working'; order = [ids[20], ...ids.filter(id => id !== ids[20])]; await poll();
  assert.equal((await focused()).thread, ids[20], 'Focus follows the thread');
  // A pending save disables the reorder controls; stay on that row.
  await row(20).locator('.thread-actions').focus();
  await page.evaluate(() => { orderSaving = true; navigation(); orderSaving = false; navigation(); });
  assert.deepEqual([(await focused()).thread, (await focused()).control], [ids[20], 'thread']);
  // A removed thread does not hand focus to a different one.
  order = order.filter(id => id !== ids[20]); await poll();
  assert.equal((await focused()).thread, null);
  // Focus elsewhere is never taken.
  await page.locator('#search').focus(); await poll();
  assert.equal((await focused()).control, 'search');
  // The kept row still works from the keyboard.
  await row(3).locator('.thread').focus(); await poll(); await page.keyboard.press('Enter');
  await page.waitForFunction(id => selected === id, ids[3], {timeout:5000});
  assert.deepEqual(writes, []); assert.deepEqual(errors, []);
  await page.close(); console.log('PASS:', engine, width, 'sidebar focus survives refresh');
}
(async () => {
  const server = http.createServer((request, response) => {
    const file = request.url === '/' ? 'index.html' : request.url.slice(1).split('?')[0];
    if (!files.includes(file)) return response.writeHead(404).end();
    response.setHeader('Content-Type', file.endsWith('.js') ? 'application/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html');
    response.end(fs.readFileSync(path.join(root, file)));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const browser = await playwright[engine].launch({headless:true});
  try { for (const width of [320, 390, 430, 1280]) await scenario(browser, 'http://127.0.0.1:' + server.address().port, width); }
  finally { await browser.close(); server.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
