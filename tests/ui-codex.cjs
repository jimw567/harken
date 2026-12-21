'use strict';
// Synthetic terminal text, microphone and APIs only; no live CLI input/history.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui'),codex='c'.repeat(64),claude='a'.repeat(64);
async function scenario(browser,base,width){
 const page=await browser.newPage({viewport:{width,height:900}}),errors=[],writes=[];
 let status='idle',text='\x1b[31mCodex fixture\x1b[0m\n<img src=x onerror="window.previewInjected=true">\n'+'Long terminal line '.repeat(50),present=true,enabled=false,submission=null;
 const capabilities={send:true,attachments:true,project_pr_actions:true,dictation:true,handsfree:false,structured_messages:false,interrupt:false,change_model:false};
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>({getTracks:()=>[{stop(){}}]})});
  window.MediaRecorder=class {static isTypeSupported(){return true;}start(){this.state='recording';}stop(){this.state='inactive';this.ondataavailable({data:new Blob(['synthetic-audio'])});setTimeout(()=>this.onstop(),0);}};
 });
 await page.route('**/api/**',route=>{
  const req=route.request(),url=new URL(req.url());let data;
  if(req.method()!=='GET'){
   const payload=req.postDataJSON();writes.push({path:url.pathname,payload});
   if(url.pathname==='/api/send')data={submission:submission={request_id:payload.request_id,thread:payload.thread,state:'accepted',observed_uuid:null,detail:'Sent through Herdr; receipt unproven'}};
   else if(url.pathname==='/api/dictation')data={provider:'local',model:'fixture',text:'Dictated synthetic text'};
   else if(url.pathname==='/api/attachments')data={attachment_id:payload.upload_id};
   else return route.abort();
  }
  else if(url.pathname==='/api/health')data={server_version:'0.4.0',protocol_version:1};
  else if(url.pathname==='/api/threads')data={attachments_enabled:true,project_prs_enabled:true,threads:[{id:claude,number:1,title:'Claude fixture',project:'/fixture',cli:'claude',status:'idle'},...(present?[{id:codex,number:2,title:'Codex fixture',project:'/fixture',cli:'codex',status,read_only:!enabled,codex_send:enabled,capabilities:enabled?capabilities:{}}]:[])]};
  else if(url.pathname==='/api/submission')data={submission:url.searchParams.get('thread')===codex?submission:null};
  else if(url.pathname==='/api/models')data={options:[],notice:'Model changes are unavailable'};
  else if(url.pathname==='/api/dictation/providers')data={providers:[{id:'local',configured:true,local:true,has_cost:false,model:'fixture'}]};
  else if(url.pathname==='/api/project-prs')data={repository:'forge.example/team/project',status:'ok',items:[{number:42,url:'https://forge.example/team/project/pull/42',state:'OPEN',viewer_is_author:false,review:'pending 0/1'}]};
  else data=url.searchParams.get('thread')===codex?{messages:[],read_only:!enabled,terminal_preview:text,notice:enabled?'Codex terminal preview. Conversation ID unavailable; delivery unproven.':'Read-only Codex live terminal preview. Conversation ID unavailable.'}:{messages:[{id:'answer',role:'assistant',text:'Structured Claude answer.'}]};
  return route.fulfill({json:data});
 });
 await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>threads.length===2&&!busy);
 await page.evaluate(id=>selectThread(id),codex);await page.waitForFunction(()=>!busy&&document.querySelector('.terminal-preview'));
 assert.equal(await page.locator('.terminal-preview-label').textContent(),'LIVE TERMINAL PREVIEW - READ ONLY');
 assert(!(await page.locator('.terminal-preview').textContent()).includes('\x1b'));
 assert.equal(await page.locator('#messages img').count(),0);assert.equal(await page.evaluate(()=>Boolean(window.previewInjected)),false);
 await page.locator('#prompt').fill('Keep this unsent draft');assert.equal(await page.locator('#send-button').isDisabled(),true);
 assert.equal(await page.locator('#dict-record').isDisabled(),true);
 await page.locator('#prompt').press('Enter');assert.deepEqual(writes,[]);
 await page.evaluate(()=>document.getElementById('handsfree').click());assert.equal(await page.evaluate(()=>handsfree),false);
 await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>!projectPrsRequest);
 assert.equal(await page.locator('[data-pr-action]:disabled').count(),4);
 await page.locator('#project-prs-close').click();
 await page.locator('#model-trigger').click();assert.equal(await page.locator('.model-choice').count(),0);assert.match(await page.locator('#model-results').textContent(),/unavailable/);await page.keyboard.press('Escape');
 enabled=true;await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert.equal(await page.locator('.terminal-preview-label').textContent(),'LIVE TERMINAL PREVIEW');
 assert.equal(await page.locator('#send-button').isDisabled(),false);assert.equal(await page.locator('#dict-record').isDisabled(),false);
 assert.equal(await page.locator('#attach-screenshot').isDisabled(),false);assert.equal(await page.locator('#handsfree').isDisabled(),true);
 await page.locator('#send-button').click();await page.waitForFunction(()=>!sending);
 assert.equal(writes.filter(w=>w.path==='/api/send').length,1);assert.equal(writes.at(-1).payload.text,'Keep this unsent draft');
 assert.equal(await page.locator('#prompt').inputValue(),'');assert.equal(await page.locator('.sent-prompt').count(),1);
 text='Updated live Codex preview';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert.equal(await page.locator('.terminal-preview').textContent(),text);assert.equal(await page.locator('.sent-prompt').count(),1,'Preview redraw preserves local echo without claiming transcript receipt');
 // Block slash commands and busy input without losing the draft or posting.
 await page.locator('#prompt').fill('/compact');assert.equal(await page.locator('#send-button').isDisabled(),true);
 await page.locator('#prompt').press('Enter');assert.equal(writes.filter(w=>w.path==='/api/send').length,1);
 status='working';await page.locator('#prompt').fill('Busy draft');await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert.equal(await page.locator('#send-button').getAttribute('data-action'),'send');assert.equal(await page.locator('#send-button').isDisabled(),true);assert.equal(await page.locator('#dict-record').isDisabled(),true);
 status='idle';await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 // Ordinary dictation appends only; no voice Send/hands-free activation.
 await page.locator('#prompt').fill('');await page.locator('#dict-record').click();await page.waitForFunction(()=>Boolean(dictRecorder));
 await page.locator('#dict-record').click();await page.waitForFunction(()=>!dictPending&&!dictStopping&&!dictRecorder);
 assert.equal(await page.locator('#prompt').inputValue(),'Dictated synthetic text');assert.equal(writes.filter(w=>w.path==='/api/dictation').length,1);assert.equal(writes.filter(w=>w.path==='/api/send').length,1);
 // A fixed PR prompt can send to Codex and preserves the local draft.
 await page.locator('#project-prs-toggle').click();await page.waitForFunction(()=>!projectPrsRequest);
 assert.equal(await page.locator('[data-pr-action="review"]').isDisabled(),false);await page.locator('[data-pr-action="review"]').click();await page.waitForFunction(()=>!sending);
 assert.equal(writes.filter(w=>w.path==='/api/send').length,2);assert.match(writes.at(-1).payload.text,/forge\.example\/team\/project\/pull\/42/);
 assert.equal(await page.locator('#prompt').inputValue(),'Dictated synthetic text');await page.locator('#project-prs-close').click();
 // Screenshot remains the same validated host-file-reference path as Claude.
 const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j6XcAAAAASUVORK5CYII=','base64');
 await page.locator('input[type=file][accept="image/png,image/jpeg"]').setInputFiles({name:'fixture.png',mimeType:'image/png',buffer:png});
 assert.equal(await page.locator('#screenshot-preview img').count(),1);await page.locator('#send-button').click();await page.waitForFunction(()=>!sending&&!uploadingScreenshot);
 assert.equal(writes.filter(w=>w.path==='/api/attachments').length,1);assert.equal(writes.filter(w=>w.path==='/api/send').length,3);assert.equal(writes.at(-1).payload.attachment_ids.length,1);
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Terminal preview wraps at phone width');
 await page.evaluate(id=>selectThread(id),claude);await page.waitForFunction(()=>!busy&&document.querySelector('article'));
 assert.equal(await page.locator('.terminal-preview').count(),0);assert.match(await page.locator('article').textContent(),/Structured Claude answer/);
 await page.evaluate(id=>selectThread(id),codex);await page.waitForFunction(()=>!busy&&document.querySelector('.terminal-preview'));
 await page.locator('#prompt').fill('Preserved draft');present=false;await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());assert.equal(await page.locator('.terminal-preview').count(),0,'Ended/replaced process cannot keep its preview');
 assert.deepEqual(errors,[]);assert(writes.every(w=>['/api/send','/api/dictation','/api/attachments'].includes(w.path)));await page.close();console.log('PASS: Codex capabilities, typed send, preview echoes, dictation, PR prompts, screenshots, busy/commands/read-only rejection and layout ('+width+'px)');
}
(async()=>{
 const server=http.createServer((req,res)=>{const file=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-codex-ui-'));let browser;
 try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const width of [390,1280])await scenario(browser,base,width);}
 finally{if(browser)await browser.close();await new Promise(r=>server.close(r));fs.rmSync(home,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
