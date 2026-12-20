'use strict';
// Synthetic touch/desktop viewports only; no live sessions or mutation calls.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui');
(async()=>{
 const server=http.createServer((req,res)=>{const file=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-orientation-'));
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});
 const base='http://127.0.0.1:'+server.address().port;
 async function prepare(page){
  page.on('pageerror',error=>{throw error;});
  await page.route('**/api/**',route=>{assert.equal(route.request().method(),'GET');const p=new URL(route.request().url()).pathname;return route.fulfill({json:p==='/api/health'?{server_version:'0.4.0',protocol_version:1}:p==='/api/threads'?{threads:[{id:'a'.repeat(64),number:1,title:'Orientation fixture',project:'/work/example',cli:'claude',status:'idle',server:'fixture'}]}:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[]}:{messages:[]}});});
  await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>threads.length===1&&!busy);
 }
 try{
  for(const initial of [{width:390,height:844},{width:844,height:390},{width:932,height:430}]){
   const context=await browser.newContext({viewport:initial,isMobile:true,hasTouch:true});const page=await context.newPage();await prepare(page);
   const sidebar=page.locator('body > aside'),toggle=page.locator('#sidebar-toggle');
   async function closed(){assert.equal(await sidebar.isVisible(),false);assert.equal(await toggle.isVisible(),true);assert.equal(await toggle.getAttribute('aria-expanded'),'false');assert.equal(await sidebar.evaluate(node=>node.inert),true);assert.equal(await page.locator('main').evaluate(node=>node.inert),false);assert.equal(await page.locator('#sidebar-resize').isVisible(),false);}
   await closed();
   for(const viewport of [{width:390,height:844},{width:844,height:390},{width:932,height:430},{width:390,height:844}]){
    await page.setViewportSize(viewport);await page.evaluate(()=>window.dispatchEvent(new Event('orientationchange')));await closed();
    await toggle.tap();assert.equal(await sidebar.isVisible(),true);assert.equal(await page.locator('main').evaluate(node=>node.inert),true);
    await page.locator('button.thread').tap();await closed();
   }
   await toggle.tap();await page.setViewportSize({width:844,height:390});await page.evaluate(()=>window.dispatchEvent(new Event('orientationchange')));await closed();
   await page.reload();await page.waitForFunction(()=>threads.length===1&&!busy);await closed();
   await context.close();
  }
  const context=await browser.newContext({viewport:{width:844,height:390}});const page=await context.newPage();await prepare(page);
  assert.equal(await page.locator('body > aside').isVisible(),true,'Fine-pointer desktop sidebar stays visible');assert.equal(await page.locator('#sidebar-toggle').isVisible(),false);await context.close();
  console.log('PASS: phone drawer stays closed in portrait/landscape and direct landscape load; explicit Threads opens, selection/rotation/reload closes; desktop sidebar unchanged');
 }finally{await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
