'use strict';
const assert = require('node:assert/strict');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fixture = require('./action-fixture.cjs');
const engine = process.env.HARKEN_BROWSER || 'chromium';
async function scenario(browser,width,native) {
  const {page,choose,errors,posts,unexpected} = await fixture(browser,width,native,id=>({id,role:'assistant',text:'Ready.'}));
  try {
    await page.waitForFunction(()=>!busy && threads.length===2);
    await choose('a'.repeat(64));
    const input=page.locator('#prompt');
    const caret=()=>input.evaluate(el=>el.selectionStart);
    const place=pos=>input.evaluate((el,p)=>el.setSelectionRange(p,p),pos);
    const previous='Previous';
    await page.evaluate(text=>rememberPrompt(selected,text),previous);
    const draft='line 1\nline 2\nline 3';
    const soft='word '.repeat(110)+'end';
    await input.fill(soft); await place(soft.length); await input.press('ArrowUp');
    assert.equal(await input.inputValue(),soft,'Up within wrapped text must not recall history');
    assert((await caret())<soft.length);
    await input.fill(draft); await place(17);
    for(const pos of [10,3]) {
      await input.press('ArrowUp'); assert.equal(await input.inputValue(),draft);
      assert.equal(await caret(),pos,'Move up exactly one row');
    }
    await input.press('ArrowUp'); assert.equal(await input.inputValue(),previous,'First row, not just position zero');
    await input.press('ArrowDown'); assert.equal(await input.inputValue(),draft); assert.equal(await caret(),draft.length);
    await place(3); await input.press('ArrowDown'); assert.equal(await caret(),10);
    await input.press('ArrowDown'); assert.equal(await caret(),17); assert.equal(await input.inputValue(),draft);
    // Compare the wrapped caret to the same engine's native movement with recall disabled.
    const wrapped='word '.repeat(110)+'end';
    await input.fill(wrapped); await place(wrapped.length);
    await page.evaluate(()=>promptHistories.set(selected,[]));
    const positions=[];
    for(let i=0;i<100 && await caret()>0;i++) {
      await input.press('ArrowUp'); const pos=await caret();
      if(!pos)break;
      positions.push(pos);
    }
    assert(positions.length>=2,'Fixture must wrap to at least three lines');
    await page.evaluate(text=>rememberPrompt(selected,text),previous);
    await place(wrapped.length);
    for(const pos of positions) {
      await input.press('ArrowUp'); assert.equal(await input.inputValue(),wrapped,'No history below first wrapped row');
      assert.equal(await caret(),pos,'Keep native wrapped-line movement');
    }
    await input.press('ArrowUp'); assert.equal(await input.inputValue(),previous,'Recall from first wrapped row');
    await input.press('ArrowDown'); assert.equal(await input.inputValue(),wrapped);
    await input.fill('one line'); await input.press('ArrowUp'); assert.equal(await input.inputValue(),previous);
    await input.press('ArrowDown'); assert.equal(await input.inputValue(),'one line');
    assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);assert.deepEqual(posts,[]);
    console.log('PASS',engine,width,native?'mock-native':'web','composer Up/Down and wrapped draft');
  } finally {await page.close();}
}
(async()=>{
  assert(['chromium','webkit'].includes(engine));
  const browser=await playwright[engine].launch({headless:true});
  try { for(const width of [320,390,430,1280]) await scenario(browser,width,false); await scenario(browser,1280,true); }
  finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
