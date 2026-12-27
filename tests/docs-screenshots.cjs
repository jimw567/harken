'use strict';
// Public documentation capture. ALL sessions, text, models and media are synthetic.
// No live Harken/Herdr server, credentials, device, provider or external URL is used.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui');
assert(process.env.SCREENSHOT_DIR,'Set SCREENSHOT_DIR to a fresh scratch directory; inspect captures before replacing docs images');
assert(process.env.DOCS_CAPTURE_REPORT_DIR,'Set DOCS_CAPTURE_REPORT_DIR to retain capture evidence');
const output=path.resolve(process.env.SCREENSHOT_DIR);
const version=JSON.parse(fs.readFileSync(path.resolve(__dirname,'../package.json'))).version;
const threads=[
 {id:'a'.repeat(64),title:'Polish the welcome screen',project:'/workspace/atlas',server:'demo-host',cli:'claude',status:'idle'},
 {id:'b'.repeat(64),title:'Review keyboard navigation',project:'/workspace/atlas',server:'demo-host',cli:'claude',status:'working'},
 {id:'c'.repeat(64),title:'Add connection recovery tests',project:'/workspace/beacon',server:'demo-host',cli:'codex',status:'idle',capabilities:{structured_messages:true,search:true,readback:true}},
 {id:'d'.repeat(64),title:'Improve the settings layout',project:'/workspace/beacon',server:'demo-host',cli:'claude',status:'idle'},
 {id:'e'.repeat(64),title:'Write the getting-started guide',project:'/workspace/atlas',server:'demo-host',cli:'claude',status:'idle'}
];
threads.forEach((thread,index)=>{thread.number=index+1;});
threads[1].unread_response=true;threads[1].unread_response_recent=true;
threads[3].quiet=true;threads[3].unread_response=true;threads[3].unread_response_recent=false;
// Keep the example report fresh without changing the displayed date on every run.
const checked=Date.parse('2026-12-23T12:00:00Z');
function readiness(head,eligible){
 return {head_sha:head,base_ref:'main',base_sha:'b'.repeat(40),state:eligible?'ELIGIBLE':'BLOCKED',
  checked_at:new Date(checked).toISOString(),expires_at:new Date(checked+600000).toISOString(),
  policy_sha256:'a'.repeat(64),evidence_sha256:head[0].repeat(64),executor:{state:'SUPPORTED',reasons:[]},
  required_approvals:2,qualifying_approvals:eligible?2:1,conversation_required:true,unresolved:0,
  reasons:[eligible?'All required checks and approvals passed.':'One more approval is required.']};
}
const prs={repository:'forge.example/demo/atlas',status:'ok',stale:false,truncated:false,updated_at:new Date(checked).toISOString(),snapshot_id:'e'.repeat(64),items:[
 {number:42,url:'https://forge.example/demo/atlas/pull/42',title:'Improve keyboard navigation',author:'demo-reviewer',base:'main',state:'OPEN',viewer_is_author:false,head_sha:'f'.repeat(40),review:'approved 2/2',my_review:'APPROVED',ci:'PASS',created:'12-20',updated:'12-23',updated_fields:['review','ci']},
 {number:41,url:'https://forge.example/demo/atlas/pull/41',title:'Keep reconnect drafts intact',author:'demo-author',base:'main',state:'OPEN',viewer_is_author:true,head_sha:'d'.repeat(40),review:'approved 1/2',my_review:'-',ci:'PASS',created:'12-19',updated:'12-23',updated_fields:['review']}
]};
for(const item of prs.items)item.merge_readiness=readiness(item.head_sha,item.number===42);
const song='11111111-1111-4111-8111-111111111111';
const silence=Buffer.alloc(16044);silence.write('RIFF',0);silence.writeUInt32LE(silence.length-8,4);silence.write('WAVEfmt ',8);silence.writeUInt32LE(16,16);silence.writeUInt16LE(1,20);silence.writeUInt16LE(1,22);silence.writeUInt32LE(8000,24);silence.writeUInt32LE(16000,28);silence.writeUInt16LE(2,32);silence.writeUInt16LE(16,34);silence.write('data',36);silence.writeUInt32LE(16000,40);
const library={revision:1,tracks:[{id:song,name:'Synthetic silence.wav',mime:'audio/wav',size:16044}],playlist:[song],selected:song,volume:0.25,enabled:false,saved_playlists:[{id:'22222222-2222-4222-8222-222222222222',name:'Focus demo',tracks:[song]}]};
const messages=[
 {id:'demo-user',role:'user',timestamp:'2026-01-01T09:40:00Z',text:'Make the welcome screen easier to use on a phone. Keep the layout compact and preserve keyboard navigation.'},
 {id:'demo-assistant',role:'assistant',timestamp:'2026-01-01T09:41:00Z',text:'## A clearer welcome screen\n\nThe update keeps the same workflow with less visual clutter.\n\n- **Compact layout:** the composer grows as your prompt gets longer.\n- **Keyboard friendly:** numbered threads and recent-thread switching stay available.\n- **Phone ready:** secondary actions live in the More menu.\n\nThe layout checks pass at desktop and phone widths. Paste a screenshot if you want to discuss a specific detail.'}
];
(async()=>{
 fs.mkdirSync(output,{recursive:true});
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-docs-browser-'));
 const server=http.createServer((req,res)=>{
  const name=new URL(req.url,'http://localhost').pathname.slice(1)||'index.html';
  if(!['index.html','app.js','code-viewer.js','style.css','vendor/marked.js','vendor/purify.js','vendor/highlight.min.js','favicon.svg','favicon.png'].includes(name))return res.writeHead(404).end();
  res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':name.endsWith('.svg')?'image/svg+xml':name.endsWith('.png')?'image/png':'text/html');
  res.end(fs.readFileSync(path.join(root,name)));
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const base='http://127.0.0.1:'+server.address().port;
 const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
 const evidence=[];
 try{
  const context=await browser.newContext({viewport:{width:1440,height:960},locale:'en-US',timezoneId:'UTC',colorScheme:'dark'});
  const errors=[],mutations=[],external=[];
  await context.addInitScript(()=>{
   // Documentation never activates recording, playback or a real provider.
   Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{throw Error('No microphone in documentation capture');}}});
   HTMLMediaElement.prototype.load=function(){};
   HTMLMediaElement.prototype.play=function(){return Promise.reject(Error('No audio in documentation capture'));};
   if(window.speechSynthesis)window.speechSynthesis.speak=()=>{throw Error('No speech in documentation capture');};
  });
  await context.route('**/*',async route=>{
   const request=route.request(),url=new URL(request.url());
   if(url.origin!==base){external.push(url.origin);await route.abort();return;}
   if(!url.pathname.startsWith('/api/'))return route.continue();
   assert.equal(request.headers().authorization,'Bearer synthetic-docs-only');
   if(request.method()!=='GET'){mutations.push(url.pathname);return route.fulfill({status:400,json:{error:'Documentation fixture never dispatches actions'}});}
   if(url.pathname==='/api/music/audio/'+song)return route.fulfill({body:silence,contentType:'audio/wav'});
   let data;
   if(url.pathname==='/api/health')data={status:'ok',server_version:version,protocol_version:1,music_library:true};
   else if(url.pathname==='/api/threads')data={attachments_enabled:true,project_prs_enabled:true,allowed_skills:[],threads,order_revision:'1'.repeat(32)};
   else if(url.pathname==='/api/project-prs')data=prs;
   else if(url.pathname==='/api/music')data=library;
   else if(url.pathname==='/api/submission')data={submission:null};
   else if(url.pathname==='/api/models')data={options:[{model:'demo-balanced',label:'Configured model',description:'Synthetic model label for documentation'}]};
   else if(url.pathname==='/api/dictation/providers')data={providers:[{id:'local',configured:true,local:true,has_cost:false,model:'Whisper medium.en (demo)'}]};
   else if(url.pathname==='/api/messages')data={model:'demo-balanced',messages};
   else throw Error('Unexpected API route '+url.pathname);
   return route.fulfill({json:data});
  });
  const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
  // Missing scripts can leave a usable but incomplete UI without a page error.
  page.on('response',response=>{
   if(!response.ok() && ['script','stylesheet'].includes(response.request().resourceType()))
    errors.push('Missing documentation asset: '+new URL(response.url()).pathname);
  });
  await page.goto(base+'/#token=synthetic-docs-only');
  await page.locator('button.thread').first().click();
  await page.waitForFunction(()=>statusReady.has(selected)&&document.querySelector('article.assistant')&&!busy);
  await page.evaluate(()=>loadModelCatalog());
  await page.addStyleTag({content:'.docs-demo-mark{position:fixed;top:8px;left:50%;transform:translateX(-50%);z-index:9999;background:#202023;color:#c3c3c8;border:1px solid #45454b;border-radius:5px;padding:2px 7px;font:10px system-ui;pointer-events:none}'});
  await page.evaluate(()=>{const mark=document.createElement('div');mark.className='docs-demo-mark';mark.textContent='SYNTHETIC DEMO';document.body.append(mark);});
  async function capture(name,locator=page){
   assert(!page.url().includes('token'));
   assert.equal(await page.locator('#web-token').inputValue(),'');
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Page must not overflow');
   const text=await page.locator('body').innerText();
   assert(!/\/(?:scratch|home|proj|wrk)\/|synthetic-docs-only/i.test(text),'Private or credential text must not be visible');
   const expectedNames=new Set(['forge.example','medium.en','silence.wav','v'+version]);
   for(const [name] of text.matchAll(/\b(?:[\w-]+\.)+[\w-]+\b/g))
    assert(expectedNames.has(name),'Unexpected host or dotted name in documentation capture');
   const destination=path.join(output,name+'.png');
   assert(!fs.existsSync(destination),'Use a new output directory instead of overwriting uninspected images');
   const settings=page.locator('#settings-dialog');
   if(await settings.isVisible())await settings.evaluate(node=>Promise.all(node.getAnimations().map(animation=>animation.finished)));
   const png=await locator.screenshot({path:destination,animations:'disabled'});
   assert.equal(png.subarray(1,4).toString(),'PNG');
   evidence.push({file:name+'.png',width:png.readUInt32BE(16),height:png.readUInt32BE(20),bytes:png.length,fixture:'synthetic-only',visibleText:text});
  }
  await page.locator('#prompt').fill('Keep the welcome screen compact. Add a short keyboard hint.');
  async function openProjectPrs(){
   await page.locator('#project-prs-toggle').click();
   await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);
   const list=page.locator('#project-prs-items');
   const divider=page.locator('#project-prs-resize');
   const desktop=await divider.isVisible();
   // Use the existing divider so the last action fits in the desktop capture.
   if(desktop){
    for(let i=0;i<10;i++)await divider.press('ArrowLeft');
    await divider.blur();
   }
   for(const [number,state] of [[42,'eligible'],[41,'blocked']]){
    const button=list.locator(`[data-pr-action="merge"][aria-label$="for PR #${number}"]`);
    assert(await button.isVisible());
    assert.equal(await button.isEnabled(),state==='eligible');
    const summary=list.getByText(`Merge: ${state} | Executor: supported`,{exact:true});
    assert(await summary.isVisible());
    // The phone shows the first card; the second is below the fold.
    if(desktop||number===42)for(const control of [summary,button]){
     assert(await control.evaluate(node=>{
      const box=node.getBoundingClientRect();
      return box.left>=0&&box.right<=innerWidth&&box.top>=0&&box.bottom<=innerHeight&&
       node.contains(document.elementFromPoint(box.left+box.width/2,box.top+box.height/2));
     }),`Merge ${state} must be in the capture`);
    }
   }
  }
  await capture('desktop-conversation');
  // Generate a mock application screenshot in memory, not a real captured screen.
  const png=await page.evaluate(()=>{
   const canvas=document.createElement('canvas');canvas.width=640;canvas.height=360;
   const c=canvas.getContext('2d');c.fillStyle='#f5f5f7';c.fillRect(0,0,640,360);c.fillStyle='#202023';c.fillRect(0,0,640,56);
   c.fillStyle='#fff';c.font='bold 20px sans-serif';c.fillText('Atlas - welcome screen',24,36);
   c.fillStyle='#242428';c.font='bold 28px sans-serif';c.fillText('Start something useful.',36,120);
   c.fillStyle='#666';c.font='18px sans-serif';c.fillText('A synthetic screenshot for this demo.',36,158);
   c.fillStyle='#405b91';c.fillRect(36,195,170,48);c.fillStyle='#fff';c.fillText('Create project',53,226);
   c.fillStyle='#777';c.font='14px sans-serif';c.fillText('EXAMPLE ONLY - NO REAL DATA',36,324);
   return canvas.toDataURL('image/png').split(',')[1];
  });
  await page.evaluate(base64=>{
   const bytes=Uint8Array.from(atob(base64),char=>char.charCodeAt(0)),clipboard=new DataTransfer();
   clipboard.items.add(new File([bytes],'synthetic-welcome.png',{type:'image/png'}));
   document.getElementById('prompt').dispatchEvent(new ClipboardEvent('paste',{clipboardData:clipboard,bubbles:true,cancelable:true}));
  },png);
  assert.equal(await page.locator('#screenshot-preview img').count(),1);
  await page.locator('#prompt').fill('Here is the welcome screen. Please keep the button aligned on small screens.');
  await capture('screenshot-paste');
  await page.locator('#screenshot-preview button').click();
  await page.keyboard.press('Control+Shift+k');await page.locator('#thread-switcher-search').fill('3');
  await capture('thread-switcher',page.locator('#thread-switcher'));
  await page.keyboard.press('Escape');
  await page.locator('#settings-trigger').click();
  await page.locator('#settings-tab-connection').click();
  await capture('connection-settings',page.locator('#settings-dialog'));
  await page.locator('#settings-tab-voice').click();
  await page.locator('#settings-content').evaluate(node=>node.scrollTop=0);
  await capture('voice-settings',page.locator('#settings-dialog'));
  await page.locator('#waiting-music-title').evaluate(node=>node.scrollIntoView({block:'start'}));
  await page.waitForFunction(()=>document.getElementById('waiting-music-server-status').textContent.startsWith('Server library:'));
  await capture('waiting-music',page.locator('#settings-dialog'));
  await page.locator('#settings-close').click();
  await page.clock.setFixedTime(new Date(checked));
  await openProjectPrs();
  await capture('project-prs');
  await page.locator('#project-prs-close').click();
  await page.setViewportSize({width:390,height:844});
  await page.locator('#prompt').fill('Keep the layout simple and easy to scan.');
  await capture('mobile-conversation');
  await page.locator('#sidebar-toggle').click();
  await capture('mobile-threads');
  await page.locator('#sidebar-close').click();
  await openProjectPrs();
  await capture('mobile-project-prs');
  await page.locator('#project-prs-close').click();
  assert.deepEqual(errors,[]);assert.deepEqual(mutations,[]);assert.deepEqual(external,[]);
  const manifest=path.join(process.env.DOCS_CAPTURE_REPORT_DIR,'capture-evidence.json');
  fs.writeFileSync(manifest,JSON.stringify({version,captures:evidence,errors,mutations,external},null,2));
  console.log('PASS: '+evidence.length+' sanitized documentation captures; synthetic API/data only; no mutations or external requests.');
  console.log('Evidence: '+manifest);
 }finally{await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
