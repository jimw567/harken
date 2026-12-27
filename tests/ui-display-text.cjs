'use strict';
// Synthetic transcript responses only; never sends to or reads a live session.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),thread='a'.repeat(64);
const cases=JSON.parse(fs.readFileSync(path.join(__dirname,'display-text-cases.json'),'utf8'));
const controls=/[\x00-\x08\x0b-\x1f\x7f-\x9f]/;
async function scenario(browser,base,native,mobile){
 const page=await browser.newPage({viewport:mobile?{width:390,height:844}:{width:1280,height:900}}),errors=[],mutations=[];
 page.on('pageerror',error=>errors.push(error.message));
 const colored='\x1b[2mCompacted\x1b[22m\r\n\tNormal output.';
 const code='\x1b[31mprintf "hello"\x1b[0m\r\n\tvalue = 2\x00';
 let answer=colored+'\n\n```sh\n'+code+'\n```',messages=[];
 const response=url=>{
  const p=new URL(url,base).pathname;
  if(p==='/api/health')return{status:'ok',server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{threads:[{id:thread,title:'Display fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'}]};
  if(p==='/api/submission')return{submission:null};
  if(p==='/api/dictation/providers')return{providers:[]};
  if(p==='/api/models')return{options:[]};
  return{messages:[{id:'prompt',role:'user',text:'Question'},{id:'answer',role:'assistant',text:answer},...messages],activity:{id:'activity',text:colored}};
 };
 if(native){
  await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');
   if(command==='app_info')return{version:'0.4.0',protocol_version:1};
   if(command==='connect')return{};
   if(command==='get_json')return response(args.path);
   mutations.push(command);throw Error('Unexpected mutation');
  });
  await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};});
 }
 await page.addInitScript(()=>{window.copied=[];Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>window.copied.push(text)}});});
 await page.route('**/api/**',route=>{
  if(route.request().method()!=='GET'){mutations.push(route.request().url());return route.abort();}
  return route.fulfill({json:response(route.request().url())});
 });
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 if(mobile)await page.locator('#sidebar-toggle').click();
 await page.locator('button.thread').first().click();
 await page.locator('#messages article.assistant pre').waitFor();
 const markdown=page.locator('#messages article.assistant .markdown');
 assert.equal(controls.test(await markdown.textContent()),false);
 assert.match(await markdown.textContent(),/Compacted/);
 assert.equal((await markdown.textContent()).includes('[22m'),false);
 await page.locator('#messages .code-bar button').filter({hasText:/^Copy$/}).click();
 const copied=await page.evaluate(()=>window.copied.at(-1));
 assert.equal(copied,'printf "hello"\n\tvalue = 2\n');
 assert.equal(await page.evaluate(text=>promptRejection(text),copied),null,'Code Copy passes existing control guard');
 const selection=await markdown.evaluate(node=>{const range=document.createRange();range.selectNodeContents(node);const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);return selection.toString();});
 assert.equal(controls.test(selection),false,'Ordinary text selection has no invisible controls');
 await page.locator('#prompt').fill(selection);
 assert.equal(await page.evaluate(()=>promptRejection(document.getElementById('prompt').value)),null);
 assert.equal(await page.evaluate(text=>/\x1b|\[22m|\r/.test(messageSpeech({text})),answer),false,'Read-aloud receives clean output');
 assert.equal(await page.evaluate(()=>/[\x00-\x08\x0b-\x1f\x7f-\x9f]/.test(latestActivities.get(selected).text)),false);
 for(const fixture of cases){
  const result=await page.evaluate(text=>{const clean=displayText(text);return[clean,displayText(clean),normalizeTranscriptMessage({role:'assistant',text}).text];},fixture.input);
  assert.deepEqual(result,[fixture.output,fixture.output,fixture.output],fixture.name);
 }
 // Paste transport cleanup is user-display-only; raw records and ordinary
 // examples, malformed wrappers, assistant text, and nested content stay intact.
 const pasteChecks=await page.evaluate(()=>{
  const wrap=(body,id='fixture')=>'<pasted_content id="'+id+'">\n'+body+'\n</pasted_content id="'+id+'">';
  const body='Address reviewer comments on my PR https://forge.example/team/project/pull/42.\n\nKeep **Markdown** and <img src=x onerror="window.pasteInjected=true"> literal.';
  const text=wrap(body),user={id:'fixture-user',role:'user',text},assistant={role:'assistant',text};
  const invalid=['Example: '+text,'```xml\n'+text+'\n```',text+'\nAfter',text.replace('</pasted_content id="fixture">','</pasted_content id="other">'),text.slice(0,-1),'<pasted_content id="fixture">one line</pasted_content id="fixture">'];
  const source=JSON.stringify(user);
  const slash={role:'user',text:wrap('/clear')};
  const node=document.createElement('div');node.append(renderMarkdown(transcriptDisplayText(user)));
  return{body,display:transcriptDisplayText(user),rawUnchanged:JSON.stringify(user)===source,
   assistant:transcriptDisplayText(assistant)===text,invalid:invalid.every(text=>transcriptDisplayText({role:'user',text})===text),
   nested:transcriptDisplayText({role:'user',text:wrap(wrap('Nested content','inner'),'outer')}),
   slash:[transcriptDisplayText(slash),normalizeTranscriptMessage(slash).role,normalizeTranscriptMessage(slash).kind||null],
   html:node.querySelectorAll('img,script,pasted_content').length,visible:node.textContent};
 });
 assert.equal(pasteChecks.display,pasteChecks.body);assert.equal(pasteChecks.rawUnchanged,true);
 assert.equal(pasteChecks.assistant,true);assert.equal(pasteChecks.invalid,true);
 assert.match(pasteChecks.nested,/^<pasted_content id="inner">/,'Unwrap only one transport layer');
 assert.deepEqual(pasteChecks.slash,['/clear','user',null],'Display cleanup never executes/classifies pasted slash text');
 assert.equal(pasteChecks.html,0);assert.match(pasteChecks.visible,/Address reviewer comments/);
 assert.equal(await page.evaluate(()=>Boolean(window.pasteInjected)),false);
 // Rendered HTML entities must not reintroduce controls after source cleanup.
 const entity=await page.evaluate(()=>{const node=document.createElement('div');node.append(renderMarkdown('&#27;[31mRed&#27;[0m &#3;safe <script>alert(1)</script>'));return{text:node.textContent,scripts:node.querySelectorAll('script').length};});
 assert.equal(controls.test(entity.text),false);assert.match(entity.text,/Red/);assert.equal(entity.scripts,0);
 // Repair already-cached legacy text and replace a partial sequence on repoll.
 await page.waitForFunction(()=>!busy);
 await page.evaluate(()=>visibleHistory.get(scope()+':'+selected).set('cached',{id:'cached',role:'assistant',text:'Cached \x1b[32manswer\x1b[0m'}));
 answer='Answer\x1b[38;2;';messages=[{id:'empty',role:'assistant',text:'\x1b[0m\x00'}];
 await page.evaluate(()=>refresh());
 assert.equal((await page.locator('#messages [data-message-id=answer] .markdown').textContent()).trimEnd(),'Answer');
 assert.equal((await page.locator('#messages [data-message-id=cached] .markdown').textContent()).trimEnd(),'Cached answer');
 assert.equal(await page.locator('#messages [data-message-id=empty]').count(),0);
 answer='Answer\x1b[38;2;1;2;3m complete\x1b[0m';
 await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert.equal((await page.locator('#messages [data-message-id=answer] .markdown').textContent()).trimEnd(),'Answer complete');
 assert.match(await page.locator('#prompt').inputValue(),/Compacted/,'Refresh preserves the pasted draft');
 assert.deepEqual(mutations,[]);assert.deepEqual(errors,[]);
 await page.close();console.log('PASS: terminal cleanup, safe Copy/selection/readback, cached and streaming output ('+(native?'native bridge':mobile?'mobile':'browser')+')');
}
(async()=>{
 const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-display-'));
 const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false,false);await scenario(browser,base,false,true);await scenario(browser,base,true,false);}
 finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;});
