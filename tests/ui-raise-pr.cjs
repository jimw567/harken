'use strict';
// All requests end at the synthetic fixture. No publication or live CLI.
const assert = require('node:assert/strict');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fixture = require('./action-fixture.cjs');
const engine = process.env.HARKEN_BROWSER || 'chromium';
const first='a'.repeat(64), other='b'.repeat(64), rid='00000000-0000-8000-8000-000000000005';
const line='Authorization required: Reply "raise PR" to commit, push and raise the prepared PR against the specified fork using the PR skill.';
const scope='PR scope: forge.example/dev/sample:feature/work -> forge.example/team/sample:main';
const offer=scope+'\n\n'+line;
const answer=(id,text=offer)=>({id,role:'assistant',text});
async function scenario(browser,width,native){
  const {page,state,choose,poll,holdRead,posts,errors,unexpected}=await fixture(browser,width,native,answer);
  page.setDefaultTimeout(5000);
  const ask={id:'ask',role:'user',text:'Prepare the change for review.'};
  const show=async(id,text=offer,extra={})=>{state.messages=[ask,answer(id,text)];state.data={final_response:id,raise_pr_id:rid,...extra};await poll();};
  const button=page.getByRole('button',{name:'Raise PR',exact:true});
  const tap=node=>width<600?node.tap():node.click();
  const dialog=page.locator('#pr-confirm-dialog'),confirm=page.locator('#pr-confirm-accept');
  const settled=()=>page.waitForFunction(()=>!resultCheck&&!sending&&!busy);
  try {
    await page.waitForFunction(()=>!busy&&threads.length===2);await choose(first);
    await show('ready','Prepared.\n\n'+offer);assert(await button.isVisible(),'Current scoped offer shows Raise PR');
    assert.equal(await page.locator('.proceed-action,.restart-action').count(),0);
    assert.equal(await button.evaluate(b=>typeof b.sendProceed),'undefined');
    const rect=await button.boundingBox();assert(rect.height>=44&&rect.x>=0&&rect.x+rect.width<=width);
    await button.evaluate(b=>b.click());assert(await dialog.isHidden());
    for(const text of [line,'Please raise PR.',scope,'> '+offer,'```\n\n'+offer,'```\n'+offer+'\n```',
        'Next: Publish.\n\n'+offer,offer+' And merge.',offer.replace(':main',':../bad'),scope+'\n\n'+offer,
        'Status: Ready.\n\n'+offer,offer.replace('forge.example/team','elsewhere.example/team'),
        offer.replace('feature/work','feature/.hidden'),offer.replace('feature/work','work.lock'),
        offer.replace('"raise PR"','"Proceed"'),offer.replace('team/sample:main','dev/sample:feature/work')]){
      await show('invalid',text);assert.equal(await button.count(),0,text);
    }
    for(const extra of [{read_only:true},{terminal_preview:true},{final_response:'wrong'},{raise_pr_id:null},{restart_id:rid},{proceed_id:rid}]){
      await show('invalid',offer,extra);assert.equal(await button.count(),0);
    }
    state.messages=[{...ask,text:'/pr review example'},answer('workflow')];
    state.data={final_response:'workflow',raise_pr_id:rid};await poll();assert(await button.isEnabled(),'Prompt never hides it');
    const waiting=answer('waiting','Tests are running.');
    state.messages=[waiting,answer('finished')];
    state.data={final_response:'finished',raise_pr_id:rid};
    await poll();assert(await button.isEnabled());await tap(button);assert(await dialog.isVisible());
    delete state.data.raise_pr_id;await tap(confirm);await settled();assert.deepEqual(posts,[]);
    await show('check');state.status='working';await poll();assert(await button.isDisabled());state.status='idle';await poll();
    await tap(button);assert(await dialog.isVisible());const message=await dialog.innerText();
    assert(message.includes(scope));assert.match(message,/commit, push and raise/i);assert(message.includes('/pr raise'));
    assert(await page.locator('#pr-confirm-cancel').evaluate(b=>b===document.activeElement));
    await confirm.evaluate(b=>b.click());assert(await dialog.isVisible());await tap(page.locator('#pr-confirm-cancel'));await settled();
    await show('long',offer.replace('feature/work','feature/'+'x'.repeat(192)));await tap(button);
    assert(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1&&d.getBoundingClientRect().right<=innerWidth));
    assert((await dialog.innerText()).includes('feature/'+'x'.repeat(192)));
    state.thread={project:'/different'};await tap(confirm);await settled();assert.deepEqual(posts,[]);
    state.thread={project:'/fixture'};await show('before-update');await tap(button);
    await show('updated',offer.replace(':main',':release'));await dialog.waitFor({state:'hidden'});
    await tap(button);state.messages=[ask,answer('updated')];await tap(confirm);await settled();assert.deepEqual(posts,[]);
    await show('navigate');await tap(button);const gate=holdRead();await tap(confirm);await gate.started;await choose(other);gate.release();await settled();assert.deepEqual(posts,[]);
    await choose(first);await show('final');const draft=page.locator('#prompt');await draft.fill('Unsent');
    await page.evaluate(()=>{const file=new File(['sample'],'test.png',{type:'image/png'});screenshotDrafts.set(selected,{file,url:URL.createObjectURL(file),upload_id:'keep'});composer();});
    await tap(button);state.uncertain=width===390;
    if(width<600)await tap(confirm);else await confirm.dblclick();
    await settled();await poll();await poll();
    assert.deepEqual(posts,[{thread:first,request_id:rid,text:'raise PR'}]);assert.equal(await button.count(),0);
    assert.equal(await draft.inputValue(),'Unsent');assert.equal(await page.evaluate(()=>screenshotDrafts.get(selected)?.upload_id),'keep');
    assert.deepEqual(await page.evaluate(()=>promptHistory(selected)),[]);assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
    console.log('PASS',engine,width,native?'mock-native':'web','scoped Raise PR, cancel, stale turn and no replay');
  } finally {await page.close();}
}
(async()=>{
  assert(['chromium','webkit'].includes(engine));const browser=await playwright[engine].launch();
  try{for(const width of [320,390,430,1280])await scenario(browser,width,false);await scenario(browser,1280,true);}
  finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
