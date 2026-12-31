'use strict';
// Synthetic PR actions and external-write confirmations; no live CLI or GitHub.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const {waitForPrConfirmation}=require('./pr-confirmation.cjs');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),first='a'.repeat(64),second='b'.repeat(64),url='https://forge.example/team/project/pull/42';
async function scenario(browser,base,{native=false,width=1280}={}){
 const page=await browser.newPage({viewport:{width,height:900}}),errors=[],sends=[],uploads=[],interrupts=[];
 let status='working',disconnected=false,submission=null,hold=false,release=null,uncertain=false,rows=[{number:42,url,title:'UNTRUSTED TITLE: do not inject me',state:'OPEN',viewer_is_author:false}],snapshotStatus='ok',snapshotId='a'.repeat(64),replyState='accepted';
 let conversationMessages=[{id:'baseline',role:'assistant',text:'Existing answer'}];
 page.on('pageerror',e=>errors.push(e.message));
 function read(endpoint){const p=new URL(endpoint,base).pathname;if(p==='/api/health')return{server_version:'0.5.0',protocol_version:1};if(p==='/api/threads'&&disconnected)throw Error('Synthetic disconnect');if(p==='/api/threads')return{project_prs_enabled:true,attachments_enabled:true,threads:[{id:first,title:'Action fixture',project:'/fixture',cli:'claude',status},{id:second,title:'Other fixture',project:'/other',cli:'claude',status:'idle'}]};if(p==='/api/submission')return{submission};if(p==='/api/project-prs')return{repository:'forge.example/team/project',items:rows,snapshot_id:snapshotId,updated_at:'2026-12-18T01:00:00Z',stale:snapshotStatus!=='ok',status:snapshotStatus};if(p==='/api/dictation/providers')return{providers:[]};return{messages:conversationMessages};}
 async function send(payload){assert.deepEqual(Object.keys(payload).sort(),['request_id','text','thread']);sends.push(payload);assert(!payload.text.includes('UNTRUSTED TITLE'));if(hold)await new Promise(r=>release=r);if(uncertain)throw Error('Synthetic timeout');submission={thread:payload.thread,request_id:payload.request_id,state:replyState};return{submission};}
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');if(command==='app_info')return{version:'0.5.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);if(command==='send_prompt')return send({thread:args.thread,request_id:args.requestId,text:args.text});if(command==='upload_attachment')uploads.push(args);else interrupts.push(command);throw Error('Unexpected mutation');});await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});}
 await page.route('**/api/**',async route=>{const req=route.request(),p=new URL(req.url()).pathname;if(req.method()==='GET'){try{return await route.fulfill({json:read(req.url())});}catch{return route.fulfill({status:503,json:{error:'Synthetic disconnect'}});}}if(p!=='/api/send'){uploads.push(p);return route.abort();}try{return await route.fulfill({json:await send(req.postDataJSON())});}catch{return route.abort();}});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length>0);await page.evaluate(id=>selectThread(id),first);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 const draft='Keep my unsent draft exactly';await page.locator('#prompt').fill(draft);
 // A pending screenshot belongs to the manual draft and must not be uploaded,
 // deleted, or included by a PR action.
 await page.evaluate(()=>{const file=new File(['synthetic'], 'fixture.png',{type:'image/png'});screenshotDrafts.set(selected,{file,url:URL.createObjectURL(file),upload_id:crypto.randomUUID()});composer();});
 async function open(){assert.equal(await page.evaluate(()=>projectPrsIsOpen()),false);await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);assert.equal(await page.locator('#settings-dialog').isVisible(),false,'Header opens project data directly');}
 async function refresh(){await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());}
 async function click(action){
  if(['approve','post','commit-push'].includes(action)){
   const before=sends.length;
   const dialog=waitForPrConfirmation(page);
   const clicked=page.locator('[data-pr-action='+action+']').click();
   const confirmation=await dialog;
   assert.equal(confirmation.type(),'confirm');assert(confirmation.message().includes(url));
   assert.equal(sends.length,before,'External actions do not dispatch before confirmation');
   await confirmation.accept();await clicked;
  }else await page.locator('[data-pr-action='+action+']').click();
  await page.waitForFunction(()=>!sending);
 }
 await open();
 const actionKeys=['review','rereview','approve','post','show-comments','address-comments','commit-push'];
 async function setOwnership(own){rows=rows.map(row=>({...row,viewer_is_author:own}));await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);}
 for(const action of ['approve','post','commit-push']){
  await setOwnership(action==='commit-push');
  const dialog=waitForPrConfirmation(page),clicked=page.locator('[data-pr-action='+action+']').click();
  const confirmation=await dialog;assert(confirmation.message().includes(url));
  if(action==='approve'){
   assert.match(confirmation.message(),/Approve this PR and notify its author.*non-blocking P3/);
   assert.match(confirmation.tooltip(),/After confirmed approval, send one short linked note to the verified author through this skill only/);
   assert.match(confirmation.tooltip(),/does not waive test reports/);
   assert.match(confirmation.tooltip(),/explicitly permit only independently verified non-blocking P3 issues to remain unresolved/);
   assert.match(confirmation.tooltip(),/Higher-severity or unverified issues and incomplete review coverage still block approval/);
  }
  if(action==='post')assert.match(confirmation.message(),/Post review comments and notify the PR author/);
  if(action==='commit-push'){
   assert.match(confirmation.message(),/Commit and push local fixes, then request re-review and message applicable reviewers/);
   assert.match(confirmation.tooltip(),/commit and push to the PR source branch/);
   assert.match(confirmation.tooltip(),/Only after confirmed push, request re-review and message applicable reviewers. Both authorized/);
   assert(confirmation.tooltip().includes('Before each DM, verify live review history for that recipient. Skip effective approvals even on earlier heads, or uncertain identity or history. Dismissed or superseded approvals do not count.'));
   assert.match(confirmation.tooltip(),/No force push or unrelated actions/);
  }
  await confirmation.dismiss();await clicked;
  assert.equal(sends.length,0,'Canceling '+action+' makes no send');
  assert.equal(await page.locator('#prompt').inputValue(),draft);
  // Recheck identity after the modal returns, even if a refresh races consent.
  await page.evaluate(async action=>{
   const original=window.confirmProjectPrAction;
   window.confirmProjectPrAction=async()=>{projectPrsEpoch++;return true;};
   try{await submitProjectPrAction(document.querySelector('[data-pr-action='+action+']'));}finally{window.confirmProjectPrAction=original;}
  },action);
  assert.equal(sends.length,0,'Changed snapshot invalidates '+action+' confirmation');
 }
 await setOwnership(false);
 assert.deepEqual(await page.locator('[data-pr-action]').allTextContents(),['Review','Re-review','Post comments','Approve','Merge']);
 assert.equal(await page.locator('[data-pr-action=show-comments],[data-pr-action=address-comments]').count(),0);
 assert.match(await page.locator('[data-pr-action=post]').getAttribute('aria-label'),/Post inline comments and notify author for PR #42/);
 assert.match(await page.locator('[data-pr-action=rereview]').getAttribute('title'),/^Re-review - /);
 for(const [action,pattern] of [['review',/^Review /],['rereview',/^Re-review /],['approve',/^Use the PR skill to approve /],['post',/^Use the PR skill to post /],['show-comments',/^Use the PR skill to show comments /],['address-comments',/^Address reviewer comments /],['commit-push',/^Commit and push /]]){
  if(action==='show-comments'){
   await setOwnership(true);
   assert.deepEqual(await page.locator('[data-pr-action]').allTextContents(),['Show comments','Address comments','Commit & push','Request re-review','Merge']);
   assert.equal(await page.locator('[data-pr-action=review],[data-pr-action=rereview],[data-pr-action=approve],[data-pr-action=post]').count(),0);
   assert.match(await page.locator('[data-pr-action=show-comments]').getAttribute('aria-label'),/read-only/);
   assert.match(await page.locator('[data-pr-action=address-comments]').getAttribute('aria-label'),/local source changes/);
  }
  await click(action);assert.equal(sends.length,actionKeys.indexOf(action)+1);assert.equal(sends.at(-1).thread,first);assert.match(sends.at(-1).text,pattern);assert(sends.at(-1).text.includes(url));
  assert.equal(await page.locator('#prompt').inputValue(),draft);assert.equal(await page.evaluate(()=>screenshotDrafts.has(selected)),true);
  assert.equal(await page.locator('.sent-prompt').count(),sends.length);assert.equal(uploads.length,0);assert.equal(interrupts.length,0);
  assert.equal(await page.locator('[data-pr-action='+action+']').evaluate(node=>node.classList.contains('pr-action-sent')),true);
  assert.match(await page.locator('[data-pr-action='+action+']').getAttribute('title'),/Sent at .*completion not confirmed/);
  assert.equal(await page.locator('[data-pr-action='+action+']').evaluate(node=>getComputedStyle(node).backgroundColor),'rgb(55, 55, 60)');
  const sent=page.locator('[data-pr-action='+action+']');
  assert.equal(await sent.isEnabled(),true,'Muted completed-forwarding style does not disable an eligible action');
  assert.deepEqual(await sent.evaluate(node=>{const css=getComputedStyle(node);return [css.color,css.borderTopColor,css.opacity];}),
    ['rgb(145, 223, 189)','rgb(145, 223, 189)','1'],'A sent but enabled action keeps the Proceed text and border');
 }
 if(process.env.SCREENSHOT_DIR){fs.mkdirSync(process.env.SCREENSHOT_DIR,{recursive:true});await page.screenshot({path:path.join(process.env.SCREENSHOT_DIR,'pr-gray-'+(native?'native':width)+'px.png')});}
 // Action prompts are sent as ordinary text. When the CLI wraps one as a
 // paste, render the same prompt once without leaking transport tags/IDs.
 const actionPrompt=sends[5].text,rawAction='<pasted_content id="action_fixture">\n'+actionPrompt+'\n</pasted_content id="action_fixture">';
 assert(!actionPrompt.includes('pasted_content'),'Action submission never adds a paste wrapper');
 conversationMessages.push({id:'action-address',role:'user',text:rawAction,timestamp:new Date(Date.now()+1000).toISOString()});
 await refresh();
 const rendered=page.locator('[data-message-id=action-address] .markdown');
 assert(await rendered.isVisible());
 assert.deepEqual(await rendered.locator('p,li').allTextContents(),actionPrompt.split('\n').map(line=>line.replace(/^- /,'')));
 assert(!/pasted_content|action_fixture/.test(await rendered.innerText()));
 assert.equal(await page.evaluate(()=>visibleHistory.get(scope()+':'+selected).get('action-address').text),rawAction,'Receipt/history text stays raw');
 assert.equal(await page.locator('.sent-prompt').count(),sends.length-1,'One ordinary prompt replaces its local action echo');
 assert.equal(await page.locator('#prompt').inputValue(),draft);
 await setOwnership(false);
 assert.match(sends[0].text,/read-only subagent/);assert.match(sends[1].text,/only subsequent changes/);
 for(const text of sends.slice(0,2).map(send=>send.text)){assert.match(text,/No code changes or external actions, including thread resolution/);assert.match(text,/Harken completion contract/);assert(text.length<550);assert.equal(text.split('\n- ').length,4);}
 assert.match(sends[4].text,/Read-only; no code changes or external actions/);
 const approval=sends[2].text;
 assert.equal(approval,'Use the PR skill to approve '+url+'.\n- Work: Complete any missing current-head review and verify my feedback. Approve only with complete coverage. After confirmed approval, send one short linked note to the verified author through this skill only. Both actions authorized. No separate send or uncertain retry.\n- Limits: I explicitly permit only independently verified non-blocking P3 issues to remain unresolved; blocking or unreviewed work may not. Pin the reviewed SHA; stop if the live head moved.\n- Result: Actual approval, accepted limitations and notification outcomes, then Status and Next lines.');
 assert(approval.length<650,'Grouped approval states goals, scoped P3 consent and notification permission, not the full skill workflow');assert.equal(approval.split('\n- ').length,4);
 assert(!approval.includes('notification recipient'),'Detailed recipient checks stay in the skill');
 assert.equal(approval.split(url).length-1,1);
 assert.match(await page.locator('[data-pr-action=approve]').getAttribute('aria-label'),/Approve and notify author for PR #42/);
 const post=sends[3].text;
 assert.equal(post,'Use the PR skill to post comments for '+url+'.\n- Work: Revalidate/deduplicate this conversation\'s verified, unposted review findings. Post inline, or in the review summary where no honest inline location exists. After confirmed posting, message the verified author. These actions are authorized without asking again.\n- Limits: No new review, code changes or unrelated actions.\n- Result: Actual posting/notification outcomes, then Status and Next lines.');
 assert(post.length<550,'Posting stays a short grouped delegation');assert.equal(post.split('\n- ').length,4);
 assert(!post.includes('notification recipient'),'Detailed posting and recipient checks stay in the skill');
 assert.equal(post.split(url).length-1,1,'Only the validated PR URL is interpolated');
 const show=sends[4].text,address=sends[5].text,publish=sends[6].text;
 assert.equal(address,'Address reviewer comments on my PR '+url+'.\n- Work: Use the PR skill. Fix valid feedback and run relevant tests.\n- Setup: Prepare the PR branch. I authorize creating an isolated local worktree if needed.\n- Limits: Preserve unrelated work. No commits, pushes, or external changes.\n- Result: Use the Harken completion contract.');
 assert(address.length<420,'Local-fix action stays a short request, not a duplicated workflow');
 assert.match(address,/I authorize creating an isolated local worktree if needed/);
 assert(!address.includes('notification recipient'),'No messaging boilerplate in a local-only request');
 assert(!address.includes('schema_version'),'Completion schema belongs in the skill');
 assert.equal(publish,'Commit and push the prepared local fixes for my PR '+url+'.\n- Work: Use the PR skill in the prepared checkout/worktree. I authorize tests, staging fixes, commit and push to the PR source branch.\n- Notify: Only after confirmed push, request re-review and message applicable reviewers. Both authorized.\n- DMs: Verify live review history per recipient. Skip effective approvals on any head or uncertain evidence.\n- Limits: Preserve unrelated work. No force push or unrelated actions.\n- Result: Push, requests, DMs.');
 assert(publish.length<550,'Publication request contains goals and consent, not the skill workflow');
 assert.match(publish,/Only after confirmed push, request re-review and message applicable reviewers\. Both authorized/);
 assert(!publish.includes('schema_version'),'Detailed workflow stays in the skill');
 assert.match(show,/Verify ownership and collect complete current feedback/);
 assert.match(show,/Read-only; no code changes or external actions/);
 assert.match(show,/Harken completion contract with final Status and Next lines/);assert(show.length<400);
 assert.match(address,/Use the PR skill\. Fix valid feedback and run relevant tests/);assert.match(address,/Preserve unrelated work/);
 assert.match(address,/No commits, pushes, or external changes/);
 for(const text of [show,address,publish])assert.equal(text.split(url).length-1,1,'Only the validated PR URL is interpolated');
 await setOwnership(true);
 assert.match(await page.locator('[data-pr-action=commit-push]').getAttribute('aria-label'),/Commit and push local fixes to the PR source branch/);
 assert.equal(await page.locator('[data-pr-action=commit-push]').evaluate(node=>node.scrollWidth<=node.clientWidth+1&&node.scrollHeight<=node.clientHeight+1),true,'Compact publication label is not clipped');
 if(width<=650)assert((await page.locator('[data-pr-action=commit-push]').boundingBox()).height>=44);
 for(const field of ['generation','thread','endpoint','viewerIsAuthor']){
  const before=sends.length;
  await page.evaluate(async field=>{
   const button=document.querySelector('[data-pr-action=commit-push]'),original=window.confirmProjectPrAction,previous=button.prContext[field];
   window.confirmProjectPrAction=async()=>{button.prContext[field]=field==='viewerIsAuthor'?false:'changed';return true;};
   try{await submitProjectPrAction(button);}finally{window.confirmProjectPrAction=original;button.prContext[field]=previous;}
  },field);
  assert.equal(sends.length,before,'Changed '+field+' invalidates publication confirmation');
 }
 const ownRows=rows;
 for(const state of ['DRAFT','CLOSED','MERGED','UNKNOWN']){
  rows=ownRows.map(row=>({...row,state}));await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);
  if(state==='DRAFT')assert.equal(await page.locator('[data-pr-action]').count(),0);
  else assert.equal(await page.locator('[data-pr-action=commit-push]').isDisabled(),true,'Publication is blocked for '+state);
 }
 rows=ownRows;snapshotStatus='unavailable';await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);
 assert.equal(await page.locator('[data-pr-action=commit-push]').isDisabled(),true,'Unavailable snapshots cannot authorize publication');
 snapshotStatus='ok';await setOwnership(false);
 assert.equal(await page.evaluate(()=>projectPrActionPrompt('unknown','https://forge.example/team/project/pull/42')),null);
 // Hidden ownership-inappropriate actions are also rejected at dispatch, even
 // if an old/detached control is cloned back into the current snapshot.
 async function forged(action,own){
  await setOwnership(own);const before=sends.length;
  await page.evaluate(async action=>{const real=document.querySelector('[data-pr-action]'),fake=document.createElement('button');fake.dataset.prAction=action;fake.prContext=real.prContext;fake.prPrompt=projectPrActionPrompt(action,real.prContext.url);real.after(fake);await submitProjectPrAction(fake);fake.remove();},action);
  assert.equal(sends.length,before,'Wrong ownership cannot dispatch '+action);
 }
 await forged('review',true);await forged('approve',true);await forged('post',true);await forged('post',undefined);await forged('address-comments',false);await forged('commit-push',false);await forged('commit-push',undefined);
 for(const own of [undefined,null,'true','false',0,1]){
  await setOwnership(own);
  assert.equal(await page.locator('[data-pr-action]').count(),8,'Unknown ownership retains disabled options for explanation');
  assert.equal(await page.locator('[data-pr-action]:disabled').count(),8);
  assert.equal(await page.locator('[data-pr-action=commit-push]').isEnabled(),false);
  assert.equal(await page.locator('[data-pr-action=post]').isEnabled(),false);
  assert.match(await page.locator('[data-pr-action=post]').getAttribute('title'),/ownership is unknown/);
  assert.match(await page.locator('[data-pr-action=review]').getAttribute('title'),/ownership is unknown/);
 }
 await setOwnership(false);
 assert.equal(await page.locator('.composer textarea').inputValue(),draft);
 // Busy empty composer would show Stop, but action must still send text once.
 if(width<=650){await page.locator('#project-prs-close').click();assert.equal(await page.locator('#settings-dialog').isVisible(),false);}
 await page.locator('#prompt').fill('');await page.evaluate(()=>{URL.revokeObjectURL(screenshotDrafts.get(selected).url);screenshotDrafts.delete(selected);composer();});
 if(width<=650)await open();
 await page.waitForFunction(()=>!busy);await page.evaluate(()=>composer());
 assert.equal(await page.locator('#send-button').getAttribute('aria-label'),'Stop agent',JSON.stringify(await page.evaluate(()=>({status:threads.find(t=>t.id===selected)?.status,text:document.getElementById('prompt').value,connectionReady,shot:screenshotDrafts.has(selected)}))));await click('post');assert.equal(sends.length,8);assert.equal(interrupts.length,0);
 if(width<=650){await page.locator('#project-prs-close').click();assert.equal(await page.locator('#settings-dialog').isVisible(),false);}
 await page.locator('#prompt').fill(draft);if(width<=650)await open();
 // In-flight action prevents every row action. A programmatic second click
 // cannot bypass the same submission lock.
 hold=true;
 {
  const confirmation=waitForPrConfirmation(page),clicked=page.locator('[data-pr-action=post]').click();
  await (await confirmation).accept();await clicked;
 }
 await page.waitForFunction(()=>sending);while(!release)await new Promise(r=>setTimeout(r,5));
 assert.equal(await page.locator('[data-pr-action]:disabled').count(),5);
 for(const button of await page.locator('[data-pr-action]').all())await button.evaluate(n=>n.click());assert.equal(sends.length,9);
 await page.evaluate(id=>selectThread(id),second);assert.equal(await page.locator('#settings-dialog').isVisible(),false);await page.locator('#prompt').fill('Other thread draft');release();hold=false;await page.waitForFunction(()=>!sending);
 assert.equal(await page.locator('#prompt').inputValue(),'Other thread draft');await page.evaluate(id=>selectThread(id),first);await page.waitForFunction(()=>!busy&&statusReady.has(selected));assert.equal(await page.locator('#prompt').inputValue(),draft);
 if(!await page.evaluate(()=>projectPrsIsOpen()))await open();else await page.waitForFunction(()=>!projectPrsRequest);
 // Even if the draft equals the action prompt, observed status must not clear it.
 await page.evaluate(text=>{document.getElementById('prompt').value=text;document.getElementById('prompt').dispatchEvent(new Event('input',{bubbles:true}));},sends.at(-1).text);submission={...submission,state:'observed'};await refresh();assert.equal(await page.locator('#prompt').inputValue(),sends.at(-1).text);
 for(const fixture of [{state:'DRAFT'},{state:'CLOSED'},{state:'MERGED'},{state:'UNKNOWN'},{url:'https://wrong.example/team/project/pull/42'}]){
  rows=[{number:42,url,title:'fixture',state:'OPEN',viewer_is_author:false,...fixture}];await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);
  if(fixture.state==='DRAFT')assert.equal(await page.locator('[data-pr-action]').count(),0);
  else assert.equal(await page.locator('[data-pr-action]:disabled').count(),5);
 }
 rows=[{number:42,url,title:'fixture',state:'OPEN',viewer_is_author:false}];snapshotStatus='unavailable';await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);assert.equal(await page.locator('[data-pr-action]:disabled').count(),5);
 snapshotStatus='ok';await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);
 // Connected busy sessions need no send/interrupt capability fields. A lost
 // listing disables the common mutation guard and never replays the action.
 assert.deepEqual(await page.locator('[data-pr-action]:disabled').allTextContents(),['Merge']);
 const beforeDisconnect=sends.length;disconnected=true;await refresh();
 assert.equal(await page.evaluate(()=>connectionReady),false);assert.equal(await page.locator('#send-button').isDisabled(),true);assert.equal(sends.length,beforeDisconnect);
 disconnected=false;await refresh();if(!await page.evaluate(()=>projectPrsIsOpen()))await open();else await page.waitForFunction(()=>!projectPrsRequest);
 assert.deepEqual(await page.locator('[data-pr-action]:disabled').allTextContents(),['Merge']);assert.equal(sends.length,beforeDisconnect);
 // Marks survive re-render and reload, and a new export clears even identical data/source time.
 assert.equal(await page.locator('.pr-action-sent').count(),4);
 if(!native){await page.reload();await page.waitForFunction(()=>!busy&&statusReady.has(selected));if(!await page.evaluate(()=>projectPrsIsOpen()))await open();else await page.waitForFunction(()=>!projectPrsRequest);assert.equal(await page.locator('.pr-action-sent').count(),4);}
 async function snapshotRefresh(){await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);}
 await snapshotRefresh();assert.equal(await page.locator('.pr-action-sent').count(),4,'Same export keeps activity');
 snapshotStatus='unavailable';await snapshotRefresh();assert.equal(await page.locator('.pr-action-sent').count(),4,'Last-good unavailable snapshot keeps activity');snapshotStatus='ok';await snapshotRefresh();
 await setOwnership(true);assert.equal(await page.locator('.pr-action-sent').count(),3,'Own-PR marks including publication survive ownership-aware filtering and reload');await setOwnership(false);
 snapshotId='b'.repeat(64);await snapshotRefresh();assert.equal(await page.locator('.pr-action-sent').count(),0,'New export clears all activity');
 replyState='rejected';const rejectedCount=sends.length;await click('review');assert.equal(sends.length,rejectedCount+1);assert.equal(await page.locator('.pr-action-sent').count(),0);submission=null;replyState='accepted';await refresh();
 // A late ack from the old export cannot recolor a new export loaded in flight.
 hold=true;release=null;
 await page.locator('[data-pr-action=review]').click();await page.waitForFunction(()=>sending);while(!release)await new Promise(r=>setTimeout(r,5));
 snapshotId='c'.repeat(64);await snapshotRefresh();release();hold=false;await page.waitForFunction(()=>!sending);
 assert.equal(await page.locator('.pr-action-sent').count(),0,'Old-export ack must not mark new export');
 const storageChecks=await page.evaluate(()=>{
   const one=projectPrActivityFor('fixture-one','forge.example/team/project','d'.repeat(64));
   const two=projectPrActivityFor('fixture-two','forge.example/team/project','d'.repeat(64));
   const otherRepo=projectPrActivityFor('fixture-one','forge.example/team/other','d'.repeat(64));
   one.actions['42:review']=12345;
   const isolated=!two.actions['42:review']&&!otherRepo.actions['42:review'];
   const raw=Object.getOwnPropertyDescriptor(Storage.prototype,'getItem'),write=Object.getOwnPropertyDescriptor(Storage.prototype,'setItem');
   let fallback=false;
   try{
     Storage.prototype.getItem=()=>{throw Error('blocked');};Storage.prototype.setItem=()=>{throw Error('blocked');};
     const entry=projectPrActivityFor('blocked','forge.example/team/project','e'.repeat(64));
     markProjectPrAction({activity:entry,number:42},'review');
     fallback=Boolean(projectPrActivityFor('blocked','forge.example/team/project','e'.repeat(64)).actions['42:review']);
   }finally{Object.defineProperty(Storage.prototype,'getItem',raw);Object.defineProperty(Storage.prototype,'setItem',write);}
   const actions={};
   for(let number=1;number<=100;number++)for(const action of ['review','rereview','approve','post','show-comments','address-comments','commit-push'])actions[number+':'+action]=12345;
   const key='harken.prActivity.'+encodeURIComponent('capacity-fixture')+'.'+encodeURIComponent('forge.example/team/project');
   localStorage.setItem(key,JSON.stringify({snapshot:'f'.repeat(64),actions}));
   const restored=projectPrActivityFor('capacity-fixture','forge.example/team/project','f'.repeat(64));
   const allSeven=Object.keys(restored.actions).length===700&&restored.actions['1:show-comments']===12345&&restored.actions['100:commit-push']===12345;
   return{isolated,fallback,allSeven,missing:projectPrActivityFor('fixture','forge.example/team/project',undefined)};
 });
 assert.deepEqual(storageChecks,{isolated:true,fallback:true,allSeven:true,missing:null});
 const before=sends.length;uncertain=true;await click('post');assert.equal(sends.length,before+1);assert.equal(await page.locator('[data-pr-action]:disabled').count(),5);assert.equal(await page.locator('.pr-action-sent').count(),0,'Uncertain send stays unmarked');await refresh();assert.equal(sends.length,before+1);
 if(!native){await page.reload();await page.waitForFunction(()=>!busy);assert.equal(sends.length,before+1);}
 assert.equal(uploads.length,0);assert.equal(interrupts.length,0);assert.deepEqual(errors,[]);await page.close();console.log('PASS: PR prompts, explicit external-write confirmation, exact URL/head/trust safeguards, draft/image isolation, send guards and no replay ('+(native?'native':width<=650?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const file=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-pr-action-'));const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base);await scenario(browser,base,{width:390});await scenario(browser,base,{native:true});}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
