'use strict';
// Synthetic browser/native PR navigation only; no live server, forge, CLI or producer.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const {waitForPrConfirmation}=require('./pr-confirmation.cjs');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),first='a'.repeat(64),second='b'.repeat(64),sha='c'.repeat(40);
const repository='forge.example/team/project',url='https://'+repository+'/pull/42';
const iphoneUA='Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const otherPhoneUA='Mozilla/5.0 (Linux; Android 15; Synthetic Phone) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36';
const desktopUA='Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36';
const externalActions=new Set(['approve','post','commit-push','resolve-comments','resolve-conflicts']);
const ownActions=new Set(['show-comments','address-comments','commit-push','resolve-comments']);

async function scenario(browser,base,{label,width,userAgent,native=false,returnsToChat=false}){
 const context=await browser.newContext({viewport:{width,height:900},userAgent}),page=await context.newPage();
 const errors=[],sends=[],acks=[],unexpected=[];
 let own=false,submission=null,replyState='accepted',uncertain=false,sendGate=null,releaseSend=null,messages=[];
 let confirmations=0;
 page.setDefaultTimeout(10000);
 page.on('pageerror',error=>errors.push(error.message));
 async function consent(button,{cancel=false}={}){
  const before=sends.length,waiting=waitForPrConfirmation(page);
  await button.click();const dialog=await waiting;confirmations++;
  assert.equal(dialog.type(),'confirm');assert(dialog.message().includes(url));
  assert.equal(sends.length,before,'PR action never dispatches before explicit consent');
  if(cancel)await dialog.dismiss();else await dialog.accept();
 }
 function read(endpoint){
  const parsed=new URL(endpoint,base),p=parsed.pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{project_prs_enabled:true,attachments_enabled:true,threads:[
   {id:first,title:'PR return fixture',project:'/fixture',cli:'claude',status:'idle'},
   {id:second,title:'Other fixture',project:'/other',cli:'claude',status:'idle'}]};
  if(p==='/api/submission')return{submission:submission?.thread===parsed.searchParams.get('thread')?submission:null};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/project-prs')return{repository,items:[{number:42,url,title:'UNTRUSTED fixture title',state:'OPEN',viewer_is_author:own,head_sha:sha,merge_status:{state:'CONFLICTING',head_sha:sha,base_sha:'f'.repeat(40),base_ref:'main',can_update:true},
   ...(own?{review_resolution:{head_sha:sha,review_decision:'APPROVED',complete:true,unresolved:2,outdated:1,can_resolve:true,required:true}}:{})}],
   status:'ok',stale:false,truncated:false,snapshot_id:'d'.repeat(64),ack_policy:'action',change_tracking:{generation:'e'.repeat(32),version:1}};
  return{messages:parsed.searchParams.get('thread')===second?[]:messages};
 }
 async function send(payload){
  assert.deepEqual(Object.keys(payload).sort(),['pr_action','request_id','text','thread']);
  assert(!payload.text.includes('UNTRUSTED'));assert(!payload.attachment_ids);
  sends.push(payload);
  if(sendGate)await sendGate;
  if(uncertain)throw Error('Synthetic uncertain delivery');
  submission={thread:payload.thread,request_id:payload.request_id,state:replyState};
  return{submission};
 }
 function ack(payload){
  acks.push(payload);
  assert.deepEqual(sends.at(-1).pr_action,{generation:payload.generation,version:payload.version,snapshot_id:payload.snapshot_id,number:42,action:payload.action});
  return{repository,ack_policy:'action',change_tracking:{generation:'e'.repeat(32),version:1},number:42,handled_version:1,update_unseen:false};
 }
 if(native){
  await page.exposeFunction('fixtureInvoke',async(command,args)=>{
   if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');
   if(command==='app_info')return{version:'0.4.0',protocol_version:1};
   if(command==='connect')return{};
   if(command==='get_json')return read(args.path);
   if(command==='send_prompt')return send({thread:args.thread,request_id:args.requestId,text:args.text,...(args.prAction?{pr_action:args.prAction}:{})});
   if(command==='project_prs_seen')return ack(args.payload);
   unexpected.push(command);throw Error('Unexpected native mutation '+command);
  });
  await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});
 }
 // Every API call is intercepted, and all non-fixture origins are blocked.
 await page.route('**/*',async route=>{
  const req=route.request(),parsed=new URL(req.url());
  if(parsed.origin!==base){unexpected.push(req.url());return route.abort();}
  if(!parsed.pathname.startsWith('/api/'))return route.continue();
  if(req.method()==='GET')return route.fulfill({json:read(req.url())});
  if(parsed.pathname==='/api/send'){
   try{return await route.fulfill({json:await send(req.postDataJSON())});}catch{return route.abort();}
  }
  if(parsed.pathname==='/api/project-prs/action')return route.fulfill({json:ack(req.postDataJSON())});
  unexpected.push(parsed.pathname);return route.abort();
 });
 try{
  await page.goto(base+'/#token=fixture');
  if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
  await page.waitForFunction(()=>threads.length&&!busy);
  async function select(id){await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));}
  await select(first);
  const draft='Keep this exact unsent draft';
  await page.locator('#prompt').fill(draft);
  await page.evaluate(()=>{
   const file=new File(['synthetic screenshot'],'fixture.png',{type:'image/png'});
   window.fixtureScreenshot={file,url:URL.createObjectURL(file),upload_id:crypto.randomUUID()};
   screenshotDrafts.set(selected,window.fixtureScreenshot);composer();
  });
  async function retained(){
   assert.equal(await page.locator('#prompt').inputValue(),draft,label+': draft is preserved');
   assert.equal(await page.evaluate(id=>screenshotDrafts.get(id)===window.fixtureScreenshot&&screenshotDrafts.get(id).file.name==='fixture.png',first),true,label+': same pending screenshot is retained');
   assert.deepEqual(unexpected,[],label+': no upload, interrupt or unrelated mutation');
  }
  async function open(){
   if(!await page.evaluate(()=>projectPrsIsOpen()))await page.locator('#project-prs-toggle').click();
   await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);
   assert.equal(await page.locator('#project-prs-toggle').getAttribute('aria-expanded'),'true');
  }
  async function refreshPanel(){
   await open();await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);
  }
  const panelAction=action=>page.locator('#project-prs-items [data-pr-action='+action+']');
  async function configure(action){own=ownActions.has(action);await refreshPanel();assert.equal(await panelAction(action).isEnabled(),true);}
  // Sending ends before the action acknowledgement. Observe the real click's
  // promise so even a delayed receipt or a no-ack outcome is fully settled.
  await page.evaluate(()=>{
   const submit=submitProjectPrAction;
   submitProjectPrAction=button=>(window.actionDone=submit(button));
  });
  async function finishAction(){
   await page.evaluate(()=>{
    if(!window.actionDone)throw Error('PR action did not start');
    return window.actionDone;
   });
   assert.equal(await page.evaluate(()=>sending),false);
  }
  async function click(button,action,{accepted=true}={}){
   const before=sends.length,beforeAck=acks.length,beforeConfirm=confirmations;
   await page.evaluate(()=>{window.actionDone=null;});
   if(externalActions.has(action))await consent(button);else await button.click();
   await finishAction();
   assert.equal(sends.length,before+1,label+': '+action+' dispatches once');
   assert.equal(confirmations-beforeConfirm,externalActions.has(action)?1:0,label+': confirmation for external writes or scoped conflict preparation');
   assert.equal(sends.at(-1).thread,first);assert.equal(sends.at(-1).pr_action.action,action);
   if(accepted)await page.waitForFunction(()=>!projectPrsRequest);
   assert.equal(acks.length,beforeAck+(accepted?1:0),label+': receipt alone controls metadata acknowledgement');
  }
  async function panelState(expected,reason){
   if(!expected)await page.waitForFunction(()=>!projectPrsIsOpen());
   assert.equal(await page.evaluate(()=>projectPrsIsOpen()),expected,label+': '+reason);
   assert.equal(await page.locator('#project-prs-toggle').getAttribute('aria-expanded'),String(expected));
  }
  await open();
  assert.equal(await page.evaluate(()=>desktop),native);
  assert.equal(await page.evaluate(()=>/iPhone/.test(navigator.userAgent)),userAgent===iphoneUA);
  assert.equal(await page.locator('#project-prs-dialog').evaluate(node=>node.open),width<901,'Narrow fixture exercises modal, wide fixture exercises dock');
  assert.equal(await page.locator('#project-prs-panel').isVisible(),width>=901);
  assert.equal(sends.length,0,'Opening snapshots never sends PR commands');
  assert.equal(acks.length,0,'Opening snapshots never acknowledges an action');assert.equal(confirmations,0);
  await retained();

  // All accepted actions return only browser iPhones to chat, independent of
  // viewport width or read-only/local/external effects of the fixed prompt.
  for(const action of ['review','rereview','approve','post','show-comments','address-comments','commit-push','resolve-comments','resolve-conflicts']){
   await configure(action);await click(panelAction(action),action);
   await panelState(!returnsToChat,'accepted '+action+(returnsToChat?' returns to chat':' leaves panel open'));
   await retained();
  }
  // An already-observed receipt is equally positive forwarding evidence.
  replyState='observed';await configure('review');await click(panelAction('review'),'review');
  await panelState(!returnsToChat,'observed receipt follows accepted navigation');replyState='accepted';

  for(const action of externalActions){
   await configure(action);
   const before=sends.length,beforeAck=acks.length,beforeConfirm=confirmations;
   await consent(panelAction(action),{cancel:true});
   assert.equal(confirmations,beforeConfirm+1);assert.equal(sends.length,before);assert.equal(acks.length,beforeAck);
   await panelState(true,'canceled '+action+' stays open');await retained();
  }
  // Modal consent that races a context change cannot dispatch or navigate.
  await configure('commit-push');
  const staleCount=sends.length,staleAcks=acks.length;
  for(const field of ['generation','thread','endpoint','epoch']){
   await page.evaluate(async field=>{
    const button=document.querySelector('#project-prs-items [data-pr-action=commit-push]');
    const original=window.confirmProjectPrAction,previous=button.prContext[field];
    window.confirmProjectPrAction=async()=>{button.prContext[field]=field==='epoch'?-1:'changed';return true;};
    try{await submitProjectPrAction(button);}finally{window.confirmProjectPrAction=original;button.prContext[field]=previous;}
   },field);
   assert.equal(sends.length,staleCount);assert.equal(acks.length,staleAcks);
   await panelState(true,'stale '+field+' confirmation stays open');
  }
  // Rejected delivery is not evidence that anything reached the CLI.
  replyState='rejected';await configure('review');await click(panelAction('review'),'review',{accepted:false});
  await panelState(true,'rejected send stays open');await retained();replyState='accepted';submission=null;
  await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());

  // A late reply must not close a newly opened view, including A -> B -> A.
  // Use the real dispatch and selection paths; only the synthetic reply waits.
  for(const returnToFirst of [false,true]){
   await select(first);await configure('review');
   sendGate=new Promise(resolve=>releaseSend=resolve);
   const before=sends.length,beforeAck=acks.length;
   await page.evaluate(()=>{window.actionDone=null;});
   await panelAction('review').click();await page.waitForFunction(()=>sending);
   assert.equal(sends.length,before+1);
   await select(second);await open();
   if(returnToFirst){await select(first);await open();}
   const newer=await page.evaluate(()=>({thread:selected,epoch:projectPrsEpoch}));
   releaseSend();sendGate=null;releaseSend=null;
   await finishAction();
   await panelState(true,returnToFirst?'A-B-A late receipt preserves newer A panel':'late receipt preserves other-thread panel');
   assert.deepEqual(await page.evaluate(()=>({thread:selected,epoch:projectPrsEpoch})),newer,'No close/reopen or epoch reset of the newer panel');
   assert.equal(sends.length,before+1);assert.equal(acks.length,beforeAck+1);
   if(returnToFirst)await retained();
   submission=null;
  }

  // Conversation-origin follow-up controls never dismiss an unrelated open PR
  // panel. A wide iPhone UA keeps chat reachable alongside that panel.
  if(width>=901){
   await select(first);own=false;
   const prompt=await page.evaluate(url=>projectPrActionPrompt('review',url),url);
   messages=[{id:'review-request',role:'user',text:prompt},{id:'review-result',role:'assistant',text:
    'Status: Review completed for [PR #42]('+url+'): Fixture\n\nVerdict: No issues found. OK to approve.\n\n```harken-pr-review\n'+
    JSON.stringify({schema_version:1,url,number:42,reviewed_sha:sha,outcome:'approve',kind:'review'})+'\n```'}];
   await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
   await page.waitForFunction(()=>conversationReviewView&&!conversationReviewView.loading&&conversationReviewView.context);
   await refreshPanel();
   const button=page.locator('.conversation-pr-actions [data-pr-action=approve]');
   assert.equal(await button.isEnabled(),true);await click(button,'approve');
   await panelState(true,'accepted conversation-origin action leaves PR panel open');await retained();
  }
  // An ambiguous transport outcome stays in place and never retries on refresh.
  await select(first);await configure('review');uncertain=true;
  await click(panelAction('review'),'review',{accepted:false});
  await panelState(true,'uncertain send stays open');await retained();
  const uncertainCount=sends.length;
  await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await refreshPanel();
  assert.equal(sends.length,uncertainCount,'Refreshing never replays an uncertain action');
  await panelState(true,'uncertain refresh stays open');await retained();
  assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
  console.log('PASS: iPhone-only accepted PR return, consent/failure guards, draft/image retention and late-reply isolation ('+label+')');
 }finally{
  if(releaseSend)releaseSend();
  await context.close();
 }
}

(async()=>{
 const server=http.createServer((req,res)=>{
  const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';
  if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();
  res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');
  res.end(fs.readFileSync(path.join(root,name)));
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-iphone-pr-return-'));let browser;
 try{
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});
  const base='http://127.0.0.1:'+server.address().port;
  for(const options of [
   {label:'iPhone modal 390',width:390,userAgent:iphoneUA,returnsToChat:true},
   {label:'iPhone dock 1024',width:1024,userAgent:iphoneUA,returnsToChat:true},
   {label:'non-iPhone phone 390',width:390,userAgent:otherPhoneUA},
   {label:'desktop browser 1280',width:1280,userAgent:desktopUA},
   {label:'mock native iPhone UA 1280',width:1280,userAgent:iphoneUA,native:true}
  ])await scenario(browser,base,options);
 }finally{
  if(browser)await browser.close();
  await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});
 }
})().catch(error=>{console.error(error);process.exitCode=1;});
