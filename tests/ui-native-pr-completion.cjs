'use strict';
// Synthetic HTTP and mock-native review completions only; no forge or live CLI.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const {waitForPrConfirmation}=require('./pr-confirmation.cjs');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64),sha='c'.repeat(40),sha64='c'.repeat(64);
const url='https://forge.example/team/project/pull/42',repo='forge.example/team/project',otherUrl='https://forge.example/team/other/pull/42';
const title='Improve startup without losing saved conversation state';
const verdicts={approve:'No issues found. OK to approve.',nonblocking:'Non-blocking issues found. OK to approve or request another round.',changes:'Blocking issues found. Needs another round.',incomplete:'Review could not finish. No approval recommendation.'};
const nextSteps={approve:'Approve.',nonblocking:'Approve or request another round.',changes:'Address blocking issues and request re-review.',incomplete:'Review could not finish. Resolve the execution blocker.'};
const label=options=>options.native?'mock-native':options.width<650?'phone':'browser';
function envelope(command){const [name,...args]=command.split(' ');return '<command-name>'+name+'</command-name>\n<command-message>'+name.slice(1)+'</command-message>\n<command-args>'+args.join(' ')+'</command-args>';}
function footer(outcome='approve',extra={}){return '```harken-pr-review\n'+JSON.stringify({schema_version:1,url,number:42,reviewed_sha:sha,outcome,kind:'review',...extra})+'\n```';}
function result(outcome='approve',{kind='review',extra={},details='**Review details:** Checked the requested scope and relevant available validation evidence.'}={}){
 const heading=kind==='review'?'Review':'Re-review';
 return details+'\n\nStatus: '+heading+' '+(outcome==='incomplete'?'blocked':'completed')+' for [PR #42]('+url+'): '+title+'\n\nVerdict: '+verdicts[outcome]+'\n\n'+footer(outcome,{kind,...extra});
}
async function scenario(browser,base,options={}){
 const {native=false,width=1280}=options,context=await browser.newContext({viewport:{width,height:900}}),page=await context.newPage();
 const errors=[],sends=[],acks=[],unexpected=[];
 let messages=[],submission=null,seq=0,snapshotReads=0,holdRead=false,releaseRead=null;
 const defaultItem=()=>({number:42,url,title:'UNTRUSTED snapshot title',state:'OPEN',head_sha:sha,viewer_is_author:false});
 let items=[defaultItem()],repository=repo,snapshotStatus='ok',snapshotStale=false,snapshotTruncated=false;
 page.setDefaultTimeout(10000);page.on('pageerror',error=>errors.push(error.message));
 async function get(endpoint){
  const p=new URL(endpoint,base).pathname;
  if(p==='/api/health')return{server_version:'0.5.0',protocol_version:1};
  if(p==='/api/threads')return{project_prs_enabled:true,threads:[{id,title:'Native review fixture',project:'/fixture',cli:'claude',status:'idle'},{id:other,title:'Other fixture',project:'/other',cli:'claude',status:'idle'}]};
  if(p==='/api/submission')return{submission};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/project-prs'){
   snapshotReads++;const data={repository,items,status:snapshotStatus,stale:snapshotStale,truncated:snapshotTruncated,snapshot_id:'d'.repeat(64),ack_policy:'action',change_tracking:{generation:'e'.repeat(32),version:1}};
   if(holdRead){holdRead=false;await new Promise(resolve=>releaseRead=resolve);}return data;
  }
  return{messages:new URL(endpoint,base).searchParams.get('thread')===other?[]:messages};
 }
 function send(payload){
  assert(!payload.text.includes('UNTRUSTED'));sends.push(payload);
  submission={thread:payload.thread,request_id:payload.request_id,state:'accepted'};return{submission};
 }
 function ack(payload){
  acks.push(payload);assert.deepEqual(sends.at(-1).pr_action,{generation:payload.generation,version:payload.version,snapshot_id:payload.snapshot_id,number:42,action:payload.action});
  return{repository:repo,ack_policy:'action',change_tracking:{generation:'e'.repeat(32),version:1},number:42,handled_version:1,update_unseen:false};
 }
 if(native){
  await page.exposeFunction('fixtureInvoke',async(command,args)=>{
   if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');
   if(command==='app_info')return{version:'0.5.0',protocol_version:1};if(command==='connect')return{};
   if(command==='get_json')return get(args.path);
   if(command==='send_prompt')return send({thread:args.thread,request_id:args.requestId,text:args.text,...(args.prAction?{pr_action:args.prAction}:{})});
   if(command==='project_prs_seen')return ack(args.payload);
   unexpected.push(command);throw Error('Unexpected native mutation '+command);
  });
  await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});
 }
 await page.route('**/api/**',async route=>{
  const req=route.request(),p=new URL(req.url()).pathname;
  if(req.method()==='GET')return route.fulfill({json:await get(req.url())});
  if(p==='/api/send')return route.fulfill({json:send(req.postDataJSON())});
  if(p==='/api/project-prs/action')return route.fulfill({json:ack(req.postDataJSON())});
  unexpected.push(p);return route.abort();
 });
 // Everything except the local static fixture and intercepted API is forbidden.
 await page.route(urlObject=>urlObject.origin!==new URL(base).origin,route=>{unexpected.push(route.request().url());return route.abort();});
 const row=page.locator('.conversation-pr-actions'),approve=row.locator('[data-pr-action=approve]'),post=row.locator('[data-pr-action=post]');
 function review(command='/pr review '+url,{role='system',kind='command',outcome='approve',...reply}={}){
  const n=++seq;messages=[{id:'request-'+n,role,...(kind?{kind}:{}),text:command},{id:'result-'+n,role:'assistant',text:result(outcome,reply)}];return messages;
 }
 let fixtureOrigin=null;
 async function refresh(){await page.waitForFunction(()=>!busy);if(fixtureOrigin!==messages[0]?.id){fixtureOrigin=messages[0]?.id;await page.evaluate(()=>{visibleHistory.clear();conversationReviewViews.clear();conversationReviewView=null;conversationReviewBatchKey='';});}await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);}
 async function settled(){await page.waitForFunction(()=>!conversationReviewView||!conversationReviewView.loading);}
 async function render(){await refresh();await settled();}
 async function enabled(outcome='approve'){
  await render();assert.deepEqual(await row.locator('button').allTextContents(),['Re-review','Post comments','Approve']);
  assert.equal(await approve.isEnabled(),['approve','nonblocking'].includes(outcome));assert.equal(await post.isEnabled(),true);assert.equal(await row.locator('[data-pr-action=rereview]').isEnabled(),true);
 }
 async function rejected(reason,{mapped=false}={}){
  await render();assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,reason);
  if(!mapped&&await row.count()){assert(await row.evaluateAll(nodes=>nodes.every(node=>['unverified','superseded','disabled'].includes(node.dataset.state))),reason+' cannot create an active completion control');assert.equal(await row.locator('.conversation-pr-action-status').count(),await row.count(),'Every retained disabled row explains its reason');}
 }
 try{
  await page.goto(base+'/#token=fixture');
  if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
  await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
  await page.locator('#prompt').fill('Keep unsent draft');
  await page.evaluate(()=>{const file=new File(['fixture'],'fixture.png',{type:'image/png'});screenshotDrafts.set(selected,{file,url:URL.createObjectURL(file)});composer();});

  // A plain verdict or an unrequested footer cannot manufacture review actions.
  messages=[{id:'plain-result',role:'assistant',text:'Status: Review completed for [PR #42]('+url+'): '+title+'\n\nVerdict: '+verdicts.approve}];await rejected('Plain verdict without request/footer');
  messages=[{id:'example-request',role:'user',text:'Explain the following completion schema'},{id:'example-result',role:'assistant',text:result()}];await rejected('Footer under unrelated request');
  assert.equal(snapshotReads,0,'Unrecognized replies do not query the mapped snapshot');

  // Saved command ID and nearest turn are sufficient; no invented metadata IDs.
  review();await enabled();
  assert.equal(await page.evaluate(()=>conversationReviewView.candidate.promptId),messages[0].id);
  assert.equal(await page.evaluate(()=>conversationReviewView.candidate.native),true);
  const rendered=page.locator('[data-message-id="'+messages[1].id+'"] .markdown');
  assert.match(await rendered.innerText(),/^Review details:/);
  // WebKit includes one terminal block newline in innerText.
  assert((await rendered.innerText()).replace(/\n$/,'').endsWith('Status: Review completed for PR #42: '+title+'\n\nVerdict: '+verdicts.approve));
  assert.equal(await rendered.locator('a').last().getAttribute('href'),url);assert.equal(await rendered.locator('a').last().textContent(),'PR #42');
  assert.equal(await rendered.locator('.language-harken-pr-review').count(),0,'Matched footer is hidden display metadata');
  assert.equal(await page.evaluate(()=>projectPrsIsOpen()),false);assert.equal(await row.evaluate(node=>node.scrollWidth<=node.clientWidth),true);assert((await approve.boundingBox()).height>=44);
  const reads=snapshotReads;await refresh();await refresh();assert.equal(snapshotReads,reads,'Polling never repeatedly queries the forge mapping');
  assert.equal(sends.length,0,'Read-only native completion never sends a prompt automatically');assert.equal(acks.length,0);

  for(const command of ['/pr review '+url,'/pr review 42','/pr rereview '+url,'/pr rereview 42','/pr rereview --since '+sha+' '+url,'/pr rereview '+url+' --since '+sha,'/pr rereview --since '+sha64+' 42','/pr rereview 42 --since '+sha64]){
   const kind=command.startsWith('/pr rereview ')?'rereview':'review';review(command);
   // The human heading follows the command, not arbitrary footer metadata.
   messages[1].text=result('approve',{kind});await enabled();
   assert.equal(await page.evaluate(()=>conversationReviewView.candidate.promptId),messages[0].id);
  }
  for(const role of ['user','system']){review(envelope('/pr review '+url),{role,kind:null});await enabled();assert.equal(await page.evaluate(()=>conversationReviewView.candidate.promptId),messages[0].id);}
  assert.deepEqual(await page.evaluate(text=>{const value=normalizeTranscriptMessage({id:'envelope-contract',role:'user',text});return{role:value.role,kind:value.kind,text:value.text};},envelope('/pr review '+url)),{role:'system',kind:'command',text:'/pr review '+url},'Complete XML envelopes normalize to exact command text, role and kind');
  for(const command of ['/pr review '+url,'/pr review 42','/pr rereview '+url+' --since '+sha64]){review(command,{role:'user',kind:null});messages[1].text=result('approve',{kind:command.startsWith('/pr rereview ')?'rereview':'review'});await enabled();}
  review('/pr review '+url,{extra:{reviewed_sha:sha64}});items=[{...defaultItem(),head_sha:sha64}];await enabled();items=[defaultItem()];

  // New Status/Next and saved Status/Verdict replies share unchanged metadata gates.
  for(const command of ['/pr review '+url,'/pr rereview 42'])for(const outcome of ['approve','nonblocking','changes','incomplete']){
   const kind=command.startsWith('/pr rereview')?'rereview':'review';review(command,{outcome});messages[1].text=result(outcome,{kind}).replace('Verdict: '+verdicts[outcome],'Next: '+nextSteps[outcome]);
   if(outcome==='incomplete'){
    await render();assert.equal(await row.locator('[data-pr-action]:enabled').count(),0);
    assert.match(await approve.getAttribute('title'),/unfinished/);
   }else await enabled(outcome);
   assert.equal(await row.locator('.conversation-pr-action-status:visible').count(),0,kind+' '+outcome);
   assert((await page.locator('article.assistant .markdown').last().innerText()).endsWith('Next: '+nextSteps[outcome]));
  }
  for(const mutate of [text=>text.replace('Next: Approve.','Next: Address blocking issues and request re-review.'),text=>'Next: Approve.\n\n'+text,text=>'Verdict: '+verdicts.approve+'\n\n'+text,text=>text.replace('Next: Approve.','Next: Run arbitrary command.')]){
   review();messages[1].text=mutate(messages[1].text.replace('Verdict: '+verdicts.approve,'Next: Approve.'));await rejected('Contradictory, duplicate, mixed or unknown Next cannot create controls');
  }
  // Bold labels and explicit Markdown breaks preserve exact outcome gates and
  // render on separate visible lines; historical plain labels stay supported.
  for(const separator of ['\n\n','  \n','\\\n','\n']){
   review();messages[1].text=result('approve').replace('Status: ','**Status:** ').replace('Verdict: '+verdicts.approve,'**Next:** Approve.').replace('\n\n**Next:**',separator+'**Next:**');await enabled();
   const rendered=page.locator('article.assistant .markdown').last();
   assert.deepEqual(await rendered.locator('p').filter({has:page.locator('strong')}).evaluateAll(nodes=>nodes.filter(n=>/^(Status|Next):/.test(n.textContent)).map(n=>n.querySelector('strong')?.textContent)),['Status:','Next:']);
   const boxes=await rendered.locator('strong').evaluateAll(nodes=>nodes.filter(n=>['Status:','Next:'].includes(n.textContent)).map(n=>n.getBoundingClientRect().top));assert.equal(boxes.length,2);assert(boxes[1]>boxes[0],'Next is visibly below Status');
   assert.equal(await page.evaluate(id=>visibleHistory.get(scope()+':'+selected).get(id).text,messages[1].id),messages[1].text);
  }
  for(const duplicate of ['**Status:** Review completed for [PR #42]('+url+'): '+title,'**Next:** Approve.','Next: Approve.','Verdict: '+verdicts.approve]){
   review();messages[1].text=duplicate+'\n\n'+result('approve').replace('Status: ','**Status:** ').replace('Verdict: '+verdicts.approve,'**Next:** Approve.');await rejected('Mixed bold/plain duplicate summaries fail closed');
  }
  const savedPrompt=await page.evaluate(url=>projectPrReviewPrompt('review',url,true),url);review(savedPrompt,{role:'user',kind:null});await enabled();
  // New short panel requests use exactly the same labeled completion contract.
  for(const kind of ['review','rereview']){
   const prompt=await page.evaluate(({kind,url})=>projectPrActionPrompt(kind,url),{kind,url});
   assert(prompt.length<500);assert.match(prompt,/read-only subagent/);assert.match(prompt,/relevant validation evidence/);assert.match(prompt,/No code changes or external actions/);assert.match(prompt,/final Status and Next lines/);
   review(prompt,{role:'user',kind:null});messages[1].text=result('approve',{kind}).replace('Verdict: '+verdicts.approve,'Next: Approve.');await enabled();
   assert.equal(await page.evaluate(()=>conversationReviewView.candidate.native===true),false,'Short buttons are not misclassified as native commands');
  }
  for(const outcome of ['nonblocking','changes']){review('/pr review '+url,{outcome,details:'**Coverage:** Available evidence was assessed. Hardware was not personally run.\n\n**Required changes:** Provide the missing compatibility result before approval.'});await enabled(outcome);}
  for(const kind of ['review','rereview']){
   review('/pr '+kind+' '+url,{outcome:'incomplete',details:'**Blocker:** The current diff could not be fetched; no assessment was completed.'});messages[1].text=result('incomplete',{kind,details:'**Blocker:** The current diff could not be fetched; no assessment was completed.'});await render();
   assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'Incomplete native review has no enabled external-action buttons');assert.equal(await row.locator('.conversation-pr-action-status:visible').count(),0);
   assert.match(await approve.getAttribute('aria-description'),/unfinished.*no next-action recommendation/i);
   assert((await page.locator('article.assistant .markdown').last().innerText()).endsWith('Verdict: '+verdicts.incomplete));assert.equal(sends.length,0);
  }

  const invalidReplies=[
   ['missing footer',text=>text.slice(0,text.indexOf('```harken-pr-review'))],
   ['unclosed footer',text=>text.slice(0,-3)],
   ['quoted footer',text=>text.replace(footer(),'> '+footer().replaceAll('\n','\n> '))],
   ['nested fenced example',text=>'````text\n'+text+'\n````'],
   ['top-level schema example',()=> 'Here is a completion schema example:\n\n'+footer()],
   ['quoted completion',text=>'> '+text.replaceAll('\n','\n> ')],
   ['wrong footer URL',text=>text.replace(footer(),footer('approve',{url:otherUrl}))],
   ['wrong linked URL',text=>text.replace(']('+url+')',']('+otherUrl+')')],
   ['URL suffix mismatch',text=>text.replace(footer(),footer('approve',{url:url+'/'}))],
   ['wrong PR number',text=>text.replace(footer(),footer('approve',{number:43}))],
   ['invalid reviewed head',text=>text.replace(footer(),footer('approve',{reviewed_sha:'short'}))],
   ['uppercase reviewed head',text=>text.replace(footer(),footer('approve',{reviewed_sha:'C'.repeat(40)}))],
   ['wrong kind',text=>text.replace(footer(),footer('approve',{kind:'rereview'}))],
   ['extra metadata field',text=>text.replace(footer(),footer('approve',{command:'approve'}))],
   ['wrong schema',text=>text.replace(footer(),footer('approve',{schema_version:2}))],
   ['unknown outcome',text=>text.replace(footer(),footer('ready'))],
   ['duplicate footer',text=>text+'\n\n'+footer()],
   ['unlinked status',text=>text.replace('[PR #42]('+url+')','PR #42')],
   ['contradictory status label',text=>text.replace('Status: Review completed','Status: Re-review completed')],
   ['blocked status with approve metadata',text=>text.replace('Status: Review completed','Status: Review blocked')],
   ['contradictory verdict',text=>text.replace('Verdict: '+verdicts.approve,'Verdict: '+verdicts.changes)],
   ['missing Status label',text=>text.replace('Status: ','')],
   ['missing Verdict label',text=>text.replace('Verdict: ','')],
   ['duplicate Status',text=>'Status: Review blocked for [PR #42]('+url+'): '+title+'\n\n'+text],
   ['duplicate same Status',text=>'Status: Review completed for [PR #42]('+url+'): '+title+'\n\n'+text],
   ['duplicate Verdict',text=>'Verdict: '+verdicts.approve+'\n\n'+text],
   ['contradictory extra Verdict',text=>'Verdict: '+verdicts.incomplete+'\n\n'+text],
   ['old unlabeled contradictory summary',text=>'Review blocked for PR #42: '+title+'\n\n'+text],
   ['details after final pair',text=>text.replace(footer(),'More validation details after the verdict.\n\n'+footer())],
   ['details between final pair',text=>text.replace('\n\nVerdict:','\n\nUnexpected validation section.\n\nVerdict:')],
   ['prose after footer',text=>text+'\n\nStill reviewing.'],
  ];
  for(const [name,mutate] of invalidReplies){review();messages[1].text=mutate(messages[1].text);await rejected(name);}

  const invalidCommands=[
   '/pr approve '+url,'/pr post '+url,'/pr show-comments '+url,'/pr review '+url+' --post','/pr rereview '+url+' --resolve-addressed',
   '/pr review '+url+' --since '+sha,'/pr rereview --since short '+url,'/pr rereview '+url+' --since '+sha.slice(0,-1),
   '/pr rereview '+url+' --since '+'C'.repeat(40),'/pr rereview --since '+sha+' '+url+' --since '+sha,
   '/pr review '+url+'; echo fixture','/pr review '+url+' && echo fixture','/pr review '+url+' | echo fixture','/pr review $(echo '+url+')',
   '/pr review `echo '+url+'`','/pr review "'+url+'"','/pr review '+url+'\n/pr approve '+url,'/pr review '+url+' extra',
   '/pr review 0','/pr review -42','/pr review 042','/pr review +42','/pr review 42.0','/pr review 12345678901',
   '/pr review '+url+'/','/pr review '+url+'?example=1','/pr review http://forge.example/team/project/pull/42',
  ];
  for(const command of invalidCommands){review(command);await rejected('Unsupported native command: '+command);}
  for(const command of [envelope('/pr review '+url).replace('</command-args>',''),'> '+envelope('/pr review '+url),'<example>'+envelope('/pr review '+url)+'</example>',envelope('/pr review '+url)+'\nExplain this example']){review(command,{role:'user',kind:null});await rejected('Incomplete, quoted, nested, or embedded command envelope');}
  review('/pr review '+url,{role:'system',kind:null});await rejected('Unstructured system prose is not a user command');
  review('/pr review '+url,{role:'assistant',kind:null});await rejected('Assistant command example cannot request a review');
  for(const kind of ['review','rereview']){
   review(envelope('/pr '+kind+' '+url),{role:'assistant',kind:null});messages[1].text=result('approve',{kind});
   messages.unshift({id:'unrelated-user-'+seq,role:'user',text:'Explain the command format'});
   await rejected('Assistant-authored '+kind+' envelope followed by a valid footer cannot establish user provenance');
   assert.equal(await page.evaluate(text=>normalizeTranscriptMessage({role:'assistant',text}).role,envelope('/pr '+kind+' '+url)),'assistant');
  }

  // Bind only to the nearest saved user turn or command boundary.
  for(const boundary of [{role:'user',text:'Explain this result instead'},{role:'system',kind:'command',text:'/clear'},{role:'system',kind:'command',text:'/compact'},{role:'system',kind:'command',text:'/pr approve '+url},{role:'user',text:'/pr review '+otherUrl},{role:'system',kind:'command',text:'/pr rereview '+url}]){
   review();messages.splice(1,0,{id:'boundary-'+seq,...boundary});await rejected('Nearest user/command boundary prevents stale binding');
  }
  review();messages.splice(1,0,{id:'status-'+seq,role:'system',text:'Read-only tool finished.'});await enabled();
  review();messages.push({id:'next-user-'+seq,role:'user',text:'Another task'});await enabled();assert.equal(await row.evaluate(node=>node.parentElement.dataset.messageId),messages[1].id,'Unrelated chat preserves controls on the original review');
  review();delete messages[0].id;await rejected('Missing saved prompt ID');
  review();assert.equal(await page.evaluate(raw=>conversationPrCompletionCandidate([raw[0],{...raw[0]},raw[1]]),messages),null,'Duplicate saved prompt IDs are rejected before display; HTTP history otherwise deduplicates by ID');

  // Bare numbers require one complete, fresh, project-mapped identity and head.
  for(const changed of [{viewer_is_author:true},{viewer_is_author:undefined},{head_sha:'f'.repeat(40)},{head_sha:undefined},{state:'DRAFT'},{state:'CLOSED'},{state:'MERGED'},{state:'UNKNOWN'},{url:otherUrl}]){
   items=[{...defaultItem(),...changed}];review('/pr review 42');await rejected('Numeric target mapping/ownership/head/state guard '+JSON.stringify(changed),{mapped:true});
  }
  items=[defaultItem()];
  for(const change of ['stale','truncated','unavailable','repository-mismatch','repository-missing','repository-ambiguous','empty-items','duplicate-number']){
   snapshotStale=change==='stale';snapshotTruncated=change==='truncated';snapshotStatus=change==='unavailable'?'unavailable':'ok';
   repository=change==='repository-mismatch'?'forge.example/team/other':change==='repository-missing'?undefined:change==='repository-ambiguous'?[repo,'forge.example/team/other']:repo;
   items=change==='empty-items'?[]:change==='duplicate-number'?[defaultItem(),{...defaultItem(),url:otherUrl}]:[defaultItem()];
   review('/pr review 42');await rejected('Numeric PR must have unique fresh complete repository mapping: '+change,{mapped:true});
  }
  repository=repo;items=[defaultItem()];snapshotStatus='ok';snapshotStale=false;snapshotTruncated=false;
  review('/pr review 42',{extra:{reviewed_sha:undefined}});await rejected('Numeric footer missing reviewed head');
  for(const command of ['/pr review '+url,'/pr review 42']){items=[{...defaultItem(),head_sha:'f'.repeat(40)}];review(command);await rejected('Full URL and numeric commands both require matching current mapped head',{mapped:true});}items=[defaultItem()];

  // Local-journal echo suppression must not remove raw command-to-footer binding.
  review();
  const hiddenRequestId=messages[0].id;
  const hiddenApprove=page.locator(`[data-message-id="${messages[1].id}"] .conversation-pr-actions [data-pr-action=approve]`);
  // Start this independent command in its own history, as refresh() does for
  // the other fixtures. A real poll must not resurrect the preceding fixture.
  await render();
  const hidden=await page.evaluate(({id,raw})=>{
   const retained=raw.map(normalizeTranscriptMessage);
   const displayed=displayTranscriptMessages(retained,[{text:retained[0].text,transcriptSeen:true,transcriptId:retained[0].id}]);
   previous='';renderConversationMessages(id,displayed,'',true,retained);
   return{displayedIds:displayed.map(message=>message.id),rawIds:retained.map(message=>message.id),promptId:conversationReviewView?.candidate.promptId,echoCount:document.querySelectorAll('[data-message-id="'+raw[0].id+'"]').length,footerCount:document.querySelectorAll('[data-message-id="'+raw[1].id+'"] .language-harken-pr-review').length};
  },{id,raw:messages});
  await settled();assert(!hidden.displayedIds.includes(hiddenRequestId));assert(hidden.rawIds.includes(hiddenRequestId));assert.equal(hidden.promptId,hiddenRequestId);
  assert.equal(hidden.echoCount,0,'Matched command echo stays hidden at the tested render, before an independent polling render');
  assert.equal(hidden.footerCount,0);
  assert(await hiddenApprove.isVisible());assert(await hiddenApprove.isEnabled());
  await render();
  assert(await hiddenApprove.isVisible());assert(await hiddenApprove.isEnabled());
  assert.equal(await approve.count(),1,'Polling keeps exactly one approval for this independent command');

  const retainedIds=await page.evaluate(({url})=>{
   const old='2020-01-01T00:00:00Z',raw=[];
   for(let i=0;i<25;i++)raw.push({id:'retained-command-'+i,role:'system',kind:'command',text:'/pr '+(['review','rereview','address-comments'][i%3])+' '+url,timestamp:old},{id:'retained-result-'+i,role:'assistant',text:'Saved read-only assessment '+i,timestamp:old});
   return retainRecentExchanges(raw,Date.parse('2026-12-23T00:00:00Z')).map(message=>message.id);
  },{url});
  assert.deepEqual(retainedIds,Array.from({length:20},(_,i)=>['retained-command-'+(i+5),'retained-result-'+(i+5)]).flat(),'UI retains the last 20 native-command exchanges at any age, without splitting answers from commands');

  // Canonical native Address comments binds only an exact full-URL command to
  // a labeled six-field fixes result; it grants no publication by itself.
  const publish=row.locator('[data-pr-action=commit-push]');
  function fixes(command='/pr address-comments '+url,{outcome='ready',extra={},role='system',kind='command'}={}){
   const n=++seq,next={ready:'Commit and push prepared fixes.',none:'No publication needed.',incomplete:'Resolve preparation blockers before publishing.'}[outcome];
   messages=[{id:'fix-request-'+n,role,...(kind?{kind}:{}),text:command},{id:'fix-result-'+n,role:'assistant',text:'Per-comment evidence and actual candidate tests.\n\n**Status:** Address comments '+(outcome==='incomplete'?'blocked':'completed')+' for [PR #42]('+url+'): '+title+'\n\n**Next:** '+next+'\n\n```harken-pr-fixes\n'+JSON.stringify({schema_version:1,url,number:42,head_sha:sha,outcome,kind:'address-comments',...extra})+'\n```'}];return messages;
  }
  async function prepared(){await render();assert.deepEqual(await row.locator('button').allTextContents(),['Commit & push']);assert.equal(await publish.isEnabled(),true);assert.equal(await page.locator('[data-message-id="'+messages[1].id+'"] .language-harken-pr-fixes').count(),0);}
  items=[{...defaultItem(),viewer_is_author:true}];
  for(const origin of [{},{role:'user',kind:null}]){fixes(undefined,origin);await prepared();assert.equal(await page.evaluate(()=>conversationReviewView.candidate.native),true);assert.equal(await page.evaluate(()=>conversationReviewView.candidate.promptId),messages[0].id);}
  fixes(envelope('/pr address-comments '+url),{role:'user',kind:null});await prepared();
  assert.equal(sends.length,0,'Native fixes completion never publishes automatically');
  let fixesDialog=waitForPrConfirmation(page),fixesClick=publish.click(),fixesConsent=await fixesDialog;assert.match(fixesConsent.message(),/Commit and push local fixes/);await fixesConsent.dismiss();await fixesClick;assert.equal(sends.length,0);
  const originalFixId=messages[1].id;messages.push({id:'fix-question',role:'user',text:'Where is the candidate?'},{id:'fix-answer',role:'assistant',text:'It remains local.'});await render();assert.equal(await publish.isEnabled(),true);assert.equal(await row.evaluate(node=>node.parentElement.dataset.messageId),originalFixId);
  for(const outcome of ['none','incomplete']){fixes(undefined,{outcome});await render();assert.equal(await publish.isDisabled(),true);assert.equal(await row.locator('.conversation-pr-action-status:visible').count(),0);assert.match(await publish.getAttribute('title'),/unfinished|No actionable reviewer comments|No verified local fixes/);}
  for(const change of [{viewer_is_author:false},{viewer_is_author:undefined},{head_sha:undefined},{head_sha:'f'.repeat(40)},{state:'DRAFT'},{state:'CLOSED'}]){items=[{...defaultItem(),viewer_is_author:true,...change}];fixes();await rejected('Native preparation needs own open matching head',{mapped:true});}items=[{...defaultItem(),viewer_is_author:true}];
  for(const flag of ['stale','truncated','unavailable']){snapshotStale=flag==='stale';snapshotTruncated=flag==='truncated';snapshotStatus=flag==='unavailable'?'unavailable':'ok';fixes();await rejected('Native preparation requires fresh complete snapshot',{mapped:true});}snapshotStale=false;snapshotTruncated=false;snapshotStatus='ok';
  for(const command of ['/pr address comments '+url,'/pr address-comments 42','/pr address-comments '+url+' --post','/pr address-comments '+url+' extra','/pr address-comments '+url+'; echo fixture','/pr address-comments '+url+'\n/pr merge '+url,'/pr address-comments '+url+'/','/pr address-comments '+url+'?a=1','/pr address-comments http://forge.example/team/project/pull/42','Please address comments on '+url,'> /pr address-comments '+url]){fixes(command);await rejected('Unsupported Address comments origin: '+command);}
  fixes('/pr address-comments '+url,{role:'assistant',kind:null});messages.unshift({id:'unrelated-fix-example',role:'user',text:'Explain command examples'});await rejected('Assistant cannot initiate local preparation');
  for(const extra of [{head_sha:'short'},{head_sha:'C'.repeat(40)},{url:otherUrl},{number:43},{kind:'review'},{outcome:'approve'},{extra:true}]){fixes(undefined,{extra});await rejected('Malformed fixes metadata cannot publish');}
  for(const extra of [{head_sha:undefined},{schema_version:undefined},{kind:undefined},{number:undefined}]){fixes(undefined,{extra});await rejected('Missing required fixes metadata');}
  for(const mutate of [text=>text+'\n\n'+text.slice(text.indexOf('```harken-pr-fixes')),text=>text.slice(0,-3),text=>text.replace('**Status:**','**Status:** Duplicate status\n\n**Status:**'),text=>text.replace('**Next:** Commit and push prepared fixes.','**Next:** Commit and push prepared fixes.\n\n**Next:** Commit and push prepared fixes.'),text=>text.replace('\n\n**Next:**','\n\nUnexpected text between final labels.\n\n**Next:**'),text=>text+'\n\nMore prose after footer']){fixes();messages[1].text=mutate(messages[1].text);await rejected('Duplicate, missing, misplaced or unclosed native fixes completion');}
  fixes();messages[1].text=messages[1].text.replace('Commit and push prepared fixes.','Resolve preparation blockers before publishing.');await rejected('Contradictory readiness prose');
  fixes();messages[1].text='Only a ready-looking sentence, no labeled assessment.\n\n'+messages[1].text.slice(messages[1].text.indexOf('```harken-pr-fixes'));await rejected('Footer alone is not an assessed preparation');
  fixes();messages.splice(1,0,{id:'interleaved-fix-user',role:'user',text:'An unrelated task before completion'});await rejected('Never guess an interleaved preparation origin');
  for(const incomplete of [false,true]){const older=fixes().map(row=>({...row})),newer=fixes(undefined,{outcome:'incomplete'}).map(row=>({...row}));messages=[older[0],newer[0],...(incomplete?[newer[1]]:[]),older[1]];await rejected('Overlapping native preparations cannot bind delayed output');}
  for(const boundary of [{role:'user',text:'/pr address comments '+url},{role:'user',text:'/pr address-comments 42'},{role:'system',kind:'command',text:'/clear'}]){fixes();messages.push({id:'fix-boundary-'+seq,...boundary});await render();assert.equal(await row.count(),1,'Later workflow boundary preserves disabled historical preparation');assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'Later workflow boundary cannot revive old preparation authority');assert.match(await row.textContent(),/Superseded/);}
  items=[defaultItem()];

  // External writes still need explicit modal consent, current session and head.
  review();await enabled();
  let dialog=waitForPrConfirmation(page),click=approve.click(),confirmation=await dialog;
  assert.match(confirmation.message(),/Approve this PR.*notify its author/);assert(confirmation.message().includes(url));assert.equal(sends.length,0);await confirmation.dismiss();await click;assert.equal(sends.length,0);assert.equal(acks.length,0);
  for(const action of ['approve','post']){
   await page.evaluate(async action=>{const original=window.confirmProjectPrAction;window.confirmProjectPrAction=async()=>{threadSelectionEpoch++;return true;};try{await submitProjectPrAction(document.querySelector('.conversation-pr-actions [data-pr-action='+action+']'));}finally{window.confirmProjectPrAction=original;}},action);
   assert.equal(sends.length,0,'Consent cannot survive session selection changes: '+action);review();await enabled();
  }
  // Read both disabled states before a polling refresh can reverify this fixture.
  assert.deepEqual(await row.evaluate(node=>{
   updateConversationReadiness(false);
   const blocked=['approve','post'].map(action=>node.querySelector('[data-pr-action='+action+']').disabled);
   updateConversationReadiness(true);
   return [...blocked,node.querySelector('[data-pr-action=approve]').disabled];
  }),[true,true,false]);
  dialog=waitForPrConfirmation(page);click=approve.click();confirmation=await dialog;await confirmation.accept();await click;await page.waitForFunction(()=>!sending);
  assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'An attempted approval retires the saved assessment to prevent replay, without claiming completion');
  assert.equal(sends.length,1);assert.equal(acks.length,1);assert.match(sends[0].text,/Complete any missing current-head review and verify my feedback/);assert.match(sends[0].text,/selected review context is commit c{40}\. Verify that review and stop if the live head changed/);assert(sends[0].text.length<800);assert(!sends[0].attachment_ids);
  assert.equal(await page.locator('#prompt').inputValue(),'Keep unsent draft');assert.equal(await page.evaluate(()=>screenshotDrafts.has(selected)),true);submission=null;await refresh();
  review('/pr review '+url,{outcome:'changes',details:'**Coverage:** Some hardware evidence is unavailable.\n\n**Required changes:** Supply current compatibility evidence; approval remains blocked.'});await enabled('changes');
  const sentBefore=sends.length;dialog=waitForPrConfirmation(page);click=post.click();confirmation=await dialog;assert.match(confirmation.message(),/Post review comments and notify the PR author/);assert.equal(sends.length,sentBefore);await confirmation.accept();await click;await page.waitForFunction(()=>!sending);
  assert.equal(sends.length,2);assert.equal(acks.length,2);assert.match(sends[1].text,/this conversation's verified, unposted review findings/);assert.match(sends[1].text,/selected review context is commit c{40}/);assert(sends[1].text.length<700);submission=null;await refresh();

  review('/pr review '+url,{outcome:'nonblocking'});await enabled('nonblocking');
  assert.equal(await page.locator('#pr-confirm-dialog').isVisible(),false);
  await row.locator('[data-pr-action=rereview]').click();await page.waitForFunction(()=>!sending);
  assert.equal(await page.locator('#pr-confirm-dialog').isVisible(),false,'Explicit read-only Re-review needs no external-write confirmation');assert.equal(sends.length,3);assert.equal(acks.length,3);
  assert.equal(sends[2].text,await page.evaluate(url=>projectPrActionPrompt('rereview',url),url));assert.match(sends[2].text,/final Status and Next lines/);assert.match(sends[2].text,/No code changes or external actions/);assert.equal(await page.locator('#prompt').inputValue(),'Keep unsent draft');submission=null;await refresh();

  items=[{...defaultItem(),viewer_is_author:true}];fixes();await prepared();
  dialog=waitForPrConfirmation(page);click=publish.click();confirmation=await dialog;assert.equal(sends.length,3);await confirmation.accept();await click;await page.waitForFunction(()=>!sending);
  assert(sends.at(-1).text.includes('Verify live review history per recipient. Skip effective approvals on any head or uncertain evidence.'));assert.equal(sends.length,4);assert.equal(acks.length,4);assert.match(sends.at(-1).text,/Commit and push the prepared local fixes for my PR/);assert.match(sends.at(-1).text,/remote PR head c{40}/);assert.equal(await page.locator('#prompt').inputValue(),'Keep unsent draft');assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'Publication attempt retires preparation immediately without waiting for transcript echo');await refresh();assert.equal(await row.locator('[data-pr-action]:enabled').count(),0,'Polling accepted publication cannot resurrect the prepared publication control');submission=null;items=[defaultItem()];await refresh();

  review();holdRead=true;releaseRead=null;await refresh();await page.waitForFunction(()=>conversationReviewView?.loading);
  assert.equal(typeof releaseRead,'function');await page.evaluate(id=>selectThread(id),other);releaseRead();await page.waitForFunction(()=>!busy&&statusReady.has(selected));assert.equal(await row.count(),0,'Late old-thread snapshot never restores review actions');
  assert.equal(sends.length,4,'Only three separately confirmed writes and one explicitly clicked read-only Re-review sent requests');assert.equal(acks.length,4);assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
  console.log('PASS: native review/rereview/address-comments parsing, strict labeled footer, full-URL fixes origin and ambiguity guards, mapped ownership/head, hidden echoes, 20-command retention, separate publication confirmation, no automatic sends ('+label(options)+')');
 }finally{await context.close();}
}
(async()=>{
 const server=http.createServer((req,res)=>{
  const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';
  if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();
  res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const scratch=fs.mkdtempSync(path.join(os.tmpdir(),'harken-native-pr-completion-'));let browser;const failures=[];
 try{
  assert(!scratch.startsWith('/home/'),'Run with TMPDIR in a fresh scratch directory outside HOME');
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:scratch}});
  const base='http://127.0.0.1:'+server.address().port;
  for(const options of [{},{width:390},{native:true}]){try{await scenario(browser,base,options);}catch(error){failures.push({scenario:label(options),error});console.error('FAIL ('+label(options)+'):',error);}}
 }finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(scratch,{recursive:true,force:true});}
 if(failures.length)throw Error(failures.length+' native PR completion scenario(s) failed: '+failures.map(failure=>failure.scenario).join(', '));
})().catch(error=>{console.error(error);process.exitCode=1;});
