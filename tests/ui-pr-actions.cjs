'use strict';
// Synthetic one-click PR actions: never reaches a live CLI or GitHub.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),first='a'.repeat(64),second='b'.repeat(64),url='https://forge.example/team/project/pull/42';
async function scenario(browser,base,{native=false,width=1280}={}){
 const page=await browser.newPage({viewport:{width,height:900}}),errors=[],sends=[],uploads=[],interrupts=[];
 let status='working',disconnected=false,submission=null,hold=false,release=null,uncertain=false,rows=[{number:42,url,title:'UNTRUSTED TITLE: do not inject me',state:'OPEN'}],snapshotStatus='ok',snapshotId='a'.repeat(64),replyState='accepted';
 page.on('pageerror',e=>errors.push(e.message));
 function read(endpoint){const p=new URL(endpoint,base).pathname;if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};if(p==='/api/threads'&&disconnected)throw Error('Synthetic disconnect');if(p==='/api/threads')return{project_prs_enabled:true,attachments_enabled:true,threads:[{id:first,title:'Action fixture',project:'/fixture',cli:'claude',status},{id:second,title:'Other fixture',project:'/other',cli:'claude',status:'idle'}]};if(p==='/api/submission')return{submission};if(p==='/api/project-prs')return{repository:'forge.example/team/project',items:rows,snapshot_id:snapshotId,updated_at:'2026-12-18T01:00:00Z',stale:snapshotStatus!=='ok',status:snapshotStatus};if(p==='/api/dictation/providers')return{providers:[]};return{messages:[{id:'baseline',role:'assistant',text:'Existing answer'}]};}
 async function send(payload){assert.deepEqual(Object.keys(payload).sort(),['request_id','text','thread']);sends.push(payload);assert(!payload.text.includes('UNTRUSTED TITLE'));if(hold)await new Promise(r=>release=r);if(uncertain)throw Error('Synthetic timeout');submission={thread:payload.thread,request_id:payload.request_id,state:replyState};return{submission};}
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);if(command==='send_prompt')return send({thread:args.thread,request_id:args.requestId,text:args.text});if(command==='upload_attachment')uploads.push(args);else interrupts.push(command);throw Error('Unexpected mutation');});await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});}
 await page.route('**/api/**',async route=>{const req=route.request(),p=new URL(req.url()).pathname;if(req.method()==='GET'){try{return await route.fulfill({json:read(req.url())});}catch{return route.fulfill({status:503,json:{error:'Synthetic disconnect'}});}}if(p!=='/api/send'){uploads.push(p);return route.abort();}try{return await route.fulfill({json:await send(req.postDataJSON())});}catch{return route.abort();}});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length>0);await page.evaluate(id=>selectThread(id),first);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 const draft='Keep my unsent draft exactly';await page.locator('#prompt').fill(draft);
 // A pending screenshot belongs to the manual draft and must not be uploaded,
 // deleted, or included by a PR action.
 await page.evaluate(()=>{const file=new File(['synthetic'], 'fixture.png',{type:'image/png'});screenshotDrafts.set(selected,{file,url:URL.createObjectURL(file),upload_id:crypto.randomUUID()});composer();});
 async function open(){assert.equal(await page.evaluate(()=>projectPrsIsOpen()),false);await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);assert.equal(await page.locator('#settings-dialog').isVisible(),false,'Header opens project data directly');}
 async function refresh(){await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());}
 async function click(action){if(width<=650&&!await page.locator('.project-pr-action-menu').evaluate(n=>n.open))await page.locator('.project-pr-action-menu summary').click();await page.locator('[data-pr-action='+action+']').click();await page.waitForFunction(()=>!sending);}
 await open();
 assert.deepEqual(await page.locator('[data-pr-action]').allTextContents(),['Rev','ReRev','Appr','Post']);
 assert.match(await page.locator('[data-pr-action=post]').getAttribute('aria-label'),/Post inline comments and notify author for PR #42/);
 assert.match(await page.locator('[data-pr-action=rereview]').getAttribute('title'),/^Re-review - /);
 for(const [action,pattern] of [['review',/^Review /],['rereview',/^Re-review /],['approve',/^Use the PR skill to approve /],['post',/^Use the PR skill to post /]]){
  await click(action);assert.equal(sends.length,['review','rereview','approve','post'].indexOf(action)+1);assert.equal(sends.at(-1).thread,first);assert.match(sends.at(-1).text,pattern);assert(sends.at(-1).text.includes(url));
  assert.equal(await page.locator('#prompt').inputValue(),draft);assert.equal(await page.evaluate(()=>screenshotDrafts.has(selected)),true);
  assert.equal(await page.locator('.sent-prompt').count(),sends.length);assert.equal(uploads.length,0);assert.equal(interrupts.length,0);
  assert.equal(await page.locator('[data-pr-action='+action+']').evaluate(node=>node.classList.contains('pr-action-sent')),true);
  assert.match(await page.locator('[data-pr-action='+action+']').getAttribute('title'),/Sent at .*completion not confirmed/);
  assert.equal(await page.locator('[data-pr-action='+action+']').evaluate(node=>getComputedStyle(node).backgroundColor),'rgb(23, 74, 45)');
 }
 assert.match(sends[0].text,/read-only subagent.*do not post comments or modify code/);
 assert.match(sends[1].text,/only subsequent changes.*do not post comments, resolve threads, or modify code/);
 const approval=sends[2].text;
 assert.match(approval,/verify all of my actionable feedback.*without approving or messaging/);
 assert.match(approval,/Only after confirmed successful approval.*messaging skill.*verify the live PR author and their messaging identity/);
 assert.match(approval,/one short message linking the PR and saying it is approved/);
 assert.match(approval,/Never guess a recipient.*approval succeeded but notification was not sent/);
 assert.match(approval,/Do not merge or automatically retry uncertain approval or message delivery/);
 assert.equal(approval.split(url).length-1,1);
 assert.match(await page.locator('[data-pr-action=approve]').getAttribute('aria-label'),/Approve and notify author for PR #42/);
 const post=sends[3].text;
 assert.match(post,/latest unposted review findings from this CLI conversation/);
 assert.match(post,/specific diff lines.*not a new review/);
 assert.match(post,/live PR head and complete discussion.*revalidate.*suppress duplicates/);
 assert.match(post,/missing, stale, ambiguous, for another PR.*without posting or messaging/);
 assert.match(post,/no new actionable findings.*without posting or messaging/);
 assert.match(post,/Only after confirmed successful posting.*messaging skill.*verify the live PR author and their messaging identity/);
 assert.match(post,/Never guess a recipient.*notification was not sent/);
 assert.match(post,/Do not modify code, approve, merge, resolve threads, or automatically retry uncertain/);
 assert.equal(post.split(url).length-1,1,'Only the validated PR URL is interpolated');
 assert.equal(await page.locator('.composer textarea').inputValue(),draft);
 // Busy empty composer would show Stop, but action must still send text once.
 if(width<=650){await page.locator('#project-prs-close').click();assert.equal(await page.locator('#settings-dialog').isVisible(),false);}
 await page.locator('#prompt').fill('');await page.evaluate(()=>{URL.revokeObjectURL(screenshotDrafts.get(selected).url);screenshotDrafts.delete(selected);composer();});
 if(width<=650)await open();
 await page.waitForFunction(()=>!busy);await page.evaluate(()=>composer());
 assert.equal(await page.locator('#send-button').getAttribute('aria-label'),'Stop agent',JSON.stringify(await page.evaluate(()=>({status:threads.find(t=>t.id===selected)?.status,text:document.getElementById('prompt').value,connectionReady,shot:screenshotDrafts.has(selected)}))));await click('post');assert.equal(sends.length,5);assert.equal(interrupts.length,0);
 if(width<=650){await page.locator('#project-prs-close').click();assert.equal(await page.locator('#settings-dialog').isVisible(),false);}
 await page.locator('#prompt').fill(draft);if(width<=650)await open();
 // In-flight action prevents every row action. A programmatic second click
 // cannot bypass the same submission lock.
 hold=true;if(width<=650&&!await page.locator('.project-pr-action-menu').evaluate(n=>n.open))await page.locator('.project-pr-action-menu summary').click();
 await page.locator('[data-pr-action=post]').click();await page.waitForFunction(()=>sending);while(!release)await new Promise(r=>setTimeout(r,5));
 assert.equal(await page.locator('[data-pr-action]:disabled').count(),4);
 await page.locator('[data-pr-action=post]').evaluate(n=>n.click());assert.equal(sends.length,6);
 await page.evaluate(id=>selectThread(id),second);assert.equal(await page.locator('#settings-dialog').isVisible(),false);await page.locator('#prompt').fill('Other thread draft');release();hold=false;await page.waitForFunction(()=>!sending);
 assert.equal(await page.locator('#prompt').inputValue(),'Other thread draft');await page.evaluate(id=>selectThread(id),first);await page.waitForFunction(()=>!busy&&statusReady.has(selected));assert.equal(await page.locator('#prompt').inputValue(),draft);
 if(!await page.evaluate(()=>projectPrsIsOpen()))await open();else await page.waitForFunction(()=>!projectPrsRequest);
 // Even if the draft equals the action prompt, observed status must not clear it.
 await page.evaluate(text=>{document.getElementById('prompt').value=text;document.getElementById('prompt').dispatchEvent(new Event('input',{bubbles:true}));},sends.at(-1).text);submission={...submission,state:'observed'};await refresh();assert.equal(await page.locator('#prompt').inputValue(),sends.at(-1).text);
 for(const fixture of [{state:'DRAFT'},{state:'CLOSED'},{state:'MERGED'},{state:'UNKNOWN'},{url:'https://wrong.example/team/project/pull/42'}]){
  rows=[{number:42,url,title:'fixture',state:'OPEN',...fixture}];await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);assert.equal(await page.locator('[data-pr-action]:disabled').count(),4);
 }
 rows=[{number:42,url,title:'fixture',state:'OPEN'}];snapshotStatus='unavailable';await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);assert.equal(await page.locator('[data-pr-action]:disabled').count(),4);
 snapshotStatus='ok';await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);
 // Connected busy sessions need no send/interrupt capability fields. A lost
 // listing disables the common mutation guard and never replays the action.
 assert.equal(await page.locator('[data-pr-action]:disabled').count(),0);
 const beforeDisconnect=sends.length;disconnected=true;await refresh();
 assert.equal(await page.evaluate(()=>connectionReady),false);assert.equal(await page.locator('#send-button').isDisabled(),true);assert.equal(sends.length,beforeDisconnect);
 disconnected=false;await refresh();if(!await page.evaluate(()=>projectPrsIsOpen()))await open();else await page.waitForFunction(()=>!projectPrsRequest);
 assert.equal(await page.locator('[data-pr-action]:disabled').count(),0);assert.equal(sends.length,beforeDisconnect);
 // Marks survive re-render and reload, and a new export clears even identical data/source time.
 assert.equal(await page.locator('.pr-action-sent').count(),4);
 if(!native){await page.reload();await page.waitForFunction(()=>!busy&&statusReady.has(selected));await open();assert.equal(await page.locator('.pr-action-sent').count(),4);}
 async function snapshotRefresh(){await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);}
 await snapshotRefresh();assert.equal(await page.locator('.pr-action-sent').count(),4,'Same export keeps activity');
 snapshotStatus='unavailable';await snapshotRefresh();assert.equal(await page.locator('.pr-action-sent').count(),4,'Last-good unavailable snapshot keeps activity');snapshotStatus='ok';await snapshotRefresh();
 snapshotId='b'.repeat(64);await snapshotRefresh();assert.equal(await page.locator('.pr-action-sent').count(),0,'New export clears all activity');
 replyState='rejected';const rejectedCount=sends.length;await click('review');assert.equal(sends.length,rejectedCount+1);assert.equal(await page.locator('.pr-action-sent').count(),0);submission=null;replyState='accepted';await refresh();
 // A late ack from the old export cannot recolor a new export loaded in flight.
 hold=true;release=null;if(width<=650&&!await page.locator('.project-pr-action-menu').evaluate(n=>n.open))await page.locator('.project-pr-action-menu summary').click();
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
   return{isolated,fallback,missing:projectPrActivityFor('fixture','forge.example/team/project',undefined)};
 });
 assert.deepEqual(storageChecks,{isolated:true,fallback:true,missing:null});
 const before=sends.length;uncertain=true;await click('post');assert.equal(sends.length,before+1);assert.equal(await page.locator('[data-pr-action]:disabled').count(),4);assert.equal(await page.locator('.pr-action-sent').count(),0,'Uncertain send stays unmarked');await refresh();assert.equal(sends.length,before+1);
 if(!native){await page.reload();await page.waitForFunction(()=>!busy);assert.equal(sends.length,before+1);}
 assert.equal(uploads.length,0);assert.equal(interrupts.length,0);assert.deepEqual(errors,[]);await page.close();console.log('PASS: one-click PR prompts, exact URL/templates, draft/image isolation, busy Stop separation, send guards and no replay ('+(native?'native':width<=650?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const file=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-pr-action-'));const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base);await scenario(browser,base,{width:390});await scenario(browser,base,{native:true});}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
