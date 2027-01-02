'use strict';
// Synthetic transcript and mocked transport only. Never restart a service.
const assert = require('node:assert/strict');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fixture = require('./action-fixture.cjs');
const engine = process.env.HARKEN_BROWSER || 'chromium';
const first='a'.repeat(64), other='b'.repeat(64), rid='00000000-0000-8000-8000-000000000001';
const line='Authorization required: Reply rhs to restart the Harken backend with its existing settings.';
const prompt='Restart only the existing Harken backend once with its current settings. Verify the intended changes and preserve authentication, state and native sessions. Stop if unsafe or unrelated changes would go live. Verify service and session continuity afterward.';
const answer=(id,text='Ready.\n\n'+line)=>({id,role:'assistant',text});
async function scenario(browser,width,native){
  const {page,state,choose,poll,holdRead,posts,errors,unexpected}=await fixture(browser,width,native,answer);
  page.setDefaultTimeout(5000);
  const ask={id:'ask',role:'user',text:'Are the local changes ready?'};
  const show=async (id,extra={})=>{state.messages=[ask,answer(id)];state.data={final_response:id,restart_id:rid,...extra};await poll();};
  const button=page.getByRole('button',{name:'Restart Harken Server',exact:true});
  const tap=node=>width<600?node.tap():node.click();
  const dialog=page.locator('#pr-confirm-dialog'),confirm=page.locator('#pr-confirm-accept');
  const settled=()=>page.waitForFunction(()=>!resultCheck&&!sending&&!busy);
  try {
    await page.waitForFunction(()=>!busy&&threads.length===2); await choose(first);
    await show('ready'); assert(await button.isVisible(),'Exact restart ending offers a button');
    assert.equal(await page.locator('.proceed-action').count(),0);
    assert.equal(await button.evaluate(b=>typeof b.sendProceed),'undefined');
    const rect=await button.boundingBox();assert(rect.height>=44&&rect.x>=0&&rect.x+rect.width<=width);
    await button.evaluate(b=>b.click());assert(await dialog.isHidden());
    for(const text of ['> '+line,'```\n'+line+'\n```','```\n\n'+line,'Next: Test.\n\n'+line,line+' Also publish.',line.replace('rhs','restart'),'Your turn: Reload.']){
      state.messages=[ask,answer('bad',text)];state.data={final_response:'bad',restart_id:rid};await poll();assert.equal(await button.count(),0,text);
    }
    for(const extra of [{read_only:true},{terminal_preview:true},{final_response:'wrong'},{restart_id:null,proceed_id:rid},{proceed_id:rid}]){
      await show('invalid',extra);assert.equal(await button.count(),0);
    }
    // A completed background task after compaction has no visible user row.
    state.messages=[answer('waiting','Tests are running.'),answer('finished')];
    state.data={final_response:'finished',restart_id:rid};await poll();assert(await button.isEnabled(),'No visible prompt needed');
    // A PR request or peer may have led here. The closing line decides.
    state.messages=[{...ask,id:'pr',text:'/pr review example'},answer('after-pr')];
    state.data={final_response:'after-pr',restart_id:rid};await poll();assert(await button.isEnabled(),'Prompt never hides it');
    await tap(button);assert(await dialog.isVisible());delete state.data.restart_id;
    await tap(confirm);await settled();assert.deepEqual(posts,[]);
    await show('check');state.status='working';await poll();assert(await button.isDisabled());state.status='idle';await poll();
    await tap(button);assert(await dialog.isVisible());assert.match(await dialog.innerText(),/Restart Harken Server/);
    assert((await dialog.innerText()).includes(prompt));assert(await page.locator('#pr-confirm-cancel').evaluate(b=>b===document.activeElement));
    await confirm.evaluate(b=>b.click());assert.equal(posts.length,0);assert(await dialog.isVisible());
    await poll();assert(await dialog.isVisible());
    await tap(page.locator('#pr-confirm-cancel'));await settled();assert.deepEqual(posts,[]);
    assert(await button.isEnabled());assert(await button.evaluate(b=>document.activeElement===b));
    await tap(button);state.messages=[ask,answer('gone','Not needed.')];state.data={};await poll();await dialog.waitFor({state:'hidden'});assert.deepEqual(posts,[]);
    await show('race');await tap(button);state.messages=[ask,answer('later','New answer')];await tap(confirm);await settled();assert.deepEqual(posts,[]);
    await show('navigate');await tap(button);const gate=holdRead();await tap(confirm);await gate.started;await choose(other);gate.release();await settled();assert.deepEqual(posts,[]);
    await choose(first);await show('final');const draft=page.locator('#prompt');await draft.fill('Unsent');
    await page.evaluate(()=>{const file=new File(['sample'],'test.png',{type:'image/png'});screenshotDrafts.set(selected,{file,url:URL.createObjectURL(file),upload_id:'keep'});composer();});
    await tap(button);state.uncertain=width===390;await tap(confirm);await settled();await poll();await poll();
    assert.deepEqual(posts,[{thread:first,request_id:rid,text:prompt}]);assert.equal(await button.count(),0);
    assert.equal(await draft.inputValue(),'Unsent');assert.equal(await page.evaluate(()=>screenshotDrafts.get(selected)?.upload_id),'keep');
    assert.deepEqual(await page.evaluate(()=>promptHistory(selected)),[]);assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
    console.log('PASS',engine,width,native?'mock-native':'web','restart offer, confirmation, stale results and no replay');
  } finally {await page.close();}
}
(async()=>{
  assert(['chromium','webkit'].includes(engine));const browser=await playwright[engine].launch({headless:true});
  try{for(const width of [320,390,430,1280])await scenario(browser,width,false);await scenario(browser,1280,true);}
  finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
