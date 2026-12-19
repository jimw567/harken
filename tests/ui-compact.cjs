'use strict';
// Synthetic HTTP/native fixtures only; never forwards a command to a live CLI.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),thread='a'.repeat(64);
async function scenario(browser,base,native,mobile){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],posts=[];
 let status='idle',submission=null;
 page.on('pageerror',error=>errors.push(error.message));
 function read(url){
  const p=new URL(url,base).pathname;
  if(p==='/api/health')return{status:'ok',server_version:'0.3.0',protocol_version:1};
  if(p==='/api/threads')return{send_enabled:true,busy_send_enabled:true,threads:[{id:thread,title:'Compact fixture',project:'/fixture',server:'fixture',cli:'claude',status}]};
  if(p==='/api/submission')return{submission};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/models')return{options:[]};
  return{messages:[]};
 }
 function send(body){
  assert.equal(body.text,'/compact');
  assert.equal(body.thread,thread);
  assert.deepEqual(Object.keys(body).sort(),['request_id','text','thread']);
  posts.push(body);submission={request_id:body.request_id,thread,state:'unknown'};
  return{submission};
 }
 if(native){
  await page.exposeFunction('fixtureInvoke',async(command,args)=>{
   if(command==='app_info')return{version:'0.3.0',protocol_version:1};
   if(command==='connect')return{};
   if(command==='get_json')return read(args.path);
   assert.equal(command,'send_prompt');
   assert.deepEqual(Object.keys(args).sort(),['requestId','text','thread']);
   return send({request_id:args.requestId,text:args.text,thread:args.thread});
  });
  await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});
 }
 await page.route('**/api/**',route=>{
  if(route.request().method()==='GET')return route.fulfill({json:read(route.request().url())});
  assert.equal(new URL(route.request().url()).pathname,'/api/send');
  return route.fulfill({json:send(route.request().postDataJSON())});
 });
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 if(mobile)await page.locator('#sidebar-toggle').click();
 await page.locator('button.thread').first().click();
 await page.waitForFunction(()=>!busy&&!document.getElementById('prompt').disabled);
 assert.equal(await page.locator('#compact-confirmation, #clear-confirmation').count(),0);
 for(const invalid of ['/compact extra','/compact ',' /compact','/compact\n']){
  await page.locator('#prompt').fill(invalid);await page.locator('#send-button').click();
  assert.equal(posts.length,0);assert.equal(await page.locator('#prompt').inputValue(),invalid);
 }
 // Commands remain idle-only even though ordinary input can be sent while busy.
 status='working';await page.evaluate(()=>refresh());
 await page.locator('#prompt').fill('/compact');await page.locator('#send-button').click();
 assert.equal(posts.length,0);assert.match(await page.locator('.send-rejection-text').last().textContent(),/idle session/);
 status='idle';await page.evaluate(()=>refresh());
 await page.locator('#prompt').press('Enter');
 await page.waitForFunction(()=>submissions.get(selected)?.state==='unknown');
 assert.equal(posts.length,1,'One Enter sends directly');
 assert.equal(await page.locator('#prompt').inputValue(),'');
 await page.locator('#prompt').fill('/compact');await page.locator('#prompt').press('Enter');
 assert.equal(posts.length,1,'Uncertain send must not be replayed');
 await page.reload();
 if(native){
  await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();
  await page.locator('button.thread').first().click();
 }
 await page.waitForFunction(()=>!busy&&submissions.get(selected)?.state==='unknown');
 assert.equal(posts.length,1,'Reload does not retry');
 submission={...submission,state:'discarded'};await page.evaluate(()=>refresh());
 await page.waitForFunction(()=>!busy&&!document.getElementById('send-button').disabled);
 await page.locator('#prompt').fill('/compact');await page.locator('#send-button').click();
 await page.waitForFunction(()=>submissions.get(selected)?.state==='unknown');
 assert.equal(posts.length,2,'Send button also sends directly');
 assert.notEqual(posts[0].request_id,posts[1].request_id);
 assert.equal(await page.getByRole('button',{name:'Confirm /compact',exact:true}).count(),0);
 assert.deepEqual(errors,[]);
 await page.close();console.log('PASS: immediate /compact via Enter/Send, exact syntax, idle guard and no replay ('+(native?'native bridge':mobile?'mobile':'browser')+')');
}
(async()=>{
 const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-compact-'));
 const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false,false);await scenario(browser,base,false,true);await scenario(browser,base,true,false);}
 finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;});
