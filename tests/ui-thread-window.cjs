'use strict';
// Synthetic sessions only. No live server, voice, native CLI or network.
const assert = require('node:assert/strict');
const path = require('node:path');
const engines = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const engine = process.env.HARKEN_BROWSER || 'chromium';
assert(['chromium','webkit'].includes(engine));
const origin = 'https://fixture.invalid';
const threads = Array.from({length:16}, (_, i) => ({id:(i+1).toString(16).padStart(64,'0'), number:i+1,
  title:'Thread '+(i+1), cli:'claude', project:'/fixture', server:'fixture', status:'idle'}));
const key = n => threads[n-1].id;
const timestamp = new Date().toISOString();
function messages(n, count) {
  return Array.from({length:count}, (_, i) => ({id:`m${n}-${i}`, timestamp, role:i%2 ? 'assistant' : 'user',
    text:`Thread ${n} sample ${i}\n\n` + (i%2 ? '**Example**. A short answer.\n\n- Try this\n- Run tests\n\n'.repeat(12)+'Next: Run the local test.' : 'Question')}));
}
async function scenario(browser,width) {
  const page = await browser.newPage({viewport:{width,height:844},isMobile:width<600,hasTouch:width<600});
  const errors=[], unexpected=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{
    const interval=window.setInterval;
    window.setInterval=(fn,ms,...args)=>fn.name==='refresh'?0:interval(fn,ms,...args);
  });
  let held=null;
  function hold(endpoint) {
    let release,started;
    const wait=new Promise(resolve=>release=resolve), ready=new Promise(resolve=>started=resolve);
    held={endpoint,wait,started}; return {ready,release};
  }
  const large=messages(1,240), uneven=messages(12,42);
  uneven[22].role='assistant';
  await page.route('**/*',async route=>{
    const request=route.request(), url=new URL(request.url()), p=url.pathname;
    if(url.origin!==origin||request.method()!=='GET'){unexpected.push(p);return route.abort();}
    if(!p.startsWith('/api/')) {
      const name=p.slice(1)||'index.html';
      if(!/^(?:vendor\/)?[\w.-]+$/.test(name))return route.abort();
      return route.fulfill({path:path.resolve(__dirname,'../ui',name)});
    }
    if (held?.endpoint===p) {const gate=held;held=null;gate.started();await gate.wait;}
    const n=parseInt(url.searchParams.get('thread'),16);
    let json;
    switch(p){
      case '/api/health':json={server_version:'0.5.0',protocol_version:1};break;
      case '/api/threads':json={threads};break;
      case '/api/messages':json={messages:n===1?large:n===12?uneven:messages(n,4)};break;
      case '/api/submission':json={submission:null};break;
      case '/api/models':json={options:[]};break;
      case '/api/dictation/providers':json={providers:[]};break;
      default:unexpected.push(p);return route.abort();
    }
    return route.fulfill({json});
  });
  await page.goto(origin+'/#token=fixture');
  await page.waitForFunction(()=>threads.length===16&&!busy);
  const choose=n=>page.evaluate(id=>selectThread(id),key(n));
  const settled=n=>page.waitForFunction(id=>!busy&&selected===id&&statusReady.has(id),key(n),{timeout:4000});
  const visit=async n=>{await choose(n);await settled(n);};
  const ids=()=>page.locator('#messages article').evaluateAll(nodes=>nodes.map(node=>node.dataset.messageId));
  await visit(1);
  const initial=await ids();
  await page.locator('#prompt').fill('Keep draft');
  await visit(2);
  const warm=async()=>page.evaluate(id=>{
    const t=performance.now();selectThread(id);
    const view=document.getElementById('messages'), last=view.querySelector('[data-message-id="m1-239"]');
    const rect=last?.getBoundingClientRect(), box=view.getBoundingClientRect();
    return {ms:Math.round(performance.now()-t),shown:!!rect&&rect.top<box.bottom&&rect.bottom>box.top,
      count:view.querySelectorAll('article').length,blocked:document.getElementById('send-button').disabled&&!view.querySelector('.read-aloud:enabled')};
  },key(1));
  const samples=[];
  for(let i=0;i<3;i++){const result=await warm();assert(result.shown&&result.blocked);samples.push(result.ms);await settled(1);await visit(2);}
  for(let n=3;n<=10;n++)await visit(n);
  const listing=hold('/api/threads'), evicted=await warm();await listing.ready;
  assert.equal(await page.locator('#prompt').inputValue(),'Keep draft');
  listing.release();await settled(1);
  const old=hold('/api/messages');await page.evaluate(()=>{statusReady.delete(selected);void refresh();});await old.ready;
  await page.waitForFunction(()=>busy&&statusReady.has(selected));
  await choose(11);
  let independent=true;
  try {await settled(11);} catch {independent=false;} finally {old.release();}
  await settled(11);
  assert.deepEqual(await ids(),messages(11,4).map(m=>m.id));
  console.log(engine,width,'warm switch ms',samples,'initial',initial.length,'evicted shown',evicted.shown,'independent',independent);
  assert.equal(initial.length,20);assert.deepEqual(initial,large.slice(-20).map(m=>m.id));
  assert(evicted.shown&&evicted.blocked&&evicted.count===20);assert(independent);
  await visit(12);assert.deepEqual(await ids(),uneven.slice(20).map(m=>m.id),'Keep complete prompt and all response parts');
  await visit(1);assert.deepEqual(await ids(),initial);
  // Each prepend must leave the same element and text selection in place.
  for(let i=1;i<=11;i++){
    const delta=await page.evaluate(async()=>{
      const view=document.getElementById('messages'),first=view.querySelector('article');
      view.scrollTop=0;
      const sel=getSelection();sel.selectAllChildren(first.querySelector('.markdown'));const text=sel.toString();
      const top=first.getBoundingClientRect().top;
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
      return {delta:first.getBoundingClientRect().top-top,preserved:first.isConnected&&!!text&&sel.toString()===text};
    });
    assert(delta.preserved&&Math.abs(delta.delta)<=2,JSON.stringify(delta));
    assert.deepEqual(await ids(),large.slice(-20*(i+1)).map(m=>m.id));
    if(i===1){
      const before=await page.evaluate(()=>document.getElementById('messages').scrollTop);
      await page.evaluate(()=>refresh());
      assert.equal(await page.evaluate(()=>document.getElementById('messages').scrollTop),before);
      assert.deepEqual(await ids(),large.slice(-40).map(m=>m.id));
    }
  }
  await visit(2);await visit(1);assert.deepEqual(await ids(),initial);
  // A fresh message while reading an older batch must not cut off its first row.
  await page.locator('#messages').evaluate(view=>{view.scrollTop=0;});
  await page.waitForFunction(()=>document.querySelectorAll('#messages article').length===40);
  const position=await page.evaluate(()=>document.getElementById('messages').scrollTop);
  large.push(...messages(1,242).slice(-2));await page.evaluate(()=>refresh());
  assert.deepEqual(await ids(),large.slice(-42).map(m=>m.id));
  assert.equal(await page.evaluate(()=>document.getElementById('messages').scrollTop),position);
  // A previous connection or changed project is not eligible for warm display.
  await visit(2);
  const isolated=await page.evaluate(id=>{
    const thread=threads.find(t=>t.id===id), view=document.getElementById('messages');
    const before=view.textContent;
    showCachedConversation({...thread,project:'/different'});
    connectionGeneration++;showCachedConversation(thread);
    return before===view.textContent;
  },key(1));
  assert(isolated);
  assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
  await page.close();console.log('PASS:',engine,width,'16 threads, complete pages, scroll anchor, retained draft, no stale actions');
}
(async()=>{const browser=await engines[engine].launch({headless:true});try{
  for(const width of [390,320,430,1280])await scenario(browser,width);
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
