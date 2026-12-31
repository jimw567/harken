'use strict';
// Synthetic credentials and GET-only fixtures. Never reads real tokens or sessions.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),thread='a'.repeat(64),remembered='harken.rememberedToken';
async function scenario(browser,base,mobile){
 const context=await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],requests=[],posts=[];
 let current='valid_fixture_token',failure=null,hold=false,release=null;
 async function route(route){const req=route.request(),url=new URL(req.url());requests.push({path:url.pathname,url:req.url(),auth:req.headers().authorization});
  if(req.method()!=='GET'){posts.push(url.pathname);return route.abort();}
  if(failure==='network')return route.abort('connectionfailed');
  if(hold&&url.pathname==='/api/health'){hold=false;await new Promise(resolve=>release=resolve);}
  if(req.headers().authorization!=='Bearer '+current)return route.fulfill({status:401,json:{error:'Authentication required'}});
  if(failure==='invalid-health'&&url.pathname==='/api/health')return route.fulfill({json:{status:'not-ok'}});
  const data=url.pathname==='/api/health'?{status:'ok',server_version:'0.5.0',protocol_version:1}
   :url.pathname==='/api/threads'?{threads:[{id:thread,title:'Remember fixture',project:'/fixture',cli:'claude',status:'idle'}]}
   :url.pathname==='/api/submission'?{submission:null}:url.pathname==='/api/dictation/providers'?{providers:[]}
   :url.pathname==='/api/models'?{options:[]}:{messages:[{id:'answer',role:'assistant',text:'Synthetic answer'}]};
  return route.fulfill({json:data}).catch(()=>{});
 }
 await context.route('**/api/**',route);
 async function page(url=base+'/'){const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));await page.goto(url);await page.waitForFunction(()=>!busy);return page;}
 async function settings(page){await page.locator('#settings-trigger').click();await page.locator('#settings-tab-connection').click();}
 const first=await page(base+'/#token='+current);
 await first.waitForFunction(()=>connectionReady&&!busy);
 assert.equal(await first.evaluate(key=>localStorage.getItem(key),remembered),null,'Pairing link never persists without consent');
 const unpaired=await page();await unpaired.locator('#update-token').waitFor();assert.match(await unpaired.locator('#notice').textContent(),/No token is saved/);await unpaired.close();
 await settings(first);await first.locator('#remember-device').check();
 await first.waitForFunction(key=>localStorage.getItem(key)==='valid_fixture_token',remembered);
 assert.match(await first.locator('#remember-device-status').textContent(),/remember sign-in/);
 const second=await page();await second.waitForFunction(()=>connectionReady&&!busy);assert.equal(await second.evaluate(()=>token),current);
 assert.equal(second.url(),base+'/');assert.equal(await second.evaluate(()=>document.getElementById('remember-device').checked),true);
 // Site storage is origin-scoped: localhost must not receive 127.0.0.1's token.
 const alternate=await page(base.replace('127.0.0.1','localhost')+'/');await alternate.locator('#update-token').waitFor();assert.equal(await alternate.evaluate(()=>token),'');await alternate.close();
 // Save localStorage only, just like a browser restart without tab sessionStorage.
 const storageState=await context.storageState();
 const restoredContext=await browser.newContext({storageState});await restoredContext.route('**/api/**',route);
 const restored=await restoredContext.newPage();await restored.goto(base+'/');await restored.waitForFunction(()=>connectionReady&&!busy);
 assert.equal(await restored.evaluate(()=>token),current,'Remembered sign-in survives simulated browser restart');await restoredContext.close();
 // The same valid remembered token survives a temporary transport failure.
 failure='network';await second.evaluate(()=>refresh());assert.equal(await second.evaluate(key=>localStorage.getItem(key),remembered),current);
 failure=null;await second.evaluate(()=>refresh());await second.waitForFunction(()=>connectionReady&&!busy);
 // Rotation requires verification of a new candidate; rejected input cannot replace it.
 current='new_fixture_token';await second.evaluate(()=>refresh());await second.locator('#update-token').waitFor();assert.match(await second.locator('#notice').textContent(),/saved token was rejected/);
 await settings(second);await second.locator('#web-token').fill('wrong_fixture_token');await second.locator('#web-token-connect').click();
 await second.waitForFunction(()=>document.getElementById('web-token-status').textContent.startsWith('Token rejected'));
 assert.equal(await second.evaluate(key=>localStorage.getItem(key),remembered),'valid_fixture_token');
 await second.locator('#web-token').fill(current);
 await Promise.all([second.waitForNavigation({waitUntil:'load'}),second.locator('#web-token-connect').click()]);
 await second.waitForFunction(()=>connectionReady&&!busy&&token==='new_fixture_token');
 assert.equal(await second.evaluate(key=>localStorage.getItem(key),remembered),current,'Only a verified replacement is remembered');
 // A rejected old pairing link must not erase a valid remembered credential.
 const oldLink=await page(base+'/#token=valid_fixture_token');await oldLink.locator('#update-token').waitFor();
 assert.equal(await oldLink.evaluate(key=>localStorage.getItem(key),remembered),current,'Unverified old links preserve a good remembered grant');await oldLink.close();
 const afterOldLink=await page();await afterOldLink.waitForFunction(()=>connectionReady&&!busy);assert.equal(await afterOldLink.evaluate(()=>token),current);await afterOldLink.close();
 // A transport failure while verifying a different link also preserves the grant.
 failure='network';const offline=await page(base+'/#token=unverified_fixture_token');assert.equal(await offline.evaluate(key=>localStorage.getItem(key),remembered),current);await offline.close();failure=null;
 const rememberedBeforeMalformed=current;current='malformed_fixture_token';failure='invalid-health';const malformed=await page(base+'/#token='+current);assert.equal(await malformed.evaluate(key=>localStorage.getItem(key),remembered),rememberedBeforeMalformed,'Malformed health cannot invalidate a remembered grant');await malformed.close();failure=null;
 // A verified rotated link clears the previous grant without persisting itself.
 current='paired_fixture_token';const paired=await page(base+'/#token='+current);await paired.waitForFunction(()=>connectionReady&&!busy);
 assert.equal(await paired.evaluate(key=>localStorage.getItem(key),remembered),null,'Verified new pairing clears old grant without silently saving replacement');
 assert.equal(await paired.locator('#remember-device').isChecked(),false);
 const fresh=await page();await fresh.locator('#update-token').waitFor();assert.equal(await fresh.evaluate(()=>token),'');await fresh.close();
 await settings(paired);await paired.locator('#remember-device').check();await paired.waitForFunction(({key,value})=>localStorage.getItem(key)===value,{key:remembered,value:current});await paired.close();
 // A stale tab session is not silently changed by another tab pairing. Re-pair it.
 await second.goto('about:blank');await second.goto(base+'/#token='+current);await second.waitForFunction(()=>connectionReady&&!busy);
 // Opt-out removes persistence without signing out the current tab.
 await settings(second);await second.locator('#remember-device').uncheck();assert.equal(await second.evaluate(key=>localStorage.getItem(key),remembered),null);
 assert.equal(await second.evaluate(()=>token),current);const third=await page();await third.locator('#update-token').waitFor();assert.equal(await third.evaluate(()=>token),'');await third.close();
 await second.locator('#remember-device').check();await second.waitForFunction(({key,value})=>localStorage.getItem(key)===value,{key:remembered,value:current});
 // Forget removes current tab + remembered grant but preserves drafts/receipts.
 await second.locator('#settings-close').click();if(mobile)await second.locator('#sidebar-toggle').click();await second.locator('button.thread').first().click();await second.waitForFunction(()=>!busy&&statusReady.has(selected));
 await second.locator('#prompt').fill('Preserve unsent draft');await second.evaluate(()=>{const pending={request_id:'fixture-request',state:'unknown',text:'Previously sent fixture',startedAt:Date.now()};save('submission',selected,pending);});
 await settings(second);await second.locator('#forget-device').click();await second.locator('#update-token').waitFor();
 assert.equal(await second.evaluate(()=>token),'');assert.equal(await second.evaluate(key=>localStorage.getItem(key),remembered),null);assert.equal(await second.evaluate(()=>sessionStorage.getItem('harken.token')),null);
 assert.equal(await second.evaluate(id=>saved('draft',id),thread),'Preserve unsent draft');assert.equal(await second.evaluate(id=>saved('submission',id).request_id,thread),'fixture-request');
 assert.equal(await second.locator('#update-token').textContent(),'Pair this device');
 // An older pending Remember in another tab must not recreate a forgotten grant.
 const race=await page(base+'/#token='+current);await race.waitForFunction(()=>connectionReady&&!busy);await settings(race);
 hold=true;release=null;await race.locator('#remember-device').check();await race.waitForFunction(()=>document.getElementById('remember-device').disabled);
 while(!release)await new Promise(resolve=>setTimeout(resolve,5));
 await settings(second);await second.locator('#forget-device').click();await second.locator('#update-token').waitFor();
 release();await race.waitForFunction(()=>!document.getElementById('remember-device').disabled);
 assert.equal(await race.evaluate(key=>localStorage.getItem(key),remembered),null,'Forget invalidates pending saves across tabs');
 assert.match(await race.locator('#remember-device-status').textContent(),/changed in another tab/);
 assert.deepEqual(posts,[]);assert(requests.every(req=>!req.url.includes('token=')&&!req.url.includes('fixture_token')),'Secrets stay out of request URLs');assert.deepEqual(errors,[]);
 await context.close();console.log('PASS: explicit remembered sign-in, fresh tab/browser restart, origin isolation, rejected/rotated token, opt-out, Forget, drafts/receipts and no replay ('+(mobile?'mobile':'browser')+')');
}
async function pairingRaces(browser,base){
 const context=await browser.newContext(),old='old_quota_fixture',replacement='new_quota_fixture';let current=old,heldAuth=null,release;
 await context.route('**/api/**',async route=>{const req=route.request(),p=new URL(req.url()).pathname;assert.equal(req.method(),'GET');const accepted=req.headers().authorization==='Bearer '+current;if(heldAuth===req.headers().authorization&&p==='/api/health'){heldAuth=null;await new Promise(resolve=>release=resolve);}if(!accepted)return route.fulfill({status:401,json:{error:'Authentication required'}});return route.fulfill({json:p==='/api/health'?{status:'ok',server_version:'0.5.0',protocol_version:1}:p==='/api/threads'?{threads:[]}:p==='/api/dictation/providers'?{providers:[]}:{messages:[]}}).catch(()=>{});});
 const first=await context.newPage();await first.goto(base+'/#token='+old);await first.waitForFunction(()=>connectionReady&&!busy);await first.evaluate(({remembered,old})=>localStorage.setItem(remembered,old),{remembered,old});
 await first.locator('#settings-trigger').click();await first.locator('#settings-tab-connection').click();heldAuth='Bearer '+old;await first.locator('#remember-device').check();while(!release)await new Promise(resolve=>setTimeout(resolve,5));
 const paired=await context.newPage();await paired.addInitScript(()=>{const set=Storage.prototype.setItem;Storage.prototype.setItem=function(key,value){if(key==='harken.authStorageRevision')throw Error('Quota exceeded');return set.call(this,key,value);};});
 current=replacement;await paired.goto(base+'/#token='+replacement);await paired.waitForFunction(()=>connectionReady&&!busy);assert.equal(await paired.evaluate(key=>localStorage.getItem(key),remembered),null,'Verified pairing removes old grant even when revision writes fail');
 release();await first.waitForFunction(()=>!document.getElementById('remember-device').disabled);assert.equal(await first.evaluate(key=>localStorage.getItem(key),remembered),null,'A pre-verified old save cannot resurrect removed grant');
 // A verified link whose health reply arrives late must preserve a newer tab decision.
 await first.evaluate(({remembered,replacement})=>{localStorage.setItem(remembered,replacement);invalidateAuthStorage();},{remembered,replacement});
 const late=await context.newPage();heldAuth='Bearer third_fixture';release=null;current='third_fixture';await late.goto(base+'/#token='+current);while(!release)await new Promise(resolve=>setTimeout(resolve,5));
 await first.evaluate(key=>{invalidateAuthStorage();localStorage.setItem(key,'concurrent_fixture');},remembered);release();await late.waitForFunction(()=>connectionReady&&!busy);assert.equal(await late.evaluate(key=>localStorage.getItem(key),remembered),'concurrent_fixture','Late link verification cannot erase concurrent remembered grant');
 await context.close();console.log('PASS: verified pairing quota fallback, stale-save rejection and concurrent-grant preservation');
}
async function blockedStorage(browser,base){
 const context=await browser.newContext(),page=await context.newPage();let requests=0;
 await page.addInitScript(()=>{const get=Storage.prototype.getItem,set=Storage.prototype.setItem;Storage.prototype.getItem=function(key){if(key==='harken.rememberedToken')throw new Error('Storage blocked');return get.call(this,key);};Storage.prototype.setItem=function(key,value){if(key==='harken.rememberedToken')throw new Error('Storage blocked');return set.call(this,key,value);};});
 await page.route('**/api/**',route=>{requests++;const p=new URL(route.request().url()).pathname;assert.equal(route.request().method(),'GET');return route.fulfill({json:p==='/api/health'?{status:'ok',server_version:'0.5.0',protocol_version:1}:p==='/api/threads'?{threads:[]}:p==='/api/dictation/providers'?{providers:[]}:{messages:[]}});});
 await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>connectionReady&&!busy);await page.locator('#settings-trigger').click();await page.locator('#settings-tab-connection').click();
 // Blocked storage clears the box again, so check() can miss the brief checked state.
 await page.locator('#remember-device').click();await page.waitForFunction(()=>document.getElementById('remember-device-status').textContent.includes('Could not remember')&&!document.getElementById('remember-device').disabled);assert.equal(await page.locator('#remember-device').isChecked(),false);assert.match(await page.locator('#remember-device-status').textContent(),/Could not remember/);assert.equal(await page.evaluate(()=>token),'fixture');assert(requests>0);
 await context.close();console.log('PASS: blocked persistent storage renders normally and never falsely claims remembered sign-in');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-remember-'));let browser;try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false);await scenario(browser,base,true);await pairingRaces(browser,base);await blockedStorage(browser,base);}finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
