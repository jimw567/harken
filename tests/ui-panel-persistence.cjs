'use strict';
// Real browser profile restart, synthetic GET responses. No tokens/data persist
// beyond this scratch-only profile, deleted after testing.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),thread='a'.repeat(64),key='harken.projectPrsWidth';
(async()=>{
 const server=http.createServer((req,res)=>{const file=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-panel-profile-'));let context;
 const base='http://127.0.0.1:'+server.address().port;
 async function launch(options={}){
  context=await chromium.launchPersistentContext(path.join(home,'profile'),{headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],viewport:{width:1600,height:900},env:{...process.env,HOME:home}});
  const page=await context.newPage();await context.route('**/api/**',route=>{
   assert.equal(route.request().method(),'GET');const p=new URL(route.request().url()).pathname;
   const data=p==='/api/health'?{server_version:'0.4.0',protocol_version:1}:p==='/api/threads'?{project_prs_enabled:true,threads:[{id:thread,title:'Persistence fixture',project:'/fixture',cli:'claude',status:'idle'}]}:p==='/api/submission'?{submission:null}:p==='/api/project-prs'?{repository:'forge.example/team/project',items:[],updated_at:null,status:'unmapped',stale:true}:p==='/api/dictation/providers'?{providers:[]}:{messages:[]};return route.fulfill({json:data});
  });
  if(options.blocked)await page.addInitScript(()=>{Storage.prototype.getItem=()=>{throw Error('Blocked storage');};Storage.prototype.setItem=()=>{throw Error('Blocked storage');};Storage.prototype.removeItem=()=>{throw Error('Blocked storage');};});
  const errors=[];page.on('pageerror',error=>errors.push(error.message));await page.goto(base+'/#token=fixture');await page.locator('button.thread').first().click();await page.waitForFunction(()=>!busy);assert.equal(await page.locator('#project-prs-panel').isVisible(),Boolean(options.open),'Verified desktop connection restores only the saved open preference');if(!options.open)await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);await page.locator('#project-prs-panel').evaluate(node=>Promise.all(node.getAnimations().map(a=>a.finished)));return{page,errors};
 }
 try{
  let {page,errors}=await launch();await page.locator('#prompt').fill('Unsent profile-only draft');await page.locator('#project-prs-resize').focus();await page.keyboard.press('ArrowLeft');await page.keyboard.press('ArrowLeft');
  const width=await page.locator('#project-prs-panel').evaluate(node=>Math.round(node.getBoundingClientRect().width));assert.equal(width,710);assert.equal(await page.evaluate(key=>localStorage.getItem(key),key),'710');assert.deepEqual(errors,[]);await context.close();context=null;
  ({page,errors}=await launch({open:true}));assert.equal(await page.locator('#project-prs-panel').evaluate(node=>Math.round(node.getBoundingClientRect().width)),710,'Width survives browser close/reopen');assert.equal(await page.locator('#prompt').inputValue(),'','The open preference does not persist composer drafts');
  // Chromium can deliver the resize event after setViewportSize resolves.
  await page.setViewportSize({width:1000,height:900});
  await page.waitForFunction(()=>document.getElementById('project-prs-panel').getBoundingClientRect().width<710);
  assert.equal(await page.evaluate(key=>localStorage.getItem(key),key),'710','Viewport clamp does not rewrite preference');
  await page.setViewportSize({width:1600,height:900});
  await page.waitForFunction(()=>Math.round(document.getElementById('project-prs-panel').getBoundingClientRect().width)===710);
  assert.equal(Math.round((await page.locator('#project-prs-panel').boundingBox()).width),710);
  await page.locator('#project-prs-reset-width').click();assert.equal(await page.evaluate(key=>localStorage.getItem(key),key),null);assert.equal(await page.locator('#project-prs-resize').getAttribute('aria-valuenow'),'670');await context.close();context=null;
  ({page,errors}=await launch({open:true}));assert.equal(await page.locator('#project-prs-resize').getAttribute('aria-valuenow'),'670','Reset persists equal split across browser restart');await page.setViewportSize({width:1800,height:900});await page.waitForFunction(()=>document.getElementById('project-prs-resize').getAttribute('aria-valuenow')==='770');await page.setViewportSize({width:1600,height:900});
  await page.evaluate(key=>localStorage.setItem(key,'not-a-number'),key);await page.reload();await page.waitForFunction(()=>!busy&&projectPrsIsOpen());assert.equal(await page.locator('#project-prs-resize').getAttribute('aria-valuenow'),'670');assert.deepEqual(errors,[]);await page.locator('#project-prs-close').click();assert.equal(await page.evaluate(()=>localStorage.getItem('harken.projectPrsOpen')),'false','Explicit Close clears open preference');await page.reload();await page.waitForFunction(()=>!busy&&threads.length>0);assert.equal(await page.locator('#project-prs-panel').isVisible(),false,'Reload stays closed after explicit Close');await context.close();context=null;
  ({page,errors}=await launch({blocked:true}));assert.equal(await page.locator('#project-prs-resize').getAttribute('aria-valuenow'),'670');await page.locator('#project-prs-resize').focus();await page.keyboard.press('ArrowLeft');assert.equal(await page.locator('#project-prs-resize').getAttribute('aria-valuenow'),'690');await page.locator('#project-prs-reset-width').click();assert.equal(await page.locator('#project-prs-resize').getAttribute('aria-valuenow'),'670');assert.deepEqual(errors,[]);console.log('PASS: panel width/open preference survive real restart; fresh connection, explicit Close/reload, draft isolation, viewport clamp and corrupt/blocked storage');
 }finally{if(context)await context.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}
})().catch(error=>{console.error(error);process.exitCode=1;});
