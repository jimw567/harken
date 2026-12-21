'use strict';
// Synthetic authenticated shared library and local File fixtures; no real songs.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64);
(async()=>{
 let library={revision:0,tracks:[],playlist:[],selected:null,volume:0.5,enabled:false,saved_playlists:[]},uploads=0,settings=0,audioReads=0,conflict=false;
 const bytes=Buffer.alloc(44+16000);bytes.write('RIFF',0);bytes.writeUInt32LE(bytes.length-8,4);bytes.write('WAVEfmt ',8);bytes.writeUInt32LE(16,16);bytes.writeUInt16LE(1,20);bytes.writeUInt16LE(1,22);bytes.writeUInt32LE(8000,24);bytes.writeUInt32LE(16000,28);bytes.writeUInt16LE(2,32);bytes.writeUInt16LE(16,34);bytes.write('data',36);bytes.writeUInt32LE(16000,40);
 const server=http.createServer((req,res)=>{const name=req.url==='/'?'index.html':req.url.slice(1);if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-server-music-'));let browser;
 try{
  browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
  async function client(){
   const page=await browser.newPage({viewport:{width:390,height:844}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
   await page.addInitScript(()=>{window.sharedMusicPlayers=[];const states=new WeakMap();Object.defineProperty(HTMLMediaElement.prototype,'paused',{get(){return states.get(this)!==false;}});HTMLMediaElement.prototype.play=function(){if(!window.sharedMusicPlayers.includes(this))window.sharedMusicPlayers.push(this);states.set(this,false);this.dispatchEvent(new Event('play'));return Promise.resolve();};HTMLMediaElement.prototype.pause=function(){states.set(this,true);};HTMLMediaElement.prototype.load=function(){};window.confirm=()=>true;});
   await page.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url()),p=url.pathname;assert.equal(request.headers().authorization,'Bearer fixture');
    if(p==='/api/music/upload'){
     uploads++;assert.equal(request.method(),'POST');assert.equal(request.headers()['content-type'],'application/octet-stream');
     const track={id:url.searchParams.get('upload_id'),name:url.searchParams.get('name'),mime:url.searchParams.get('mime'),size:request.postDataBuffer().length};
     library={...library,revision:library.revision+1,tracks:[...library.tracks,track],playlist:[...library.playlist,track.id],selected:library.selected||track.id};return route.fulfill({json:{track,library}});
    }
    if(p==='/api/music/settings'){
     settings++;const payload=request.postDataJSON();if(conflict||payload.revision!==library.revision)return route.fulfill({status:409,json:{error:'Music library changed'}});
     library={...library,...payload,revision:library.revision+1};return route.fulfill({json:library});
    }
    if(p==='/api/music')return route.fulfill({json:library});
    if(p.startsWith('/api/music/audio/')){audioReads++;assert.equal(url.search,'','Bearer token never appears in media URL');return route.fulfill({body:bytes,contentType:'audio/wav'});}
    const data=p==='/api/health'?{status:'ok',server_version:'0.4.0',protocol_version:1,music_library:true}:p==='/api/threads'?{threads:[{id,title:'Server music',project:'/fixture',cli:'claude',status:'working'}]}:p==='/api/submission'?{submission:null}:p==='/api/dictation/providers'?{providers:[]}:{messages:[]};
    assert.equal(request.method(),'GET','Music never sends CLI work');return route.fulfill({json:data});
   });
   await page.goto('http://127.0.0.1:'+server.address().port+'/#token=fixture');await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>!busy&&statusReady.has(selected));
   await page.locator('#settings-trigger').click();await page.locator('#settings-tab-voice').click();return{page,errors};
  }
  const first=await client(),p=first.page;
  await p.waitForFunction(()=>document.getElementById('waiting-music-server-status').textContent.includes('Server library:'));
  await p.locator('#waiting-music-file').setInputFiles({name:'Shared.wav',mimeType:'audio/wav',buffer:bytes});assert.equal(uploads,0,'Choosing file is not upload consent');
  await p.locator('#waiting-music-upload').click();await p.waitForFunction(()=>document.getElementById('waiting-music-server-status').textContent.includes('Songs uploaded.'));
  assert.equal(uploads,1);assert.equal(library.tracks.length,1);assert.equal(library.playlist.length,1);
  await p.locator('#waiting-music-volume').fill('0.3');await p.waitForTimeout(600);assert.equal(library.volume,0.3);
  await p.locator('#waiting-music-play').click();await p.waitForTimeout(600);assert.equal(library.enabled,true);
  await p.waitForFunction(()=>!document.getElementById('waiting-music-save').disabled);
  await p.locator('#waiting-music-name').fill('Focus');await p.locator('#waiting-music-save').click();await p.waitForFunction(()=>document.getElementById('waiting-music-server-status').textContent.includes('Named playlist saved'));
  assert.equal(library.saved_playlists.length,1);assert.equal(library.saved_playlists[0].name,'Focus');
  const focusId=library.saved_playlists[0].id;
  const second=await client();await second.page.waitForFunction(()=>document.querySelectorAll('#waiting-music-track option').length===1);
  assert.match(await second.page.locator('#waiting-music-track').textContent(),/Shared.wav/);assert.equal(await second.page.locator('#waiting-music-volume').inputValue(),'0.3');
  try{await second.page.waitForFunction(()=>document.getElementById('waiting-music-play').textContent==='Music enabled');}catch(error){console.error(await second.page.evaluate(()=>({status:document.getElementById('waiting-music-status').textContent,server:document.getElementById('waiting-music-server-status').textContent,button:document.getElementById('waiting-music-play').textContent,connected:connectionReady})));throw error;}assert(audioReads>0,'Second device downloads server audio with authentication');
  // Reload restores preferences, not a mutation or an implicit re-upload.
  const priorUploads=uploads;await second.page.reload();await second.page.waitForFunction(()=>document.querySelectorAll('#waiting-music-track option').length===1);assert.equal(uploads,priorUploads);
  await second.page.locator('#settings-trigger').click();await second.page.locator('#settings-tab-voice').click();
  assert.equal(await second.page.locator('#waiting-music-saved option').count(),2,'Named playlist restores after reload');
  await second.page.close();
  await p.waitForFunction(()=>!document.getElementById('waiting-music-new').disabled);await p.locator('#waiting-music-new').click();
  assert.equal(await p.locator('#waiting-music-track option').count(),0);assert.equal(library.tracks.length,1,'New list never deletes library audio');
  await p.locator('#waiting-music-add-library').click();assert.equal(await p.locator('#waiting-music-track option').count(),1);
  await p.waitForTimeout(600);await p.locator('#waiting-music-name').fill('Travel');await p.locator('#waiting-music-save').click();await p.waitForFunction(()=>document.getElementById('waiting-music-server-status').textContent.includes('Named playlist saved'));
  assert.equal(library.saved_playlists.length,2);assert(library.saved_playlists.some(entry=>entry.name==='Focus'));
  await p.locator('#waiting-music-saved').selectOption(focusId);assert.equal(await p.locator('#waiting-music-name').inputValue(),'Focus');await p.waitForTimeout(600);
  await p.locator('#waiting-music-remove-track').click();assert.equal(await p.locator('#waiting-music-track option').count(),0);assert.equal(library.tracks.length,1);
  await p.waitForTimeout(600);await p.locator('#waiting-music-save').click();await p.waitForFunction(()=>document.getElementById('waiting-music-server-status').textContent.includes('Named playlist saved'));
  assert.equal(library.saved_playlists.find(entry=>entry.id===focusId).tracks.length,0,'Saving updates selected list, not another saved list');
  assert.equal(library.saved_playlists.find(entry=>entry.name==='Travel').tracks.length,1);
  conflict=true;await p.locator('#waiting-music-volume').fill('0.6');await p.waitForTimeout(600);
  assert.match(await p.locator('#waiting-music-server-status').textContent(),/Another device changed/);const before=settings;await p.waitForTimeout(600);assert.equal(settings,before,'CAS failure never auto-retries');
  conflict=false;await p.locator('#waiting-music-reload').click();await p.waitForFunction(()=>document.getElementById('waiting-music-server-status').textContent.startsWith('Server library:'));
  assert.equal(await p.locator('#waiting-music-volume').inputValue(),'0.3');assert.deepEqual(first.errors,[]);assert.deepEqual(second.errors,[]);
  await p.close();console.log('PASS: explicit authenticated upload, named playlist create/save/switch/edit, no audio deletion, cross-device/reload restore and CAS conflict without retry');
 }finally{if(browser)await browser.close();fs.rmSync(home,{recursive:true,force:true});await new Promise(r=>server.close(r));}
})().catch(e=>{console.error(e);process.exitCode=1;});
