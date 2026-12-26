'use strict';
// Synthetic HTTP/native responses only. No live CLI commands or sessions.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64);
async function scenario(browser,base,native,mobile){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],posts=[];
 let submission=null,contextClear=null,messages=[{id:'before',role:'assistant',text:'Previous response'}],outcome='observed';
 const envelope=(command,args='')=>'<command-name>'+command+'</command-name><command-message>'+command.slice(1)+'</command-message><command-args>'+args+'</command-args>';
 function read(url){const parsed=new URL(url,base),p=parsed.pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{allowed_skills:['/plugin:review'],threads:[{id,title:'Command history',project:'/fixture',cli:'claude',status:'idle'},{id:other,title:'Other thread',project:'/other',cli:'claude',status:'idle'}]};
  if(p==='/api/dictation/providers')return{providers:[]};if(p==='/api/models')return{options:[]};
  const selected=parsed.searchParams.get('thread')===id;
  if(p==='/api/submission')return{submission:selected?submission:null,context_clear:selected?contextClear:null};
  return{messages:selected?messages:[]};
 }
 function send(payload){
  posts.push(payload);
  submission={thread:id,request_id:payload.request_id,state:payload.text==='/clear'?'context-clear-requested':outcome,detail:outcome==='rejected'?'Synthetic rejection':'Receipt is not completion'};
  if(payload.text==='/clear')contextClear={...submission,command:'/clear',created_at:Date.now()/1000};
  return{submission};
 }
 page.on('pageerror',e=>errors.push(e.message));
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{
  if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};
  if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');
  if(command==='get_json')return read(args.path);assert.equal(command,'send_prompt');return send({thread:args.thread,request_id:args.requestId,text:args.text});
 });await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});}
 await page.route('**/api/**',route=>route.fulfill({json:route.request().method()==='GET'?read(route.request().url()):send(route.request().postDataJSON())}));
 await page.goto(base+'/#token=fixture');
 async function connect(){if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}}
 async function choose(title){if(mobile&&!await page.locator('aside').isVisible())await page.locator('#sidebar-toggle').click();await page.locator('button.thread').filter({hasText:title,exact:true}).click();await page.waitForFunction(()=>!busy&&statusReady.has(selected));}
 async function refresh(){await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());}
 async function command(text){await page.locator('#prompt').fill(text);await page.locator('#prompt').press('Enter');await page.waitForFunction(()=>!sending);}
 await connect();await choose('Command history');
 await command('/clear');await refresh();
 assert.equal(posts.length,1);assert.equal(await page.locator('.sent-command .markdown').textContent(),'/clear');
 assert.equal(await page.locator('#prompt').inputValue(),'');
 assert.match(await page.locator('.command-event[data-state]').textContent(),/completion not yet confirmed/);
 assert.equal(await page.evaluate(()=>{const a=document.querySelector('.sent-command'),b=document.querySelector('.command-event[data-state]');return Boolean(a.compareDocumentPosition(b)&Node.DOCUMENT_POSITION_FOLLOWING);}),true,'Typed command precedes lifecycle status');
 // A transcript command is only another representation, not a second request.
 messages.push({id:'clear-transcript',role:'user',text:envelope('/clear'),timestamp:new Date(Date.now()+100).toISOString()});await refresh();
 assert.equal(await page.locator('.sent-command').count(),1);assert.equal(await page.locator('.command-event').filter({hasText:'/clear',exact:true}).count(),0);
 assert.equal(await page.evaluate(()=>submissions.get(selected).state),'context-clear-requested','Display pairing cannot change delivery state');
 messages=[];contextClear={...contextClear,state:'context-changed'};await refresh();
 assert.equal(await page.locator('.sent-command .markdown').textContent(),'/clear','Command survives transcript reset');
 await choose('Other thread');assert.equal(await page.locator('.sent-command').count(),0);await choose('Command history');
 assert.equal(await page.locator('.sent-command').count(),1);
 await page.reload();await connect();if(native)await choose('Command history');await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 assert.equal(posts.length,1,'Refresh and navigation never replay');assert.equal(await page.locator('.sent-command .markdown').textContent(),'/clear');
 assert.equal(await page.locator('.command-event[data-state=context-changed] time').count(),1,'Clear acknowledgment shows its original timestamp');
 const laterTime=new Date(contextClear.created_at*1000+1000).toISOString();messages=[{id:'new-conversation-prompt',role:'user',text:'New conversation after clear',timestamp:laterTime},{id:'new-conversation-answer',role:'assistant',text:'New response',timestamp:laterTime}];await refresh();
 assert.equal(await page.locator('.command-event[data-state=context-changed]').count(),0,'New conversation retires the active banner');
 assert.equal(await page.locator('.command-event[data-state=history]').count(),1,'Already-viewed clear remains an ordinary history event');
 assert.equal(await page.locator('.command-event[data-state=history]').getAttribute('role'),null,'Historical acknowledgment is not a live status announcement');
 assert.equal(await page.evaluate(()=>{const clear=document.querySelector('.command-event[data-state=history]'),prompt=document.querySelector('[data-message-id=new-conversation-prompt]');return Boolean(clear.compareDocumentPosition(prompt)&Node.DOCUMENT_POSITION_FOLLOWING);}),true,'Historical acknowledgment stays before the new prompt');
 await page.reload();await connect();if(native)await choose('Command history');await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 assert.equal(await page.locator('.command-event[data-state]').count(),0,'Reload into the new conversation does not resurrect the old clear banner');
 // Repeated commands are distinct, timestamped submissions even without rows.
 for(const text of ['/cost','/context','/compact','/compact','/rename literal <name>','/plugin:review file.py'])await command(text);
 await refresh();assert.equal(await page.locator('.sent-command').count(),7);
 assert.deepEqual(await page.locator('.sent-command .markdown').allTextContents(),['/clear','/cost','/context','/compact','/compact','/rename literal <name>','/plugin:review file.py']);
 assert.equal(await page.locator('.sent-command time').count(),7);assert.equal(await page.locator('.sent-command name').count(),0,'Arguments are literal text');
 const stamp=new Date(Date.now()+1000).toISOString();messages=[{id:'compact-one',role:'system',kind:'command',text:'/compact',timestamp:stamp},{id:'compact-two',role:'user',text:envelope('/compact'),timestamp:stamp},{id:'review',role:'user',text:envelope('/plugin:review','file.py'),timestamp:stamp}];
 await refresh();assert.equal(await page.locator('.sent-command').count(),7);assert.equal(await page.locator('.command-event').filter({hasText:'/compact',exact:true}).count(),0);assert.equal(await page.locator('.command-event').filter({hasText:'/plugin:review file.py',exact:true}).count(),0);
 // Rename delivery/receipt is not a completion acknowledgment. Display the
 // exact server/transcript confirmation only, then retain it with the command.
 assert.equal(await page.locator('.command-ack').count(),0);
 const renamePost=posts.find(post=>post.text==='/rename literal <name>');
 submission={request_id:renamePost.request_id,thread:id,state:'observed',command_ack:'Session renamed to: Other'};
 await refresh();assert.equal(await page.locator('.command-ack').count(),0,'Mismatched names cannot confirm rename');
 submission={...submission,observed_uuid:'hidden-rename-metadata',command_ack:'Session renamed to: literal <name>'};await refresh();
 assert.equal(await page.locator('.sent-command .command-ack').textContent(),'Session renamed to: literal <name>');
 assert.equal(await page.locator('.command-ack name').count(),0,'Acknowledgment is literal text');
 messages.push({id:'rename-row',role:'system',kind:'command',text:'/rename literal <name>',command_ack:'Session renamed to: literal <name>',timestamp:stamp});
 await refresh();assert.equal(await page.locator('.command-ack').count(),1,'No duplicate transcript acknowledgment');
 messages.push({id:'desktop-rename',role:'system',kind:'command',text:'/rename desktop',command_ack:'Session renamed to: desktop',timestamp:stamp});
 await refresh();assert.equal(await page.locator('.command-event .command-ack').textContent(),'Session renamed to: desktop');
 await page.reload();await connect();if(native)await choose('Command history');await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 assert.equal(await page.locator('.sent-command .command-ack').textContent(),'Session renamed to: literal <name>');
 // Exact display matching must not consume assistant prose, a status notice,
 // one ambiguous row for two commands, or another request's known receipt.
 const matching=await page.evaluate(()=>{
  const entry=(request_id,extra={})=>({request_id,text:'/compact',startedAt:1000,state:'submitted',afterId:null,...extra});
  const row=(id,extra={})=>({id,text:'/compact',kind:'command',role:'system',...extra});
  const a=entry('a'),b=entry('b');matchSentPrompts([a,b],[row('one')]);
  const ambiguous=[a.transcriptId||null,b.transcriptId||null];
  const c=entry('c');matchSentPrompts([c],[row('assistant',{role:'assistant',kind:undefined})]);
  const d=entry('d',{state:'rejected'});matchSentPrompts([d],[row('rejected')]);
  const e=entry('e',{observed_uuid:'receipt'});matchSentPrompts([e],[row('receipt')]);
  return{ambiguous,assistant:c.transcriptId||null,rejected:d.transcriptId||null,receipt:e.transcriptId,
   retained:displayTranscriptMessages([row('receipt')],[e]).length,
   separate:displayTranscriptMessages([row('other')],[e]).length};
 });
 assert.deepEqual(matching,{ambiguous:[null,null],assistant:null,rejected:null,receipt:'receipt',retained:0,separate:1});
 // Rejection/uncertainty remain visible and never turn into completion claims.
 outcome='rejected';await command('/cost');assert.equal(await page.locator('.sent-command').count(),8);assert.match(await page.locator('#delivery-status').textContent(),/Not sent/);
 outcome='unknown';await command('/context');assert.equal(await page.locator('.sent-command').count(),9);assert.match(await page.locator('#delivery-status').textContent(),/unconfirmed/);
 const before=posts.length;await page.reload();await connect();if(native)await choose('Command history');await page.waitForFunction(()=>!busy&&statusReady.has(selected));assert.equal(posts.length,before);assert.equal(await page.locator('.sent-command').count(),9);
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'No horizontal phone scroll');assert.deepEqual(errors,[]);
 await page.close();console.log('PASS: submitted command history, clear/reset persistence, transcript dedup, repeated commands, literal args, reload/thread scope and no replay ('+(native?'native':mobile?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-command-history-'));let browser;try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false,false);await scenario(browser,base,false,true);await scenario(browser,base,true,false);}finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
