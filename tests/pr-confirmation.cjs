'use strict';
// Drive the Harken-owned PR confirmation, never a browser-native dialog.
const assert=require('node:assert/strict');
async function waitForPrConfirmation(page){
 const dialog=page.locator('#pr-confirm-dialog');
 await dialog.waitFor({state:'visible'});
 assert.equal(await dialog.evaluate(node=>node.open&&node.matches(':modal')),true,'PR confirmation is a real modal');
 const message=await page.locator('#pr-confirm-message').textContent();
 async function finish(selector){
  await page.locator(selector).click();
  await dialog.waitFor({state:'hidden'});
 }
 return{type:()=>'confirm',message:()=>message,accept:()=>finish('#pr-confirm-accept'),dismiss:()=>finish('#pr-confirm-cancel')};
}
module.exports={waitForPrConfirmation};
