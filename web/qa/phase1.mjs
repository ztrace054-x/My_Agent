import {chromium} from 'playwright';
import assert from 'node:assert/strict';
import {mkdirSync} from 'node:fs';
const output=process.env.SORA_QA_OUTPUT || '/tmp/sora-phase1-qa';mkdirSync(output,{recursive:true});
const browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true,args:['--no-sandbox']});
assert.equal((await(await fetch('http://127.0.0.1:8002/api/v1/provider')).json()).model,'fixture','Only run destructive QA against the disposable fixture');
const page=await browser.newPage({viewport:{width:1440,height:960}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
const waitReady=async()=>{await page.waitForSelector('#draft:not([disabled])');};
const send=async(text)=>{await page.fill('#draft',text);await page.click('#send');await page.waitForSelector('#live',{state:'detached'});await page.waitForFunction(()=>document.querySelector('#thread').textContent.includes('Synthetic reply'));};
for(const chat of await(await fetch('http://127.0.0.1:8002/api/v1/conversations')).json())await fetch('http://127.0.0.1:8002/api/v1/conversations/'+chat.id+'/delete',{method:'POST',headers:{'Content-Type':'application/json','X-MY-Agent':'1'},body:'{}'});
await page.goto('http://127.0.0.1:8002');await waitReady();
await page.screenshot({path:output+' /sora-desktop.png'});
await page.click('#new');await waitReady();await send('Plan a thoughtful workspace');
await page.click('[aria-label="Rename current chat"]');await page.fill('#chat-title','Workspace planning');await page.click('#confirm');await page.waitForSelector('dialog',{state:'hidden'});assert.equal(await page.textContent('#crumb'),'Workspace planning');
await page.reload();await waitReady();assert.equal(await page.textContent('#crumb'),'Workspace planning');assert.match(await page.textContent('#thread'),/Synthetic reply/);
await page.click('#new');await waitReady();await send('A second conversation');
await page.getByRole('button',{name:'Workspace planning',exact:false}).first().click();await waitReady();assert.equal(await page.textContent('#crumb'),'Workspace planning');
await page.click('[aria-label="Delete current chat"]');await page.click('#dismiss');assert.equal(await page.textContent('#crumb'),'Workspace planning');
// A failed mutation keeps the dialog and current conversation intact.
await page.route('**/api/v1/conversations/*/delete',route=>route.fulfill({status:500,contentType:'application/json',body:'{"error":"service_error"}'}));
await page.click('[aria-label="Delete current chat"]');await page.click('#confirm');await page.waitForFunction(()=>document.querySelector('#dialog-error').textContent.includes('not deleted'));assert.equal(await page.textContent('#crumb'),'Workspace planning');
await page.unroute('**/api/v1/conversations/*/delete');await page.click('#confirm');await page.waitForSelector('dialog',{state:'hidden'});await waitReady();await page.waitForFunction(()=>document.querySelector('#crumb').textContent==='A second conversation');
await page.reload();await waitReady();assert.doesNotMatch(await page.textContent('#recent'),/Workspace planning/);
// Loading and open failure do not discard the current conversation or draft.
await page.fill('#draft','Unsent note');
await page.route('**/api/v1/conversations/*',route=>route.request().method()==='GET'?route.fulfill({status:500,contentType:'application/json',body:'{"error":"service_error"}'}):route.continue());
await page.locator('[data-id]').first().click();await waitReady();assert.equal(await page.inputValue('#draft'),'Unsent note');assert.equal(await page.textContent('#crumb'),'A second conversation');await page.unroute('**/api/v1/conversations/*');
await page.fill('#draft','wait');await page.click('#send');await page.waitForSelector('#cancel');await page.click('#cancel');await page.waitForSelector('#live',{state:'detached'});assert.match(await page.textContent('#thread'),/cancelled/);
await page.route('**/api/v1/conversations/*',async route=>{
 const response=await route.fetch(),data=await response.json();
 if(data.messages)data.messages.push({id:'render-check',role:'assistant',text:'# Readable responses\nUse `safe()` and **clear text**.\n- First step\n- Second step\n> A useful note\n```js\nconst safe = "<script>alert(1)</script>";\n```\n<img src=x onerror=alert(1)>',time:new Date().toISOString(),state:'completed',error:null,provider:'DEMO / MOCK'});
 await route.fulfill({response,json:data});
});
await page.locator('[data-id]').first().click();await waitReady();
assert.equal(await page.locator('.message-body ul li').count(),2);assert.equal(await page.locator('.message-body pre code').count(),1);assert.equal(await page.locator('.message-body img,.message-body script').count(),0);
await page.screenshot({path:output+' /sora-conversation.png'});
for(const [width,height] of [[390,844],[320,740],[768,1024],[1440,960]]){
 await page.setViewportSize({width,height});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,`overflow at ${width}`);
 const box=await page.locator('#send').boundingBox();assert.ok(box.y+box.height<=height,`composer at ${width}`);
 if(width<=390){await page.click('#menu');await page.waitForSelector('body.open');await page.keyboard.press('Escape');assert.equal(await page.locator('body.open').count(),0);}
 if(width===390)await page.screenshot({path:output+' /sora-mobile.png'});
}
await page.unroute('**/api/v1/conversations/*');
await page.click('[aria-label="Delete current chat"]');await page.click('#confirm');await page.waitForSelector('dialog',{state:'hidden'});await page.waitForFunction(()=>document.querySelector('#crumb').textContent==='New chat');assert.match(await page.textContent('#thread'),/What’s on your mind/);
assert.deepEqual(errors,[]);console.log('PASS: new chat; send/SSE; rename/reload; switch; deletion cancel; delete failure/retry; persisted deletion/reload; open failure/draft preservation; stream cancellation; empty state; 320/390/768/1440 layouts; mobile menu; no browser errors.');await browser.close();
