'use strict';
// Synthetic bundle revisions. No real backend, native session or PR operation.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),revision='a'.repeat(64),replacement='b'.repeat(64),id='c'.repeat(64);
async function scenario(browser,base,width){
 const context=await browser.newContext({viewport:{width,height:900}}),page=await context.newPage(),writes=[];let current=revision,mode='matching';
 await page.route('**/api/**',async route=>{
  const req=route.request(),p=new URL(req.url()).pathname,headers={'X-Harken-UI-Bundle':current};
  if(req.method()!=='GET'){writes.push({path:p,bundle:req.headers()['x-harken-ui-bundle']});return route.fulfill({status:current===revision?200:409,headers,json:current===revision?{}:{error:'Harken UI/backend bundle changed. Reload the page.'}});}
  const data=p==='/api/health'?{server_version:'0.4.0',protocol_version:1,ui_bundle_revision:mode==='health-mismatch'?replacement:current}:p==='/api/threads'?{threads:[{id,title:'Fixture',project:'/fixture',cli:'claude',status:'idle'}]}:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[]}:{messages:[]};
  return route.fulfill({headers,json:data});
 });
 try{
  await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
  assert.equal(await page.evaluate(()=>compatibilityError),'');
  const before=writes.length;await page.evaluate(()=>mutationFetch('/api/synthetic-check',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}));
  assert.equal(writes.length,before+1);assert.equal(writes.at(-1).bundle,revision,'Every browser mutation carries its loaded bundle pin');
  current=replacement;
  const error=await page.evaluate(async()=>{try{await api('/api/health');return'';}catch(e){return e.message;}});
  assert.match(error,/bundle mismatch/);assert.match(await page.locator('#about-compatibility').textContent(),/Reload/);
  const frozen=writes.length;const refused=await page.evaluate(async()=>{try{await mutationFetch('/api/synthetic-check',{method:'POST'});return'';}catch(e){return e.message;}});assert.match(refused,/bundle mismatch/);assert.equal(writes.length,frozen,'Detected revision mismatch sends no further mutation');
  current=revision;mode='health-mismatch';await page.reload();await page.waitForFunction(()=>compatibilityError.includes('bundle mismatch'));assert.equal(await page.evaluate(()=>connectionReady),false,'Initial health mismatch cannot establish writable connection');
  assert.equal(writes.length,frozen,'Mismatch/reload never replays requests');
  console.log('PASS: paired UI bundle header, startup/restart mismatch, explicit reload and no stale mutation replay ('+width+'px)');
 }finally{await context.close();}
}
(async()=>{const server=http.createServer((req,res)=>{const f=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(f))return res.writeHead(404).end();let body=fs.readFileSync(path.join(root,f));if(f==='index.html')body=Buffer.from(body.toString().replace('<head>','<head><meta name="harken-ui-bundle" content="'+revision+'">'));res.setHeader('Content-Type',f.endsWith('.js')?'application/javascript':f.endsWith('.css')?'text/css':'text/html');res.end(body);});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-bundle-ui-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});for(const width of [390,1280])await scenario(browser,'http://127.0.0.1:'+server.address().port,width);}finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
