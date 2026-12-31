'use strict';
// Synthetic saved review history only. No live forge, CLI, or network service.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const {waitForPrConfirmation}=require('./pr-confirmation.cjs');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64),sha='c'.repeat(40),repo='forge.example/team/project';
const url=number=>'https://'+repo+'/pull/'+number;
function result(number=42,outcome='approve',kind='review'){
 const next={approve:'Approve.',changes:'Address blocking issues and request re-review.',incomplete:'Review could not finish. Resolve the execution blocker.'}[outcome];
 return 'Checked scope and available validation evidence.\n\n**Status:** '+(kind==='review'?'Review':'Re-review')+' '+(outcome==='incomplete'?'blocked':'completed')+' for [PR #'+number+']('+url(number)+'): Preserve saved state\n\n**Next:** '+next+'\n\n```harken-pr-review\n'+JSON.stringify({schema_version:1,url:url(number),number,reviewed_sha:sha,outcome,kind})+'\n```';
}
async function scenario(browser,base,{native=false,width=1280}={}){
 const context=await browser.newContext({viewport:{width,height:900}}),page=await context.newPage(),errors=[],sends=[],acks=[],unexpected=[];
 let messages=[],submission=null,reads=0,seq=0,hold=false,release=null,uncertain=false;
 let items=[42,43].map(number=>({number,url:url(number),title:'Untrusted title',state:'OPEN',head_sha:sha,viewer_is_author:false}));
 let stale=false,truncated=false,status='ok',failSnapshot=false;
 page.on('pageerror',error=>errors.push(error.message));page.setDefaultTimeout(10000);
 async function get(endpoint){
  const parsed=new URL(endpoint,base),p=parsed.pathname;
  if(p==='/api/health')return{server_version:'0.5.0',protocol_version:1};
  if(p==='/api/threads')return{project_prs_enabled:true,threads:[{id,title:'Review fixture',project:'/fixture',cli:'claude',status:'idle'},{id:other,title:'Other fixture',project:'/other',cli:'claude',status:'idle'}]};
  if(p==='/api/submission')return{submission};if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/project-prs'){
   reads++;if(failSnapshot)throw Error('Snapshot temporarily unavailable');const snapshot={repository:repo,items,status,stale,truncated,snapshot_id:'d'.repeat(64),ack_policy:'action',change_tracking:{generation:'e'.repeat(32),version:1}};
   if(hold){hold=false;await new Promise(resolve=>release=resolve);}return snapshot;
  }
  return{messages:parsed.searchParams.get('thread')===other?[]:messages.map(message=>({timestamp:new Date().toISOString(),...message}))};
 }
 function send(payload){sends.push(payload);if(uncertain)throw Error('Synthetic uncertain delivery');submission={thread:payload.thread,request_id:payload.request_id,state:'accepted'};return{submission};}
 function ack(payload){acks.push(payload);return{repository:repo,number:payload.number,ack_policy:'action',change_tracking:{generation:'e'.repeat(32),version:1},handled_version:1,update_unseen:false};}
 if(native){
  await page.exposeFunction('fixtureInvoke',async(command,args)=>{
   if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');
   if(command==='app_info')return{version:'0.5.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return get(args.path);
   if(command==='send_prompt')return send({thread:args.thread,request_id:args.requestId,text:args.text,...(args.prAction?{pr_action:args.prAction}:{})});
   if(command==='project_prs_seen')return ack(args.payload);unexpected.push(command);throw Error('Unexpected native action');
  });
  await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});
 }
 await page.route('**/api/**',async route=>{
  const request=route.request(),p=new URL(request.url()).pathname;
  if(request.method()==='GET'){try{return route.fulfill({json:await get(request.url())});}catch{return route.fulfill({status:503,json:{error:'Snapshot temporarily unavailable'}});}}
  if(p==='/api/send'){try{return route.fulfill({json:send(request.postDataJSON())});}catch{return route.abort();}}
  if(p==='/api/project-prs/action')return route.fulfill({json:ack(request.postDataJSON())});unexpected.push(p);return route.abort();
 });
 await page.route(value=>value.origin!==new URL(base).origin,route=>{unexpected.push(route.request().url());return route.abort();});
 const rows=page.locator('.conversation-pr-actions'),article=key=>page.locator('[data-message-id="'+key+'"]'),buttons=key=>article(key).locator('.conversation-pr-actions');
 async function refresh(){await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy&&[...conversationReviewViews.values()].every(view=>!view.loading));}
 function review(number=42,outcome='approve',{kind='review',command=false}={}){
  const n=++seq;return[{id:'request-'+n,role:command?'system':'user',...(command?{kind:'command'}:{}),text:command?'/pr '+kind+' '+url(number):null},{id:'result-'+n,role:'assistant',text:result(number,outcome,kind)}];
 }
 async function fixed(number=42,outcome='approve',options={}){const pair=review(number,outcome,options);if(!options.command)pair[0].text=await page.evaluate(({kind,url})=>projectPrActionPrompt(kind,url),{kind:options.kind||'review',url:url(number)});return pair;}
 const unrelated=n=>[{id:'question-'+n,role:'user',text:'Describe the UI layout'},{id:'answer-'+n,role:'assistant',text:'The layout remains unchanged.'}];
 try{
  await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
  await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
  await page.locator('#prompt').fill('Keep my unsent draft');
  const first=await fixed();messages=[...first];await refresh();assert.equal(await buttons(first[1].id).locator('[data-pr-action=approve]').isEnabled(),true);
  const firstReads=reads;messages.push(...unrelated(1));await refresh();await refresh();
  assert.equal(reads,firstReads,'Unrelated chat does not poll mapped snapshots per result');
  assert.equal(await buttons(first[1].id).locator('[data-pr-action=approve]').isEnabled(),true,'Review controls remain on original saved result');
  assert.equal(await article(first[1].id).locator('.language-harken-pr-review').count(),0);assert.equal(await article('answer-1').locator('.conversation-pr-actions').count(),0);
  assert.equal(await page.evaluate(id=>visibleHistory.get(scope()+':'+selected).get(id).text,first[1].id),first[1].text,'Raw saved review remains unchanged');

  const second=await fixed(43,'changes',{command:true});messages.push(...second,...unrelated(2));const beforeBatch=reads;await refresh();
  assert.equal(reads,beforeBatch+1,'Two PR results share one exact mapped read');assert.equal(await rows.count(),2);
  assert.equal(await buttons(first[1].id).locator('[data-pr-action=approve]').isEnabled(),true);
  assert.equal(await buttons(second[1].id).locator('[data-pr-action=approve]').isDisabled(),true);assert.equal(await buttons(second[1].id).locator('[data-pr-action=post]').isEnabled(),true);
  assert.equal(await page.locator('.language-harken-pr-review').count(),0);

  // New same-PR work retires its earlier assessment, even before completion.
  const partial=await fixed(42,'incomplete',{command:true});messages.push(partial[0]);await refresh();assert.equal(await buttons(first[1].id).locator('[data-pr-action]:enabled').count(),0);assert.equal(await buttons(second[1].id).count(),1);assert.equal(await buttons(first[1].id).count(),1,'Superseded row remains visible');assert.match(await buttons(first[1].id).textContent(),/Superseded/);
  messages.push(partial[1],...unrelated(3));await refresh();assert.equal(await buttons(partial[1].id).locator('[data-pr-action]:enabled').count(),0);assert.equal(await buttons(first[1].id).locator('[data-pr-action]:enabled').count(),0);

  // Interleaved saved legacy responses have no trustworthy originating turn.
  const interleaved=await fixed(42,'changes',{command:true});messages.push(interleaved[0],{id:'intervening-user',role:'user',text:'A different task while review is running'},interleaved[1],...unrelated(4));await refresh();
  assert.equal(await article(interleaved[1].id).locator('.language-harken-pr-review').count(),0,'Exact recognized display metadata stays hidden');
  assert.doesNotMatch(await article(interleaved[1].id).innerText(),/Review metadata hidden for display only\.|The originating review request cannot be verified for this response; no review actions are available\./);assert.equal(await article(interleaved[1].id).locator('.conversation-pr-provenance').count(),0);assert.equal(await buttons(interleaved[1].id).locator('[data-pr-action]:enabled').count(),0);assert.equal(await buttons(partial[1].id).locator('[data-pr-action]:enabled').count(),0);
  // Both review kinds retain clean prose/Status/Next and hidden metadata without
  // granting origin authority or enabling actions for ambiguous responses.
  for(const kind of ['review','rereview']){
   const clean=await fixed(43,'changes',{kind,command:true});messages.push(clean[0],{id:'display-boundary-'+kind,role:'user',text:'Another task before completion'},clean[1]);await refresh();
   const rendered=article(clean[1].id),markdown=rendered.locator('.markdown');
   assert.equal(await rendered.locator('.conversation-pr-provenance,.language-harken-pr-review').count(),0);
   assert.doesNotMatch(await rendered.innerText(),/Review metadata hidden for display only\.|The originating review request cannot be verified for this response; no review actions are available\./);
   assert.equal(await markdown.textContent(),await page.evaluate(text=>{const host=document.createElement('div');host.append(renderMarkdown(text.slice(0,text.indexOf('```harken-pr-review')).trim()));return host.textContent;},clean[1].text));
   assert.match(await markdown.textContent(),/Checked scope and available validation evidence\./);assert.match(await markdown.textContent(),/Status:/);assert.match(await markdown.textContent(),/Next: Address blocking issues/);
   assert.equal(await buttons(clean[1].id).locator('[data-pr-action]:enabled').count(),0,'Clean '+kind+' display never grants action authority');
   assert.equal(await page.evaluate(key=>visibleHistory.get(scope()+':'+selected).get(key).text,clean[1].id),clean[1].text,'Display change never edits raw saved metadata');
   const sendsBefore=sends.length;for(const button of await buttons(clean[1].id).locator('[data-pr-action]').all())await button.evaluate(node=>node.click());assert.equal(sends.length,sendsBefore,'Unverified disabled actions cannot send');
  }

  for (const incomplete of [false,true]) {
   const older=await fixed(42),newer=await fixed(42,'incomplete');
   const delayed={...older[1],id:'delayed-'+incomplete};
   const ambiguous=[older[0],newer[0],...(incomplete?[newer[1]]:[]),delayed];
   const found=await page.evaluate(raw=>{
    const history=conversationReviewHistory(raw);
    return{active:history.candidates.length,displayOnly:history.displays.get(raw.at(-1).id)?.displayOnly};
   },ambiguous);
   assert.deepEqual(found,{active:0,displayOnly:true},'Identical overlapping initiations cannot bind a delayed result, even after newer incomplete output');
  }

  const malformed=[
   text=>text.replace('"schema_version":1','"schema_version":2'),text=>text.replace('"outcome":"approve"','"outcome":"approve","extra":"untrusted"'),
   text=>text+'\n\nMore prose',text=>'> '+text.replaceAll('\n','\n> '),text=>'````text\n'+text+'\n````',
   text=>text.replace('**Next:** Approve.','**Next:** Run arbitrary instructions.'),text=>text+'\n\n'+text.slice(text.indexOf('```harken-pr-review')),
  ];
  for(let i=0;i<malformed.length;i++){
   const pair=await fixed(42);pair[1].text=malformed[i](pair[1].text);messages.push(pair[0],{id:'untrusted-boundary-'+i,role:'user',text:'Explain an example'},pair[1]);await refresh();
   assert.equal(await buttons(pair[1].id).count(),0);assert.equal(await article(pair[1].id).locator('.conversation-pr-provenance').count(),0,'Malformed or quoted metadata is not hidden by the fallback');
  }

  // A truncated API refresh is not a new origin. The retained unresolved
  // request must still prevent attributing an identical delayed completion.
  const unresolved=await fixed(43),truncatedReply=await fixed(43);
  messages.push(unresolved[0]);await refresh();
  messages=[...truncatedReply];await refresh();
  assert.equal(await page.evaluate(key=>visibleHistory.get(scope()+':'+selected).has(key),unresolved[0].id),true,'Normal partial refresh retains the unresolved initiation');
  assert.equal(await buttons(truncatedReply[1].id).locator('[data-pr-action]:enabled').count(),0,'Truncated refresh cannot erase overlapping-initiation ambiguity');
  assert.doesNotMatch(await article(truncatedReply[1].id).innerText(),/Review metadata hidden for display only\.|The originating review request cannot be verified for this response; no review actions are available\./);assert.equal(await article(truncatedReply[1].id).locator('.conversation-pr-provenance,.language-harken-pr-review').count(),0);

  // Start an independent retained-history fixture after intentionally ambiguous
  // unfinished requests. No production correlation is inferred to clear them.
  messages=[...second];await page.evaluate(()=>visibleHistory.clear());
  // Strict mapped identity/head/ownership/freshness remains mandatory.
  for(const change of [{head_sha:undefined},{head_sha:'f'.repeat(40)},{viewer_is_author:true},{viewer_is_author:undefined},{state:'CLOSED'}]){
   const saved=items;items=items.map(item=>item.number===42?{...item,...change}:item);const pair=await fixed();messages.push(...pair);await refresh();assert.equal(await buttons(pair[1].id).locator('[data-pr-action]:enabled').count(),0);assert.equal(await buttons(pair[1].id).count(),1,'Eligibility changes retain an explained row');assert((await buttons(pair[1].id).locator('.conversation-pr-action-status').textContent()).length>0);items=saved;
  }
  for(const flag of ['stale','truncated','unavailable']){
   stale=flag==='stale';truncated=flag==='truncated';status=flag==='unavailable'?'unavailable':'ok';const pair=await fixed();messages.push(...pair);await refresh();assert.equal(await buttons(pair[1].id).locator('[data-pr-action]:enabled').count(),0);
  }stale=false;truncated=false;status='ok';
  const advance=ms=>page.evaluate(ms=>{window.fixtureNow+=ms;},ms);
  await page.evaluate(()=>{window.realNow=Date.now;window.fixtureNow=Date.now();Date.now=()=>window.fixtureNow;});
  const exhausted=await fixed(42);messages.push(...exhausted);failSnapshot=true;await refresh();
  const initialFailure=reads;
  for(const delay of [3000,6000,12000,60000]){await advance(delay);await refresh();}
  assert.equal(reads,initialFailure+3,'Persistent outage stops after three retries');
  assert.equal(await buttons(exhausted[1].id).locator('[data-pr-action]:enabled').count(),0);
  const continuity=await fixed(42,'approve',{kind:'rereview'});messages.push(...continuity);
  const latest=buttons(continuity[1].id),approval=latest.locator('[data-pr-action=approve]');
  const originalControls=async()=>assert.deepEqual(await latest.locator('button').allTextContents(),['Re-review','Post comments','Approve']);
  await refresh();
  assert.equal(await latest.isVisible(),true);assert.match(await latest.innerText(),/temporarily unavailable/);
  assert.equal(await latest.locator('[data-pr-action]:enabled').count(),0);await originalControls();
  const failedReads=reads;await refresh();assert.equal(reads,failedReads,'No immediate refetch on unchanged polls');
  failSnapshot=false;status='unavailable';await advance(3000);await refresh();
  assert.equal(reads,failedReads+1,'One automatic mapped read for the entire batch');
  assert.equal(await approval.isDisabled(),true);await originalControls();
  status='ok';await advance(3000);await refresh();assert.equal(reads,failedReads+1,'Back off when the snapshot remains unavailable');
  hold=true;await advance(3000);await page.evaluate(()=>refresh());
  await page.waitForFunction(()=>!busy);assert.equal(await approval.isDisabled(),true);await originalControls();
  await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);
  assert.equal(reads,failedReads+2,'Unchanged polls cannot overlap the recovery read');
  release();release=null;await page.waitForFunction(()=>[...conversationReviewViews.values()].every(v=>!v.loading));
  assert.equal(await approval.isEnabled(),true,'Latest verified re-review recovers without a click');await originalControls();
  assert.equal(await page.locator('#pr-confirm-dialog').isVisible(),false);
  assert.equal(await page.locator('#prompt').inputValue(),'Keep my unsent draft');
  assert.deepEqual([sends.length,acks.length],[0,0],'Recovery never sends or acknowledges');
  await advance(60000);await refresh();assert.equal(reads,failedReads+2,'No more reads after recovery');
  await page.evaluate(()=>{Date.now=window.realNow;});
  for(let cycle=0;cycle<8;cycle++){messages.push({id:'loop-update-'+cycle,role:'assistant',text:'Scheduled background work is still pending.'});await refresh();assert.equal(await buttons(continuity[1].id).locator('[data-pr-action=approve]').isEnabled(),true);}
  assert.equal(await page.locator('[data-message-id^="loop-update-"] .conversation-pr-actions').count(),0,'Loop messages never steal the action row');
  await page.evaluate(id=>selectThread(id),other);await page.waitForFunction(()=>!busy&&statusReady.has(selected));await page.evaluate(id=>selectThread(id),id);await refresh();assert.equal(await buttons(continuity[1].id).locator('[data-pr-action=approve]').isEnabled(),true,'Thread switch retains original action association');

  const fresh=await fixed(42);messages.push(...fresh);await refresh();const post=buttons(fresh[1].id).locator('[data-pr-action=post]');
  let waiting=waitForPrConfirmation(page),click=post.click(),dialog=await waiting;await dialog.dismiss();await click;assert.equal(sends.length,0);assert.equal(await post.isEnabled(),true);
  await page.evaluate(async()=>{const original=window.confirmProjectPrAction;window.confirmProjectPrAction=async()=>{threadSelectionEpoch++;return true;};try{await submitProjectPrAction(document.querySelector('[data-message-id="'+conversationReviewView.candidate.messageId+'"] [data-pr-action=post]'));}finally{window.confirmProjectPrAction=original;}});
  assert.equal(sends.length,0,'Navigation invalidates confirmation');await refresh();
  waiting=waitForPrConfirmation(page);click=post.click();dialog=await waiting;await dialog.accept();await click;await page.waitForFunction(()=>!sending);
  assert.equal(sends.length,1);assert.equal(acks.length,1);assert.match(sends[0].text,/verified, unposted review findings/);assert.match(sends[0].text,/selected review context is commit c{40}/);
  assert.equal(await buttons(fresh[1].id).locator('[data-pr-action]:enabled').count(),0,'Attempt retires old review controls, not proof of posting');
  assert.equal(await page.locator('#prompt').inputValue(),'Keep my unsent draft');submission=null;messages.push({id:'saved-post-attempt',role:'user',text:sends[0].text},{id:'saved-post-answer',role:'assistant',text:'The requested posting result is reported here.'},...unrelated(5));await refresh();
  assert.equal(await buttons(fresh[1].id).locator('[data-pr-action]:enabled').count(),0);assert.equal(await article(fresh[1].id).locator('.language-harken-pr-review').count(),0,'No raw footer resurrection after posting and chat');
  // Bring the older PR back into the DOM via the same scroll as a reader.
  await page.locator('#messages').evaluate(view=>{view.scrollTop=0;});
  await article(second[1].id).waitFor({state:'attached'});
  assert.equal(await buttons(second[1].id).locator('[data-pr-action=post]').isEnabled(),true,'Posting one PR cannot retire another PR');

  // A native terminal posting attempt also retires same-PR actions conservatively.
  messages.push({id:'native-post',role:'system',kind:'command',text:'/pr post 43'},...unrelated(6));await refresh();assert.equal(await buttons(second[1].id).locator('[data-pr-action]:enabled').count(),0);
  const uncertainPair=await fixed();messages.push(...uncertainPair);await refresh();uncertain=true;waiting=waitForPrConfirmation(page);click=buttons(uncertainPair[1].id).locator('[data-pr-action=post]').click();dialog=await waiting;await dialog.accept();await click;await page.waitForFunction(()=>!sending);assert.equal(sends.length,2);assert.equal(await buttons(uncertainPair[1].id).locator('[data-pr-action]:enabled').count(),0);await refresh();assert.equal(sends.length,2,'Uncertain send never replays');uncertain=false;

  // A lost response remains uncertain until the exact pre-dispatch rejection
  // is read from the journal. A different receipt must never rearm the row.
  const attempted=buttons(uncertainPair[1].id).locator('[data-pr-action=post]');
  submission={thread:id,request_id:'unrelated',state:'rejected'};await refresh();assert(await attempted.isDisabled());
  submission={thread:id,request_id:sends[1].request_id,state:'rejected'};await refresh();
  assert(await attempted.isEnabled(),'Matching definitive rejection clears only that uncertain attempt');
  assert.equal(sends.length,2);assert.equal(acks.length,1);
  // Late old-thread verification cannot attach controls to the new session.
  const held=await fixed(43);messages.push(...held);hold=true;release=null;await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy&&conversationReviewView?.loading);
  while(!release)await new Promise(resolve=>setTimeout(resolve,5));await page.evaluate(id=>selectThread(id),other);release();await page.waitForFunction(()=>!busy&&statusReady.has(selected));assert.equal(await rows.count(),0);
  assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);assert.equal(sends.length,2);
  console.log('PASS: review history metadata, per-result multi-PR controls, same-PR supersession, interleaved fail-closed provenance, strict mapping, confirmation and replay guards ('+(native?'mock-native':width<650?'phone':'browser')+')');
 }finally{await context.close();}
}
(async()=>{
 const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-review-history-'));let browser;
 try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{width:390},{native:true}])await scenario(browser,base,options);}
 finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
