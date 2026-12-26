'use strict';
// Synthetic snapshots and native bridge only. No live sessions or remote services.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os'), http = require('node:http');
const root = path.resolve(__dirname, '../ui');
const first = 'a'.repeat(64), second = 'b'.repeat(64);
const repository = 'forge.example/team/project';
const safeUrl = 'https://' + repository + '/pull/42';
const issueUrl = 'https://issues.example/browse/TASK-42';
const title = '<img src=x onerror="window.prInjected=true"> **literal title**';
const threads = [first, second].map((id, index) => ({id, number:index+1, title:'Fixture ' + (index + 1), cli:'claude', project:'/fixture-' + index, server:'fixture', status:'idle'}));
function snapshot(overrides = {}) {
  return {repository, items:[{number:42, url:safeUrl, title, author:'fixture-author', base:'main', state:'OPEN', viewer_is_author:false, review:'Approved', my_review:'REQUESTED', ci:'Passing', created:'12-01', updated:'12-18', p0:true}], updated_at:'2026-12-18T01:02:03Z', stale:false, status:'ok', truncated:false, ...overrides};
}

async function scenario(browser, base, {native = false, width = 1280, timezoneId = 'America/Denver'}) {
  const context = await browser.newContext({viewport:{width, height:900}, locale:'en-US', timezoneId});
  const page = await context.newPage(), errors = [], violations = [], opened = [], requests = [];
  // Drive refreshCore explicitly. Automatic thread polling races the exact
  // no-network assertions on disclosures in this longer interaction suite.
  await page.addInitScript(()=>{const original=setInterval;window.setInterval=(fn,...args)=>fn.name==='refresh'?0:original(fn,...args);});
  let projectSpecific=false,custom=620;
  let enabled = true, response = snapshot(), failSnapshot = false, failThreads = false, held = null, release = null;
  page.on('pageerror', error => errors.push(error.message));
  async function read(endpoint) {
    requests.push(endpoint);
    if (endpoint === '/api/health') return {status:'ok', server_version:'0.4.0', protocol_version:1};
    if (endpoint === '/api/threads') {
      if (failThreads) throw Error('Synthetic disconnect');
      return { order_revision:'1'.repeat(32), threads, ...(enabled ? {project_prs_enabled:true} : {})};
    }
    if (endpoint.startsWith('/api/project-prs?')) {
      const id = new URL('http://fixture' + endpoint).searchParams.get('thread');
      assert([first, second].includes(id));
      if (held) { const value = held; held = null; return new Promise(resolve => { release = () => resolve(value); }); }
      if (failSnapshot) throw Error('Synthetic unavailable');
      if(projectSpecific&&id===second)return snapshot({repository:'forge.example/team/other',items:[{...snapshot().items[0],url:'https://forge.example/team/other/pull/42',title:'Other project tracked PR'}]});
      return response;
    }
    if (endpoint.startsWith('/api/reconciliation?')) return {evidence:{text:'Synthetic receipt',candidates:[{uuid:'fixture-receipt',text:'Unchanged original evidence',timestamp:'2026-12-24T01:01:00Z'}]}};
    if (endpoint.startsWith('/api/submission?')) return {submission:null};
    if (endpoint === '/api/dictation/providers') return {providers:[]};
    if (endpoint.startsWith('/api/models?')) return {options:[]};
    if (endpoint.startsWith('/api/messages?')) return {messages:[{id:'fixture-message', role:'assistant', text:'Core conversation remains available.'}]};
    violations.push(endpoint); throw Error('Unexpected route');
  }
  if (native) {
    await page.exposeFunction('fixtureInvoke', async (command, args) => {
      if (command === 'native_stt_status' || command === 'native_voices') throw Error('Native dictation and voices are outside this fixture');
      if (command === 'app_info') return {version:'0.4.0', protocol_version:1};
      if (command === 'connect' || command === 'disconnect') return {};
      if (command === 'open_external') { opened.push(args.url); return; }
      if (command === 'get_json') return read(args.path);
      violations.push(command); throw Error('No native writes allowed');
    });
    await page.addInitScript(() => { window.__TAURI__ = {core:{invoke:(command, args) => window.fixtureInvoke(command, args)}}; });
  }
  // All resources are intercepted. The only listener serves this checkout's UI.
  await context.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url());
    if (request.method() !== 'GET') { violations.push(request.method() + ' ' + url.pathname); return route.abort(); }
    if (url.origin !== base) {
      if ([safeUrl, issueUrl].includes(url.href)) return route.fulfill({contentType:'text/html', body:'<!doctype html><title>Synthetic PR</title>'});
      violations.push(url.href); return route.abort();
    }
    if (!url.pathname.startsWith('/api/')) return route.continue();
    assert.equal(request.headers().authorization, 'Bearer synthetic');
    try { return await route.fulfill({json:await read(url.pathname + url.search)}); }
    catch { return route.fulfill({status:503, json:{error:'Synthetic unavailable'}}); }
  });
  async function connect(target = 'fixture.example') {
    if(await page.locator('#settings-dialog').isVisible())await page.locator('#settings-close').click();
    await page.locator('#ssh-target').fill(target); await page.locator('#server-token').fill('synthetic');
    await page.locator('#connect-button').click();
    await page.waitForFunction(() => document.getElementById('connection').dataset.state === 'connected');
  }
  async function choose(id) {
    await page.waitForFunction(id => threads.some(thread => thread.id === id), id);
    await page.evaluate(id => selectThread(id), id);
    await page.waitForFunction(id => selected === id && document.getElementById('title').textContent === 'Fixture ' + (id[0] === 'a' ? '1' : '2'), id);
    await page.waitForFunction(() => !document.getElementById('send-button').disabled || statusReady.has(selected));
  }
  async function refreshCore() {
    await page.waitForFunction(() => !busy); await page.evaluate(() => refresh());
  }
  async function open() {
    assert.equal(await page.evaluate(() => projectPrsIsOpen()), false, 'Open through the header from a closed data view');
    await page.locator('#project-prs-toggle').click();
    await page.waitForFunction(() => projectPrsIsOpen() && !document.getElementById('project-prs-refresh').disabled);
    assert.equal(await page.locator('#settings-dialog').isVisible(), false, 'Project data opens directly, without Settings');
    await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').evaluate(node=>Promise.all(node.getAnimations().map(animation=>animation.finished)));
  }
  async function refreshSnapshot() {
    await page.locator('#project-prs-refresh').click();
    await page.waitForFunction(() => !document.getElementById('project-prs-refresh').disabled);
  }
  async function close() {
    await page.locator('#project-prs-close').click();
    assert.equal(await page.locator('#settings-dialog').isVisible(), false, 'Closing project data does not reveal Settings');
    assert.equal(await page.locator('#project-prs-toggle').getAttribute('aria-expanded'), 'false');
  }
  async function draftUnchanged(text) { assert.equal(await page.locator('#prompt').inputValue(), text); }
  async function tableColumns(item = response.items[0]) {
    const headers = page.locator('#project-prs-table thead th');
    assert.deepEqual(await headers.allTextContents(), ['PR', 'Title', 'Author', 'Base', 'State', 'Review', 'My Review', 'CI', 'Created', 'Updated']);
    assert.equal(await page.locator('#project-prs-table').isVisible(), true);
    assert.equal(await page.locator('#project-prs-items').evaluate(node => node.tagName), 'TBODY');
    const row = page.locator('#project-prs-items tr.project-pr-data-row').first(), cells = row.locator('td');
    assert.equal(await cells.count(), 10, 'Data row aligns with all ten headers');
    assert.deepEqual((await cells.allTextContents()).slice(0, 10), ['#' + item.number + (item.p0 ? 'P0' : ''), item.title, item.author, item.base, item.state, item.review, item.my_review || '-', item.ci, item.created || '-', item.updated || '-']);
    const actions = page.locator('#project-prs-items .project-pr-action-row').first().locator('td'), buttons = actions.locator('button[data-pr-action]');
    assert.equal(await actions.getAttribute('colspan'), '10', 'Action row spans every data column');
    assert.deepEqual(await buttons.allTextContents(), ['Review', 'Re-review', 'Post comments', 'Approve', 'Merge']);
    assert.deepEqual(await buttons.evaluateAll(nodes => nodes.map(node => node.dataset.prAction)), ['review', 'rereview', 'post', 'approve', 'merge']);
    assert.equal(await actions.locator('details,summary,.project-pr-expand').count(), 0, 'All actions are direct buttons');
    assert.equal(await cells.nth(0).locator('a').textContent(), '#' + item.number, 'Only the PR key is linked');
    assert.equal(await cells.nth(1).getAttribute('class'), 'project-pr-title');
    assert.equal(await cells.nth(1).locator('a').count(), 0);
    assert.equal(await page.locator('.project-pr-detail').count(), 0);
  }
  async function actionAvailability(disabled, message) {
    const rows = await page.locator('#project-prs-items tr.project-pr-data-row').count();
    const buttons = page.locator('#project-prs-items button[data-pr-action]');
    assert.equal(await buttons.count(), rows * 5, 'Other-authored PRs have four reviewer actions and Merge');
    assert.deepEqual(await buttons.evaluateAll(nodes => nodes.map(node => node.disabled)), Array.from({length:rows},()=>[disabled,disabled,disabled,disabled,true]).flat(), message);
  }
  async function actionPresentation() {
    const actions = page.locator('#project-prs-items .project-pr-action-row').first().locator('td');
    const buttons = actions.locator('button[data-pr-action]');
    const row = page.locator('#project-prs-items tr.project-pr-data-row').first(), cells = row.locator('td');
    assert.equal(await actions.locator('details,summary,.project-pr-expand').count(), 0, 'No Details toggle or Actions disclosure');
    for (const cell of await cells.all()) assert.equal(await cell.isVisible(), true, 'All ten data fields are visible');
    assert.equal(await actions.evaluate(cell=>{const action=cell.getBoundingClientRect(),data=cell.parentElement.previousElementSibling.getBoundingClientRect();return action.top>=data.bottom-1;}),true,'Actions occupy their own row below the PR data');
    assert.deepEqual(await page.locator('#project-prs-items').evaluate(node=>[...node.children].map(row=>row.className)),Array.from({length:await page.locator('#project-prs-items .project-pr-data-row').count()},()=>['project-pr-data-row','project-pr-action-row']).flat(),'Every PR keeps its own paired data/action rows');
    assert.equal(await actions.locator(':scope > .project-pr-action-buttons button').count(), 5);
    for (const button of await buttons.all()) {
      assert.equal(await button.isVisible(), true);
      assert.equal(await button.evaluate(node=>node.scrollWidth<=node.clientWidth+1&&node.scrollHeight<=node.clientHeight+1),true,'Full action label is not clipped');
      if (width <= 650) assert((await button.boundingBox()).height >= 44, 'Phone actions retain touch-sized targets');
    }
    if (width <= 650) {
      for (const index of [2,3,4,5,6,7,8,9]) assert(await cells.nth(index).getAttribute('data-label'), 'Phone metadata has a visible field label');
      await noOverflow();
    }
    assert.equal(await actions.evaluate(cell => { const parent = cell.getBoundingClientRect(); return [...cell.querySelectorAll('.project-pr-action-buttons button')].every(button => { const rect = button.getBoundingClientRect(); return rect.left >= parent.left && rect.right <= parent.right; }); }), true, 'All applicable full-name buttons fit the action area');
    await page.locator('#project-prs-table-scroll').evaluate(node => { node.scrollLeft = 0; });
  }
  async function noOverflow() {
    const geometry = await page.evaluate(() => {
      const box = document.getElementById(projectPrsSideOpen?'project-prs-panel':'project-prs-dialog').getBoundingClientRect();
      const rows = [...document.querySelectorAll('#project-prs-items tr.project-pr-data-row')];
      const summary = document.getElementById('project-prs-summary'), wrapper = document.getElementById('project-prs-table-scroll');
      const headers = [...document.querySelectorAll('#project-prs-table th')];
      return {overflow:document.documentElement.scrollWidth > innerWidth, left:box.left, right:box.right, top:box.top, bottom:box.bottom, width:innerWidth, height:innerHeight, summaryHeight:summary.getBoundingClientRect().height, lineHeight:parseFloat(getComputedStyle(summary).lineHeight), rowHeights:rows.map(row => row.getBoundingClientRect().height), rowCounts:rows.map(row => row.cells.length), headers:headers.length, aligned:rows.every(row => [...row.cells].every((cell, index) => Math.abs(cell.getBoundingClientRect().left - headers[index].getBoundingClientRect().left) < 1)), singleLine:[...document.querySelectorAll('#project-prs-table th, #project-prs-table td')].every(cell => getComputedStyle(cell).whiteSpace === 'nowrap'), wrapperWidth:wrapper.clientWidth, tableWidth:wrapper.scrollWidth, overflowX:getComputedStyle(wrapper).overflowX, minWidth:parseFloat(getComputedStyle(document.getElementById('project-prs-table')).minWidth), headerHidden:getComputedStyle(document.querySelector('#project-prs-table thead')).display === 'none', cardRows:rows.every(row => getComputedStyle(row).display === 'grid'), titles:[...document.querySelectorAll('.project-pr-title')].map(cell => ({whiteSpace:getComputedStyle(cell).whiteSpace, height:cell.getBoundingClientRect().height, lineHeight:parseFloat(getComputedStyle(cell).lineHeight), fits:cell.scrollWidth <= cell.clientWidth + 1, text:cell.textContent})), cardsFit:rows.every(row => {const rect=row.getBoundingClientRect(), wrap=wrapper.getBoundingClientRect();return rect.left >= wrap.left - 1 && rect.right <= wrap.right + 1;})};
    });
    assert.equal(geometry.overflow, false); assert(geometry.left >= 0 && geometry.right <= geometry.width + 0.5);
    if (width > 650) assert(geometry.summaryHeight <= geometry.lineHeight + 1, 'Desktop summary remains one line');
    assert(geometry.rowCounts.every(count => count === geometry.headers), 'Data rows retain the ten-column table DOM');
    if (width <= 650) {
      assert(Math.abs(geometry.left) < 1 && Math.abs(geometry.right - geometry.width) < 1 && Math.abs(geometry.top) < 1 && Math.abs(geometry.bottom - geometry.height) < 1, 'Phone project data fills the viewport');
      assert.equal(geometry.headerHidden, true, 'Phone cards hide the table header');
      assert.equal(geometry.cardRows, true, 'Phone PR rows use a card grid');
      assert.equal(geometry.cardsFit, true, 'Each PR card fits inside its wrapper');
      assert(geometry.tableWidth <= geometry.wrapperWidth + 1, 'Phone cards have no horizontal table overflow');
      for (const cardTitle of geometry.titles) {
        assert.notEqual(cardTitle.whiteSpace, 'nowrap', 'Card titles can wrap');
        assert.equal(cardTitle.fits, true, 'Card titles do not overflow horizontally');
        if (cardTitle.text.length >= 500) assert(cardTitle.height > cardTitle.lineHeight * 2, 'Long phone titles visibly wrap across multiple lines');
      }
      return;
    }
    assert.equal(geometry.aligned, true, 'Headers and cells share column positions');
    assert.equal(geometry.singleLine, false, 'Desktop columns wrap to fit the available width');
    assert.equal(geometry.minWidth, 0, 'Desktop table has no fixed minimum width');
    assert(geometry.tableWidth <= geometry.wrapperWidth + 1,'All ten columns fit without horizontal scrolling');
    assert.equal(await page.locator('#project-prs-items [data-pr-action]').evaluateAll(nodes=>{const box=document.getElementById('project-prs-table-scroll').getBoundingClientRect();return nodes.every(node=>{const rect=node.getBoundingClientRect();return rect.left>=box.left-1&&rect.right<=box.right+1;});}),true,'Action buttons fit beneath the data');
  }
  async function panelWidth() { return page.locator('#project-prs-panel').evaluate(node => node.getBoundingClientRect().width); }
  async function widthLimit() {
    return page.evaluate(() => Math.max(320, Math.min(1600, innerWidth - document.querySelector('body > aside').getBoundingClientRect().width - 325)));
  }
  async function expectWidth(expected) {
    await page.waitForFunction(expected => Math.abs(document.getElementById('project-prs-panel').getBoundingClientRect().width - expected) < 1, expected);
    assert.equal(Number(await page.locator('#project-prs-resize').getAttribute('aria-valuenow')), Math.round(expected));
  }
  async function equalWidth() { return page.evaluate(()=>Math.round(Math.max(320,Math.min(innerWidth-document.querySelector('body > aside').getBoundingClientRect().width-325,(innerWidth-document.querySelector('body > aside').getBoundingClientRect().width)/2)))); }
  async function expectEqual() {
    await expectWidth(await equalWidth());
    assert.equal(await page.evaluate(()=>Math.abs(document.querySelector('main').getBoundingClientRect().width-document.getElementById('project-prs-panel').getBoundingClientRect().width)<=6),true,'Chat and data split the area after the sidebar equally');
  }
  async function storedWidth() { return page.evaluate(() => localStorage.getItem('harken.projectPrsWidth')); }
  async function dragResize(clientX) {
    const box = await page.locator('#project-prs-resize').boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down(); await page.mouse.move(clientX, box.y + box.height / 2, {steps:5}); await page.mouse.up();
    assert.equal(await page.locator('body').evaluate(node => node.classList.contains('resizing-project-prs')), false);
  }
  async function resizeDesktop() {
    const separator = page.locator('#project-prs-resize');
    assert.equal(await separator.getAttribute('role'), 'separator');
    assert.equal(await separator.getAttribute('aria-orientation'), 'vertical');
    assert.equal(await separator.evaluate(node => node.parentElement === document.body && !document.getElementById('project-prs-panel').contains(node)), true, 'Resize handle stays outside the scrolling panel');
    await expectEqual();
    assert.equal(await page.locator('#project-prs-reset-width').isVisible(),true,'Desktop has Reset width beside Close');
    assert.equal(await page.locator('#project-prs-close').evaluate(node=>node.previousElementSibling.id),'project-prs-reset-width');
    await noOverflow();
    assert.equal(await storedWidth(), null, 'Opening the default dock does not write a width preference');
    const initial = await panelWidth(); await dragResize(width - initial - 60);
    await expectWidth(Math.min(initial + 60, await widthLimit()));
    assert((await panelWidth()) > initial, 'Dragging the left edge left grows the dock');
    await separator.focus(); let previous = await panelWidth(); await page.keyboard.press('ArrowLeft'); await expectWidth(previous + 20);
    previous = await panelWidth(); await page.keyboard.press('ArrowRight'); await expectWidth(previous - 20);
    await page.keyboard.press('Home'); await expectEqual();
    await dragResize(0); await expectWidth(await widthLimit());
    assert.equal(await separator.getAttribute('aria-valuemax'), String(Math.floor(await widthLimit())));
    await dragResize(width - 1); await expectWidth(320);
    assert.equal(await separator.getAttribute('aria-valuemin'), '320');
    await page.setViewportSize({width:2400, height:900});
    await expectWidth(320); await dragResize(0); await expectWidth(1600);
    assert.equal(await storedWidth(), '1600', 'Wide displays still cap the saved dock width at 1600');
    async function fitGeometry(){return page.evaluate(()=>{const wrap=document.getElementById('project-prs-table-scroll'),table=document.getElementById('project-prs-table');return{available:wrap.clientWidth,scroll:wrap.scrollWidth,table:table.getBoundingClientRect().width,title:table.querySelector('th:nth-child(2)').getBoundingClientRect().width};});}
    const wideFit=await fitGeometry();assert(wideFit.scroll<=wideFit.available+1,'Wide table fits the pane');
    const beforeWrapping=response;
    response=snapshot({items:[{...snapshot().items[0],title:'TASK-42 '+('A long linked pull request title with enough text to require several lines. '.repeat(7)).slice(0,490),title_links:[{text:'TASK-42',url:issueUrl}],author:'long-author-name',base:'feature/long-branch-name',review:'pending 12/20 - waiting for requested reviewers',my_review:'RE-REVIEW R2 - author replied to all open threads'}]});
    await refreshSnapshot();
    async function expectWrapping() {
      const cells=await page.locator('#project-prs-items tr.project-pr-data-row').first().locator('.project-pr-cell-content').evaluateAll(nodes=>nodes.map(node=>({height:node.getBoundingClientRect().height,line:parseFloat(getComputedStyle(node).lineHeight),scroll:node.scrollHeight,width:node.clientWidth,scrollWidth:node.scrollWidth,wrap:getComputedStyle(node).whiteSpace,clamp:getComputedStyle(node).webkitLineClamp})));
      assert(cells.every(cell=>cell.wrap==='normal'&&cell.clamp!=='2'&&cell.scroll<=cell.height+1&&cell.scrollWidth<=cell.width+1),'All text wraps fully without clamping');
      for(const index of [4,5])assert(cells[index].height>cells[index].line,'Review and My Review visibly wrap complete status');
      const fit=await fitGeometry();assert(fit.scroll<=fit.available+1,'Table fits even with long statuses');
      assert.equal(await page.locator('.project-pr-title a').textContent(),'TASK-42','Wrapping preserves producer title links');
    }
    await expectWrapping();
    await dragResize(2400-1000);await expectWidth(1000);
    const compactFit=await fitGeometry();assert(compactFit.scroll<=compactFit.available+1,'1000px pane fits the data columns');assert(compactFit.title>=100,'Title retains useful flexible width');
    await dragResize(2400-920);await expectWidth(920);
    await expectWrapping();
    await dragResize(2400-560);await expectWidth(560);await expectWrapping();
    await dragResize(2400-320);await expectWidth(320);await expectWrapping();
    await page.locator('#project-prs-reset-width').click();await expectEqual();await expectWrapping();
    assert.equal(await storedWidth(),null,'Reset width removes the manual width preference');
    await dragResize(0);await expectWidth(1600);await expectWrapping();
    response=beforeWrapping;await refreshSnapshot();
    await page.setViewportSize({width, height:900}); await expectWidth(await widthLimit());
    assert.equal(await storedWidth(), '1600', 'Viewport clamping does not replace the saved preference');
    await separator.focus(); await page.keyboard.press('Home'); await expectEqual();
    custom=await equalWidth()+60;
    for(let step=0;step<3;step++)await page.keyboard.press('ArrowLeft');await expectWidth(custom);
    await page.setViewportSize({width:950, height:900}); await expectWidth(await widthLimit()); await noOverflow();
    assert.equal(await storedWidth(),String(custom),'Narrow desktop clamps without changing the preferred width');
    await page.setViewportSize({width, height:900});await expectWidth(custom);
    await page.setViewportSize({width:950, height:900});await expectWidth(await widthLimit());
    await separator.focus();await page.keyboard.press('Home');await expectEqual();
    assert.equal(await storedWidth(),null,'Home resets to responsive equal width, not fixed pixels');
    await page.setViewportSize({width, height:900});await expectEqual();
    await separator.focus();for(let step=0;step<3;step++)await page.keyboard.press('ArrowLeft');
    await expectWidth(custom);await noOverflow();
    // A wide saved left sidebar must not crush the conversation at the dock breakpoint.
    await close();
    const sidebarHandle = page.locator('#sidebar-resize'), sidebarBox = await sidebarHandle.boundingBox();
    await page.mouse.move(sidebarBox.x + sidebarBox.width / 2, sidebarBox.y + sidebarBox.height / 2);
    await page.mouse.down(); await page.mouse.move(560, sidebarBox.y + sidebarBox.height / 2, {steps:5}); await page.mouse.up();
    assert.equal(await page.evaluate(() => localStorage.getItem('harken.sidebarWidth')), '560');
    await page.setViewportSize({width:901, height:900});
    assert.equal(await page.locator('body > aside').evaluate(node => node.getBoundingClientRect().width), 560);
    await open(); await expectWidth(320); await noOverflow();
    const compact = await page.evaluate(() => ({sidebar:document.querySelector('body > aside').getBoundingClientRect().width, main:document.querySelector('main').getBoundingClientRect().width, preference:localStorage.getItem('harken.sidebarWidth')}));
    assert(compact.sidebar <= 256, 'Opening the dock temporarily clamps a wide left sidebar');
    assert(compact.main >= 319, 'At 901px the conversation retains approximately 320px');
    assert.equal(compact.preference, '560', 'Temporary sidebar clamping preserves its saved preference');
    assert.equal(await storedWidth(), String(custom), 'Opening at 901px preserves the preferred dock width');
    await page.setViewportSize({width, height:900});
    await page.waitForFunction(() => document.querySelector('body > aside').getBoundingClientRect().width === 560);
    await expectWidth(await widthLimit());
    assert.equal(await page.locator('body > aside').evaluate(node => node.getBoundingClientRect().width), 560, 'Widening restores the saved left sidebar width');
    assert((await page.locator('main').boundingBox()).width >= 319);
    assert.equal(await page.evaluate(() => localStorage.getItem('harken.sidebarWidth')), '560');
    assert.equal(await storedWidth(), String(custom));
    await close(); await sidebarHandle.focus(); await page.keyboard.press('Home');
    await open(); await expectWidth(custom); await noOverflow();
    await page.locator('#project-prs-reset-width').click();await expectEqual();
    await page.setViewportSize({width:4000,height:900});await expectEqual();
    assert((await panelWidth())>1600,'Equal default remains equal on ultrawide displays');
    await page.setViewportSize({width,height:900});await expectEqual();
    await dragResize(width-custom);await expectWidth(custom);
  }
  try {
    await page.goto(base + '/#token=synthetic');
    if (native) await connect();
    await choose(first);
    assert.equal(await page.locator('#project-prs-panel').isVisible(), false, 'Dock is hidden by default');
    assert.equal(await page.locator('#project-prs-dialog').isVisible(), false);
    assert.equal(await page.locator('#project-prs-resize').isVisible(), false);
    const draft = 'Unsent draft /cost **keep exactly**';
    await page.locator('#prompt').fill(draft);
    const before = requests.filter(value => value.startsWith('/api/project-prs?')).length;
    await refreshCore();
    assert.equal(requests.filter(value => value.startsWith('/api/project-prs?')).length, before, 'Closed panel never fetches');
    assert.equal(await page.locator('#project-prs-trigger').count(), 0, 'Settings has no project data launch button');
    assert.equal(await page.locator('#project-prs-toggle').isVisible(), true, 'Project data is available in the header at every viewport');
    if (width <= 650) assert.equal(await page.locator('#project-prs-toggle').getAttribute('aria-label'), 'Open project data');
    assert.equal(await page.locator('#mobile-tools-trigger').isVisible(), width <= 650, 'More is phone-only and independent of project data');
    await open();
    assert.equal(await page.locator('#project-prs-items tr.project-pr-data-row').count(), 1);
    assert.equal(await page.locator('.project-pr-title').textContent(), title);
    assert.equal(await page.locator('#project-prs-items img, #project-prs-items strong').count(), 0);
    assert.equal(await page.evaluate(() => Boolean(window.prInjected)), false);
    await tableColumns();
    await actionAvailability(false, 'An idle writable conversation enables actions for a valid open PR');
    await actionPresentation();
    const reviewCell = page.locator('#project-prs-items tr.project-pr-data-row').first().locator('td').nth(5);
    assert.equal(await reviewCell.getAttribute('title'), null, 'Legacy snapshots have no redundant Review tooltip');
    const reviewTooltip = '0 approvals out of 1 tracked human reviewer. Changes requested: reviewer-one. Not comments resolved or a required approval quota. <img src=x onerror="window.tooltipInjected=true">';
    response = snapshot({items:[{...snapshot().items[0], review:'changes 0/1', review_tooltip:reviewTooltip}]});
    await refreshSnapshot();
    assert.equal(await reviewCell.textContent(), 'changes 0/1', 'Tooltip does not recalculate the review label');
    assert.equal(await reviewCell.getAttribute('title'), reviewTooltip);
    assert.equal(await reviewCell.locator('img').count(), 0, 'Tooltip metadata is an attribute, never HTML');
    assert.equal(await page.evaluate(() => Boolean(window.tooltipInjected)), false);
    response = snapshot({items:[{...snapshot().items[0], review_tooltip:snapshot().items[0].review}]});
    await refreshSnapshot();
    assert.equal(await reviewCell.getAttribute('title'), null, 'Identical-value tooltip is omitted');
    const myReviewCell=page.locator('#project-prs-items tr.project-pr-data-row').first().locator('td').nth(6);
    const mySummary=myReviewCell.locator('.project-my-review-toggle');
    const myDetails=page.locator('#project-prs-items .project-my-review-explanation').first();
    const reviewActions=()=>page.locator('#project-prs-items [data-pr-action]').evaluateAll(nodes=>nodes.map(n=>[n.dataset.prAction,n.disabled,n.prPrompt]));
    const gatesBefore=await reviewActions();
    async function checkHelp(label, expectedStatus, expectedNext) {
      const reads=requests.filter(p=>p.startsWith('/api/project-prs?')).length;
      assert.equal(await myReviewCell.textContent(),label);
      const hover=await mySummary.getAttribute('title');
      assert.match(hover,/^Status\n(?:- [^\n]+\n)+\nNext\n[^\n]+$/);
      assert.match(hover,expectedStatus);assert.match(hover.split('\nNext\n')[1],expectedNext);
      assert.equal(await mySummary.getAttribute('aria-controls'),await myDetails.getAttribute('id'));
      assert(await myDetails.isHidden());await mySummary.click();assert(await myDetails.isVisible());
      const bullets=await myDetails.locator('li').allTextContents();
      assert.deepEqual(await myDetails.locator(':scope > div').allTextContents(),['Status','Next']);
      assert.equal(hover,['Status',...bullets.map(s=>'- '+s),'','Next',await myDetails.locator(':scope > span').textContent()].join('\n'));
      assert(await myDetails.evaluate(n=>n.scrollWidth<=n.clientWidth+1&&n.clientWidth>n.closest('td').clientWidth*.8));
      await mySummary.focus();await page.keyboard.press('Enter');assert(await myDetails.isHidden());
      assert.equal(requests.filter(p=>p.startsWith('/api/project-prs?')).length,reads,'No extra reads');
      return hover;
    }
    for(const [label,status,next,tip] of [
      ['REQUESTED',/first review/,/Review the PR/],
      ['RE-REVIEW R3',/round 3 requested/,/Re-review/, 'Round 3 requested; 2 completed review rounds. Direct review request pending. 1/2 of your threads resolved.'],
      ['RE-REVIEW R2',/round 2 requested/,/Re-review/,'RE-REVIEW R2'],
      ['REPLIED 1/2 R2',/1\/2 of your open threads/,/replies/,'2 completed review rounds. 3/5 of your threads resolved. 1/2 of your open threads have an author reply awaiting your follow-up.'],
      ['WAITING 0/3',/0\/3 of your threads resolved/,/Wait for the author/],
      ['RESOLVED 3/3',/Resolution does not verify a fix/,/Verify the changes/],
      ['REVIEWED R2',/2 completed review rounds/,/No action needed/],
      ['APPROVED',/last verdict was approval/,/latest changes/,'1 completed review round. Latest commit timestamp is newer than your approval.'],
      ['-',/No personal review status/,/expected a request/],
      ['?',/unavailable or incomplete/,/review history/]
    ]) {
      response=snapshot({items:[{...snapshot().items[0],my_review:label,my_review_tooltip:tip}]});await refreshSnapshot();
      const help=await checkHelp(label,status,next);
      if(label==='RE-REVIEW R3')assert.match(help,/2 completed review rounds/);
      if(label.startsWith('REPLIED'))assert.match(help,/3\/5 of your threads resolved/);
      if(label==='APPROVED')assert.match(help,/newer than your approval/);
      assert.deepEqual(await reviewActions(),gatesBefore,'Personal review details cannot change actions');
    }
    response=snapshot({items:[{...snapshot().items[0],viewer_is_author:true,my_review:'-'}]});await refreshSnapshot();
    await checkHelp('-',/This is your PR/,/overall Review/);
    response=snapshot({status:'stale',stale:true});await refreshSnapshot();
    await checkHelp('REQUESTED',/out of date/,/current status/);
    response=snapshot({items:[{...snapshot().items[0],my_review:'APPROVED',my_review_tooltip:'Literal <img src=x onerror="window.tooltipInjected=true">'}]});await refreshSnapshot();
    await checkHelp('APPROVED',/Literal <img/,/latest commit/);
    assert.equal(await myDetails.locator('img').count(),0);assert.equal(await page.evaluate(()=>Boolean(window.tooltipInjected)),false);
    const head='a'.repeat(40);
    const approvalItem={...snapshot().items[0],head_sha:head,review_tooltip:'One current-head approval.'};
    const approvalButtons=()=>page.locator('#project-prs-items button[data-pr-action]').evaluateAll(nodes=>nodes.map(n=>({action:n.dataset.prAction,disabled:n.disabled,prompt:n.dataset.prPrompt||null})));
    response=snapshot({items:[approvalItem]});await refreshSnapshot();const originalGates=await approvalButtons();
    for(const state of ['clean','followups']){
      const summaryText=state==='clean'?'Verified approval has no follow-up work.':'Optional: improve alias handling. <img src=x onerror="window.tooltipInjected=true">';
      response=snapshot({items:[{...approvalItem,updated_fields:['review'],approval_presentation:{head_sha:head,review_decision:'APPROVED',state,summary:summaryText}}]});await refreshSnapshot();
      assert.equal(await reviewCell.getAttribute('data-approval-presentation'),state);
      const approvalSummary=reviewCell.locator('summary'),approvalDetails=reviewCell.locator('details');
      assert.equal(await reviewCell.locator('.project-approval-status').textContent(),'Approved','Formal label remains unchanged');
      assert.equal(await approvalSummary.textContent(),'Approved | '+(state==='clean'?'No follow-ups':'Follow-ups'),'No parenthetical qualifier or duplicate explanatory prose');
      assert.notEqual(await reviewCell.locator('.project-approval-qualifier').evaluate(n=>getComputedStyle(n).color),'rgb(255, 230, 0)','Assessment wording never inherits independent update-yellow');
      assert.equal(await reviewCell.locator('.project-approval-status').evaluate(n=>getComputedStyle(n).color),state==='clean'?'rgb(61, 255, 112)':'rgb(255, 230, 0)');
      assert.match(await approvalSummary.getAttribute('aria-label'),state==='clean'?/No follow-ups/:/Follow-ups/);
      assert((await approvalSummary.getAttribute('title')).includes(summaryText));
      const reads=requests.length;await approvalSummary.click();assert.equal(await approvalDetails.evaluate(n=>n.open),true);
      assert((await reviewCell.locator('.project-approval-explanation').textContent()).includes(summaryText));
      await approvalSummary.focus();await page.keyboard.press('Enter');assert.equal(await approvalDetails.evaluate(n=>n.open),false);
      assert.equal(requests.length,reads,'Disclosure causes no reads or writes');assert.equal(await reviewCell.locator('img').count(),0);
      assert.deepEqual(await approvalButtons(),originalGates,'Approval presentation never alters action gates or prompts');
      assert.equal(await reviewCell.locator('.project-field-updated').evaluate(n=>getComputedStyle(n).borderLeftWidth),'2px','Independent update cue survives status ink');
      await noOverflow();
    }
    const checked=new Date().toISOString();
    const classification={state:'unknown',head_sha:head,review_decision:'APPROVED',summary:'Original assessment unavailable. Literal <img src=x>.',checked_at:checked,review_ids:[9],evidence_sha256:null};
    const readiness={state:'ELIGIBLE',head_sha:head,base_sha:'b'.repeat(40),base_ref:'main',checked_at:checked,expires_at:new Date(Date.parse(checked)+900000).toISOString(),reasons:['Normal requirements satisfied. Literal <img src=x>.'],policy_sha256:'c'.repeat(64),evidence_sha256:'d'.repeat(64),executor:{state:'UNSUPPORTED',reasons:['Submission cannot handle this policy.']},required_approvals:1,qualifying_approvals:1,conversation_required:false,unresolved:0};
    response=snapshot({items:[{...approvalItem,updated_fields:['review'],approval_classification:classification,merge_readiness:readiness}]});await refreshSnapshot();
    assert.equal(await reviewCell.getAttribute('data-approval-classification'),'unknown');
    const unknownSummary=reviewCell.locator('summary');
    assert.equal(await unknownSummary.textContent(),'Approved | Classification: unknown','Unrecoverable classification stays explicit, separate from formal approval');
    assert.notEqual(await unknownSummary.evaluate(n=>getComputedStyle(n).color),'rgb(255, 230, 0)','Unknown is not nonblocking yellow');
    assert.equal(await reviewCell.locator('.project-field-updated').evaluate(n=>getComputedStyle(n).borderLeftWidth),'2px','Update remains a separate border');
    const readyNote=page.locator('.project-pr-readiness');
    assert.equal(await readyNote.getAttribute('data-state'),'ELIGIBLE');
    assert.equal(await readyNote.locator('summary').textContent(),'Merge: eligible | Executor: unsupported','Normal eligibility never implies executor support');
    assert.equal(await readyNote.evaluate(n=>n.open),false);
    assert.deepEqual(await readyNote.locator('li').allTextContents(),[...readiness.reasons,...readiness.executor.reasons],'Only supplied reasons, not invented footnotes');
    const compactActions=page.locator('.project-pr-actions');
    assert.equal(await compactActions.locator('p').count(),0,'No status paragraphs or footnotes');
    assert.doesNotMatch(await compactActions.innerText(),/Snapshot only|SHA256|Checked |Expires |separately confirmed/);
    assert.doesNotMatch(await compactActions.innerText(),/Normal requirements satisfied|Submission cannot handle/,'Reasons stay on tap, not duplicated in the closed strip');
    const detailReads=requests.length;await readyNote.locator('summary').click();
    assert.equal(await readyNote.evaluate(n=>n.open),true);assert.equal(requests.length,detailReads);
    assert.equal(await readyNote.locator('img').count(),0);
    await readyNote.locator('summary').focus();await page.keyboard.press('Enter');
    assert.equal(await readyNote.evaluate(n=>n.open),false,'Keyboard can close readiness reasons');
    if(width<=650)assert((await readyNote.locator('summary').boundingBox()).height>=44);
    assert.deepEqual(await approvalButtons(),originalGates,'Unsupported executor keeps Merge disabled and all other actions unchanged');
    response.items[0].merge_status={state:'CLEAN',head_sha:head,base_sha:readiness.base_sha,base_ref:'main',can_update:false};
    response.items[0].review_resolution={head_sha:head,review_decision:'APPROVED',complete:true,unresolved:0,outdated:0,can_resolve:false,required:false};
    await refreshSnapshot();
    assert.deepEqual(await page.locator('.project-pr-statuses').evaluate(node=>[...node.children].map(child=>child.querySelector('summary')?.textContent||child.textContent)),['Merge: eligible | Executor: unsupported','Conflicts: none','0 unresolved | Resolution: optional'],'Distinct statuses share one wrapping strip without paragraphs');
    assert.equal(await reviewCell.locator('.project-approval-status').count(),0,'Formal approval plus eligibility never manufactures a clean assessment');
    await noOverflow();
    if(process.env.HARKEN_UI_EVIDENCE_DIR)await page.screenshot({path:path.join(process.env.HARKEN_UI_EVIDENCE_DIR,'readiness-'+width+'-'+(native?'native':'browser')+'.png')});
    const overlong={...readiness,expires_at:new Date(Date.parse(checked)+900001).toISOString()};
    response=snapshot({items:[{...approvalItem,merge_readiness:overlong}]});await refreshSnapshot();
    assert.equal(await readyNote.count(),0,'A report valid for even 1 ms over 15 minutes is refused');
    for(const state of ['BLOCKED','UNKNOWN','UNSUPPORTED']){
      response=snapshot({items:[{...approvalItem,merge_readiness:{...readiness,state}}]});await refreshSnapshot();
      assert.equal(await readyNote.getAttribute('data-state'),state);assert.deepEqual(await approvalButtons(),originalGates);
    }
    for(const state of ['clean','followups']){
      response=snapshot({items:[{...approvalItem,approval_classification:{...classification,state,summary:'Original assessment.',evidence_sha256:'e'.repeat(64)},approval_presentation:{head_sha:head,review_decision:'APPROVED',state,summary:'Original assessment.'}}]});await refreshSnapshot();
      assert.equal(await reviewCell.getAttribute('data-approval-presentation'),state);
      assert.deepEqual(await approvalButtons(),originalGates);
      delete response.items[0].approval_presentation;await refreshSnapshot();
      assert.equal(await reviewCell.getAttribute('data-approval-presentation'),state,'Classification is independently renderable without legacy presentation');
      await page.evaluate(()=>{for(const node of document.querySelectorAll('[data-pr-report-expires]'))node.dataset.prReportExpires=String(Date.now()-1);expireProjectPrReports();});
      assert.equal(await reviewCell.locator('summary').getAttribute('aria-label'),null);
      assert.equal(await reviewCell.locator('summary').getAttribute('title'),null);
      assert.equal(await reviewCell.locator('summary').textContent(),'Approved | Classification: expired');
      assert.equal(await reviewCell.locator('.project-approval-status,.project-approval-explanation').count(),0,'Expired evidence leaves no stale color or reasons');
      assert.equal(await reviewCell.getAttribute('data-approval-presentation'),null);
    }
    response=snapshot({items:[{...approvalItem,approval_classification:classification,merge_readiness:readiness}]});await refreshSnapshot();
    await page.evaluate(()=>{for(const node of document.querySelectorAll('[data-pr-report-expires]'))node.dataset.prReportExpires=String(Date.now()-1);expireProjectPrReports();});
    assert.equal(await readyNote.locator('summary').textContent(),'Merge: expired | Executor: unknown');
    assert.equal(await readyNote.locator('li').count(),0,'Expiry removes the former eligible reasons');
    assert.equal(await reviewCell.locator('summary').textContent(),'Approved | Classification: expired');
    for(const changes of [{head_sha:'f'.repeat(40)},{status:'unavailable'},{stale:true,status:'stale'},{truncated:true}]){
      const item={...approvalItem,merge_readiness:readiness,approval_classification:classification,...(changes.head_sha?changes:{})};
      response=snapshot({...(!changes.head_sha?changes:{}),items:[item]});await refreshSnapshot();
      assert.equal(await readyNote.count(),0,'Uncertain snapshots never retain a readiness report');
      assert.equal(await reviewCell.locator('.project-approval-unknown').count(),0);
    }
    const approval={head_sha:head,review_decision:'APPROVED',state:'clean',summary:'No follow-ups.'};
    for(const changes of [{approval_presentation:undefined},{approval_presentation:{...approval,head_sha:'b'.repeat(40)}},{approval_presentation:{...approval,review_decision:'CHANGES_REQUESTED'}},{approval_presentation:{...approval,state:'unknown'}},{approval_presentation:{...approval,summary:'x'.repeat(1001)}},{approval_presentation:{...approval,summary:' '}},{approval_presentation:{...approval,extra:true}},{state:'DRAFT',approval_presentation:approval}]){
      response=snapshot({items:[{...approvalItem,...changes}]});await refreshSnapshot();assert.equal(await reviewCell.locator('.project-approval-status').count(),0,'Missing/malformed/unbound evidence never means clean');
    }
    for(const changes of [{status:'stale',stale:true},{status:'unavailable'},{truncated:true}]){
      response=snapshot({...changes,items:[{...approvalItem,approval_presentation:approval}]});await refreshSnapshot();assert.equal(await reviewCell.locator('.project-approval-status').count(),0,'Uncertain snapshots do not color approvals');
    }
    response=snapshot({items:[{...approvalItem,approval_presentation:approval,review_followup:{state:'AWAITING_REREVIEW',head_sha:head,requested_at:'2026-12-18T01:00:00Z',reviewers:['reviewer-one']}}]});await refreshSnapshot();
    assert.equal(await reviewCell.locator('.project-approval-status').count(),0,'Awaiting re-review takes precedence over prior approval presentation');assert.match(await reviewCell.textContent(),/Re-review/);
    response = snapshot();await refreshSnapshot();
    const localReviewStamp=timezoneId==='America/Denver'?'Dec 23, 2026, 6:01:00 PM MST':'Dec 24, 2026, 10:01:00 AM GMT+9';
    const localSummer=timezoneId==='America/Denver'?'Jul 1, 2026, 6:00:00 AM MDT':'Jul 1, 2026, 9:00:00 PM GMT+9';
    const reviewInstant='2026-12-24T01:01:00Z';
    const mixedTooltip='1 completed review round. Last reviewed 2026-12-24 01:01 UTC. Commit '+reviewInstant+'. Summer 2026-07-01T12:00:00+00:00. Literal <img src=x>.';
    const localizedTooltip='1 completed review round. Last reviewed '+localReviewStamp+'. Commit '+localReviewStamp+'. Summer '+localSummer+'. Literal <img src=x>.';
    response=snapshot({items:[{...approvalItem,created:reviewInstant,updated:'2026-12-24T03:01:00+02:00',my_review_tooltip:mixedTooltip,review_tooltip:mixedTooltip}]});
    const originalTimes=JSON.stringify(response);await refreshSnapshot();
    assert.equal(JSON.stringify(response),originalTimes,'Source timestamps and semantic evidence are not modified');
    assert.equal(await reviewCell.getAttribute('title'),localizedTooltip,'Review hover uses device-local instants');
    const localizedHelp=await checkHelp('REQUESTED',/Last reviewed/,/Review the PR/);
    assert(localizedHelp.includes('Last reviewed '+localReviewStamp+'.') && localizedHelp.includes('Summer '+localSummer+'.'));
    assert.equal(await myDetails.locator('img').count(),0,'Localized explanations remain literal text');
    const dateCells=page.locator('#project-prs-items tr.project-pr-data-row').first().locator('td');
    for(const index of [8,9]){assert.equal(await dateCells.nth(index).textContent(),localReviewStamp);assert.equal(await dateCells.nth(index).getAttribute('title'),localReviewStamp);}
    response=snapshot({items:[{...approvalItem,approval_presentation:{...approval,summary:mixedTooltip}}]});await refreshSnapshot();
    assert((await reviewCell.locator('summary').getAttribute('title')).includes(localizedTooltip),'Approval explanation uses same local display');
    for(const invalid of ['2026-02-30T01:01:00Z','2025-02-29 01:01 UTC','2026-12-24T24:01:00Z','2026-12-24T01:01:00+24:00','2026-12-24T01:01:00','2026-12-24','12-24','2026-12-24 01:01 PST']){
      assert.equal(await page.evaluate(s=>projectPrLocalTimestamp(s),invalid),invalid,'Unknown/invalid or incomplete instants are not guessed');
    }
    const embedded='URL https://fixture.example/2026-12-24T01:01:00Z?q=2026-12-24T01:01:00Z; SHA abc2026-12-24T01:01:00Zdef; artifact build.2026-12-24T01:01:00Z.zip; artifact 2026-12-24T01:01:00Z.zip; naive 2026-12-24 01:01; date 12-24.';
    assert.equal(await page.evaluate(s=>localizeDisplayTimestamps(s),embedded),embedded,'URLs identifiers naive times and partial dates are untouched');
    assert.equal(await page.evaluate(()=>projectPrLocalTimestamp('2024-02-29T01:01:00Z'))=== '2024-02-29T01:01:00Z',false,'Valid leap-day instant is accepted');
    await noOverflow();
    await page.evaluate(async()=>{receiptDialog.showModal();await reviewReceipt();});
    assert.equal(await page.locator('#receipt-choice option').nth(1).textContent(),'fixture-receipt - '+localReviewStamp,'Receipt candidate time uses the same device zone');
    assert.equal(await page.evaluate(()=>receiptEvidence.candidates[0].timestamp),reviewInstant,'Receipt matching retains original timestamp');
    await page.locator('#receipt-cancel').click();
    response=snapshot();await refreshSnapshot();
    const localTimestamp = timezoneId === 'America/Denver' ? 'Dec 17, 2026, 6:02:03 PM MST' : 'Dec 18, 2026, 10:02:03 AM GMT+9';
    assert((await page.locator('#project-prs-summary').textContent()).includes('Updated: ' + localTimestamp));
    assert.equal(await page.locator('#project-prs-freshness').getAttribute('title'), null, 'Local timestamp has no confusing alternate-time tooltip');
    assert.equal(await page.evaluate(() => projectPrLocalTimestamp('2026-12-18T03:02:03+02:00')), localTimestamp, 'Offset timestamps represent the same local instant');
    assert.equal(await page.evaluate(() => projectPrLocalTimestamp('2026-12-18T01:02:03')), '2026-12-18T01:02:03', 'Missing timezones are not guessed');
    assert.equal(await page.evaluate(() => projectPrLocalTimestamp('invalid')), 'invalid');
    const summer = await page.evaluate(() => projectPrLocalTimestamp('2026-07-01T12:00:00Z'));
    assert.equal(summer, timezoneId === 'America/Denver' ? 'Jul 1, 2026, 6:00:00 AM MDT' : 'Jul 1, 2026, 9:00:00 PM GMT+9', 'Browser timezone and daylight saving time apply');
    await noOverflow();
    if(width<=900){
      // Phone retains a modal; desktop dock leaves normal navigation available.
      await page.keyboard.press('Control+2'); await page.keyboard.press('Alt+2');
      assert.equal(await page.evaluate(() => selected), first);
    }else{
      assert.equal(await page.locator('#settings-dialog').isVisible(),false);
      assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').evaluate(node=>node.matches(':modal')),false);
      const geometry=await page.evaluate(()=>({panel:document.getElementById('project-prs-panel').getBoundingClientRect().toJSON(),main:document.querySelector('main').getBoundingClientRect().toJSON()}));
      assert(Math.abs(geometry.panel.right-width)<1);assert(geometry.main.right<=geometry.panel.left+1);
      assert.equal(await page.locator('#project-prs-toggle').getAttribute('aria-expanded'),'true');
      await resizeDesktop();
    }
    if (native) {
      await page.locator('#project-prs-items a').click();
      assert.deepEqual(opened, [safeUrl]); assert.equal(page.url(), base + '/');
    } else {
      const link = page.locator('#project-prs-items a');
      assert.equal(await link.getAttribute('target'), '_blank');
      assert.match(await link.getAttribute('rel'), /noopener/);
      const popupEvent = context.waitForEvent('page'); await link.click();
      const popup = await popupEvent; await popup.waitForLoadState();
      assert.equal(popup.url(), safeUrl); assert.equal(await popup.evaluate(() => window.opener), null); await popup.close();
    }
    const linkedTitle = String.fromCodePoint(0x1f600) + ' TASK-42 & TASK-42 <img src=x>';
    response = snapshot({items:[{...snapshot().items[0], title:linkedTitle, title_links:[{text:'TASK-42',url:issueUrl}]}]});
    await refreshSnapshot();
    assert.equal(await page.locator('.project-pr-title').textContent(), linkedTitle);
    assert.equal(await page.locator('.project-pr-title a').count(), 2);
    assert.equal(await page.locator('#project-prs-items img').count(), 0);
    const issueLink = page.locator('.project-pr-title a').first();
    if (native) {
      await issueLink.click(); assert.deepEqual(opened,[safeUrl,issueUrl]);
    } else {
      assert.equal(await issueLink.getAttribute('target'),'_blank');
      assert.match(await issueLink.getAttribute('rel'),/noopener/);
      const popupEvent=context.waitForEvent('page');await issueLink.click();
      const popup=await popupEvent;await popup.waitForLoadState();
      assert.equal(popup.url(),issueUrl);assert.equal(await popup.evaluate(()=>window.opener),null);await popup.close();
    }
    for (const links of [[{text:'TASK-42',url:'javascript:alert(1)'}], [{text:'missing',url:issueUrl}],
                         [{text:'TASK-42',url:issueUrl},{text:'TASK',url:issueUrl}], [{text:'TASK-42',url:'https://issues.example:443/x'}]]) {
      response=snapshot({items:[{...snapshot().items[0],title:linkedTitle,title_links:links}]});await refreshSnapshot();
      assert.equal(await page.locator('.project-pr-title a').count(),0);
      assert.equal(await page.locator('.project-pr-title').textContent(),linkedTitle);
    }
    response=snapshot();
    await close(); await draftUnchanged(draft);
    const closedCount = requests.filter(value => value.startsWith('/api/project-prs?')).length;
    await refreshCore(); assert.equal(requests.filter(value => value.startsWith('/api/project-prs?')).length, closedCount);
    await open();
    response = snapshot({items:[{...snapshot().items[0], my_review:undefined, created:undefined, updated:undefined}]});
    await refreshSnapshot(); await tableColumns();
    const plainText = '<img src=x onerror="window.prInjected=true">';
    response = snapshot({items:[{...snapshot().items[0], my_review:plainText, created:'**12-01**', updated:'<b>12-18</b>'}]});
    await refreshSnapshot(); await tableColumns();
    assert.equal(await page.locator('#project-prs-items img, #project-prs-items strong, #project-prs-items b').count(), 0, 'Optional fields are plain text, never markup');
    assert.equal(await page.evaluate(() => Boolean(window.prInjected)), false);
    response=snapshot({items:[{...snapshot().items[0],viewer_is_author:true},{...snapshot().items[0],number:43,url:safeUrl.replace('/42','/43'),viewer_is_author:false},{...snapshot().items[0],number:44,url:safeUrl.replace('/42','/44'),viewer_is_author:undefined,author:'same-display-name',my_review:'-'}]});
    await refreshSnapshot();
    const groups=page.locator('#project-prs-items .project-pr-action-row');
    assert.deepEqual(await groups.nth(0).locator('[data-pr-action]').allTextContents(),['Show comments','Address comments','Commit & push','Request re-review','Merge']);
    assert.deepEqual(await groups.nth(1).locator('[data-pr-action]').allTextContents(),['Review','Re-review','Post comments','Approve','Merge']);
    assert.equal(await groups.nth(2).locator('[data-pr-action]:disabled').count(),8,'Unknown ownership never inferred from author or My Review');
    assert.equal(await groups.nth(2).locator('[data-pr-action=post]').isEnabled(),false);
    await actionPresentationForMixed();
    async function actionPresentationForMixed(){
      for(const group of await groups.all())for(const button of await group.locator('[data-pr-action]').all()){
        assert.equal(await button.isVisible(),true);
        assert.equal(await button.evaluate(node=>node.scrollWidth<=node.clientWidth+1&&node.scrollHeight<=node.clientHeight+1),true,'Mixed-ownership full labels fit');
      }
    }
    const badUrls = [
      'http://' + repository + '/pull/42', 'javascript:alert(1)',
      'https://user:pass@' + repository + '/pull/42', 'https://@' + repository + '/pull/42',
      'https://forge.example/team/other/pull/42', 'https://wrong.example/team/project/pull/42',
      safeUrl + '?q=1', safeUrl + '#x', safeUrl + '/', safeUrl.replace('/42', '/43'),
      safeUrl.replace('/42', '/042'), safeUrl.replace('/team/', ':443/team/'),
      'https://forge.example/team/x/../project/pull/42', safeUrl.replace('/team/', '/%74eam/'),
      'https://forge.example\\@evil.example/team/project/pull/42'
    ];
    response = snapshot({items:badUrls.map((url, index) => ({...snapshot().items[0], url, title:'Unsafe fixture ' + index}))});
    await refreshSnapshot(); assert.equal(await page.locator('#project-prs-items a').count(), 0);
    assert.equal(await page.locator('#project-prs-items tr.project-pr-data-row').count(), badUrls.length);
    await actionAvailability(true, 'Invalid PR URLs disable all actions without hiding their rows');
    const states = ['DRAFT', 'MERGED', 'UNKNOWN', 'UNRECOGNIZED', null];
    response = snapshot({items:states.map((state, index) => ({...snapshot().items[0], state, title:'Non-open fixture ' + index}))});
    await refreshSnapshot();
    assert.deepEqual(await page.locator('#project-prs-items tr.project-pr-data-row').evaluateAll(rows => rows.map(row => row.cells[4].textContent)), ['DRAFT', 'MERGED', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN']);
    await actionAvailability(true, 'Draft, merged, and unknown PR states disable actions');
    response = snapshot({status:'stale', stale:true}); await refreshSnapshot();
    await actionAvailability(false, 'A valid open PR remains actionable in a stale snapshot');
    response = snapshot({items:[{...snapshot().items[0], state:'CLOSED'}], stale:true, status:'stale', truncated:true});
    await refreshSnapshot();
    assert.match(await page.locator('#project-prs-summary').textContent(), /1\+ PRs.*Stale/);
    assert.equal(await page.locator('#project-prs-items tr.project-pr-data-row td').nth(4).textContent(), 'CLOSED');
    await actionAvailability(true, 'Closed PRs disable actions even when the snapshot is stale');
    assert.match(await page.locator('#project-prs-status').textContent(), /truncated/);
    response = snapshot({repository:null, status:'unmapped', items:[], updated_at:null, stale:true}); await refreshSnapshot();
    assert.match(await page.locator('#project-prs-status').textContent(), /No repository mapping/);
    assert.equal(await page.locator('#project-prs-items tr.project-pr-data-row').count(), 0);
    response = snapshot({status:'unavailable', stale:true}); await refreshSnapshot();
    assert.match(await page.locator('#project-prs-status').textContent(), /last available snapshot/);
    assert.equal(await page.locator('#project-prs-items a').count(), 1);
    await actionAvailability(true, 'An unavailable snapshot retains safe links but disables actions');
    failSnapshot = true; await refreshSnapshot();
    assert.match(await page.locator('#project-prs-status').textContent(), /Snapshot unavailable/);
    assert.equal(await page.locator('#project-prs-items tr.project-pr-data-row').count(), 0);
    assert.equal(await page.locator('#connection').textContent(), 'Connected');
    await close(); await draftUnchanged(draft);
    assert.equal(await page.locator('#send-button').isDisabled(), false, 'Snapshot failure cannot disable send');
    assert.match(await page.locator('#messages').textContent(), /Core conversation remains available/);
    failSnapshot = false; response = snapshot({status:'disabled', items:[]}); await open();
    assert.match(await page.locator('#project-prs-status').textContent(), /disabled on this host/); await close();
    response = snapshot(); enabled = false; await refreshCore();
    await page.evaluate(() => openSettings('connectors'));
    assert.equal(await page.locator('#project-prs-trigger').count(), 0);
    assert.equal(await page.locator('#project-prs-toggle').isVisible(), false, 'The header launch follows the host capability');
    assert.match(await page.locator('#project-prs-config-status').textContent(), /Not configured/);
    await page.locator('#settings-close').click();
    assert.equal(await page.locator('#mobile-tools-trigger').isVisible(), width <= 650);
    enabled = true; await refreshCore();

    // Closing/reopening, thread changes, and connection changes all invalidate late replies.
    async function startHeld() {
      if (await page.evaluate(() => projectPrsIsOpen())) await close();
      release = null; held = snapshot({items:[{...snapshot().items[0], title:'LATE SNAPSHOT MUST NOT APPEAR'}]});
      await page.locator('#project-prs-toggle').click();
      await page.waitForFunction(() => document.getElementById('project-prs-status').textContent === 'Reading snapshot...');
      // Binding/route callbacks have reached the hold once the status is visible and JS yields.
      await page.waitForFunction(() => document.getElementById('project-prs-refresh').disabled);
      while (!release) await new Promise(resolve => setTimeout(resolve, 5));
    }
    await startHeld(); await close(); await open(); release();
    await refreshCore(); assert.doesNotMatch(await page.locator('#project-prs-items').textContent(), /LATE/); await close();
    await startHeld(); await choose(second);
    if(width>900){
      assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').isVisible(), true,'Dock follows selection without closing');
      await page.waitForFunction(()=>!projectPrsRequest);
      assert.equal(await page.locator('#project-prs-project').textContent(),'fixture-1');
      assert.equal(await page.locator('#project-prs-project').getAttribute('title'),'/fixture-1');
    }else{
      assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').isVisible(), false);
      await open();
    }
    release(); await refreshCore();
    assert.doesNotMatch(await page.locator('#project-prs-items').textContent(), /LATE/); await close();
    await choose(first); await draftUnchanged(draft);
    // A cwd/project change on the SAME thread must also invalidate the view.
    const originalProject=threads[0].project;
    await startHeld();threads[0].project='/changed-project';await refreshCore();
    if(width>900){await page.waitForFunction(()=>!projectPrsRequest);assert.equal(await page.locator('#project-prs-project').textContent(),'changed-project');assert.equal(await page.locator('#project-prs-project').getAttribute('title'),'/changed-project');}
    else assert.equal(await page.locator('#project-prs-dialog').isVisible(),false);
    release();await refreshCore();assert.doesNotMatch(await page.locator('#project-prs-items').textContent(),/LATE/);
    if(width>900)await close();
    assert.equal(await page.locator('#settings-dialog').isVisible(), false);
    threads[0].project=originalProject;await refreshCore();
    if (native) {
      await startHeld();
      await page.evaluate(() => document.getElementById('disconnect-button').click());
      await page.waitForFunction(() => !desktopConnected);
      assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').isVisible(), false);
      await connect('other-fixture.example'); await choose(first); if(width>900)await page.waitForFunction(()=>projectPrsSideOpen);else await open(); release();
      await refreshCore(); assert.doesNotMatch(await page.locator('#project-prs-items').textContent(), /LATE/); await close();
      // A same-endpoint reconnect must still advance the connection generation.
      await startHeld(); await page.evaluate(() => document.getElementById('disconnect-button').click());
      await page.waitForFunction(() => !desktopConnected); await connect('other-fixture.example'); await choose(first); if(width>900)await page.waitForFunction(()=>projectPrsSideOpen);else await open(); release();
      await refreshCore(); assert.doesNotMatch(await page.locator('#project-prs-items').textContent(), /LATE/); await close();
    } else {
      await startHeld(); failThreads = true; await refreshCore();
      assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').isVisible(), false);
      failThreads = false; await refreshCore(); if(width>900)await page.waitForFunction(()=>projectPrsSideOpen);else await open(); release(); await refreshCore();
      assert.doesNotMatch(await page.locator('#project-prs-items').textContent(), /LATE/); await close(); await draftUnchanged(draft);
    }
    response = snapshot({repository:'forge.example/' + 'long-owner'.repeat(16) + '/project', updated_at:'raw timestamp (timezone unknown)'.repeat(4), items:[{...snapshot().items[0], title:'Very long title '.repeat(100), ci:'Very long status '.repeat(100)}]});
    await open(); await noOverflow();
    assert.equal((await page.locator('.project-pr-title').textContent()).length, 500);
    response = snapshot({items:Array.from({length:101}, () => snapshot().items[0])}); await refreshSnapshot();
    assert.equal(await page.locator('#project-prs-items tr.project-pr-data-row').count(), 100);
    assert.match(await page.locator('#project-prs-count').textContent(), /100\+ PRs/);
    assert.match(await page.locator('#project-prs-status').textContent(), /truncated/);
    await close();
    if(width>900){
      response=snapshot();projectSpecific=true;await page.locator('#prompt').fill(draft);
      assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').isVisible(),false,'Dock starts/ends hidden');
      await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>!projectPrsRequest);
      assert.match(await page.locator('#project-prs-repo').textContent(),/team\/project/);
      await expectWidth(custom);
      await choose(second);await page.waitForFunction(()=>!projectPrsRequest);
      await expectWidth(custom); assert.equal(await storedWidth(), String(custom), 'Project switching retains the preferred dock width');
      assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').isVisible(),true);
      assert.equal(await page.locator('.project-pr-title').textContent(),'Other project tracked PR');
      assert.equal(await page.locator('#project-prs-repo').textContent(),'forge.example/team/other');
      await choose(first);await page.waitForFunction(()=>!projectPrsRequest);await draftUnchanged(draft);
      assert.equal(await page.locator('.project-pr-title').textContent(),title);
      await page.locator('#project-prs-toggle').click();assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').isVisible(),false);
      assert.equal(await page.locator('#project-prs-resize').isVisible(), false);
      const beforeReload = requests.filter(value => value.startsWith('/api/project-prs?')).length;
      await page.reload();
      if (native) await connect();
      await choose(first);
      assert.equal(await page.locator('#project-prs-panel').isVisible(), false, 'Reload restores width, not open state');
      assert.equal(await page.locator('#project-prs-resize').isVisible(), false);
      assert.equal(await storedWidth(), String(custom));
      assert.equal(requests.filter(value => value.startsWith('/api/project-prs?')).length, beforeReload, 'Reload does not fetch a hidden dock');
      await open(); await expectWidth(custom); await noOverflow();
      assert.equal(await page.evaluate(()=>localStorage.getItem('harken.projectPrsOpen')),'true','Open preference is UI-wide, with no project/thread key');
      const openReads=requests.filter(value=>value.startsWith('/api/project-prs?')).length;
      await page.reload();if(native)await connect();await choose(first);
      await page.waitForFunction(()=>projectPrsSideOpen&&!projectPrsRequest);
      assert.equal(await page.locator('#project-prs-panel').isVisible(),true,'Reload restores an explicitly open desktop dock');
      assert(requests.filter(value=>value.startsWith('/api/project-prs?')).length>openReads,'Restoration obtains fresh data rather than persisted content');
      await choose(second);await page.waitForFunction(()=>!projectPrsRequest);assert.equal(await page.locator('#project-prs-panel').isVisible(),true);assert.equal(await page.locator('.project-pr-title').textContent(),'Other project tracked PR','UI-wide state does not retain previous-project data');
      await close();assert.equal(await page.evaluate(()=>localStorage.getItem('harken.projectPrsOpen')),'false');
      await page.reload();if(native)await connect();await choose(first);assert.equal(await page.locator('#project-prs-panel').isVisible(),false,'Explicit close persists across refresh');
      await page.evaluate(()=>{window.fixtureStorageWrite=Storage.prototype.setItem;Storage.prototype.setItem=function(key,value){if(key==='harken.projectPrsOpen')throw new DOMException('Fixture denied','SecurityError');return window.fixtureStorageWrite.call(this,key,value);};});
      await open();await close();assert.equal(await page.locator('#project-prs-panel').isVisible(),false,'Denied persistence never prevents normal open/close');
      await page.evaluate(()=>{Storage.prototype.setItem=window.fixtureStorageWrite;delete window.fixtureStorageWrite;});
    }
    assert.deepEqual(errors, []); assert.deepEqual(violations, []);
    console.log('PASS: Project PRs safe text/URLs, read-only requests, states, modal/draft/lifecycle guards (' + (native ? 'native' : 'browser') + ', ' + width + 'px)');
  } finally { if (release) release(); await context.close(); }
}

(async () => {
  const server = http.createServer((req, res) => {
    const name = new URL(req.url, 'http://localhost').pathname.slice(1) || 'index.html';
    if (!['index.html', 'app.js', 'style.css', 'vendor/marked.js', 'vendor/purify.js'].includes(name)) return res.writeHead(404).end();
    res.setHeader('Content-Type', name.endsWith('.js') ? 'application/javascript' : name.endsWith('.css') ? 'text/css' : 'text/html');
    res.end(fs.readFileSync(path.join(root, name)));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'harken-project-prs-'));
  let browser;
  try {
    browser = await chromium.launch({executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome', headless:true, args:['--no-sandbox'], env:{...process.env, HOME:home}});
    const base = 'http://127.0.0.1:' + server.address().port;
    for (const options of [{width:1280}, {width:320}, {width:390, timezoneId:'Asia/Tokyo'}, {native:true, width:1280}]) await scenario(browser, base, options);
  } finally { if (browser) await browser.close(); fs.rmSync(home, {recursive:true, force:true}); await new Promise(resolve => server.close(resolve)); }
})().catch(error => { console.error(error); process.exitCode = 1; });
