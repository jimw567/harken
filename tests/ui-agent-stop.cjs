'use strict';
// Synthetic API/native fixtures only. Never sends Escape to a real agent.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64);
async function scenario(browser,base,native,mobile){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}});
 const errors=[],calls=[];let status='working',disconnected=false,fail=false,delay=false,release=null;
 page.on('pageerror',error=>errors.push(error.message));
 function read(url){const p=new URL(url,base).pathname;
  if(p==='/api/health')return{status:'ok',server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads'&&disconnected)throw Error('Synthetic disconnect');
  if(p==='/api/threads')return{threads:[{id,title:'Stop agent fixture',cli:'claude',project:'/fixture',server:'fixture',status}]};
  assert.notEqual(p,'/api/queue');
  if(p==='/api/submission')return{submission:null};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/models')return{options:[]};
  return{messages:[]};
 }
 async function interrupt(payload){
  assert.deepEqual(Object.keys(payload).sort(),['request_id','thread']);assert.equal(payload.thread,id);
  calls.push({action:'interrupt',payload});
  if(delay)await new Promise(resolve=>release=resolve);
  if(fail)throw Error('Synthetic lost response');
  return{interrupt:{thread:id,request_id:payload.request_id,state:'requested',detail:'Interrupt requested (one Escape). Work already done is not undone; CLI-managed pending input is not canceled.'}};
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');
  if(command==='app_info')return{version:'0.4.0',protocol_version:1};
  if(command==='connect')return{};
  if(command==='get_json')return read(args.path);
  assert.equal(command,'interrupt_agent');assert.deepEqual(Object.keys(args).sort(),['requestId','thread']);
  return interrupt({thread:args.thread,request_id:args.requestId});
 });await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});}
 await page.route('**/api/**',async route=>{
  const request=route.request(),p=new URL(request.url()).pathname;
  if(request.method()==='GET'){try{return await route.fulfill({json:read(request.url())});}catch{return route.fulfill({status:503,json:{error:'Synthetic disconnect'}});}}
  if(p==='/api/interrupt'){try{return await route.fulfill({json:await interrupt(request.postDataJSON())});}catch{return route.abort('connectionfailed');}}
  assert.fail('Unexpected mutation '+p);
 });
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 if(mobile)await page.locator('#sidebar-toggle').click();
 await page.locator('button.thread').filter({hasText:'Stop agent fixture'}).click();
 await page.waitForFunction(()=>statusReady.has(selected));
 const main=page.locator('#send-button'),input=page.locator('#prompt');
 assert.equal(await main.getAttribute('aria-label'),'Stop agent');assert.equal(await main.isEnabled(),true);
 assert.equal(await main.locator('svg rect').count(),1);
 await input.press('Enter');await input.press('Escape');assert.equal(calls.length,0,'Keyboard Escape/Enter must not become remote Stop');
 // With text, Send stays available and Stop lives in Session settings on every viewport.
 await input.fill('Draft must survive interrupt');assert.equal(await main.getAttribute('aria-label'),'Send');
 assert.equal(await page.locator('#mobile-tools-trigger').isVisible(),mobile);
 assert.equal(await page.locator('#mobile-tools-dialog').isVisible(),false);
 assert.equal(await page.locator('#settings-trigger').isVisible(),true);
 assert.equal(await main.isEnabled(),true,'Draft must remain directly sendable while agent works');
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Settings must not create horizontal page overflow');
 await page.evaluate(section=>openSettings(section), 'session');
 assert.equal(await page.locator('#settings-dialog #stop-agent').isVisible(),true);
 await page.locator('#stop-agent').click();
 await page.waitForFunction(()=>!interruptBusy&&document.getElementById('messages').textContent.includes('Interrupt requested'));
 assert.equal(await page.locator('#settings-dialog').isVisible(),false,'Explicit Stop must dismiss Settings');
 assert.equal(calls.length,1);assert.equal(await input.inputValue(),'Draft must survive interrupt');
 assert.equal(await page.locator('#messages').textContent().then(text=>text.includes('Interrupt requested')),true);
 assert.equal(await page.locator('#messages').textContent().then(text=>text.includes('Agent stopped')),false);
 await page.evaluate(section=>openSettings(section), 'session');assert.equal(await page.locator('#stop-agent').isDisabled(),true);
 await page.locator('#settings-close').click();
 await input.fill('');assert.equal(await main.getAttribute('aria-label'),'Stop agent');assert.equal(await main.isDisabled(),true);
 // Polling observes ready state; ordinary Send returns, no repeated key attempt.
 status='idle';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert.notEqual(await main.getAttribute('aria-label'),'Stop agent');assert.equal(calls.length,1);
 await page.evaluate(section=>openSettings(section), 'session');
 assert.equal(await page.locator('#stop-agent').isVisible(),false,'Idle sessions must not expose Stop');
 await page.locator('#settings-close').click();
 // Successful listings support Stop without capability flags. Disconnect clears
 // readiness and blocks both composer and Session Stop without another request.
 status='working';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert.equal(await main.getAttribute('aria-label'),'Stop agent');
 disconnected=true;await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert.equal(await page.evaluate(()=>connectionReady),false);assert.equal(await main.isDisabled(),true);
 await page.evaluate(()=>stopAgent());assert.equal(calls.length,1,'Disconnected Stop never invokes transport');
 await page.evaluate(section=>openSettings(section),'session');assert.equal(await page.locator('#stop-agent').isVisible(),false);await page.locator('#settings-close').click();
 disconnected=false;await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert.equal(await page.evaluate(()=>connectionReady&&statusReady.has(selected)),true);
 assert.equal(await main.getAttribute('aria-label'),'Stop agent');
 // Expire only the synthetic UI cooldown; no network replay or key is involved.
 await page.evaluate(()=>{const record=interrupts.get(scope()+':'+selected);record.startedAt-=6000;save('interrupt',selected,record);composer();});
 delay=true;fail=true;await main.click();
 await page.waitForFunction(()=>interruptBusy);assert.equal(await main.isDisabled(),true);
 assert.equal(calls.length,2);while(!release)await new Promise(resolve=>setTimeout(resolve,10));release();
 await page.waitForFunction(()=>!interruptBusy);
 await page.waitForTimeout(3300);assert.equal(calls.length,2,'Lost interrupt response must not replay');
 assert.match(await page.locator('#messages').textContent(),/Interrupt delivery unknown/);
 assert.deepEqual(errors,[]);
 await page.close();console.log('PASS: contextual Stop/Send/Session settings, preserved draft, readiness/disconnect guards, no keyboard Escape or network replay ('+(native?'native bridge':mobile?'mobile':'browser')+')');
}
(async()=>{
 const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-agent-stop-'));
 const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false,false);await scenario(browser,base,false,true);await scenario(browser,base,true,false);}
 finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;});
