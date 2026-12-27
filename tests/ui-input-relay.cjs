'use strict';
// No real credentials, model requests, or running Harken server.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict'), fs = require('node:fs'), os = require('node:os');
const path = require('node:path'), http = require('node:http');
const root = path.resolve(__dirname, '../ui'), first = 'a'.repeat(64), other = 'b'.repeat(64);
async function scenario(browser, base, width, native) {
  const context = await browser.newContext({viewport:{width,height:width < 500 ? 640 : 900}, isMobile:width < 500, hasTouch:width < 500});
  const page = await context.newPage(), errors = [], posts = [];
  page.setDefaultTimeout(5000);
  page.on('pageerror', error => errors.push(error.message));
  let pending, count = 0, hold, failed = false;
  function request(prompt, remaining_ms = 90000) {
    pending = {thread:first, request_id:`10000000-0000-4000-8000-${String(++count).padStart(12,'0')}`, prompt, remaining_ms};
    return pending.request_id;
  }
  const model = {kind:'model',previous:'previous',target:'next',requested:'alias',source:'command',tokens:2500,ttl:'5m',cost:0.24,pricing:'configured'};
  const options = [{label:'Red',description:'<img src=x onerror="throw Error()">'}, {label:'Blue',description:'Second'}];
  const questions = {kind:'questions',questions:[{header:'Colors',question:'Choose',multiSelect:true,options},{header:'One',question:'Which one?',options}]};
  async function read(endpoint) {
    const url = new URL(endpoint,base);
    switch (url.pathname) {
      case '/api/health': return {server_version:'0.4.0',protocol_version:1};
      case '/api/threads': return {threads:[first,other].map(id=>({id, title:id===first?'First':'Other', project:'/work', server:'example', pane:id===first?'p1':'p2', cli:'claude', status:'idle', pending_input:id===first?pending?.request_id:undefined}))};
      case '/api/input': {
        assert.equal(url.searchParams.get('thread'),first);
        const input = pending;
        if (hold) await hold;
        return {input};
      }
      case '/api/messages': return {messages:[{id:'item',role:'assistant',text:'Switch model'}],model:'previous'};
      case '/api/submission': return {submission:null};
      case '/api/dictation/providers': return {providers:[]};
      default: return {};
    }
  }
  async function write(payload) {
    posts.push(payload);
    assert.equal(payload.thread,first);assert.equal(payload.request_id,pending.request_id);
    if (failed) return {};
    pending = null;
    return {thread:first,request_id:payload.request_id,state:'forwarded'};
  }
  await page.addInitScript(()=>{const original=setInterval;window.setInterval=(fn,...args)=>fn.name==='refresh'?0:original(fn,...args);});
  if (native) {
    await page.exposeFunction('fixtureInvoke',async(command,args)=>{
      if(command==='app_info')return{version:'0.4.0',protocol_version:1};
      if(command==='connect'||command==='disconnect')return{};
      if(command==='get_json')return read(args.path);
      if(command==='answer_input')return write(args.payload);
      if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');
      throw Error('Unexpected native operation '+command);
    });
    await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});
  }
  await page.route('**/api/**',async route=>{
    const r = route.request();
    if(r.method()==='GET')return route.fulfill({json:await read(r.url())});
    assert.equal(new URL(r.url()).pathname,'/api/input');
    return route.fulfill({json:await write(r.postDataJSON())});
  });
  async function refreshList() { await page.waitForFunction(()=>!busy); await page.evaluate(()=>refresh()); await page.waitForFunction(()=>!busy); }
  async function select(id) { await page.evaluate(id=>selectThread(id),id); await page.waitForFunction(()=>!busy && statusReady.has(selected)); }
  const panel = page.locator('#cli-input'), button = name => panel.getByRole('button',{name,exact:true});
  try {
    await page.goto(base+'/#token=fixture');
    if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
    await page.waitForFunction(()=>threads.length===2 && !busy);
    await select(first);
    const draft = page.locator('#prompt');await draft.fill('keep this draft');
    const key = request(model);await refreshList();await button('Switch model').waitFor();
    assert.match(await panel.textContent(),/previous to next/);
    assert.match(await panel.textContent(),/\$0.24/);
    assert.match(await page.locator('.thread.active .thread-state').textContent(),/Waiting for input/);
    assert(await page.locator('#send-button').isDisabled());assert(await page.locator('#handsfree').isDisabled());
    assert.equal(await page.evaluate(()=>voiceCaptureBlock().includes('Waiting for input')),true);
    assert.equal(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
    await button('Switch model').evaluate(el=>el.click());assert.equal(posts.length,0);
    await select(other);assert(await panel.isHidden());await draft.fill('separate');assert(await page.locator('#send-button').isEnabled());
    await select(first);await button('Switch model').waitFor();assert.equal(await draft.inputValue(),'keep this draft');
    await button('Switch model').click();await page.waitForFunction(()=>!busy && !currentInput);
    assert.deepEqual(posts,[{thread:first,request_id:key,action:'switch'}]);
    assert.equal(await draft.inputValue(),'keep this draft');
    const q = request(questions);await refreshList();await button('Send answers').waitFor();
    assert.equal(await panel.locator('img').count(),0);assert.match(await panel.textContent(),/<img/);
    const choices = panel.locator('input');await choices.nth(0).check();await choices.nth(1).check();
    assert(await button('Send answers').isDisabled());await refreshList();assert(await choices.first().isChecked());
    await choices.nth(3).check();await button('Send answers').click();await page.waitForFunction(()=>!busy && !currentInput);
    assert.deepEqual(posts[1],{thread:first,request_id:q,action:'answer',choices:[[0,1],[1]]});
    request({kind:'permission',tool:'Bash',cwd:'/work',arguments:{command:'test -f <example>'}});await refreshList();
    await button('Allow once').waitFor();assert.equal(await panel.locator('code').textContent(),'test -f <example>');
    await button('Decline').click();await page.waitForFunction(()=>!busy && !currentInput);assert.equal(posts[2].action,'deny');
    let release;hold = new Promise(resolve=>release=resolve);request(model);await refreshList();await select(other);release();hold = null;
    await refreshList();assert(await panel.isHidden());assert.equal(await draft.inputValue(),'separate');
    hold = new Promise(resolve=>release=resolve);request(model,600);await select(first);
    await page.waitForTimeout(700);release();hold = null;
    await button('Cancel switch').waitFor();
    await page.waitForFunction(()=>currentInput?.expired);
    assert.equal(await panel.locator('button').count(),0);assert.equal(posts.length,3);
    request(model);failed=true;await refreshList();await button('Use terminal').click();
    await page.waitForFunction(()=>document.querySelector('#cli-input').textContent.includes('unconfirmed'));
    await refreshList();assert.equal(posts.length,4);assert.equal(posts[3].action,'terminal');assert.equal(await panel.locator('button').count(),0);
    assert.deepEqual(errors,[]);console.log('PASS input relay: '+width+(native?' mock native':' browser'));
  } finally { await context.close(); }
}
(async()=>{
  const server=http.createServer((req,res)=>{
    const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';
    if(!['index.html','app.js','code-viewer.js','style.css','vendor/marked.js','vendor/purify.js','vendor/highlight.min.js'].includes(name))return res.writeHead(404).end();
    res.setHeader('Content-Type',name.endsWith('.js')?'text/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'input-ui-'));let browser;
  try {
    browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
    for(const [width,native] of [[320,false],[390,false],[1280,false],[1280,true]])await scenario(browser,'http://127.0.0.1:'+server.address().port,width,native);
  } finally {if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
