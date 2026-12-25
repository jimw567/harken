'use strict';
// Reload focus only; synthetic API, no live coding-session input.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),thread='a'.repeat(64);
async function scenario(browser,base,{width=1280,mobile=false,interaction=false,selected=true,fail=false}={}){
 const context=await browser.newContext({viewport:{width,height:850},hasTouch:mobile,isMobile:mobile}),page=await context.newPage(),errors=[],writes=[];
 let held=null,first=true;
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(({thread,selected})=>{if(selected)localStorage.setItem('harken.selectedThread',thread);sessionStorage.setItem('harken.draft.'+location.host+'.'+thread,JSON.stringify('Restored draft'));},{thread,selected});
 await page.route('**/api/**',async route=>{
  if(route.request().method()!=='GET'){writes.push(route.request().url());return route.abort();}
  const p=new URL(route.request().url()).pathname;
  if(p==='/api/health')return route.fulfill({json:{server_version:'0.4.0',protocol_version:1}});
  if(p==='/api/threads'){
   if(first){first=false;await new Promise(resolve=>held=resolve);}
   if(fail)return route.fulfill({status:503,json:{error:'Synthetic unavailable'}});
   return route.fulfill({json:{threads:[{id:thread,title:'Focus fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]}});
  }
  return route.fulfill({json:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[]}:{messages:[]}});
 });
 await page.goto(base+'/#token=fixture');
 while(!held)await new Promise(resolve=>setTimeout(resolve,5));
 if(interaction){await page.locator('#search').focus();await page.locator('#search').fill('Focus');}
 held();await page.waitForFunction(()=>!busy);
 if(selected&&!interaction&&!mobile&&!fail){
  await page.waitForFunction(()=>document.activeElement===document.getElementById('prompt'));
  assert.equal(await page.locator('#prompt').inputValue(),'Restored draft');
  await page.keyboard.type(' after reload');assert.equal(await page.locator('#prompt').inputValue(),'Restored draft after reload');
 }else assert.notEqual(await page.evaluate(()=>document.activeElement?.id),'prompt','No unwanted auto focus');
 if(interaction)assert.equal(await page.locator('#search').evaluate(n=>n===document.activeElement),true);
 // Periodic/manual refresh never recaptures focus after user navigation.
 await page.locator('#settings-trigger').click();await page.evaluate(()=>refresh());
 assert.equal(await page.evaluate(()=>document.getElementById('settings-dialog').contains(document.activeElement)),true);
 await page.locator('#settings-close').click();
 // The dialog's asynchronous close handler restores focus and updates aria-expanded.
 // Check refresh only after that independent focus change has settled.
 await page.waitForFunction(()=>document.getElementById('settings-trigger').getAttribute('aria-expanded')==='false');
 const target=mobile?'#settings-trigger':'#search';await page.locator(target).focus();
 assert.equal(await page.locator(target).evaluate(n=>n===document.activeElement),true,'Focus established before refresh');
 await page.evaluate(()=>refresh());
 assert.equal(await page.locator(target).evaluate(n=>n===document.activeElement),true);
 assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);await context.close();
 console.log('PASS: reload composer focus '+JSON.stringify({width,mobile,interaction,selected,fail}));
}
(async()=>{const server=http.createServer((req,res)=>{const file=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-focus-'));const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});try{const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{interaction:true},{width:390,mobile:true},{selected:false},{fail:true}])await scenario(browser,base,options);}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
