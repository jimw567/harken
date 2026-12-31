'use strict';
// Synthetic connector responses only; both browser and desktop calls end in the fixture.
const assert = require('node:assert/strict');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fixture = require('./action-fixture.cjs');
const engine = process.env.HARKEN_BROWSER || 'chromium';
assert(['chromium','webkit'].includes(engine));
const repo = 'forge.example/team/project', head = 'a'.repeat(40);
function section(repository, items) {
  return {repository, items, updated_at:new Date(Date.now()-1000).toISOString(), status:'ok', stale:false, truncated:false};
}
function item(number, role, label, needed, repository = repo) {
  const row = {number, url:`https://${repository}/pull/${number}`, title:'Release candidate', base:'release/topic',
    author:'contributor', state:'OPEN', viewer_is_author:role==='mine', head_sha:head, created:'12-15', updated:'12-18',
    review:'Changes requested', ci:'PASS', my_review:'REPLIED 1/2 R2', my_review_tooltip:'Last reviewed 2026-12-24 01:01 UTC.'};
  if (role==='reviewing') row.viewer_is_reviewer = true;
  if (label) Object.assign(row, {next_step_expires_at:Math.floor(Date.now()/1000)+300,
    next_step:{role, label, needs_me:needed, head_sha:head, secondary:['Check CI'], detail:'Verified <b>change</b>.'}});
  return row;
}
async function scenario(browser, width, native) {
  const phone = width < 600;
  const {page,state,choose,poll,errors,posts,unexpected} = await fixture(browser,width,native,id=>({id,role:'assistant',text:'Ready.'}),
    phone ? {userAgent:'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148'} : {});
  page.setDefaultTimeout(5000);
  const tap = node => phone ? node.tap() : node.click();
  const select = name => tap(page.locator('#project-prs-filters').getByRole('button',{name,exact:true}));
  const rows = page.locator('.project-pr-data-row:visible');
  const visible = () => rows.evaluateAll(nodes=>nodes.map(n=>Number(n.dataset.prNumber)));
  const refresh = async () => { await tap(page.locator('#project-prs-refresh')); await page.waitForFunction(()=>!projectPrsRequest); };
  const checked = Date.now()-1000;
  const own = {...item(7,'mine','Ready to merge on GitHub',true), updated_fields:['my_review','ci'], attention_fields:['my_review'],
    merge_readiness:{state:'UNKNOWN',head_sha:head,checked_at:new Date(checked).toISOString(),
      expires_at:new Date(checked+900000).toISOString(),reasons:['Readiness collection budget exhausted.'],
      executor:{state:'UNKNOWN',reasons:['Submission support was not assessed.']}}};
  const draft = {...own,number:4,url:`https://${repo}/pull/4`,state:'DRAFT'};
  const other = 'forge.example/team/second';
  const second = item(7,'reviewing',null,false,other);
  state.prs = {repositories:[section(repo,[own,item(6,'reviewing','Re-review R2',true),item(5,'mine','Awaiting CI',false),draft,
    {...item(3,'other','Wrong head',true),head_sha:'b'.repeat(40)},item(2,'other')]),section(other,[second])]};
  await page.waitForFunction(()=>!busy && threads.length===2);
  await choose('a'.repeat(64)); await poll(); await page.locator('#prompt').fill('Unsent draft');
  await tap(page.locator('#project-prs-toggle')); await page.waitForFunction(()=>!projectPrsRequest);
  assert.deepEqual(await page.locator('#project-prs-table th').allTextContents(),['PR','Title','Author','Base','State','Review','CI','Next Step','Updated']);
  assert.deepEqual(await visible(),[7,6,5,4,3,2,7]);
  const merge = page.locator('[data-pr-number="7"] + tr [data-pr-action="merge"]').first();
  assert(await merge.isVisible() && await merge.isDisabled());
  assert((await merge.getAttribute('aria-description')).includes('Readiness collection budget exhausted.'));
  const actionRow = page.locator('[data-pr-number="7"] + tr').first();
  assert.equal(await actionRow.locator('.project-pr-readiness,.project-pr-merge-reason').count(),0,
    'Next Step is the only recommendation; merge evidence belongs on the Merge control');
  assert.doesNotMatch(await actionRow.textContent(),/Merge: unknown|Executor: unknown|budget exhausted|Submission support was not assessed/);
  const steps = rows.locator('[data-label="Next Step"]');
  assert.deepEqual(await steps.allTextContents(),['Ready to merge on GitHub','Re-review R2','Awaiting CI','-','-','-','-']);
  assert.equal(await rows.first().locator('[data-label=Review]').textContent(),'Changes requested');
  assert.equal(await rows.first().locator('.project-field-updated').count(),1);
  assert.equal(await steps.first().locator('.project-field-updated').count(),1);
  assert.equal(await rows.nth(3).locator('.project-field-updated').count(),0);
  assert.equal(await page.locator('[data-pr-number="4"] + tr [data-pr-action]').count(),0);
  assert.equal(await rows.nth(3).locator('[data-label=State]').textContent(),'DRAFT');
  assert.equal(await rows.first().locator('[data-label=Base]').textContent(),'release/topic');
  const toggle = steps.first().locator('button'); await tap(toggle);
  const details = page.locator('.project-my-review-explanation:visible');
  const text = await details.innerText();
  for(const expected of ['Created: 12-15','REPLIED 1/2 R2','Verified <b>change</b>.','Check CI','Last reviewed']) assert(text.includes(expected));
  assert(!text.includes('01:01 UTC')); assert.equal(await details.locator('b').count(),0);
  assert(await page.locator('.project-prs-body').evaluate(n=>n.scrollWidth<=n.clientWidth+1));
  await select('Reviewing'); assert.deepEqual(await visible(),[6,7]);
  assert.equal(await page.locator('.project-pr-action-row:visible').count(),2);
  await select('Mine'); assert.deepEqual(await visible(),[7,5,4]); assert(await details.isVisible());
  await select('Needs Me'); assert.deepEqual(await visible(),[7,6]);
  await refresh(); assert.deepEqual(await visible(),[7,6]);
  await tap(toggle); assert(await details.isVisible());
  const advance = (own.next_step_expires_at+1)*1000;
  await page.evaluate(at=>{const now=Date.now; Date.now=()=>at;
    try { document.dispatchEvent(new Event('visibilitychange')); } finally { Date.now=now; }
  },advance);
  assert.deepEqual(await visible(),[]); await select('All');
  assert.equal(await steps.first().locator('.project-field-updated').count(),0,'Expired personal turn loses its alert');
  assert.equal(await steps.first().textContent(),'-'); assert(!await page.locator('#project-prs-items').innerText().then(t=>t.includes('Verified <b>change')));
  state.prs = {...section(repo,[own]),stale:true,status:'stale'}; own.next_step_expires_at+=400;
  await refresh(); assert.equal(await steps.first().textContent(),'-');
  const cleanup = {...item(7,'mine','Resolve conversations',true),review:'Approved',
    review_resolution:{head_sha:head,review_decision:'APPROVED',complete:true,unresolved:1,outdated:0,can_resolve:true,required:false}};
  state.prs = section(repo,[cleanup]);
  await refresh();
  assert.equal(await steps.first().textContent(),'Resolve conversations');
  assert.equal(await actionRow.locator('.project-pr-resolution').count(),0);
  assert.doesNotMatch(await actionRow.innerText(),/1 unresolved|Resolution: optional/);
  assert(await actionRow.locator('[data-pr-action="resolve-comments"]').isEnabled());
  await tap(page.locator('#project-prs-close')); assert.equal(await page.locator('#prompt').inputValue(),'Unsent draft');
  assert.deepEqual([errors,posts,unexpected],[[],[],[]]); await page.close();
  console.log('PASS',engine,width,native?'mock desktop':'browser');
}
(async()=>{
  const browser=await playwright[engine].launch({headless:true});
  try { for(const [width,native] of [[320,false],[390,false],[430,false],[1280,false],[1280,true]]) await scenario(browser,width,native); }
  finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
