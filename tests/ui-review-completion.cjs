'use strict';
// Synthetic review footers and confirmed existing actions; no forge or live CLI.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const {waitForPrConfirmation}=require('./pr-confirmation.cjs');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64),sha='c'.repeat(40),url='https://forge.example/team/project/pull/42',repo='forge.example/team/project';
async function scenario(browser,base,{native=false,width=1280}={}){
 const context=await browser.newContext({viewport:{width,height:900}}),page=await context.newPage(),errors=[],sends=[],acks=[];
 let messages=[],submission=null,snapshotReads=0,holdRead=false,releaseRead=null,uncertain=false;
 let item={number:42,url,title:'UNTRUSTED snapshot title',state:'OPEN',head_sha:sha,viewer_is_author:false};
 let snapshotStatus='ok',snapshotStale=false,snapshotTruncated=false;
 page.on('pageerror',error=>errors.push(error.message));
 function read(endpoint){const p=new URL(endpoint,base).pathname;
  if(p==='/api/health')return{server_version:'0.5.0',protocol_version:1};
  if(p==='/api/threads')return{project_prs_enabled:true,threads:[{id,title:'Review fixture',project:'/fixture',cli:'claude',status:'idle'},{id:other,title:'Other',project:'/other',cli:'claude',status:'idle'}]};
  if(p==='/api/submission')return{submission};if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/project-prs'){snapshotReads++;return{repository:repo,items:item?[item]:[],status:snapshotStatus,stale:snapshotStale,truncated:snapshotTruncated,snapshot_id:'d'.repeat(64),ack_policy:'action',change_tracking:{generation:'e'.repeat(32),version:1}};}
  return{messages:new URL(endpoint,base).searchParams.get('thread')===other?[]:messages};
 }
 let reject=false;
 const rejected=[];
 async function send(payload){
  if(reject){rejected.push(payload);submission={thread:payload.thread,request_id:payload.request_id,state:'rejected',detail:'Not dispatched'};return{submission};}
  sends.push(payload);assert(!payload.text.includes('UNTRUSTED'));if(uncertain)throw Error('Synthetic uncertain send');submission={thread:payload.thread,request_id:payload.request_id,state:'accepted'};return{submission};}
 function ack(payload){acks.push(payload);assert.deepEqual(sends.at(-1).pr_action,{generation:payload.generation,version:payload.version,snapshot_id:payload.snapshot_id,number:42,action:payload.action});return{repository:repo,ack_policy:'action',change_tracking:{generation:'e'.repeat(32),version:1},number:42,handled_version:1,update_unseen:false};}
 async function get(endpoint){const result=read(endpoint);if(new URL(endpoint,base).pathname==='/api/project-prs'&&holdRead){holdRead=false;await new Promise(resolve=>releaseRead=resolve);}return result;}
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');if(command==='app_info')return{version:'0.5.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return get(args.path);if(command==='send_prompt')return send({thread:args.thread,request_id:args.requestId,text:args.text,...(args.prAction?{pr_action:args.prAction}:{})});if(command==='project_prs_seen')return ack(args.payload);throw Error('Unexpected mutation '+command);});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',async route=>{const req=route.request(),p=new URL(req.url()).pathname;if(req.method()==='GET')return route.fulfill({json:await get(req.url())});if(p==='/api/send'){try{return route.fulfill({json:await send(req.postDataJSON())});}catch{return route.abort();}}assert.equal(p,'/api/project-prs/action');return route.fulfill({json:ack(req.postDataJSON())});});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 const prompt=await page.evaluate(url=>projectPrLegacyActionPrompt('review',url),url);
 const short=await page.evaluate(url=>projectPrActionPrompt('review',url),url);assert(short.length<500);assert.match(short,/relevant validation evidence/);assert.match(short,/No code changes or external actions/);assert.match(short,/final Status and Next lines/);
 let seq=0;
 const footer=(outcome='approve',extra={})=>'```harken-pr-review\n'+JSON.stringify({schema_version:1,url,number:42,reviewed_sha:sha,outcome,kind:'review',...extra})+'\n```';
 function review(outcome='approve',extra={}){seq++;const verdict={approve:'No issues found. OK to approve.',nonblocking:'Non-blocking issues found. OK to approve.',changes:'Blocking issues found. Needs updates.',incomplete:'Review incomplete. No approval recommendation.'}[outcome];messages=[{id:'prompt-'+seq,role:'user',text:prompt},{id:'review-'+seq,role:'assistant',text:'**Review details:** Checked scope and existing validation evidence.\n\n'+(outcome==='changes'?'Provide the required compatibility results.\n\n':'')+'Review '+(outcome==='incomplete'?'partial':'completed')+' for [PR #42]('+url+'): Improve startup\n\n'+verdict+'\n\n'+footer(outcome,extra)}];}
 let fixtureOrigin=null;
 async function refresh(){await page.waitForFunction(()=>!busy);if(fixtureOrigin!==messages[0]?.id){fixtureOrigin=messages[0]?.id;await page.evaluate(()=>visibleHistory.clear());}await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);}
 async function settled(){await page.waitForFunction(()=>conversationReviewView&&!conversationReviewView.loading);}
 const row=page.locator('.conversation-pr-actions'),approve=row.locator('[data-pr-action=approve]'),post=row.locator('[data-pr-action=post]');
 await page.locator('#prompt').fill('Keep unsent draft');
 // No message-language parsing can turn prose/examples into controls.
 messages=[{id:'plain',role:'assistant',text:'Review completed for PR #42: Example\nNo issues found. OK to approve.'}];await refresh();assert.equal(await row.count(),0);assert.equal(snapshotReads,0);
 messages=[{id:'u',role:'user',text:'Explain this example'},{id:'a',role:'assistant',text:footer()}];await refresh();assert.equal(await row.count(),0);assert.equal(snapshotReads,0);
 review();await refresh();await settled();assert.deepEqual(await row.locator('button').allTextContents(),['Post comments','Approve']);assert.equal(await approve.isEnabled(),true);assert.equal(await post.isEnabled(),true);assert.equal(await page.locator('[data-message-id="review-'+seq+'"] .language-harken-pr-review').count(),0,'Recognized footer is presentation metadata, not visible code');assert.equal(await page.evaluate(()=>projectPrsIsOpen()),false);
 const rendered=page.locator('[data-message-id="review-'+seq+'"] .markdown');assert.match(await rendered.innerText(),/^Review details:/);assert.match(await rendered.innerText(),/Review completed for PR #42: Improve startup\n+No issues found\. OK to approve\.$/);assert.equal(await rendered.locator('a').last().getAttribute('href'),url);assert.equal(await rendered.locator('a').last().textContent(),'PR #42');
 assert.equal(await row.evaluate(node=>node.scrollWidth<=node.clientWidth),true);assert((await approve.boundingBox()).height>=44);
 // The send finishes before the receipt acknowledgment. Wait for the whole
 // action started by this click, including cancellation and no-ack outcomes.
 await page.evaluate(()=>{
  const submit=submitProjectPrAction;
  submitProjectPrAction=button=>(window.actionDone=submit(button));
 });
 async function clickAction(button){
  await page.evaluate(()=>{window.actionDone=null;});
  await button.click();
  await page.evaluate(()=>{
   if(!window.actionDone)throw Error('PR action did not start');
   return window.actionDone;
  });
  assert.equal(await page.evaluate(()=>sending),false);
 }
 async function checkFocus(button){
  await button.focus();await button.evaluate(b=>b.addEventListener('blur',()=>window.lostFocus=true,{once:true}));
  await refresh();await refresh();
  assert(await button.evaluate(b=>b===document.activeElement&&!window.lostFocus),'Unchanged polls must not blur the action even temporarily');
  await page.locator('#prompt').focus();await page.evaluate(()=>window.lostFocus=false);await refresh();
  assert(await page.locator('#prompt').evaluate(b=>b===document.activeElement),'Polling must not reclaim focus');
 }
 async function checkRejected(button){
  const before=[rejected.length,sends.length,acks.length];reject=true;
  const dialog=waitForPrConfirmation(page),click=clickAction(button);await(await dialog).accept();await click;
  await page.waitForFunction(()=>!sending&&submissions.get(selected)?.state==='rejected');reject=false;
  assert(await button.isEnabled(),'Definitive rejection leaves the original action available');
  await refresh();await settled();assert(await button.isEnabled(),'Definitive rejection stays retryable after a poll');
  assert.deepEqual([rejected.length,sends.length,acks.length],[before[0]+1,before[1],before[2]],'No automatic retry or acknowledgment');
  assert.equal(await page.locator('#prompt').inputValue(),'Keep unsent draft');
 }
 const reads=snapshotReads;await refresh();await refresh();assert.equal(snapshotReads,reads,'Ordinary polling never refetches review action snapshots');
 await checkFocus(approve);await checkRejected(approve);
 let dialog=waitForPrConfirmation(page),click=clickAction(approve);assert.match((await dialog).message(),/Approve this PR.*notify its author/);await(await dialog).dismiss();await click;assert.equal(sends.length,0);assert.equal(acks.length,0);
 dialog=waitForPrConfirmation(page);click=clickAction(approve);await(await dialog).accept();await click;assert.equal(sends.length,1);assert.equal(acks.length,1);assert.match(sends[0].text,/Complete any missing current-head review and verify my feedback/);assert.match(sends[0].text,/one short linked note to the verified author/);assert.match(sends[0].text,/No separate send or uncertain retry/);assert.match(sends[0].text,/selected review context is commit c{40}\. Verify that review and stop if the live head changed/);assert(sends[0].text.length<800,'Pinned approval request stays short');assert.equal(await page.locator('#prompt').inputValue(),'Keep unsent draft');assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'An approval attempt retires this saved review instead of advertising another pending approval');
 submission=null;await refresh();
 // Changes verdict offers the same Post comments action, never a new verb.
 review('changes');await refresh();await settled();assert.equal(await approve.isDisabled(),true);assert.match(await approve.getAttribute('title'),/does not recommend approval/);assert.equal(await post.isEnabled(),true);
 dialog=waitForPrConfirmation(page);click=clickAction(post);await(await dialog).accept();await click;assert.equal(sends.length,2);assert.match(sends.at(-1).text,/this conversation's verified, unposted review findings/);assert.match(sends.at(-1).text,/review summary where no honest inline location exists/);assert.match(sends.at(-1).text,/selected review context is commit c{40}\. Verify that review and stop if the live head changed/);assert(sends.at(-1).text.length<700,'Pinned posting request stays short');assert.equal(acks.length,2);
 submission=null;await refresh();
 for(const outcome of ['nonblocking','incomplete']){review(outcome);await refresh();await settled();assert.equal(await approve.isEnabled(),outcome==='nonblocking');assert.equal(await post.isEnabled(),outcome!=='incomplete');}
 // Unknown/own PR, moved heads, stale or incomplete snapshots fail closed.
 for(const changed of [{viewer_is_author:true},{viewer_is_author:undefined},{head_sha:'f'.repeat(40)}]){item={...item,...changed};review();await refresh();await settled();assert.equal(await approve.isDisabled(),true);assert.equal(await post.isDisabled(),true);item={...item,viewer_is_author:false,head_sha:sha};}
 for(const state of ['DRAFT','MERGED','CLOSED','UNKNOWN']){item={...item,state};review();await refresh();await settled();assert.equal(await approve.isDisabled(),true);assert.equal(await post.isDisabled(),true);}item={...item,state:'OPEN'};
 for(const type of ['stale','truncated','unavailable']){snapshotStale=type==='stale';snapshotTruncated=type==='truncated';snapshotStatus=type==='unavailable'?'unavailable':'ok';review();await refresh();await settled();assert.equal(await approve.isDisabled(),true);assert.equal(await post.isDisabled(),true);}snapshotStale=false;snapshotTruncated=false;snapshotStatus='ok';
 // Current review actions require the exact mapped head, including old footers.
 delete item.head_sha;review();await refresh();await settled();assert.equal(await row.locator('[data-pr-action]:enabled').count(),0);item.head_sha=sha;
 for(const extra of [{url:'https://evil.example/team/project/pull/42'},{number:43},{reviewed_sha:'abc'},{kind:'rereview'},{command:'approve'}]){review('approve',extra);await refresh();assert.equal(await row.count(),0);}
 review();messages[1].text='Review incomplete. No approval recommendation.\n\n'+footer();await refresh();assert.equal(await row.count(),0,'Contradictory approve metadata cannot override incomplete prose');
 review('changes');messages[1].text=messages[1].text.replace('"outcome":"changes"','"outcome":"approve"');await refresh();assert.equal(await row.count(),0,'Changes verdict cannot advertise approval');
 review();messages[1].text='Here is a schema example:\n\n'+footer();await refresh();assert.equal(await row.count(),0,'Top-level example after real review request is not an assessment');
 review();messages[1].text='```text\n'+messages[1].text+'\n```';await refresh();assert.equal(await row.count(),0,'Nested example is not a footer');
 review();messages[1].text+='\n\nStill working.';await refresh();assert.equal(await row.count(),0,'Non-final marker is not a completion');
 review();messages[1].text=messages[1].text.slice(0,-3);await refresh();assert.equal(await row.count(),0,'Unclosed streamed footer cannot create controls');
 review();messages[1].text=messages[1].text.replace(footer(),'> '+footer().replaceAll('\n','\n> '));await refresh();assert.equal(await row.count(),0,'Quoted footer stays an example');
 review();messages[0].text=await page.evaluate(url=>projectPrLegacyActionPrompt('rereview',url),url);messages[1].text=messages[1].text.replace('Review completed','Re-review completed').replace('"kind":"review"','"kind":"rereview"');await refresh();await settled();assert.equal(await approve.isEnabled(),true,'Re-review uses the same existing actions');
 // Existing exact head-first requests/replies still render details first without changing history.
 review('changes');const oldPrompt=await page.evaluate(url=>projectPrActionPrompt('review',url,true),url);messages[0].text=oldPrompt;messages[1].text='Review completed for PR #42: Improve startup\n\nBlocking issues found. Needs updates.\n\n**P2:** A long issue description that used to push the summary out of view.\n\n**Validation:** Evidence and limitations.\n\n'+footer('changes');const rawLegacy=messages[1].text;await refresh();await settled();const legacy=page.locator('[data-message-id="review-'+seq+'"] .markdown');assert.match(await legacy.innerText(),/^P2:/);assert.match(await legacy.innerText(),/Review completed for PR #42: Improve startup\n+Blocking issues found\. Needs updates\.$/);assert.equal(await legacy.locator('a').last().getAttribute('href'),url);assert.equal(await page.evaluate(()=>[...visibleHistory.get(scope()+':'+selected).values()].at(-1).text),rawLegacy,'Display normalization never mutates transcript/history');assert.equal(await approve.isDisabled(),true);assert.equal(await post.isEnabled(),true);
 for(const change of ['wrong-link','extra-after-verdict','duplicate-summary','quoted-summary','unlinked-summary','contradictory-verdict','new-prompt-old-layout']){review();if(change==='unlinked-summary')messages[1].text=messages[1].text.replace('[PR #42]('+url+')','PR #42');if(change==='contradictory-verdict')messages[1].text='Review incomplete. No approval recommendation.\n\n'+messages[1].text;if(change==='new-prompt-old-layout')messages[1].text='Review completed for PR #42: Improve startup\n\nNo issues found. OK to approve.\n\nLater details\n\n'+footer();if(change==='wrong-link')messages[1].text=messages[1].text.replace(']('+url+')','](https://evil.example/team/project/pull/42)');if(change==='extra-after-verdict')messages[1].text=messages[1].text.replace(footer(),'More details after verdict.\n\n'+footer());if(change==='duplicate-summary')messages[1].text='Review completed for PR #42: Contradictory duplicate\n\nNo issues found. OK to approve.\n\n'+messages[1].text;if(change==='quoted-summary')messages[1].text=messages[1].text.replace('Review completed','> Review completed').replace('No issues found. OK to approve.','> No issues found. OK to approve.');await refresh();assert.equal(await row.count(),0,'Invalid final summary must not enable actions: '+change);}
 review();messages.push({id:'next',role:'user',text:'Another task'});await refresh();await settled();assert.equal(await approve.isEnabled(),true,'Saved review actions remain on their result through unrelated chat');
 // Warm caches cannot grant action readiness; fresh read may restore it.
 // Read each state in the same browser task, since a normal poll between calls restores readiness.
 review();await refresh();await settled();
 assert.equal(await approve.evaluate(button=>{updateConversationReadiness(false);return button.isConnected&&button.disabled;}),true);
 assert.equal(await approve.evaluate(button=>{updateConversationReadiness(true);return button.isConnected&&!button.disabled;}),true);
 // Modal consent must not survive navigation/endpoint changes.
 const sentBefore=sends.length;
 await page.evaluate(()=>{const original=window.confirmProjectPrAction;window.confirmProjectPrAction=async()=>{threadSelectionEpoch++;return true;};return submitProjectPrAction(document.querySelector('.conversation-pr-actions [data-pr-action=approve]')).finally(()=>window.confirmProjectPrAction=original);});assert.equal(sends.length,sentBefore);
 // Own-PR discussion summaries reuse only Address comments, never approval.
 const commentsPrompt=await page.evaluate(url=>projectPrLegacyActionPrompt('show-comments',url),url);
 assert.match(commentsPrompt,/read-only discussion summary, not a new code review/);assert.match(commentsPrompt,/Do not address comments until a separate user request/);
 function comments(outcome='comments',extra={}){seq++;const verdict={comments:'Reviewer comments are ready to address.',none:'No actionable reviewer comments found.',incomplete:'Discussion incomplete. No edit recommendation.'}[outcome];messages=[{id:'comments-prompt-'+seq,role:'user',text:commentsPrompt},{id:'comments-result-'+seq,role:'assistant',text:'Show comments '+(outcome==='incomplete'?'blocked':'completed')+' for PR #42: Improve startup\n\n'+verdict+'\n\n```harken-pr-comments\n'+JSON.stringify({schema_version:1,url,number:42,head_sha:sha,outcome,kind:'show-comments',...extra})+'\n```'}];}
 const address=row.locator('[data-pr-action=address-comments]');item.viewer_is_author=true;
 comments();messages[0].text=await page.evaluate(url=>projectPrActionPrompt('show-comments',url),url);messages[1].text='Collected discussion links and limitations.\n\nStatus: Show comments completed for [PR #42]('+url+'): Improve startup\n\nVerdict: Reviewer comments are ready to address.\n\n'+messages[1].text.slice(messages[1].text.indexOf('```harken-pr-comments'));await refresh();await settled();assert.equal(await address.isEnabled(),true,'Labeled Show comments ending offers only Address comments');
 messages[1].text=messages[1].text.replace('Verdict: Reviewer comments are ready to address.','Next: Address reviewer comments.');await refresh();await settled();assert.equal(await address.isEnabled(),true,'Status/Next Show comments keeps existing controls');
 messages[1].text=messages[1].text.replace('Status: ','**Status:** ').replace('Next: ','**Next:** ');await refresh();await settled();assert.equal(await address.isEnabled(),true,'Bold separate Show comments summary retains scoped action');
 const beforeComments=sends.length;comments();await refresh();await settled();assert.deepEqual(await row.locator('button').allTextContents(),['Address comments']);assert.equal(await address.isEnabled(),true);assert.equal(sends.length,beforeComments,'Show comments completion never edits automatically');assert.equal(await page.locator('[data-message-id="comments-result-'+seq+'"] .language-harken-pr-comments').count(),0);
 await page.evaluate(()=>{const file=new File(['fixture'],'fixture.png',{type:'image/png'});screenshotDrafts.set(selected,{file,url:URL.createObjectURL(file)});composer();});
 await clickAction(address);assert.equal(sends.length,beforeComments+1);assert.match(sends.at(-1).text,/Address reviewer comments on my PR/);assert.match(sends.at(-1).text,/selected discussion was collected at commit c{40}/);assert.match(sends.at(-1).text,/Stop if the live head changed/);assert.match(sends.at(-1).text,/No commits, pushes, or external changes/);assert(sends.at(-1).text.length<500,'Chained request stays short too');assert.equal(acks.length,3);assert.equal(await page.locator('#prompt').inputValue(),'Keep unsent draft');assert.equal(await page.evaluate(()=>screenshotDrafts.has(selected)),true);assert(!sends.at(-1).attachment_ids);submission=null;await refresh();
 for(const outcome of ['none','incomplete']){comments(outcome);await refresh();await settled();assert.equal(await address.isDisabled(),true);assert.equal(await row.locator('.conversation-pr-action-status:visible').count(),0);assert.match(await address.getAttribute('title'),/unfinished|No actionable reviewer comments|No verified local fixes/);}
 for(const own of [false,undefined]){item.viewer_is_author=own;comments();await refresh();await settled();assert.equal(await address.isDisabled(),true);}item.viewer_is_author=true;
 item.head_sha='f'.repeat(40);comments();await refresh();await settled();assert.equal(await address.isDisabled(),true);item.head_sha=sha;
 snapshotStale=true;comments();await refresh();await settled();assert.equal(await address.isDisabled(),true);snapshotStale=false;
 for(const extra of [{outcome:'approve'},{kind:'review'},{head_sha:'short'},{url:'https://evil.example/team/project/pull/42'}]){comments('comments',extra);await refresh();assert.equal(await row.count(),0);}
 comments();messages[1].text=messages[1].text.replace('Reviewer comments are ready to address.','No actionable reviewer comments found.');await refresh();assert.equal(await row.count(),0,'Contradictory own-PR outcome cannot expose editing');
 comments();messages[1].text='Schema example:\n\n'+messages[1].text.split('```')[1];await refresh();assert.equal(await row.count(),0);
 comments();messages[0].text=prompt;await refresh();assert.equal(await row.count(),0,'Review request cannot enable own-PR edit footer');
 // Address-comments completion offers only confirmation-gated publication.
 const fixedAddress=await page.evaluate(url=>projectPrActionPrompt('address-comments',url),url);
 const chainedAddress=sends.find(send=>send.text.startsWith('Address reviewer comments on my PR')).text;
 assert.match(fixedAddress,/Use the PR skill\. Fix valid feedback and run relevant tests/);assert.match(fixedAddress,/I authorize creating an isolated local worktree if needed/);assert.match(fixedAddress,/No commits, pushes, or external changes/);assert.match(fixedAddress,/Use the Harken completion contract/);
 function fixes(outcome='ready',extra={},request=chainedAddress){seq++;const verdict={ready:'Local fixes are ready to commit and push.',none:'No local fixes to commit or push.',incomplete:'Local fixes are not ready to publish.'}[outcome];messages=[{id:'fixes-prompt-'+seq,role:'user',text:request},{id:'fixes-result-'+seq,role:'assistant',text:'Address comments '+(outcome==='incomplete'?'blocked':'completed')+' for PR #42: Improve startup\n\n'+verdict+'\n\n```harken-pr-fixes\n'+JSON.stringify({schema_version:1,url,number:42,head_sha:sha,outcome,kind:'address-comments',...extra})+'\n```'}];}
 const publish=row.locator('[data-pr-action=commit-push]');fixes();await refresh();await settled();assert.deepEqual(await row.locator('button').allTextContents(),['Commit & push']);assert.equal(await publish.isEnabled(),true,'Show comments -> Address comments suffix remains interoperable');assert.equal(await page.locator('[data-message-id="fixes-result-'+seq+'"] .language-harken-pr-fixes').count(),0);
 fixes();messages[1].text='Per-comment results and actual tests.\n\nStatus: Address comments completed for [PR #42]('+url+'): Improve startup\n\nVerdict: Local fixes are ready to commit and push.\n\n'+messages[1].text.split('```harken-pr-fixes')[1].replace(/^/,'```harken-pr-fixes');await refresh();await settled();assert.equal(await publish.isEnabled(),true,'Labeled final local-fix pair enables only separate publication');
 messages[1].text=messages[1].text.replace('Verdict: Local fixes are ready to commit and push.','Next: Commit and push prepared fixes.');await refresh();await settled();assert.equal(await publish.isEnabled(),true,'Status/Next local fixes keeps separate confirmed publication');
 messages[1].text=messages[1].text.replace('Status: ','**Status:** ').replace('Next: ','**Next:** ');await refresh();await settled();assert.equal(await publish.isEnabled(),true,'Bold separate local-fix summary retains confirmed publication');
 await checkFocus(publish);await checkRejected(publish);
 const beforePublication=sends.length;assert.equal(sends.length,beforeComments+1,'Completing local fixes never automatically publishes');
 dialog=waitForPrConfirmation(page);click=clickAction(publish);const canceled=await dialog;assert.match(canceled.message(),/Commit and push local fixes/);assert.match(canceled.tooltip(),/Only after confirmed push, request re-review and message applicable reviewers. Both authorized/);assert.match(canceled.tooltip(),/No force push or unrelated actions/);assert(canceled.tooltip().includes('Before each DM, verify live review history for that recipient. Skip effective approvals even on earlier heads, or uncertain identity or history. Dismissed or superseded approvals do not count.'));await canceled.dismiss();await click;assert.equal(sends.length,beforePublication);assert.equal(acks.length,3);
 await page.evaluate(()=>{const original=window.confirmProjectPrAction;window.confirmProjectPrAction=async()=>{threadSelectionEpoch++;return true;};return submitProjectPrAction(document.querySelector('.conversation-pr-actions [data-pr-action=commit-push]')).finally(()=>window.confirmProjectPrAction=original);});assert.equal(sends.length,beforePublication,'Stale publication consent never dispatches');
 fixes();await refresh();await settled();dialog=waitForPrConfirmation(page);click=clickAction(publish);await(await dialog).accept();await click;assert.equal(sends.length,beforePublication+1);assert.equal(acks.length,4);assert.match(sends.at(-1).text,/Commit and push the prepared local fixes for my PR/);assert.match(sends.at(-1).text,/prepared checkout\/worktree/);assert.match(sends.at(-1).text,/I authorize tests, staging fixes, commit and push to the PR source branch/);assert.match(sends.at(-1).text,/selected local fixes were prepared against remote PR head c{40}\. Stop if the live head changed/);assert.match(sends.at(-1).text,/Preserve unrelated work/);assert.match(sends.at(-1).text,/Only after confirmed push, request re-review and message applicable reviewers/);assert(sends.at(-1).text.includes('Verify live review history per recipient. Skip effective approvals on any head or uncertain evidence.'));assert(sends.at(-1).text.length<700,'Chained publication prompt stays short');assert.equal(await page.locator('#prompt').inputValue(),'Keep unsent draft');assert.equal(await page.evaluate(()=>screenshotDrafts.has(selected)),true);submission=null;await refresh();
 for(const outcome of ['none','incomplete']){fixes(outcome);await refresh();await settled();assert.equal(await publish.isDisabled(),true);assert.equal(await row.locator('.conversation-pr-action-status:visible').count(),0);assert.match(await publish.getAttribute('title'),/unfinished|No actionable reviewer comments|No verified local fixes/);}
 for(const own of [false,undefined]){item.viewer_is_author=own;fixes();await refresh();await settled();assert.equal(await publish.isDisabled(),true);}item.viewer_is_author=true;
 item.head_sha='f'.repeat(40);fixes();await refresh();await settled();assert.equal(await publish.isDisabled(),true);item.head_sha=sha;
 fixes('ready',{},fixedAddress);await refresh();await settled();assert.equal(await publish.isEnabled(),true,'Direct panel Address comments also produces publication controls');
 const preparedId=messages[1].id;
 messages.push({id:'fixes-follow-up-question',role:'user',text:'Where are the prepared fixes?'},{id:'fixes-follow-up-answer',role:'assistant',text:'They remain local in the isolated source checkout.'});
 await refresh();await settled();assert.equal(await publish.isEnabled(),true,'Ordinary follow-up discussion retains the prepared publication control');
 assert.equal(await row.evaluate(node=>node.parentElement.dataset.messageId),preparedId,'Button stays at the end of the original completion');
 assert.equal(await page.locator('[data-message-id="'+preparedId+'"] .language-harken-pr-fixes').count(),0,'Retained completion metadata stays hidden');
 const workflows=await page.evaluate(({url,sha})=>[projectPrPinnedPrompt('request-rereview',url,sha),projectPrPinnedPrompt('resolve-comments',url,sha),projectPrActionPrompt('resolve-comments',url)],{url,sha});
 for(const [index,text] of workflows.entries()){
  fixes('ready',{},fixedAddress);await refresh();await settled();assert(await publish.isEnabled());
  const afterId=messages[1].id, boundary={id:'workflow-'+index,role:'user',text};
  messages.push(boundary);await refresh();await settled();
  assert(await publish.isDisabled(),'New workflow retires the original publication: '+text.split(' workflow')[0]);
  assert.equal(await page.evaluate(rows=>conversationReviewCandidate(rows),messages),null,'Reverse scan cannot recover earlier preparation');
  assert.deepEqual(await page.evaluate(({boundary,rows,afterId})=>[conversationReviewBoundary(boundary)?.url,
   ...['unknown','accepted','rejected'].map(state=>conversationReviewHistory(rows,[{state,afterId,text:boundary.text}]).candidates.length)],
   {boundary,rows:messages.slice(0,2),afterId}),[url,0,0,1],'Local attempts before transcript echo use the same PR boundary');
 }
 for(const boundary of [{id:'next-pr-action',role:'user',text:fixedAddress},{id:'publish-attempt',role:'user',text:'Commit and push the prepared local fixes for my PR '+url+'.'},{id:'clear-boundary',role:'system',kind:'command',text:'/clear'},{id:'native-review-boundary',role:'user',text:'/pr review '+url},{id:'native-rereview-boundary',role:'user',text:'/pr rereview 42'}]){
  fixes('ready',{},fixedAddress);messages.push(boundary);await refresh();assert.equal(await row.count(),1,'A newer action/command retains the historical preparation row');assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'A newer action/command retires authority, not presentation');assert.match(await row.textContent(),/Superseded/);
 }
 fixes('ready',{},fixedAddress);messages.push({id:'retained-head-question',role:'user',text:'Which baseline?'},{id:'retained-head-answer',role:'assistant',text:'The verified remote PR head.'});await refresh();await settled();assert.equal(await publish.isEnabled(),true);
 item.head_sha='f'.repeat(40);await page.evaluate(()=>{conversationReviewView=null;previous='';});await refresh();await settled();assert.equal(await publish.isDisabled(),true,'Retained control still requires the matching mapped PR head');item.head_sha=sha;
 const historicalRequests=await page.evaluate(({url,sha})=>[...[false,true].flatMap(legacy=>[projectPrLegacyActionPrompt('address-comments',url,legacy),projectPrLegacyConversationPrompt('address-comments',url,sha,legacy)]),
  ...[false,true].flatMap(worktree=>{
   const saved=projectPrSavedAddressPrompt(url,worktree);
   return [saved,saved+' The selected discussion was collected at commit '+sha+'. Stop if the live head changed.'];
  })],{url,sha});
 assert(!historicalRequests[4].includes('worktree'),'Old short requests do not acquire new worktree consent');
 const digest=text=>require('node:crypto').createHash('sha256').update(text).digest('hex');
 assert.equal(digest(historicalRequests[0]),'8b7820b14b06bab076b960857ac915a681de289fa515a7b3fbec08b1558c7651','Previous branch-policy request stays byte-exact');
 assert.equal(digest(historicalRequests[2]),'e7d819775784e573174e7735963fac3bfb42891cf63c8e11181d121c3260cb11','Original long request stays byte-exact');
 assert.equal(digest(historicalRequests[6]),'34e136bbeea7f22fda0e341984f135a2ff31c03e1ae888b96b9630db51fff592','Saved worktree request');
 assert.equal(digest(historicalRequests[7]),'32057ae1c258beb85aaa4aae69bfd0489b24717605c1ba0ef40ddc45d3dccf8e','Saved pinned worktree request');
 for(const request of historicalRequests){
  fixes('ready',{},request);await refresh();await settled();assert.equal(await publish.isEnabled(),true,'Exact saved legacy Address comments requests remain recognizable');
  fixes('ready',{},request+' Extra instructions');await refresh();assert.equal(await row.count(),0,'Historical compatibility does not accept arbitrary suffixes');
 }
 // A silent Address comments turn: only progress, then its result answers chat.
 const ended={response_status:{}};
 const labeled=(value=fixedAddress,outcome='ready')=>{
  fixes(outcome,{},value);
  const [request,result]=messages,blocked=outcome==='incomplete';
  result.text='Actual tests passed.\n\n**Status:** Address comments '+(blocked?'blocked':'completed')+' for [PR #42]('+url+'): Improve startup\n\n**Next:** '
   +(blocked?'Resolve preparation blockers before publishing.':'Commit and push prepared fixes.')+'\n\n'+result.text.slice(result.text.indexOf('```harken-pr-fixes'));
  return [request,{id:'progress-'+seq,role:'assistant',text:'Running the tests now.'},{id:'chat-'+seq,role:'user',text:'what is next?'},{...result,...ended}];
 };
 const block=page.locator('.language-harken-pr-fixes'),nativeAddress={role:'system',kind:'command',text:'/pr address-comments '+url};
 for(const request of [fixedAddress,chainedAddress]){
  messages=labeled(request);await refresh();await settled();
  assert.equal(await publish.isEnabled(),true,'Chat after a silent Address comments turn keeps Commit & push');
  assert.equal(await row.evaluate(node=>node.parentElement.dataset.messageId),messages[3].id);
  assert.equal(await block.count(),0);assert.match(await page.locator('[data-message-id="'+messages[3].id+'"] .markdown').innerText(),/Next: Commit and push prepared fixes\.$/);
 }
 await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);assert.equal(await publish.isEnabled(),true,'An unchanged poll keeps the control');
 messages.push({id:'later-chat',role:'user',text:'Which files?'},{id:'later-answer',role:'assistant',text:'Two files.',...ended});await refresh();await settled();
 assert.equal(await publish.isEnabled(),true,'Later chat keeps the same control');
 const beforeSilent=sends.length;dialog=waitForPrConfirmation(page);click=clickAction(publish);await(await dialog).dismiss();await click;assert.equal(sends.length,beforeSilent,'Publication still needs confirmation');
 messages.push({id:'later-workflow',role:'user',text:'Commit and push the prepared local fixes for my PR '+url+'.'});await refresh();
 assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'A later PR request still retires it');
 messages=labeled();messages.splice(3,0,{id:'chat-answer',role:'assistant',text:'Still testing.',...ended},{id:'chat-again',role:'user',text:'and now?'});await refresh();await settled();
 assert.equal(await publish.isEnabled(),true,'Several ordinary messages are still ordinary chat');
 messages=labeled();messages[0]={...messages[0],...nativeAddress};await refresh();await settled();assert.equal(await publish.isEnabled(),true,'The native command follows the same rule');
 messages=labeled(fixedAddress,'incomplete');await refresh();await settled();assert.equal(await publish.isDisabled(),true,'Incomplete work stays disabled');
 for(const [name,change] of Object.entries({
  finished:rows=>Object.assign(rows[1],ended),
  command:rows=>rows.splice(2,0,{id:'between',role:'system',kind:'command',text:'/clear'}),
  workflow:rows=>rows.splice(2,0,{id:'between',role:'user',text:'Review '+url+' please'}),
  slash:rows=>rows.splice(2,0,{id:'between',role:'user',text:'/pr'}),
  publication:rows=>rows.splice(2,0,{id:'between',role:'user',text:'Commit and push local work'}),
  interrupted:rows=>rows.splice(2,0,{id:'between',role:'user',text:'[Request interrupted by user]'}),
  suffix:rows=>rows[0].text+=' Extra instructions',
  otherPr:rows=>rows[0].text=rows[0].text.replaceAll('/pull/42','/pull/43'),
  noEndProof:rows=>delete rows[3].response_status,
  repeated:rows=>rows.push({id:'repeat-chat',role:'user',text:'again?'},{...rows[3],id:'repeat-result'}),
  absent:rows=>rows.splice(0,2),
 })){
  messages=labeled();change(messages);await refresh();await page.waitForFunction(()=>!busy);
  assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,name+' never enables publication');
  assert.equal(await block.count(),0,name+' still hides the valid result block');
 }
 // Unattributed results of every kind hide valid metadata, and only that.
 const unowned=(kind,title,next,extra={})=>[{id:'unowned-chat',role:'user',text:'what is next?'},{id:'unowned-'+kind,role:'assistant',...ended,
  text:'Evidence.\n\n**Status:** '+title+' completed for [PR #42]('+url+'): Improve startup\n\n**Next:** '+next+'\n\n```harken-pr-'+kind+'\n'
   +JSON.stringify({schema_version:1,url,number:42,head_sha:sha,outcome:'ready',...extra})+'\n```'}];
 for(const [kind,rows] of [['comments',unowned('comments','Show comments','Address reviewer comments.',{kind:'show-comments',outcome:'comments'})],
  ['conflicts',unowned('conflicts','Resolve conflicts','Commit and push prepared conflict resolution.',{kind:'resolve-conflicts',base_sha:'d'.repeat(40),base_ref:'main'})]]){
  messages=rows;await refresh();assert.equal(await page.locator('.language-harken-pr-'+kind).count(),0,kind+' metadata is hidden');assert.equal(await row.count(),0);
  assert.match(await page.locator('[data-message-id="unowned-'+kind+'"] .markdown').innerText(),/Evidence\.[\s\S]*Next: /);
 }
 for(const damage of [text=>text.replace('"number":42','"number":43'),text=>text.replace('**Next:** Commit and push prepared fixes.','**Next:** No publication needed.'),text=>text+'\n\nMore'])
  {messages=labeled();messages.splice(0,2);messages[1].text=damage(messages[1].text);await refresh();assert.equal(await block.count(),1,'Invalid metadata stays visible');assert.equal(await row.count(),0);}
 // An unattributed local-fix result does not retire a verified review.
 review();messages.push({id:'unowned-question',role:'user',text:'status?'},{...labeled()[3],id:'unowned-fixes'});await refresh();
 assert.equal(await page.evaluate(rows=>conversationReviewHistory(rows).candidates.length,messages),1);
 fixes('ready',{head_sha:'f'.repeat(40)},chainedAddress);await refresh();assert.equal(await row.count(),0,'Short chained request still pins the collected head');
 fixes('ready',{},chainedAddress+' Extra instructions');await refresh();assert.equal(await row.count(),0,'Grouped request must match in full');
 fixes('ready',{head_sha:'f'.repeat(40)},historicalRequests[7]);await refresh();assert.equal(await row.count(),0,'Saved discussion still requires its exact head');
 fixes('incomplete',{},fixedAddress);messages[1].text=messages[1].text.replace('\n\n```harken-pr-fixes','\n\nApproved-PR follow-up fixes are local only; separate branch-specific publication request needed.\n\n```harken-pr-fixes');await refresh();await settled();assert.equal(await publish.isDisabled(),true,'Follow-up preparation never enables original PR publication');
 fixes('ready',{},chainedAddress+' UNTRUSTED extra action');await refresh();assert.equal(await row.count(),0,'Unknown request suffix cannot create publication controls');
 for(const extra of [{head_sha:'short'},{kind:'show-comments'},{number:43},{outcome:'comments'}]){fixes('ready',extra);await refresh();assert.equal(await row.count(),0);}
 fixes();messages[1].text=messages[1].text.replace('Local fixes are ready to commit and push.','Local fixes are not ready to publish.');await refresh();assert.equal(await row.count(),0,'Blocked prose cannot advertise ready publication');
 item.viewer_is_author=false;
 review();await refresh();await settled();holdRead=true;releaseRead=null;review();await refresh();await page.waitForFunction(()=>conversationReviewView.loading);while(!releaseRead)await new Promise(resolve=>setTimeout(resolve,5));await page.evaluate(id=>selectThread(id),other);releaseRead();await page.waitForFunction(()=>!busy&&statusReady.has(selected));assert.equal(await row.count(),0,'Late old-thread snapshot cannot create actions');
 await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));await settled();item.viewer_is_author=true;fixes();await refresh();await settled();uncertain=true;const beforeUncertain=sends.length;dialog=waitForPrConfirmation(page);click=clickAction(publish);await(await dialog).accept();await click;assert.equal(sends.length,beforeUncertain+1);assert.equal(acks.length,4);assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'Uncertain publication retires or removes the prepared control before any transcript echo');await refresh();assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'Polling cannot revive an uncertain publication preparation');assert.equal(sends.length,beforeUncertain+1,'Uncertain publication is never replayed');
 assert.deepEqual(errors,[]);await context.close();console.log('PASS: review verdicts and own-PR Show comments -> Address comments -> Commit & push, strict request/footer matching, mapped ownership/head guards, confirmations, stale races, drafts, action acks and no replay ('+(native?'native':width<650?'phone':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-review-completion-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{width:390},{native:true}])await scenario(browser,base,options);}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}})().catch(error=>{console.error(error);process.exitCode=1;});
