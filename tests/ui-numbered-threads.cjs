'use strict';
// Synthetic browser/native sessions only. No live server, prompts or audio.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui');
const fixtures=Array.from({length:24},(_,i)=>({id:'number-'+(i+1),number:i+1,title:'Task '+(i+1),project:i%2?'/workspace/odd':'/workspace/even',server:'fixture',cli:'claude',status:'idle'}));
async function scenario(browser,base,native,mac=false){
 const page=await browser.newPage(),errors=[],mutations=[];
 let live=fixtures.map(thread=>({...thread})),revision='1'.repeat(32);
 page.on('pageerror',error=>errors.push(error.message));
 const read=url=>{const p=new URL(url,base).pathname;return p==='/api/health'?{status:'ok',server_version:'0.4.0',protocol_version:1}:p==='/api/threads'?{order_revision:revision,threads:live}:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[]}:{messages:[]};};
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Native dictation and voices are outside this fixture');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};assert.equal(command,'get_json');return read(args.path);});await page.addInitScript(mac=>{if(mac)Object.defineProperty(navigator,'platform',{value:'MacIntel'});window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}};},mac);}
 await page.route('**/api/**',route=>{if(route.request().method()!=='GET'){mutations.push(route.request().url());return route.abort();}return route.fulfill({json:read(route.request().url())});});
 await page.goto(base+'/#token=fixture');
 if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.locator('button.thread').first().click();await page.locator('#prompt').fill('Preserved first draft');
 const selected=()=>page.evaluate(()=>selected);
 for(let digit=0;digit<=9;digit++){
  await page.keyboard.press('Alt+Shift+Digit'+digit);
  assert.equal(await selected(),'number-'+(10+digit));
  assert.equal(await page.locator('#prompt').evaluate(n=>n===document.activeElement),true);
 }
 await page.locator('#prompt').fill('Preserved thread nineteen');
 await page.keyboard.press('Alt+Digit1');assert.equal(await page.locator('#prompt').inputValue(),'Preserved first draft');
 await page.keyboard.press('Alt+Shift+Digit9');assert.equal(await selected(),'number-19');assert.equal(await page.locator('#prompt').inputValue(),'Preserved thread nineteen');
 if(mac){await page.keyboard.press('Meta+Shift+Digit2');assert.equal(await selected(),'number-12');}
 // Ctrl+digits must remain unhandled, including shifted digits and on Mac.
 const fire=options=>page.evaluate(options=>{const event=new KeyboardEvent('keydown',{bubbles:true,cancelable:true,...options});document.getElementById('prompt').dispatchEvent(event);return event.defaultPrevented;},options);
 const preservedSelection=await selected(),preservedDraft=await page.locator('#prompt').inputValue();
 for(let digit=0;digit<=9;digit++)for(const shiftKey of [false,true]){
  assert.equal(await fire({key:String(digit),code:'Digit'+digit,ctrlKey:true,shiftKey}),false);
  assert.equal(await selected(),preservedSelection);
  assert.equal(await page.locator('#prompt').inputValue(),preservedDraft);
 }
 if(mac){assert.equal(await fire({key:'1',code:'Digit1',metaKey:true}),true);assert.equal(await selected(),'number-1');}
 for(let digit=1;digit<=9;digit++){
  assert.equal(await fire({key:String(digit),code:'Digit'+digit,altKey:true}),true);
  assert.equal(await selected(),'number-'+digit);
 }
 assert.match(await page.locator('button.thread').first().getAttribute('title'),/Alt\+1/);
 assert.doesNotMatch(await page.locator('button.thread').first().getAttribute('title'),/Ctrl\+/);
 // event.code identifies shifted top-row keys independent of localized key text.
 assert.equal(await fire({key:'!',code:'Digit1',altKey:true,shiftKey:true}),true);assert.equal(await selected(),'number-11');
 await fire({key:'@',code:'Digit2',altKey:true,shiftKey:true});assert.equal(await selected(),'number-12');
 await fire({key:'1',altKey:true,shiftKey:true});assert.equal(await selected(),'number-11');
 const before=await selected();
 for(const options of [{key:'#',code:'Digit3',altKey:true,shiftKey:true,isComposing:true},{key:'#',code:'Digit3',altKey:true,shiftKey:true,repeat:true},{key:'#',code:'Digit3',ctrlKey:true,altKey:true,shiftKey:true},{key:'#',code:'Digit3',ctrlKey:true,metaKey:true,shiftKey:true}]){
  await fire(options);assert.equal(await selected(),before);
 }
 await page.locator('#settings-trigger').click();await page.keyboard.press('Alt+Shift+Digit4');assert.equal(await selected(),before);
 await page.locator('#settings-tab-shortcuts').click();
 assert.equal(await page.locator('#keyboard-shortcuts').isVisible(),true);assert.match(await page.locator('#shortcuts-list').textContent(),/10-19/);
 await page.keyboard.press('Alt+Shift+Digit5');assert.equal(await selected(),before);
 await page.locator('#settings-close').click();
 await page.keyboard.press(mac?'Meta+Shift+k':'Control+Shift+k');await page.keyboard.press('Alt+Shift+Digit6');assert.equal(await selected(),before);await page.keyboard.press('Escape');
 await page.locator('#model-trigger').click();await page.keyboard.press('Alt+Shift+Digit7');assert.equal(await selected(),before);await page.keyboard.press('Escape');
 // Polling uses the server's current positions, not array order or browser order.
 live=fixtures.map((thread,index)=>({...thread,number:fixtures.length-index}));revision='2'.repeat(32);
 await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());
 assert.equal(await page.locator('button.thread').first().getAttribute('data-thread-id'),'number-24');
 assert.equal(await page.locator('button.thread').first().getAttribute('data-thread-number'),'1');
 assert.equal(await page.locator('.thread-number').first().textContent(),'1');
 await page.keyboard.press('Alt+Shift+Digit0');assert.equal(await selected(),'number-15');
 // Filtering preserves shared numbers, including gaps; hidden numbers do not retarget.
 await page.locator('#search').fill('odd');
 assert.equal(await page.locator('button.thread').first().getAttribute('data-thread-number'),'1');
 await page.keyboard.press('Alt+Shift+Digit1');assert.equal(await selected(),'number-14');
 const missingBefore=await selected();
 assert.equal(await fire({key:'@',code:'Digit2',altKey:true,shiftKey:true}),false);
 assert.equal(await fire({key:')',code:'Digit0',altKey:true,shiftKey:true}),false);
 assert.equal(await selected(),missingBefore);
 assert.deepEqual(errors,[]);assert.deepEqual(mutations,[]);await page.close();
 console.log('PASS: Alt+digits and Shift 10..19, Ctrl+digits untouched, shifted punctuation, Mac Cmd, drafts/focus, dialog/IME/repeat guards, shared current-position numbers and filtered gaps ('+(native?mac?'native Mac':'native Windows':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-numbers-'));const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,false);await scenario(browser,base,true);await scenario(browser,base,true,true);}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;});
