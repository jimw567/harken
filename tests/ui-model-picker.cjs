'use strict';
// Actual UI and synthetic model receipts only; no live CLI or model calls.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64);
async function scenario(browser,base,{width=1280,height=900,native=false,cli='claude'}={}){
 const phone=width<=650||height<=500;
 const context=await browser.newContext({viewport:{width,height},...(phone?{isMobile:true,hasTouch:true}: {})});
 const page=await context.newPage(),errors=[],writes=[];
 let project='/workspace/picker',status='idle',submission=null,catalogMode='normal',model='fixture-retired-current';
 const choices=[{model:'fixture-next',label:'Next model',description:'Configured model option'},{model:'fixture-other',label:'Other model'}];
 page.on('pageerror',error=>errors.push(error.message));
 await page.addInitScript(()=>{const original=setInterval;window.setInterval=(fn,...args)=>fn.name==='refresh'?0:original(fn,...args);});
 async function read(endpoint){const url=new URL(endpoint,base),route=url.pathname;
  if(route==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(route==='/api/threads')return{threads:[{id,title:'Picker fixture',project,server:'fixture',pane:'p1',cli,status,codex_send:true,capabilities:{structured_messages:true,change_model:true}},{id:other,title:'Other thread',project:'/workspace/other',server:'fixture',pane:'p2',cli,status:'idle',codex_send:true,capabilities:{structured_messages:true,change_model:true}}]};
  if(route==='/api/models'){
   if(catalogMode==='failure')throw Error('Synthetic missing catalog');
   return{options:catalogMode==='empty'?[]:catalogMode==='removed'?[choices[1]]:choices};
  }
  if(route==='/api/messages')return{messages:[{id:'response',role:'assistant',text:'Recorded response'}],model,model_source:cli==='codex'?'last-turn-context':'last-assistant-response',model_timestamp:'2026-12-01T00:00:00Z',...(cli==='codex'?{structured_messages:true,turn:{id:'turn',complete:true,user_ids:[]}}:{})};
  if(route==='/api/submission')return{submission};
  if(route==='/api/dictation/providers')return{providers:[]};
  return{};
 }
 async function write(payload){
  writes.push(payload);assert.equal(payload.thread,id);assert.equal(payload.model,'fixture-next');
  submission={thread:id,request_id:payload.request_id,state:'accepted',requested_model:payload.model,model_change_state:'unverified'};
  return{submission};
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{
  if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect'||command==='disconnect')return{};
  if(command==='get_json')return read(args.path);
  if(command==='model_select')return write({thread:args.thread,model:args.model,request_id:args.requestId});
  if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');
  throw Error('Unexpected native operation '+command);
 });await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',async route=>{
  const request=route.request();
  if(request.method()==='GET'){try{return await route.fulfill({json:await read(request.url())});}catch{return route.fulfill({status:404,json:{error:'Synthetic unavailable catalog'}});}}
  assert.equal(new URL(request.url()).pathname,'/api/model');return route.fulfill({json:await write(request.postDataJSON())});
 });
 async function refresh(){await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);}
 async function open(){await page.locator('#model-trigger').click();await page.waitForFunction(()=>!document.querySelector('#model-popup').hidden);await page.waitForFunction(()=>modelCatalogs.has(selected));}
 async function stage(){await page.locator('.model-choice').filter({hasText:'Next model'}).click();assert.equal(writes.length,0);assert.equal(await page.locator('#picker-confirmation').isVisible(),true);assert.equal(await page.locator('#prompt').inputValue(),'Keep this draft');}
 try{
  await page.goto(base+'/#token=fixture');
  if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
  await page.waitForFunction(()=>threads.length===2&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
  await page.locator('#prompt').fill('Keep this draft');await open();
  const summary=page.locator('#picker-current');
  assert.match(await summary.textContent(),/Last reported model: fixture-retired-current/,'Current metadata remains visible even outside the configured catalog');
  assert.match(await summary.textContent(),/not a guarantee for the next response/);assert(await summary.isVisible());
  if(phone)assert.notEqual(await page.evaluate(()=>document.activeElement.id),'model-search','Opening picker does not summon phone keyboard');
  await page.locator('#model-search').fill('No matching choice');assert.equal(await page.locator('.model-choice').count(),0);assert.match(await summary.textContent(),/fixture-retired-current/);
  await page.locator('#model-search').fill('');await stage();
  assert.match(await page.locator('#picker-confirmation-text').textContent(),/fixture-next/);
  assert.equal(await page.evaluate(()=>document.activeElement.id),'picker-cancel','A selection never focuses the destructive follow-up action');
  const popup=await page.locator('#model-popup').boundingBox(),apply=await page.locator('#picker-apply').boundingBox(),current=await summary.boundingBox();
  assert(popup.x>=0&&popup.x+popup.width<=width+1&&popup.y>=0&&popup.y+popup.height<=height+1,'Picker stays in the viewport');
  assert(apply.height>=44&&apply.y>=0&&apply.y+apply.height<=height+1);assert(current.y>=popup.y&&current.y+current.height<=popup.y+popup.height);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  if(process.env.TEST_OUTPUT_DIR){fs.mkdirSync(process.env.TEST_OUTPUT_DIR,{recursive:true});await page.screenshot({path:path.join(process.env.TEST_OUTPUT_DIR,'picker-confirm-'+width+'-'+cli+'-'+native+'.png')});}
  await page.locator('#picker-cancel').click();assert.equal(await page.locator('#picker-confirmation').isVisible(),false);assert.equal(writes.length,0);
  await stage();await page.keyboard.press('Escape');assert.equal(await page.locator('#model-popup').isVisible(),false);await open();assert.equal(await page.locator('#picker-confirmation').isVisible(),false);
  await stage();await page.locator('#picker-close').click();await open();assert.equal(await page.locator('#picker-confirmation').isVisible(),false);
  // Pointer dismissal also discards, not merely hides, the staged choice.
  await stage();await page.mouse.click(1,1);await open();assert.equal(await page.locator('#picker-confirmation').isVisible(),false);
  await stage();await page.evaluate(other=>selectThread(other),other);await page.waitForFunction(()=>!busy);await open();assert.equal(await page.locator('#picker-confirmation').isVisible(),false);assert.equal(writes.length,0);
  await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));await open();await stage();
  project='/workspace/replaced';await refresh();assert.equal(await page.locator('#picker-confirmation').isVisible(),false);await page.locator('#picker-apply').evaluate(button=>button.click());assert.equal(writes.length,0);
  await stage();catalogMode='removed';await page.evaluate(()=>loadModelCatalog());assert.equal(await page.locator('#picker-confirmation').isVisible(),false);assert.equal(writes.length,0);
  catalogMode='normal';await page.evaluate(()=>loadModelCatalog());await stage();
  status='working';await refresh();assert.equal(await page.locator('#picker-apply').isDisabled(),true);await page.locator('#picker-apply').evaluate(button=>button.click());assert.equal(writes.length,0);
  status='idle';await refresh();submission={state:'accepted',thread:id,request_id:'earlier'};await refresh();assert.equal(await page.locator('#picker-apply').isDisabled(),true);
  submission=null;await page.evaluate(()=>{submissions.clear();save('submission',selected,null);});await refresh();
  // Connection lifecycle clears staged consent, even with the same thread id.
  await page.evaluate(()=>{connectionGeneration++;updatePicker();});assert.equal(await page.locator('#picker-confirmation').isVisible(),false);
  await page.evaluate(()=>closePicker());await open();await stage();
  // Provider inspection is not provider or model switching and clears staging.
  await page.locator('[data-provider="'+(cli==='claude'?'codex':'claude')+'"]').click();assert.equal(await page.locator('#picker-confirmation').isVisible(),false);assert.match(await summary.textContent(),/fixture-retired-current/);
  await page.locator('[data-provider="'+cli+'"]').click();
  catalogMode='empty';await page.evaluate(()=>loadModelCatalog());assert.match(await summary.textContent(),/fixture-retired-current/);assert.equal(await page.locator('.model-choice').count(),0);
  catalogMode='normal';await page.evaluate(()=>loadModelCatalog());await stage();
  catalogMode='failure';await page.evaluate(()=>loadModelCatalog());assert.match(await summary.textContent(),/fixture-retired-current/);assert.equal(await page.locator('#picker-confirmation').isVisible(),false);assert.equal(writes.length,0);
  model=null;await refresh();assert.match(await summary.textContent(),/Last reported model: unknown/);
  model='fixture-retired-current';catalogMode='normal';await refresh();await page.evaluate(()=>loadModelCatalog());await stage();
  // Confirmation is a separate button activation; double activation sends once.
  await page.locator('#picker-apply').evaluate(button=>{button.click();button.click();});await page.waitForFunction(()=>!switchingModel);
  assert.equal(writes.length,1);assert.equal(writes[0].model,'fixture-next');assert.equal(await page.locator('#prompt').inputValue(),'Keep this draft');
  assert.match(await summary.textContent(),/Last reported model: fixture-retired-current/);assert.match(await summary.textContent(),/fixture-next \(requested\)/);
  await refresh();assert.equal(writes.length,1);assert.deepEqual(errors,[]);
  console.log('PASS: visible model summary, staged/cancelled/confirmed choices, viewport, stale binding/catalog, busy/delivery gates, one-shot and drafts ('+width+'x'+height+', '+cli+', '+(native?'mock-native':'browser')+')');
 }finally{await context.close();}
}
(async()=>{
 const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','code-viewer.js','style.css','vendor/marked.js','vendor/purify.js','vendor/highlight.min.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'text/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-model-picker-'));let browser;
 try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;
  for(const cli of ['claude','codex'])for(const size of [{width:390,height:844},{width:320,height:568},{width:844,height:390},{width:1280,height:900},{width:1280,height:900,native:true}])await scenario(browser,base,{...size,cli});
 }finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
