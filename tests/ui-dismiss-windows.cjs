'use strict';
// Synthetic UI-only fixtures. No agents, host files, microphones or forge writes.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64),repo='forge.example/team/project';
async function scenario(browser,base,width,native=false){
 const context=await browser.newContext({viewport:{width,height:844},isMobile:width<650,hasTouch:width<650});
 const page=await context.newPage(),errors=[],writes=[];let assertions=0;
 page.on('pageerror',error=>errors.push(error.message));
 function read(endpoint){const url=new URL(endpoint,base),p=url.pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{project_prs_enabled:true,order_revision:'c'.repeat(32),threads:[{id,number:1,title:'Dismiss fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'},{id:other,number:2,title:'Other fixture',project:'/other',server:'fixture',cli:'claude',status:'idle'}]};
  if(p==='/api/project-prs')return{repository:repo,status:'ok',items:[]};
  if(p==='/api/submission')return{submission:null};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/reconciliation')return{evidence:{thread:id,text:'Original request',candidates:[]}};
  if(p==='/api/search')return{results:[{thread:id,message_id:'answer',match_token:'fixture',role:'assistant',excerpt:'matched response'}],coverage:{complete:true}};
  if(p==='/api/search/exchange')return{thread:id,match_id:'answer',messages:[{id:'answer',role:'assistant',text:'matched response'}]};
  return{messages:[]};
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{
  if(command==='native_stt_status'||command==='native_voices')throw Error('Outside synthetic fixture');
  if(command==='app_info')return{version:'0.4.0',protocol_version:1};
  if(command==='connect'||command==='native_stt_discard')return{};
  if(command==='get_json')return read(args.path);
  writes.push(command);throw Error('Unexpected mutation');
 });await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',route=>{if(route.request().method()!=='GET'){writes.push(route.request().url());return route.abort();}return route.fulfill({json:read(route.request().url())});});
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length===2&&!busy&&voiceInitialized);
 await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 await page.locator('#prompt').fill('Keep unsent draft exactly');
 const check=async(condition,message)=>{assert.equal(await condition,true,message);assertions++;};
 const open=selector=>page.locator(selector).evaluate(node=>node.open);
 const labelFit=selector=>check(page.locator(selector).evaluate(node=>node.scrollWidth<=node.clientWidth+1&&node.scrollHeight<=node.clientHeight+1),selector+' Close label fits without clipping');
 const esc=()=>page.keyboard.press('Escape');
 const cancel=selector=>page.locator(selector).evaluate(node=>!node.dispatchEvent(new Event('cancel',{cancelable:true})));
 const code=()=>page.evaluate(()=>HarkenCodeViewer.expand('const fixture = 1;','javascript',codeViewerBinding(),document.getElementById('project-prs-toggle')));
 const project=async()=>{await page.evaluate(()=>openProjectPrs());await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);};
 const voice=()=>page.evaluate(()=>{handsfree=true;voiceThread=selected;});
 const voiceActive=()=>page.evaluate(()=>handsfree);
 for(const selector of ['#settings-close','#picker-close','#thread-switcher-close','#project-prs-close','#code-viewer-back','#recent-close','#receipt-cancel','#mobile-tools-close','#sidebar-close','#search-exchange-close']){
  assert.equal(await page.locator(selector).textContent(),'Close',selector+' uses a generic Close label');
 }
 assertions++;
 // Settings: real Escape, native cancel, button and backdrop share cleanup.
 await page.locator('#settings-trigger').click();await labelFit('#settings-close');await page.evaluate(()=>document.getElementById('dict-vocab').value='unsaved local hints');
 await esc();await check(open('#settings-dialog').then(value=>!value),'Settings closes with Escape');
 await check(page.locator('#dict-vocab').inputValue().then(value=>value==='unsaved local hints'),'Unsaved settings are not reset by dismissal');
 await page.locator('#settings-trigger').click();await check(cancel('#settings-dialog'),'Native cancel is prevented and routed');
 await check(open('#settings-dialog').then(value=>!value),'Native cancel closes Settings');
 await page.locator('#settings-trigger').click();await page.locator('#settings-close').click();
 await page.locator('#settings-trigger').click();await page.locator('#settings-dialog').evaluate(node=>node.dispatchEvent(new MouseEvent('click',{bubbles:true,clientX:-1,clientY:-1})));
 await check(open('#settings-dialog').then(value=>!value),'Backdrop dismissal remains supported');
 if(width<650){
  await page.locator('#mobile-tools-trigger').click();await labelFit('#mobile-tools-close');await esc();await check(open('#mobile-tools-dialog').then(value=>!value),'Phone More closes with Escape');
  await check(page.evaluate(()=>document.activeElement.id==='mobile-tools-trigger'),'Phone More restores navigation focus');
  await page.locator('#sidebar-toggle').click();await labelFit('#sidebar-close');await page.evaluate(()=>openSettings());
  await esc();await check(page.evaluate(()=>!settingsDialog.open&&document.body.classList.contains('sidebar-open')),'First Escape closes Settings but keeps drawer');
  await esc();await check(page.evaluate(()=>!document.body.classList.contains('sidebar-open')),'Second Escape closes drawer');
 }
 // Picker and thread switcher do not cancel voice. Their Close buttons cancel selection only.
 await voice();await page.locator('#model-trigger').click();await labelFit('#picker-close');await esc();
 await check(page.evaluate(()=>document.getElementById('model-popup').hidden&&handsfree),'Picker closes without stopping hands-free');
 await esc();await check(voiceActive().then(value=>!value),'Bare Escape stops hands-free');
 await voice();await page.evaluate(()=>openThreadSwitcher());await labelFit('#thread-switcher-close');await esc();
 await check(page.evaluate(()=>!threadSwitcher.open&&handsfree),'Thread switcher closes without stopping voice');await esc();
 await page.evaluate(({id,other})=>{visitThread(other);visitThread(id);cycleRecentThreads(1,'Alt');},{id,other});
 await labelFit('#recent-close');await page.locator('#recent-close').click();await page.keyboard.up('Alt');
 await check(page.evaluate(id=>selected===id&&!recentCycle,id),'Recent Close does not switch on modifier release');
 await page.evaluate(()=>cycleRecentThreads(1,'Alt'));await cancel('#recent-threads');await page.keyboard.up('Alt');
 await check(page.evaluate(id=>selected===id&&!recentCycle,id),'Recent native cancel never commits');
 // Desktop dock has Escape; mobile dialog follows the same explicit preference policy.
 await project();await labelFit('#project-prs-close');await esc();await check(page.evaluate(()=>!projectPrsIsOpen()&&localStorage.getItem('harken.projectPrsOpen')==='false'),'Project Escape persists explicit closure');
 await project();await code();await page.waitForFunction(()=>HarkenCodeViewer.isOpen());await labelFit('#code-viewer-back');
 if(width>=650){
  await page.evaluate(()=>openSettings());await esc();
  await check(page.evaluate(()=>!settingsDialog.open&&HarkenCodeViewer.isOpen()&&!projectPrsIsOpen()),'New modal dismisses before docked code and cannot restore PR data');
 }
 // Hold Escape: even a synchronously reopened/restored layer survives repeats.
 await page.keyboard.down('Escape');await page.waitForFunction(()=>!HarkenCodeViewer.isOpen()&&projectPrsIsOpen());
 await page.keyboard.down('Escape');
 await check(page.evaluate(()=>projectPrsIsOpen()&&localStorage.getItem('harken.projectPrsOpen')==='true'),'Held Escape does not drain restored project panel');
 await page.keyboard.up('Escape');await esc();
 await check(page.evaluate(()=>!projectPrsIsOpen()),'Fresh Escape dismisses restored project data');
 await page.evaluate(()=>openProjectPrs(false));await page.waitForFunction(()=>!projectPrsRequest);await code();await esc();
 await check(page.evaluate(()=>projectPrsIsOpen()&&localStorage.getItem('harken.projectPrsOpen')==='false'),'Code restore never rewrites saved panel preference');
 await esc();await code();await cancel('#code-viewer');await check(page.evaluate(()=>!HarkenCodeViewer.isOpen()),'Code native cancel clears viewer state');
 // Reorder is above its drawer, below a newer modal. Close never sends order writes.
 if(width<650)await page.locator('#sidebar-toggle').click();
 await page.locator('.thread-actions').first().click();await voice();await esc();
 await check(page.evaluate(()=>!orderInteraction&&handsfree),'Reorder Escape cancels interaction without stopping voice');
 if(width<650)await check(page.evaluate(()=>document.body.classList.contains('sidebar-open')),'Reorder Escape leaves parent drawer open');
 await page.locator('.thread-actions').first().click();await page.getByRole('menuitem',{name:'Close thread reorder menu'}).click();
 await check(page.evaluate(()=>!orderInteraction),'Reorder offers an explicit Close');
 await page.locator('.thread-actions').first().click();await page.evaluate(()=>openSettings());await esc();
 await check(page.evaluate(()=>!settingsDialog.open&&Boolean(orderInteraction)),'New Settings modal wins over old reorder menu');await esc();
 if(width<650)await esc();await esc();
 // Receipt dismissal is not either reconciliation action, including a native cancel.
 await page.evaluate(()=>resolveButton.onclick());await page.waitForFunction(()=>receiptEvidence);await labelFit('#receipt-cancel');
 await check(page.locator('#receipt-received').textContent().then(value=>value==='Confirm received'),'Receipt confirmation label is preserved');
 await check(page.locator('#receipt-close-unresolved').textContent().then(value=>value==='Close without resending'),'Reconciliation decision label is preserved');
 await esc();await page.waitForFunction(()=>!receiptDialog.open&&!receiptEvidence);await check(page.evaluate(()=>!receiptDialog.open&&!receiptEvidence),'Receipt Escape is a plain dismissal');
 await page.evaluate(()=>resolveButton.onclick());await page.waitForFunction(()=>receiptEvidence);await cancel('dialog[aria-label="Resolve delivery"]');
 // IME Escape has no application-side dismissal; repeat Escape never closes a new layer.
 await page.evaluate(()=>{openSettings();document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',isComposing:true,bubbles:true,cancelable:true}));});
 await check(open('#settings-dialog'),'IME key does not dismiss Settings');await esc();
 // In-flight recording is retained while a window closes; fallback discards/aborts only.
 await page.locator('#model-trigger').click();await page.evaluate(()=>{dictPending=true;dictAbort=new AbortController();window.fixtureAbort=dictAbort;});await esc();
 await check(page.evaluate(()=>dictPending&&!fixtureAbort.signal.aborted),'Closing picker preserves pending capture');
 await esc();await check(page.evaluate(()=>fixtureAbort.signal.aborted&&document.getElementById('dict-status').textContent.includes('Nothing transcribed or sent')),'Next Escape discards capture without transcribing');
 await page.evaluate(()=>{dictPending=false;dictAbort=null;dictState();});
 // Search request cancellation remains separate from child/parent dismissal.
 await page.locator('#conversation-search-trigger').click();await page.locator('#conversation-query').fill('matched');await page.locator('#conversation-search-form button[type=submit]').click();
 await page.locator('.conversation-result').click();await page.waitForFunction(()=>!document.getElementById('search-exchange').hidden);await labelFit('#search-exchange-close');await labelFit('#conversation-search-close');
 await page.locator('#search-exchange-close').focus();await esc();await check(page.evaluate(()=>conversationSearch.open&&document.getElementById('search-exchange').hidden),'Exchange dismisses before parent search');
 await check(page.evaluate(()=>document.activeElement.matches('.conversation-result')&&document.activeElement.getClientRects().length>0),'Exchange dismissal restores visible result focus without a phone keyboard');
 await page.locator('.conversation-result').click();await page.waitForFunction(()=>!document.getElementById('search-exchange').hidden);await page.locator('#search-exchange-close').click();
 await check(page.evaluate(()=>conversationSearch.open&&document.activeElement.matches('.conversation-result')),'Exchange Close button restores originating result focus');
 await esc();await check(open('#conversation-search').then(value=>!value),'Next Escape closes search');
 // Native confirm remains browser-owned; cancel cannot authorize a mutation.
 const nativeDialog=page.waitForEvent('dialog');const confirmResult=page.evaluate(()=>window.confirm('Synthetic destructive authorization?'));
 await (await nativeDialog).dismiss();assert.equal(await confirmResult,false);assertions++;
 await check(page.locator('#prompt').inputValue().then(value=>value==='Keep unsent draft exactly'),'Every dismissal preserves the composer draft');
 if(width<650)await check(page.evaluate(()=>document.activeElement.id!=='prompt'),'Phone dismissal does not summon the composer keyboard');
 assert.deepEqual(writes,[],'Dismissal never mutates server/forge/agent state');assert.deepEqual(errors,[],'No startup/TDZ or input-handler errors');
 await context.close();console.log('PASS: '+assertions+' dismissal assertions ('+width+'px '+(native?'mock native':'browser')+')');
}
(async()=>{
 const server=http.createServer((req,res)=>{const file=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','code-viewer.js','style.css','vendor/marked.js','vendor/purify.js','vendor/highlight.min.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-dismiss-'));let browser;
 try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,390);await scenario(browser,base,1280);await scenario(browser,base,1280,true);}
 finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
