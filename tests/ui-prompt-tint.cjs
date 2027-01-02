'use strict';
const assert = require('node:assert/strict');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fixture = require('./action-fixture.cjs');
const engine = process.env.HARKEN_BROWSER || 'chromium';
const answer = id => ({id,role:'assistant',text:'A separate reply.'});
function luminance(color) {
  const channels = color.match(/\d+/g).slice(0,3).map(v => v/255)
    .map(v => v<=0.04045 ? v/12.92 : ((v+0.055)/1.055)**2.4);
  return channels.reduce((sum,v,i)=>sum+v*[0.2126,0.7152,0.0722][i],0);
}
async function scenario(browser,width,native) {
  const {page,state,choose,errors,unexpected,posts} = await fixture(browser,width,native,answer);
  try {
    state.messages=[{id:'ask',role:'user',timestamp:'2026-01-01T00:00:00Z',silent_turn:true,
      text:'Question with [link](https://example.invalid) and `code`.\n\n> Quote\n\n| Key | Value |\n| --- | --- |\n| A | B |\n\n```\nexample\n```'},answer('reply')];
    await page.waitForFunction(()=>!busy&&threads.length===2);await choose('a'.repeat(64));
    const box=page.locator('#messages article.user');await box.waitFor();
    const controls=()=>page.evaluate(()=>['#messages article.assistant','.composer','#prompt'].map(selector=>{
      const style=getComputedStyle(document.querySelector(selector));return [style.background,style.color];
    }));
    const original=await controls();
    for(const [scheme,bg] of [['light','rgb(232, 244, 255)'],['dark','rgb(34, 53, 75)']]) {
      await page.emulateMedia({colorScheme:scheme});
      const color=await box.evaluate(n=>getComputedStyle(n).backgroundColor);
      assert.equal(color,bg);assert.deepEqual(await controls(),original);
      for(const selector of ['.role','time','p','a','blockquote','th','td','p code','pre code','.silent-turn']) {
        const el=box.locator(selector).first();assert(await el.isVisible(),selector);
        const [fg,back]=await el.evaluate(n=>{
          let parent=n;while(parent&&getComputedStyle(parent).backgroundColor==='rgba(0, 0, 0, 0)')parent=parent.parentElement;
          return [getComputedStyle(n).color,getComputedStyle(parent).backgroundColor];
        });
        const [low,high]=[luminance(fg),luminance(back)].sort((a,b)=>a-b);
        assert((high+0.05)/(low+0.05)>=4.5,`${scheme} ${selector}: ${fg} on ${back}`);
      }
    }
    assert.deepEqual([...errors,...unexpected,...posts],[]);console.log('PASS',engine,width,native?'mock-native':'web','light and dark prompt contrast');
  } finally {await page.close();}
}
(async()=>{
  assert(['chromium','webkit'].includes(engine));const browser=await playwright[engine].launch();
  try{for(const width of [320,390,430,1280])await scenario(browser,width,false);await scenario(browser,1280,true);}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
