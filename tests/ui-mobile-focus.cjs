'use strict';
// Focus assertions use synthetic sessions only, never a live server or keyboard.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui');
const fixtures=['Alpha','Beta'].map((title,index)=>({id:(index?'b':'a').repeat(64),number:index+1,title,project:'/fixture',cli:'claude',status:'idle',server:'fixture'}));
async function scenario(browser,base,{width,height=850,mobile=false,native=false}){
 const context=await browser.newContext({viewport:{width,height},isMobile:mobile,hasTouch:mobile}),page=await context.newPage(),errors=[],writes=[];
 const automatic=width>650&&!mobile;
 page.on('pageerror',error=>errors.push(error.message));
 function data(url){const p=new URL(url,base).pathname;if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};if(p==='/api/threads')return{threads:fixtures,order_revision:'1'.repeat(32)};if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[]};return{messages:[{id:'answer',role:'assistant',text:'Synthetic result to read.'}]};}
 await page.route('**/api/**',route=>{if(route.request().method()!=='GET'){writes.push(route.request().url());return route.abort();}return route.fulfill({json:data(route.request().url())});});
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return data(args.path);writes.push(command);throw Error('Unexpected command');});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.addInitScript(()=>{window.promptFocusCount=0;document.addEventListener('focusin',event=>{if(event.target.id==='prompt')window.promptFocusCount++;});});
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length===2&&!busy);
 const prompt=page.locator('#prompt');
 async function select(index){
  if(await page.locator('#sidebar-toggle').isVisible())await page.locator('#sidebar-toggle').click();
  await page.locator('button.thread').nth(index).click();
  await page.waitForFunction(id=>selected===id&&!busy,fixtures[index].id);
  assert.equal(await prompt.evaluate(node=>node===document.activeElement),automatic,'Thread selection only focuses desktop');
 }
 await select(0);await prompt.fill('Keep alpha draft');await select(1);await prompt.fill('Keep beta draft');await select(0);
 assert.equal(await prompt.inputValue(),'Keep alpha draft');
 async function reset(){await page.evaluate(()=>window.promptFocusCount=0);}
 async function settled(){await page.waitForTimeout(80);if(!automatic)assert.equal(await page.evaluate(()=>window.promptFocusCount),0,'No transient automatic composer focus');}
 async function focused(){assert.equal(await prompt.evaluate(node=>node===document.activeElement),automatic);await settled();}
 await reset();await select(1);await settled();
 // Direct keyboard switching must also dismiss an already-open draft keyboard.
 await prompt.focus();await reset();await page.keyboard.press('Alt+1');await page.waitForFunction(()=>!busy);await focused();
 // Native dialog opener restoration must not briefly refocus the phone input.
 for(const dismiss of ['Escape','button']){
  await prompt.focus();await reset();await page.keyboard.press('Control+,');
  if(dismiss==='Escape')await page.keyboard.press('Escape');else await page.locator('#settings-close').click();
  await page.waitForFunction(()=>!document.getElementById('settings-dialog').open);await focused();
 }
 // Choosing and canceling a search switcher cannot restore the input on phones.
 for(const commit of [true,false]){
  await prompt.focus();await reset();await page.keyboard.press('Control+Shift+k');
  if(commit){await page.locator('#thread-switcher-search').fill('2');await page.keyboard.press('Enter');}else await page.keyboard.press('Escape');
  await page.waitForFunction(()=>!document.getElementById('thread-switcher').open&&!busy);await focused();
 }
 for(const commit of [true,false]){
  await prompt.focus();await reset();await page.keyboard.down('Alt');await page.keyboard.press('q');
  if(!commit)await page.keyboard.press('Escape');await page.keyboard.up('Alt');
  await page.waitForFunction(()=>!document.getElementById('recent-threads').open&&!busy);await focused();
 }
 await prompt.focus();await reset();await page.keyboard.press('Control+Shift+f');await page.locator('#conversation-search-close').click();
 await page.waitForFunction(()=>!document.getElementById('conversation-search').open);await focused();
 if(!automatic){await page.locator('#settings-trigger').focus();await reset();await page.evaluate(()=>refresh());await settled();}
 // User-requested editing still works; no readonly/inputmode hacks or draft loss.
 await prompt.click();assert.equal(await prompt.evaluate(node=>node===document.activeElement),true);
 assert.equal(await prompt.inputValue(),await page.evaluate(()=>selected==='a'.repeat(64)?'Keep alpha draft':'Keep beta draft'));
 assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);await context.close();
 console.log('PASS: composer tap-to-type / desktop autofocus '+JSON.stringify({width,height,mobile,native}));
}
(async()=>{
 const server=http.createServer((req,res)=>{const file=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-mobile-focus-'));
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try{const base='http://127.0.0.1:'+server.address().port;for(const options of [{width:390,mobile:true},{width:844,height:390,mobile:true},{width:1280,mobile:true},{width:390},{width:1280},{width:1280,native:true}])await scenario(browser,base,options);}
 finally{await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
