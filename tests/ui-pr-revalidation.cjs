'use strict';
// Local producer replacements, no forge calls or real CLI dispatch.
const assert = require('node:assert/strict');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fixture = require('./action-fixture.cjs');
const {waitForPrConfirmation} = require('./pr-confirmation.cjs');
const engine = process.env.HARKEN_BROWSER || 'chromium';
const repository = 'forge.example/team/project', url = `https://${repository}/pull/42`, head = 'a'.repeat(40);
async function scenario(browser,width,native) {
  const {page,state,choose,poll,errors,posts,unexpected} = await fixture(browser,width,native,id=>({id,role:'assistant',text:'Ready.'}));
  page.setDefaultTimeout(5000);
  let reads=0, hold;
  state.readPrs = async () => { reads++; const data=state.prs; if(hold) await hold(); return data; };
  const deliver = (id,status='ok',fields={}) => {
    const snapshot_id=id.repeat(64);
    state.revisions={'/fixture':[[snapshot_id,status]]};
    state.prs={repository,status,stale:status!=='ok',truncated:false,snapshot_id,ack_policy:'action',
      change_tracking:{generation:'b'.repeat(32),version:1},updated_at:new Date().toISOString(),
      items:[{number:42,url,title:'Synthetic',state:'OPEN',viewer_is_author:false,head_sha:head,...fields}]};
  };
  const tap = locator => width<600 ? locator.tap() : locator.click();
  const action = (id,kind) => page.locator(`[data-message-id="${id}"] [data-pr-action="${kind}"]`);
  const settled = () => page.waitForFunction(()=>!busy && !projectPrsRequest && [...conversationReviewViews.values()].every(v=>!v.loading));
  const refresh = async () => { await poll(); await settled(); };
  const pair = async (id,kind,outcome) => {
    const comments=kind==='show-comments', label=comments?'Show comments':kind==='review'?'Review':'Re-review';
    const next=comments?'Address reviewer comments.':outcome==='approve'?'Approve.':outcome==='nonblocking'?'Approve or request another round.':'Address blocking issues and request re-review.';
    const data={schema_version:1,url,number:42,kind,outcome,[comments?'head_sha':'reviewed_sha']:head};
    const text=`Checked evidence.\n\nStatus: ${label} completed for [PR #42](${url}): Synthetic\n\nNext: ${next}\n\n`+
      '```harken-pr-'+(comments?'comments':'review')+'\n'+JSON.stringify(data)+'\n```';
    return [{id:id+'-prompt',role:'user',text:await page.evaluate(([kind,url])=>projectPrActionPrompt(kind,url),[kind,url])},{id,role:'assistant',text}];
  };
  try {
    await page.waitForFunction(()=>!busy && threads.length===2);
    deliver('1','stale');
    state.messages=[{id:'question',role:'user',text:'What now?'},{id:'suggestion',role:'assistant',text:'Next: Check the sample.'}];
    state.data={proceed_id:'00000000-0000-8000-8000-000000000001'};
    await choose('a'.repeat(64)); await refresh();
    const appearance = button => button.evaluate(node => {
      const css=getComputedStyle(node);
      return [css.color,css.border,css.borderRadius,css.fontWeight,css.opacity,css.backgroundColor];
    });
    const proceed=page.locator('.proceed-action button:enabled');
    assert(await proceed.isVisible());
    const reference=await appearance(proceed);
    assert.equal(reference[0],'rgb(145, 223, 189)');
    state.data={}; deliver('0');
    const review=await pair('example','review','nonblocking');
    state.messages=review; await refresh();
    const controls=page.locator('[data-message-id="example"] [data-pr-action]');
    assert.deepEqual(await controls.allTextContents(),['Re-review','Post comments','Approve']);
    for(const button of await controls.all()) assert(await button.isEnabled());
    state.messages=review.slice(1); await refresh(); // retained prompt is no longer in the current read
    assert.equal(await controls.count(),3);
    for(const button of await controls.all()) {
      assert(await button.isVisible() && await button.isDisabled());
      assert.match(await button.getAttribute('aria-description'),/originating review request cannot be verified/);
      const disabled=await appearance(button);
      assert.equal(disabled[4],'0.5'); assert.notEqual(disabled[0],reference[0]);
    }
    state.messages=review; await refresh();
    for(const button of await controls.all()) {
      assert(await button.isVisible() && await button.isEnabled());
      assert.deepEqual(await appearance(button),reference,'Enabled review action should look like Proceed');
    }
    await choose('b'.repeat(64));
    deliver('1','stale'); state.messages=await pair('old','review','approve');
    await choose('a'.repeat(64)); await refresh(); await page.locator('#prompt').fill('Unsent draft');
    const old=action('old','approve'); assert(await old.isDisabled());
    assert.match(await page.locator('[data-message-id="old"] .conversation-pr-actions').innerText(),/fresh complete/);
    const before=reads; deliver('2');
    await tap(page.locator('#project-prs-toggle')); await settled();
    await tap(page.locator('#project-prs-close'));
    assert(await old.isEnabled(),'A fresh panel read must repair the unchanged conversation');
    await refresh(); await refresh(); assert.equal(reads,before+1,'Reuse the exact panel read, including on the next poll');
    await tap(old); await waitForPrConfirmation(page);
    deliver('3','ok',{head_sha:'c'.repeat(40)}); await refresh();
    assert(await old.isDisabled(),'Head movement must invalidate the saved action without a new message');
    assert(await page.locator('#pr-confirm-dialog').isHidden()); assert.deepEqual(posts,[]);
    assert.match(await page.locator('[data-message-id="old"] .conversation-pr-actions').innerText(),/head/);
    deliver('4','ok',{viewer_is_author:null}); await refresh();
    assert(await old.isDisabled()); assert.match(await page.locator('[data-message-id="old"] .conversation-pr-actions').innerText(),/ownership/);
    deliver('5'); state.messages.push(...await pair('new','rereview','changes')); await refresh();
    const post=action('new','post'); assert(await old.isDisabled()); assert(await post.isEnabled());
    assert(await action('new','approve').isDisabled());
    const result=page.locator('[data-message-id="new"]');
    assert.match(await result.locator('.markdown').innerText(),/Next: Address blocking issues and request re-review\./);
    assert.equal(await result.locator('.conversation-pr-actions .conversation-pr-action-status:visible').count(),0,'No redundant verdict above the buttons');
    assert.match(await action('new','approve').getAttribute('title'),/does not recommend approval/);
    assert.match(await action('new','approve').getAttribute('aria-description'),/does not recommend approval/);
    const stable=reads; await refresh(); assert.equal(reads,stable);
    deliver('5','stale'); await refresh(); assert(await post.isDisabled(),'Expiry can change without a file replacement');
    let release, started;
    const waiting=new Promise(resolve=>started=resolve);
    hold=()=>{hold=null;started();return new Promise(resolve=>release=resolve);};
    deliver('6'); await poll(); await waiting; assert(await post.isDisabled());
    deliver('7','ok',{head_sha:'d'.repeat(40)});
    await tap(page.locator('#project-prs-toggle')); await page.waitForFunction(()=>!projectPrsRequest);
    await tap(page.locator('#project-prs-close')); release(); await refresh();
    assert(await post.isDisabled(),'Late older read cannot re-enable a changed head');
    deliver('8'); await refresh(); assert(await post.isEnabled()); assert(await old.isDisabled());
    deliver('9'); await refresh(); assert.equal(await post.evaluate(b=>b.prContext.prAction.snapshot_id),'9'.repeat(64));
    await tap(post); const dialog=await waitForPrConfirmation(page); assert.deepEqual(posts,[]); await dialog.dismiss();
    assert.deepEqual(posts,[]); assert.equal(await page.locator('#prompt').inputValue(),'Unsent draft');
    deliver('a','ok',{viewer_is_author:true,review:'Approved',base:'main',author:'contributor',
      next_step:{label:'Address comments',role:'mine',head_sha:head,needs_me:true,detail:'Verified outstanding feedback.',secondary:[]},
      next_step_expires_at:Math.floor(Date.now()/1000)+300});
    state.messages.push(...await pair('comments','show-comments','comments')); await refresh();
    assert(await action('comments','address-comments').isEnabled());
    await tap(page.locator('#project-prs-toggle')); await settled();
    assert.equal(await page.locator('td[data-label=Review]').textContent(),'Approved');
    assert.match(await page.locator('.project-my-review-toggle').innerText(),/Address comments/);
    assert(await page.locator('#project-prs-items [data-pr-action=address-comments]').isEnabled());
    const address = page.locator('#project-prs-items [data-pr-action=address-comments]');
    assert.deepEqual(await appearance(address),reference,'Enabled PR panel action should look like Proceed');
    // A brief outage disables the open rows. The same export makes them current again.
    const panelStatus=page.locator('#project-prs-status'), panelText=await panelStatus.textContent();
    const exported=state.revisions, current=state.prs;
    state.revisions={'/fixture':[['a'.repeat(64),'unavailable']]};
    state.prs={...current,status:'unavailable',stale:true}; await poll();
    assert(await address.isDisabled(),'An unavailable snapshot disables open rows');
    assert.match(await panelStatus.innerText(),/Refresh/);
    state.revisions=exported; state.prs=current; await refresh();
    assert(await address.isEnabled(),'The unchanged snapshot needs no manual Refresh');
    assert.equal(await panelStatus.textContent(),panelText);
    // Removing this project's mapping while others remain is a change, not a missing
    // capability. Without tracking the server has no snapshot pin to reject either.
    const {ack_policy,change_tracking,...untracked}=current; state.prs=untracked;
    await tap(page.locator('#project-prs-refresh')); await settled();
    assert(await address.isEnabled()); assert.equal(await address.evaluate(b=>b.prContext.prAction),null);
    await tap(page.locator('#project-prs-items [data-pr-action=commit-push]')); await waitForPrConfirmation(page);
    state.revisions={'/other':[['1'.repeat(64),'ok']]};
    state.prs={repository:null,items:[],recently_merged:[],updated_at:null,stale:true,status:'unmapped',truncated:false};
    await refresh();
    assert(await address.isDisabled(),'A removed mapping disables open rows');
    assert(await page.locator('#pr-confirm-dialog').isHidden(),'A removed mapping cancels pending consent');
    assert.match(await panelStatus.innerText(),/Refresh/); assert.deepEqual(posts,[]);
    assert(await action('comments','address-comments').isDisabled());
    const unmappedReads=reads; await refresh(); assert.equal(reads,unmappedReads,'An unmapped project is not read on every poll');
    await tap(page.locator('#project-prs-refresh')); await settled(); await refresh();
    assert.equal(await panelStatus.textContent(),'No repository mapping for this project.');
    state.revisions=exported; state.prs=current;
    await poll(); await tap(page.locator('#project-prs-refresh')); await settled();
    assert(await address.isEnabled(),'A restored mapping works again after Refresh');
    // A listing that repeats the current revision still outranks an older slow read.
    for(const panel of [true,false]) {
      deliver('f','ok',{viewer_is_author:true}); await refresh();
      const fresh=[state.revisions,state.prs];
      deliver('0','ok',{viewer_is_author:true}); const stale=state.prs;
      [state.revisions,state.prs]=fresh;
      if(panel) {
        await tap(page.locator('#project-prs-refresh')); await settled();
        state.prs=stale;
      } else {
        await tap(page.locator('#project-prs-close'));
        deliver('2','ok',{viewer_is_author:true}); fresh.splice(0,2,state.revisions,state.prs); state.prs=stale;
      }
      let free, begun; const began=new Promise(resolve=>begun=resolve);
      hold=()=>{hold=null;begun();return new Promise(resolve=>free=resolve);};
      if(panel) await tap(page.locator('#project-prs-refresh')); else await poll();
      await began; state.prs=fresh[1]; await poll();
      const held=await page.evaluate(()=>projectPrRevision); free(); await settled();
      assert.equal(await page.evaluate(()=>projectPrRevision),held,'A late older read cannot restore its revision');
      if(panel) { assert(await address.isDisabled()); assert.match(await panelStatus.innerText(),/Refresh/); }
      else assert(await action('comments','address-comments').isDisabled(),'Older evidence is not shown as current');
      await refresh();
      if(!panel) {
        assert(await action('comments','address-comments').isEnabled(),'The next poll recovers');
        assert.equal(await action('comments','address-comments').evaluate(b=>b.prContext.prAction.snapshot_id),'2'.repeat(64));
        await tap(page.locator('#project-prs-toggle')); await settled();
      }
    }
    state.revisions=exported; state.prs=current; await refresh();
    await tap(page.locator('#project-prs-refresh')); await settled(); assert(await address.isEnabled());
    const panelReads=reads;
    deliver('b','ok',{viewer_is_author:null}); await refresh();
    assert(await address.isDisabled(),'An older open panel cannot dispatch against a replaced export');
    assert.match(await page.locator('#project-prs-status').innerText(),/Refresh/);
    assert.equal(reads,panelReads+1,'Recheck saved results once without reloading open rows');
    await tap(page.locator('#project-prs-refresh')); await settled();
    assert.match(await page.locator('.project-pr-actions').innerText(),/ownership is unknown/);
    await tap(page.locator('#project-prs-close')); assert(await action('comments','address-comments').isDisabled());
    state.messages.push({id:'plain',role:'user',text:'Please fix the catalog.'},{id:'chat',role:'assistant',text:'Fixed locally. Tests passed.'});
    await refresh(); assert.equal(await page.locator('[data-message-id="chat"] [data-pr-action]').count(),0);
    assert.deepEqual(posts,[]);
    const acks=[];
    state.ack = body => {
      acks.push(body);
      return {repository,number:42,ack_policy:'action',change_tracking:state.prs.change_tracking,handled_version:1,update_unseen:false};
    };
    deliver('c'); state.messages.push(...await pair('latest','rereview','approve')); await refresh();
    const latest=action('latest','approve'); assert(await latest.isEnabled()); assert(await old.isDisabled());
    deliver('d'); await refresh(); await tap(latest); const confirmation=await waitForPrConfirmation(page);
    assert.deepEqual(posts,[]); await confirmation.accept(); await page.waitForFunction(()=>!sending); await refresh();
    assert.equal(posts.length,1); assert.equal(acks.length,1);
    assert.equal(acks[0].request_id,posts[0].request_id); assert.equal(acks[0].snapshot_id,'d'.repeat(64));
    assert.equal((native?posts[0].prAction:posts[0].pr_action).snapshot_id,'d'.repeat(64));
    assert(posts[0].text.includes(head)); assert.equal(await page.locator('#prompt').inputValue(),'Unsent draft');
    deliver('e'); await refresh(); assert(await latest.isDisabled(),'A new export must not replay a forwarded request');
    assert.equal(posts.length,1); assert.equal(acks.length,1);
    assert.deepEqual(errors,[]); assert.deepEqual(unexpected,[]);
    console.log('PASS',engine,width,native?'mock native':'web','saved action revalidation and approval with feedback');
  } finally { await page.close(); }
}
(async()=>{
  assert(['chromium','webkit'].includes(engine)); const browser=await playwright[engine].launch({headless:true});
  try { for(const width of [320,390,430,1280]) await scenario(browser,width,false); await scenario(browser,1280,true); }
  finally { await browser.close(); }
})().catch(err=>{console.error(err);process.exitCode=1;});
