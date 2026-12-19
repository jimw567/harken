'use strict';
// Synthetic HTTP/native fixtures only. Never connects to a live Harken server.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), http = require('node:http'), os = require('node:os');
const root = path.resolve(__dirname, '../ui');
const a = 'a'.repeat(64), b = 'b'.repeat(64);

async function scenario(browser, base, native, mobile) {
  const page = await browser.newPage({viewport:mobile ? {width:390,height:844} : {width:1280,height:900}});
  const errors = [], mutations = [];
  let status = 'idle', polls = 0;
  let messages = [{id:'fixture-message',role:'assistant',timestamp:new Date(Date.now() - 60000).toISOString(),text:'Synthetic earlier answer'}];
  const record = {request_id:'synthetic-receipt',thread:a,state:'submitted',detail:'Synthetic acknowledgement'};
  let submission = null;
  function response(url) {
    const endpoint = new URL(url, base).pathname;
    if (endpoint === '/api/health') return {status:'ok',server_version:'0.3.0',protocol_version:1};
    if (endpoint === '/api/threads') return {send_enabled:true,busy_send_enabled:true,attachments_enabled:true,threads:[
      {id:a,title:'Alpha fixture',project:'/fixture',server:'fixture',cli:'claude',status},
      {id:b,title:'Beta fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}
    ]};
    if (endpoint === '/api/submission') return {submission:new URL(url, base).searchParams.get('thread') === a ? submission : null};
    if (endpoint === '/api/messages') { polls++; return {messages}; }
    if (endpoint === '/api/dictation/providers') return {providers:[]};
    if (endpoint === '/api/models') return {models:[]};
    throw Error('Unexpected fixture route ' + endpoint);
  }
  page.on('pageerror', error => errors.push(error.message));
  if (native) {
    await page.exposeFunction('fixtureInvoke', async (command, args) => {if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');
      if (command === 'app_info') return {version:'0.3.0',protocol_version:1};
      if (command === 'connect') return {};
      if (command === 'get_json') return response(args.path);
      mutations.push(command); throw Error('Unexpected native mutation ' + command);
    });
    await page.addInitScript(() => { window.__TAURI__ = {core:{invoke:(command,args) => window.fixtureInvoke(command,args)}}; });
  }
  await page.route('**/api/**', async route => {
    const req = route.request();
    if (req.method() !== 'GET') { mutations.push(req.url()); return route.fulfill({status:400,json:{error:'Unexpected mutation'}}); }
    await route.fulfill({json:response(req.url())});
  });
  await page.goto(base + '/#token=synthetic');
  if (native) {
    await page.locator('#ssh-target').fill('fixture.example');
    await page.locator('#server-token').fill('synthetic');
    await page.locator('#connect-button').click();
  }
  async function select(title) {
    if (mobile) await page.locator('#sidebar-toggle').click();
    await page.locator('button.thread').filter({hasText:title}).click();
    await page.waitForFunction(() => !busy && statusReady.has(selected) && document.querySelector('#messages [data-message-id]'));
  }
  const input = page.locator('#prompt');
  const notices = page.locator('#messages .send-rejection-text');
  const cards = page.locator('#messages .send-rejection');
  const refreshView = async () => { await page.waitForFunction(() => !busy); await page.evaluate(() => refresh()); await page.waitForFunction(() => !busy); };
  const timeline = () => page.locator('#messages > [data-message-id], #messages > .send-rejection').evaluateAll(nodes => nodes.map(node => node.dataset.messageId || 'warning'));
  await select('Alpha fixture');
  const command = '/pr rereview https://example.com/project/pull/42';
  await input.fill(command);
  await page.waitForFunction(() => !document.getElementById('send-button').disabled);
  await page.locator('#send-button').click();
  await notices.waitFor();
  const explanation = await notices.textContent();
  assert.match(explanation, /^Not sent: \/pr is not supported/);
  assert.match(explanation, /original CLI/);
  assert.match(explanation, /\/clear, \/compact, and \/rename/);
  assert.doesNotMatch(explanation, /requires confirmation/);
  assert.equal(await input.inputValue(), command);
  assert.equal(await cards.evaluate(node => getComputedStyle(node).animationName), 'none');
  const warningTime = await cards.locator('time').getAttribute('datetime');
  assert(Number.isFinite(Date.parse(warningTime)));
  assert.deepEqual(await timeline(), ['fixture-message','warning']);
  // An identical attempt does not spam the conversation or clear the draft.
  await input.press('Enter');
  assert.equal(await notices.count(), 1);
  const beforePolls = polls;
  await page.waitForTimeout(4200);
  assert(polls > beforePolls, 'Polling must redraw the conversation during the persistence check');
  assert.equal(await notices.isVisible(), true);
  assert.equal(await notices.textContent(), explanation);
  // Later prompts/replies must appear AFTER the warning, not push it back to
  // the bottom on every redraw. Updating a pre-warning answer keeps it before.
  const later = new Date(Date.parse(warningTime) + 1000).toISOString();
  messages = [{...messages[0],text:'Updated earlier answer'},
    {id:'later-user',role:'user',timestamp:later,text:'Later synthetic prompt'},
    {id:'later-answer',role:'assistant',timestamp:later,text:'Later synthetic answer\n\n' + 'Long response paragraph.\n\n'.repeat(80)}];
  await refreshView();
  assert.deepEqual(await timeline(), ['fixture-message','warning','later-user','later-answer']);
  assert.equal(await cards.locator('time').getAttribute('datetime'), warningTime);
  assert(await cards.evaluate(node => node.getBoundingClientRect().bottom < document.getElementById('messages').getBoundingClientRect().top), 'The old warning must scroll above the viewport as later answers arrive');
  // Redrawing while reading older text must not jump back to the bottom.
  await page.locator('#messages').evaluate(node => { node.scrollTop = 40; node.dispatchEvent(new Event('scroll')); });
  await page.waitForFunction(() => !followConversation);
  messages = [...messages,{id:'another-answer',role:'assistant',timestamp:later,text:'Another later response'}];
  await refreshView();
  assert.equal(await page.locator('#messages').evaluate(node => node.scrollTop), 40);
  await select('Beta fixture');
  assert.equal(await notices.count(), 0);
  await select('Alpha fixture');
  assert.equal(await notices.textContent(), explanation);
  assert.equal(await input.inputValue(), command);
  assert.deepEqual(await timeline(), ['fixture-message','warning','later-user','later-answer','another-answer']);
  if (!native) {
    await page.reload();
    await page.waitForFunction(() => !busy && statusReady.has(selected) && document.querySelector('#messages [data-message-id]'));
    assert.equal(await notices.textContent(), explanation);
    assert.equal(await input.inputValue(), command);
    assert.equal(await cards.locator('time').getAttribute('datetime'), warningTime);
    assert.deepEqual(await timeline(), ['fixture-message','warning','later-user','later-answer','another-answer']);
  }
  // Without usable timestamps, even retention dropping the original orphan
  // anchor must not push an older warning below the newer conversation.
  messages = messages.map(message => ({...message,timestamp:undefined}));
  await refreshView();
  assert.deepEqual(await timeline(), ['warning','later-user','later-answer','another-answer']);
  // A supported slash command is still idle-only with direct busy sends enabled.
  status = 'working';
  await page.waitForFunction(() => threads.find(t => t.id === selected)?.status === 'working');
  await input.fill('/clear'); await input.press('Enter');
  assert.match(await notices.last().textContent(), /Commands and personal skills require an idle session/);
  assert.equal(await input.inputValue(), '/clear');
  // A blocked readiness gate must not overwrite an existing pending receipt.
  status = 'blocked'; submission = record;
  await page.waitForFunction(() => submissions.get(selected)?.state === 'submitted');
  await page.evaluate(() => { submissions.get(selected).text = 'Previously submitted fixture'; composer(); });
  await input.fill('Unsent draft'); await input.press('Enter');
  assert.match(await notices.last().textContent(), /Not sent: Sent to Herdr/);
  assert.equal((await page.locator('.sent-prompt .markdown').textContent()).trim(), 'Previously submitted fixture');
  assert.equal(await page.locator('#outgoing-text').textContent(), '');
  assert.equal(await input.inputValue(), 'Unsent draft');
  status = 'idle'; submission = {...record,state:'observed'};
  await page.waitForFunction(() => !document.getElementById('send-button').disabled);
  await input.fill('x'.repeat(32769)); await input.press('Enter');
  assert.match(await notices.last().textContent(), /exceeds the 32 KiB limit/);
  // Untrusted command-like input stays text, not executable markup.
  await input.fill('<img src=x onerror=alert(1)>'); await input.press('Enter');
  assert.match(await notices.last().textContent(), /command-like input/);
  assert.equal(await cards.locator('img').count(), 0);
  // Reject before uploading a screenshot, and retain its preview.
  await page.locator('input[type=file]').setInputFiles({name:'fixture.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64')});
  await input.fill(command); await input.press('Enter');
  assert.match(await notices.last().textContent(), /\/pr is not supported/);
  assert.equal(await page.locator('#screenshot-preview img').isVisible(), true);
  assert.equal(await input.inputValue(), command);
  // Multiple warnings stay at their own anchors, including after another poll.
  assert.equal(await cards.count(), 6);
  assert.equal((await timeline()).indexOf('warning'), 0);
  assert.equal((await timeline()).filter(id => id === 'warning').length, 6);
  await refreshView();
  assert.equal(await cards.count(), 6);
  // Existing text-only storage migrates once, safely, without losing warnings.
  await page.evaluate(() => {
    save('sendRejections', selected, ['Not sent: Legacy fixture. Draft preserved.']);
    sendRejections.delete(scope() + ':' + selected); composer();
  });
  assert.equal(await notices.textContent(), 'Not sent: Legacy fixture. Draft preserved.');
  const migrated = await page.evaluate(() => saved('sendRejections', selected));
  assert.equal(migrated.length, 1); assert(Number.isFinite(Date.parse(migrated[0].timestamp)));
  await refreshView();
  assert.deepEqual(await page.evaluate(() => saved('sendRejections', selected)), migrated);
  if (!native) {
    await page.reload();
    await page.waitForFunction(() => !busy && statusReady.has(selected) && document.querySelector('#messages [data-message-id]'));
    assert.deepEqual(await page.evaluate(() => saved('sendRejections', selected)), migrated);
    assert.equal(await notices.textContent(), 'Not sent: Legacy fixture. Draft preserved.');
  }
  assert.deepEqual(mutations, []);
  assert.deepEqual(errors, []);
  await page.close();
  console.log('PASS: chronological timestamped warnings, scrolling, reload/migration, draft/receipt preservation, thread isolation, zero mutations (' + (native ? 'native bridge' : mobile ? 'mobile browser' : 'browser') + ')');
}

(async () => {
  const server = http.createServer((req,res) => {
    const name = req.url === '/' ? 'index.html' : req.url.slice(1);
    if (!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name)) return res.writeHead(404).end();
    res.setHeader('Content-Type',name.endsWith('.js') ? 'application/javascript' : name.endsWith('.css') ? 'text/css' : 'text/html');
    res.end(fs.readFileSync(path.join(root,name)));
  });
  await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
  const home = fs.mkdtempSync(path.join(os.tmpdir(),'harken-rejections-'));
  const browser = await chromium.launch({executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
  try {
    const base = 'http://127.0.0.1:' + server.address().port;
    await scenario(browser,base,false,false);
    await scenario(browser,base,false,true);
    await scenario(browser,base,true,false);
  } finally { await browser.close(); fs.rmSync(home,{recursive:true,force:true}); await new Promise(resolve => server.close(resolve)); }
})().catch(error => { console.error(error); process.exitCode=1; });
