'use strict';
// Synthetic project browsing only: no real workspace, prompts, processes or writes.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64);
async function scenario(browser,base,{width=1280,native=false}={}){
 const context=await browser.newContext({viewport:{width,height:844}}),page=await context.newPage(),errors=[],writes=[],reads=[];
 page.on('pageerror',e=>errors.push(e.message));
 const directory=(p,entries,truncated=false)=>({kind:'directory',path:p,entries:entries.map(([name,kind])=>({name,kind,path:(p?p+'/':'')+name})),truncated});
 const file=(p,text)=>({kind:'file',path:p,language:'python',sha256:'c'.repeat(64),text,start_line:1,total_lines:text?text.split('\n').length-(text.endsWith('\n')?1:0):0,complete:true});
 let override=null,slowPath=null,release=null,blocked=false;
 const content='def unreferenced():\n    return "<img src=x onerror=alert(1)>"\n';
 const entries={'':directory('',[['src','directory'],['README.md','file'],['empty','directory']]),src:directory('src',[['unreferenced.py','file'],['other file.py','file'],['binary.dat','file']]),empty:directory('empty',[]),'src/unreferenced.py':file('src/unreferenced.py',content),'src/other file.py':file('src/other file.py','answer = 42\n'),'README.md':file('README.md','Project notes\n')};
 function read(endpoint){const url=new URL(endpoint,base),p=url.pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{threads:[{id,title:'Project browser fixture',project:'/workspace/demo',server:'fixture',cli:'claude',status:'idle'},{id:other,title:'Other project',project:'/workspace/other',server:'fixture',cli:'claude',status:'idle'}]};
  if(p==='/api/messages')return{messages:[{id:'message',role:'assistant',text:'A response with no file references.'}]};
  if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/project-files'){
   reads.push(endpoint);assert.equal(url.searchParams.get('thread'),id);assert.deepEqual([...url.searchParams.keys()].sort(),['path','thread']);
   const relative=url.searchParams.get('path');if(blocked||relative==='src/binary.dat')throw Error('Project entry unavailable');return override||entries[relative];
  }
  return{};
 }
 async function get(endpoint){if(new URL(endpoint,base).searchParams.get('path')===slowPath&&new URL(endpoint,base).pathname==='/api/project-files'){slowPath=null;await new Promise(resolve=>release=resolve);}return read(endpoint);}
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return get(args.path);writes.push(command);throw Error('No writes');});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.addInitScript(()=>{window.copiedCode=null;Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.copiedCode=text;}}});});
 await page.route('**/api/**',async route=>{if(route.request().method()!=='GET'){writes.push(route.request().url());return route.abort();}try{return await route.fulfill({json:await get(route.request().url())});}catch{return route.fulfill({status:404,json:{error:'Project entry unavailable'}});}});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length===2&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 const browse=page.getByRole('button',{name:'Browse project files',exact:true});
 assert.equal(await browse.getAttribute('title'),'Browse project files (read-only)');assert.equal(await browse.textContent(),'');
 const icon=browse.locator('svg');assert.equal(await icon.count(),1);assert.equal(await icon.getAttribute('aria-hidden'),'true');assert.equal(await icon.getAttribute('focusable'),'false');
 assert.equal(await icon.locator('circle').count(),1,'Folder icon includes a magnifying glass lens');assert.equal(await icon.locator('path').count(),2,'Folder outline and magnifier handle are present');
 const target=await browse.boundingBox(),drawing=await icon.boundingBox();assert.equal(target.width,40);assert.equal(target.height,40);assert.equal(drawing.width,20);assert.equal(drawing.height,20);
 assert(drawing.x>=target.x&&drawing.x+drawing.width<=target.x+target.width&&drawing.y>=target.y&&drawing.y+drawing.height<=target.y+target.height,'Icon stays inside its touch target');
 for(const theme of ['light','dark']){
  await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
  const appearance=await browse.evaluate(button=>{const style=getComputedStyle(button);return{borders:[style.borderTopWidth,style.borderRightWidth,style.borderBottomWidth,style.borderLeftWidth],color:style.color,themeColor:getComputedStyle(document.body).color,background:style.backgroundColor,stroke:getComputedStyle(button.querySelector('svg')).stroke};});
  assert.deepEqual(appearance.borders,['0px','0px','0px','0px'],'Files stays borderless in '+theme+' theme');
  assert.equal(appearance.background,'rgba(0, 0, 0, 0)');assert.equal(appearance.color,appearance.themeColor);assert.equal(appearance.stroke,appearance.color,'Folder magnifier inherits theme color');
 }
 await page.evaluate(()=>delete document.documentElement.dataset.theme);
 await browse.focus();await page.keyboard.press('Tab');await page.keyboard.press('Shift+Tab');
 const focus=await browse.evaluate(button=>{const style=getComputedStyle(button);return{visible:button.matches(':focus-visible'),style:style.outlineStyle,width:style.outlineWidth,offset:style.outlineOffset};});
 assert.equal(focus.visible,true);assert.equal(focus.style,'solid');assert.equal(focus.width,'2px');assert.equal(focus.offset,'2px');
 await page.keyboard.press('Tab');
 if(process.env.CODE_VIEWER_SCREENSHOTS){fs.mkdirSync(process.env.CODE_VIEWER_SCREENSHOTS,{recursive:true});await page.screenshot({path:path.join(process.env.CODE_VIEWER_SCREENSHOTS,'files-icon-'+(native?'native':width)+'.png')});}
 await page.locator('#prompt').fill('Keep the local draft');await browse.click();
 await page.locator('#code-viewer-files [data-path="src"]').waitFor();assert.equal(reads.length,1,'Browse is explicit, no background walks');
 await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());assert.equal(reads.length,1,'Normal thread polling never walks or rereads project files');assert.equal(await page.locator('#code-viewer').evaluate(n=>n.open),true);
 assert.equal(await page.locator('#code-viewer-up').isDisabled(),true);assert.equal(await page.locator('#code-viewer-root').isEnabled(),true);
 const nav=await page.locator('#code-viewer-navigation').boundingBox();assert(nav.height<150,'Navigation must not grow into half the viewer');
 // Keyboard entry activation keeps focus within the replacement browser content.
 await page.locator('#code-viewer-files [data-path="src"]').focus();await page.keyboard.press('Enter');
 await page.locator('#code-viewer-files [data-path="src/unreferenced.py"]').waitFor();
 assert.equal(await page.evaluate(()=>document.activeElement.closest('#code-viewer-files')!==null),true);
 await page.locator('#code-viewer-files [data-path="src/unreferenced.py"]').focus();await page.keyboard.press('Enter');
 await page.waitForFunction(()=>document.querySelector('#code-viewer-title').textContent==='src/unreferenced.py'&&document.querySelector('.code-viewer-row'));
 assert.equal(await page.evaluate(()=>document.activeElement.id),'code-viewer-scroll');
 assert.match(await page.locator('#code-viewer-revision').textContent(),/Working-tree file.*not a commit/);assert.doesNotMatch(await page.locator('#code-viewer-revision').textContent(),/^Commit /);
 assert.equal(await page.locator('#code-viewer img,#code-viewer script').count(),0);assert.equal(await page.locator('#code-viewer').evaluate(n=>n.classList.contains('code-viewer-docked')),width>900);
 await page.locator('#code-viewer-copy').click();assert.equal(await page.evaluate(()=>copiedCode),content);
 await page.locator('#code-viewer-folder').click();await page.locator('#code-viewer-files [data-path="src/other file.py"]').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-title').textContent==='src/other file.py'&&document.querySelector('.code-viewer-row'));
 assert(reads.at(-1).includes('other%20file.py'));
 // A failed/binary read clears all prior code; no fallback or stale Copy.
 await page.locator('#code-viewer-folder').click();await page.locator('#code-viewer-files [data-path="src/binary.dat"]').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-status').textContent.includes('unavailable'));
 assert.equal(await page.locator('.code-viewer-row').count(),0);assert.equal(await page.locator('#code-viewer-copy').isDisabled(),true);
 await page.locator('#code-viewer-root').click();
 // Empty UTF-8 files remain valid and copyable; Go to line is disabled.
 await page.locator('#code-viewer-files [data-path="README.md"]').waitFor();override=file('README.md','');await page.locator('#code-viewer-files [data-path="README.md"]').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-status').textContent.includes('0 lines'));
 assert.equal(await page.locator('#code-viewer-copy').isEnabled(),true);assert.equal(await page.locator('#code-viewer-line').isDisabled(),true);override=null;
 await page.locator('#code-viewer-root').click();await page.locator('#code-viewer-files [data-path="empty"]').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-status').textContent.includes('No viewable entries'));
 override=directory('empty',[['visible.txt','file']],true);await page.locator('#code-viewer-refresh').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-status').textContent.includes('Listing limited'));override=null;
 // Malformed/mismatched paths do not acquire clickable rows or file contents.
 override=directory('',[['../escape','file']]);await page.locator('#code-viewer-root').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-status').textContent.includes('unavailable'));assert.equal(await page.locator('#code-viewer-files button').count(),0);override=null;
 await page.locator('#code-viewer-root').click();await page.locator('#code-viewer-files [data-path="src"]').click();
 if(process.env.CODE_VIEWER_SCREENSHOTS){fs.mkdirSync(process.env.CODE_VIEWER_SCREENSHOTS,{recursive:true});await page.screenshot({path:path.join(process.env.CODE_VIEWER_SCREENSHOTS,'browse-'+(native?'native':width)+'.png')});}
 await page.keyboard.press('Escape');assert.equal(await page.locator('#code-viewer').evaluate(n=>n.open),false);assert.equal(await page.locator('#prompt').inputValue(),'Keep the local draft');if(width<650)assert.notEqual(await page.evaluate(()=>document.activeElement.id),'prompt');
 // No read after an invalidated selected project and no late A-B-A response repaint.
 await page.locator('#project-files-toggle').click();await page.locator('#code-viewer-files [data-path="src"]').click();slowPath='src/unreferenced.py';release=null;
 await page.locator('#code-viewer-files [data-path="src/unreferenced.py"]').click();while(!release)await new Promise(resolve=>setTimeout(resolve,5));
 await page.evaluate(other=>selectThread(other),other);await page.waitForFunction(()=>!busy);release();await page.waitForTimeout(50);assert.equal(await page.locator('#code-viewer').evaluate(n=>n.open),false);
 await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy);assert.equal(await page.locator('#code-viewer').evaluate(n=>n.open),false);
 blocked=true;await page.locator('#project-files-toggle').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-status').textContent.includes('unavailable'));assert.equal(await page.locator('.code-viewer-row').count(),0);
 await page.keyboard.press('Escape');blocked=false;
 // Replacing the project on the same thread invalidates the open directory too.
 await page.locator('#project-files-toggle').click();await page.locator('#code-viewer-files [data-path="src"]').waitFor();
 const countBeforeInvalidation=reads.length;
 await page.evaluate(()=>{threads=threads.map(thread=>thread.id===selected?{...thread,project:'/workspace/replaced'}:thread);HarkenCodeViewer.invalidate();});
 assert.equal(await page.locator('#code-viewer').evaluate(n=>n.open),false);assert.equal(await page.locator('#code-viewer-files button').count(),0);assert.equal(reads.length,countBeforeInvalidation);
 assert.equal(await page.locator('body').evaluate(n=>n.scrollWidth<=innerWidth),true);assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);await context.close();
 console.log('PASS: project browse/open, unreferenced files, path encoding, working-tree label, copy, binary/error clearing, bounded/empty listings, malformed paths, stale thread responses and drafts ('+(native?'mock native':width+'px')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','code-viewer.js','style.css','vendor/marked.js','vendor/purify.js','vendor/highlight.min.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-project-files-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{width:320},{width:390},{native:true}])await scenario(browser,base,options);}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exitCode=1;});
