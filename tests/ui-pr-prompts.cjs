'use strict';
// Exercise the actual Markdown transcript, not just the text sent to the CLI.
const assert = require('node:assert/strict');
const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fixture = require('./action-fixture.cjs');
const engine = process.env.HARKEN_BROWSER || 'chromium';
const url = 'https://forge.example/team/project/pull/42';

async function scenario(browser,width,native) {
  const {page,state,choose,poll,errors,posts,unexpected} = await fixture(browser,width,native,id=>({id,role:'assistant',text:'Ready.'}));
  try {
    await page.waitForFunction(()=>!busy && threads.length===2);
    const head = 'a'.repeat(64), base = 'b'.repeat(64);
    const prompts = await page.evaluate(({url,head,base})=>{
      const refs = {head_sha:head,base_sha:base,base_ref:'release/v2'};
      const requests = {};
      for (const action of ['address-comments','commit-push','review','rereview','show-comments','approve','post'])
        requests[action] = projectPrActionPrompt(action,url);
      for (const action of ['address-comments','commit-push','approve','post'])
        requests['saved-'+action] = projectPrConversationPrompt(action,url,head);
      requests['request-rereview'] = projectPrPinnedPrompt('request-rereview',url,head);
      requests['resolve-comments'] = projectPrActionPrompt('resolve-comments',url);
      // Requests issued before the head was read live keep their exact pin and recall protection.
      requests['saved-resolve-comments'] = 'Use the PR skill resolve-comments workflow for my approved PR '+url+'.\n- Work: Verify fixes. I authorize resolving only eligible, fully addressed threads.\n- Limits: No edits, commits, pushes, comments, messages, approval or merge.\n- Result: Resolved/skipped/blocked.\n- Selected source head: '+head+'. Stop if the live head changed.';
      requests.merge = projectPrMergePrompt({url,headSha:head,readiness:refs});
      requests['resolve-conflicts'] = projectPrConflictPrompt(url,refs);
      requests['publish-conflicts'] = projectPrConflictPublicationPrompt(url,refs);
      return Object.entries(requests).map(([id,text])=>{
        const message = {role:'user',id,text};
        return {message,boundary:conversationReviewBoundary(message),protected:legacyPrAuthorization(text)};
      });
    },{url,head,base});
    state.messages = prompts.map(p=>p.message);
    await choose('a'.repeat(64)); await poll();
    for (const {message:{id,text},boundary,protected:guarded} of prompts) {
      const [title,...lines] = text.split('\n');
      assert(title.includes(url) && title.length<125,id+' needs a short action and URL');
      assert.equal(text.split(url).length,2,id);
      assert.deepEqual(boundary,{url,number:42},id);
      assert.equal(guarded,!['review','rereview','show-comments'].includes(id),id+' recall protection');
      const reviewerDM = ['commit-push','saved-commit-push','request-rereview'].includes(id);
      assert.equal(lines.filter(line=>line==='- DMs: Verify live review history per recipient. Skip effective approvals on any head or uncertain evidence.').length,reviewerDM?1:0,id+' reviewer-only restriction');
      if (id==='publish-conflicts') assert.doesNotMatch(text,/message|notify|re-review/i);
      if (/^(saved-)?(approve|post)$/.test(id)) assert.match(text,/verified author/);
      assert(lines.every(line=>/^- [A-Za-z -]+: .+/.test(line)),id+' has ungrouped text');
      for (const key of ['Work','Limits','Result']) assert.equal(lines.filter(line=>line.startsWith('- '+key+': ')).length,1,id+' '+key);
      if (id.startsWith('saved-') || ['merge','request-rereview','resolve-conflicts','publish-conflicts'].includes(id)) {
        const pins=lines.filter(line=>line.includes(head));
        assert.equal(pins.length,1,id); assert.match(pins[0],/^- (Pin|Selected source head): /); assert.match(pins[0],/stop/i);
        assert.equal(text.includes(base),id==='publish-conflicts',id);
      } else assert.doesNotMatch(text,/[a-f0-9]{40}/,id+' has no commit hash');
      const rendered = page.locator(`[data-message-id="${id}"] .markdown`);
      assert(await rendered.isVisible(),id);
      assert.equal((await rendered.locator('p').first().textContent()).trim(),title,id);
      const items = rendered.locator('li');
      assert.deepEqual(await items.allTextContents(),lines.map(line=>line.slice(2)),id);
      assert(await items.evaluateAll(nodes=>nodes.every(node=>node.offsetHeight && node.scrollWidth<=node.clientWidth+1)),id+' readable bullets');
    }
    assert.deepEqual(errors,[]); assert.deepEqual(unexpected,[]); assert.equal(posts.length,0);
    console.log('PASS',engine,width,native?'mock-native':'web','PR prompt variants');
  } finally { await page.close(); }
}
(async()=>{
  assert(['chromium','webkit'].includes(engine));
  const browser=await playwright[engine].launch({headless:true});
  try { for (const width of [320,390,430,1280]) await scenario(browser,width,false); await scenario(browser,1280,true); }
  finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
