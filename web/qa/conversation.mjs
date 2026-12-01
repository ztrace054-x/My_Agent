import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
const debugPort=process.env.SORA_QA_DEBUG_PORT || '9222';
const appPort=process.env.SORA_QA_PORT || '8001';
let pages=[];
for(let i=0;i<100&&!pages.length;i++){try{pages=(await(await fetch('http://127.0.0.1:'+debugPort+'/json/list')).json()).filter(target=>target.type==='page' && !target.url.startsWith('chrome-extension:'))}catch{} await new Promise(r=>setTimeout(r,200));}
const ws=new WebSocket(pages[0].webSocketDebuggerUrl);
await new Promise(r=>ws.onopen=r);
let id=0;const pending=new Map(),urls=new Set(),errors=[],authResponses=[];
ws.onmessage=({data})=>{const msg=JSON.parse(data);if(msg.id){pending.get(msg.id)(msg);pending.delete(msg.id)}if(msg.method==='Network.requestWillBeSent')urls.add(msg.params.request.url);if(msg.method==='Network.responseReceived' && msg.params.response.url.includes('/api/v1/auth/'))authResponses.push([new URL(msg.params.response.url).pathname,msg.params.response.status]);if(msg.method==='Runtime.exceptionThrown')errors.push(msg.params.exceptionDetails.text);};
async function cmd(method,params={}){const key=++id;const result=new Promise(r=>pending.set(key,r));ws.send(JSON.stringify({id:key,method,params}));const msg=await result;if(msg.error)throw Error(JSON.stringify(msg.error));return msg.result;}
async function js(expression){const r=await cmd('Runtime.evaluate',{expression,returnByValue:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;}
async function until(e){for(let i=0;i<60;i++){if(await js(e))return;await new Promise(r=>setTimeout(r,80));}throw Error('Timeout '+e+' at '+await js('location.href')+' '+JSON.stringify(errors));}
async function click(s){await js('document.querySelector('+JSON.stringify(s)+').click()');}
async function size(width,height){await cmd('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});}
await cmd('Network.enable');await cmd('Runtime.enable');await cmd('Page.enable');await size(1366,860);await cmd('Page.navigate',{url:'http://127.0.0.1:'+appPort+'/'});await until("document.querySelector('#owner-login')?.open");await js("document.querySelector('#owner-password').value='synthetic browser fixture password'");await click('#owner-submit');await until("!!document.querySelector('#send')");console.log(await js('navigator.userAgent'));
await until("document.querySelector('#context').innerText.includes('DEMO / MOCK')");
await click('#new');await until("!document.querySelector('#draft').disabled");
async function send(text){await js("document.querySelector('#draft').value="+JSON.stringify(text)+";document.querySelector('#draft').dispatchEvent(new Event('input'));document.querySelector('#send').click()");}
await send("Browser integration");await until("document.querySelector('#thread').innerText.includes('Synthetic reply') && !document.querySelector('#live')");
await cmd('Page.reload');await until("document.querySelector('#thread')?.innerText.includes('Synthetic reply')");
await send("Reconnect fixture");
await until("document.querySelector('#stream')?.textContent.includes('Reconnect prefix')");
await cmd('Page.reload');
await until("document.querySelector('#stream')?.textContent.includes('Reconnect prefix')");
await until("document.querySelector('#thread')?.innerText.includes('Reconnect prefix and tail') && !document.querySelector('#live')");
assert.equal(await js("document.querySelector('#thread').innerText.match(/Reconnect prefix/g).length"),1);
await send("wait");await until("!!document.querySelector('#cancel')");await click('#cancel');await until("document.querySelector('#thread').innerText.includes('cancelled') && !document.querySelector('#live')");
await send("fail");await until("document.querySelector('#thread').innerText.includes('provider_error') && !document.querySelector('#live')");
assert.equal(await js("document.body.innerText.includes('fake-private-credential')"),false);
await send("Recovery after provider error");await until("document.querySelector('#thread').innerText.match(/Synthetic reply/g)?.length===2 && !document.querySelector('#live')");
const signedOut="document.querySelector('#owner-login')?.open && document.querySelector('#logout').hidden && getComputedStyle(document.querySelector('.shell')).display==='none' && !document.querySelector('#thread') && !document.body.innerText.includes('Browser integration')";
await click('#logout');try{await until(signedOut);}catch(error){console.error(authResponses,await js("document.querySelector('#logout')?.textContent"));ws.close();throw error;}
if(process.env.SORA_QA_DB_PATH_FILE){
 const database=readFileSync(process.env.SORA_QA_DB_PATH_FILE,'utf8');
 const python=process.env.SORA_QA_PYTHON || 'python3';
 const origin='http://127.0.0.1:'+appPort;
 const revoke=()=>execFileSync(python,['-m','app.conversation.auth','revoke','--db',database]);
 const expire=()=>execFileSync(python,['-c',`
import sqlite3, sys
from pathlib import Path
from app.conversation.auth import auth_path
with sqlite3.connect(auth_path(Path(sys.argv[1])).as_uri() + '?mode=rw', uri=True) as db:
    db.execute('UPDATE sessions SET expires=0')
`,database]);
 async function signIn(){
   await js("document.querySelector('#owner-password').value='synthetic browser fixture password'");
   await click('#owner-submit');
   await until("document.querySelector('#thread')?.innerText.includes('Browser integration') && !document.querySelector('#draft').disabled");
 }
 async function invalidatedLogout(invalidate){
   await signIn();
   await invalidate();
   await click('#logout');
   await until(signedOut);
   assert.deepEqual(authResponses.findLast(([route])=>route==='/api/v1/auth/logout'),['/api/v1/auth/logout',401]);
 }
 await invalidatedLogout(expire);
 await invalidatedLogout(revoke);
 await invalidatedLogout(async()=>{
   const response=await fetch(origin+'/api/v1/auth/login',{method:'POST',headers:{
     Origin:origin,'Content-Type':'application/json','X-MY-Agent':'1'
   },body:JSON.stringify({password:'synthetic browser fixture password'})});
   assert.equal(response.status,200);
 });
 await signIn();
 await cmd('Network.emulateNetworkConditions',{offline:true,latency:0,downloadThroughput:-1,uploadThroughput:-1});
 await click('#logout');
 await until("document.querySelector('#logout-error').textContent.includes('Network error') && !document.querySelector('#logout').disabled");
 assert(await js("document.querySelector('#thread').innerText.includes('Browser integration')"));
 await cmd('Network.emulateNetworkConditions',{offline:false,latency:0,downloadThroughput:-1,uploadThroughput:-1});
 await click('#logout');await until(signedOut);
 await signIn();
 await send('wait');
 await until("document.querySelector('#stream')?.innerText.includes('Synthetic')");
 expire();
 await until(signedOut);
 await signIn();
 revoke();
 await cmd('Page.reload');
 await until(signedOut);
 console.log('PASS expired, CLI-revoked and replaced sessions, network failure, stream expiry and revoked reload.');
}
assert.deepEqual(errors,[]);console.log('PASS new chat, browser submission, SSE reply, reload recovery, cancel, provider error and recovery, normal logout and mock identity.');ws.close();
