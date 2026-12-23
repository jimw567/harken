'use strict';
// Synthetic transcript/native fixtures only. No live session, audio, or replay.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64);
async function scenario(browser,base,native,mobile){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],sends=[];
 let messages=[{id:'base',role:'assistant',text:'Previous response'}],submission=null;
 page.on('pageerror',error=>errors.push(error.message));
 function read(url){const parsed=new URL(url,base),p=parsed.pathname;
  if(p==='/api/health')return{status:'ok',server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{threads:[{id,title:'Pairing fixture',project:'/fixture',server:'fixture',cli:'claude',status:'working'},{id:other,title:'Other fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]};
  if(p==='/api/submission')return{submission:parsed.searchParams.get('thread')===id?submission:null};
  if(p==='/api/dictation/providers')return{providers:[]};if(p==='/api/models')return{options:[]};
  return{messages:parsed.searchParams.get('thread')===id?messages:[]};
 }
 function send(payload){sends.push(payload);submission={request_id:payload.request_id,thread:id,state:'accepted'};return{submission};}
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);assert.equal(command,'send_prompt');return send({request_id:args.requestId,text:args.text,thread:args.thread});});await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});}
 await page.route('**/api/**',route=>route.fulfill({json:route.request().method()==='GET'?read(route.request().url()):send(route.request().postDataJSON())}));
 await page.addInitScript(()=>{
  window.spoken=[];window.SpeechSynthesisUtterance=class{constructor(text){this.text=text;}};
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>[{localService:true,lang:'en-US'}],cancel(){},speak(value){window.spoken.push(value.text);},addEventListener(){}}});
 });
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 async function choose(title){if(mobile&&!await page.locator('aside').isVisible())await page.locator('#sidebar-toggle').click();await page.locator('button.thread').filter({hasText:title}).click();await page.waitForFunction(()=>!busy&&statusReady.has(selected));}
 async function refresh(){await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());}
 await choose('Pairing fixture');
 for(const text of ['First buffered prompt','Second buffered prompt']){await page.locator('#prompt').fill(text);await page.locator('#prompt').press('Enter');await page.waitForFunction(()=>!sending);}
 assert.equal(sends.length,2);assert.equal(await page.locator('.sent-prompt').count(),2);
 messages.push({id:'previous-tail',role:'assistant',text:'Still answering previous prompt'});await refresh();
 assert.equal(await page.locator('.response-pair').count(),0,'Do not assign ongoing response to a local echo');
 const stamp=new Date(Date.now()+1000).toISOString();
 messages.push({id:'user-one',role:'user',text:'<pasted_content id="fixture">\nFirst buffered prompt\n</pasted_content id="fixture">',timestamp:stamp},{id:'answer-one',role:'assistant',text:'First answer'},{id:'answer-one-more',role:'assistant',text:'First answer update'});
 await refresh();
 assert.equal(await page.locator('.sent-prompt').count(),1);
 assert.equal((await page.locator('[data-message-id=user-one] .markdown').textContent()).trim(),'First buffered prompt','CLI paste wrapper is not displayed as prompt text');
 assert.equal(await page.evaluate(()=>visibleHistory.get(scope()+':'+selected).get('user-one').text),messages.find(message=>message.id==='user-one').text,'Raw history remains intact for matching');
 assert.equal(await page.locator('[data-message-id=answer-one]').getAttribute('data-reply-to'),'["user-one"]');
 assert.equal(await page.locator('[data-message-id=answer-one-more]').getAttribute('data-reply-to'),'["user-one"]');
 assert.equal(await page.locator('.prompt-pair-status,.response-pair').count(),0,'Pairing adds no visible annotations');
 assert.equal((await page.locator('#messages').textContent()).includes('Matched to transcript'),false);
 // Background metadata updates must preserve selectable response text.
 await page.evaluate(()=>{
  window.responseText=document.querySelector('[data-message-id=answer-one] .markdown');
  const range=document.createRange();range.selectNodeContents(window.responseText);
  const selection=getSelection();selection.removeAllRanges();selection.addRange(range);
  window.pairSelected=selection.toString();composer();composer();
 });
 await refresh();
 assert.deepEqual(await page.evaluate(()=>[window.responseText===document.querySelector('[data-message-id=answer-one] .markdown'),getSelection().toString()===window.pairSelected]),[true,true]);
 assert.deepEqual(await page.evaluate(()=>window.spoken),[],'Pairing never opts into read-aloud');
 await page.locator('[data-message-id=answer-one] .read-aloud').click();
 assert.equal(await page.evaluate(()=>window.spoken.at(-1)),'First answer','Manual read-aloud excludes pairing UI');
 assert.equal(await page.evaluate(()=>submissions.get(selected).state),'accepted','Display matching never changes receipt state');
 messages.push({id:'user-two',role:'user',text:'Second buffered prompt',timestamp:stamp},{id:'answer-two',role:'assistant',text:'Second answer'});await refresh();
 assert.equal(await page.locator('.sent-prompt').count(),0);assert.equal(await page.locator('.response-pair').count(),0);
 assert.equal(await page.locator('[data-message-id=answer-two]').getAttribute('data-reply-to'),'["user-two"]');
 await page.locator('#prompt').fill('Unsent draft');await choose('Other fixture');assert.equal(await page.locator('[data-reply-to]').count(),0);await choose('Pairing fixture');
 assert.equal(await page.locator('[data-reply-to]').count(),3);assert.equal(await page.locator('#prompt').inputValue(),'Unsent draft');
 if(!native){await page.reload();await page.waitForFunction(()=>!busy&&statusReady.has(selected));assert.equal(await page.locator('[data-reply-to]').count(),3);assert.equal(await page.locator('#prompt').inputValue(),'Unsent draft');}
 // Shared-turn grouping and conservative matching matrices use isolated data.
 const checks=await page.evaluate(()=>{
  const entry=(request_id,text,extra={})=>({request_id,text,startedAt:1000,state:'accepted',afterId:null,...extra});
  const user=(id,text,extra={})=>({id,text,role:'user',...extra});
  const a=entry('a','same'),b=entry('b','same');matchSentPrompts([a,b],[user('u1','same')]);const partial=[a.transcriptId||null,b.transcriptId||null];
  matchSentPrompts([a,b],[user('u1','same'),user('u2','same')]);const complete=[a.transcriptId,b.transcriptId];
  const ambiguous=entry('c','same');matchSentPrompts([ambiguous],[user('u1','same'),user('u2','same')]);
  const rejected=entry('r','same',{state:'rejected'});matchSentPrompts([rejected],[user('u1','same')]);
  const stale=entry('old','same');matchSentPrompts([stale],[user('u1','same',{timestamp:new Date(500).toISOString()})]);
  const missing=entry('missing','same',{afterId:'gone'});matchSentPrompts([missing],[user('u1','same')]);
  const combined=entry('combined','first');matchSentPrompts([combined],[user('u1','first\nsecond')]);
  const evidence=entry('receipt','same',{observed_uuid:'u2'}),other=entry('other','same');matchSentPrompts([other,evidence],[user('u1','same'),user('u2','same')]);
  const shared=transcriptReplies([user('p1','one'),user('p2','two'),{id:'a1',role:'assistant',text:'both'},{id:'a2',role:'assistant',text:'more'},user('p3','three'),{id:'a3',role:'assistant',text:'third'}]);
  const reset=transcriptReplies([user('p1','one'),{id:'clear',role:'system',kind:'command',text:'/clear'},{id:'a',role:'assistant',text:'after command'}]);
  const guessed=entry('guess','same',{transcriptId:'later',matchMethod:'text',transcriptSeen:true});
  const authoritative=entry('authority','same',{observed_uuid:'later'});
  matchSentPrompts([guessed,authoritative],[user('later','same')]);
  const delayed=[guessed.transcriptId||null,Boolean(guessed.transcriptSeen),authoritative.transcriptId];
  return{partial,complete,delayed,ambiguous:ambiguous.transcriptId||null,rejected:rejected.transcriptId||null,stale:stale.transcriptId||null,missing:missing.transcriptId||null,combined:combined.transcriptId||null,evidence:[other.transcriptId,evidence.transcriptId],shared:[shared.get('a1').prompts.map(p=>p.id),shared.get('a2').first,shared.get('a3').prompts.map(p=>p.id)],reset:reset.size,quoted:promptMatchText('Example: <pasted_content id="x">\ntext\n</pasted_content id="x">')};
 });
 assert.deepEqual(checks.partial,[null,null]);assert.deepEqual(checks.complete,['u1','u2']);
 for(const key of ['ambiguous','rejected','stale','missing','combined'])assert.equal(checks[key],null,key);
 assert.deepEqual(checks.delayed,[null,false,'later']);
 assert.deepEqual(checks.evidence,['u1','u2']);assert.deepEqual(checks.shared,[['p1','p2'],false,['p3']]);assert.equal(checks.reset,0);assert.match(checks.quoted,/^Example:/);
 // Two buffered transcript prompts followed by one answer are a shared group.
 await page.evaluate(()=>{const key=scope()+':'+selected,history=visibleHistory.get(key);history.set('shared-one',{id:'shared-one',role:'user',text:'One'});history.set('shared-two',{id:'shared-two',role:'user',text:'Two'});history.set('shared-answer',{id:'shared-answer',role:'assistant',text:'Shared answer'});rememberSentPrompt(selected,{request_id:'shared',text:'One',state:'accepted',startedAt:Date.now(),afterId:null,observed_uuid:'shared-one'});const article=document.createElement('article');article.dataset.messageId='shared-answer';const text=document.createElement('div');text.className='markdown';text.textContent='Shared answer';article.append(text);document.getElementById('messages').append(article);renderSentPrompts();});
 assert.equal(await page.locator('[data-message-id=shared-answer]').getAttribute('data-reply-to'),'["shared-one","shared-two"]');
 assert.equal(await page.locator('.response-pair,.prompt-pair-status').count(),0);
 if(mobile){
  // Routine receipt states add no rows. Real send problems and activity fit
  // one line even with long details on a narrow phone.
  for(const width of [320,390]){
   await page.setViewportSize({width,height:844});
   for(const state of ['accepted','submitted','unknown','discarded','rejected']){
    const sizes=await page.evaluate(state=>{
     const entry=sentPromptEntries(selected).find(item=>!item.transcriptSeen);
     if(!entry)sentPromptEntries(selected).push({request_id:'long-status',text:'Unmatched fixture',startedAt:Date.now(),state,afterId:null,detail:'Long rejection detail '.repeat(40)});
     else Object.assign(entry,{state,detail:'Long rejection detail '.repeat(40)});
     const record={request_id:'long-status',text:'Unmatched fixture',startedAt:Date.now(),state,detail:'Long rejection detail '.repeat(40)};submissions.set(selected,record);save('submission',selected,record);composer();
     latestActivities.set(selected,{id:'long',text:'Very long tool activity '.repeat(40),changedAt:Date.now()});updateActivity();
     return [...document.querySelectorAll('#delivery-status,#agent-activity')].filter(node=>node.getClientRects().length).map(node=>{const css=getComputedStyle(node);return{kind:node.className||node.id,height:node.getBoundingClientRect().height,line:parseFloat(css.lineHeight),padding:parseFloat(css.paddingTop)+parseFloat(css.paddingBottom),wrap:css.whiteSpace};});
    },state);
    assert.equal(await page.locator('.sent-prompt-status,.response-pair,.prompt-pair-status').count(),0);
    if(['accepted','submitted','discarded'].includes(state))assert.equal(await page.locator('#outgoing-message').isVisible(),false);
    for(const size of sizes){assert.equal(size.wrap,'nowrap',size.kind);assert(size.height<=size.line+size.padding+2,JSON.stringify({width,state,...size}));}
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true,'No horizontal phone scroll');
   }
  }
 }
 assert.equal(sends.length,2,'Pairing, refresh, navigation and reload never send');assert.deepEqual(errors,[]);
 await page.close();console.log('PASS: silent prompt/reply pairing, paste wrappers, repeats/ambiguity, shared turns, quiet one-line phone status and no replay ('+(native?'native bridge':mobile?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-pairing-'));const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false,false);await scenario(browser,base,false,true);await scenario(browser,base,true,false);}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(resolve=>server.close(resolve));}})().catch(error=>{console.error(error);process.exitCode=1;});
