'use strict';
const assert = require('node:assert/strict');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fixture = require('./action-fixture.cjs');
const engine = process.env.HARKEN_BROWSER || 'chromium';
assert(['chromium','webkit'].includes(engine));
const first = 'a'.repeat(64), other = 'b'.repeat(64);
const requestId = '00000000-0000-8000-8000-000000000001';
const suggestion = 'Check the small sample, then report the result.';
const step = (id, text = 'Ready.\n\nNext: '+suggestion) => ({id, role:'assistant', text});
const prompt = 'Proceed with the suggested next step in your preceding response.';
async function scenario(browser, width, native) {
  const phone = width < 600;
  const {page, state, choose, poll, holdRead, errors, posts, unexpected} = await fixture(browser,width,native,step,
    phone ? {userAgent:'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148'} : {});
  page.setDefaultTimeout(5000);
  const button = page.getByRole('button',{name:'Proceed',exact:true});
  const tap = target => phone ? target.tap() : target.click();
  const settled = () => page.waitForFunction(() => !resultCheck && !sending && !busy);
  const user = {id:'question',role:'user',text:'What now?'};
  await page.waitForFunction(() => !busy && threads.length === 2);
  await choose(first);
  state.messages = [user,step('one')]; await poll();
  assert.equal(await button.count(),0,'No finality evidence');
  state.data = {proceed_id:requestId}; await poll();
  assert.equal(await button.count(),1,'Completed Next paragraph');
  const strong = page.locator('article.assistant .markdown p:last-child strong').last();
  assert(await strong.isVisible()); assert.equal(await strong.innerText(),'Next:');
  assert(await button.isEnabled());
  const box = await button.boundingBox();
  assert(box && box.height >= 44 && box.x >= 0 && box.x + box.width <= width);
  if (phone) {
    await poll();
    const answer = page.locator('article[data-message-id="one"]');
    const line = answer.locator('.markdown p:last-child');
    assert.equal(await line.innerText(), 'Next: '+suggestion);
    assert.equal(await answer.locator('details, summary').count(), 0, 'No duplicate expandable Next preview');
    assert.equal(await button.getAttribute('title'), null);
    assert.equal(await answer.locator('.markdown + .proceed-action > button:only-child').count(), 1);
    const bounds = await line.boundingBox();
    assert(bounds && box.y >= bounds.y + bounds.height && box.y <= bounds.y + bounds.height + 24,
      'Proceed directly below the last line of the suggestion');
    assert.equal(posts.length,0);
  } else assert.equal(await button.getAttribute('title'),suggestion);
  await button.evaluate(b => b.click()); assert.equal(posts.length,0);
  // A button that appears, changes or disappears leaves the conversation alone.
  await page.evaluate(() => {
    window.keptRows = [...document.querySelectorAll('#messages article')];
    document.querySelector('article[data-message-id="one"] .read-aloud').focus();
    getSelection().selectAllChildren(document.querySelector('article[data-message-id="question"] .markdown'));
  });
  for (const [id, count] of [[null,0],[requestId,1],[requestId.replace(/1$/,'2'),1],[requestId,1]]) {
    state.data = id ? {proceed_id:id} : {}; await poll();
    assert.equal(await button.count(),count);
    if (id) {
      assert(await button.isEnabled()); assert.equal(await button.getAttribute('data-follow-up-id'),id);
      assert.equal(await page.locator('article[data-message-id="one"] .markdown + .proceed-action').count(),1);
      const shown = await button.boundingBox(), view = await page.locator('#messages').boundingBox();
      assert(shown.y + shown.height <= view.y + view.height + 1,'New button is in view while following');
    }
    assert.deepEqual(await page.evaluate(() => ({
      rows:keptRows.every((row, i) => row.isConnected && row === document.querySelectorAll('#messages article')[i]),
      selection:getSelection().toString().trim(), focus:document.activeElement.className})),
      {rows:true,selection:user.text,focus:'read-aloud'});
  }
  await page.evaluate(() => { getSelection().removeAllRanges(); document.activeElement.blur(); });
  // A stale offer must not make either display-only ending actionable.
  for (const [label, action] of [['Your turn:', 'Reload the page.'],
      ['Authorization required:', 'Reply restart to restart the service.']]) {
    for (const prefix of [label, `**${label}**`]) {
      state.messages = [user,step('one'),step('notice',`Ready.\n\n${prefix} ${action}`)];
      await poll();
      const paragraph = page.locator('[data-message-id="notice"] .markdown p:last-child');
      assert.equal(await paragraph.innerText(),`${label} ${action}`);
      assert(await paragraph.locator('strong').isVisible(),label);
      assert.equal(await paragraph.locator('strong').innerText(),label);
      assert.equal(await page.locator('.proceed-action').count(),0);
      assert.equal(await button.count(),0);
      state.messages = [user,step('mixed',`${prefix} ${action}\n\nNext: Test.`)];
      await poll(); assert.equal(await button.count(),0,'Conflicting follow-ups');
    }
  }
  assert.equal(posts.length,0);
  for (const text of ['> Next: Test','- Next: Test','```\nNext: Test','    Next: Test','`Next: Test`',
      'Text\nNext: Test','Next: A\n\nNext: B','Next: Test\n\nEnd','Next:  ', 'Next: <b>test</b>',
      '```harken-pr-review\n{}\n```\n\nNext: Test','**Status:** Checked\n\n**Next:** Approve.']) {
    state.messages = [user,step('one'),step('two',text)]; await poll(); assert.equal(await button.count(),0,text);
  }
  for (const last of [{...step('two'),role:'user'}, {...step('two'),harken_pr_interrupted:true},
      {...step('two'),harken_pr_origin:{}}, {...step('two'),kind:'command'}]) {
    state.messages = [user,last]; await poll(); assert.equal(await button.count(),0);
  }
  // The reply's closing lines decide, never the prompt that led to it.
  for (const [index, text] of ['/pr review 42','Review https://forge.example/team/project/pull/42 using the PR skill and a read-only subagent.'].entries()) {
    const prompt = {...user,id:'pr-'+index,text};
    state.messages = [prompt,step('pr-answer-'+index)]; await poll(); assert(await button.isEnabled(),text);
    state.messages = [prompt,step('pr-result-'+index,'**Status:** Review completed for [PR #42](https://forge.example/team/project/pull/42)\n\n**Next:** Approve.')];
    await poll(); assert.equal(await button.count(),0,'PR result');
  }
  state.messages = [{...user,id:'before-compact'},step('before-answer')];
  await poll(); assert(await button.isEnabled());
  state.messages = [step('waiting','Tests are running.'),step('compacted')]; await poll();
  assert(await button.isEnabled(),'No saved prompt needed');
  state.data = {proceed_id:requestId, final_response:'compacted'};
  await poll(); assert(await button.isVisible(),'Compacted turn retains Proceed');
  assert(await button.isEnabled());
  state.data.final_response = 'different'; await tap(button); await settled();
  assert.equal(posts.length,0,'Lost proof during preflight');
  state.messages = [step('update1','Inspecting.'),step('update2','Checking.'),
    step('queued-answer','## Findings\n\nThe CLI ended the turn.\n\nNext: Inspect the recorded event and test the fix.')];
  state.data = {proceed_id:requestId,final_response:'queued-answer'};
  await poll(); assert(await button.isVisible()); assert(await button.isEnabled());
  assert(await page.locator('article[data-message-id="queued-answer"]').getByRole('button',{name:'Proceed',exact:true}).isVisible());
  state.data = {final_response:'queued-answer'};
  await tap(button); await settled(); assert.equal(posts.length,0,'Lost queue proof must prevent submission');
  await poll(); assert.equal(await button.count(),0);
  state.data = {proceed_id:requestId};
  state.messages = [{...user,id:'new'},step('valid','**Next:** '+suggestion)];
  state.status = 'working'; await poll(); assert(await button.isDisabled());
  state.status = 'idle'; await poll(); assert(await button.isEnabled());
  if (!native) {
    await page.goto('https://fixture.invalid/?reload=1#token=fixture');
    await page.waitForFunction(() => !busy && threads.length === 2);
    await choose(first); assert(await button.isEnabled());
  }
  state.submission = {request_id:'other',thread:first,state:'accepted'};
  await poll(); assert(await button.isDisabled());
  state.submission.state = 'observed'; await poll(); assert(await button.isEnabled());
  state.messages = [{...user,id:'new'}, step('valid','Next: Changed.')];
  await tap(button); await settled(); assert.equal(posts.length,0);
  state.messages = [{...user,id:'last'},step('latest')]; await poll();
  state.messages = [step('latest')];
  state.data = {proceed_id:requestId, final_response:'latest'};
  await poll(); assert(await button.isEnabled());
  if (!native) {
    await page.goto('https://fixture.invalid/?compacted=1#token=fixture');
    await page.waitForFunction(() => !busy && threads.length === 2);
    await choose(first); assert(await button.isEnabled(),'No local prompt history needed');
    assert.equal(await page.locator('article.user').count(),0);
  }
  const navigation = holdRead(); await tap(button); await navigation.started;
  assert(await button.isDisabled()); await choose(other); navigation.release(); await settled();
  assert.equal(posts.length,0); await choose(first);
  const draft = page.locator('#prompt'); await draft.fill('Unsent draft');
  await page.evaluate(() => {
    const file = new File(['fixture'],'test.png',{type:'image/png'});
    screenshotDrafts.set(selected,{file,url:URL.createObjectURL(file),upload_id:'untouched'}); composer();
  });
  const double = holdRead(); await tap(button); await double.started;
  assert(await button.isDisabled()); const r = await button.boundingBox();
  await (phone ? page.touchscreen.tap(r.x+10,r.y+10) : page.mouse.click(r.x+10,r.y+10));
  double.release(); await settled(); await poll();
  assert.deepEqual(posts,[{thread:first,request_id:requestId,text:prompt}]);
  assert.equal(await button.count(),0); assert(await strong.isVisible());
  assert.equal(await draft.inputValue(),'Unsent draft');
  assert.equal(await page.evaluate(() => screenshotDrafts.get(selected)?.upload_id),'untouched');
  assert.equal(await page.evaluate(() => promptHistory(selected).length),0);
  await choose(other); await choose(first); assert.equal(await button.count(),0);
  state.messages.push({...user,id:'echo',text:prompt},step('more'));
  state.data = {proceed_id:requestId.slice(0,-1)+'2'}; state.uncertain = true;
  await poll(); await tap(button); await settled(); await poll(); await poll();
  assert.equal(posts.length,2); assert.equal(await button.count(),0);
  assert.equal(await draft.inputValue(),'Unsent draft');
  assert.deepEqual(errors,[]); assert.deepEqual(unexpected,[]);
  await page.close(); console.log('PASS:',engine,width,native?'native':'browser','Proceed, placement, scope, races and draft');
}
(async () => {
  const browser = await playwright[engine].launch({headless:true});
  try { for (const [width,native] of [[320,false],[390,false],[430,false],[1280,false],[1280,true]]) await scenario(browser,width,native); }
  finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode=1;});
