'use strict';
// Synthetic clock/transcript fixtures. No live agents, deletion or provider calls.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui');
const now=Date.parse('2026-06-10T12:00:00Z'),hour=3600000;
const exchange=(n,age=48)=>[{id:'u'+n,role:'user',timestamp:new Date(now-age*hour).toISOString(),text:'Prompt '+n},...Array.from({length:3},(_,i)=>({id:'a'+n+'-'+i,role:'assistant',timestamp:new Date(now-age*hour).toISOString(),text:'Response '+n+' part '+i}))];
async function scenario(browser,base,native){
 const page=await browser.newPage(),errors=[],mutations=[];let messages=[];
 for(let i=0;i<25;i++)messages.push(...exchange(i));
 messages.find(m=>m.id==='a2-2').timestamp=new Date(now-2*hour).toISOString();
 messages.find(m=>m.id==='u3').timestamp=new Date(now-24*hour).toISOString();
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(now=>{Date.now=()=>now;},now);
 const read=url=>{const p=new URL(url,base).pathname;if(p==='/api/health')return{status:'ok',server_version:'0.5.0',protocol_version:1};if(p==='/api/threads')return{threads:[{id:'retention',title:'Retention fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]};if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[]};if(p==='/api/models')return{options:[]};return{messages};};
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='app_info')return{version:'0.5.0',protocol_version:1};if(command==='connect')return{};assert.equal(command,'get_json');return read(args.path);});await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});}
 await page.route('**/api/**',route=>{if(route.request().method()!=='GET'){mutations.push(route.request().url());return route.abort();}return route.fulfill({json:read(route.request().url())});});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.locator('button.thread').click();await page.waitForFunction(()=>!busy&&document.querySelectorAll('#messages article').length>0);
 const ids=()=>page.evaluate(()=>[...visibleHistory.get(scope()+':'+selected).keys()]);
 let retained=await ids();assert.equal(retained.length,22*4);assert(retained.includes('u2')&&retained.includes('u3'));assert(!retained.includes('u0')&&!retained.includes('u1')&&!retained.includes('u4'));
 assert.equal(await page.locator('#messages article.user').count(),5);
 for(const count of [40,60,80,88]){
  await page.locator('#messages').evaluate(view=>{view.scrollTop=0;});
  await page.waitForFunction(n=>document.querySelectorAll('#messages article').length===n,count);
 }
 assert.equal(await page.locator('#messages article.user').count(),22);
 await page.locator('#prompt').fill('Unsent draft must remain');
 // Seed obsolete and protected readback entries, plus a delivery record.
 await page.evaluate(()=>{
  readSnapshots.set(selected,new Map([['a0-0','old'],['a5-0','kept']]));
  readPending.set(selected,new Map([['a0-0','old'],['a5-0','kept']]));
  readSpoken.set(selected+'a0-0','old');readSpoken.set(selected+'a5-0','kept');
  const record={request_id:'pending-retention',state:'unknown',text:'Unconfirmed fixture',startedAt:Date.now()};
  submissions.set(selected,record);save('submission',selected,record);
 });
 const refresh=async()=>{await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await page.waitForFunction(()=>!busy);};
 // Repeated legacy-server polls must not append expired records as newest.
 await refresh();await refresh();retained=await ids();assert.equal(retained.length,88);assert(!retained.includes('u0'));
 assert.equal(await page.evaluate(()=>readSpoken.has(selected+'a0-0')),false);
 assert.equal(await page.evaluate(()=>readSpoken.has(selected+'a5-0')),true);
 assert.equal(await page.evaluate(()=>readPending.get(selected)?.has('a0-0')||false),false);
 assert.equal(await page.locator('#prompt').inputValue(),'Unsent draft must remain');
 assert.equal(await page.evaluate(()=>saved('submission',selected).request_id),'pending-retention');
 // After one hour, exactly-24h old exchange falls out, while the latest20 old
 // exchanges and the older exchange with a recent answer still remain.
 await page.evaluate(now=>{Date.now=()=>now;},now+hour);
 await refresh();retained=await ids();assert.equal(retained.length,21*4);assert(!retained.includes('u3'));assert(retained.includes('u5'));
 // Many recent exchanges may exceed the old arbitrary 200-message cap.
 messages=[];for(let i=0;i<70;i++)messages.push(...exchange(100+i,1));
 await refresh();retained=await ids();assert(retained.length>=70*4);assert(retained.includes('u100'));
 assert(!retained.includes('u5'),'Old minimum follows latest20 prompts, not permanent pinned history');
 // Context clear leaves already viewed retained history; an empty poll is not deletion.
 messages=[];await refresh();assert((await ids()).includes('u100'));
 // Pure edge cases: floor counts prompts, keeps all response pieces, missing
 // timestamps don't make old exchanges recent, recent orphan answer is retained.
 const cases=await page.evaluate(({now,hour})=>{
  const rows=[];for(let i=0;i<25;i++)rows.push({id:'u'+i,role:'user',text:'p',timestamp:i<5?'invalid':undefined},{id:'a'+i,role:'assistant',text:'a'});
  const kept=retainRecentExchanges(rows,now);
  const orphan=retainRecentExchanges([{id:'orphan',role:'assistant',timestamp:new Date(now-hour).toISOString()},...rows],now);
  const cutoff=retainRecentExchanges([{id:'old',role:'user',timestamp:new Date(now-24*hour-1).toISOString()},...rows],now);
  const onlyAnswers=retainRecentExchanges(Array.from({length:25},(_,i)=>({id:'a'+i,role:'assistant',text:'a'})),now);
  return{users:kept.filter(m=>m.role==='user').map(m=>m.id),size:kept.length,orphan:orphan[0].id,expired:cutoff.some(m=>m.id==='old'),answers:onlyAnswers.length};
 },{now,hour});
 assert.deepEqual(cases,{users:Array.from({length:20},(_,i)=>'u'+(i+5)),size:40,orphan:'orphan',expired:false,answers:20});
 assert.deepEqual(errors,[]);assert.deepEqual(mutations,[]);await page.close();console.log('PASS: latest20 prompt exchanges at any age plus24h, whole answers, inclusive cutoff, repeat-poll defense, cache pruning and no state deletion ('+(native?'native bridge':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-retention-'));const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false);await scenario(browser,base,true);}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;});
