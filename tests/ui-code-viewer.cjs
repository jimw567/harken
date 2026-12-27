'use strict';
// Synthetic immutable source payloads only. No host files, collectors or agent prompts.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64),sourceId='c'.repeat(64),revision='d'.repeat(40),repo='forge.example/team/project';
async function scenario(browser,base,{width=1280,native=false}={}){
 const context=await browser.newContext({viewport:{width,height:844}}),page=await context.newPage(),errors=[],writes=[],requests=[];
 page.on('pageerror',e=>errors.push(e.message));
 let slow=false,release=null,sourceOverride=null;
 const source={id:sourceId,path:'src/example.py',revision,language:'python',text:Array.from({length:3000},(_,i)=>i===99?'def answer(value): # chosen line':i===100?'    return "safe <script>alert(1)</script>"':`# line ${i+1}`).join('\n')+'\n',start_line:1,total_lines:3000,complete:true,pr_number:42};
 const reference={source:sourceId,path:source.path,revision,line:100,label:'src/example.py:100'};
 const text='See `src/example.py:100` and src/not-supplied.py:23.\n\n```python\ndef hello():\n    return "world <img src=x>"\n```\n\n'+'Some explanation.\n\n'.repeat(70);
 function read(endpoint){const url=new URL(endpoint,base),p=url.pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{project_prs_enabled:true,threads:[{id,title:'Code fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'},{id:other,title:'Other fixture',project:'/other',server:'fixture',cli:'claude',status:'idle'}]};
  if(p==='/api/messages')return{messages:url.searchParams.get('thread')===other?[{id:'other',role:'assistant',text:'Other response.'}]:[{id:'answer',role:'assistant',text,code_references:[reference]}]};
  if(p==='/api/project-prs')return{repository:repo,status:'ok',stale:false,truncated:false,snapshot_id:'e'.repeat(64),items:[{number:42,url:'https://'+repo+'/pull/42',title:'Synthetic PR',state:'OPEN',head_sha:revision,viewer_is_author:false,code_sources:[{...reference,id:sourceId}]}]};
  if(p==='/api/code'){requests.push(endpoint);assert.equal(url.searchParams.get('thread'),id);assert.equal(url.searchParams.get('source'),sourceId);return sourceOverride||source;}
  if(p==='/api/project-files'){assert.equal(url.searchParams.get('thread'),id);assert.equal(url.searchParams.get('path'),'');return{kind:'directory',path:'',entries:[],truncated:false};}
  if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[]};return{};
 }
 async function get(endpoint){if(slow&&new URL(endpoint,base).pathname==='/api/code'){slow=false;await new Promise(resolve=>release=resolve);}return read(endpoint);}
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return get(args.path);writes.push(command);throw Error('No mutation');});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.addInitScript(()=>{window.copiedCode=null;Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.copiedCode=text;}}});});
 await page.route('**/api/**',async route=>{if(route.request().method()!=='GET'){writes.push(route.request().url());return route.abort();}return route.fulfill({json:await get(route.request().url())});});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length===2&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 await page.locator('#prompt').fill('Unsent viewer draft');
 assert.equal(await page.evaluate(({reference,id})=>{const node=document.createElement('div');node.textContent=reference.label;HarkenCodeViewer.bindReferences(node,[reference,{...reference,source:'f'.repeat(64)}],codeViewerBinding());return node.querySelectorAll('button').length;},{reference,id}),0,'Ambiguous source labels stay plain text');
 assert.equal(await page.locator('.code-reference').count(),1,'Only verified source references get controls');
 const codeLink=page.locator('.code-reference');await codeLink.scrollIntoViewIfNeeded();
 const savedScroll=await page.locator('#messages').evaluate(n=>n.scrollTop);
 await codeLink.click();await page.waitForFunction(()=>document.querySelector('.code-viewer-row[data-line="100"]'));
 const viewer=page.locator('#code-viewer');assert.equal(await viewer.evaluate(n=>n.open),true);
 assert.equal(await viewer.locator('#code-viewer-title').textContent(),'src/example.py');assert.match(await page.locator('#code-viewer-revision').textContent(),new RegExp(revision));
 assert.equal(await page.locator('.code-viewer-selected').getAttribute('data-line'),'100');
 assert(await page.locator('#code-viewer .hljs-keyword').count()>0,'Python keywords have syntax highlighting');
 assert(await page.locator('.code-viewer-row').count()<150,'Full file is navigable with bounded DOM rendering');
 assert.equal(await page.locator('#code-viewer script,#code-viewer img').count(),0,'Source is inert');
 assert.equal(await page.locator('#code-viewer').evaluate(n=>n.classList.contains('code-viewer-docked')),width>900);
 assert.equal(await page.locator('#project-prs-panel').isVisible(),false,'Viewer takes connector space, not a second panel');
 if(process.env.CODE_VIEWER_SCREENSHOTS){fs.mkdirSync(process.env.CODE_VIEWER_SCREENSHOTS,{recursive:true});await page.screenshot({path:path.join(process.env.CODE_VIEWER_SCREENSHOTS,native?'native.png':width+'px.png')});}
 await page.locator('#code-viewer-line').fill('2999');await page.locator('#code-viewer-jump button[type=submit]').click();await page.waitForFunction(()=>document.querySelector('.code-viewer-selected')?.dataset.line==='2999');
 assert.match(await page.locator('.code-viewer-selected code').textContent(),/2999/);
 await page.locator('#code-viewer-copy').click();assert.equal(await page.evaluate(()=>window.copiedCode),source.text);
 await page.locator('#code-viewer-back').click();assert.equal(await viewer.evaluate(n=>n.open),false);assert.equal(await page.locator('#prompt').inputValue(),'Unsent viewer draft');
 await page.waitForTimeout(40);assert(Math.abs(await page.locator('#messages').evaluate(n=>n.scrollTop)-savedScroll)<3,'Conversation position restored');
 if(width<=650)assert.notEqual(await page.evaluate(()=>document.activeElement?.id),'prompt','Phone keyboard is not reopened');
 // Expand is local only, does not fetch source or pollute readback.
 const readbackBefore=await page.evaluate(()=>readableText(document.querySelector('[data-message-id=answer] .markdown')));
 const expand=page.locator('.code-bar button').filter({hasText:'Expand'});const requestsBefore=requests.length;
 await expand.click();await page.waitForFunction(()=>document.querySelector('#code-viewer-title')?.textContent==='Code snippet');
 // present() sets the title synchronously but paints the snippet on the next frame.
 await page.locator('#code-viewer .code-viewer-row').first().waitFor({state:'visible'});
 assert.equal(requests.length,requestsBefore);assert.match(await page.locator('#code-viewer-status').textContent(),/Snippet only/);assert.equal(await page.locator('#code-viewer .hljs-keyword').count()>0,true);
 await page.keyboard.press('Escape');assert.equal(await viewer.evaluate(n=>n.open),false);
 assert.equal(await page.evaluate(()=>readableText(document.querySelector('[data-message-id=answer] .markdown'))),readbackBefore);
 // PR source opens replace the PR view, Back restores it without prompt submission.
 await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);
 await page.locator('.project-code-sources button').click();await page.waitForFunction(()=>document.querySelector('.code-viewer-row'));
 assert.equal(await page.evaluate(()=>projectPrsIsOpen()),false);
 if(width>900){await page.locator('#project-files-toggle').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-status').textContent.includes('No viewable entries'));}
 await page.locator('#code-viewer-back').click();await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);
 await page.locator('#project-prs-close').click();
 // Limited source explicitly discloses range; Go to line never invents unavailable data.
 sourceOverride={...source,text:'def partial():\n    return 1\n',start_line:99,total_lines:3000,complete:false};
 await page.locator('.code-reference').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-status').textContent.includes('Limited range'));
 await page.locator('#code-viewer-line').fill('200');await page.evaluate(()=>document.querySelector('#code-viewer-jump').dispatchEvent(new Event('submit',{cancelable:true,bubbles:true})));
 assert.match(await page.locator('#code-viewer-status').textContent(),/outside the delivered range/);await page.locator('#code-viewer-back').click();
 // Syntax HTML parsing must never change LF-based source line numbering.
 sourceOverride={...source,text:'a\rb\nc\n',start_line:99,total_lines:3000,complete:false};
 await page.locator('.code-reference').click();await page.waitForFunction(()=>document.querySelector('.code-viewer-selected')?.dataset.line==='100');
 assert.equal(await page.locator('.code-viewer-selected code').textContent(),'c');assert.equal(await page.locator('.code-viewer-row[data-line="99"] code').textContent(),'a\\rb');
 assert.equal(await page.locator('.code-viewer-row[data-line="101"]').count(),0);await page.locator('#code-viewer-copy').click();assert.equal(await page.evaluate(()=>window.copiedCode),sourceOverride.text);await page.locator('#code-viewer-back').click();
 // A mismatched snapshot is rejected, not relabeled current-file content.
 sourceOverride={...source,revision:'f'.repeat(40)};await page.locator('.code-reference').click();await page.waitForFunction(()=>document.querySelector('#code-viewer-status').textContent.includes('unavailable or changed'));
 assert.equal(await page.locator('.code-viewer-row').count(),0);await page.locator('#code-viewer-back').click();sourceOverride=null;
 // Late fetch across thread A->B->A cannot reopen or paint a viewer.
 slow=true;release=null;const click=page.locator('.code-reference').click();await click;while(!release)await new Promise(resolve=>setTimeout(resolve,5));
 await page.evaluate(other=>selectThread(other),other);await page.waitForFunction(()=>!busy);release();await page.waitForTimeout(50);assert.equal(await viewer.evaluate(n=>n.open),false);
 await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy);assert.equal(await viewer.evaluate(n=>n.open),false);assert.equal(await page.locator('#prompt').inputValue(),'Unsent viewer draft');
 assert.equal(await page.locator('body').evaluate(n=>n.scrollWidth<=innerWidth),true);assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
 await context.close();console.log('PASS: read-only code viewer, syntax, full-file virtual navigation, snippets, PR Back, partial/mismatch guards, stale-fetch isolation and draft preservation ('+(native?'mock native':width+'px')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','code-viewer.js','style.css','vendor/marked.js','vendor/purify.js','vendor/highlight.min.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-code-viewer-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{width:390},{native:true}])await scenario(browser,base,options);}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exitCode=1;});
