'use strict';
// PLAYWRIGHT_MODULE=/scratch/.../node_modules/playwright node tests/ui-smoke.cjs
// No Harken server/model calls: serves repository UI and makes synthetic GETs only.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const root = path.resolve(__dirname, '../ui');
const output = process.env.SCREENSHOT_DIR || fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'harken-ui-smoke-'));
const fixtures = [
  {id:'one',number:1,title:'Refine session navigation',project:'/workspace/demo',server:'local',cli:'claude',model:'verified-session-model',status:'idle'},
  {id:'two',number:2,title:'Check connection handling',project:'/workspace/demo',server:'local',cli:'claude',model:null,status:'running'},
];
(async () => {
  fs.mkdirSync(output, {recursive:true});
  const server = http.createServer((req,res) => {
    const pathname = new URL(req.url, 'http://localhost').pathname;
    const relative = pathname === '/' ? 'index.html' : pathname.slice(1);
    if (!['index.html','style.css','app.js','vendor/marked.js','vendor/purify.js'].includes(relative)) {res.writeHead(404).end();return;}
    res.setHeader('Content-Type',relative.endsWith('.css') ? 'text/css' : relative.endsWith('.js') ? 'application/javascript' : 'text/html');
    res.end(fs.readFileSync(path.join(root,relative)));
  });
  await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
  let browser;
  try {
    browser = await chromium.launch({executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:output}});
    const page = await browser.newPage({viewport:{width:1440,height:1000}});
    const errors=[], requests=[];
    page.on('pageerror', e=>errors.push(e.message));
    await page.route('**/api/**', async route => {
      if (new URL(route.request().url()).pathname === '/api/health') return route.fulfill({json:{status:'ok',server_version:'0.4.0',protocol_version:1}});
      const request = route.request(); requests.push({url:request.url(),method:request.method(),auth:request.headers().authorization});
      assert.equal(request.method(),'GET'); assert.equal(request.headers().authorization,'Bearer fixture-token');
      const url = new URL(request.url());
      if (url.pathname === '/api/dictation/providers') return route.fulfill({json:{providers:[]}});
      if (url.pathname === '/api/submission') return route.fulfill({json:{submission:null}});
      if (url.pathname === '/api/models') return route.fulfill({json:{options:[]}});
      assert.ok(['/api/threads','/api/messages'].includes(url.pathname));
      const data = url.pathname === '/api/threads' ? {order_revision:'1'.repeat(32),threads:fixtures} : {model:url.searchParams.get('thread') === 'two' ? null : 'verified-session-model',notice:'Attached session. Synthetic fixture data.',bounded:false,messages:[
        {id:'fixture-user',role:'user',text:url.searchParams.get('thread') === 'two' ? 'Review connection recovery.' : 'Can we make the thread navigation easier to scan?'},
        {id:'fixture-assistant',role:'assistant',text:'## Session navigation\n\nThe sidebar groups existing threads by project. The terminal remains in control.\n\n- Search projects and thread titles\n- Inspect the attached provider and model\n- Keep connection credentials in this tab\n\n```js\nconst session = await harkenServer.readThread(id);\n```\n\n| Capability | Status |\n| --- | --- |\n| View recent messages | Available |\n| Send or change model | Available when ready |'},
      ]};
      await route.fulfill({json:data});
    });
    const base = `http://127.0.0.1:${server.address().port}`;
    await page.goto(base+'/#token=fixture-token');
    const tagline = 'Hands-free. Adapt. Relax. Kindle. Execute. Next.';
    assert.equal(await page.title(),'Harken - ' + tagline);
    for (const width of [320, 390, 1440]) {
      await page.setViewportSize({width,height:1000});
      assert.equal(await page.locator('#title').textContent(),'Select a thread');
      assert.equal(await page.locator('#messages .empty h2').textContent(),tagline);
      assert.equal(await page.locator('#messages .empty h2').isVisible(),true);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth),true,'Welcome tagline must wrap without horizontal page overflow');
      assert.equal(await page.locator('#messages .empty h2').evaluate(el=>el.scrollWidth <= el.clientWidth),true,'Welcome heading must fit at phone and desktop widths');
      assert.equal(await page.locator('article').count(),0);
    }
    await page.locator('button.thread').filter({hasText:'Refine session'}).click();
    await page.waitForSelector('article');
    assert.equal(await page.locator('article.assistant .role .read-aloud').count() > 0,true);
    await page.locator('#prompt').focus();
    await page.keyboard.press('Alt+2');
    await page.waitForFunction(()=>document.getElementById('title').textContent==='Check connection handling');
    await page.keyboard.press('Alt+1');
    await page.waitForFunction(()=>document.getElementById('title').textContent==='Refine session navigation');
    assert.equal(await page.locator('#font-family').isVisible(),false);
    await page.locator('#settings-trigger').click();
    assert.equal(await page.locator('#settings-dialog').evaluate(el=>el.matches(':modal')),true);
    await page.locator('#copy-selection').check();
    await page.keyboard.press('Escape');
    // The native dialog close event restores composer focus asynchronously.
    await page.waitForFunction(()=>!document.getElementById('settings-dialog').open&&document.activeElement===document.getElementById('prompt'));
    assert.equal(await page.locator('#prompt').evaluate(el=>el===document.activeElement),true);
    await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
    const firstMessage = page.locator('article .markdown').first();
    await firstMessage.click({clickCount:3});
    const expectedSelection = await page.evaluate(() => getSelection().toString());
    assert(expectedSelection.trim());
    const actualClipboard = await page.evaluate(() => navigator.clipboard.readText());
    assert.equal(actualClipboard,expectedSelection);
    assert.equal(await page.locator('#copy-status').textContent(),'Copied to clipboard');
    assert.equal(await page.locator('#copy-status').isVisible(),true);
    await page.waitForTimeout(3100);
    assert.equal(await page.locator('#copy-status').isVisible(),false);
    assert.equal(await page.locator('.project-initials').first().textContent(),'DE');
    assert.equal(await page.locator('.thread-state').first().textContent(),'idle');
    const resize = page.getByRole('separator', {name:'Resize project sidebar'});
    await resize.focus(); await page.keyboard.press('ArrowRight');
    assert.equal(await resize.getAttribute('aria-valuenow'),'270');
    await page.reload(); await page.waitForSelector('article');
    assert.equal(await resize.getAttribute('aria-valuenow'),'270');
    await resize.dblclick();
    assert.equal(await resize.getAttribute('aria-valuenow'),'260');
    assert.equal(await page.locator('#desktop-connect').isVisible(),false);
    await page.locator('#search').fill('connection'); assert.equal(await page.locator('.thread').count(),1);
    await page.locator('#search').fill('');
    await page.locator('#cli-filter').selectOption('codex'); assert.match(await page.locator('#filter-status').textContent(),/No live Codex sessions/);
    assert.equal(await page.locator('.thread').count(),0); await page.locator('#cli-filter').selectOption('all');
    await page.screenshot({path:path.join(output,'t3-conversation.png')});
    await page.keyboard.press('Control+Shift+m');
    assert.equal(await page.locator('#model-search').evaluate(el=>el===document.activeElement),true);
    await page.keyboard.press('Control+Shift+ArrowDown');
    assert.equal(await page.locator('[data-provider="codex"]').getAttribute('aria-pressed'),'true');
    await page.keyboard.press('Control+Shift+ArrowUp');
    assert.equal(await page.locator('#picker-status').textContent(),'Configured CLI model choices. Select a model, then confirm with Change model while the session is idle.');
    assert.match(await page.locator('#model-results').textContent(),/verified-session-model/);
    await page.locator('#model-search').fill('codex'); assert.match(await page.locator('#model-results').textContent(),/Model changes are unavailable/);
    await page.locator('#model-search').fill('not-a-real-model'); assert.match(await page.locator('#model-results').textContent(),/No matching/);
    await page.locator('#model-search').fill(''); await page.locator('[data-provider="claude"]').click();
    await page.waitForTimeout(3300);
    assert.equal(await page.locator('[data-provider="claude"]').evaluate(el=>el===document.activeElement),true);
    await page.screenshot({path:path.join(output,'t3-picker.png')});
    await page.keyboard.press('Escape'); assert.equal(await page.locator('#model-popup').isVisible(),false);
    assert.equal(await page.locator('#model-trigger').evaluate(el=>el===document.activeElement),true);
    await page.locator('#model-trigger').click(); await page.locator('#title').click(); assert.equal(await page.locator('#model-popup').isVisible(),false);
    await page.locator('button.thread').filter({hasText:'Check connection'}).click();
    await page.waitForFunction(()=>document.querySelector('#messages').textContent.includes('Review connection recovery.'));
    await page.locator('#model-trigger').click(); assert.match(await page.locator('#model-results').textContent(),/Unknown \/ not exposed/);
    await page.keyboard.press('Escape');
    await page.waitForFunction(()=>!busy&&statusReady.has(selected));
    assert.equal(await page.locator('#send-button').getAttribute('aria-label'),'Stop agent');
    assert.equal(await page.locator('#send-button').isEnabled(),true); assert.equal(await page.locator('#prompt').isDisabled(),false);
    await page.locator('#prompt').fill('Local draft while session is busy');
    assert.equal(await page.locator('#send-button').getAttribute('aria-label'),'Send');
    assert.equal(await page.locator('#send-button').isEnabled(),true);
    await page.locator('#settings-trigger').click();
    await page.locator('#settings-tab-appearance').click();
    await page.locator('#font-family').selectOption('mono');
    await page.locator('#font-size').fill('18'); await page.locator('#font-size').dispatchEvent('change');
    assert.equal(await page.locator('.markdown').first().evaluate(el=>getComputedStyle(el).fontSize),'18px');
    await page.locator('#conversation-width').selectOption('full'); await page.reload(); await page.waitForSelector('article');
    assert.equal(await page.locator('#font-family').inputValue(),'mono');
    assert.equal(await page.locator('#font-size').inputValue(),'18');
    await page.locator('#settings-trigger').click();
    await page.locator('#settings-tab-appearance').click();
    await page.locator('#font-reset').click();
    assert.equal(await page.locator('#font-size').inputValue(),'13');
    assert.equal(await page.locator('#conversation-width').inputValue(),'full');
    assert.equal(await page.locator('#title').textContent(),'Check connection handling');
    assert.ok(!page.url().includes('token')); assert.deepEqual(errors,[]);
    await page.locator('#settings-close').click();
    await page.setViewportSize({width:480,height:850}); await page.locator('.composer #model-trigger').click();
    assert.equal(await page.locator('#settings-dialog').isVisible(),false);
    assert.ok(await page.locator('#model-popup').evaluate(el=>el.getBoundingClientRect().right<=innerWidth));
    await page.screenshot({path:path.join(output,'t3-mobile-picker.png')});
    await page.keyboard.press('Escape');
    if (await page.locator('#settings-dialog').isVisible()) await page.locator('#settings-close').click();
    await page.setViewportSize({width:390,height:844});
    const noOverflow = async () => assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth),true);
    await noOverflow();
    for (const width of [390, 1440, 320]) {
      await page.setViewportSize({width,height:844});
      await page.locator('#prompt').fill('');
      const input = page.locator('#prompt');
      assert((await input.boundingBox()).height <= 50);
      if (width === 390) assert((await input.boundingBox()).width >= 150);
      assert.equal(await input.getAttribute('placeholder'), '');
      for (const id of ['model-trigger','dict-record','handsfree','send-button']) {
        const control = page.locator('#' + id);
        assert.equal(await control.locator('svg').count(),1);
        assert(await control.getAttribute('aria-label'));
        assert(await control.getAttribute('title'));
        assert.equal(await control.isVisible(),true,id+' stays visible in the composer');
        assert((await control.boundingBox()).height >= 40);
      }
      assert.equal(await page.locator('#speech-stop').isVisible(),false);
      await input.fill('First line\nSecond line\nThird line');
      assert((await input.boundingBox()).height > 50);
      await input.fill(Array(12).fill('A draft line').join('\n'));
      assert((await input.boundingBox()).height <= 260);
      assert((await input.boundingBox()).height > 112);
      assert.equal(await page.locator('.composer').evaluate(el=>el.classList.contains('expanded')),true);
      await input.fill('');
      assert((await input.boundingBox()).height <= 50);
      await noOverflow();
    }
    await page.setViewportSize({width:390,height:844});
    await page.locator('#settings-trigger').click();
    await page.locator('#settings-tab-voice').click();
    assert.equal(await page.locator('#dict-provider').isVisible(),true);
    assert.equal(await page.locator('#settings-dialog').evaluate(el=>{
      const box=el.getBoundingClientRect();
      return el.scrollWidth<=el.clientWidth && Math.abs(box.left)<=1 && Math.abs(box.top)<=1 && Math.abs(box.width-innerWidth)<=1 && Math.abs(box.height-innerHeight)<=1;
    }),true,'Phone Settings must fill the viewport without horizontal overflow');
    await page.locator('#settings-close').focus();
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Shift+Tab');
    assert.equal(await page.evaluate(()=>document.querySelector('#settings-dialog').contains(document.activeElement)),true);
    await page.screenshot({path:path.join(output,'mobile-settings-390.png')});
    await page.keyboard.press('Escape');
    await page.waitForFunction(()=>!document.getElementById('settings-dialog').open&&document.activeElement===document.getElementById('settings-trigger'));
    assert.equal(await page.locator('#prompt').evaluate(el=>el===document.activeElement),false);
    // Fullscreen phone Settings has no backdrop; test outside dismissal on desktop.
    await page.setViewportSize({width:1440,height:1000});
    await page.locator('#settings-trigger').click();
    await page.mouse.click(2,2);
    // The dialog becomes hidden before its close handler restores focus.
    await page.waitForFunction(()=>!document.getElementById('settings-dialog').open&&document.activeElement===document.getElementById('prompt'));
    await page.setViewportSize({width:390,height:844});
    assert.equal(await page.locator('.top').evaluate(el=>getComputedStyle(el).flexWrap),'nowrap');
    assert.equal(await page.locator('#sidebar-resize').isVisible(),false);
    await page.locator('#sidebar-toggle').click();
    assert.equal(await page.locator('#sidebar-toggle').getAttribute('aria-expanded'),'true');
    await page.screenshot({path:path.join(output,'mobile-sidebar-390.png')});
    await page.locator('button.thread').filter({hasText:'Refine session'}).click();
    assert.equal(await page.locator('#sidebar-toggle').getAttribute('aria-expanded'),'false');
    await page.waitForFunction(()=>document.querySelector('#title').textContent==='Refine session navigation');
    await noOverflow();
    await page.screenshot({path:path.join(output,'mobile-conversation-390.png')});
    await page.locator('#sidebar-toggle').click(); await page.locator('#sidebar-close').click();
    assert.equal(await page.locator('#sidebar-toggle').evaluate(el=>el===document.activeElement),true);
    await page.reload(); await page.waitForSelector('article'); await noOverflow();
    assert.ok(!page.url().includes('token')); assert.deepEqual(errors,[]);
    // Separate desktop context: no browser token, only mocked Tauri read commands.
    const desktopPage = await browser.newPage({viewport:{width:1440,height:1000}});
    await desktopPage.addInitScript(({fixtures})=>{
      window.desktopCalls=[];
      window.__TAURI__={core:{invoke:async(command,args)=>{
        if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');
        window.desktopCalls.push({command,args});
        if(command==='app_info') return {version:'0.4.0',protocol_version:1};
        if(command==='get_json' && args.path==='/api/health') return {server_version:'0.4.0',protocol_version:1};
        if(command==='get_json') return args.path==='/api/threads' ? {order_revision:'1'.repeat(32),threads:fixtures} : args.path.startsWith('/api/submission?') ? {submission:null} : {notice:'Synthetic desktop fixture',messages:[{role:'assistant',text:'Desktop connection verified.'}]};
        if(!['connect','disconnect'].includes(command)) throw Error('Unexpected command');
      }}};
    },{fixtures});
    await desktopPage.goto(base);
    assert.equal(await desktopPage.title(),'Harken - ' + tagline);
    assert.equal(await desktopPage.locator('#messages .empty h2').textContent(),tagline);
    assert.equal(await desktopPage.locator('#messages .empty h2').isVisible(),true);
    assert.equal(await desktopPage.locator('article').count(),0);
    assert.equal(await desktopPage.locator('#desktop-connect').isVisible(),true);
    await desktopPage.locator('#ssh-target').fill('fixture-host'); await desktopPage.locator('#server-token').fill('fixture-secret');
    await desktopPage.locator('#connect-button').click(); await desktopPage.locator('button.thread').filter({hasText:'Refine session'}).click(); await desktopPage.waitForSelector('article');
    assert.equal(await desktopPage.locator('#server-token').inputValue(),'');
    await desktopPage.screenshot({path:path.join(output,'t3-desktop.png')});
    await desktopPage.locator('#disconnect-button').click(); assert.equal(await desktopPage.locator('article').count(),0);
    const calls=await desktopPage.evaluate(()=>window.desktopCalls); assert.ok(calls.every(call=>['app_info','connect','disconnect','get_json'].includes(call.command)));
    await desktopPage.reload();
    assert.equal(await desktopPage.locator('#ssh-target').inputValue(),'fixture-host');
    assert.equal(await desktopPage.locator('#server-token').inputValue(),'');
    assert.equal((await desktopPage.evaluate(()=>window.desktopCalls)).some(call=>call.command==='connect'),false);
    console.log('PASS: picker search/lock/unknown/Escape/outside/focus polling, filters, thread switch, no send, width/auth refresh, mobile, desktop connect/disconnect. Synthetic GET requests:',requests.length);
  } finally {if(browser) await browser.close(); await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;});
