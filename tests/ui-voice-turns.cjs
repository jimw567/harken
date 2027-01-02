'use strict';
// Synthetic microphone, CLI, spoken readiness, and Tauri bridge only. No real audio/services.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const root=path.resolve(__dirname,'../ui'),id='a'.repeat(64);
async function scenario(browser,base,{native=false,mobile=false}={}){
 const context=await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1280,height:900},isMobile:mobile,hasTouch:mobile}),page=await context.newPage();
 const errors=[],sends=[];let status='idle',submission=null,messages=[{id:'old',role:'assistant',text:'Old answer'}],release=null,transcript='First draft',hold=true,holdMessages=false,releaseMessages=null;
 page.on('pageerror',error=>errors.push(error.message));
 await context.addInitScript(()=>{
  window.opens=0;window.activeTracks=0;window.grantedTracks=0;window.cues=[];window.cueMicCounts=[];window.holdCue=false;window.failCue=false;window.voiceAvailable=true;window.spoken=[];window.blockCue=false;window.holdMic=false;window.fixtureTracks=[];
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
   window.opens++;if(window.holdMic)await new Promise(resolve=>window.releaseMic=resolve);
   let stopped=false,enabled=true;const ended=[];window.activeTracks++;window.grantedTracks++;
   const track={readyState:'live',get enabled(){return enabled;},set enabled(value){if(enabled===Boolean(value))return;if(!stopped)window.activeTracks+=value?1:-1;enabled=Boolean(value);},stop(){if(stopped)return;if(enabled)window.activeTracks--;stopped=true;window.grantedTracks--;this.readyState='ended';},addEventListener(type,fn){if(type==='ended')ended.push(fn);},endExternally(){this.stop();ended.forEach(fn=>fn());}};
   window.fixtureTracks.push(track);return{getTracks:()=>[track],getAudioTracks:()=>[track]};
  }});
  window.clipBytes=7;
  window.MediaRecorder=class{static isTypeSupported(){return true;}start(){this.state='recording';}stop(){this.state='inactive';this.ondataavailable({data:new Blob([new Uint8Array(window.clipBytes)])});setTimeout(()=>this.onstop(),0);}};
  window.insideVoiceGesture=false;window.oscillators=0;
  window.AudioContext=class{
   constructor(){this.state='running';}
   resume(){return Promise.resolve();}close(){this.state='closed';return Promise.resolve();}
   createAnalyser(){return{fftSize:256,getByteTimeDomainData(data){data.fill(128);}};}createMediaStreamSource(){return{connect(){}};}
   createOscillator(){window.oscillators++;throw Error('Status cues must use speech, never tones');}
  };
  window.SpeechSynthesisUtterance=class{constructor(text){this.text=text;}};
  window.speechUnlocked=false;
  Object.defineProperty(window,'speechSynthesis',{value:{getVoices:()=>window.voiceAvailable?[{localService:true,lang:'en-US'}]:[],addEventListener(){},cancel(){window.speechCancels=(window.speechCancels||0)+1;},resume(){},speak(utterance){
   if(window.insideVoiceGesture)window.speechUnlocked=true;
   if(window.enforceCueGesture&&!window.speechUnlocked)throw Error('Speech requires opt-in gesture');
   const cue=['Draft ready','Ready for prompt','Over and out','Discarded','Stopped listening'].includes(utterance.text);
   if(cue){
    if(window.failCue)throw Error('Fixture blocked speech');
    window.cues.push(utterance.text);window.cueMicCounts.push(window.activeTracks);window.cue=utterance;
    if(!window.blockCue)utterance.onstart?.();
    if(!window.holdCue&&!window.blockCue)setTimeout(()=>utterance.onend?.(),15);
   }else{window.spoken.push(utterance.text);window.utterance=utterance;}
  }}});
 });
 function read(url){const p=new URL(url,base).pathname;if(p==='/api/health')return{server_version:'0.5.0',protocol_version:1};if(p==='/api/threads')return{threads:[{id,number:1,title:'Turn fixture',project:'/fixture',cli:'claude',status}]};if(p==='/api/submission')return{submission};if(p==='/api/dictation/providers')return{providers:[{id:'local',configured:true,local:true,has_cost:false,model:'fixture'}]};return{messages};}
 async function readAsync(url){if(new URL(url,base).pathname==='/api/messages'&&holdMessages){holdMessages=false;await new Promise(resolve=>releaseMessages=resolve);}return read(url);}
 async function transcribe(){if(hold)await new Promise(resolve=>release=resolve);return{provider:'local',model:'fixture',text:transcript};}
 function send(payload){sends.push(payload);submission={thread:id,request_id:payload.request_id,state:'accepted'};return{submission};}
 if(native){await context.exposeFunction('fixtureInvoke',async(command,args)=>{if(command==='app_info')return{version:'0.5.0',protocol_version:1};if(command==='connect')return{};if(command==='get_json')return readAsync(args.path);if(command==='dictation_transcribe')return transcribe();if(command==='send_prompt')return send({thread:args.thread,request_id:args.requestId,text:args.text});throw Error('Unexpected command '+command);});await context.addInitScript(()=>window.__TAURI__={core:{invoke:(command,args)=>window.fixtureInvoke(command,args)}});}
 await context.route('**/api/**',async route=>{const req=route.request(),p=new URL(req.url()).pathname;if(req.method()==='GET')return route.fulfill({json:await readAsync(req.url())});if(p==='/api/dictation')return route.fulfill({json:await transcribe()}).catch(()=>{});if(p==='/api/send')return route.fulfill({json:send(req.postDataJSON())});throw Error('Unexpected mutation');});
 await page.goto(base+'/#token=fixture');if(native){await page.locator('#ssh-target').fill('fixture.example');await page.locator('#server-token').fill('fixture');await page.locator('#connect-button').click();}
 await page.waitForFunction(()=>threads.length&&!busy);await page.evaluate(id=>selectThread(id),id);await page.waitForFunction(()=>statusReady.has(selected)&&dictProviders.length&&!busy);
 await page.evaluate(()=>{
  const button=document.getElementById('handsfree'),toggle=button.onclick;
  button.onclick=event=>{window.insideVoiceGesture=event.isTrusted;try{return toggle.call(button,event);}finally{window.insideVoiceGesture=false;}};
 });
 async function refresh(){
  // Do not let the periodic poll take the refresh slot between two Playwright calls.
  await page.evaluate(async()=>{
   const deadline=performance.now()+5000;
   while(busy){
    if(performance.now()>=deadline)throw Error('Timed out waiting for the in-flight refresh');
    await new Promise(resolve=>requestAnimationFrame(resolve));
   }
   await refresh();
  });
 }
 async function recording(){await page.waitForFunction(()=>dictRecorder?.state==='recording');}
 async function finishClip(text){transcript=text;release=null;await page.evaluate(()=>{vadVoice=150;dictStop();});await page.waitForFunction(()=>dictPending);}
 async function resolveClip(){while(!release)await new Promise(resolve=>setTimeout(resolve,5));release();await page.waitForFunction(()=>!dictPending);}
 await page.locator('#handsfree').click();await recording();assert.equal(await page.locator('#auto-read').isChecked(),true);
 assert.equal(await page.locator('#dict-record .dict-stop').evaluate(node=>getComputedStyle(node).animationName),'dict-pulse','Stop microphone pulses only while recording');
 await finishClip('First draft');const opens=await page.evaluate(()=>window.opens);
 assert.equal(await page.evaluate(()=>window.activeTracks),0,'Microphone track is muted while transcription runs');
 assert.equal(await page.evaluate(()=>window.grantedTracks),1,'Granted stream is retained for the active hands-free session');
 assert.equal(await page.evaluate(()=>dictRecorder),null,'No recorder runs during transcription');
 assert.equal(await page.locator('#dict-record .dict-stop').evaluate(node=>getComputedStyle(node).animationName),'none','Paused/transcribing Stop is steady, not flashing');
 await page.evaluate(()=>{resumeHandsfree(voiceEpoch);void startDictation();});await page.waitForTimeout(80);assert.equal(await page.evaluate(()=>window.opens),opens,'Transcription cannot overlap another capture');
 await resolveClip();await recording();assert.equal(await page.locator('#prompt').inputValue(),'First draft');assert.equal(await page.evaluate(()=>window.cues.length),1,'Spoken readiness follows draft transcription');
 assert.equal(await page.evaluate(()=>window.opens),1,'Second phrase reuses the original permission grant');
 assert.deepEqual(await page.evaluate(()=>window.cues[0]),'Draft ready','Transcription says Draft ready');
 assert.match(await page.locator('#voice-readiness').textContent(),/Draft ready.*over and out/);
 await page.waitForTimeout(100);assert.match(await page.locator('#voice-readiness').textContent(),/Draft ready.*over and out/,'VAD idle tick preserves draft/command state');
 await finishClip('over and out');await resolveClip();await page.waitForFunction(()=>!sending);assert.equal(sends.length,1);assert.equal(sends[0].text,'First draft');
 const sentOpens=await page.evaluate(()=>window.opens);await refresh();await page.waitForTimeout(100);
 assert.equal(await page.evaluate(()=>window.opens),sentOpens,'Transport acceptance with old idle state is not turn completion');
 assert.equal(await page.evaluate(()=>window.cues.length),2,'Exactly one spoken confirmation after send acknowledgment');
 assert.deepEqual(await page.evaluate(()=>window.cues[1]),'Over and out','Accepted delivery says Over and out');
 await refresh();assert.equal(await page.evaluate(()=>window.cues.length),2,'Receipt polls never replay the delivery cue');
 await page.evaluate(()=>voiceTranscript('Next draft must not queue',voiceEpoch,selected));assert.equal(await page.locator('#prompt').inputValue(),'');
 status='working';await refresh();await page.evaluate(()=>{resumeHandsfree(voiceEpoch);void startDictation();});assert.equal(await page.evaluate(()=>window.activeTracks),0);
 // The latest receipt may belong to a peer while our acknowledged turn runs.
 submission={thread:id,request_id:'peer-request',state:'accepted'};await refresh();
 assert.equal(await page.evaluate(()=>voiceTurn.acknowledged),true,'Own acknowledgment survives a peer replacing latest receipt');
 messages.push({id:'answer',role:'assistant',text:'Answer available before the CLI finishes'});await refresh();
 assert.equal(await page.evaluate(()=>speaking),true,'Read-aloud starts before CLI completion');assert.equal(await page.evaluate(()=>window.activeTracks),0);
 await page.evaluate(()=>window.utterance.onend());await page.waitForTimeout(350);
 assert.equal(await page.evaluate(()=>window.activeTracks),0,'Early readback completion cannot resume the microphone while CLI works');
 assert.notEqual(await page.evaluate(()=>voiceTurn),null,'Speech completion does not clear the CLI turn gate');
 status='done';await refresh();await recording();assert.equal(await page.evaluate(()=>window.cues.length),3,'Ready for prompt is spoken after response read-aloud');
 assert.deepEqual(await page.evaluate(()=>window.cueMicCounts),[0,0,0],'Spoken announcements are never recorded');
 assert.deepEqual(await page.evaluate(()=>window.cues[2]),'Ready for prompt','CLI completion says Ready for prompt');
 assert.equal(await page.locator('#voice-readiness').textContent(),'Ready for prompt');
 // Work started elsewhere discards capture rather than transcribing/queueing it.
 status='running';await refresh();await page.waitForFunction(()=>!dictRecorder);assert.equal(await page.evaluate(()=>window.activeTracks),0);
 status='blocked';await refresh();assert.equal(await page.evaluate(()=>window.activeTracks),0);
 status='idle';await refresh();await recording();assert.equal(await page.evaluate(()=>window.cues.length),4);
 assert.equal(await page.evaluate(()=>window.opens),1,'Transcription, CLI work, readback and announcements reuse one granted stream');
 await page.evaluate(()=>voiceTranscript('Keep unsent draft',voiceEpoch,selected));
 status='working';await refresh();status='idle';await refresh();await recording();
 assert.deepEqual(await page.evaluate(()=>window.cues.at(-1)),'Draft ready','CLI pause with an unsent draft returns to command-ready, not a fresh prompt');
 assert.match(await page.locator('#voice-readiness').textContent(),/Draft ready.*over and out/);
 const beforeDiscard=await page.evaluate(()=>window.cues.length);
 await finishClip('discard');await resolveClip();await recording();
 assert.equal(await page.locator('#voice-readiness').textContent(),'Ready for prompt');
 assert.deepEqual(await page.evaluate(start=>window.cues.slice(start),beforeDiscard),['Discarded','Ready for prompt'],'Discard confirms once, then announces readiness through the normal capture gate');
 assert.deepEqual(await page.evaluate(start=>window.cueMicCounts.slice(start),beforeDiscard),[0,0],'Discard and readiness speech are never recorded');
 await refresh();await page.waitForTimeout(80);
 assert.equal(await page.evaluate(()=>window.cues.length),beforeDiscard+2,'Polls do not repeat discard readiness');
 // Cancellation prevents late transcription, announcements and capture restart.
 await finishClip('Late ignored');const beforeCancel=await page.evaluate(()=>window.cues.length);await page.locator('#handsfree').click();await resolveClip();await page.waitForTimeout(80);
 assert.equal(await page.evaluate(()=>window.activeTracks),0);assert.equal(await page.evaluate(()=>window.grantedTracks),0,'Stop releases even a muted granted stream');assert.equal(await page.evaluate(()=>window.cues.length),beforeCancel);assert.equal(await page.locator('#prompt').inputValue(),'');
 // A CLI transition during permission acquisition retains the late grant muted,
 // never starts recording, and still releases it when the user stops the mode.
 await page.evaluate(()=>window.holdMic=true);await page.locator('#handsfree').click();await page.waitForFunction(()=>dictStarting&&Boolean(window.releaseMic));status='working';await refresh();
 await page.evaluate(()=>{window.holdMic=false;window.releaseMic();});await page.waitForFunction(()=>!dictStarting);assert.equal(await page.evaluate(()=>window.activeTracks),0);
 assert.equal(await page.evaluate(()=>window.grantedTracks),1,'Busy late permission grant stays muted');
 await page.locator('#handsfree').click();assert.equal(await page.evaluate(()=>window.grantedTracks),0);status='idle';await refresh();
 // Compare the same listening state after each short phrase, not the intentional
 // change from recording to transcription. Let the normal startup hint expire.
 await page.locator('#handsfree').click();await recording();
 await page.locator('#voice-feedback').waitFor({state:'hidden',timeout:8000});
 async function readyLayout(){
  assert.equal(await page.locator('#settings-dialog').isVisible(),false);
  assert.equal(await page.locator('#voice-feedback').isVisible(),false,'Optional cues must not add feedback');
  const ready=page.locator('#voice-readiness');
  assert.equal(await ready.isVisible(),true);assert.match(await ready.innerText(),/Draft ready.*over and out/);
  return page.evaluate(()=>[$('messages').clientHeight,voiceReadiness.getBoundingClientRect().top,$('dict-record').getBoundingClientRect().top]);
 }
 await finishClip('One');await resolveClip();await recording();await refresh();const baseline=await readyLayout();
 for(const available of [false,true,false,true]){
  // Each transcription appends a newline; avoid measuring textarea growth.
  await page.locator('#prompt').fill('');
  await finishClip('Two');
  await page.evaluate(available=>{window.voiceAvailable=available;window.failCue=available;},available);
  await resolveClip();await recording();await refresh();
  assert.deepEqual(await readyLayout(),baseline,'Unavailable or blocked speech must not shift the conversation');
 }
 await page.locator('#handsfree').click();
 // Manual dictation is unavailable during CLI work, but cancellation stays usable
 // until the preceding recorder stop callback and cleanup have finished.
 status='working';await refresh();
 await page.waitForFunction(()=>!handsfree&&!dictStarting&&!dictStopping&&!dictPending&&!dictRecorder);
 assert.equal(await page.locator('#dict-record').isDisabled(),true);
 const manualOpens=await page.evaluate(()=>window.opens);await page.evaluate(()=>startDictation());assert.equal(await page.evaluate(()=>window.opens),manualOpens);
 status='idle';await refresh();assert.equal(await page.locator('#dict-record').isEnabled(),true);
 // Read-aloud baseline reset cannot erase the independent pre-send baseline.
 await page.evaluate(()=>window.failCue=false);await page.locator('#prompt').fill('Fast turn');
 await page.evaluate(()=>{document.getElementById('handsfree').click();voiceTranscript('over and out',voiceEpoch,selected);});await page.waitForFunction(()=>!sending);
 assert.equal(await page.evaluate(()=>voiceTurn.baselineKnown),true,'Immediate send after hands-free toggle retains known transcript baseline');
 messages.push({id:'fast',role:'assistant',text:'Fast answer finished between polls'});await refresh();
 if(await page.evaluate(()=>speaking))await page.evaluate(()=>window.utterance.onend());await recording();assert.equal(await page.evaluate(()=>voiceTurn),null);
 // A refresh already holding an idle listing must not accept later streaming
 // output as completion of a send that happened after that listing.
 await page.evaluate(()=>voiceTranscript('Racing turn',voiceEpoch,selected));holdMessages=true;releaseMessages=null;await page.evaluate(()=>{void refresh();});
 while(!releaseMessages)await new Promise(resolve=>setTimeout(resolve,5));
 await page.evaluate(()=>voiceTranscript('over and out',voiceEpoch,selected));await page.waitForFunction(()=>!sending);
 status='working';messages.push({id:'streaming',role:'assistant',text:'Partial streaming result'});releaseMessages();await page.waitForFunction(()=>!busy);
 if(await page.evaluate(()=>speaking))await page.evaluate(()=>window.utterance.onend());await page.waitForTimeout(350);
 assert.notEqual(await page.evaluate(()=>voiceTurn),null,'Pre-send idle listing cannot complete a later turn');assert.equal(await page.evaluate(()=>window.activeTracks),0,'Streaming text never reopens the mic on a stale idle sample');
 await refresh();status='done';await refresh();if(await page.evaluate(()=>speaking))await page.evaluate(()=>window.utterance.onend());await recording();
 await page.locator('#handsfree').click();assert.equal(await page.evaluate(()=>window.grantedTracks),0);
 // Cue playback keeps capture muted until actual completion and cannot hang.
 await page.locator('#handsfree').click();await recording();await finishClip('Draft with held spoken cue');
 await page.evaluate(()=>window.holdCue=true);await resolveClip();await page.waitForFunction(()=>voiceCuePending&&Boolean(window.cue));
 assert.equal(await page.evaluate(()=>window.activeTracks),0,'Cue speech is never captured');
 assert.equal(await page.evaluate(()=>dictRecorder),null);
 await page.waitForTimeout(80);assert.equal(await page.evaluate(()=>window.activeTracks),0);
 await page.evaluate(()=>{window.holdCue=false;window.cue.onend();});await recording();
 await finishClip('Draft after stalled cue');await page.evaluate(()=>window.holdCue=true);await resolveClip();
 await page.waitForFunction(()=>!voiceCuePending&&dictRecorder?.state==='recording',null,{timeout:7000});
 await readyLayout();
 await page.evaluate(()=>{window.holdCue=false;window.cue.onstart?.();window.cue.onend?.();});
 await page.locator('#handsfree').click();assert.equal(await page.evaluate(()=>window.grantedTracks),0);
 // Missing local speech voices get a visible fallback, never a cloud voice or tone.
 await page.locator('#handsfree').click();await recording();await finishClip('Draft without local speech');
 const cueCount=await page.evaluate(()=>window.cues.length);await page.evaluate(()=>window.voiceAvailable=false);await resolveClip();await recording();
 assert.equal(await page.evaluate(()=>window.cues.length),cueCount);
 assert.match(await page.locator('#voice-readiness').innerText(),/Draft ready/);
 assert.match(await page.locator('#voice-feedback').innerText(),/^Hands-free ON\.[^.]*\.$/,'Existing feedback is not replaced or extended');
 await page.evaluate(()=>window.voiceAvailable=true);await page.locator('#handsfree').click();
 // Stop during cue playback resolves/cancels it, and stale events cannot reopen.
 await page.locator('#handsfree').click();await recording();await finishClip('Draft before cancel');await page.evaluate(()=>window.holdCue=true);await resolveClip();
 await page.waitForFunction(()=>voiceCuePending&&Boolean(voiceCueCancel));await page.locator('#handsfree').click();
 await page.evaluate(()=>{window.holdCue=false;window.cue.onstart?.();window.cue.onend?.();});await page.waitForTimeout(80);
 assert.equal(await page.evaluate(()=>window.grantedTracks),0);assert.equal(await page.evaluate(()=>voiceCuePending),false);assert.equal(await page.evaluate(()=>handsfree),false);
 // Response readback preempts a cue without letting its late completion restart
 // recording or overwrite the response player's callbacks.
 await page.locator('#handsfree').click();await recording();await finishClip('Draft before readback');await page.evaluate(()=>window.holdCue=true);await resolveClip();
 await page.waitForFunction(()=>voiceCuePending&&Boolean(voiceCueCancel));
 await page.evaluate(()=>{window.oldCue=window.cue;window.holdCue=false;speakText('Priority response readback');window.oldCue.onend?.();});
 assert.equal(await page.evaluate(()=>speaking),true);assert.equal(await page.evaluate(()=>window.activeTracks),0);
 await page.evaluate(()=>window.utterance.onend());await recording();assert.deepEqual(await page.evaluate(()=>window.cues.at(-1)),'Draft ready');
 await page.locator('#handsfree').click();
 // Invalid clips are terminal capture errors, not retained-permission dead ends.
 for(const bytes of [0,10*1024*1024+1]){
  await page.locator('#handsfree').click();await recording();
  await page.evaluate(bytes=>{window.clipBytes=bytes;vadVoice=150;dictStop();},bytes);
  await page.waitForFunction(()=>!handsfree&&!dictRecorder&&!dictStarting);
  assert.equal(await page.evaluate(()=>window.grantedTracks),0,'Empty/oversized clip releases retained stream');
  assert.match(await page.locator('#voice-feedback').textContent(),/Microphone released/);
  await page.evaluate(()=>window.clipBytes=7);
 }
 // Every lifecycle exit releases the retained grant, including when muted.
 for(const exit of ['thread','pagehide','ended']){
  await page.locator('#handsfree').click();await recording();
  status='working';await refresh();await page.waitForFunction(()=>!dictRecorder);
  await page.evaluate(exit=>{
   if(exit==='thread')selectThread(selected);
   if(exit==='pagehide')window.dispatchEvent(new Event('pagehide'));
   if(exit==='ended')window.fixtureTracks.at(-1).endExternally();
  },exit);
  await page.waitForFunction(()=>!handsfree&&!dictRecorder&&!dictStarting);
  assert.equal(await page.evaluate(()=>window.grantedTracks),0,exit+' releases grant');
  const lastOpens=await page.evaluate(()=>window.opens);await page.waitForTimeout(80);
  assert.equal(await page.evaluate(()=>window.opens),lastOpens,exit+' never reacquires automatically');
  status='idle';await refresh();
 }
 // Delivery announcements are bound to one exact voice request and current epoch.
 await page.locator('#handsfree').click();await recording();
 const initialDeliveryCues=await page.evaluate(()=>window.cues.length);
 await page.evaluate(()=>{
  window.deliveryRequest='fixture-delivery';
  voiceSendTracking={thread:selected,requestId:window.deliveryRequest,epoch:voiceEpoch,generation:connectionGeneration,endpoint:scope()};
  for(const state of ['unknown','submitted'])voiceDelivery(selected,{thread:selected,request_id:window.deliveryRequest,state});
  voiceDelivery(selected,{thread:selected,request_id:'wrong-request',state:'accepted'});
  voiceDelivery(selected,{thread:'wrong-thread',request_id:window.deliveryRequest,state:'accepted'});
 });
 assert.equal(await page.evaluate(()=>window.cues.length),initialDeliveryCues,'Uncertain/submitted/mismatched receipts are silent');
 await page.evaluate(()=>voiceDelivery(selected,{thread:selected,request_id:window.deliveryRequest,state:'rejected',detail:'Fixture rejection'}));
 assert.equal(await page.evaluate(()=>voiceSendTracking),null);
 assert.equal(await page.evaluate(()=>window.cues.length),initialDeliveryCues,'Rejected voice send is silent');
 await page.evaluate(()=>{
  voiceSendTracking={thread:selected,requestId:window.deliveryRequest,epoch:voiceEpoch-1,generation:connectionGeneration,endpoint:scope()};
  voiceDelivery(selected,{thread:selected,request_id:window.deliveryRequest,state:'accepted'});
  voiceSendTracking={thread:selected,requestId:window.deliveryRequest,epoch:voiceEpoch,generation:connectionGeneration-1,endpoint:scope()};
  voiceDelivery(selected,{thread:selected,request_id:window.deliveryRequest,state:'accepted'});
  voiceSendTracking={thread:selected,requestId:window.deliveryRequest,epoch:voiceEpoch,generation:connectionGeneration,endpoint:'wrong-endpoint'};
  voiceDelivery(selected,{thread:selected,request_id:window.deliveryRequest,state:'observed'});
 });
 assert.equal(await page.evaluate(()=>window.cues.length),initialDeliveryCues,'Stale epoch/connection/endpoint cannot speak');
 await page.evaluate(()=>{
  window.holdCue=true;
  voiceSendTracking={thread:selected,requestId:window.deliveryRequest,epoch:voiceEpoch,generation:connectionGeneration,endpoint:scope()};
  voiceDelivery(selected,{thread:selected,request_id:window.deliveryRequest,state:'observed'});
 });
 await page.waitForFunction(()=>voiceCuePending&&voiceCueKind==='sent'&&window.cues.at(-1)==='Over and out');
 assert.equal(await page.evaluate(()=>window.activeTracks),0,'Delivery cue mutes capture');
 await page.locator('#handsfree').click();await page.evaluate(()=>{window.holdCue=false;window.cue.onend?.();});
 assert.equal(await page.evaluate(()=>window.grantedTracks),0,'Stop during delivery cue releases stream');
 assert.equal(await page.evaluate(()=>voiceSendTracking),null);
 const stoppedCues=await page.evaluate(()=>window.cues.length);
 await page.evaluate(()=>voiceDelivery(selected,{thread:selected,request_id:window.deliveryRequest,state:'accepted'}));
 assert.equal(await page.evaluate(()=>window.cues.length),stoppedCues,'Late delivery after Stop cannot speak');
 // Readback preemption does not overwrite later cue callbacks or lose the
 // already-activated speech engine (iOS gesture activation is tested separately).
 await page.locator('#handsfree').click();await recording();
 await page.evaluate(()=>{window.enforceCueGesture=true;window.speechUnlocked=true;});
 await page.evaluate(()=>{window.holdCue=true;voiceNeedsReady=true;pauseVoiceCapture();});
 await page.waitForFunction(()=>!dictRecorder);await page.evaluate(()=>resumeHandsfree(voiceEpoch));
 await page.waitForFunction(()=>voiceCuePending&&Boolean(voiceCueCancel));
 await page.evaluate(()=>{window.oldGestureCue=window.cue;speakText('Response before another voice send');});
 assert.equal(await page.evaluate(()=>voiceCueUtterance),null,'Response owns speech after cue cancellation');
 await page.evaluate(()=>{window.holdCue=false;window.oldGestureCue.onend?.();window.utterance.onend();});await recording();
 const beforeGestureDelivery=await page.evaluate(()=>window.cues.length);
 await page.evaluate(()=>{
  voiceSendTracking={thread:selected,requestId:'gesture-delivery',epoch:voiceEpoch,generation:connectionGeneration,endpoint:scope()};
  voiceDelivery(selected,{thread:selected,request_id:'gesture-delivery',state:'accepted'});
 });
 await page.waitForFunction(count=>window.cues.length===count+1&&!voiceCuePending,beforeGestureDelivery);
 assert.deepEqual(await page.evaluate(()=>window.cues.at(-1)),'Over and out','Accepted delivery still speaks after readback on an activated speech engine');
 assert.equal(await page.evaluate(()=>voiceCueUtterance),null,'Completed spoken confirmation releases its utterance');
 const beforeBlockedDelivery=await page.evaluate(()=>window.cues.length);
 await page.evaluate(()=>{
  window.failCue=true;
  voiceSendTracking={thread:selected,requestId:'blocked-delivery',epoch:voiceEpoch,generation:connectionGeneration,endpoint:scope()};
  voiceDelivery(selected,{thread:selected,request_id:'blocked-delivery',state:'accepted'});
 });
 await page.waitForFunction(()=>!voiceCuePending);
 assert.equal(await page.locator('#voice-feedback').isVisible(),false,'Blocked confirmation does not add a warning');
 assert.equal(await page.locator('#voice-readiness').isVisible(),true);
 assert.equal(await page.evaluate(()=>window.cues.length),beforeBlockedDelivery);
 assert.equal(await page.evaluate(()=>voiceSendTracking),null,'Blocked playback does not retry or re-arm the acknowledgment');
 await page.evaluate(()=>window.failCue=false);
 await page.locator('#handsfree').click();
 assert.equal(await page.evaluate(()=>voiceCueUtterance),null,'Stop releases any spoken cue');
 await page.evaluate(()=>window.enforceCueGesture=false);
 // Command names in a long prompt stay ordinary text and never pop Settings.
 await page.locator('#prompt').fill('');
 await page.locator('#handsfree').click();await recording();
 const beforeEmbedded=await page.evaluate(()=>window.cues.length);
 for(const embedded of ['Also add an acknowledgment for discard and stop listening in this long prompt.','Also add a acknowledgement for other commands. Discard and stop listening.','Explain discard, stop listening, and over and out.']){
  await page.evaluate(()=>{const input=document.getElementById('prompt');input.value='';input.dispatchEvent(new Event('input'));});
  await page.evaluate(text=>voiceTranscript(text,voiceEpoch,selected),embedded);
  assert.equal(await page.locator('#prompt').inputValue(),embedded);
  assert.equal(await page.locator('#settings-dialog').isVisible(),false);
  assert.equal(await page.evaluate(()=>handsfree),true);
 }
 assert.equal(await page.evaluate(()=>window.cues.length),beforeEmbedded,'Embedded command words do not trigger acknowledgments');
 // Acknowledgments mute capture until speech finishes; Stop never resumes it.
 await page.evaluate(()=>{window.holdCue=true;voiceTranscript('discard',voiceEpoch,selected);});
 await page.waitForFunction(()=>!dictRecorder&&voiceCueKind==='discard');
 assert.equal(await page.evaluate(()=>window.activeTracks),0);
 assert.equal(await page.evaluate(()=>window.cues.at(-1)),'Discarded');
 assert.equal(await page.locator('#prompt').inputValue(),'');
 const duringDiscard=await page.evaluate(()=>window.cues.length);
 status='working';await refresh();
 await page.evaluate(()=>{window.holdCue=false;window.cue.onend();});await page.waitForTimeout(80);
 assert.equal(await page.evaluate(()=>window.cues.length),duringDiscard,'Discard never announces readiness while CLI is working');
 assert.equal(await page.evaluate(()=>window.activeTracks),0);
 status='blocked';await refresh();await page.waitForTimeout(50);
 assert.equal(await page.evaluate(()=>window.cues.length),duringDiscard,'Blocked CLI stays silent after Discarded');
 status='idle';await refresh();await recording();
 assert.equal(await page.evaluate(()=>window.cues.at(-1)),'Ready for prompt','Readiness is deferred until the same CLI is ready');
 assert.equal(await page.evaluate(()=>window.cues.length),duringDiscard+1);
 await page.evaluate(()=>{const input=document.getElementById('prompt');input.value='Keep my draft';input.dispatchEvent(new Event('input'));window.holdCue=true;});
 await finishClip('stop listening');await resolveClip();
 await page.waitForFunction(()=>!handsfree&&!dictRecorder&&voiceCueKind==='stopped');
 assert.equal(await page.evaluate(()=>window.grantedTracks),0);
 assert.equal(await page.evaluate(()=>window.cues.at(-1)),'Stopped listening');
 assert.equal(await page.locator('#prompt').inputValue(),'Keep my draft');
 const stoppedOpens=await page.evaluate(()=>window.opens);
 await page.evaluate(()=>{window.holdCue=false;window.cue.onend();});await page.waitForTimeout(350);
 assert.equal(await page.evaluate(()=>window.opens),stoppedOpens,'Stop acknowledgment never restarts microphone');
 assert.equal(await page.evaluate(()=>voiceCueUtterance),null);
 // Stale recognition cannot speak another acknowledgment.
 const acknowledgmentCount=await page.evaluate(()=>window.cues.length);
 await page.evaluate(()=>voiceTranscript('stop listening',voiceEpoch,selected));
 assert.equal(await page.evaluate(()=>window.cues.length),acknowledgmentCount);
 // A typed no-response command exits hands-free instead of leaving a turn
 // gate that can never observe assistant output or a working state.
 await page.locator('#handsfree').click();await recording();
 await page.evaluate(()=>{document.getElementById('prompt').value='/rename NewName';document.getElementById('prompt').dispatchEvent(new Event('input',{bubbles:true}));});
 submission=null;await page.evaluate(()=>{submissions.delete(selected);save('submission',selected,null);composer();});
 await page.locator('#send-button').click();await page.waitForFunction(()=>!sending);
 assert.equal(await page.evaluate(()=>handsfree),false);assert.equal(await page.evaluate(()=>voiceTurn),null);
 assert.match(await page.locator('#voice-feedback').textContent(),/Hands-free stopped for the typed CLI command/);
 await page.locator('#handsfree').click();await recording();
 await page.evaluate(()=>{
  voiceTurn={thread:selected,requestId:'never-acknowledged',generation:connectionGeneration,endpoint:scope(),acknowledged:false,sawBusy:true,baselineKnown:true,baseline:'[]'};
  submissions.set(selected,{thread:selected,request_id:'new-peer',state:'accepted'});syncVoiceCapture(true,voiceTurn);
 });
 assert.equal(await page.evaluate(()=>handsfree),false,'Superseded uncertain receipt stops explicitly instead of stranding capture');
 assert.match(await page.locator('#voice-feedback').textContent(),/your last message was not confirmed/);
 submission=null;await page.evaluate(()=>{submissions.delete(selected);save('submission',selected,null);composer();});
 // Discard confirmation cannot announce readiness after Stop/thread change.
 for(const exit of ['stop','thread']){
  await page.locator('#handsfree').click();await recording();
  await page.evaluate(()=>{window.holdCue=true;document.getElementById('prompt').value='Discard fixture';voiceTranscript('discard',voiceEpoch,selected);});
  await page.waitForFunction(()=>!dictRecorder&&voiceCueKind==='discard');
  const count=await page.evaluate(()=>window.cues.length);
  await page.evaluate(exit=>{window.lateDiscardCue=window.cue;if(exit==='stop')stopHandsfree();else selectThread(selected);window.holdCue=false;window.lateDiscardCue.onend?.();},exit);
  await page.waitForTimeout(80);assert.equal(await page.evaluate(()=>window.cues.length),count,exit+' cancels pending discard readiness');
  assert.equal(await page.evaluate(()=>window.grantedTracks),0);
 }
 await page.locator('#handsfree').click();await recording();
 const beforeExpired=await page.evaluate(()=>window.cues.length);
 await page.evaluate(()=>voiceDelivery(selected,{thread:selected,request_id:'expired',state:'discarded'}));
 assert.equal(await page.evaluate(()=>window.cues.length),beforeExpired,'Expired delivery metadata is not the voice discard command');
 await page.evaluate(()=>clearConnectionView());
 assert.equal(await page.evaluate(()=>window.grantedTracks),0,'Disconnect clears retained microphone');
 assert.equal(await page.evaluate(()=>handsfree),false);
 assert.equal(await page.locator('#voice-readiness').isVisible(),false,'Readiness line disappears when hands-free ends');
 assert.equal(sends.length,4);assert.equal(await page.evaluate(()=>window.oscillators),0,'No tone fallback is synthesized');assert.deepEqual(await page.evaluate(()=>[...new Set(window.cues)].sort()),['Discarded','Draft ready','Over and out','Ready for prompt','Stopped listening'],'Only the requested local spoken cues are used');assert.deepEqual(errors,[]);await context.close();console.log('PASS: sequential voice turns, transcription/CLI mic exclusion, idle/ack gap, readback-before-announcement, canceled/late permission, blocked cue ('+JSON.stringify({native,mobile})+')');
}
(async()=>{const server=http.createServer((req,res)=>{const name=new URL(req.url,'http://fixture').pathname.slice(1)||'index.html';if(!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name))return res.writeHead(404).end();res.setHeader('Content-Type',name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(path.join(root,name)));});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const home=fs.mkdtempSync(path.join(os.tmpdir(),'harken-voice-turns-'));const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_BIN||'/usr/bin/google-chrome',args:['--no-sandbox'],env:{...process.env,HOME:home}});try{const base='http://127.0.0.1:'+server.address().port;for(const options of [{},{mobile:true},{native:true}])await scenario(browser,base,options);}finally{await browser.close();await new Promise(resolve=>server.close(resolve));fs.rmSync(home,{recursive:true,force:true});}})().catch(error=>{console.error(error);process.exitCode=1;});
