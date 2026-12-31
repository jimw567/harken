'use strict';
// Mobile project-data navigation with synthetic snapshots and no live services.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64);
async function scenario(browser,base,width,height=844){
 const page=await browser.newPage({viewport:{width,height},isMobile:true,hasTouch:true}),errors=[],mutations=[];let configured=true,count=0;
 page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/api/**',route=>{const request=route.request(),p=new URL(request.url()).pathname;if(request.method()!=='GET'){mutations.push(request.url());return route.abort();}
  const data=p==='/api/health'?{server_version:'0.5.0',protocol_version:1}:p==='/api/threads'?{project_prs_enabled:configured,threads:[{id,title:'Mobile project',project:'/work/example',cli:'claude',status:'idle'}]}:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[]}:p==='/api/project-prs'?{repository:'forge.example/team/example',updated_at:'2026-12-18T01:00:00Z',stale:true,status:'stale',items:Array.from({length:18},(_,index)=>({number:42+index,url:'https://forge.example/team/example/pull/'+(42+index),title:index===0?'An intentionally long pull request title that must wrap naturally on a narrow phone screen and never cause horizontal page scrolling.':'PR fixture '+index,author:'fixture-author-with-a-long-account-name'.repeat(2),base:'feature/long-branch-name-without-truncation'.repeat(2),state:'OPEN',viewer_is_author:true,review:'pending 0/2 - waiting for the requested reviewers to respond',my_review:'REQUESTED - awaiting my detailed review',ci:'running - checks still pending',created:'2026-12-01T12:34:56Z',updated:'2026-12-18T23:45:56Z'}))}:{messages:[]};if(p==='/api/project-prs')count++;return route.fulfill({json:data});});
 await page.goto(base+'/#token=fixture');await page.waitForFunction(()=>threads.length>0);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy);await page.locator('#prompt').fill('Keep draft');
 assert.equal(await page.locator('#project-prs-toggle').isVisible(),true);assert.equal(await page.locator('#project-prs-toggle').getAttribute('aria-label'),'Open project data');
 assert.equal(await page.locator('.composer #project-prs-toggle').count(),0);assert.equal(count,0);
 assert.equal(await page.locator('#mobile-tools-body #project-prs-toggle').count(),0,'Project data stays in the header, not More');
 const header=await page.locator('.top').boundingBox();assert(header.height<100,'Project data entry adds no header row');
 await page.locator('#project-prs-toggle').tap();await page.waitForFunction(()=>!projectPrsRequest);assert.equal(count,1);
 assert.equal(await page.locator('#project-prs-reset-width').isVisible(),false,'Phone fullscreen view needs no width reset');
 assert.equal(await page.locator('#settings-dialog').isVisible(),false);assert.equal(await page.locator('#project-prs-project').textContent(),'example');assert.equal(await page.locator('#project-prs-close').textContent(),'Close');
 const geometry=await page.evaluate(()=>{const dialog=document.getElementById('project-prs-dialog'),box=dialog.getBoundingClientRect(),body=dialog.querySelector('.project-prs-body'),card=document.querySelector('#project-prs-items tr.project-pr-data-row'),title=card.querySelector('.project-pr-title');return{left:box.left,top:box.top,width:box.width,height:box.height,page:document.documentElement.scrollWidth<=innerWidth,body:body.scrollWidth<=body.clientWidth,card:card.scrollWidth<=card.clientWidth,titleHeight:title.getBoundingClientRect().height,line:parseFloat(getComputedStyle(title).lineHeight)};});
 assert(Math.abs(geometry.left)<1&&Math.abs(geometry.top)<1&&Math.abs(geometry.width-width)<1&&Math.abs(geometry.height-height)<1);assert(geometry.page&&geometry.body&&geometry.card);assert(geometry.titleHeight>geometry.line,'Long title wraps');
 const first=page.locator('#project-prs-items tr.project-pr-data-row').first(),actions=page.locator('#project-prs-items .project-pr-action-row').first();
 assert.equal(await actions.locator('td').getAttribute('colspan'),'9');
 assert.equal(await actions.evaluate(node=>node.getBoundingClientRect().top>=node.previousElementSibling.getBoundingClientRect().bottom-1),true,'Actions sit below metadata in their own row');
 assert.equal(await page.locator('#project-prs-items tr.project-pr-data-row').count(),18,'All records remain in one scrolling list');
 assert.equal(await page.locator('.project-pr-expand,.project-pr-action-menu').count(),0,'No Details or Actions menus');
 for(const cell of await first.locator('td').all())assert.equal(await cell.isVisible(),true);
 const detailsButton=first.locator('[data-label="Next Step"] button');
 assert.equal(await detailsButton.textContent(),'-'); await detailsButton.tap();
 const history=actions.locator('.project-my-review-explanation'); assert(await history.isVisible());
 assert.match(await history.innerText(),/My Review: REQUESTED - awaiting my detailed review/);
 assert.match(await history.innerText(),/Created: /); await detailsButton.tap(); assert(await history.isHidden());
 assert.deepEqual(await actions.locator('[data-pr-action]').allTextContents(),['Show comments','Address comments','Commit & push','Request re-review','Merge']);
 for(const button of await actions.locator('[data-pr-action]').all()){assert.equal(await button.isVisible(),true);assert((await button.boundingBox()).height>=44);}
 assert.equal(await actions.locator('[data-pr-action]').evaluateAll(nodes=>nodes.every(node=>node.scrollWidth<=node.clientWidth+1&&node.scrollHeight<=node.clientHeight+1)),true,'Full action names are not clipped');
 assert.equal(await actions.locator('[data-pr-action]').evaluateAll(nodes=>{const box=nodes[0].closest('.project-pr-actions').getBoundingClientRect();return nodes.every(node=>{const rect=node.getBoundingClientRect();return rect.left>=box.left&&rect.right<=box.right;});}),true,'Action buttons stay inside the phone card');
 assert.equal(await actions.locator('[data-pr-action=show-comments]').isEnabled(),true,'Connected sessions support PR actions without capability fields');
 assert.equal(await first.locator('.project-pr-cell-content').evaluateAll(nodes=>nodes.every(node=>node.scrollWidth<=node.clientWidth+1&&node.scrollHeight<=node.clientHeight+1&&getComputedStyle(node).textOverflow!=='ellipsis')),true,'Every metadata value wraps without clipping');
 const body=page.locator('#project-prs-dialog .project-prs-body');
 assert.equal(await body.evaluate(node=>node.scrollHeight>node.clientHeight*3),true,'Long snapshot scrolls through multiple screens');
 const last=page.locator('#project-prs-items .project-pr-action-row').last();await last.locator('[data-pr-action=commit-push]').scrollIntoViewIfNeeded();
 const inViewport=node=>{const box=node.getBoundingClientRect();return box.top>=0&&box.bottom<=innerHeight&&box.left>=0&&box.right<=innerWidth;};
 assert.equal(await last.locator('[data-pr-action=commit-push]').evaluate(inViewport),true,'Last PR publication action is reachable by scrolling');
 assert.equal(await page.locator('#project-prs-close').evaluate(inViewport),true,'Close stays reachable outside the scrolling list');
 await page.locator('#project-prs-refresh').tap();await page.waitForFunction(()=>!projectPrsRequest);assert.equal(count,2);await page.locator('#project-prs-close').tap();assert.equal(await page.locator('#project-prs-dialog').isVisible(),false);assert.equal(await page.locator('#prompt').inputValue(),'Keep draft');
 await page.locator('#settings-trigger').tap();await page.locator('#settings-tab-connectors').tap();assert.equal(await page.locator('#project-prs-trigger').count(),0);assert.equal(await page.locator('#settings-panel-connectors #project-prs-items').count(),0);assert.equal(count,2,'Config section never reads PR data');await page.locator('#settings-close').tap();
 configured=false;await page.waitForFunction(()=>!busy);await page.evaluate(()=>refresh());assert.equal(await page.locator('#project-prs-toggle').isVisible(),false);
 assert.deepEqual(mutations,[]);assert.deepEqual(errors,[]);await page.close();console.log('PASS: phone PR cards show all fields/actions, multi-screen scrolling without pagination/clipping, Close/drafts and config-only Settings ('+width+'x'+height+')');
}
(async()=>{const server=http.createServer((req,res)=>{const file=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(file))return res.writeHead(404).end();res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,file)));});await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-mobile-data-'));const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});try{const base='http://127.0.0.1:'+server.address().port;await scenario(browser,base,320);await scenario(browser,base,390);await scenario(browser,base,844,390);await scenario(browser,base,932,430);}finally{await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}})().catch(e=>{console.error(e);process.exitCode=1;});
