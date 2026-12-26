'use strict';
// Synthetic verified-Codex transcript and speech fixtures only. No live commands.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='c'.repeat(64);
async function scenario(browser,base,native,mobile){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],posts=[];
 let messages=[{id:'codex-old',role:'assistant',text:'Historical Codex answer'}],status='idle',submission=null,contextClear=null,turn={id:'old',complete:true,user_ids:[]},catalogEnabled=false;
 const capabilities={send:true,structured_messages:true,handsfree:true,dictation:true,attachments:true,project_pr_actions:true,interrupt:true,send_while_busy:true,commands:['/rename']};
 function read(url){const p=new URL(url,base).pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{threads:[{id,number:1,title:'Verified Codex',project:'/fixture',cli:'codex',status,codex_send:true,read_only:false,capabilities}]};
  if(p==='/api/submission')return{submission,context_clear:contextClear};if(p==='/api/models')return{options:catalogEnabled?[{model:'fixture-next',label:'Fixture next'}]:[]};
  if(p==='/api/dictation/providers')return{providers:[{id:'local',configured:true,local:true,has_cost:false,model:'fixture'}]};
  return{messages,structured_messages:true,model:'fixture-codex-model',model_source:'last-turn-context',turn,...(status==='blocked'?{terminal_preview:'Synthetic approval screen',notice:'Codex requires attention; display only.'}:{})};
 }
 function send(payload){posts.push(payload);submission={request_id:payload.request_id,thread:id,state:payload.model?'submitted':'accepted',...(payload.model?{requested_model:payload.model,model_change_state:'unverified'}:{})};return{submission};}
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{
  window.spoken=[];window.SpeechSynthesisUtterance=class{constructor(text){this.text=text;}};
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{localService:true,lang:'en-US'}],addEventListener(){},resume(){},cancel(){},speak(utterance){window.spoken.push(utterance.text);window.utterance=utterance;utterance.onstart?.();}}});
 });
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{
  if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};
  if(command==='native_stt_status'||command==='native_voices')throw Error('Outside fixture');
  if(command==='get_json')return read(args.path);
  if(command==='model_select')return send({thread:args.thread,request_id:args.requestId,model:args.model});
  assert.equal(command,'send_prompt');return send({thread:args.thread,request_id:args.requestId,text:args.text});
 });await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',route=>route.fulfill({json:route.request().method()==='GET'?read(route.request().url()):send(route.request().postDataJSON())}));
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected)&&document.querySelector('article.assistant'));
 async function refresh(){await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());}
 assert.equal(await page.locator('.terminal-preview').count(),0);assert.equal(await page.locator('article.assistant .read-aloud').count(),1);
 assert.equal(await page.locator('#handsfree').isEnabled(),true);assert.equal(await page.evaluate(()=>threads[0].model),'fixture-codex-model');
 assert.deepEqual(await page.evaluate(()=>window.spoken),[],'History is silent before opt-in');
 await page.locator('article.assistant .read-aloud').click();assert.equal(await page.evaluate(()=>window.spoken.at(-1)),'Historical Codex answer');await page.evaluate(()=>window.utterance.onend());
 await page.locator('#settings-trigger').click();await page.locator('#settings-tab-voice').click();await page.locator('#auto-read').check();await page.locator('#settings-close').click();
 messages.push({id:'codex-new',role:'assistant',text:'New **formatted** Codex answer'});await refresh();assert.equal(await page.evaluate(()=>window.spoken.at(-1)),'New formatted Codex answer');await page.evaluate(()=>window.utterance.onend());
 await page.locator('#prompt').fill('Exact Codex prompt');await page.locator('#prompt').press('Enter');await page.waitForFunction(()=>!sending);
 assert.equal(posts.length,1);assert.equal(await page.locator('.sent-prompt').count(),1);
 submission={...submission,state:'observed',observed_uuid:'codex-user'};messages.push({id:'codex-user',role:'user',text:'Exact Codex prompt'},{id:'codex-reply',role:'assistant',text:'Matched reply'});turn={id:'turn',complete:true,user_ids:['codex-user']};await refresh();
 assert.equal(await page.locator('.sent-prompt').count(),0);assert.equal(await page.locator('[data-message-id=codex-reply]').getAttribute('data-reply-to'),'["codex-user"]');
 if(await page.evaluate(()=>speaking))await page.evaluate(()=>window.utterance.onend());
 // Hands-free completion requires BOTH own receipt and matching completed turn.
 const original=submission;
 await page.evaluate(()=>{
  setAutoRead(false);handsfree=true;voiceThread=selected;voiceEpoch++;
  voiceTurn={thread:selected,requestId:submissions.get(selected).request_id,generation:connectionGeneration,endpoint:scope(),sawBusy:true,acknowledged:true,baselineKnown:true,baseline:'old'};
 });
 turn={id:'other',complete:true,user_ids:['different-user']};await refresh();assert.notEqual(await page.evaluate(()=>voiceTurn),null,'Another completed turn is not ours');
 turn={id:'turn',complete:false,user_ids:['codex-user']};await refresh();assert.notEqual(await page.evaluate(()=>voiceTurn),null,'Matching receipt without completion stays paused');
 submission={...original,state:'accepted',observed_uuid:null};turn={id:'turn',complete:true,user_ids:['codex-user']};await refresh();assert.notEqual(await page.evaluate(()=>voiceTurn),null,'Completion without own observed receipt stays paused');
 submission=original;await refresh();assert.equal(await page.evaluate(()=>voiceTurn),null,'Own exact observed receipt plus matching completion releases turn gate');
 await page.evaluate(()=>stopHandsfree());assert.equal(posts.length,1,'Reading, polling and voice gates never resend');
 await page.locator('#prompt').fill('/rename Codex fixture');await page.locator('#prompt').press('Enter');await page.waitForFunction(()=>!sending);
 assert.equal(posts.length,2);assert.equal(posts[1].text,'/rename Codex fixture');
 submission={...submission,state:'observed',observed_uuid:'rename-metadata',command_ack:'Session renamed to: Codex fixture'};await refresh();
 assert.equal(await page.locator('.command-ack').textContent(),'Session renamed to: Codex fixture');
 await page.locator('#prompt').fill('/clear');assert.equal(await page.locator('#send-button').isDisabled(),true,'Unsupported lifecycle command stays blocked');
 await page.locator('#prompt').fill('');status='working';turn={id:'active',complete:false,user_ids:[]};await refresh();
 assert.equal(await page.locator('#send-button').getAttribute('data-action'),'stop');assert.equal(await page.locator('#send-button').isEnabled(),true);
 await page.locator('#prompt').fill('Native busy prompt');assert.equal(await page.locator('#send-button').isEnabled(),true);assert.equal(await page.locator('#send-button').getAttribute('data-action'),'send');
 await page.locator('#prompt').fill('!printf test');assert.equal(await page.locator('#send-button').isDisabled(),true,'Shell escape is not an ordinary agent prompt');await page.locator('#prompt').fill('');
 status='blocked';await refresh();assert.equal(await page.locator('.terminal-preview').textContent(),'Synthetic approval screen');assert.equal(await page.locator('[data-message-id=codex-reply]').count(),1,'Structured history remains visible beside approval screen');
 assert.equal(await page.locator('#send-button').isDisabled(),true);assert.equal(await page.evaluate(()=>window.spoken.includes('Synthetic approval screen')),false,'Approval screen never becomes spoken assistant text');
 status='idle';await refresh();assert.equal(await page.locator('.terminal-preview').count(),0);
 catalogEnabled=true;capabilities.change_model=true;await page.locator('#model-trigger').click();await page.waitForFunction(()=>document.querySelectorAll('.model-choice').length===1);
 await page.locator('.model-choice').click();await page.locator('#picker-apply').click();await page.waitForFunction(()=>!switchingModel);assert.equal(posts.at(-1).model,'fixture-next');assert.match(await page.locator('#picker-status').textContent(),/awaiting a subsequent response model/);
 submission={...submission,state:'observed',model_change_state:'confirmed'};await refresh();assert.match(await page.locator('#picker-status').textContent(),/Confirmed by saved Codex/);await page.keyboard.press('Escape');
 contextClear={thread:id,request_id:'clear-fixture',state:'context-clear-requested',command:'/clear'};await refresh();await page.locator('#prompt').fill('After clear draft');assert.equal(await page.locator('#send-button').isDisabled(),true,'Stale clear conversation blocks input');
 contextClear={...contextClear,state:'context-changed'};await refresh();assert.equal(await page.locator('#send-button').isEnabled(),true,'Verified transition unblocks normal input');
 // Losing structured support on the same thread must end an active capture,
 // discard its clip, abort transcription and release the warm microphone.
 const beforeDowngrade=posts.length;
 await page.evaluate(()=>{
  window.captureStopped=0;window.trackStopped=0;
  const track={enabled:true,stop(){window.trackStopped++;}};
  handsfree=true;voiceThread=selected;voiceEpoch++;voiceTurn=null;
  handsfreeStream=dictStream={getTracks:()=>[track]};
  dictRecorder={state:'recording',stop(){window.captureStopped++;dictRecorder=null;}};
  dictClip=new Blob(['fixture']);dictAbort=new AbortController();window.captureAbort=dictAbort;
 });
 capabilities.handsfree=false;capabilities.structured_messages=false;await refresh();
 assert.equal(await page.evaluate(()=>handsfree),false,'Capability downgrade ends hands-free');
 assert.equal(await page.evaluate(()=>window.captureStopped),1,'Recorder stopped exactly once');
 assert(await page.evaluate(()=>window.trackStopped>0&&!handsfreeStream&&!dictStream&&!dictClip&&window.captureAbort.signal.aborted),'Capture/transcription discarded and microphone released');
 assert.equal(posts.length,beforeDowngrade,'Capability downgrade sends nothing');
 assert.equal(await page.locator('#handsfree').isDisabled(),true);
 assert.equal(await page.evaluate(()=>voiceCaptureBlock()),null,'Explicit manual dictation remains available');
 assert.deepEqual(errors,[]);
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Phone layout remains bounded');await page.close();console.log('PASS: structured Codex history, model, readback opt-in, receipt pairing and exact hands-free turn gates ('+(native?'native':mobile?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-codex-structured-'));let browser;try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false,false);await scenario(browser,base,false,true);await scenario(browser,base,true,false);}finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
