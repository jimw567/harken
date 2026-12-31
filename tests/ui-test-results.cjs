'use strict';
// All browser and native requests terminate in this fixture. No server or agent is used.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const actionFixture = require('./action-fixture.cjs');
const first = 'a'.repeat(64), other = 'b'.repeat(64);
const prompt = 'Reply **PASS** or **FAIL**.';
const step = (id, text = 'Check the visible label.\n\n' + prompt) => ({id, role:'assistant', text});

async function scenario(browser, width, native) {
  const phone = width < 600;
  const {page, state, choose, poll, holdRead, errors, posts, unexpected} = await actionFixture(browser, width, native, step);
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
    state.messages = [step('one'),step('negative',text)]; await poll(); assert.equal(await buttons.count(),0,text);
  }
  for (const role of ['user','system']) {
    state.messages = [step('one'),{...step('different'),role}]; await poll(); assert.equal(await buttons.count(),0);
  }
  state.messages = [step('one'),step('two','Check the screen.\n\nReply PASS or FAIL.')]; await poll();
  assert.equal(await buttons.count(),1);
  state.status = 'working'; await poll(); assert(await pass.isDisabled()); state.status = 'idle'; await poll();
  // Change the same message on the server between the display poll and the tap.
  state.messages = [step('two','Changed step.\n\n'+prompt)]; await tap(pass); await settled(); assert.equal(posts.length,0);
  state.messages = [step('switch')]; await poll();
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
  state.messages = [step('switch'),{id:'manual',role:'user',text:'Manual reply'},step('report')]; await poll();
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
  state.messages = [...state.messages,{id:'answer',role:'user',text:'PASS'},step('next')]; await poll();
  state.uncertain = true; await tap(fail); await settled(); await poll();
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
