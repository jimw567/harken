'use strict';
// Drive the Harken-owned PR confirmation, never a browser-native dialog.
const assert=require('node:assert/strict');
async function waitForPrConfirmation(page){
 const dialog=page.locator('#pr-confirm-dialog');
 await dialog.waitFor({state:'visible'});
 assert.equal(await dialog.evaluate(node=>node.open&&node.matches(':modal')),true,'PR confirmation is a real modal');
 const message=await page.locator('#pr-confirm-message').innerText();
 const {url,title,prompt}=await page.evaluate(()=>{
  const opener=currentProjectPrButton(pendingPrConfirmation.button);
  return {url:opener.prContext.url,title:opener.title,prompt:opener.prPrompt};
 });
 const [action,target,...pins]=message.split('\n');
 assert(action.length<=110&&action.includes('?'),'Short action with at most a brief consequence');
 assert.equal(target,url,'Exact PR URL on its own line');
 assert(pins.length<=2&&pins.every(line=>/^(Target branch|Selected source head): .+$/.test(line)),'Only target pins follow the URL');
 assert(title.includes(prompt),'Full action prompt remains in the tooltip');
 async function finish(selector){
  await page.locator(selector).click();
  await dialog.waitFor({state:'hidden'});
 }
 return{type:()=>'confirm',message:()=>message,tooltip:()=>title,accept:()=>finish('#pr-confirm-accept'),dismiss:()=>finish('#pr-confirm-cancel')};
}
module.exports={waitForPrConfirmation};
