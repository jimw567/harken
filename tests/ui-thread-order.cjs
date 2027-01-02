'use strict';
// Shared in-memory server, isolated browser storage, and mocked native transport.
// No live sessions, prompt mutations, SSH, audio, or Harken server are used.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const fixtures=Array.from({length:12},(_,i)=>({id:(i+1).toString(16).padStart(64,'0'),number:i+1,title:'Task '+i,project:'/work/'+(i%2?'beta':'alpha'),cli:'claude',server:'fixture',status:'idle'}));
const idsOf=rows=>rows.map(row=>row.id);
const deferred=()=>{let resolve;const promise=new Promise(done=>resolve=done);return{promise,resolve};};
const root=path.resolve(__dirname,'../ui');
function registry(initial=fixtures){
 let rows=initial.map((row,index)=>({...row,number:index+1})),version=1;
 return{
  listing:()=>({order_revision:version.toString(16).padStart(32,'0'),threads:rows.map(row=>({...row}))}),
  save(payload){
   assert.deepEqual(Object.keys(payload).sort(),['revision','thread_ids'],'Only the full-order CAS payload is allowed');
   assert.match(payload.revision,/^[a-f0-9]{32}$/);
   assert(payload.thread_ids.every(id=>/^[a-f0-9]{64}$/.test(id)));
   if(payload.revision!==this.listing().order_revision){const error=new Error('Thread order changed; refresh before trying again.');error.status=409;throw error;}
   assert.deepEqual([...payload.thread_ids].sort(),idsOf(rows).sort(),'Reorder must include every live identity exactly once');
   const old=new Map(rows.map(row=>[row.id,row]));
   rows=payload.thread_ids.map((id,index)=>({...old.get(id),number:index+1}));version++;
   return this.listing();
  },
  replace(next){rows=next.map((row,index)=>({...row,number:index+1}));version++;}
 };
}
async function client(browser,base,shared,{native=false,mobile=false}={}){
 const context=await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1440,height:1000}});
 const page=await context.newPage(),errors=[],calls=[],writes=[];
 const control={read:null,write:null,discoveryIncomplete:false,registry:shared,host:'host-a',messages:[{id:'before-clear',role:'user',text:'History before clear'}]};
 page.on('pageerror',error=>errors.push(error.message));
 await page.addInitScript(reversed=>{
  // Old client-local preferences must never become authoritative again.
  const keys=['harken.threadOrder','harken.threadOrder:'+location.origin,'harken.threadOrder:'+location.origin+':host-a','harken.threadOrder:host-a'];
  for(const key of keys)localStorage.setItem(key,JSON.stringify(reversed));
 },idsOf(fixtures).reverse());
 async function read(url){
  const parsed=new URL(url,base),p=parsed.pathname;calls.push({method:'GET',path:p});
  if(p==='/api/health')return{status:'ok',server_version:'0.5.0',protocol_version:1};
  if(p==='/api/threads'){
   const result=control.registry.listing();
   result.discovery_complete=control.discoveryComplete;
   // Deliberately scramble transport array order: supplied numbers own display order.
   result.threads.reverse();
   const gate=control.read;if(gate){control.read=null;gate.started.resolve();await gate.release.promise;}
   return result;
  }
  if(p==='/api/submission')return{submission:null};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/models')return{options:[]};
  if(p==='/api/messages')return{messages:control.messages};
  throw Error('Unexpected fixture GET '+p);
 }
 async function save(payload,transport){
  writes.push({payload:structuredClone(payload),transport});
  if(control.discoveryIncomplete){const error=new Error('A Herdr server is unreachable or live discovery is incomplete. Thread order cannot be saved until discovery recovers.');error.status=503;error.code='discovery_incomplete';throw error;}
  const gate=control.write;control.write=null;
  if(gate?.fail){gate.started.resolve();const error=new Error('Synthetic connection lost');error.network=true;throw error;}
  const result=control.registry.save(payload);
  if(gate){gate.started.resolve();await gate.release.promise;}
  return result;
 }
 if(native){
  await page.exposeFunction('fixtureInvoke',async(command,args)=>{
   if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');
   calls.push({command,args});
   if(command==='app_info')return{version:'0.5.0',protocol_version:1};
   if(command==='connect'){control.host=args.target;return{};}
   if(command==='disconnect')return{};
   if(command==='get_json')return read(args.path);
   assert.equal(command,'reorder_threads','Native mutations may only use reorder_threads');
   assert.deepEqual(Object.keys(args),['payload']);
   try{return await save(args.payload,'native');}catch(error){
    if(error.status===503&&error.code==='discovery_incomplete')return {fixtureError:{code:error.code}};
    throw error;
   }
  });
  await page.addInitScript(()=>{window.__TAURI__={core:{invoke:async(command,args)=>{
   const result=await window.fixtureInvoke(command,args);
   if(result?.fixtureError)throw result.fixtureError;
   return result;
  }}};});
 }
 await page.route('**/api/**',async route=>{
  const request=route.request(),p=new URL(request.url()).pathname;
  assert.equal(native,false,'Native transport must not fall back to browser API requests');
  try{
   if(request.method()==='GET')return await route.fulfill({json:await read(request.url())});
   calls.push({method:request.method(),path:p});
   assert.equal(request.method(),'POST');assert.equal(p,'/api/thread-order','No prompt or session mutation is allowed');
   assert.equal(request.headers().authorization,'Bearer fixture');
   assert.match(request.headers()['content-type'],/application\/json/);
   return await route.fulfill({json:await save(request.postDataJSON(),'browser')});
  }catch(error){
   if(error.network)return route.abort('failed');
   if(!error.status)throw error;
   return route.fulfill({status:error.status,json:{error:error.message,...(error.code?{code:error.code}:{})}});
  }
 });
 const connect=async host=>{await page.locator('#ssh-target').fill(host);await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();await page.locator('button.thread').first().waitFor();};
 await page.goto(base+(native?'':'/#token=fixture'));
 if(native)await connect('host-a');
 await page.locator('button.thread').first().waitFor({state:'attached'});await page.waitForFunction(()=>!busy);
 if(mobile)await page.locator('#sidebar-toggle').click();
 const localOrder=()=>page.evaluate(()=>Object.fromEntries(Object.keys(localStorage).filter(key=>/thread.*order/i.test(key)).sort().map(key=>[key,localStorage.getItem(key)])));
 const initialLocalOrder=await localOrder();
 const ids=()=>page.locator('button.thread').evaluateAll(nodes=>nodes.map(node=>node.dataset.threadId));
 const menu=id=>page.locator('.thread-row[data-thread-id="'+id+'"] .thread-actions');
 const settle=()=>page.waitForFunction(()=>!orderSaving&&!busy);
 const refresh=async()=>{await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await settle();};
 const move=async(id,label)=>{if(mobile&&await page.locator('#sidebar-toggle').getAttribute('aria-expanded')!=='true')await page.locator('#sidebar-toggle').click();await menu(id).click();await page.getByRole('menuitem',{name:label,exact:true}).click();};
 const holdRead=()=>{const gate={started:deferred(),release:deferred()};control.read=gate;return gate;};
 const holdWrite=(fail=false)=>{const gate={started:deferred(),release:deferred(),fail};control.write=gate;return gate;};
 return{context,page,errors,calls,writes,control,ids,menu,settle,refresh,move,holdRead,holdWrite,connect,mobile,localOrder,initialLocalOrder};
}
async function numbered(client,expected){
 assert.deepEqual(await client.ids(),expected,'Rendered order must equal shared server order');
 assert.deepEqual(await client.page.locator('button.thread').evaluateAll(nodes=>nodes.map(node=>Number(node.dataset.threadNumber))),expected.map((_,index)=>index+1));
 assert.deepEqual(await client.page.locator('button.thread .thread-number').allTextContents(),expected.map((_,index)=>String(index+1)));
 assert.deepEqual(await client.page.locator('button.thread').evaluateAll(nodes=>nodes.map(node=>node.title.split('.')[0])),expected.map((_,index)=>String(index+1)));
}
(async()=>{
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-shared-order-'));
 const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://localhost').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));let browser;
 try{
  browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
  const base='http://127.0.0.1:'+server.address().port,shared=registry();
  const desktop=await client(browser,base,shared),phone=await client(browser,base,shared,{mobile:true}),native=await client(browser,base,shared,{native:true});
  const clients=[desktop,phone,native],initial=idsOf(fixtures),a=desktop.page;
  for(const current of clients)await numbered(current,initial);
  await a.locator('button.thread').first().click();await a.waitForFunction(()=>!busy&&document.querySelector('#messages article'));
  await a.locator('#prompt').fill('Unsent draft stays on its identity');
  const preserved=await a.evaluate(()=>({selected,history:JSON.stringify([...visibleHistory]),recent:JSON.stringify([...recentThreads])}));
  // Save only after server confirmation. A concurrent read cannot optimistically apply it.
  const firstSave=desktop.holdWrite();await desktop.move(initial[0],'Move down');await firstSave.started.promise;
  assert.deepEqual(await desktop.ids(),initial,'Pending save must not optimistically reorder');
  assert.equal(await a.locator('.thread-actions:enabled').count(),0);
  assert.equal(await a.evaluate(()=>{const event=new KeyboardEvent('keydown',{key:'2',code:'Digit2',altKey:true,bubbles:true,cancelable:true});document.getElementById('prompt').dispatchEvent(event);return event.defaultPrevented;}),false);
  assert.equal(await a.evaluate(()=>selected),preserved.selected,'Pending saves must not retarget numeric shortcuts');
  await a.waitForFunction(()=>!busy);await a.evaluate(()=>refresh());assert.deepEqual(await desktop.ids(),initial);
  firstSave.release.resolve();await desktop.settle();
  let expected=idsOf(shared.listing().threads);await numbered(desktop,expected);
  assert.equal(desktop.writes.length,1);assert.deepEqual(desktop.writes[0].payload,{thread_ids:expected,revision:'1'.padStart(32,'0')});
  assert.deepEqual(await a.evaluate(()=>({selected,history:JSON.stringify([...visibleHistory]),recent:JSON.stringify([...recentThreads])})),preserved);
  assert.equal(await a.locator('#prompt').inputValue(),'Unsent draft stays on its identity');
  // Other isolated contexts converge through their normal 3-second poll.
  for(const current of [phone,native])await current.page.waitForFunction(id=>document.querySelector('button.thread')?.dataset.threadId===id,expected[0]);
  for(const current of clients)await numbered(current,expected);
  // Reload, and even a fresh context, trust the server rather than poisoned preferences.
  await phone.page.reload();await phone.page.locator('button.thread').first().waitFor({state:'attached'});await numbered(phone,expected);await phone.page.locator('#sidebar-toggle').click();
  const fresh=await client(browser,base,shared);await numbered(fresh,expected);await fresh.context.close();
  // Filtered movement permutes visible slots and leaves all hidden identities fixed.
  await a.locator('#search').fill('alpha');
  const filteredBefore=expected.slice(),visible=await desktop.ids(),hidden=expected.filter(id=>!visible.includes(id));
  await desktop.move(visible[0],'Move down');await desktop.settle();
  const filteredAfter=shared.listing();expected=idsOf(filteredAfter.threads);
  for(const id of hidden)assert.equal(expected.indexOf(id),filteredBefore.indexOf(id),'A hidden slot must not move');
  assert.deepEqual(desktop.writes.at(-1).payload.thread_ids,expected);assert.equal(expected.length,fixtures.length);
  assert.deepEqual(await a.locator('button.thread').evaluateAll(nodes=>nodes.map(node=>Number(node.dataset.threadNumber))),expected.flatMap((id,index)=>visible.includes(id)?[index+1]:[]));
  const selectedBeforeHidden=await a.evaluate(()=>selected);
  const hiddenNumber=expected.indexOf(hidden[0])+1;
  assert.equal(await a.evaluate(number=>{const event=new KeyboardEvent('keydown',{key:String(number),code:'Digit'+number,altKey:true,bubbles:true,cancelable:true});document.getElementById('prompt').dispatchEvent(event);return event.defaultPrevented;},hiddenNumber),false);
  assert.equal(await a.evaluate(()=>selected),selectedBeforeHidden);
  await a.locator('#search').fill('');
  for(const current of clients){
   await current.refresh();await numbered(current,expected);
   await current.page.keyboard.press('Alt+1');assert.equal(await current.page.evaluate(()=>selected),expected[0]);
   await current.page.keyboard.press('Alt+Shift+Digit0');assert.equal(await current.page.evaluate(()=>selected),expected[9]);
   await current.page.keyboard.press('Control+Shift+k');await current.page.locator('#thread-switcher-search').fill('10');
   assert.equal(await current.page.locator('#thread-switcher-results [role=option]').getAttribute('data-thread-id'),expected[9]);
   assert.equal(await current.page.locator('#thread-switcher-results .thread-number').textContent(),'10');await current.page.keyboard.press('Escape');
  }
  // A stale client must receive one CAS conflict, not silently replay its intent.
  const oldDesktop=expected.slice(),oldRevision=shared.listing().order_revision,staleRead=desktop.holdRead();
  await a.evaluate(()=>{void refresh();});await staleRead.started.promise;
  await native.move(expected[0],'Move down');await native.settle();
  expected=idsOf(shared.listing().threads);assert.equal(native.writes.at(-1).transport,'native');
  const beforeConflict=desktop.writes.length;
  await desktop.move(oldDesktop[0],'Move down');await a.waitForFunction(()=>!orderSaving);
  assert.equal(desktop.writes.length,beforeConflict+1);assert.equal(desktop.writes.at(-1).payload.revision,oldRevision);
  assert.deepEqual(await desktop.ids(),oldDesktop,'Conflict leaves the last confirmed client order intact');
  assert.match(await a.locator('#notice').textContent(),/Nothing retried/i);
  staleRead.release.resolve();await desktop.settle();
  assert.equal(desktop.writes.length,beforeConflict+1,'A stale read finishing must not cause a retry');
  await desktop.refresh();await numbered(desktop,expected);
  // A persistently incomplete provider is not a CAS conflict. Report its cause
  // on web/phone/native and retain confirmed order; normal polls never retry.
  for(const current of clients){
   current.control.discoveryComplete=true;await current.refresh();
   const before=current.writes.length,oldComplete=current.holdRead();
   await current.page.evaluate(()=>{void refresh();});await oldComplete.started.promise;
   current.control.discoveryIncomplete=true;current.control.discoveryComplete=false;
   await current.move(expected[0],'Move down');await current.page.waitForFunction(()=>!orderSaving);
   oldComplete.release.resolve();await current.settle();
   assert.equal(current.writes.length,before+1);await numbered(current,expected);
   assert.match(await current.page.locator('#notice').textContent(),/Herdr server is unreachable.*until discovery recovers.*Nothing retried/);
   assert.doesNotMatch(await current.page.locator('#notice').textContent(),/Thread order changed|Refresh before trying again/);
   const notice=current.page.locator('#notice'),reason=await notice.textContent();
   assert(await notice.isVisible());
   for(const complete of [false,false,undefined,'true']){
    current.control.discoveryComplete=complete;
    await current.refresh();await numbered(current,expected);
    assert(await notice.isVisible(),'Incomplete or unknown discovery must not hide the failure');
    assert.equal(await notice.textContent(),reason);
    assert.equal(current.writes.length,before+1,'Incomplete discovery never triggers a retry');
   }
   current.control.discoveryIncomplete=false;current.control.discoveryComplete=true;
   await current.refresh();assert.equal(await notice.textContent(),'','Confirmed recovery clears the order failure');
   assert.equal(current.writes.length,before+1,'Recovery must not replay the move');
  }
  // A pre-save GET completing after a successful POST must not restore old positions.
  const oldRead=desktop.holdRead();await a.evaluate(()=>{void refresh();});await oldRead.started.promise;
  await desktop.move(expected[1],'Move down');await a.waitForFunction(()=>!orderSaving);
  expected=idsOf(shared.listing().threads);await numbered(desktop,expected);
  oldRead.release.resolve();await desktop.settle();await numbered(desktop,expected);
  // Failed transport sends exactly one order POST; polls may refresh, never resend it.
  const beforeFailure=desktop.writes.length,failed=desktop.holdWrite(true);
  await desktop.move(expected[0],'Move down');await failed.started.promise;await desktop.settle();
  assert.equal(desktop.writes.length,beforeFailure+1);await numbered(desktop,expected);
  assert.match(await a.locator('#notice').textContent(),/Nothing retried/i);
  await desktop.refresh();assert.equal(desktop.writes.length,beforeFailure+1);
  // Filter, selection and revision changes invalidate an already-open menu snapshot.
  await desktop.menu(expected[0]).click();
  await a.evaluate(()=>{document.getElementById('search').value='alpha';document.getElementById('search').dispatchEvent(new Event('input',{bubbles:true}));});
  let beforeGuard=desktop.writes.length;
  await a.getByRole('menuitem',{name:'Move down',exact:true}).click();await desktop.settle();assert.equal(desktop.writes.length,beforeGuard);
  await a.locator('#search').fill('');await desktop.menu(expected[0]).click();
  await a.evaluate(id=>selectThread(id),expected[2]);await desktop.settle();
  await a.getByRole('menuitem',{name:'Move down',exact:true}).click();await desktop.settle();assert.equal(desktop.writes.length,beforeGuard);
  await native.refresh();await desktop.menu(expected[0]).click();await native.move(expected[0],'Move down');await native.settle();
  await desktop.refresh();
  assert.equal(await a.getByRole('menuitem',{name:'Move down',exact:true}).evaluate(node=>node===document.activeElement),true,'Polling must retain menu focus');
  // The open menu keeps old DOM rows. Neither numeric entry point may trust them.
  const selectionWithOldRows=await a.evaluate(()=>selected);
  assert.equal(await a.evaluate(()=>{const event=new KeyboardEvent('keydown',{key:'1',code:'Digit1',altKey:true,bubbles:true,cancelable:true});document.getElementById('prompt').dispatchEvent(event);return event.defaultPrevented;}),false);
  assert.equal(await a.evaluate(()=>selected),selectionWithOldRows);
  await a.keyboard.press('Control+Shift+k');await a.locator('#thread-switcher-search').fill('1');
  assert.equal(await a.locator('#thread-switcher-results [role=option]').getAttribute('data-thread-id'),expected[0],'Fixture must expose the old rendered number');
  await a.keyboard.press('Enter');assert.equal(await a.evaluate(()=>selected),selectionWithOldRows);
  assert.equal(await a.locator('#thread-switcher').isVisible(),true);
  assert.match(await a.locator('#thread-switcher-status').textContent(),/no longer available/);
  await a.keyboard.press('Escape');
  await a.getByRole('menuitem',{name:'Move down',exact:true}).click();await desktop.settle();assert.equal(desktop.writes.length,beforeGuard);
  expected=idsOf(shared.listing().threads);await numbered(desktop,expected);
  await desktop.menu(expected[0]).click();await a.keyboard.press('Escape');assert.deepEqual(await a.evaluate(()=>[document.activeElement.closest('.thread-row')?.dataset.threadId,document.activeElement.className]),[expected[0],'thread-actions']);
  // Removing a menu's source cannot recreate or move that identity.
  await desktop.menu(expected[1]).click();shared.replace(shared.listing().threads.filter(row=>row.id!==expected[1]));
  await desktop.refresh();beforeGuard=desktop.writes.length;await a.getByRole('menuitem',{name:'Move down',exact:true}).click();await desktop.settle();assert.equal(desktop.writes.length,beforeGuard);
  expected=idsOf(shared.listing().threads);await numbered(desktop,expected);
  // A drag survives unchanged polls, preserves selection, and confirms via the server.
  const beforeDrag=expected.slice(),selectedBeforeDrag=await a.evaluate(()=>selected);
  // Find and measure in one step: a poll between the two would replace the row.
  const box=selector=>a.evaluate(selector=>{const {x,y}=document.querySelector(selector).getBoundingClientRect();return{x,y};},selector);
  const sourceBox=await box('.thread-row[data-thread-id="'+expected[1]+'"] .thread-drag'),targetBox=await box('.thread-row[data-thread-id="'+expected[3]+'"]');
  await a.mouse.move(sourceBox.x+6,sourceBox.y+10);await a.mouse.down();await a.mouse.move(targetBox.x+70,targetBox.y+10,{steps:8});await desktop.refresh();await a.mouse.up();await desktop.settle();
  expected=idsOf(shared.listing().threads);assert.equal(expected[3],beforeDrag[1]);await numbered(desktop,expected);assert.equal(await a.evaluate(()=>selected),selectedBeforeDrag);
  // Existing visible history remains useful after context clear and a shared reorder.
  await a.locator('button.thread').first().click();await desktop.settle();
  desktop.control.messages=[];await desktop.refresh();assert.match(await a.locator('#messages').innerText(),/History before clear/);
  desktop.control.messages=[{id:'after-clear',role:'assistant',text:'Response in fresh context'}];await desktop.refresh();
  assert.match(await a.locator('#messages').innerText(),/History before clear/);assert.match(await a.locator('#messages').innerText(),/Response in fresh context/);
  // A canceled pointer gesture never sends an order mutation.
  const canceledSource=a.locator('.thread-row[data-thread-id="'+expected[1]+'"] .thread-drag'),cancelBox=await box('.thread-row[data-thread-id="'+expected[1]+'"] .thread-drag');
  beforeGuard=desktop.writes.length;await a.mouse.move(cancelBox.x+6,cancelBox.y+10);await a.mouse.down();
  await canceledSource.dispatchEvent('pointercancel',{pointerId:1});await a.mouse.up();await desktop.settle();assert.equal(desktop.writes.length,beforeGuard);
  // Native connection generations reject an old response even on the same host.
  await native.refresh();const oldNative=native.holdWrite();await native.move(expected[0],'Move down');await oldNative.started.promise;
  const other=registry(fixtures.slice().reverse());
  await native.page.locator('#disconnect-button').click();native.control.registry=other;
  await native.page.locator('#ssh-target').fill('host-a');await native.page.locator('#server-token').fill('fixture');await native.page.locator('#connect-button').click();
  await native.page.waitForFunction(()=>desktopConnected);
  const otherIds=idsOf(other.listing().threads);
  oldNative.release.resolve();await native.settle();
  const reconnectedIds=await native.ids();
  assert(reconnectedIds.length===0||JSON.stringify(reconnectedIds)===JSON.stringify(otherIds),'An old-generation save must not restore its positions after reconnect');
  await native.refresh();await numbered(native,otherIds);
  // An interaction captured under a different SSH scope cannot submit at all.
  const nativeBeforeScope=native.writes.length;
  await native.page.evaluate(()=>{const ids=visibleThreadIds();window.oldOrderInteraction={id:ids[0],ids,scope:scope(),revision:orderRevision,selected};});
  // Different SSH targets read their own server state, not per-host browser ordering.
  await native.page.locator('#disconnect-button').click();native.control.registry=shared;await native.connect('host-b');
  expected=idsOf(shared.listing().threads);await numbered(native,expected);
  assert.equal(await native.page.evaluate(()=>moveThread(window.oldOrderInteraction,window.oldOrderInteraction.ids[1])),false);
  assert.equal(native.writes.length,nativeBeforeScope);
  await phone.refresh();await phone.move(expected[1],'Move up');await phone.settle();
  expected=idsOf(shared.listing().threads);await numbered(phone,expected);
  assert.equal(await phone.page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await phone.page.evaluate(()=>document.documentElement.style.setProperty('--conversation-size','16px'));
  assert.equal(await phone.page.evaluate(()=>getComputedStyle(document.querySelector('.thread-number')).fontSize),'16px');
  for(const current of clients){
   assert.deepEqual(await current.localOrder(),current.initialLocalOrder,'Shared reorders must not create or rewrite local order preferences');
   assert.deepEqual(current.errors,[]);
   assert(current.calls.filter(call=>call.method&&call.method!=='GET').every(call=>call.method==='POST'&&call.path==='/api/thread-order'));
   assert(current.calls.filter(call=>call.command&& !['app_info','connect','disconnect','get_json'].includes(call.command)).every(call=>call.command==='reorder_threads'));
   await current.context.close();
  }
  console.log('PASS: shared server order across isolated web/phone/native clients, supplied-number sorting, CAS/no retry, non-optimistic saves, stale GET epoch and native generation guards, reload, filtered hidden slots, exact shortcuts/switcher labels, menu/drag focus, drafts/MRU/history, and phone layout');
 }finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
