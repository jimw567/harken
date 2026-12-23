'use strict';
// Compact sidebar fixtures only; no live CLI, network collector, or mutation.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui');
const rows=[{id:'a'.repeat(64),number:1,title:'Claude thread',cli:'claude',project:'/fixture/alpha-project',status:'idle',server:'fixture'},
{id:'c'.repeat(64),number:2,title:'Codex thread',cli:'codex',project:'/fixture/beta-project',status:'idle',server:'fixture'},
{id:'d'.repeat(64),number:3,title:'Second Alpha thread',cli:'claude',project:'/fixture/alpha-project',status:'done',server:'fixture'},
{id:'u'.repeat(64),number:4,title:'Unknown CLI thread',cli:'unknown',project:'/fixture/unmapped',status:'idle',server:'fixture'}];
async function scenario(browser,base,width){
 const page=await browser.newPage({viewport:{width,height:900}}),errors=[],writes=[],projectReads=[];
 let counts={'/fixture/alpha-project':12,'/fixture/beta-project':0},shells=null,updates={};
 page.on('pageerror',error=>errors.push(error.message));
 await page.route('**/api/**',route=>{
  const req=route.request(),p=new URL(req.url()).pathname;
  if(req.method()!=='GET'){writes.push(p);return route.abort();}
  if(p==='/api/project-prs')projectReads.push(p);
  return route.fulfill({json:p==='/api/health'?{server_version:'0.4.0',protocol_version:1}:p==='/api/threads'?{threads:rows.map((row,index)=>shells?{...row,...shells[index]}:row),project_prs_enabled:true,project_pr_counts:counts,project_pr_updates:updates}:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[]}:{messages:[]}});
 });
 await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>threads.length===4&&!busy);
 if(width<=650)await page.locator('#sidebar-toggle').click();
 assert.equal(await page.locator('#projects .project-name,#projects .thread-project').count(),0);
 assert.deepEqual(await page.locator('button.thread .thread-title').allTextContents(),rows.map(row=>row.title));
 assert.deepEqual(await page.locator('button.thread .project-initials').allTextContents(),['AP','BP','AP','UN']);
 assert.deepEqual(await page.locator('button.thread .thread-cli svg').evaluateAll(nodes=>nodes.map(node=>node.dataset.providerIcon)),['claude','codex','claude','generic']);
 assert.deepEqual(await page.locator('button.thread .thread-cli').evaluateAll(nodes=>nodes.map(node=>node.getAttribute('aria-label'))),['Claude Code','Codex','Claude Code','Unknown CLI']);
 assert.deepEqual(await page.locator('button.thread .thread-pr-count').allTextContents(),['12','0','12']);
 assert.equal(await page.locator('button.thread').last().locator('.thread-pr-count').count(),0,'Unknown count is omitted, never invented zero');
 assert.equal(await page.locator('button.thread .project-initials').first().getAttribute('title'),'/fixture/alpha-project / fixture');
 assert.equal(await page.locator('#projects').evaluate(node=>node.scrollWidth<=node.clientWidth),true);
 const countsView=page.locator('button.thread .thread-pr-count');
 assert.deepEqual(await countsView.evaluateAll(nodes=>nodes.map(n=>n.dataset.updated)),['false','false','false']);
 const marker={repository:'forge.example/team/project',generation:'c'.repeat(32),version:2,unseen:true};
 updates={'/fixture/alpha-project':marker};await page.evaluate(()=>refresh());
 assert.deepEqual(await countsView.evaluateAll(nodes=>nodes.map(n=>n.dataset.updated)),['true','false','true'],'Both same-project threads highlight, unrelated zero stays neutral');
 assert.equal(await countsView.first().evaluate(n=>getComputedStyle(n).color),'rgb(255, 230, 0)');
 assert.notEqual(await countsView.nth(1).evaluate(n=>getComputedStyle(n).color),'rgb(255, 230, 0)');
 assert.match(await countsView.first().getAttribute('aria-label'),/updates needing attention or unclassified by the producer/);
 assert.deepEqual(await countsView.allTextContents(),['12','0','12'],'Color never changes the count');
 assert.deepEqual(await page.locator('button.thread .thread-title').allTextContents(),rows.map(row=>row.title),'Title text remains unchanged');
 updates={'/fixture/alpha-project':{...marker,unseen:false}};await page.evaluate(()=>refresh());
 assert.notEqual(await countsView.first().evaluate(n=>getComputedStyle(n).color),'rgb(255, 230, 0)','Handled update restores normal count color');
 updates={'/fixture/alpha-project':{...marker,generation:'invalid'}};await page.evaluate(()=>refresh());
 assert.equal(await countsView.first().getAttribute('data-updated'),'false','Malformed metadata never invents update indication');
 updates={};await page.evaluate(()=>refresh());
 const before=await page.locator('button.thread .thread-number').allTextContents();
 await page.locator('#cli-filter').selectOption('codex');
 assert.equal(await page.locator('button.thread').count(),1);assert.equal(await page.locator('button.thread .thread-number').textContent(),'2');
 assert.equal(await page.locator('button.thread .thread-pr-count').textContent(),'0');
 await page.locator('#cli-filter').selectOption('all');assert.deepEqual(await page.locator('button.thread .thread-number').allTextContents(),before);
 counts={'/fixture/alpha-project':13};await page.evaluate(()=>refresh());
 assert.deepEqual(await page.locator('button.thread .thread-pr-count').allTextContents(),['13','13']);
 shells=[{background_shells:1},{status:'working',background_shells:2},{quiet:true,background_shells:3},{status:'blocked',background_shells:4}];await page.evaluate(()=>refresh());
 assert.deepEqual(await page.locator('button.thread .thread-state').allTextContents(),['idle1','working2','quiet3','blocked4']);
 assert.deepEqual(await page.locator('button.thread .thread-state').evaluateAll(nodes=>nodes.map(node=>node.dataset.status)),['idle','working','quiet','blocked'],'Style and raw readiness statuses never acquire a suffix');
 assert.match(await page.locator('button.thread .thread-state').first().getAttribute('aria-label'),/idle, 1 background shell running/);
 assert.match(await page.locator('button.thread').nth(1).getAttribute('title'),/2 background shells running/);
 assert.equal(await page.evaluate(()=>threads[0].status),'idle','Background shell does not turn ready CLI into busy');
 assert.equal(await page.locator('#projects').evaluate(node=>node.scrollWidth<=node.clientWidth),true,'Count suffix fits compact sidebar');
 for(const invalid of [0,-1,1.5,true,'2',1000,null]){
  shells=rows.map(()=>({background_shells:invalid}));await page.evaluate(()=>refresh());
  assert.deepEqual(await page.locator('button.thread .thread-state').allTextContents(),['idle','idle','idle','idle']);
 }
 shells=null;await page.evaluate(()=>refresh());
 assert.deepEqual(await page.locator('button.thread .thread-state').allTextContents(),['idle','idle','idle','idle'],'Missing new metadata clears suffix');
 assert.deepEqual(projectReads,[],'Sidebar receives counts with existing thread poll, never launches snapshot reads from the browser');
 assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);await page.close();console.log('PASS: compact project shortcuts, CLI logos, bare delivered PR counts, filter/numbering and no extra requests ('+width+'px)');
}
(async()=>{
 const server=http.createServer((req,res)=>{const file=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-thread-labels-'));let browser;
 try{browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});const base='http://127.0.0.1:'+server.address().port;for(const width of [320,390,1280])await scenario(browser,base,width);}
 finally{if(browser)await browser.close();await new Promise(r=>server.close(r));fs.rmSync(home,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
