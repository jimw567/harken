'use strict';
// Historical filename: regression for removal of Harken scheduling.
// Synthetic API/native fixtures only; no live server, agent or key injection.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), http = require('node:http'), os = require('node:os');
const root = path.resolve(__dirname, '../ui'), id = 'a'.repeat(64), other = 'b'.repeat(64);
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64');
async function scenario(browser, base, native, mobile) {
  const page = await browser.newPage({viewport:mobile ? {width:390,height:844} : {width:1280,height:900}});
  const errors = [], requests = [], mutations = [], sends = [], uploads = [];
  let status = 'working', capability = true, oldQueueCapability = true, enabled = true, disconnected = false;
  let submission = null, replyState = 'accepted', hold = false, release = null, active = 0, maxActive = 0, transcript = [];
  page.on('pageerror', error => errors.push(error.message));
  function read(url) {
    const parsed = new URL(url, base), p = parsed.pathname; requests.push(p);
    assert.notEqual(p, '/api/queue', 'UI must not read retired scheduling API');
    if (disconnected) throw Error('Synthetic disconnected fixture');
    if (p === '/api/health') return {status:'ok',server_version:'0.4.0',protocol_version:1};
    // Deliberately retain old fields here to prove they cannot gate control.
    if (p === '/api/threads') return {send_enabled:enabled,...(capability === undefined ? {} : {busy_send_enabled:capability}),queue_enabled:oldQueueCapability,interrupt_enabled:false,attachments_enabled:true,allowed_skills:['/pr'],threads:[
      {id,title:'Direct fixture',project:'/fixture',server:'fixture',cli:'claude',status},
      {id:other,title:'Other fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}
    ]};
    if (p === '/api/submission') return {submission:parsed.searchParams.get('thread') === id ? submission : null};
    if (p === '/api/messages') return {messages:[{id:'baseline',role:'assistant',text:'Synthetic existing answer'},...transcript]};
    if (p === '/api/models') return {options:[{model:'fixture-model',label:'Fixture model'}]};
    if (p === '/api/dictation/providers') return {providers:[]};
    throw Error('Unexpected fixture route ' + p);
  }
  async function mutate(action, payload) {
    mutations.push(action); assert(['send','attachment'].includes(action));
    active++; maxActive = Math.max(maxActive,active);
    try {
      if (action === 'attachment') { uploads.push(payload); assert.equal(payload.thread,id); return {attachment_id:payload.upload_id}; }
      assert.equal(payload.thread,id); assert.match(payload.request_id,/^[a-f0-9-]{36}$/);
      assert.deepEqual(Object.keys(payload).sort(),payload.attachment_ids ? ['attachment_ids','request_id','text','thread'] : ['request_id','text','thread']);
      sends.push(payload);
      if (hold) await new Promise(resolve => { release = resolve; });
      submission = {thread:id,request_id:payload.request_id,state:replyState,detail:'Synthetic transport acknowledgement'};
      return {submission};
    } finally { active--; }
  }
  if (native) {
    await page.exposeFunction('fixtureInvoke',async (command,args) => {if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');
      assert.notEqual(command,'queue_action');
      if (command === 'app_info') return {version:'0.4.0',protocol_version:1};
      if (command === 'connect' || command === 'disconnect') return {};
      if (command === 'get_json') return read(args.path);
      if (command === 'send_prompt') return mutate('send',{thread:args.thread,request_id:args.requestId,text:args.text,...(args.attachmentIds ? {attachment_ids:args.attachmentIds} : {})});
      if (command === 'upload_attachment') return mutate('attachment',args.payload);
      mutations.push(command); throw Error('Unexpected IPC ' + command);
    });
    await page.addInitScript(() => { window.__TAURI__ = {core:{invoke:(command,args) => window.fixtureInvoke(command,args)}}; });
  }
  await page.route('**/api/**',async route => {
    const req = route.request(), p = new URL(req.url()).pathname;
    assert.equal(native,false); assert.notEqual(p,'/api/queue'); assert.equal(req.headers().authorization,'Bearer synthetic');
    try {
      if (req.method() === 'GET') return await route.fulfill({json:read(req.url())});
      assert.equal(req.method(),'POST'); assert(['/api/send','/api/attachments'].includes(p));
      return await route.fulfill({json:await mutate(p === '/api/send' ? 'send' : 'attachment',req.postDataJSON())});
    } catch (error) {
      if (!disconnected) throw error;
      return route.fulfill({status:503,json:{error:'Synthetic disconnect'}});
    }
  });
  await page.goto(base + '/#token=synthetic');
  async function connect() { await page.locator('#ssh-target').fill('fixture.example'); await page.locator('#server-token').fill('synthetic'); await page.locator('#connect-button').click(); }
  if (native) await connect();
  async function choose(title) {
    if (mobile && !await page.locator('aside').isVisible()) await page.locator('#sidebar-toggle').click();
    await page.locator('button.thread').filter({hasText:title}).click(); await page.waitForFunction(() => !busy && statusReady.has(selected));
  }
  async function refreshView() { await page.waitForFunction(() => !busy); await page.evaluate(() => refresh()); await page.waitForFunction(() => !busy); }
  await choose('Direct fixture');
  const input = page.locator('#prompt'), button = page.locator('#send-button');
  assert.equal(await button.getAttribute('aria-label'),'Stop agent'); assert.doesNotMatch(await button.getAttribute('title'),/pause|resume/i);
  assert.equal(await page.locator('#prompt-queue, .queued-card').count(),0);
  for (const name of ['Pause','Resume','Send next','Edit','Continue when disconnected']) assert.equal(await page.getByRole('button',{name,exact:true}).count(),0);
  // Two accepted direct sends while busy; ack is not proof the CLI queued work.
  for (const [index,state] of ['working','running'].entries()) {
    status = state; oldQueueCapability = index === 0; await refreshView();
    const text = 'Direct busy prompt ' + (index+1); await input.fill(text);
    assert.equal(await button.getAttribute('aria-label'),'Send'); await page.waitForFunction(() => !document.getElementById('send-button').disabled);
    await input.press('Enter'); await page.waitForFunction(() => !sending && submissions.get(selected)?.state === 'accepted');
    assert.equal(sends.length,index+1); assert.equal(sends.at(-1).text,text); assert.equal(await input.inputValue(),'');
    assert.equal(await button.getAttribute('aria-label'),'Stop agent');
    assert.equal((await page.locator('.sent-prompt .markdown').last().textContent()).trim(),text);
    assert.equal(await page.locator('.sent-prompt').count(),index+1);
    assert.equal(await page.locator('#outgoing-text').textContent(),'');
    assert.equal(await page.locator('#delivery-status').textContent(),''); assert.equal(await page.locator('#outgoing-message').isVisible(),false);
    assert.equal(await page.locator('.sent-prompt-status').count(),0);
  }
  assert.notEqual(sends[0].request_id,sends[1].request_id); await refreshView(); assert.equal(sends.length,2);
  assert.equal(await page.locator('#delivery-status').textContent(),'');
  // New assistant updates must not hide or pin the two local sends at bottom.
  transcript=[{id:'later-answer',role:'assistant',text:'Later assistant update',timestamp:new Date(Date.now()+1000).toISOString()}];
  await refreshView();
  assert.deepEqual(await page.locator('#messages > [data-message-id]').evaluateAll(nodes=>nodes.map(node=>node.dataset.messageId)),['baseline','sent-'+sends[0].request_id,'sent-'+sends[1].request_id,'later-answer']);
  submission={...submission,state:'discarded'};await refreshView();
  assert.equal(await page.locator('.sent-prompt').count(),2,'Expiry clears notification, not sent history');
  await choose('Other fixture');assert.equal(await page.locator('.sent-prompt').count(),0);
  await choose('Direct fixture');assert.equal(await page.locator('.sent-prompt').count(),2);
  if(!native){await page.reload();await page.waitForFunction(()=>!busy&&statusReady.has(selected));assert.equal(await page.locator('.sent-prompt').count(),2);}
  // Transcript text replaces a local echo for display only, not receipt status.
  transcript.push({id:'receipt-one',role:'user',text:sends[0].text});await refreshView();
  assert.equal(await page.locator('.sent-prompt').count(),1);
  assert.equal(await page.locator('#messages article.user .markdown').allTextContents().then(items=>items.filter(text=>text.trim()===sends[0].text).length),1);
  assert.equal(await page.evaluate(()=>submissions.get(selected).state),'discarded');
  for (const text of ['/cost','/context','/clear','/compact','/rename fixture','/pr review']) {
    await input.fill(text); await input.press('Enter'); assert.match(await page.locator('.send-rejection').last().textContent(),/Commands and personal skills require an idle session/);
    assert.equal(await input.inputValue(),text); assert.equal(sends.length,2);
  }
  assert.equal(await page.locator('.composer #model-trigger').isVisible(),true,'Model picker stays directly reachable on every client');
  await page.locator('.composer #model-trigger').click(); await page.locator('.model-choice').waitFor();
  assert.equal(await page.locator('.model-choice').isDisabled(),true,'Busy sessions cannot stage or confirm a model change');
  assert.match(await page.locator('.model-choice').getAttribute('title'),/Model changes require an idle session/);
  assert.equal(await page.locator('#picker-confirmation').isVisible(),false);
  await page.keyboard.press('Escape');
  if (mobile && await page.locator('#settings-dialog').isVisible()) await page.locator('#settings-close').click();
  await refreshView(); assert.equal(sends.length,2,'Busy picker never sends a model command');
  // Busy image+text uses upload then direct send with the same attachment ID.
  await input.fill('Inspect this busy image'); await page.locator('input[type=file][accept="image/png,image/jpeg"]').setInputFiles({name:'fixture.png',mimeType:'image/png',buffer:png});
  await input.press('Enter'); await page.waitForFunction(() => !sending && !uploadingScreenshot && !screenshotDrafts.has(selected));
  assert.equal(sends.length,3); assert.equal(uploads.length,1); assert.deepEqual(sends.at(-1).attachment_ids,[uploads[0].upload_id]);
  // A held POST serializes every thread. Edits made meanwhile remain drafts.
  hold = true; await input.fill('Held direct prompt'); await input.press('Enter'); await page.waitForFunction(() => sending);
  while (!release) await new Promise(resolve => setTimeout(resolve,10)); assert.equal(sends.length,4);
  await input.fill('Next unsent draft'); await input.press('Enter'); assert.equal(sends.length,4);
  await choose('Other fixture'); await input.fill('Other draft'); await input.press('Enter'); assert.equal(sends.length,4);
  await choose('Direct fixture'); assert.equal(await input.inputValue(),'Next unsent draft');
  release(); hold = false; await page.waitForFunction(() => !sending); assert.equal(await input.inputValue(),'Next unsent draft');
  assert.equal(await button.isEnabled(),true); assert.equal(maxActive,1); assert.equal(sends.length,4);
  for (const state of ['submitted','unknown']) {
    replyState = state; await input.fill('Synthetic ' + state); await input.press('Enter');
    await page.waitForFunction(state => !sending && submissions.get(selected)?.state === state,state);
    const count = sends.length, uuid = sends.at(-1).request_id;
    await input.fill('Keep pending draft'); await input.press('Enter'); assert.equal(await button.isDisabled(),true); assert.equal(sends.length,count);
    await refreshView(); assert.equal(sends.length,count);
    if (!native) {
      await page.reload(); await page.waitForFunction(() => !busy && statusReady.has(selected));
      assert.equal(await input.inputValue(),'Keep pending draft'); assert.equal(await button.isDisabled(),true);
      assert.equal(await page.evaluate(() => submissions.get(selected).request_id),uuid);
    }
    assert.equal(sends.length,count); submission = {...submission,state:'discarded'}; await refreshView();
    assert.equal(await button.isEnabled(),true); assert.equal(sends.length,count);
  }
  // Retired capability fields are ignored, including absent/false/string values.
  // Capture the draft before testing Enter so only explicit attempts can send.
  capability = undefined; oldQueueCapability = true; submission = null; replyState = 'accepted'; await refreshView();
  const beforeLegacy = sends.length;
  for (const legacyCapability of [undefined,false,'true']) {
    capability = legacyCapability; enabled = false; await refreshView();
    const text = 'Busy input with ignored capability ' + String(legacyCapability);
    await input.fill(text); assert.equal(await button.getAttribute('aria-label'),'Send'); assert.equal(await button.isEnabled(),true);
    await input.press('Enter'); await page.waitForFunction(() => !sending && submissions.get(selected)?.state === 'accepted');
    assert.equal(sends.at(-1).text,text);
  }
  assert.equal(sends.length,beforeLegacy+3);
  const beforeIdle = sends.length;
  for (const state of ['idle','done']) {
    status = state; await refreshView(); await input.fill('Direct ' + state); await input.press('Enter'); await page.waitForFunction(() => !sending && submissions.get(selected)?.state === 'accepted');
  }
  assert.equal(sends.length,beforeIdle+2);
  status = 'working'; await refreshView(); await input.fill('Draft preserved across disconnect'); assert.equal(await button.isEnabled(),true);
  disconnected = true; await refreshView(); assert.equal(await button.isDisabled(),true); const beforeReconnect = sends.length;
  await input.press('Enter'); assert.equal(sends.length,beforeReconnect,'Disconnected drafts must never send');
  disconnected = false; await refreshView(); assert.equal(await button.isEnabled(),true); assert.equal(await input.inputValue(),'Draft preserved across disconnect'); assert.equal(sends.length,beforeReconnect);
  submission = {...submission,state:'observed'}; await refreshView(); assert.equal(await page.locator('#outgoing-message').isVisible(),false);
  if (native) { await page.locator('#disconnect-button').click(); assert.equal(sends.length,beforeReconnect); await connect(); await choose('Direct fixture'); assert.equal(sends.length,beforeReconnect); }
  // Empty baseline plus repeated identical text consumes one transcript row
  // per local send. A display match never changes submission receipt state.
  const emptyBaseline=await page.evaluate(()=>{
    const key=scope()+':'+selected;
    const before=sentPrompts.get(key),history=visibleHistory.get(key);
    const startedAt=Date.now();
    sentPrompts.set(key,[{request_id:'repeat-one',text:'Repeated prompt',startedAt,state:'accepted',afterId:null},{request_id:'repeat-two',text:'Repeated prompt',startedAt:startedAt+1,state:'accepted',afterId:null}]);
    visibleHistory.set(key,new Map([['user-one',{id:'user-one',role:'user',text:'Repeated prompt',timestamp:new Date(startedAt+100).toISOString()}]]));
    document.getElementById('messages').replaceChildren();renderSentPrompts();
    const first=document.querySelectorAll('.sent-prompt').length;
    visibleHistory.get(key).set('user-two',{id:'user-two',role:'user',text:'Repeated prompt',timestamp:new Date(startedAt+200).toISOString()});renderSentPrompts();
    const second=document.querySelectorAll('.sent-prompt').length;
    visibleHistory.set(key,new Map());renderSentPrompts();
    const retainedAway=document.querySelectorAll('.sent-prompt').length;
    sentPrompts.set(key,before);visibleHistory.set(key,history);save('sentPrompts',selected,before);renderSentPrompts();
    return[first,second,retainedAway];
  });
  assert.deepEqual(emptyBaseline,[2,0,0],'Ambiguous repeats remain local until distinct transcript rows exist; retention must not resurrect echoes');
  assert.equal(requests.includes('/api/queue'),false); assert(mutations.every(action => ['send','attachment'].includes(action)));
  assert.equal(new Set(sends.map(send => send.request_id)).size,sends.length); assert.deepEqual(errors,[]);
  await page.close(); console.log('PASS: busy direct text/images, accepted receipts, serialized POST, pending/no replay, idle-only commands, ignored legacy capabilities/disconnect guards, no scheduling (' + (native ? 'native bridge' : mobile ? 'mobile browser' : 'browser') + ')');
}
(async () => {
  const server = http.createServer((req,res) => { const name = req.url === '/' ? 'index.html' : req.url.slice(1); if (!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name)) return res.writeHead(404).end(); res.setHeader('Content-Type',name.endsWith('.js') ? 'application/javascript' : name.endsWith('.css') ? 'text/css' : 'text/html'); res.end(fs.readFileSync(path.join(root,name))); });
  await new Promise(resolve => server.listen(0,'127.0.0.1',resolve)); const home = fs.mkdtempSync(path.join(os.tmpdir(),'harken-direct-busy-'));
  const browser = await chromium.launch({executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
  try { const base = 'http://127.0.0.1:' + server.address().port; await scenario(browser,base,false,false); await scenario(browser,base,false,true); await scenario(browser,base,true,false); }
  finally { await browser.close(); fs.rmSync(home,{recursive:true,force:true}); await new Promise(resolve => server.close(resolve)); }
})().catch(error => { console.error(error); process.exitCode=1; });
