'use strict';
// Local UI plus synthetic APIs only. Model commands never go to /api/send.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64);
async function scenario(browser,base,native=false,cli='claude'){
 const page=await browser.newPage({viewport:{width:1280,height:900}}),errors=[],writes=[];
 let status='idle',catalog=true,submission=null,hold=false,release=null;
 const extended='fixture/model[large]:v1'.padEnd(200,'x');
 const target=native?extended:'fixture-next';
 page.on('pageerror',e=>errors.push(e.message));
 async function read(endpoint){const u=new URL(endpoint,base),p=u.pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{threads:[{id,title:'Model fixture',project:'/fixture',server:'fixture',cli,status,codex_send:true,capabilities:{structured_messages:true,send_while_busy:true,change_model:true,commands:['/clear']}},{id:other,title:'Other',project:'/other',server:'fixture',cli:'claude',status:'idle'}]};
  if(p==='/api/submission')return{submission};if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/models'){if(hold){hold=false;await new Promise(r=>release=r);}return{options:catalog?[{model:'fixture-next',label:'Fixture next'},{model:extended,label:'Extended'}]:[]};}
  return{messages:[]};
 }
 function model(payload){writes.push(payload);assert.equal(payload.thread,id);assert.equal(payload.model,target);submission={thread:id,request_id:payload.request_id,state:'accepted'};return{submission};}
 if(native){await page.exposeFunction('fixtureInvoke',async(c,a)=>{if(c==='native_stt_status'||c==='native_voices')throw Error('Outside fixture');if(c==='app_info')return{version:'0.4.0',protocol_version:1};if(c==='connect')return{};if(c==='get_json')return read(a.path);if(c==='model_select')return model({thread:a.thread,request_id:a.requestId,model:a.model});throw Error('Unexpected native write '+c);});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(c,a)=>window.fixtureInvoke(c,a)}});}
 await page.route('**/api/**',async route=>{const req=route.request(),p=new URL(req.url()).pathname;if(req.method()==='GET')return route.fulfill({json:await read(req.url())});assert.equal(p,'/api/model','Never forward a model command as prompt');return route.fulfill({json:model(req.postDataJSON())});});
 try{await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 const input=page.locator('#prompt');
 // Enter starts an async submission but keyup does not wait for its catalog read.
 // Observe the real handler's promise before changing the next fixture response.
 await page.evaluate(()=>{
  const submit=submitPrompt;
  submitPrompt=(...args)=>window.fixtureSubmission=submit(...args);
 });
 async function pressEnter({pending=false}={}){
  await page.evaluate(()=>{window.fixtureSubmission=null;});
  await input.press('Enter');
  if(!pending)await page.evaluate(()=>window.fixtureSubmission);
 }
 for(const text of ['/model\n','/model fixture-next\n',' /model','/model  fixture-next'])assert.equal(await page.evaluate(text=>composerModelCommand(text),text),null,'Model command grammar is exact and single-line');
 await input.fill('/model');await pressEnter();
 await page.waitForFunction(()=>!document.getElementById('model-popup').hidden && modelCatalogs.has(selected));
 assert.equal(writes.length,0);assert.equal(await input.inputValue(),'/model','Picker opening preserves draft');await page.evaluate(()=>closePicker(false));
 for(const model of ['x/y','x[large]','x'.repeat(200),extended])assert.deepEqual(await page.evaluate(m=>composerModelCommand('/model '+m),model),{model});
 for(const model of [extended+'x','/abc','[abc]','a\\b'])assert.equal(await page.evaluate(m=>composerModelCommand('/model '+m),model),null);
 for(const text of ['/model unknown','/model missing/model[large]','/model '+extended+'x','/model fixture-next extra','/model fixture-next;command','/model fixture-next\n']){
  await input.fill(text);await pressEnter();assert.equal(writes.length,0,'Invalid/unsupported model remains unsent');
 }
 status='working';await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);
 await input.fill('/model fixture-next');await pressEnter();assert.equal(writes.length,0,'Busy model changes are rejected');
 status='idle';await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);
 catalog=false;await pressEnter();
 assert.equal(await page.evaluate(()=>modelCatalogs.get(selected)?.options.length),0,'Received the empty catalog');
 assert.equal(writes.length,0,'Missing current catalog refuses change');catalog=true;
 hold=true;await input.fill('/model fixture-next');await pressEnter({pending:true});
 for(let tries=0;!release&&tries<1000;tries++)await new Promise(r=>setTimeout(r,5));
 assert(release,'Model catalog read should begin');await page.evaluate(id=>selectThread(id),other);
 assert.equal(await page.evaluate(()=>selected),other);
 release();await page.evaluate(()=>window.fixtureSubmission);await page.waitForFunction(()=>!busy);
 assert.equal(writes.length,0,'Late catalog cannot target another selected thread');
 await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 await input.fill('/model '+target);await pressEnter();assert.equal(writes.length,1);await page.waitForFunction(()=>!switchingModel&&modelChanges.get(selected));assert.equal(writes[0].model,target);assert.equal(await input.inputValue(),'/model '+target,'Model change preserves composer text');await page.evaluate(()=>refresh());assert.equal(writes.length,1,'Polling does not replay model change');assert.deepEqual(errors,[]);console.log('PASS: /model picker, exact supported model, idle/catalog/session guards, dedicated route, no replay ('+(native?'mock-native':'browser')+', '+cli+')');
 }finally{await page.close();}
}
(async()=>{const server=http.createServer((req,res)=>{const file=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-model-commands-'));let browser;try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const cli of ['claude','codex']){await scenario(browser,base,false,cli);await scenario(browser,base,true,cli);}}finally{if(browser)await browser.close();await new Promise(r=>server.close(r));fs.rmSync(home,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exitCode=1;});
