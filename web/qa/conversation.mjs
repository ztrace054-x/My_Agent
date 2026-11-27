import assert from 'node:assert/strict';
let pages=[];
for(let i=0;i<100&&!pages.length;i++){try{pages=await(await fetch('http://127.0.0.1:9222/json/list')).json()}catch{} await new Promise(r=>setTimeout(r,200));}
const ws=new WebSocket(pages[0].webSocketDebuggerUrl);
await new Promise(r=>ws.onopen=r);
let id=0;const pending=new Map(),urls=new Set(),errors=[];
ws.onmessage=({data})=>{const msg=JSON.parse(data);if(msg.id){pending.get(msg.id)(msg);pending.delete(msg.id)}if(msg.method==='Network.requestWillBeSent')urls.add(msg.params.request.url);if(msg.method==='Runtime.exceptionThrown')errors.push(msg.params.exceptionDetails.text);};
async function cmd(method,params={}){const key=++id;const result=new Promise(r=>pending.set(key,r));ws.send(JSON.stringify({id:key,method,params}));const msg=await result;if(msg.error)throw Error(JSON.stringify(msg.error));return msg.result;}
async function js(expression){const r=await cmd('Runtime.evaluate',{expression,returnByValue:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;}
async function until(e){for(let i=0;i<60;i++){if(await js(e))return;await new Promise(r=>setTimeout(r,80));}throw Error('Timeout '+e+' '+JSON.stringify(errors));}
async function click(s){await js('document.querySelector('+JSON.stringify(s)+').click()');}
async function size(width,height){await cmd('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});}
await cmd('Network.enable');await cmd('Runtime.enable');await cmd('Page.enable');await size(1366,860);await cmd('Page.navigate',{url:'http://127.0.0.1:8000/'});await until("!!document.querySelector('#send')");console.log(await js('navigator.userAgent'));
await until("document.querySelector('#context').innerText.includes('DEMO / MOCK')");
await click('#new');await until("!document.querySelector('#draft').disabled");
async function send(text){await js("document.querySelector('#draft').value="+JSON.stringify(text)+";document.querySelector('#draft').dispatchEvent(new Event('input'));document.querySelector('#send').click()");}
await send("Browser integration");await until("document.querySelector('#thread').innerText.includes('Synthetic reply') && !document.querySelector('#live')");
await cmd('Page.reload');await until("document.querySelector('#thread')?.innerText.includes('Synthetic reply')");
await send("wait");await until("!!document.querySelector('#cancel')");await click('#cancel');await until("document.querySelector('#thread').innerText.includes('cancelled') && !document.querySelector('#live')");
assert.deepEqual(errors,[]);console.log('PASS new chat, browser submission, SSE reply, reload recovery, cancel and mock identity.');ws.close();
