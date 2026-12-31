'use strict';
// Two synthetic clients, fixed activity responses and intercepted writes only.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),first='a'.repeat(64),second='b'.repeat(64),one='1'.repeat(64),two='2'.repeat(64);
async function scenario(browser,base,{native=false,width=1280}={}){
 const context=await browser.newContext({viewport:{width,height:900}}),pages=[],errors=[],unexpected=[],posts=[];
 const state={unread:true,token:one,quiet:false,visited:null,recent:true,status:'done',completed:undefined};
 let holdMessages=false,releaseMessages=null,enabled=true,hidden=false;
 const rows=()=>[{id:first,number:1,title:'Response fixture',project:'/fixture',cli:'claude',server:'fixture',status:state.status,recently_completed:state.completed,unread_response:state.unread,unread_response_recent:state.recent,quiet:state.quiet,last_visited_at:state.visited},
 {id:second,number:2,title:'Quiet fixture',project:'/fixture-two',cli:'claude',server:'fixture',status:'idle',unread_response:false,quiet:true}];
 async function read(endpoint){const url=new URL(endpoint,base),p=url.pathname;
  if(p==='/api/health')return{server_version:'0.5.0',protocol_version:1};
  if(p==='/api/threads')return{threads:rows(),thread_activity_enabled:enabled};
  if(p==='/api/submission')return{submission:null};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/messages'){
   const id=url.searchParams.get('thread');
   const data={messages:[{id:'answer-'+state.token,role:'assistant',text:id===first?'Saved response '+state.token[0]:'Quiet answer'}],response_token:id===first?state.token:null};
   if(holdMessages&&id===first){holdMessages=false;return new Promise(resolve=>releaseMessages=()=>resolve(data));}
   return data;
  }
  return{options:[]};
 }
 async function post(payload){
  assert.deepEqual(Object.keys(payload).sort(),['response_token','thread','visited']);posts.push(payload);
  if(payload.thread===first){if(payload.visited){state.visited=Date.now()/1000;state.quiet=false;}if(payload.response_token===state.token)state.unread=false;}
  return{unread_response:state.unread,last_visited_at:state.visited,quiet:state.quiet,response_acknowledged:payload.response_token===state.token&&!state.unread};
 }
 async function page(){
  const p=await context.newPage();pages.push(p);p.on('pageerror',error=>errors.push(error.message));
  if(native){await p.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Not configured');if(command==='app_info')return{version:'0.5.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);if(command==='thread_activity')return post(args.payload);unexpected.push(command);throw Error('Unexpected mutation');});await p.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
  await p.route('**/api/**',async route=>{const req=route.request(),url=new URL(req.url());if(req.method()==='GET')return route.fulfill({json:await read(url.href)});if(url.pathname==='/api/thread-activity')return route.fulfill({json:await post(req.postDataJSON())});unexpected.push(url.pathname);return route.abort();});
  await p.goto(base+'/#token=fixture');if(native){await p.locator('#ssh-target').fill('fixture.example');await p.locator('#server-token').fill('fixture');await p.locator('#connect-button').click();}
  await p.waitForFunction(()=>threads.length===2&&!busy);return p;
 }
 async function refresh(p){await p.waitForFunction(()=>!busy);await p.evaluate(()=>refresh());await p.waitForFunction(()=>!busy);}
 const p=await page();await p.bringToFront();
 const firstState=p.locator('button.thread[data-thread-id="'+first+'"] .thread-state');
 const secondState=p.locator('button.thread[data-thread-id="'+second+'"] .thread-state');
 assert.equal(await firstState.textContent(),'idle','Raw Herdr done is display-only idle');
 assert.equal(await secondState.textContent(),'quiet');
 assert.equal(await firstState.getAttribute('data-unread'),'true');
 assert.equal(await firstState.evaluate(node=>getComputedStyle(node,'::before').backgroundColor),'rgb(61, 255, 112)','Recent unread response is bright green');
 assert.match(await firstState.getAttribute('aria-label'),/less than 2 hours old/);
 state.recent=false;await refresh(p);
 assert.equal(await firstState.evaluate(node=>getComputedStyle(node,'::before').backgroundColor),'rgb(255, 230, 0)','Older unread response is bright yellow');
 assert.match(await firstState.getAttribute('aria-label'),/2\+ hours/);
 state.recent=undefined;await refresh(p);
 assert.equal(await firstState.evaluate(node=>getComputedStyle(node,'::before').backgroundColor),'rgb(255, 230, 0)','Unknown age stays yellow, never falsely recent');
 state.recent=true;await refresh(p);
 assert.equal(await secondState.evaluate(node=>getComputedStyle(node,'::before').content),'none','No dot at all for read threads');
 // Work started outside Harken: Working, then Done at once, then Quiet.
 Object.assign(state,{status:'working',quiet:true,unread:false});await refresh(p);
 assert.equal(await firstState.textContent(),'working');
 Object.assign(state,{status:'done',quiet:false,completed:true,unread:true});
 for(let poll=0;poll<2;poll++){await refresh(p);assert.equal(await firstState.textContent(),'done');}
 assert.equal(await firstState.getAttribute('data-unread-age'),'recent');
 assert.match(await firstState.getAttribute('aria-label'),/^done, Unread response - less than 2 hours old/);
 state.unread=false;await refresh(p);
 assert.equal(await firstState.textContent(),'done','Reading the reply keeps Done');
 assert.equal(await firstState.evaluate(node=>getComputedStyle(node,'::before').content),'none');
 Object.assign(state,{quiet:true,completed:false,unread:true});await refresh(p);
 assert.equal(await firstState.textContent(),'quiet');
 assert.equal(await firstState.getAttribute('data-unread-age'),'recent','Quiet does not clear or age the dot');
 Object.assign(state,{quiet:false,completed:undefined});await refresh(p);
 assert.equal(await firstState.textContent(),'idle');
 assert.equal(posts.length,0,'Listing never counts as a visit');
 if(width<=650){await p.locator('#sidebar-toggle').click();await p.screenshot({path:path.join(process.env.TMPDIR||os.tmpdir(),'thread-activity-sidebar.png')});await p.locator('#sidebar-close').click();}
 await p.evaluate(()=>{threads[0].status='running';threads[0].background_shells=2;threads[1].status='blocked';navigation();});
 assert.equal(await firstState.textContent(),'working2');assert.equal(await firstState.getAttribute('data-status'),'working');assert.equal(await secondState.textContent(),'blocked');
 assert.equal(await firstState.getAttribute('data-unread'),'true','Background count never consumes unread response');
 assert.equal(await firstState.evaluate(node=>getComputedStyle(node,'::before').backgroundColor),'rgb(61, 255, 112)');
 await refresh(p);
 holdMessages=true;await p.evaluate(id=>selectThread(id),first);
 while(!releaseMessages)await new Promise(resolve=>setTimeout(resolve,5));
 assert.equal(posts.length,0,'Selecting alone does not mark an unrendered answer read');
 releaseMessages();await p.waitForFunction(()=>!busy);await p.waitForFunction(()=>activityAttempts.size>0);
 await refresh(p);assert.equal(state.unread,false);assert.equal(await firstState.getAttribute('data-unread'),'false');assert.notEqual(state.visited,null);
 const visits=posts.filter(post=>post.visited).length;
 for(let i=0;i<3;i++)await refresh(p);
 assert.equal(posts.filter(post=>post.visited).length,visits,'Polls do not renew visit time');
 assert.equal(posts.length,1,'Same rendered response is not acknowledged on every poll');
 // Another independent client reads the server-shared result.
 const q=await page();await q.bringToFront();
 assert.equal(await q.locator('button.thread[data-thread-id="'+first+'"] .thread-state').getAttribute('data-unread'),'false');
 // A hidden client may fetch but never consumes an unread answer.
 await p.bringToFront();await p.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});});
 state.token=two;state.unread=true;const beforeHidden=posts.length;await refresh(p);
 assert.equal(posts.length,beforeHidden);assert.equal(state.unread,true);
 await p.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,get:()=>false});followConversation=false;});
 // Not following the newest content must also leave it unread. A focus visit
 // may be saved independently, but must never contain the unread response token.
 await refresh(p);assert(posts.slice(beforeHidden).every(post=>post.response_token===null));assert.equal(state.unread,true);
 const beforeScrolled=posts.length;
 // Returning to old history updates recency independently of newest-answer read.
 state.quiet=true;
 await p.evaluate(()=>{activityVisits.clear();revisitSelected();});
 await p.waitForFunction(()=>!busy);await p.waitForFunction(()=>pendingVisits.size===0);
 assert.equal(posts.length,beforeScrolled+1);assert.equal(posts.at(-1).visited,true);assert.equal(posts.at(-1).response_token,null);
 assert.equal(state.unread,true,'Scrolled visit preserves unread answer');assert.equal(state.quiet,false,'Scrolled visit clears quiet');
 await p.evaluate(()=>{followConversation=true;});await refresh(p);await p.waitForFunction(()=>activityAttempts.size>=2);await refresh(p);
 assert.equal(state.unread,false);assert.equal(posts.filter(post=>post.response_token===two).length,1);
 await q.bringToFront();await refresh(q);
 assert.equal(await q.locator('button.thread[data-thread-id="'+first+'"] .thread-state').getAttribute('data-unread'),'false');
 // No premature local clearing from a stale response: the shared endpoint wins.
 await p.bringToFront();state.unread=true;state.token='3'.repeat(64);holdMessages=true;releaseMessages=null;
 const running=refresh(p);while(!releaseMessages)await new Promise(resolve=>setTimeout(resolve,5));
 await p.evaluate(id=>selectThread(id),second);releaseMessages();await running;
 assert.equal(state.unread,true,'Old-thread response cannot acknowledge after switching');
 assert.equal(posts.filter(post=>post.response_token==='3'.repeat(64)).length,0);
 assert.equal(await p.locator('#prompt').inputValue(),'');
 enabled=false;await refresh(p);const beforeLegacy=posts.length;await p.evaluate(id=>selectThread(id),first);await refresh(p);
 assert.equal(posts.length,beforeLegacy,'Older servers never get unsupported activity writes');
 assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
 await context.close();console.log('PASS: compact labels, green/recent and yellow/older unread-only dots, exact rendered acknowledgments, visits vs polls, hidden/scrolled/raced responses and shared clients ('+(native?'native':width<=650?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-thread-activity-'));let browser;try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base);await scenario(browser,base,{width:390});await scenario(browser,base,{native:true});}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}})().catch(error=>{console.error(error);process.exitCode=1;});
