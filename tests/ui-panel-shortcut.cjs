'use strict';
// Synthetic panel keyboard tests; no live coding prompt or network service.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../ui'),thread='a'.repeat(64);
async function scenario(browser,base,mac,width=1280){
 const page=await browser.newPage({viewport:{width,height:900}}),errors=[],writes=[];let enabled=true,reads=0;
 if(mac)await page.addInitScript(()=>Object.defineProperty(navigator,'platform',{value:'MacIntel'}));page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/api/**',route=>{assert.equal(route.request().method(),'GET');const p=new URL(route.request().url()).pathname;let body={messages:[]};if(p==='/api/health')body={server_version:'0.4.0',protocol_version:1};if(p==='/api/threads')body={project_prs_enabled:enabled,threads:[{id:thread,title:'Shortcut fixture',project:'/fixture',cli:'claude',status:'idle'}]};if(p==='/api/submission')body={submission:null};if(p==='/api/dictation/providers')body={providers:[]};if(p==='/api/project-prs'){reads++;body={repository:null,items:[],updated_at:null,stale:true,status:'unmapped'};}return route.fulfill({json:body});});
 await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>threads.length>0);await page.evaluate(id=>selectThread(id),thread);await page.waitForFunction(()=>!busy);await page.locator('#prompt').fill('Keep draft');
 const chord=(mac?'Meta':'Control')+'+Alt+b';
 async function press(){await page.keyboard.press(chord);}
 async function fire(extra={}){return page.evaluate(({mac,extra})=>{const event=new KeyboardEvent('keydown',{key:'b',code:'KeyB',altKey:true,bubbles:true,cancelable:true,...(mac?{metaKey:true}:{ctrlKey:true}),...extra});document.getElementById('prompt').dispatchEvent(event);return event.defaultPrevented;},{mac,extra});}
 if(width>900){
  await press();await page.waitForFunction(()=>projectPrsSideOpen&&!projectPrsRequest);assert.equal(reads,1);assert.equal(await page.locator('#prompt').inputValue(),'Keep draft');
  await fire({repeat:true});assert.equal(await page.evaluate(()=>projectPrsSideOpen),true,'Held key does not toggle');
  await press();assert.equal(await page.evaluate(()=>projectPrsSideOpen),false);assert.equal(await page.locator('#prompt').evaluate(n=>n===document.activeElement),true);
  for(const extra of [{isComposing:true},{altKey:false},{shiftKey:true},{repeat:true},mac?{ctrlKey:true}:{metaKey:true},{key:'|',code:'Backslash',shiftKey:true,altKey:false}]){await fire(extra);assert.equal(await page.evaluate(()=>projectPrsSideOpen),false);}
  await page.evaluate(()=>openSettings('shortcuts'));await fire();assert.equal(await page.evaluate(()=>projectPrsSideOpen),false,'Settings owns its keyboard');assert.match(await page.locator('#shortcuts-list').textContent(),/Toggle data connectors panel/);await page.locator('#settings-close').click();
  await page.locator('#model-trigger').click();await fire();assert.equal(await page.evaluate(()=>projectPrsSideOpen),false,'Model popup owns its keyboard');await page.keyboard.press('Escape');
  enabled=false;await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());assert.equal(await fire(),false);assert.equal(await page.evaluate(()=>projectPrsSideOpen),false);
 }else{await press();assert.equal(await page.evaluate(()=>projectPrsIsOpen()),false);assert.equal(reads,0);}
 assert.equal(await page.locator('#prompt').inputValue(),'Keep draft');assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);await page.close();console.log('PASS: panel shortcut '+(mac?'Cmd':'Ctrl')+'+Alt+B, IME/repeat/modal/capability/draft guards ('+width+'px)');
}
(async()=>{const server=http.createServer((req,res)=>{const file=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-panel-key-'));const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false);await scenario(browser,base,true);await scenario(browser,base,false,390);}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
