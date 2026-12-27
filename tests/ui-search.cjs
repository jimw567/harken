'use strict';
// Synthetic browser/native search fixtures only. Never reads a real transcript.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),a='a'.repeat(64),b='b'.repeat(64);
async function scenario(browser,base,native,mobile){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],mutations=[],requests=[];
 let incomplete=false,stale=false,delayed=false,release=null,multiple=false,mismatch=false;
 const fixtures=[{id:a,number:1,title:'Alpha fixture',project:'/workspace/alpha',server:'fixture',cli:'claude',status:'idle'},{id:b,number:2,title:'Beta fixture',project:'/workspace/beta',server:'fixture',cli:'claude',status:'done'}];
 let orderRevision='1'.repeat(32);
 const result={thread:b,message_id:'old-answer',role:'assistant',timestamp:'2000-01-01T00:00:00Z',excerpt:'An older response about keyboard focus, safely outside retained history.',match_token:'signed-fixture'};
 async function read(url){
  const parsed=new URL(url,base),p=parsed.pathname;requests.push(p);
  if(p==='/api/health')return{status:'ok',server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{order_revision:orderRevision,threads:fixtures};
  if(p==='/api/submission')return{submission:null};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/models')return{options:[]};
  if(p==='/api/messages')return parsed.searchParams.has('revision')?{unchanged:true,revision:'a'.repeat(64)}:{revision:'a'.repeat(64),messages:[{id:'current',role:'user',text:'Current retained prompt'}]};
  if(p==='/api/search'){
   if(delayed)await new Promise(resolve=>release=resolve);
   const query=parsed.searchParams.get('q'),offset=Number(parsed.searchParams.get('offset'));
   return{results:multiple?[{...result,thread:a,message_id:'alpha-answer',match_token:'alpha-match'},{...result}]:[{...result,excerpt:'Older \x1b[31m'+query+'\x1b[0m response <img src=x onerror=alert(1)>',message_id:offset?'second-answer':'old-answer'}],next_offset:offset?null:20,coverage:{complete:!incomplete,scanned_sessions:incomplete?1:2,total_sessions:2,skipped_sessions:incomplete?1:0,detail:incomplete?'One current transcript exceeded the scan limit.':'Searched 2 authorized live-session transcripts.'}};
  }
  if(p==='/api/search/exchange'){
   assert(['signed-fixture','alpha-match'].includes(parsed.searchParams.get('token')));
   if(delayed)await new Promise(resolve=>release=resolve);
   if(stale){const error=new Error(native?'Harken server returned HTTP 410 while requesting /api/search/exchange.':'Expired match token');error.status=410;throw error;}
   return{thread:mismatch?a:parsed.searchParams.get('token')==='alpha-match'?a:b,match_id:parsed.searchParams.get('token')==='alpha-match'?'alpha-answer':'old-answer',bounded:false,messages:[{id:'old-prompt',role:'user',timestamp:'2000-01-01T00:00:00Z',text:'Please fix keyboard focus.'},{id:'old-answer',role:'assistant',timestamp:'2000-01-01T00:00:00Z',text:'The \x1b[32mkeyboard focus\x1b[0m fix is <img src=x onerror=alert(1)> plain text.\r\n\tcode\x00'}]};
  }
  throw Error('Unexpected route '+p);
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};assert.equal(command,'get_json');return read(args.path);});await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});}
 await page.route('**/api/**',async route=>{
  if(route.request().method()!=='GET'){mutations.push(route.request().url());return route.abort();}
  try{return await route.fulfill({json:await read(route.request().url())});}
  catch(error){return route.fulfill({status:error.status||503,json:{error:error.message}});}
 });
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 if(mobile)await page.locator('#sidebar-toggle').click();
 await page.locator('button.thread').first().click();await page.waitForFunction(()=>!busy&&document.querySelector('#messages article'));
 await page.locator('#prompt').fill('Unsent draft');
 await page.evaluate(async()=>{await refresh();});
 assert.equal(await page.locator('#messages article').count(),1,'Unchanged polling keeps the selected transcript');
 const historyBefore=await page.evaluate(()=>JSON.stringify([...visibleHistory]));
 const initial=await page.evaluate(()=>selected);
 assert.equal(await page.locator('#conversation-search-trigger svg circle').count(),1,'Only conversation search uses a magnifier');
 assert.equal(await page.locator('#thread-switcher-trigger').count(),0,'Thread switching remains keyboard-only in the header');
 assert.deepEqual(await page.locator('.top-actions button:visible').evaluateAll(nodes=>nodes.map(node=>node.id)),['project-files-toggle','conversation-search-trigger','settings-trigger']);
 await page.locator('#conversation-search-trigger').click();
 assert.equal(await page.locator('#conversation-query').evaluate(node=>node===document.activeElement),true);
 await page.locator('#conversation-query').fill('keyboard focus');await page.locator('#conversation-query').press('Enter');
 await page.locator('.conversation-result').waitFor();
 assert.match(await page.locator('#conversation-search-status').textContent(),/2 authorized/);
 assert.match(await page.locator('.conversation-result strong').textContent(),/2\. Beta fixture/);
 // A different client reorders the server list: fresh headings use its new number.
 fixtures[0].number=2;fixtures[1].number=1;orderRevision='2'.repeat(32);
 await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 await page.locator('#conversation-query').press('Enter');await page.waitForFunction(()=>!conversationSearchAbort);
 assert.match(await page.locator('.conversation-result strong').textContent(),/1\. Beta fixture/);
 assert.equal(await page.locator('.conversation-result mark').textContent(),'keyboard focus');
 assert.equal(await page.locator('#conversation-results img').count(),0);
 assert.equal(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/.test(await page.locator('#conversation-results').textContent()),false);
 assert.equal((await page.locator('#conversation-results').textContent()).includes('[31m'),false);
 assert.equal(await page.locator('#conversation-next').isVisible(),true);
 await page.locator('#conversation-next').click();await page.waitForFunction(()=>!conversationSearchAbort);
 assert.equal(await page.locator('#conversation-next').isVisible(),false);assert.equal(await page.locator('#conversation-prev').isVisible(),true);
 await page.locator('#conversation-prev').click();await page.waitForFunction(()=>!conversationSearchAbort);
 await page.locator('.conversation-result').click();
 await page.locator('#search-exchange').waitFor();
 assert.match(await page.locator('#search-exchange-notice').textContent(),/Temporary.*Not restored/);
 assert.equal(await page.locator('#search-exchange article').count(),2);
 assert.equal(await page.locator('#search-exchange .read-aloud').count(),0);
 assert.equal(await page.locator('#search-exchange img').count(),0);
 const exchangeText=await page.locator('#search-exchange-messages').textContent();
 assert.equal(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/.test(exchangeText),false);
 assert.equal(exchangeText.includes('[32m'),false);assert.match(exchangeText,/plain text\.\n\tcode/);
 assert.equal(await page.evaluate(()=>selected),initial);
 assert.equal(await page.locator('#prompt').inputValue(),'Unsent draft');
 assert.equal(await page.evaluate(()=>JSON.stringify([...visibleHistory])),historyBefore);
 assert.equal(await page.evaluate(()=>speaking),false);
 await page.locator('#search-exchange-close').click();
 assert.equal(await page.locator('#search-exchange-messages').textContent(),'');
 stale=true;await page.locator('.conversation-result').click();await page.waitForFunction(()=>!conversationSearchAbort);
 assert.equal(await page.locator('#search-exchange').isVisible(),false);
 assert.match(await page.locator('#conversation-search-status').textContent(),/unavailable|search again/i);
 stale=false;incomplete=true;
 await page.locator('#conversation-query').press('Enter');await page.waitForFunction(()=>!conversationSearchAbort);
 assert.match(await page.locator('#conversation-search-status').textContent(),/Search incomplete:.*scan limit/);
 if(mobile){assert(await page.locator('#conversation-search').evaluate(node=>node.scrollWidth<=node.clientWidth&&node.getBoundingClientRect().right<=innerWidth-15));assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);}
 // Close releases result content; keyboard opens the same dialog. Browser Find
 // and other open dialogs keep their shortcuts; cancellation rejects late data.
 await page.keyboard.press('Escape');
 await page.waitForFunction(()=>document.getElementById('conversation-results').childElementCount===0);
 assert.equal(await page.locator('#conversation-query').inputValue(),'');
 await page.locator('#prompt').focus();await page.keyboard.press('Control+Shift+f');
 assert.equal(await page.locator('#conversation-search').isVisible(),true);
 delayed=true;await page.locator('#conversation-query').fill('late result');await page.locator('#conversation-query').press('Enter');
 while(!release)await new Promise(resolve=>setTimeout(resolve,10));
 await page.locator('#conversation-search-cancel').click();
 assert.match(await page.locator('#conversation-search-status').textContent(),/canceled/);
 release();delayed=false;await page.waitForTimeout(100);
 assert.equal(await page.locator('.conversation-result').count(),0);
 await page.keyboard.press('Escape');await page.locator('#settings-trigger').click();await page.keyboard.press('Control+Shift+f');
 assert.equal(await page.locator('#conversation-search').isVisible(),false);await page.locator('#settings-close').click();
 assert.equal(await page.evaluate(()=>{const event=new KeyboardEvent('keydown',{key:'f',ctrlKey:true,bubbles:true,cancelable:true});document.getElementById('prompt').dispatchEvent(event);return event.defaultPrevented;}),false);
 // Explicit switch actions are per matching thread, independent of selected A.
 multiple=true;await page.locator('#conversation-search-trigger').click();
 const search=async()=>{await page.locator('#conversation-query').fill('keyboard focus');await page.locator('#conversation-query').press('Enter');await page.waitForFunction(()=>!conversationSearchAbort);};
 await search();assert.equal(await page.locator('.conversation-result-switch').count(),2);
 assert.equal(await page.evaluate(()=>selected),a);
 const betaSwitch=()=>page.locator('.conversation-result-row[data-thread-id="'+b+'"] .conversation-result-switch');
 mismatch=true;await betaSwitch().click();await page.waitForFunction(()=>!conversationSearchAbort);
 assert.equal(await page.evaluate(()=>selected),a);assert.equal(await page.locator('#conversation-search').isVisible(),true);assert.match(await page.locator('#conversation-search-status').textContent(),/Could not switch/);mismatch=false;
 stale=true;await betaSwitch().click();await page.waitForFunction(()=>!conversationSearchAbort);
 assert.equal(await page.evaluate(()=>selected),a);assert.equal(await page.locator('#conversation-search').isVisible(),true);stale=false;
 await betaSwitch().click();await page.waitForFunction(b=>selected===b&&!conversationSearch.open,b);await page.waitForFunction(()=>!busy);
 assert.equal(await page.locator('#title').textContent(),'Beta fixture');assert.equal(await page.locator('#conversation-results').textContent(),'');
 assert.equal(await page.evaluate(()=>drafts.get('a'.repeat(64))),'Unsent draft');
 if(mobile)assert.notEqual(await page.evaluate(()=>document.activeElement.id),'prompt');
 await page.locator('#prompt').fill('Beta draft');await page.locator('#conversation-search-trigger').click();await search();
 await page.locator('.conversation-result-row[data-thread-id="'+a+'"] .conversation-result-switch').click();await page.waitForFunction(a=>selected===a&&!conversationSearch.open,a);await page.waitForFunction(()=>!busy);
 assert.equal(await page.locator('#prompt').inputValue(),'Unsent draft');assert.equal(await page.evaluate(()=>drafts.get('b'.repeat(64))),'Beta draft');
 // Disappeared destinations and canceled late verification never retarget by number.
 await page.locator('#conversation-search-trigger').click();await search();
 await page.evaluate(b=>{threads=threads.filter(thread=>thread.id!==b);},b);await betaSwitch().click();await page.waitForFunction(()=>!conversationSearchAbort);
 assert.equal(await page.evaluate(()=>selected),a);assert.equal(await page.locator('#conversation-search').isVisible(),true);
 await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());await search();
 delayed=true;release=null;await betaSwitch().click();while(!release)await new Promise(resolve=>setTimeout(resolve,5));
 await page.locator('#conversation-search-close').click();release();delayed=false;await page.waitForTimeout(50);
 assert.equal(await page.evaluate(()=>selected),a);assert.equal(await page.locator('#conversation-search').isVisible(),false);
 // An intervening navigation invalidates verification rather than switching later.
 await page.locator('#conversation-search-trigger').click();await search();delayed=true;release=null;
 await betaSwitch().click();while(!release)await new Promise(resolve=>setTimeout(resolve,5));
 await page.evaluate(a=>selectThread(a),a);release();delayed=false;await page.waitForTimeout(50);
 assert.equal(await page.evaluate(()=>selected),a);assert.equal(await page.locator('#conversation-search').isVisible(),true);await page.locator('#conversation-search-close').click();
 assert.deepEqual(mutations,[]);assert.deepEqual(errors,[]);assert(requests.includes('/api/search/exchange'));
 await page.close();console.log('PASS: active-conversation search, highlights/paging, temporary old exchange isolation, multi-thread explicit switching/drafts, stale/mismatched/disappeared/canceled target guards ('+(native?'native bridge':mobile?'mobile':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','code-viewer.js','style.css','vendor/marked.js','vendor/purify.js','vendor/highlight.min.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-search-'));const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false,false);await scenario(browser,base,false,true);await scenario(browser,base,true,false);}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;});
