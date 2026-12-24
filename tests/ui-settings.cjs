'use strict';
// Sectioned Settings and phone composer tests; synthetic reads only.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),thread='a'.repeat(64);
async function scenario(browser,base,width,native=false,mac=false){
 const page=await browser.newPage({viewport:{width,height:850}}),errors=[],writes=[],projectReads=[];
 if(mac)await page.addInitScript(()=>Object.defineProperty(navigator,'platform',{value:'MacIntel'}));
 page.on('pageerror',e=>errors.push(e.message));
 function read(url){const p=new URL(url,base).pathname;if(p==='/api/project-prs'){projectReads.push(url);return{repository:'forge.example/team/project',items:[],status:'ok'};}if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};if(p==='/api/threads')return{threads:[{id:thread,title:'Settings fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}],project_prs_enabled:true,attachments_enabled:true};if(p==='/api/submission')return{submission:null};if(p==='/api/models')return{options:[]};if(p==='/api/dictation/providers')return{providers:[]};return{messages:[]};}
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);writes.push(command);throw Error('Unexpected write');});await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});}
 await page.route('**/api/**',route=>{if(route.request().method()!=='GET'){writes.push(route.request().url());return route.abort();}return route.fulfill({json:read(route.request().url())});});
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 if(width<=650)await page.locator('#sidebar-toggle').click();
 await page.locator('button.thread').first().click();await page.waitForFunction(()=>!busy);await page.locator('#prompt').fill('Keep this draft exactly');
 assert.equal(await page.locator('#mobile-tools-trigger').isVisible(),width<=650);
 assert.equal(await page.locator('#mobile-tools-dialog').isVisible(),false);
 assert.equal(await page.locator('.composer #model-trigger').isVisible(),true,'Provider/model selection stays directly reachable without opening Settings');
 const chord=mac?'Meta+,':'Control+,';
 await page.locator('#prompt').focus();
 const ignored=await page.evaluate(mac=>{
  const input=document.getElementById('prompt');
  for(const extra of [{repeat:true},{isComposing:true},{shiftKey:true},{altKey:true}])input.dispatchEvent(new KeyboardEvent('keydown',{key:',',bubbles:true,cancelable:true,...(mac?{metaKey:true}:{ctrlKey:true}),...extra}));
  return document.getElementById('settings-dialog').open;
 },mac);
 assert.equal(ignored,false,'IME, held and modified chords do not open Settings');
 await page.keyboard.press(chord);assert.equal(await page.locator('#settings-dialog').isVisible(),true);
 assert.equal(await page.locator('#settings-tab-general').evaluate(n=>n===document.activeElement),true,'Shortcut open focuses General');
 await page.locator('#settings-tab-voice').click();await page.keyboard.press(chord);
 assert.equal(await page.locator('#settings-tab-voice').getAttribute('aria-selected'),'true','Repeated shortcut retains section');
 await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.getElementById('settings-dialog').open&&document.activeElement===document.getElementById(innerWidth<=650?'settings-trigger':'prompt'));
 assert.equal(await page.locator('#prompt').evaluate(n=>n===document.activeElement),width>650,'Only desktop restores drafting focus');
 assert.equal(await page.locator('#prompt').inputValue(),'Keep this draft exactly');
 await page.locator('#settings-trigger').click();
 assert.equal(await page.locator('#settings-tab-general').getAttribute('aria-selected'),'true');
 assert.equal(await page.locator('#settings-tab-general').evaluate(n=>n===document.activeElement),true,'Button open focuses General');
 const expected=['general','appearance','voice','session','connection','connectors','shortcuts','about'];
 assert.deepEqual(await page.locator('#settings-nav button').evaluateAll(nodes=>nodes.map(n=>n.id.replace('settings-tab-',''))),expected);
 for(const section of expected){
  await page.locator('#settings-tab-'+section).click();
  if(section==='shortcuts'){
   assert.equal(await page.locator('#keyboard-shortcuts').isVisible(),true);
   assert.equal(await page.locator('#show-shortcuts,#shortcuts-dialog,#shortcuts-close').count(),0,'No extra button or popup');
   await page.keyboard.press(chord);
   assert.equal(await page.locator('#settings-tab-shortcuts').getAttribute('aria-selected'),'true');
   assert.match(await page.locator('#shortcuts-list').textContent(),/Open SettingsMod\+,/);
   assert.equal(await page.locator('dialog[open]').count(),1);
  }
  assert.equal(await page.locator('#settings-panel-'+section).isVisible(),true);
  assert.equal(await page.locator('#settings-content [role=tabpanel]:visible').count(),1);
  if(section==='voice'){
   assert.equal(await page.locator('#dictation').evaluate(node=>node.tagName),'DIV');
   assert.equal(await page.locator('#dictation summary').count(),0,'Voice needs no second disclosure');
   assert.equal(await page.locator('#dict-provider').isVisible(),true);
   assert.equal(await page.locator('#auto-read').isVisible(),true);
  }
  const geometry=await page.evaluate(()=>{const d=document.getElementById('settings-dialog'),c=document.getElementById('settings-content');const b=d.getBoundingClientRect();return{left:b.left,right:b.right,top:b.top,bottom:b.bottom,page:document.documentElement.scrollWidth<=innerWidth,content:c.scrollWidth<=c.clientWidth};});
  assert(geometry.page&&geometry.content,JSON.stringify({section,width,geometry}));assert(geometry.left>=-1&&geometry.right<=width+1);assert(geometry.top>=-1&&geometry.bottom<=851);
 }
 await page.locator('#settings-tab-connectors').click();
 assert.equal(await page.locator('#settings-tab-connectors').getAttribute('aria-selected'),'true');
 assert.equal(await page.locator('#project-prs-trigger').count(),0,'Connectors settings has no project data launch button');
 assert.equal(await page.locator('#project-prs-config-status').isVisible(),true);
 assert.equal(await page.locator('#project-prs-config-status').textContent(),'Available for mapped projects.');
 assert.equal(await page.locator('#project-prs-settings-title').isVisible(),true);
 const intro=page.locator('#settings-panel-connectors p').filter({hasText:'Read-only project snapshots supplied by your external tools.'});
 assert.equal(await intro.isVisible(),true,'Connectors configuration explains the external snapshot source');
 const help=page.locator('#settings-panel-connectors .settings-help');
 assert.equal(await help.locator('summary').isVisible(),true);
 assert.equal(await help.locator('summary').textContent(),'How connectors work');
 await help.locator('summary').click();assert.equal(await help.evaluate(node=>node.open),true);await help.locator('summary').click();
 assert.equal(await page.locator('#settings-panel-connectors #project-prs-table,#settings-panel-connectors #project-prs-items,#settings-panel-connectors #project-prs-summary').count(),0,'Connectors settings contains configuration/help only, never inline PR data');
 assert.equal(await page.locator('#project-prs-panel').isVisible(),false);
 assert.equal(await page.locator('#project-prs-dialog').isVisible(),false);
 assert.deepEqual(projectReads,[],'Opening Connectors settings does not fetch project data');
 await page.locator('#settings-tab-appearance').click();await page.locator('#font-size').fill('16');await page.locator('#font-size').dispatchEvent('change');
 await page.locator('#settings-tab-general').focus();await page.keyboard.press('ArrowRight');assert.equal(await page.locator('#settings-tab-appearance').getAttribute('aria-selected'),'true');
 await page.locator('#settings-tab-session').click();
 if(width<=650){assert.equal(await page.locator('#settings-panel-session #model-trigger,#settings-panel-session #attach-screenshot').count(),0);assert.equal(await page.locator('#mobile-tools-body #attach-screenshot').count(),1);assert.equal(await page.locator('.composer #model-trigger').count(),1);assert.equal(await page.locator('.composer #attach-screenshot').count(),0);assert.equal(await page.locator('.composer #handsfree').count(),1);}
 await page.locator('#settings-close').click();await page.waitForFunction(()=>!document.getElementById('settings-dialog').open&&document.activeElement===document.getElementById(innerWidth<=650?'settings-trigger':'prompt'));assert.equal(await page.locator('#prompt').inputValue(),'Keep this draft exactly');assert.equal(await page.locator('#prompt').evaluate(n=>n===document.activeElement),width>650);
 await page.locator('#settings-trigger').click();assert.equal(await page.locator('#settings-tab-general').getAttribute('aria-selected'),'true');await page.keyboard.press('Escape');assert.equal(await page.locator('#settings-dialog').isVisible(),false);
 if(width<=650){
  assert.equal(await page.locator('.composer button:visible').count(),5,'Phone composer has More, model, mic, hands-free and Send when idle');
  await page.locator('#mobile-tools-trigger').click();
  assert.equal(await page.locator('#mobile-tools-dialog').isVisible(),true);
  assert.equal(await page.locator('#mobile-tools-trigger').getAttribute('aria-expanded'),'true');
  assert.equal(await page.locator('#mobile-tools-body #attach-screenshot').isVisible(),true);
  const moreBox=await page.locator('#mobile-tools-dialog').boundingBox();assert(moreBox.x>=0&&moreBox.x+moreBox.width<=width);
  await page.keyboard.press('Escape');
  // Native dialog close restores focus before the close event updates ARIA.
  await page.waitForFunction(()=>{
   const trigger=document.getElementById('mobile-tools-trigger');
   return document.activeElement===trigger&&trigger.getAttribute('aria-expanded')==='false';
  });
  for(const [label,section] of [['Session controls','session'],['Voice settings','voice'],['Settings','general']]){
   await page.locator('#mobile-tools-trigger').click();await page.locator('#mobile-tools-body').getByRole('button',{name:label,exact:true}).click();
   await page.waitForFunction(()=>document.activeElement?.id.startsWith('settings-tab-'));
   assert.equal(await page.locator('#mobile-tools-dialog').isVisible(),false);
   assert.equal(await page.locator('#settings-tab-'+section).getAttribute('aria-selected'),'true');
   assert.equal(await page.locator('#prompt').inputValue(),'Keep this draft exactly');
   await page.locator('#settings-close').click();
  }
  await page.locator('#mobile-tools-trigger').click();await page.locator('#mobile-tools-close').click();
  assert.equal(await page.locator('#mobile-tools-dialog').isVisible(),false);
  await page.locator('#mobile-tools-trigger').click();
  const [chooser]=await Promise.all([page.waitForEvent('filechooser'),page.locator('#mobile-tools-body #attach-screenshot').click()]);
  assert(chooser,'More opens the existing screenshot file picker without an upload');
  assert.equal(await page.locator('#mobile-tools-dialog').isVisible(),false);
  assert.equal(await page.locator('#prompt').inputValue(),'Keep this draft exactly');
  await page.locator('#mobile-tools-trigger').click();await page.setViewportSize({width:1280,height:850});
  await page.waitForFunction(()=>!document.getElementById('mobile-tools-dialog').open&&document.querySelector('.composer #attach-screenshot'));
  assert.equal(await page.locator('#mobile-tools-trigger').isVisible(),false);
  await page.setViewportSize({width,height:850});
  await page.waitForFunction(()=>document.querySelector('#mobile-tools-body #attach-screenshot'));
  assert.equal(await page.locator('#mobile-tools-trigger').isVisible(),true);
  assert.equal(await page.locator('.composer #handsfree').isVisible(),true);
  assert.equal(await page.locator('#settings-panel-voice #handsfree').count(),0,'Hands-free toggle stays in composer, not duplicated in Settings');
  await page.locator('.composer #model-trigger').click();
  assert.equal(await page.locator('#settings-dialog').isVisible(),false);
  assert.equal(await page.locator('#model-popup').isVisible(),true,'Phone model icon opens the picker directly');
  await page.keyboard.press('Escape');
  await page.locator('#prompt').focus();await page.keyboard.press('Control+Shift+m');
  assert.equal(await page.locator('#settings-dialog').isVisible(),false);assert.equal(await page.locator('#model-popup').isVisible(),true);
  assert.equal(await page.locator('#model-search').evaluate(n=>n===document.activeElement),true);
  await page.keyboard.press('Escape');await page.locator('#settings-trigger').click();await page.keyboard.press('Control+Shift+m');
  assert.equal(await page.locator('#settings-tab-general').getAttribute('aria-selected'),'true');assert.equal(await page.locator('#model-popup').isVisible(),false,'Model shortcut does not open a picker behind Settings');
  await page.locator('#settings-close').click();
 }
 if(!native){await page.evaluate(()=>openTokenSettings());assert.equal(await page.locator('#settings-tab-connection').getAttribute('aria-selected'),'true');await page.locator('#web-token').fill('unsaved-secret');await page.locator('#settings-close').click();await page.waitForFunction(()=>document.getElementById('web-token').value==='');assert.equal(await page.locator('#web-token').inputValue(),'');}
 await page.evaluate(()=>openVoiceSettings());assert.equal(await page.locator('#settings-tab-voice').getAttribute('aria-selected'),'true');await page.locator('#settings-close').click();
 assert.deepEqual(projectReads,[],'Settings interactions never fetch project data');assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);await page.close();console.log('PASS: sectioned Settings, phone More actions, configuration-only connectors, keyboard/focus/draft/secret and geometry ('+width+'px '+(native?mac?'native Mac':'native Windows':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const file=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-settings-'));const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});try{const base='http://127.0.0.1:'+server.address().port;for(const width of [320,390,1280])await scenario(browser,base,width);await scenario(browser,base,1280,true);await scenario(browser,base,1280,true,true);}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
