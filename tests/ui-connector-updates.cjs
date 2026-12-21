'use strict';
// Producer markers and private view acknowledgments are synthetic; no forge/CLI.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64),other='b'.repeat(64),generation='c'.repeat(32),repo='forge.example/team/project';
async function scenario(browser,base,{native=false,width=1280}={}){
 const context=await browser.newContext({viewport:{width,height:844}}),page=await context.newPage(),errors=[],writes=[];
 let version=3,seen=1,snapshotId='1'.repeat(64),stale=false,legacy=false,hold=false,release=null,hidden=false;
 let fields={number:1,title:1,author:2,base:3,state:1,review:2,my_review:3,ci:3,created:1,updated:3,p0:1};
 page.on('pageerror',e=>errors.push(e.message));
 const snapshot=()=>({repository:repo,status:stale?'stale':'ok',stale,truncated:false,snapshot_id:snapshotId,updated_at:new Date().toISOString(),
  ...(legacy?{}:{change_tracking:{generation,version},seen_version:seen,update_unseen:version>seen}),
  items:[{number:42,url:'https://'+repo+'/pull/42',title:'Producer title',author:'contributor',base:'main',state:'OPEN',review:'changes 0/1',my_review:'-',ci:'running',created:'12-01',updated:'12-21',viewer_is_author:true,
   ...(legacy?{}:{field_versions:fields,updated_fields:Object.keys(fields).filter(key=>fields[key]>seen)})}]});
 async function read(endpoint){const url=new URL(endpoint,base),p=url.pathname;
  if(p==='/api/health')return{server_version:'0.4.0',protocol_version:1};
  if(p==='/api/threads')return{project_prs_enabled:true,project_pr_counts:{'/fixture':1},project_pr_updates:legacy?{}:{'/fixture':{repository:repo,generation,version,unseen:version>seen}},threads:[{id,title:'Connector fixture',project:'/fixture',server:'fixture',cli:'claude',status:'idle'},{id:other,title:'Other project',project:'/other',server:'fixture',cli:'claude',status:'idle'}]};
  if(p==='/api/project-prs'){const data=snapshot();if(hold){hold=false;await new Promise(resolve=>release=()=>resolve());}return data;}
  if(p==='/api/submission')return{submission:null};if(p==='/api/dictation/providers')return{providers:[]};return{messages:[]};
 }
 async function ack(payload){writes.push(payload);assert.deepEqual(Object.keys(payload).sort(),['generation','snapshot_id','thread','version']);assert.equal(payload.thread,id);
  if(payload.version!==version||payload.snapshot_id!==snapshotId||payload.generation!==generation||stale)throw Error('Version changed');
  seen=Math.max(seen,payload.version);return{repository:repo,change_tracking:{generation,version},seen_version:seen,update_unseen:version>seen};
 }
 if(native){await page.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='native_stt_status'||command==='native_voices')throw Error('Not configured');if(command==='app_info')return{version:'0.4.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return read(args.path);if(command==='project_prs_seen')return ack(args.payload);throw Error('Unexpected command '+command);});await page.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await page.route('**/api/**',async route=>{const req=route.request();if(req.method()==='GET')return route.fulfill({json:await read(req.url())});assert.equal(new URL(req.url()).pathname,'/api/project-prs/seen');try{return route.fulfill({json:await ack(req.postDataJSON())});}catch{return route.fulfill({status:409,json:{error:'Version changed'}});}});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
 const button=page.locator('#project-prs-toggle');
 assert.equal(await button.getAttribute('data-updated'),'true');assert.equal(writes.length,0,'Closed-panel polling never acknowledges');
 assert.equal(await button.evaluate(node=>getComputedStyle(node).color),'rgb(255, 230, 0)');
 assert.equal(await button.evaluate(node=>getComputedStyle(node,'::after').content),'none','Header update uses color, not a dot');
 const open=async()=>{await button.click();await page.waitForFunction(()=>projectPrsIsOpen()&&!projectPrsRequest);};
 const refreshPanel=async()=>{await page.locator('#project-prs-refresh').click();await page.waitForFunction(()=>!projectPrsRequest);};
 const refreshCore=async()=>{await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());};
 await open();await page.waitForFunction(()=>projectPrSeen.size>0);
 assert.equal(seen,3);assert.equal(await button.getAttribute('data-updated'),'false');
 const row=page.locator('.project-pr-data-row'),highlights=row.locator('.project-field-updated');
 assert.equal(await highlights.count(),3,'Only Review, My Review and CI display producer-reported field highlights');
 for(let column=0;column<10;column++)assert.equal(await row.locator('td').nth(column).locator('.project-field-updated').count(),[5,6,7].includes(column)?1:0,'Text-highlight eligibility for column '+column);
 assert.equal(await highlights.first().evaluate(node=>getComputedStyle(node).color),'rgb(255, 230, 0)');
 assert.equal(await page.locator('.project-update-dot').count(),0,'Updated values have no extra dot elements');
 assert.equal(await row.locator('td').nth(5).textContent(),'changes 0/1','Highlight preserves the original value');
 assert.match(await highlights.first().getAttribute('aria-description'),/Updated since last view/);
 assert.notEqual(await button.evaluate(node=>getComputedStyle(node).color),'rgb(255, 230, 0)','Acknowledged header returns to normal color');
 assert.equal(await page.locator('#project-prs-table-scroll').evaluate(node=>node.scrollWidth<=node.clientWidth+1),true);
 if(width<=650){await page.screenshot({path:path.join(process.env.TMPDIR||os.tmpdir(),'connector-update-highlights.png')});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));}
 await refreshPanel();assert.equal(await highlights.count(),0,'Seen markers clear on a new view, not during the original view');
 assert.notEqual(await row.locator('td').nth(5).locator('.project-pr-cell-content').evaluate(node=>getComputedStyle(node).color),'rgb(255, 230, 0)','Seen value returns to normal text color');
 // A new export of identical producer version does not signal an update.
 await page.locator('#project-prs-close').click();snapshotId='2'.repeat(64);await refreshCore();
 assert.equal(await button.getAttribute('data-updated'),'false');assert.equal(writes.length,1);
 // Same rendered values, newer producer marker: Harken presents it, never diffs.
 version=4;fields={...fields,ci:4};snapshotId='3'.repeat(64);await refreshCore();assert.equal(await button.getAttribute('data-updated'),'true');
 stale=true;await open();assert.equal(await row.locator('td').nth(7).locator('.project-field-updated').count(),1);await page.waitForTimeout(50);assert.equal(writes.length,1,'Stale data never clears updates');
 await page.locator('#project-prs-close').click();stale=false;
 // Hidden render is not seen; focus/visibility later acknowledges the exact view.
 await page.evaluate(()=>Object.defineProperty(document,'hidden',{configurable:true,get:()=>true}));await open();await page.waitForTimeout(50);assert.equal(writes.length,1);
 await page.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,get:()=>false});document.dispatchEvent(new Event('visibilitychange'));});
 await page.waitForFunction(()=>[...projectPrSeen.values()].some(v=>v===4));assert.equal(writes.length,2);
 await page.locator('#project-prs-close').click();
 // A late snapshot cannot acknowledge after closing or switching identity.
 version=5;fields={...fields,review:5};snapshotId='4'.repeat(64);hold=true;release=null;await button.click();
 while(!release)await new Promise(resolve=>setTimeout(resolve,5));
 await page.evaluate(()=>{const dialog=document.createElement('dialog');dialog.id='covering-fixture';dialog.textContent='Another view';document.body.append(dialog);dialog.showModal();});
 release();await page.waitForFunction(()=>!projectPrsRequest);await page.waitForTimeout(50);
 assert.equal(writes.length,2,'A foreign modal obscuring the panel cannot consume its updates');
 await page.evaluate(()=>document.getElementById('covering-fixture').close());
 await page.waitForFunction(()=>[...projectPrSeen.values()].some(v=>v===5));assert.equal(writes.length,3);
 await page.evaluate(()=>document.getElementById('covering-fixture').remove());await page.locator('#project-prs-close').click();
 version=6;fields={...fields,review:6};snapshotId='5'.repeat(64);hold=true;release=null;await button.click();
 while(!release)await new Promise(resolve=>setTimeout(resolve,5));await page.locator('#project-prs-close').click();release();await refreshCore();await page.waitForTimeout(50);
 assert.equal(writes.length,3);assert.equal(seen,5);
 version=7;fields=Object.fromEntries(Object.keys(fields).map(key=>[key,7]));snapshotId='6'.repeat(64);
 await open();await page.waitForFunction(()=>[...projectPrSeen.values()].some(v=>v===7));
 assert.equal(await highlights.count(),3,'Even when all fields changed, only Review, My Review and CI get highlights');
 for(let column=0;column<10;column++)assert.equal(await row.locator('td').nth(column).locator('.project-field-updated').count(),[5,6,7].includes(column)?1:0,'All-fields update column '+column);
 assert.equal(writes.length,4);await page.locator('#project-prs-close').click();
 legacy=true;await refreshCore();assert.equal(await button.getAttribute('data-updated'),'false');await open();assert.equal(await highlights.count(),0);assert.equal(writes.length,4,'Legacy producers do not get fabricated changes or unsupported acknowledgments');
 assert.deepEqual(errors,[]);await context.close();console.log('PASS: producer-version header/field yellow text, visible exact acknowledgment, unchanged exports, stale/hidden/late/legacy guards ('+(native?'native':width<=650?'phone':'browser')+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-connector-updates-'));let browser;try{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{width:390},{native:true}])await scenario(browser,base,options);}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}})().catch(error=>{console.error(error);process.exitCode=1;});
