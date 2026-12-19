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
const threads = [first, second].map((id, index) => ({id, title:'Fixture ' + (index + 1), cli:'claude', project:'/fixture-' + index, server:'fixture', status:'idle'}));
function snapshot(overrides = {}) {
  return {repository, items:[{number:42, url:safeUrl, title, author:'fixture-author', base:'main', state:'OPEN', review:'Approved', my_review:'REQUESTED', ci:'Passing', created:'12-01', updated:'12-18', p0:true}], updated_at:'2026-12-18T01:02:03Z', stale:false, status:'ok', truncated:false, ...overrides};
}

async function scenario(browser, base, {native = false, width = 1280}) {
  const context = await browser.newContext({viewport:{width, height:900}});
  const page = await context.newPage(), errors = [], violations = [], opened = [], requests = [];
  let projectSpecific=false;
  let enabled = true, response = snapshot(), failSnapshot = false, failThreads = false, held = null, release = null;
  page.on('pageerror', error => errors.push(error.message));
  async function read(endpoint) {
    requests.push(endpoint);
    if (endpoint === '/api/health') return {status:'ok', server_version:'0.4.0', protocol_version:1};
    if (endpoint === '/api/threads') {
      if (failThreads) throw Error('Synthetic disconnect');
      return { threads, ...(enabled ? {project_prs_enabled:true} : {})};
    }
    if (endpoint.startsWith('/api/project-prs?')) {
      const id = new URL('http://fixture' + endpoint).searchParams.get('thread');
      assert([first, second].includes(id));
      if (held) { const value = held; held = null; return new Promise(resolve => { release = () => resolve(value); }); }
      if (failSnapshot) throw Error('Synthetic unavailable');
      if(projectSpecific&&id===second)return snapshot({repository:'forge.example/team/other',items:[{...snapshot().items[0],url:'https://forge.example/team/other/pull/42',title:'Other project tracked PR'}]});
      return response;
    }
    if (endpoint.startsWith('/api/submission?')) return {submission:null};
    if (endpoint === '/api/dictation/providers') return {providers:[]};
    if (endpoint.startsWith('/api/models?')) return {options:[]};
    if (endpoint.startsWith('/api/messages?')) return {messages:[{id:'fixture-message', role:'assistant', text:'Core conversation remains available.'}]};
    violations.push(endpoint); throw Error('Unexpected route');
  }
  if (native) {
    await page.exposeFunction('fixtureInvoke', async (command, args) => {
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
    assert.deepEqual(await headers.allTextContents(), ['PR', 'Title', 'Author', 'Base', 'State', 'Review', 'My Review', 'CI', 'Created', 'Updated', 'Actions']);
    assert.equal(await page.locator('#project-prs-table').isVisible(), true);
    assert.equal(await page.locator('#project-prs-items').evaluate(node => node.tagName), 'TBODY');
    const row = page.locator('#project-prs-items tr').first(), cells = row.locator('td');
    assert.equal(await cells.count(), 11, 'Each row aligns with all eleven headers');
    assert.deepEqual((await cells.allTextContents()).slice(0, 10), ['#' + item.number + (item.p0 ? 'P0' : ''), item.title, item.author, item.base, item.state, item.review, item.my_review || '-', item.ci, item.created || '-', item.updated || '-']);
    const actions = cells.nth(10), buttons = actions.locator('button[data-pr-action]');
    assert.deepEqual(await buttons.allTextContents(), ['Rev', 'ReRev', 'Appr', 'Post']);
    assert.deepEqual(await buttons.evaluateAll(nodes => nodes.map(node => node.dataset.prAction)), ['review', 'rereview', 'approve', 'post']);
    assert.equal(await actions.locator('summary').textContent(), 'Actions');
    assert.equal(await cells.nth(0).locator('a').textContent(), '#' + item.number, 'Only the PR key is linked');
    assert.equal(await cells.nth(1).getAttribute('class'), 'project-pr-title');
    assert.equal(await cells.nth(1).locator('a').count(), 0);
    assert.equal(await page.locator('.project-pr-detail').count(), 0);
  }
  async function actionAvailability(disabled, message) {
    const rows = await page.locator('#project-prs-items tr').count();
    const buttons = page.locator('#project-prs-items button[data-pr-action]');
    assert.equal(await buttons.count(), rows * 4, 'Every PR has exactly four action buttons');
    assert.deepEqual(await buttons.evaluateAll(nodes => nodes.map(node => node.disabled)), Array(rows * 4).fill(disabled), message);
  }
  async function actionPresentation() {
    const actions = page.locator('#project-prs-items tr').first().locator('td').last();
    const menu = actions.locator('details'), buttons = actions.locator('button[data-pr-action]');
    assert.equal(await menu.getAttribute('open'), null);
    const row = page.locator('#project-prs-items tr').first(), cells = row.locator('td'), expand = row.locator('.project-pr-expand');
    assert.equal(await expand.count(), 1, 'Each row owns one Details toggle');
    if (width <= 650) {
      assert.equal(await expand.isVisible(), true);
      assert.equal(await expand.textContent(), 'Details');
      assert.equal(await expand.getAttribute('aria-expanded'), 'false');
      for (const index of [0, 1, 4, 5, 7, 10]) assert.equal(await cells.nth(index).isVisible(), true, 'Primary card field ' + index + ' is visible');
      for (const index of [2, 3, 6, 8, 9]) assert.equal(await cells.nth(index).isVisible(), false, 'Secondary card field ' + index + ' starts collapsed');
      await expand.click();
      assert.equal(await expand.getAttribute('aria-expanded'), 'true');
      assert.equal(await row.evaluate(node => node.classList.contains('project-pr-expanded')), true);
      for (const index of [2, 3, 6, 8, 9]) {
        assert.equal(await cells.nth(index).isVisible(), true, 'Details reveals secondary field ' + index);
        assert(await cells.nth(index).getAttribute('data-label'), 'Secondary fields retain accessible visual labels');
      }
      await noOverflow();
      await expand.click();
      assert.equal(await expand.getAttribute('aria-expanded'), 'false');
      assert.equal(await row.evaluate(node => node.classList.contains('project-pr-expanded')), false);
      for (const index of [2, 3, 6, 8, 9]) assert.equal(await cells.nth(index).isVisible(), false);
      assert.equal(await menu.isVisible(), true, 'Phones expose an Actions disclosure');
      assert.equal(await menu.locator('button[data-pr-action]').count(), 4, 'The disclosure contains the same four buttons, not duplicates');
      for (const button of await buttons.all()) assert.equal(await button.isVisible(), false);
      await menu.locator('summary').click();
      for (const button of await buttons.all()) assert.equal(await button.isVisible(), true);
      await menu.locator('summary').click();
      assert.equal(await menu.getAttribute('open'), null);
    } else {
      assert.equal(await expand.isVisible(), false, 'Desktop rows need no card Details toggle');
      for (const cell of await cells.all()) assert.equal(await cell.isVisible(), true, 'Desktop keeps all eleven columns');
      assert.equal(await menu.isVisible(), false, 'Desktop actions are inline');
      assert.equal(await actions.locator(':scope > .project-pr-action-buttons button').count(), 4);
      for (const button of await buttons.all()) assert.equal(await button.isVisible(), true);
      assert.equal(await actions.evaluate(cell => { const parent = cell.getBoundingClientRect(); return [...cell.querySelectorAll('.project-pr-action-buttons button')].every(button => { const rect = button.getBoundingClientRect(); return rect.left >= parent.left && rect.right <= parent.right; }); }), true, 'All four abbreviated buttons fit the existing action column');
    }
    await page.locator('#project-prs-table-scroll').evaluate(node => { node.scrollLeft = 0; });
  }
  async function noOverflow() {
    const geometry = await page.evaluate(() => {
      const box = document.getElementById(projectPrsSideOpen?'project-prs-panel':'project-prs-dialog').getBoundingClientRect();
      const rows = [...document.querySelectorAll('#project-prs-items tr')];
      const summary = document.getElementById('project-prs-summary'), wrapper = document.getElementById('project-prs-table-scroll');
      const headers = [...document.querySelectorAll('#project-prs-table th')];
      return {overflow:document.documentElement.scrollWidth > innerWidth, left:box.left, right:box.right, top:box.top, bottom:box.bottom, width:innerWidth, height:innerHeight, summaryHeight:summary.getBoundingClientRect().height, lineHeight:parseFloat(getComputedStyle(summary).lineHeight), rowHeights:rows.map(row => row.getBoundingClientRect().height), rowCounts:rows.map(row => row.cells.length), headers:headers.length, aligned:rows.every(row => [...row.cells].every((cell, index) => Math.abs(cell.getBoundingClientRect().left - headers[index].getBoundingClientRect().left) < 1)), singleLine:[...document.querySelectorAll('#project-prs-table th, #project-prs-table td')].every(cell => getComputedStyle(cell).whiteSpace === 'nowrap'), wrapperWidth:wrapper.clientWidth, tableWidth:wrapper.scrollWidth, overflowX:getComputedStyle(wrapper).overflowX, minWidth:parseFloat(getComputedStyle(document.getElementById('project-prs-table')).minWidth), sticky:[...document.querySelectorAll('#project-prs-table tr > :last-child')].every(cell => getComputedStyle(cell).position === 'sticky' && getComputedStyle(cell).right === '0px'), headerHidden:getComputedStyle(document.querySelector('#project-prs-table thead')).display === 'none', cardRows:rows.every(row => getComputedStyle(row).display === 'grid'), titles:[...document.querySelectorAll('.project-pr-title')].map(cell => ({whiteSpace:getComputedStyle(cell).whiteSpace, height:cell.getBoundingClientRect().height, lineHeight:parseFloat(getComputedStyle(cell).lineHeight), fits:cell.scrollWidth <= cell.clientWidth + 1, text:cell.textContent})), cardsFit:rows.every(row => {const rect=row.getBoundingClientRect(), wrap=wrapper.getBoundingClientRect();return rect.left >= wrap.left - 1 && rect.right <= wrap.right + 1;})};
    });
    assert.equal(geometry.overflow, false); assert(geometry.left >= 0 && geometry.right <= geometry.width + 0.5);
    assert(geometry.summaryHeight <= geometry.lineHeight + 1, 'Summary remains one line');
    assert(geometry.rowCounts.every(count => count === geometry.headers), 'Cards retain the same eleven-column table DOM');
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
    const fits = geometry.wrapperWidth >= 890;
    assert(geometry.rowHeights.every(height => height <= (fits ? 54 : 46)), 'Desktop rows stay within two text lines when fitted, otherwise one compact line: ' + JSON.stringify(geometry.rowHeights));
    assert.equal(geometry.aligned, true, 'Headers and cells share column positions');
    assert.equal(geometry.singleLine, !fits);
    assert.equal(geometry.overflowX, 'auto', 'Horizontal overflow belongs to the table wrapper');
    assert.equal(geometry.minWidth, 890, 'The desktop table minimum includes the action column');
    assert.equal(geometry.sticky, true, 'The last action header and cells stay pinned to the right');
    if (geometry.tableWidth > geometry.wrapperWidth) {
      const pinned = await page.locator('#project-prs-table-scroll').evaluate(node => {
        const box = node.getBoundingClientRect();
        return [...node.querySelectorAll('tr > :last-child')].every(cell => {
          const rect = cell.getBoundingClientRect();
          return rect.left >= box.left && Math.abs(rect.right - box.right) < 2;
        });
      });
      assert.equal(pinned, true, 'Actions stay visible before horizontal scrolling');
      const scroll = await page.locator('#project-prs-table-scroll').evaluate(node => {
        node.scrollLeft = node.scrollWidth;
        const lastHeader = node.querySelector('th:last-child').getBoundingClientRect(), lastCell = node.querySelector('td:last-child')?.getBoundingClientRect(), box = node.getBoundingClientRect();
        const result = {left:node.scrollLeft, headerVisible:lastHeader.left >= box.left && lastHeader.right <= box.right + 1, cellVisible:!lastCell || lastCell.left >= box.left && lastCell.right <= box.right + 1};
        node.scrollLeft = 0; return result;
      });
      assert(scroll.left > 0, 'The table can scroll horizontally without scrolling the page');
      assert.equal(scroll.headerVisible, true); assert.equal(scroll.cellVisible, true);
    }
  }
  async function panelWidth() { return page.locator('#project-prs-panel').evaluate(node => node.getBoundingClientRect().width); }
  async function widthLimit() {
    return page.evaluate(() => Math.max(320, Math.min(1600, innerWidth - document.querySelector('body > aside').getBoundingClientRect().width - 325)));
  }
  async function expectWidth(expected) {
    await page.waitForFunction(expected => Math.abs(document.getElementById('project-prs-panel').getBoundingClientRect().width - expected) < 1, expected);
    assert.equal(Number(await page.locator('#project-prs-resize').getAttribute('aria-valuenow')), Math.round(expected));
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
    await expectWidth(Math.min(560, await widthLimit()));
    assert.equal(await storedWidth(), null, 'Opening the default dock does not write a width preference');
    const initial = await panelWidth(); await dragResize(width - initial - 60);
    await expectWidth(Math.min(initial + 60, await widthLimit()));
    assert((await panelWidth()) > initial, 'Dragging the left edge left grows the dock');
    await separator.focus(); let previous = await panelWidth(); await page.keyboard.press('ArrowLeft'); await expectWidth(previous + 20);
    previous = await panelWidth(); await page.keyboard.press('ArrowRight'); await expectWidth(previous - 20);
    await page.keyboard.press('Home'); await expectWidth(Math.min(560, await widthLimit()));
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
    response=snapshot({items:[{...snapshot().items[0],title:'TASK-42 '+('A long linked pull request title with enough text to require several lines. '.repeat(7)).slice(0,490),title_links:[{text:'TASK-42',url:issueUrl}],author:'long-author-name',base:'feature/long-branch-name',review:'pending 12/20',my_review:'RE-REVIEW R2'}]});
    await refreshSnapshot();
    async function expectWrapping(expected) {
      await page.waitForFunction(expected=>{const node=document.querySelector('.project-pr-cell-content');return (getComputedStyle(node).webkitLineClamp==='2')===expected;},expected);
      const cells=await page.locator('#project-prs-items tr').first().locator('.project-pr-cell-content').evaluateAll(nodes=>nodes.map(node=>({height:node.getBoundingClientRect().height,line:parseFloat(getComputedStyle(node).lineHeight),scroll:node.scrollHeight,wrap:getComputedStyle(node).whiteSpace,clamp:getComputedStyle(node).webkitLineClamp})));
      if(expected){assert(cells.every(cell=>cell.height<=cell.line*2+1),'Every text cell is capped at two lines');assert(cells[0].height>cells[0].line,'Long title uses the second line');assert(cells[0].scroll>cells[0].height,'Longer content stays in DOM but is clamped');}
      else assert(cells.every(cell=>cell.wrap==='nowrap'),'Narrow table restores single-line cells');
      assert.equal(await page.locator('.project-pr-title a').textContent(),'TASK-42','Wrapping preserves producer title links');
    }
    await expectWrapping(true);
    await dragResize(2400-1000);await expectWidth(1000);
    const compactFit=await fitGeometry();assert(compactFit.scroll<=compactFit.available+1,'1000px pane fits the data and action columns');assert(compactFit.title>=100,'Title retains useful flexible width');
    await dragResize(2400-920);await expectWidth(920);
    const boundaryFit=await fitGeometry();assert(boundaryFit.available>=890);assert(boundaryFit.scroll<=boundaryFit.available+1,'The table fits when its wrapper reaches the 890px minimum');await expectWrapping(true);
    await dragResize(2400-890);await expectWidth(890);const narrowFit=await fitGeometry();assert(narrowFit.available<890);assert(narrowFit.scroll>narrowFit.available,'A wrapper below the table minimum retains local scrolling');await expectWrapping(false);
    await dragResize(0);await expectWidth(1600);await expectWrapping(true);
    response=beforeWrapping;await refreshSnapshot();
    await page.setViewportSize({width, height:900}); await expectWidth(await widthLimit());
    assert.equal(await storedWidth(), '1600', 'Viewport clamping does not replace the saved preference');
    await separator.focus(); await page.keyboard.press('Home'); await expectWidth(560);
    await page.keyboard.press('ArrowLeft'); await page.keyboard.press('ArrowLeft'); await page.keyboard.press('ArrowLeft'); await expectWidth(620);
    await page.setViewportSize({width:950, height:900}); await expectWidth(await widthLimit()); await noOverflow();
    assert.equal(await storedWidth(), '620', 'Narrow desktop clamps without changing the preferred width');
    await page.setViewportSize({width, height:900}); await expectWidth(620);
    await page.setViewportSize({width:950, height:900}); await expectWidth(await widthLimit());
    await separator.focus(); await page.keyboard.press('Home'); await expectWidth(Math.min(560, await widthLimit()));
    assert.equal(Number(await storedWidth()), Math.round(await widthLimit()), 'Home resets to 560 clamped to the available viewport');
    await page.setViewportSize({width, height:900});
    await separator.focus(); await page.keyboard.press('Home');
    for (let step = 0; step < 3; step++) await page.keyboard.press('ArrowLeft');
    await expectWidth(620); await noOverflow();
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
    assert.equal(await storedWidth(), '620', 'Opening at 901px preserves the preferred dock width');
    await page.setViewportSize({width, height:900});
    await page.waitForFunction(() => document.querySelector('body > aside').getBoundingClientRect().width === 560);
    await expectWidth(await widthLimit());
    assert.equal(await page.locator('body > aside').evaluate(node => node.getBoundingClientRect().width), 560, 'Widening restores the saved left sidebar width');
    assert((await page.locator('main').boundingBox()).width >= 319);
    assert.equal(await page.evaluate(() => localStorage.getItem('harken.sidebarWidth')), '560');
    assert.equal(await storedWidth(), '620');
    await close(); await sidebarHandle.focus(); await page.keyboard.press('Home');
    await open(); await expectWidth(620); await noOverflow();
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
    assert.equal(await page.locator('#mobile-tools-trigger').count(), 0, 'No composer More button');
    await open();
    assert.equal(await page.locator('#project-prs-items tr').count(), 1);
    assert.equal(await page.locator('.project-pr-title').textContent(), title);
    assert.equal(await page.locator('#project-prs-items img, #project-prs-items strong').count(), 0);
    assert.equal(await page.evaluate(() => Boolean(window.prInjected)), false);
    await tableColumns();
    await actionAvailability(false, 'An idle writable conversation enables actions for a valid open PR');
    await actionPresentation();
    assert.match(await page.locator('#project-prs-summary').textContent(), /1 PRs.*forge.example\/team\/project.*Updated: 2026-12-18T01:02:03Z/);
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
    assert.equal(await page.locator('#project-prs-items tr').count(), badUrls.length);
    await actionAvailability(true, 'Invalid PR URLs disable all actions without hiding their rows');
    const states = ['DRAFT', 'MERGED', 'UNKNOWN', 'UNRECOGNIZED', null];
    response = snapshot({items:states.map((state, index) => ({...snapshot().items[0], state, title:'Non-open fixture ' + index}))});
    await refreshSnapshot();
    assert.deepEqual(await page.locator('#project-prs-items tr').evaluateAll(rows => rows.map(row => row.cells[4].textContent)), ['DRAFT', 'MERGED', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN']);
    await actionAvailability(true, 'Draft, merged, and unknown PR states disable actions');
    response = snapshot({status:'stale', stale:true}); await refreshSnapshot();
    await actionAvailability(false, 'A valid open PR remains actionable in a stale snapshot');
    response = snapshot({items:[{...snapshot().items[0], state:'CLOSED'}], stale:true, status:'stale', truncated:true});
    await refreshSnapshot();
    assert.match(await page.locator('#project-prs-summary').textContent(), /1\+ PRs.*Stale/);
    assert.equal(await page.locator('#project-prs-items tr td').nth(4).textContent(), 'CLOSED');
    await actionAvailability(true, 'Closed PRs disable actions even when the snapshot is stale');
    assert.match(await page.locator('#project-prs-status').textContent(), /truncated/);
    response = snapshot({repository:null, status:'unmapped', items:[], updated_at:null, stale:true}); await refreshSnapshot();
    assert.match(await page.locator('#project-prs-status').textContent(), /No repository mapping/);
    assert.equal(await page.locator('#project-prs-items tr').count(), 0);
    response = snapshot({status:'unavailable', stale:true}); await refreshSnapshot();
    assert.match(await page.locator('#project-prs-status').textContent(), /last available snapshot/);
    assert.equal(await page.locator('#project-prs-items a').count(), 1);
    await actionAvailability(true, 'An unavailable snapshot retains safe links but disables actions');
    failSnapshot = true; await refreshSnapshot();
    assert.match(await page.locator('#project-prs-status').textContent(), /Snapshot unavailable/);
    assert.equal(await page.locator('#project-prs-items tr').count(), 0);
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
    assert.equal(await page.locator('#mobile-tools-trigger').count(), 0);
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
      await connect('other-fixture.example'); await choose(first); await open(); release();
      await refreshCore(); assert.doesNotMatch(await page.locator('#project-prs-items').textContent(), /LATE/); await close();
      // A same-endpoint reconnect must still advance the connection generation.
      await startHeld(); await page.evaluate(() => document.getElementById('disconnect-button').click());
      await page.waitForFunction(() => !desktopConnected); await connect('other-fixture.example'); await choose(first); await open(); release();
      await refreshCore(); assert.doesNotMatch(await page.locator('#project-prs-items').textContent(), /LATE/); await close();
    } else {
      await startHeld(); failThreads = true; await refreshCore();
      assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').isVisible(), false);
      failThreads = false; await refreshCore(); await open(); release(); await refreshCore();
      assert.doesNotMatch(await page.locator('#project-prs-items').textContent(), /LATE/); await close(); await draftUnchanged(draft);
    }
    response = snapshot({repository:'forge.example/' + 'long-owner'.repeat(16) + '/project', updated_at:'raw timestamp (timezone unknown)'.repeat(4), items:[{...snapshot().items[0], title:'Very long title '.repeat(100), ci:'Very long status '.repeat(100)}]});
    await open(); await noOverflow();
    assert.equal((await page.locator('.project-pr-title').textContent()).length, 500);
    response = snapshot({items:Array.from({length:101}, () => snapshot().items[0])}); await refreshSnapshot();
    assert.equal(await page.locator('#project-prs-items tr').count(), 100);
    assert.match(await page.locator('#project-prs-count').textContent(), /100\+ PRs/);
    assert.match(await page.locator('#project-prs-status').textContent(), /truncated/);
    await close();
    if(width>900){
      response=snapshot();projectSpecific=true;await page.locator('#prompt').fill(draft);
      assert.equal(await page.locator(width>900?'#project-prs-panel':'#project-prs-dialog').isVisible(),false,'Dock starts/ends hidden');
      await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>!projectPrsRequest);
      assert.match(await page.locator('#project-prs-repo').textContent(),/team\/project/);
      await expectWidth(620);
      await choose(second);await page.waitForFunction(()=>!projectPrsRequest);
      await expectWidth(620); assert.equal(await storedWidth(), '620', 'Project switching retains the preferred dock width');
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
      assert.equal(await storedWidth(), '620');
      assert.equal(requests.filter(value => value.startsWith('/api/project-prs?')).length, beforeReload, 'Reload does not fetch a hidden dock');
      await open(); await expectWidth(620); await noOverflow(); await close();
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
    for (const options of [{width:1280}, {width:320}, {width:390}, {native:true, width:1280}]) await scenario(browser, base, options);
  } finally { if (browser) await browser.close(); fs.rmSync(home, {recursive:true, force:true}); await new Promise(resolve => server.close(resolve)); }
})().catch(error => { console.error(error); process.exitCode = 1; });
