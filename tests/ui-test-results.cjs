'use strict';
// All browser and native requests terminate in this fixture. No server or agent is used.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const origin = 'https://fixture.invalid', first = 'a'.repeat(64), other = 'b'.repeat(64);
const prompt = 'Reply **PASS** or **FAIL**.';
const step = (id, text = 'Check the visible label.\n\n' + prompt) => ({id, role:'assistant', text});

async function scenario(browser, width, native) {
  const phone = width < 600;
  const page = await browser.newPage({viewport:{width,height:820}, hasTouch:phone, isMobile:phone});
  const errors = [], posts = [], unexpected = [];
  let messages = [step('one')], pendingRead, status = 'idle', submission = null, uncertain = false;
  page.on('pageerror', err => errors.push(err.message));
  await page.addInitScript(() => {
    // Drive polling explicitly, including navigation during the verification GET.
    const interval = window.setInterval;
    window.setInterval = (fn, ms, ...args) => fn.name === 'refresh' ? 0 : interval(fn, ms, ...args);
  });
  async function read(url) {
    const parsed = new URL(url, origin), active = parsed.searchParams.get('thread') === first;
    switch (parsed.pathname) {
      case '/api/health': return {server_version:'0.4.0',protocol_version:1};
      case '/api/threads': return {attachments_enabled:true,threads:[
        {id:first,title:'Test thread',cli:'claude',project:'/fixture',status},
        {id:other,title:'Other thread',cli:'claude',project:'/fixture',status:'idle'}]};
      case '/api/submission': return {submission:active ? submission : null};
      case '/api/messages':
        if (active && pendingRead) await pendingRead();
        return {messages:active ? messages : [step('other','Unrelated reply.')]};
      case '/api/models': return {options:[]};
      case '/api/dictation/providers': return {providers:[]};
      default: return {};
    }
  }
  function send(body) {
    posts.push(body);
    if (uncertain) throw Error('Unconfirmed');
    submission = {thread:body.thread,request_id:body.request_id,state:'observed'};
    return {submission};
  }
  if (native) {
    await page.exposeFunction('fixture', (cmd, args) => {
      if (cmd === 'connect') return {};
      if (cmd === 'app_info') return {version:'0.4.0',protocol_version:1};
      if (cmd === 'native_stt_status' || cmd === 'native_voices') throw Error('Unavailable');
      if (cmd === 'get_json') return read(args.path);
      if (cmd === 'send_prompt') { const {requestId,...rest} = args; return send({...rest,request_id:requestId}); }
      unexpected.push(cmd); throw Error('Unexpected command');
    });
    await page.addInitScript(() => { window.__TAURI__ = {core:{invoke:window.fixture}}; });
  }
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (!url.pathname.startsWith('/api/')) {
      const file = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
      if (!/^(?:vendor\/)?[\w.-]+$/.test(file)) return route.abort();
      return route.fulfill({path:path.resolve(__dirname,'../ui',file)});
    }
    if (req.method() === 'GET') return route.fulfill({json:await read(req.url())});
    if (!native && req.method() === 'POST' && url.pathname === '/api/send') {
      try { return await route.fulfill({json:send(req.postDataJSON())}); } catch { return route.abort(); }
    }
    unexpected.push(url.pathname); return route.abort();
  });
  await page.goto(origin + '/#token=fixture');
  if (native) {
    await page.locator('#ssh-target').fill('fixture.example');
    await page.locator('#server-token').fill('1000:'+'a'.repeat(43));
    await page.locator('#connect-button').click();
  }
  const choose = async id => {
    await page.evaluate(id => selectThread(id), id);
    await page.waitForFunction(id => selected === id && !busy && statusReady.has(id), id);
  };
  const poll = async () => { await page.waitForFunction(() => !busy); await page.evaluate(() => refresh()); };
  const buttons = page.getByRole('group',{name:'Send test result'});
  const pass = buttons.getByRole('button',{name:'PASS',exact:true});
  const fail = buttons.getByRole('button',{name:'FAIL',exact:true});
  const tap = button => phone ? button.tap() : button.click();
  const settled = () => page.waitForFunction(() => !resultCheck && !sending && !busy);
  await page.waitForFunction(() => !busy && threads.length === 2);
  await choose(first);
  for (const button of [pass,fail]) {
    const rect = await button.boundingBox();
    assert(rect && rect.height >= 44 && rect.width >= 44 && rect.x >= 0 && rect.x + rect.width <= width);
  }
  await pass.evaluate(b => b.click()); assert.equal(posts.length,0,'Synthetic clicks ignored');
  for (const text of ['PASS or FAIL?', 'Do not '+prompt, '> '+prompt, '`'+prompt+'`', '```\n'+prompt+'\n```',
      '```text\n'+prompt, '<blockquote>\n\n'+prompt, '    '+prompt, 'Example:\n'+prompt, prompt+'\n\nOther text', '- '+prompt]) {
    messages = [step('one'),step('negative',text)]; await poll(); assert.equal(await buttons.count(),0,text);
  }
  for (const role of ['user','system']) {
    messages = [step('one'),{...step('different'),role}]; await poll(); assert.equal(await buttons.count(),0);
  }
  messages = [step('one'),step('two','Check the screen.\n\nReply PASS or FAIL.')]; await poll();
  assert.equal(await buttons.count(),1);
  status = 'working'; await poll(); assert(await pass.isDisabled()); status = 'idle'; await poll();
  // Change the same message on the server between the display poll and the tap.
  messages = [step('two','Changed step.\n\n'+prompt)]; await tap(pass); await settled(); assert.equal(posts.length,0);
  messages = [step('switch')]; await poll();
  function holdRead() {
    let start, release;
    const started = new Promise(resolve => { start = resolve; });
    const gate = new Promise(resolve => { release = resolve; });
    pendingRead = () => { start(); return gate; };
    return {started, release:() => { pendingRead = null; release(); }};
  }
  const switching = holdRead();
  await tap(fail); await switching.started;
  assert(await pass.isDisabled()); await choose(other);
  switching.release(); await settled(); assert.equal(posts.length,0); assert.equal(await buttons.count(),0);
  await choose(first);
  // Manual submission during the recheck supersedes the tap, even before a transcript echo.
  const manual = holdRead(); await tap(pass); await manual.started;
  await page.locator('#prompt').fill('Manual reply'); await page.locator('#send-button').click();
  await page.waitForFunction(() => !sending); manual.release(); await settled();
  assert.deepEqual(posts.map(p=>p.text),['Manual reply']); assert.equal(await buttons.count(),0);
  messages = [step('switch'),{id:'manual',role:'user',text:'Manual reply'},step('report')]; await poll();
  const draft = page.locator('#prompt'); await draft.fill('Unsent draft');
  await page.evaluate(() => {
    const file = new File(['fixture'],'test.png',{type:'image/png'});
    screenshotDrafts.set(selected,{file,url:URL.createObjectURL(file),upload_id:'untouched'}); composer();
  });
  const double = holdRead();
  if (phone) await pass.tap(); else { await pass.focus(); await page.keyboard.press('Enter'); }
  await double.started;
  for (const button of [pass,fail]) {
    assert(await button.isDisabled());
    const box = await button.boundingBox();
    await (phone ? page.touchscreen.tap(box.x+10,box.y+10) : page.mouse.click(box.x+10,box.y+10));
  }
  double.release(); await settled(); await poll(); await poll();
  assert.equal(posts.length,2); assert.equal(await buttons.count(),0);
  assert.equal(await draft.inputValue(),'Unsent draft');
  assert.equal(await page.evaluate(() => screenshotDrafts.get(selected)?.upload_id),'untouched');
  await choose(other); await choose(first); assert.equal(await buttons.count(),0);
  messages = [...messages,{id:'answer',role:'user',text:'PASS'},step('next')]; await poll();
  uncertain = true; await tap(fail); await settled(); await poll();
  assert.equal(await buttons.count(),0); assert.equal(await draft.inputValue(),'Unsent draft');
  assert.equal(await page.evaluate(() => screenshotDrafts.get(selected)?.upload_id),'untouched');
  assert.deepEqual(posts.map(p=>p.text),['Manual reply','PASS','FAIL']);
  for (const body of posts) {
    assert.deepEqual(Object.keys(body).sort(),['request_id','text','thread']);assert.equal(body.thread,first);
  }
  assert.deepEqual(errors,[]); assert.deepEqual(unexpected,[]);
  await page.close();console.log('PASS:',width,native?'native bridge':'browser','strict test steps, stale guards, draft and screenshot, literal sends and no uncertain retry');
}
(async () => {
  const browser=await chromium.launch({executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox']});
  try { for (const [width,native] of [[320,false],[390,false],[1280,false],[1280,true]]) await scenario(browser,width,native); }
  finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
