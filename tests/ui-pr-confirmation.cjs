'use strict';
// Synthetic DOM/API only. Never sends a real CLI prompt or forge operation.
const playwright=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const engine=process.env.HARKEN_BROWSER||'chromium';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64),head='c'.repeat(40),url='https://forge.example/team/project/pull/42';
async function scenario(browser,base,width,native=false){
 const context=await browser.newContext({viewport:{width,height:900}}),page=await context.newPage(),sends=[],errors=[];let submission=null;
 const data={repository:'forge.example/team/project',status:'ok',stale:false,truncated:false,snapshot_id:'d'.repeat(64),items:[{number:42,url,title:'Synthetic own PR',state:'OPEN',viewer_is_author:true,head_sha:head}]};
 data.items[0].merge_readiness={state:'ELIGIBLE',head_sha:head,base_sha:'e'.repeat(40),base_ref:'main',
  checked_at:new Date().toISOString(),expires_at:new Date(Date.now()+600000).toISOString(),reasons:['Normal policy satisfied.'],
  policy_sha256:'a'.repeat(64),evidence_sha256:'f'.repeat(64),executor:{state:'SUPPORTED',reasons:[]},
  required_approvals:1,qualifying_approvals:1,conversation_required:false,unresolved:0};
 page.on('pageerror',e=>errors.push(e.message));page.on('dialog',()=>{throw Error('PR action used a browser-native dialog');});
 function read(endpoint){const p=new URL(endpoint,base).pathname;if(p==='/api/health')return{server_version:'0.5.0',protocol_version:1};if(p==='/api/threads')return{project_prs_enabled:true,threads:[{id,title:'Fixture',project:'/fixture',cli:'claude',status:'idle'},{id:other,title:'Other',project:'/other',cli:'claude',status:'idle'}]};if(p==='/api/project-prs')return data;if(p==='/api/submission')return{submission};if(p==='/api/dictation/providers')return{providers:[]};return{messages:[]};}
 function send(payload){sends.push(payload);submission={thread:id,request_id:payload.request_id,state:'accepted'};return{submission};}
 if(native){await page.exposeFunction('fixtureInvoke',async(c,a)=>{if(c==='native_stt_status'||c==='native_voices')throw Error('Outside fixture');if(c==='app_info')return{version:'0.5.0',protocol_version:1};if(c==='connect')return{};if(c==='get_json')return read(a.path);if(c==='send_prompt')return send({thread:a.thread,request_id:a.requestId,text:a.text});throw Error('Unexpected mutation '+c);});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(c,a)=>window.fixtureInvoke(c,a)}});}
 await page.route('**/api/**',r=>{if(r.request().method()==='GET')return r.fulfill({json:read(r.request().url())});assert.equal(new URL(r.request().url()).pathname,'/api/send');return r.fulfill({json:send(r.request().postDataJSON())});});
 try{
  await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));await page.locator('#prompt').fill('Keep the unsent draft');await page.evaluate(()=>{const file=new File(['fixture'],'fixture.png',{type:'image/png'});screenshotDrafts.set(selected,{file,url:URL.createObjectURL(file)});composer();});
  await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);
  const dialog=page.locator('#pr-confirm-dialog'),confirm=page.locator('#pr-confirm-accept'),cancel=page.locator('#pr-confirm-cancel');
  async function open(){await page.locator('[data-pr-action=merge]').click();await dialog.waitFor({state:'visible'});assert.equal(await dialog.evaluate(n=>n.matches(':modal')),true);assert.equal(await page.evaluate(()=>document.activeElement.id),'pr-confirm-cancel');assert.equal(sends.length,0);}
  async function geometry(){await page.waitForFunction(()=>{positionPrConfirmation();const d=prConfirmDialog.getBoundingClientRect();return d.y>=15&&d.bottom<=innerHeight-15;});const g=await page.evaluate(()=>{const d=prConfirmDialog.getBoundingClientRect(),a=currentProjectPrButton(pendingPrConfirmation.button).getBoundingClientRect(),b=$('pr-confirm-accept').getBoundingClientRect();return{placement:prConfirmDialog.dataset.placement,d:{x:d.x,y:d.y,right:d.right,bottom:d.bottom,height:d.height},a:{top:a.top,bottom:a.bottom},b:{top:b.top,bottom:b.bottom},w:innerWidth,h:innerHeight};});assert(g.d.x>=15&&g.d.right<=g.w-15);assert(g.d.y>=15&&g.d.bottom<=g.h-15);assert(g.b.bottom<=g.d.bottom&&g.b.top>=g.d.y);if(g.placement==='above-action')assert(Math.abs(g.d.bottom-(g.a.top-12))<=1,'Dialog ends just above the action button');if(g.placement==='below-action')assert(Math.abs(g.d.y-(g.a.bottom+12))<=1,'Insufficient space flips below the same button');return g;}
  await open();await geometry();if(process.env.CONFIRM_SCREENSHOT_DIR)await page.screenshot({path:path.join(process.env.CONFIRM_SCREENSHOT_DIR,'confirmation-'+(native?'native':width)+'.png')});assert.equal(await page.locator('#pr-confirm-message').innerText(),`Merge this PR? The source branch may be auto-deleted.\n${url}\nTarget branch: main\nSelected source head: ${head}`);assert.equal(await page.locator('#pr-confirm-message a').count(),0,'Consent is literal text');
  await cancel.click();
  if(width===320){
   await page.setViewportSize({width,height:568});
   const original=structuredClone(data.items[0]);
   async function replaceRow(row){
    data.items[0]=row;await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);
   }
   // Normal consent now fits. Exercise scroll reset with a long valid target.
   // Wide glyphs overflow with either engine's font metrics.
   const target='release/'+'W'.repeat(192);
   await replaceRow({...original,merge_readiness:{...original.merge_readiness,base_ref:target}});
   await open();
   const message=page.locator('#pr-confirm-message');
   assert((await message.innerText()).includes(target));
   assert(await message.evaluate(n=>{n.scrollTop=n.scrollHeight;return n.scrollTop>0;}));
   await cancel.click();
   await replaceRow({...original,number:43,url:url.replace('/42','/43'),merge_readiness:{...original.merge_readiness,base_ref:'release'}});
   await open();
   assert.match(await message.innerText(),/pull\/43\nTarget branch: release/);
   assert(await message.evaluate((node,head)=>{
    const range=document.createRange(),bounds=node.getBoundingClientRect();
    range.setStart(node.firstChild,node.textContent.indexOf('https://'));
    range.setEnd(node.firstChild,node.textContent.indexOf(head)+head.length);
    const identity=range.getBoundingClientRect();
    return identity.top>=bounds.top && identity.bottom<=bounds.bottom;
   },head),'New confirmation must show the PR URL, target and head after scrolling the prior consent');
   await cancel.click();await replaceRow(original);await page.setViewportSize({width,height:900});
  }
  // Force visible anchor positions without changing the action or its consent.
  for(const [anchorTop,expected] of [[650,'above-action'],[45,'below-action']]){
    await page.evaluate(y=>{const b=document.querySelector('[data-pr-action=merge]');b.style.position='fixed';b.style.top=y+'px';b.style.left='40px';b.style.zIndex='99';},anchorTop);
    await open();const g=await geometry();assert.equal(g.placement,expected);await cancel.click();
  }
  await page.evaluate(()=>document.querySelector('[data-pr-action=merge]').removeAttribute('style'));
  await open();await page.evaluate(()=>{const b=currentProjectPrButton(pendingPrConfirmation.button);b.style.position='fixed';b.style.top='650px';b.style.left='40px';document.dispatchEvent(new Event('scroll'));});await page.waitForFunction(()=>Math.abs(prConfirmDialog.getBoundingClientRect().bottom-(currentProjectPrButton(pendingPrConfirmation.button).getBoundingClientRect().top-12))<=1);await geometry();
  await page.evaluate(()=>{currentProjectPrButton(pendingPrConfirmation.button).style.top='-100px';document.dispatchEvent(new Event('scroll'));});await page.waitForFunction(()=>prConfirmDialog.dataset.placement==='viewport');await geometry();await cancel.click();await page.evaluate(()=>document.querySelector('[data-pr-action=merge]').removeAttribute('style'));
  await open();
  // Enter defaults to Cancel, never the destructive action.
  await page.keyboard.press('Enter');await dialog.waitFor({state:'hidden'});assert.equal(sends.length,0);assert.equal(await page.evaluate(()=>projectPrsIsOpen()),true);
  await open();await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});assert.equal(await page.evaluate(()=>projectPrsIsOpen()),true,'Escape closes only child confirmation');assert.equal(sends.length,0);
  await open();await page.mouse.click(2,2);await dialog.waitFor({state:'hidden'});assert.equal(sends.length,0);
  await open();assert.equal(await page.evaluate(()=>confirmProjectPrAction('Duplicate must not queue',document.querySelector('[data-pr-action=merge]'))),false);await page.evaluate(()=>submitPrompt());assert.equal(sends.length,0,'Voice/programmatic composer send cannot cross modal');await cancel.click();
  await open();await page.keyboard.press('Shift+Tab');assert.equal(await page.evaluate(()=>document.activeElement.id),'pr-confirm-accept');await page.keyboard.press('Tab');assert.equal(await page.evaluate(()=>document.activeElement.id),'pr-confirm-cancel');await cancel.click();
  await open();await page.setViewportSize({width,height:420});await geometry();await page.setViewportSize({width,height:900});await geometry();await cancel.click();
  await open();const zoom=await page.evaluate(()=>{const original=window.visualViewport;const viewport=new EventTarget();Object.assign(viewport,{width:195,height:450,offsetLeft:24,offsetTop:20});Object.defineProperty(window,'visualViewport',{configurable:true,value:viewport});positionPrConfirmation();const d=prConfirmDialog.getBoundingClientRect();const buttons=[$('pr-confirm-cancel'),$('pr-confirm-accept')].map(n=>{const b=n.getBoundingClientRect();return{left:b.left,right:b.right,top:b.top,bottom:b.bottom,scroll:n.scrollWidth,client:n.clientWidth};});Object.defineProperty(window,'visualViewport',{configurable:true,value:original});positionPrConfirmation();return{d:{left:d.left,right:d.right,top:d.top,bottom:d.bottom},buttons};});assert(zoom.d.left>=40&&zoom.d.right<=203);for(const b of zoom.buttons){assert(b.left>=zoom.d.left&&b.right<=zoom.d.right&&b.top>=zoom.d.top&&b.bottom<=zoom.d.bottom,'Narrow visual viewport keeps both consent buttons reachable');assert(b.scroll<=b.client,'Zoomed button text is not clipped');}await cancel.click();
  // Normal rerender replaces controls but does not silently change consent.
  await open();await page.evaluate(()=>updateConversationReviewActions());assert.equal(await dialog.isVisible(),true);await cancel.click();
  await open();await page.evaluate(()=>{const b=document.querySelector('[data-pr-action=merge]'),copy=b.cloneNode(true);copy.prContext=b.prContext;copy.prPrompt=b.prPrompt;copy.prLabel=b.prLabel;copy.onclick=()=>{void submitProjectPrAction(copy);};const parent=b.parentNode,next=b.nextSibling;b.remove();updateProjectPrActions();parent.insertBefore(copy,next);updateProjectPrActions();});assert.equal(await dialog.isVisible(),true,'A sibling render must not invalidate consent while its identical control is temporarily absent');await cancel.click();
  for(const timing of ['poll','click'])for(const field of ['headSha','epoch','viewerIsAuthor','prPrompt','target','evidence','executor','expiry']){
   await open();
   await confirm.evaluate(async (button,{field,timing})=>{
    window.changedConsent=null;
    function change(){
     const b=currentProjectPrButton(pendingPrConfirmation.button);
     if(field==='prPrompt')b.prPrompt+=' changed';
     else if(field==='target')b.prContext.readiness.base_ref='release/next';
     else if(field==='evidence')b.prContext.readiness.evidence_sha256='7'.repeat(64);
     else if(field==='executor')b.prContext.readiness.executor.state='UNKNOWN';
     else if(field==='expiry')b.prContext.readiness.expires_at=new Date(Date.now()-1).toISOString();
     else b.prContext[field]=field==='viewerIsAuthor'?false:'changed';
     window.changedConsent=field;
    }
    if(timing==='click')button.addEventListener('click',change,{capture:true,once:true});
    else {
     while(busy)await new Promise(requestAnimationFrame);
     change();await refresh();
    }
   },{field,timing});
   if(timing==='click')await confirm.click();
   await dialog.waitFor({state:'hidden'});
   assert.equal(await page.evaluate(()=>window.changedConsent),field);
   assert.equal(sends.length,0,`${timing}: changed ${field} never sends`);
   await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);
  }
  await open();await page.evaluate(id=>selectThread(id),other);await dialog.waitFor({state:'hidden'});assert.equal(sends.length,0);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));if(!await page.evaluate(()=>projectPrsIsOpen()))await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>!projectPrsRequest);
  await open();await confirm.dblclick();await page.waitForFunction(()=>!sending);assert.equal(sends.length,1,'Explicit double click submits at most once');assert.match(sends[0].text,/Selected source head: c{40}/);assert.equal(await page.locator('#prompt').inputValue(),'Keep the unsent draft');assert.equal(await page.evaluate(()=>screenshotDrafts.has(selected)),true);assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);assert.deepEqual(errors,[]);
  console.log('PASS: action-anchored modal above/below geometry, keyboard/resize, default Cancel, Escape/backdrop/focus, exact consent revalidation, no queued/double sends and drafts ('+(native?'mock-native':width+'px')+')');
 }finally{await context.close();}
}
(async()=>{const server=http.createServer((req,res)=>{const f=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(f))return res.writeHead(404).end();res.setHeader('Content-Type',f.endsWith('.js')?'application/javascript':f.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,f)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-pr-confirm-'));let browser;try{assert(['chromium','webkit'].includes(engine));
 if(engine==='webkit'&&process.env.CHROME_BIN)throw Error('Unset CHROME_BIN for WebKit');
 const executablePath=process.env.CHROME_BIN||(!process.env.HARKEN_BROWSER?'/usr/bin/google-chrome':undefined);
 browser=await playwright[engine].launch({headless:true,executablePath,env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const width of [320,390,430,1280])await scenario(browser,base,width);await scenario(browser,base,1280,true);}finally{if(browser)await browser.close();await new Promise(r=>server.close(r));fs.rmSync(home,{recursive:true,force:true});}})().catch(error=>{console.error(error);process.exitCode=1;});
