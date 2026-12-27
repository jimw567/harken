'use strict';
// Synthetic backend-proven origin annotations only; no real CLI or forge calls.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),url='https://forge.example/team/project/pull/42',sha='b'.repeat(40);
const origin=()=>({schema_version:1,request_id:'10000000-0000-4000-8000-000000000001',action:'review',prompt_id:'saved-user'});
const wrap=text=>'\n\n<pasted_content id="synthetic_transport">\n'+text+'\n</pasted_content id="synthetic_transport">\n';
const final=()=> 'Evidence and actual bounded review limitations.\n\n**Status:** Review completed for [PR #42]('+url+'): Preserve exact review turns\n\n**Next:** Address blocking issues and request re-review.\n\n```harken-pr-review\n'+JSON.stringify({schema_version:1,url,number:42,reviewed_sha:sha,outcome:'changes',kind:'review'})+'\n```';
async function scenario(browser,base,width,native=false){
 const context=await browser.newContext({viewport:{width,height:900}}),page=await context.newPage(),errors=[],writes=[];let messages=[],seq=0,reads=0,item={number:42,url,title:'Untrusted display title',state:'OPEN',viewer_is_author:false,head_sha:sha};
 page.on('pageerror',e=>errors.push(e.message));
 function read(endpoint){const p=new URL(endpoint,base).pathname;if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};if(p==='/api/threads')return{project_prs_enabled:true,threads:[{id,title:'Fixture',project:'/fixture',cli:'claude',status:'idle'},{id:'c'.repeat(64),title:'Other',project:'/fixture',cli:'claude',status:'idle'}]};if(p==='/api/project-prs'){reads++;return{repository:'forge.example/team/project',status:'ok',stale:false,truncated:false,items:[item]};}if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[]};return{messages};}
 if(native){await page.exposeFunction('fixtureInvoke',async(c,a)=>{if(c==='native_stt_status'||c==='native_voices')throw Error('Outside fixture');if(c==='app_info')return{version:'0.4.0',protocol_version:1};if(c==='connect')return{};if(c==='get_json')return read(a.path);writes.push(c);throw Error('No writes');});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(c,a)=>window.fixtureInvoke(c,a)}});}
 await page.route('**/api/**',r=>r.request().method()==='GET'?r.fulfill({json:read(r.request().url())}):(writes.push(r.request().url()),r.abort()));
 const result=()=>page.locator('[data-message-id="saved-final"]'),actions=()=>result().locator('.conversation-pr-actions');
 async function ready(){if(native&&await page.locator('#connect-button').isVisible()&&await page.locator('#ssh-target').isEditable()){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));}
 async function refresh(){await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy&&[...conversationReviewViews.values()].every(v=>!v.loading));}
 async function reset(){await page.evaluate(()=>{visibleHistory.clear();conversationReviewViews.clear();conversationReviewView=null;conversationReviewBatchKey='';previous='';});}
 try{
  await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}await ready();
  const prompt=await page.evaluate(url=>projectPrActionPrompt('review',url),url);
  const pair=(proof=true)=>[{id:'saved-user',role:'user',text:wrap(prompt),...(proof?{harken_pr_origin:origin()}:{}),timestamp:'2026-12-24T00:00:00Z'},{id:'saved-final',role:'assistant',text:final(),...(proof?{harken_pr_origin:origin()}:{}),timestamp:'2026-12-24T00:01:00Z'}];
  messages=pair();await refresh();assert.equal(await actions().locator('[data-pr-action=post]').isEnabled(),true);assert.equal(await actions().locator('[data-pr-action=approve]').isDisabled(),true);assert.equal(await result().locator('.language-harken-pr-review').count(),0);assert.equal(await page.locator('[data-message-id="saved-user"]').count(),1,'Receipt-backed transport displays original action once');assert.match(await page.locator('[data-message-id="saved-user"] .markdown').textContent(),/^Review https:\/\/forge\.example\/team\/project\/pull\/42/);assert.deepEqual(await page.locator('[data-message-id="saved-user"] .markdown li').allTextContents(),['Work: Assess current changes and relevant validation evidence.','Limits: No code changes or external actions, including thread resolution.','Result: Use the Harken completion contract with final Status and Next lines.']);assert.equal(await page.evaluate(()=>visibleHistory.get(scope()+':'+selected).get('saved-user').text),wrap(prompt),'Raw stored text remains wrapped and unchanged');
  // Exercise the same sanitized re-review with and without proof. Neither
  // layout nor missing provenance can create an action or reveal a footer.
  const rereview = await page.evaluate(url=>projectPrActionPrompt('rereview',url),url);
  // A background completion can yield two summaries with the same assessment.
  // Old bounded transcripts may only carry the receipt on the first result.
  const proof={...origin(),action:'rereview'};
  const summary=final().replace('Review completed','Re-review completed').replace('Address blocking issues and request re-review.','Approve.')
    .replace('"kind":"review"','"kind":"rereview"').replace('"outcome":"changes"','"outcome":"approve"');
  const request={...pair()[0],text:wrap(rereview),harken_pr_origin:proof};
  const first={...pair()[1],text:summary,harken_pr_origin:proof};
  const duplicate={id:'second-final',role:'assistant',text:'Additional validation.\n\n'+summary};
  const second=page.locator('[data-message-id="second-final"] .conversation-pr-actions');
  messages=[request,first];await reset();await refresh();
  assert.equal(await actions().locator('[data-pr-action]:enabled').count(),3);
  messages.push(duplicate);await refresh();
  assert.equal(await actions().locator('[data-pr-action]:enabled').count(),3,'An unproven duplicate must not retire the proven assessment');
  assert.equal(await second.locator('[data-pr-action]:enabled').count(),0);
  assert.equal(await second.getAttribute('data-state'),'unverified');
  assert.equal(await second.locator('.conversation-pr-newer').count(),0,'Never link backward as a newer result');
  messages[2]={...duplicate,harken_pr_origin:proof};await refresh();
  assert.equal(await actions().locator('.conversation-pr-newer').count(),1);
  assert.equal(await actions().locator('[data-pr-action]:enabled').count(),0,'Only the newest verified result is actionable');
  assert.equal(await second.locator('[data-pr-action]:enabled').count(),3);
  await second.locator('[data-pr-action=approve]').click();
  assert.equal(await page.locator('#pr-confirm-dialog').isVisible(),true);
  await page.locator('#pr-confirm-cancel').click();assert.deepEqual(writes,[]);
  for(const changed of [
    [duplicate], [{...duplicate,text:duplicate.text.replace(sha,'c'.repeat(40))}],
    [{...duplicate,harken_pr_interrupted:true}],
    [{...duplicate,harken_pr_origin:{...proof,request_id:'20000000-0000-4000-8000-000000000001'}}],
    [{...duplicate,text:duplicate.text.replace('Re-review completed','Review completed').replace('"rereview"','"review"')}],
    [{...duplicate,text:duplicate.text.replace('Next:** Approve.','Next:** Address blocking issues and request re-review.').replace('"approve"','"changes"')}],
    [{id:'another',role:'user',text:'New task'},duplicate],
    [{...request,id:'next-request',harken_pr_origin:undefined},duplicate],
  ]){
    messages=[request,first,...changed];await reset();await refresh();
    assert.equal(await actions().locator('[data-pr-action]:enabled').count(),changed[0]===duplicate?3:0,'Cold read: different assessments or turns fail closed');
    assert.equal(await second.locator('[data-pr-action]:enabled').count(),0);
  }
  // A rolling server window drops the old request before its two responses.
  // The tab keeps the old exchange, but neither response now carries proof.
  const nextProof={...proof,prompt_id:'next-user',request_id:'20000000-0000-4000-8000-000000000002'};
  const nextRequest={...request,id:'next-user',harken_pr_origin:nextProof};
  const nextResult={...first,id:'next-final',harken_pr_origin:nextProof};
  const next=page.locator('[data-message-id="next-final"] .conversation-pr-actions');
  const enabled=()=>page.locator('.conversation-pr-actions [data-pr-action]:enabled').count();
  const oldPair=[request,first,{...duplicate,harken_pr_origin:proof}];
  const tail=[{...first,harken_pr_origin:undefined},duplicate,{id:'question',role:'user',text:'Check progress.'}];
  const fresh=[...tail,nextRequest,nextResult];
  messages=oldPair;await reset();await refresh();
  assert.equal(await second.locator('[data-pr-action]:enabled').count(),3);
  messages=fresh;await refresh();await refresh();
  assert.equal(await page.locator('[data-message-id="saved-user"]').count(),1,'Old prompt retained for display');
  assert.equal(await next.locator('[data-pr-action]:enabled').count(),3,'Latest verified re-review wins without reload after older proof ages out');
  assert.equal(await enabled(),3,'Older rows are disabled');
  await next.locator('[data-pr-action=approve]').click();
  assert.equal(await page.locator('#pr-confirm-dialog').isVisible(),true);
  messages=tail;await refresh();
  assert.equal(await enabled(),0,'No action can use an entirely cached pair');
  assert.equal(await page.locator('#pr-confirm-dialog').isVisible(),false,'Lost proof cancels confirmation');
  assert.deepEqual(writes,[]);
  messages=fresh;await page.reload();await ready();await refresh();
  assert.equal(await next.locator('[data-pr-action]:enabled').count(),3,'Cold load agrees with the open tab');
  for(const bad of [{harken_pr_origin:undefined},{harken_pr_origin:proof},{text:summary.replace(sha,'f'.repeat(40))}]){
    messages=oldPair;await reset();await refresh();
    messages=[...tail,nextRequest,{...nextResult,...bad}];await refresh();
    assert.equal(await enabled(),0,'Missing or mismatched proof and stale heads cannot revive either assessment');
  }
  // A merge keyed on ID alone could hide duplicates or preserve yesterday's
  // ordering even when a real intervening user turn appears in today's read.
  for(const changed of [[...fresh,nextResult],[...tail,nextRequest,nextRequest,nextResult],
      [nextRequest,tail.at(-1),nextResult],[...tail,nextResult,nextRequest]]){
    messages=fresh;await reset();await refresh();
    messages=changed;await refresh();assert.equal(await enabled(),0,'Invalid current turn cannot use cached ordering');
  }
  // The tab retains insertion order even when the server returns the same IDs
  // in a different order. Either sequence can veto, neither can grant alone.
  const workflow={id:'other-turn',role:'user',text:await page.evaluate(url=>projectPrActionPrompt('post',url),url)};
  const earlier=[workflow,nextRequest,nextResult], later=[nextRequest,nextResult,workflow];
  const dialog=page.locator('#pr-confirm-dialog'),approve=next.locator('[data-pr-action=approve]');
  async function retired(reason){
    assert.equal(await enabled(),0,reason);
    assert.equal(await approve.isVisible(),true);
    assert.equal(await next.locator('[data-pr-action]:disabled').count(),3);
    assert.equal(await dialog.isVisible(),false,'Supersession dismisses pending approval');
    await approve.evaluate(button=>button.click());
    assert.equal(await dialog.isVisible(),false,'Disabled approval cannot reopen confirmation');
    assert.deepEqual(writes,[]);
  }
  const lastProof={...proof,prompt_id:'last-user',request_id:'30000000-0000-4000-8000-000000000003'};
  const lastPair=[{...request,id:lastProof.prompt_id,harken_pr_origin:lastProof},{...first,id:'last-final',harken_pr_origin:lastProof}];
  for(const [initial,changed] of [[earlier,later],[later,earlier]]){
    messages=initial;await reset();await refresh();assert.equal(await enabled(),initial===earlier?3:0);
    if(initial===earlier){await approve.click();assert.equal(await dialog.isVisible(),true);}
    messages=changed;await refresh();await retired('Neither current nor retained supersession may be ignored');
    await refresh();await retired('An unchanged poll must not restore actions');
    messages=[nextRequest,nextResult];
    for(let i=0;i<2;i++){await refresh();await retired('Dropping the later workflow cannot revive the retained assessment');}
    if(initial===earlier){
      await page.evaluate(()=>selectThread('c'.repeat(64)));await refresh();
      assert.equal(await enabled(),3,'Identical IDs in another thread do not inherit the veto');
      await page.evaluate(id=>selectThread(id),id);await refresh();await retired('Returning cannot rearm the original thread');
    }
    messages.push(...lastPair);await refresh();await refresh();
    assert.equal(await next.locator('[data-pr-action]:disabled').count(),3);
    assert.equal(await enabled(),3,'A new verified review of the same head has independent actions');
    await page.locator('[data-message-id="last-final"] [data-pr-action=approve]').click();
    assert.equal(await dialog.isVisible(),true);await page.locator('#pr-confirm-cancel').click();assert.deepEqual(writes,[]);
  }
  const chat={...workflow,text:'Ordinary question.'};
  messages=[chat,nextRequest,nextResult];await reset();await refresh();
  messages=[nextRequest,nextResult,chat];await refresh();assert.equal(await enabled(),3,'Reordered unrelated chat is not supersession');
  assert.deepEqual(await page.evaluate(({chat,request,result,text})=>['unknown','accepted','rejected'].map(state=>
    conversationReviewHistory([chat,request,result],[{state,text,afterId:chat.id}],[request,result,chat]).candidates.length),
    {chat,request:nextRequest,result:nextResult,text:workflow.text}),[0,0,1],'Current afterId also protects attempts before echo');
  // The receipt anchor trails the assessment only in the current read. The
  // retained order alone cannot establish that the action came later.
  for(const state of ['unknown','accepted','rejected']){
    messages=[chat,nextRequest,nextResult];await reset();await refresh();
    await approve.click();assert.equal(await dialog.isVisible(),true);
    const attempt={request_id:'attempt-'+state,state,text:workflow.text,afterId:chat.id,startedAt:Date.now()};
    await page.evaluate(entry=>sentPromptEntries(selected).push(entry),attempt);
    messages=[nextRequest,nextResult,chat];await refresh();
    if(state==='rejected'){
      assert.equal(await dialog.isVisible(),true,'Definitive rejection does not retire the action');
      await page.locator('#pr-confirm-cancel').click();
    }else await retired('Later '+state+' attempt retires approval before echo');
    messages=[nextRequest,nextResult];await refresh();await refresh();
    if(state==='rejected')assert.equal(await enabled(),3);
    else await retired('Loss of the receipt anchor does not undo '+state+' supersession');
    if(state==='unknown'){
      await page.evaluate(()=>{const entries=sentPromptEntries(selected);entries.push({...entries.at(-1),request_id:'unrelated',state:'rejected'});});
      await refresh();await retired('Unrelated rejection cannot rearm the assessment');
      await page.evaluate(()=>{const entries=sentPromptEntries(selected);entries.pop();entries.at(-1).state='rejected';});await refresh();
      assert.equal(await enabled(),3,'Matching definitive rejection releases only the uncertain veto');
    }
    await page.evaluate(()=>{sentPromptEntries(selected).pop();});await refresh();
    if(state==='accepted')await retired('A dispatched action stays retired even after its receipt ages out');
    assert.deepEqual(writes,[]);
  }
  // A receipt on progress does not prove the old interrupted summary. A new
  // request with its own exact receipt can stand on its own, even at the same SHA.
  const nonblocking=final().replace('Address blocking issues and request re-review.','Approve or request another round.')
    .replace('"outcome":"changes"','"outcome":"nonblocking"');
  const interrupted=[pair()[0],{id:'progress',role:'assistant',text:'Checking changes.',harken_pr_origin:origin()},
    {...pair(false)[1],text:nonblocking,harken_pr_interrupted:true}];
  const reviewProof={...nextProof,action:'review'};
  const latestReview=[{...nextRequest,text:wrap(prompt),harken_pr_origin:reviewProof},
    {...nextResult,text:nonblocking,harken_pr_origin:reviewProof}];
  for(const latest of [latestReview,[nextRequest,nextResult]]){
    messages=interrupted;await reset();await refresh();assert.equal(await enabled(),0);
    messages=[...interrupted,...latest];await refresh();await refresh();
    assert.deepEqual(await next.locator('[data-pr-action]:enabled').allTextContents(),
      ['Re-review','Post comments','Approve'],'Only the independently verified latest review or re-review is actionable');
    assert.equal(await actions().locator('[data-pr-action]:disabled').count(),3);
    assert.equal(await enabled(),3);
    await approve.click();assert.equal(await dialog.isVisible(),true);
    messages=[...interrupted,latest[0],{...latest[1],harken_pr_origin:undefined}];await refresh();
    await retired('Losing the latest receipt cancels confirmation without falling back');
    messages=[...interrupted,...latest];await reset();await refresh();
    assert.equal(await next.locator('[data-pr-action]:enabled').count(),3,'Cold history agrees');
    assert.equal(await enabled(),3);
  }
  item={...item,viewer_is_author:true};messages=[...interrupted,...latestReview];
  await reset();await refresh();await retired('Independent proof does not override ownership');
  item={...item,viewer_is_author:false};
  // Even a previously actionable assessment must stay retired when the new
  // result is unverified, interrupted, or no longer matches the mapped head.
  for(const bad of [{harken_pr_origin:undefined},{harken_pr_origin:proof},{harken_pr_interrupted:true},
      {text:summary.replace(sha,'e'.repeat(40))}]){
    messages=[request,first];await reset();await refresh();assert.equal(await enabled(),3);
    messages=[request,first,nextRequest,{...nextResult,...bad}];await refresh();await refresh();
    await retired('No fallback to a superseded assessment');
  }
  // A verified blocked review closes its turn, not the PR. It cannot grant
  // approval, but it must not become a phantom pending request after eviction.
  const blocked=pair();blocked[1].text=final().replace('Review completed','Review blocked')
    .replace('Address blocking issues and request re-review.','Review could not finish. Resolve the execution blocker.')
    .replace('"outcome":"changes"','"outcome":"incomplete"');
  messages=[...blocked,nextRequest,nextResult];await reset();await refresh();
  assert.equal(await actions().locator('[data-pr-action]:enabled').count(),0);
  assert.equal(await next.locator('[data-pr-action]:enabled').count(),3);
  for(const older of [[{...blocked[1],harken_pr_origin:undefined}],[]]){
    messages=[...older,nextRequest,nextResult];await refresh();await refresh();
    assert.equal(await next.locator('[data-pr-action]:enabled').count(),3,'Eviction cannot reopen an already verified incomplete pair');
    assert.equal(await enabled(),3);
  }
  messages=[blocked[0],{...blocked[1],harken_pr_origin:undefined}];await reset();await refresh();
  messages=[nextRequest,nextResult];await refresh();
  assert.equal(await next.locator('[data-pr-action]:enabled').count(),3,'A new verified turn does not depend on the old incomplete output');
  // Retaining an unresolved request still blocks a lookalike response without
  // independent proof, but not a distinct receipt-backed turn.
  for(const older of [[request],[request,{...first,harken_pr_origin:undefined}],[request,nextRequest]]){
    messages=older;await reset();await refresh();messages=fresh;await refresh();
    assert.equal(await next.locator('[data-pr-action]:enabled').count(),3);
    assert.equal(await enabled(),3);
    messages=[...tail,{...nextRequest,text:rereview,harken_pr_origin:undefined},{...nextResult,harken_pr_origin:undefined}];
    await refresh();await retired('Uncorrelated overlapping requests remain ambiguous');
  }
  const reused={...nextProof,request_id:proof.request_id};
  messages=[request,{...nextRequest,harken_pr_origin:reused},{...nextResult,harken_pr_origin:reused}];
  await reset();await refresh();await retired('One receipt cannot independently identify two requests');
  const longPath='src/'+'long_identifier_'.repeat(6)+'example.js:123';
  const feedback=`[Guard the empty result](${url}#discussion_r1)`;
  const evidence=`Checked \`${longPath}\` and [the test](${url}#discussion_r2).`;
  for (const numbered of [true,false]) {
    const body=numbered
      ? `### Prior Comments\n\n| # | Comment (file:line - gist) | Status | Evidence |\n|---|---|---|---|\n| 1 | ${feedback} | **Partially addressed** | ${evidence} |\n| 2 | Check the fallback | Addressed | Test passed. |`
      : `**Prior Comments**\n\n| Feedback | Status | Evidence |\n|---|---|---|\n| ${feedback} | **Partially addressed** | ${evidence} |`;
    const other='### Validation\n\n| Feedback | Status | Evidence |\n|---|---|---|\n| Other | Passed | Output |';
    messages=pair(numbered);
    messages[0].text=wrap(rereview);
    if(numbered) for(const m of messages)m.harken_pr_origin.action='rereview';
    messages[1].text=body+'\n\n'+other+'\n\n'+final().replace('Review completed','Re-review completed').replace('"kind":"review"','"kind":"rereview"');
    await reset();await refresh();
    const prior=result().locator('table.prior-comments');
    assert.equal(await prior.count(),1);
    assert.deepEqual(await prior.locator('a').evaluateAll(links=>links.map(a=>a.href)),[url+'#discussion_r1',url+'#discussion_r2']);
    assert.equal(await prior.locator('tbody tr').count(),numbered?2:1);
    assert.match(await prior.innerText(),/Partially addressed/);
    assert.ok((await prior.textContent()).includes(longPath));
    assert.equal(await result().locator('table:not(.prior-comments) tbody tr').evaluate(tr=>getComputedStyle(tr).display),'table-row');
    assert.match(await result().innerText(),/Status: Re-review completed/);
    assert.match(await result().innerText(),/Next: Address blocking issues/);
    assert.doesNotMatch(await result().innerText(),/reviewed_sha|harken-pr-review/);
    assert.equal(await actions().locator('[data-pr-action=post]').isEnabled(),numbered);
    for (const w of [320,390,1280]) {
      await page.setViewportSize({width:w,height:900});
      const layout=await prior.evaluate(table=>{
        const wrap=table.parentElement;
        const cells=[...table.tBodies[0].rows[0].cells].slice(-3).map(c=>c.getBoundingClientRect());
        return {overflow:wrap.scrollWidth-wrap.clientWidth,stacked:cells[1].top>=cells[0].bottom&&cells[2].top>=cells[1].bottom,
          horizontal:cells[1].left>=cells[0].right&&cells[2].left>=cells[1].right};
      });
      assert.equal(layout.stacked,w<640);assert.equal(layout.horizontal,w===1280);
      if(w<640)assert.ok(layout.overflow<=1,JSON.stringify(layout));
    }
  }
  await page.setViewportSize({width,height:900});messages=pair();await reset();await refresh();
  const savedFinal=messages[1].text;messages[1].text=savedFinal.slice(0,savedFinal.indexOf('```harken-pr-review'));await refresh();assert.equal(await actions().count(),1,'Previously verified retained result keeps row during partial/missing completion');assert.equal(await actions().locator('[data-pr-action]:enabled').count(),0);assert.match(await actions().textContent(),/result changed|origin is unavailable/);messages[1].text=savedFinal;await refresh();assert.equal(await actions().locator('[data-pr-action=post]').isEnabled(),true);
  const readBefore=reads;
  messages=[...pair(),{id:'question',role:'user',text:'What files were inspected?'},{id:'answer',role:'assistant',text:'Only the scoped files.'}];await refresh();assert.equal(await actions().locator('[data-pr-action=post]').isEnabled(),true,'Warm view retains control on original result through unrelated chat');
  // A retained prompt is for display only, even if a lone response still bears its annotation.
  messages=[pair()[1],{id:'after-compact',role:'assistant',text:'Existing review remains complete.'}];await refresh();
  assert.equal(await page.locator('[data-message-id="saved-user"]').count(),1);
  assert.equal(await actions().locator('[data-pr-action=post]').isDisabled(),true,'Cached prompt cannot supply the missing half of a pair');
  // Fresh reload receives the backend-restored exact pair, not a fabricated echo.
  messages=pair();await page.reload();await ready();await refresh();assert.equal(await page.locator('[data-message-id="saved-user"]').count(),1);assert.equal(await actions().locator('[data-pr-action=post]').isEnabled(),true,'Fresh page uses restored receipt-backed turn');
  for(const change of ['missing-user','missing-assistant','request-id','prompt-id','kind','extra','schema']){
   messages=pair();if(change==='missing-user')delete messages[0].harken_pr_origin;else if(change==='missing-assistant')delete messages[1].harken_pr_origin;else if(change==='request-id')messages[1].harken_pr_origin.request_id='20000000-0000-4000-8000-000000000001';else if(change==='prompt-id')messages[1].harken_pr_origin.prompt_id='different';else if(change==='kind')messages[1].harken_pr_origin.action='rereview';else if(change==='extra')messages[0].harken_pr_origin.extra=true;else messages[0].harken_pr_origin.schema_version=2;await reset();await refresh();assert.equal(await actions().locator('[data-pr-action]:enabled').count(),0,'Missing/mismatched origin proof: '+change);assert.equal(await result().locator('.language-harken-pr-review').count(),0,'Valid footer stays display-hidden when origin proof fails');assert.doesNotMatch(await result().textContent(),/Review metadata hidden for display only\.|The originating review request cannot be verified for this response; no review actions are available\./);assert.equal(await result().locator('.conversation-pr-provenance').count(),0);assert.match(await result().locator('.markdown').textContent(),/Evidence and actual bounded review limitations\./);assert.match(await result().locator('.markdown').textContent(),/Status: Review completed/);assert.match(await result().locator('.markdown').textContent(),/Next: Address blocking issues/);
  }
  messages=pair(false);await reset();await refresh();
  assert.equal(await actions().count(),1,'Unverified result retains its action row');
  assert.equal(await actions().getAttribute('data-state'),'unverified');
  assert.equal(await actions().locator('[data-pr-action]').count(),3);
  assert.equal(await actions().locator('[data-pr-action]:enabled').count(),0,'Manually pasted fixed prompt never enables actions');
  assert.doesNotMatch(await result().innerText(),/Action origin unavailable|originating review request cannot be verified/);
  assert.equal(await actions().locator('.conversation-pr-action-status').isVisible(),false);
  assert.match(await actions().getAttribute('aria-description'),/Action origin unavailable/);
  assert.match(await actions().locator('[data-pr-action=post]').getAttribute('title'),/Action origin unavailable/);
  assert.equal(await actions().locator('.conversation-pr-verify').count(),0);
  messages=pair();await reset();await refresh();
  assert.equal(await actions().getAttribute('aria-description'),null);
  assert.equal(await actions().locator('[data-pr-action=post]').isEnabled(),true);
  messages=pair();messages[1].text=messages[1].text.slice(0,messages[1].text.indexOf('```harken-pr-review'));await reset();await refresh();assert.equal(await actions().count(),0,'Receipt proof cannot replace a missing final footer');assert.equal(await page.locator('[data-message-id="saved-user"]').count(),1,'Missing footer does not hide the original prompt');
  messages=pair();messages[1].text=messages[1].text.replace(sha,'c'.repeat(40));await reset();await refresh();assert.equal(await actions().locator('[data-pr-action]:enabled').count(),0,'Mapped current head still required');
  messages=pair();messages.splice(1,0,{id:'real-new-user',role:'user',text:'A new real turn before completion'});await reset();await refresh();assert.equal(await actions().locator('[data-pr-action]:enabled').count(),0,'Origin metadata cannot skip an intervening real turn');
  for(const olderWrapped of [false,true]){
    const older={id:'older-unresolved',role:'user',text:olderWrapped?wrap(prompt):prompt};
    messages=[older,...pair()];await reset();await refresh();
    assert.equal(await actions().locator('[data-pr-action=post]').isEnabled(),true,'Distinct current proof wins over a restored request');
    assert.equal(await actions().locator('[data-pr-action=approve]').isDisabled(),true,'A changes verdict still blocks approval');
    messages=[older,{...pair(false)[0],text:prompt},pair(false)[1]];await reset();await refresh();
    assert.equal(await actions().locator('[data-pr-action]:enabled').count(),0,'No delayed-response attribution from identical prompts alone');
  }
  messages=pair();item={...item,viewer_is_author:true};await reset();await refresh();assert.equal(await actions().locator('[data-pr-action]:enabled').count(),0,'Receipt does not waive ownership');
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);console.log('PASS: fresh/warm receipt-backed wrapped review prompt, exact paired origins, missing footer/head/ownership/interleaving gates, manual paste refusal and no actions sent ('+(native?'mock-native':width+'px')+')');
 }finally{await context.close();}
}
(async()=>{const server=http.createServer((req,res)=>{const f=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(f))return res.writeHead(404).end();res.setHeader('Content-Type',f.endsWith('.js')?'application/javascript':f.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,f)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-compaction-ui-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const width of [390,1280])await scenario(browser,base,width);await scenario(browser,base,1280,true);}finally{if(browser)await browser.close();await new Promise(r=>server.close(r));fs.rmSync(home,{recursive:true,force:true});}})().catch(error=>{console.error(error);process.exitCode=1;});
