'use strict';
// Synthetic UI preferences and clipboard adapters; no real clipboard, CLI or settings.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui');
async function scenario(browser,base,{saved=null,blockedStorage=false,native=false,width=1280}={}){
 const context=await browser.newContext({viewport:{width,height:900}}),page=await context.newPage(),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(({saved,blockedStorage})=>{
  if(saved!==null&&!localStorage.getItem('fixture.copySeeded')){localStorage.setItem('harken.copySelection',saved);localStorage.setItem('fixture.copySeeded','true');}
  if(blockedStorage){const get=Storage.prototype.getItem,set=Storage.prototype.setItem;Storage.prototype.getItem=function(k){if(k==='harken.copySelection')throw Error('Blocked');return get.call(this,k);};Storage.prototype.setItem=function(k,v){if(k==='harken.copySelection')throw Error('Blocked');return set.call(this,k,v);};}
  window.fixtureCopies=[];window.fixtureCopyMode='success';
  document.execCommand=command=>{if(command!=='copy')return false;if(window.fixtureCopyMode!=='success')return false;window.fixtureCopies.push(document.activeElement.value);return true;};
  Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{if(window.fixtureCopyMode==='blocked')throw Error('Clipboard denied');window.fixtureCopies.push(text);}}});
 },{saved,blockedStorage});
 const read=endpoint=>new URL(endpoint,base).pathname==='/api/health'?{server_version:'0.4.0',protocol_version:1}:new URL(endpoint,base).pathname==='/api/threads'?{threads:[]}:{};
 if(native){await page.exposeFunction('fixtureInvoke',async(c,a)=>{if(c==='app_info')return{version:'0.4.0',protocol_version:1};if(c==='get_json')return read(a.path);throw Error('Unused native operation');});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(c,a)=>window.fixtureInvoke(c,a)}});}
 await page.route('**/api/**',r=>r.request().method()==='GET'?r.fulfill({json:read(r.request().url())}):r.abort());
 async function selectedText(outside=false){return page.evaluate(outside=>{const node=document.createElement('p');node.textContent='Synthetic selected conversation';(outside?document.body:document.getElementById('messages')).append(node);const range=document.createRange();range.selectNodeContents(node);getSelection().removeAllRanges();getSelection().addRange(range);document.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));return node.textContent;},outside);}
 try{
  await page.goto(base+'/');await page.waitForFunction(()=>typeof copySelectedConversation==='function');
  const checkbox=page.locator('#copy-selection'),expected=saved===null||saved==='true';assert.equal(await checkbox.isChecked(),expected,'Absent preference defaults on; explicit saved value remains authoritative');
  if(!blockedStorage)assert.equal(await page.evaluate(()=>localStorage.getItem('harken.copySelection')),saved,'Loading defaults never writes/migrates preferences');
  const text=await selectedText();assert.equal(await page.evaluate(()=>fixtureCopies.length),expected?1:0);
  if(expected)assert.equal(await page.evaluate(()=>fixtureCopies[0]),text);
  await page.evaluate(()=>{copyCheckbox.checked=false;copyCheckbox.onchange();});
  await selectedText();const count=await page.evaluate(()=>fixtureCopies.length);assert.equal(count,expected?1:0,'Opt-out prevents copying');
  await page.reload();await page.waitForFunction(()=>typeof copySelectedConversation==='function');assert.equal(await checkbox.isChecked(),blockedStorage,'Saved opt-out survives reload; blocked storage falls back to default only');
  await page.evaluate(()=>{copyCheckbox.checked=true;copyCheckbox.onchange();});
  await selectedText(true);assert.equal(await page.evaluate(()=>fixtureCopies.length),0,'Selecting outside the conversation never copies');
  await page.evaluate(()=>fixtureCopyMode='blocked');await selectedText();await page.waitForFunction(()=>document.getElementById('copy-status').textContent.includes('Copy blocked'));assert.match(await page.locator('#copy-status').textContent(),/Ctrl\/Cmd\+C/);
  assert.equal(await page.evaluate(()=>getSelection().toString()),'Synthetic selected conversation','Clipboard denial does not erase selection');
  assert.deepEqual(errors,[]);console.log('PASS: copy-on-select default, saved preference/opt-out, storage denial, conversation boundary and clipboard failure ('+(native?'mock-native':width+'px')+', saved='+saved+')');
 }finally{await context.close();}
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-copy-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{saved:'false'},{saved:'true'},{blockedStorage:true},{width:390},{native:true}])await scenario(browser,base,options);}finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
