'use strict';
// Long synthetic conversations only; no live sessions, audio, or mutations.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui');
const fixtures=Array.from({length:12},(_,i)=>({id:'scroll-'+i,number:i+1,title:'Scroll fixture '+i,project:'/workspace/example',server:'fixture',cli:'claude',status:'idle'}));
async function scenario(browser,base,native,mobile=false){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],mutations=[];
 let revision=0;
 page.on('pageerror',error=>errors.push(error.message));
 const read=url=>{
  const parsed=new URL(url,base),p=parsed.pathname;
  if(p==='/api/health')return{status:'ok',server_version:'0.5.0',protocol_version:1};
  if(p==='/api/threads')return{order_revision:'1'.repeat(32),threads:fixtures};
  if(p==='/api/submission')return{submission:null};
  if(p==='/api/dictation/providers')return{providers:[{id:'local',configured:true,local:true,has_cost:false,model:'Test'}]};
  if(p==='/api/models')return{options:[]};
  assert.equal(p,'/api/messages');
  const id=parsed.searchParams.get('thread');
  return{messages:Array.from({length:40},(_,i)=>({id:id+'-message-'+i,role:i%2?'assistant':'user',text:'Thread '+id+' message '+i+'\n\n'+('Synthetic conversation text for scroll testing. '.repeat(50))+(i===39?'\n\nLatest response revision '+revision:'')}))};
 };
 if(native){
  await page.exposeFunction('fixtureInvoke',async(command,args)=>{
   if(command==='app_info')return{version:'0.5.0',protocol_version:1};
   if(command==='connect')return{};
   assert.equal(command,'get_json');return read(args.path);
  });
  await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});
 }
 await page.route('**/api/**',route=>{
  if(route.request().method()!=='GET'){mutations.push(route.request().url());return route.abort();}
  return route.fulfill({json:read(route.request().url())});
 });
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.locator('button.thread').first().waitFor({state:'attached'});
 // Measure at DOM-commit time, before the first animation frame can conceal a
 // top-to-bottom smooth scroll. Every long-thread replacement must land at bottom.
 await page.evaluate(()=>{
  window.scrollCommits=[];
  new MutationObserver(()=>{
   const view=document.getElementById('messages');
   if(view.querySelectorAll('article').length===20)window.scrollCommits.push({thread:selected,gap:view.scrollHeight-view.clientHeight-view.scrollTop,follow:followConversation});
  }).observe(document.getElementById('messages'),{childList:true});
 });
 async function choose(index){
  await page.waitForFunction(()=>!busy);
  if(mobile)await page.locator('#sidebar-toggle').click();
  await page.locator('button.thread').nth(index).click();
  await page.waitForFunction(id=>!busy&&selected===id&&document.getElementById('messages').textContent.includes('Thread '+id+' message 39'),fixtures[index].id);
 }
 const metrics=()=>page.evaluate(()=>{
  const view=document.getElementById('messages');
  return{gap:view.scrollHeight-view.clientHeight-view.scrollTop,top:view.scrollTop,height:view.scrollHeight,follow:followConversation,behavior:getComputedStyle(view).scrollBehavior};
 });
 for(const index of [0,1,10,0]){
  await choose(index);
  const state=await metrics();
  assert.equal(state.behavior,'auto','Thread loading must not inherit smooth animation');
  assert(state.height>10000,'Fixture must exercise a long conversation');
  assert(state.gap<=2,JSON.stringify(state));
  const commit=await page.evaluate(()=>window.scrollCommits.at(-1));
  assert(commit.gap<=2,'New thread must be positioned before paint: '+JSON.stringify(commit));
  assert.equal(state.follow,true);
 }
 if(mobile){
  // A transient layout change can move the text and snap back before refresh resolves.
  await page.waitForFunction(()=>!busy && dictProvider()?.id==='local');
  for(const bottom of [true,false]){
   const positions=await page.evaluate(async bottom=>{
    const view=document.getElementById('messages'), wrap=document.querySelector('.composer-wrap');
    view.scrollTop=bottom?view.scrollHeight:2400;
    const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
    await frame();await frame();
    const top=node=>node.getBoundingClientRect().top;
    const anchor=[...view.querySelectorAll('.markdown')].find(node=>node.getBoundingClientRect().bottom>top(view));
    const positions=new Set();
    let sampling=true;
    function sample(){
     positions.add([top(anchor),view.scrollTop,view.clientHeight,followConversation].join(':'));
     if(sampling)requestAnimationFrame(sample);
    }
    sample();
    for(let i=0;i<3;i++){await refresh();await frame();await frame();}
    sampling=false;
    // No provider row or reserved blank space above the idle composer.
    const gap=top(wrap.querySelector('.composer'))-top(wrap)-parseFloat(getComputedStyle(wrap).paddingTop);
    return {states:[...positions],gap,follow:followConversation};
   },bottom);
   assert.equal(positions.states.length,1,JSON.stringify(positions));
   assert.equal(positions.follow,bottom);
   assert.equal(positions.gap,0,'No idle notice space');
  }
  await page.evaluate(()=>{const view=document.getElementById('messages');view.scrollTop=view.scrollHeight;view.dispatchEvent(new Event('scroll'));});
 }
 await page.locator('#prompt').fill('Keep this local draft');
 // Keyboard switching must take the same instant path.
 await page.keyboard.press('Alt+Shift+Digit1');
 await page.waitForFunction(()=>!busy&&selected==='scroll-10'&&document.querySelectorAll('#messages article').length===20&&visibleHistory.get(scope()+':'+selected).size===40);
 assert((await metrics()).gap<=2);
 await page.keyboard.press('Alt+q');
 await page.waitForFunction(()=>!busy&&selected==='scroll-0'&&document.querySelectorAll('#messages article').length===20&&visibleHistory.get(scope()+':'+selected).size===40);
 assert.equal(await page.locator('#prompt').inputValue(),'Keep this local draft');
 assert((await metrics()).gap<=2);
 // Background refresh must preserve a user's scrollback instead of snapping down.
 await page.evaluate(()=>{
  const view=document.getElementById('messages');view.scrollTop=2400;
  view.dispatchEvent(new Event('scroll'));
 });
 const before=await metrics();assert.equal(before.follow,false);
 revision++;
 await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 const after=await metrics();assert(Math.abs(after.top-before.top)<=2);assert.equal(after.follow,false);
 // Returning to the bottom resumes following new responses without animation.
 await page.evaluate(()=>{
  const view=document.getElementById('messages');view.scrollTop=view.scrollHeight;
  view.dispatchEvent(new Event('scroll'));
 });
 revision++;
 await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert((await metrics()).gap<=2);assert.equal((await metrics()).follow,true);
 // A composer frame scheduled in one thread must not move another thread after
 // a selection change. A user scroll before that frame should also be respected.
 await page.evaluate(async()=>{
  composer();selectThread('scroll-1');
  await new Promise(resolve=>requestAnimationFrame(resolve));
 });
 await page.waitForFunction(()=>!busy&&selected==='scroll-1'&&document.getElementById('messages').textContent.includes('Thread scroll-1 message 39'));
 assert((await metrics()).gap<=2);
 assert.deepEqual(errors,[]);assert.deepEqual(mutations,[]);
 await page.close();console.log('PASS: instant long-thread positioning before paint, keyboard/MRU switches, scrollback preservation and auto-follow ('+(native?'native bridge':mobile?'mobile':'browser')+')');
}
(async()=>{
 const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-scroll-'));
 const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false);await scenario(browser,base,false,true);await scenario(browser,base,true);}
 finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;});
