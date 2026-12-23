'use strict';
// Synthetic snapshots only; no forge requests, live sessions or actions.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64);
const iphone='Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1';
async function scenario(browser,base,{userAgent,native=false,width=390,expected=false}={}){
 const context=await browser.newContext({viewport:{width,height:844},...(userAgent?{userAgent}:{}),hasTouch:width===390}),page=await context.newPage(),errors=[],writes=[];
 let text='Changes requested by reviewer-one. <img src=x onerror="window.injected=true">',followup=null,updated=false;
 const snapshot=()=>({repository:'forge.example/team/project',status:'ok',stale:false,items:[{number:42,url:'https://forge.example/team/project/pull/42',title:'Fixture',author:'reviewer',state:'OPEN',review:'changes 0/1',review_tooltip:text,updated_fields:updated?['review']:[],...(followup?{head_sha:'a'.repeat(40),review_followup:followup}:{})}],updated_at:'2026-12-20T00:00:00Z'});
 function read(url){const p=new URL(url,base).pathname;if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};if(p==='/api/threads')return{project_prs_enabled:true,threads:[{id,title:'Fixture',project:'/fixture',cli:'claude',status:'idle'}]};if(p==='/api/project-prs')return snapshot();if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[]};return{messages:[]};}
 page.on('pageerror',e=>errors.push(e.message));
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='native_stt_status'||command==='native_voices')throw Error('Not configured');if(command==='get_json')return read(args.path);writes.push(command);throw Error('No mutations');});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',route=>{if(route.request().method()!=='GET'){writes.push(route.request().method());return route.abort();}return route.fulfill({json:read(route.request().url())});});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>!projectPrsRequest&&document.querySelector('#project-prs-items .project-pr-data-row'));
 const cell=page.locator('.project-pr-data-row').first().locator('td').nth(5),details=cell.locator('details');
 assert.equal(await details.count(),expected?1:0);
 if(expected){
  assert.equal(await cell.getAttribute('title'),null);assert.equal(await details.getAttribute('open'),null);
  const summary=details.locator('summary');assert.equal(await summary.textContent(),'changes 0/1');await summary.tap();
  assert.notEqual(await details.getAttribute('open'),null);assert.equal(await details.locator('.iphone-pr-review-explanation').textContent(),text);
  assert.equal(await details.locator('img').count(),0);assert.equal(await page.evaluate(()=>Boolean(window.injected)),false);
  assert(await summary.evaluate(n=>n.getBoundingClientRect().height>=44),'Touch target is at least 44px');
  await summary.tap();assert.equal(await details.getAttribute('open'),null);
  text='Updated reviewer details';await page.evaluate(()=>loadProjectPrs());await page.waitForFunction(()=>!projectPrsRequest);
  assert.equal(await details.getAttribute('open'),null,'Snapshot refresh never leaves stale details open');await details.locator('summary').tap();assert.equal(await details.locator('.iphone-pr-review-explanation').textContent(),text);
  await page.locator('#project-prs-close').click();assert.equal(await page.locator('.iphone-pr-review-details').count(),0,'Closing discards disclosure');
 }else{assert.equal(await cell.getAttribute('title'),text,'Non-iPhone/native desktop hover unchanged');assert.equal(await cell.textContent(),'changes 0/1');}
 if(expected){await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>!projectPrsRequest);}
 followup={state:'AWAITING_REREVIEW',head_sha:'a'.repeat(40),requested_at:'2026-12-19T12:00:00Z',reviewers:['reviewer-one']};
 await page.evaluate(()=>loadProjectPrs());await page.waitForFunction(()=>!projectPrsRequest);
 assert.equal(await cell.locator('.pr-awaiting-rereview').textContent(),'Re-review');assert.equal(await cell.locator('.pr-last-review').count(),0);
 if(expected){assert.equal(await details.locator('summary').textContent(),'Re-review');await details.locator('summary').tap();assert.match(await details.locator('.iphone-pr-review-explanation').textContent(),/re-review requested from reviewer-one.*Last review: changes 0\/1/);}
 else {assert.equal(await cell.textContent(),'Re-review');assert.match(await cell.getAttribute('title'),/re-review requested from reviewer-one.*Last review: changes 0\/1/);}
 updated=true;await page.evaluate(()=>loadProjectPrs());await page.waitForFunction(()=>!projectPrsRequest);
 assert.equal(await cell.locator('.pr-awaiting-rereview').evaluate(node=>getComputedStyle(node).color),'rgb(255, 230, 0)','Updated nested review label uses bright yellow text');
 assert.equal(await cell.locator('.project-update-dot').count(),0);
 if(expected){
  assert.equal(await details.locator('summary').evaluate(node=>getComputedStyle(node).color),'rgb(255, 230, 0)');
  assert.match(await details.locator('summary').getAttribute('aria-description'),/Updated since last Harken action/);
  assert.notEqual(await details.locator('.iphone-pr-review-explanation').evaluate(node=>getComputedStyle(node).color),'rgb(255, 230, 0)','Expanded explanation retains its neutral color');
 }
 updated=false;await page.evaluate(()=>loadProjectPrs());await page.waitForFunction(()=>!projectPrsRequest);
 assert.equal(await cell.locator('.project-field-updated').count(),0,'Seen state restores original label styling');
 assert.notEqual(await cell.locator('.pr-awaiting-rereview').evaluate(node=>getComputedStyle(node).color),'rgb(255, 230, 0)');
 followup={...followup,head_sha:'b'.repeat(40)};await page.evaluate(()=>loadProjectPrs());await page.waitForFunction(()=>!projectPrsRequest);
 assert.equal(await cell.locator('.pr-awaiting-rereview').count(),0,'Different head never inherits re-review state');
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);await context.close();console.log('PASS: '+(expected?'iPhone tap review details':'unchanged non-iPhone/native hover')+' ('+width+'px)');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-iphone-details-'));let browser;try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,{userAgent:iphone,expected:true});await scenario(browser,base,{width:1280});await scenario(browser,base,{userAgent:'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130.0.0.0 Mobile Safari/537.36'});await scenario(browser,base,{native:true,width:1280,userAgent:iphone});}finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
