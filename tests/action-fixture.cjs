'use strict';
// All browser and native requests terminate in this fixture. No server or agent is used.
const path = require('node:path');
const origin = 'https://fixture.invalid', first = 'a'.repeat(64), other = 'b'.repeat(64);
module.exports = async function actionFixture(browser, width, native, step, options = {}) {
  const phone = width < 600;
  const page = await browser.newPage({viewport:{width,height:820}, hasTouch:phone, isMobile:phone, ...options});
  const errors = [], posts = [], unexpected = [];
  const state = {messages:[step('one')], status:'idle', submission:null};
  page.on('pageerror', err => errors.push(err.message));
  await page.addInitScript(() => {
    // Drive polling explicitly, including navigation during the verification GET.
    const interval = window.setInterval;
    window.setInterval = (fn, ms, ...args) => fn.name === 'refresh' ? 0 : interval(fn, ms, ...args);
  });
  async function read(url) {
    const parsed = new URL(url, origin), active = parsed.searchParams.get('thread') === first;
    switch (parsed.pathname) {
      case '/api/health': return {server_version:'0.5.0',protocol_version:1};
      case '/api/project-prs': return state.readPrs ? state.readPrs() : state.prs || {};
      case '/api/threads': return {attachments_enabled:true,project_prs_enabled:Boolean(state.prs),project_pr_revisions:state.revisions,threads:[
        {id:first,title:'Test thread',cli:'claude',project:'/fixture',status:state.status,...state.thread},
        {id:other,title:'Other thread',cli:'claude',project:'/fixture',status:'idle'}]};
      case '/api/submission': return {submission:active ? state.submission : null};
      case '/api/messages':
        if (active && state.pendingRead) await state.pendingRead();
        return {messages:active ? state.messages : [step('other','Unrelated reply.')], ...(active ? state.data : {})};
      case '/api/models': return {options:[]};
      case '/api/dictation/providers': return {providers:[]};
      default: return {};
    }
  }
  function send(body) {
    posts.push(body);
    if (state.uncertain) throw Error('Unconfirmed');
    const submission = state.submission = {thread:body.thread,request_id:body.request_id,state:'observed'};
    return {submission};
  }
  if (native) {
    await page.exposeFunction('fixture', (cmd, args) => {
      if (cmd === 'connect') return {};
      if (cmd === 'app_info') return {version:'0.5.0',protocol_version:1};
      if (cmd === 'native_stt_status' || cmd === 'native_voices') throw Error('Unavailable');
      if (cmd === 'get_json') return read(args.path);
      if (cmd === 'project_prs_seen' && state.ack) return state.ack(args.payload);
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
    if (!native && req.method() === 'POST' && url.pathname === '/api/project-prs/action' && state.ack) {
      return route.fulfill({json:state.ack(req.postDataJSON())});
    }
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
  function holdRead() {
    let start, release;
    const started = new Promise(resolve => { start = resolve; });
    const gate = new Promise(resolve => { release = resolve; });
    state.pendingRead = () => { start(); return gate; };
    return {started, release:() => { state.pendingRead = null; release(); }};
  }
  return {page, state, choose, poll, holdRead, errors, posts, unexpected};
};
