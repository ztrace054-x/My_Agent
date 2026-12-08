import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
const debugPort=process.env.SORA_QA_DEBUG_PORT || '9222';
const appPort=process.env.SORA_QA_PORT || '8001';
let pages=[];
for(let i=0;i<100&&!pages.length;i++){try{pages=(await(await fetch('http://127.0.0.1:'+debugPort+'/json/list')).json()).filter(target=>target.type==='page' && !target.url.startsWith('chrome-extension:'))}catch{} await new Promise(r=>setTimeout(r,200));}
const ws=new WebSocket(pages[0].webSocketDebuggerUrl);
await new Promise(r=>ws.onopen=r);
let id=0;const pending=new Map(),urls=new Set(),errors=[],policyErrors=[];
ws.onmessage=({data})=>{const msg=JSON.parse(data);if(msg.id){pending.get(msg.id)(msg);pending.delete(msg.id)}if(msg.method==='Network.requestWillBeSent')urls.add(msg.params.request.url);if(msg.method==='Log.entryAdded' && msg.params.entry.source==='security')policyErrors.push(msg.params.entry.text);if(msg.method==='Runtime.exceptionThrown')errors.push(msg.params.exceptionDetails.text);};
async function cmd(method,params={}){const key=++id;const result=new Promise(r=>pending.set(key,r));ws.send(JSON.stringify({id:key,method,params}));const msg=await result;if(msg.error)throw Error(JSON.stringify(msg.error));return msg.result;}
async function js(expression){const r=await cmd('Runtime.evaluate',{expression,returnByValue:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;}
async function until(e){for(let i=0;i<60;i++){if(await js(e))return;await new Promise(r=>setTimeout(r,80));}throw Error('Timeout '+e+' at '+await js('location.href')+' '+JSON.stringify(errors));}
async function click(s){await js('document.querySelector('+JSON.stringify(s)+').click()');}
async function size(width,height){await cmd('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});}

async function fill(selector,value) {
  await js(`document.querySelector(${JSON.stringify(selector)}).value=${JSON.stringify(value)};
    document.querySelector(${JSON.stringify(selector)}).dispatchEvent(new Event('input',{bubbles:true}))`);
}
async function send(text) {
  await fill('#input',text);
  await click('#send');
}
async function navigate(view) {
  await js('window.soraShow('+JSON.stringify(view)+')');
}
async function form(name,fields) {
  const selector = `#workspace-body form:has([name="${name}"])`;
  for (const [key,value] of Object.entries(fields)) {
    if (typeof value === 'boolean') {
      await js(`document.querySelector(${JSON.stringify(selector+` [name="${key}"]`)}).checked=${value}`);
    } else await fill(selector+` [name="${key}"]`,value);
  }
  await js(`document.querySelector(${JSON.stringify(selector)}).requestSubmit()`);
}
const origin = 'http://127.0.0.1:'+appPort;

try {
  await cmd('Network.enable');
  await cmd('Runtime.enable');
  await cmd('Log.enable');
  await size(1366,860);
  await cmd('Page.navigate',{url:origin+'/'});
  await until("!!document.querySelector('.se-pull')");
  assert(await js("document.getElementById('sora-app').inert"));
  const denied = await cmd('Runtime.evaluate',{expression:"fetch('/api/v1/workspaces').then(r=>r.status)",awaitPromise:true,returnByValue:true});
  assert.equal(denied.result.value,401);
  await click('.se-pull');
  await click('.se-enter');
  await until("!document.querySelector('#sora-password').hidden");
  await fill('#sp-pass','synthetic wrong fixture password');
  await click('.sp-form .sp-submit');
  await until("document.querySelector('.sp-shell').dataset.step==='error'");
  await fill('#sp-pass','synthetic browser fixture password');
  await click('.sp-form .sp-submit');
  await until("!document.querySelector('.sp-success').hidden");
  await click('.sp-continue');
  await until("document.querySelector('#modelName').textContent.includes('fixture')");
  await until("[...document.fonts].some(font=>font.family==='Manrope' && font.status==='loaded')");
  await until("document.querySelector('.orb-flight')?.hidden");
  assert(await js("!document.getElementById('sora-app').inert && !!document.querySelector('#orb-trigger')"));
  await click('#orb-trigger');
  await click('#orb-popover [data-chat-mode="normal"]');
  await send('Browser integration');
  await until("document.querySelector('#stream').textContent.includes('Synthetic reply') && document.querySelector('#stop').hidden");
  await until("!!document.querySelector('#list .item')");
  await click('#new');
  await click('#list .item');
  await until("document.querySelector('#stream').textContent.includes('Synthetic reply')");
  await send('wait');
  await until("!document.querySelector('#stop').hidden");
  await click('#stop');
  await until("document.querySelector('#stream').textContent.includes('cancelled') && document.querySelector('#stop').hidden");

  await navigate('models');
  await until("document.querySelector('#provider-select').options.length===2");
  await fill('#provider-select','Fixture alternate');
  await click('#mSave');
  await until("document.querySelector('#modelName').textContent.includes('fixture-alternate')");

  await navigate('knowledge');
  await until("document.querySelector('#knowledge-body').textContent.includes('calibration.txt')");
  await fill('#knowledge-body [name=query]','calibration');
  await js("document.querySelector('#knowledge-body form:has([name=query])').requestSubmit()");
  await until("document.querySelector('#knowledge-body').textContent.includes('K1')");
  const {root} = await cmd('DOM.getDocument');
  const {nodeId} = await cmd('DOM.querySelector',{nodeId:root.nodeId,selector:'#knowledge-body [type=file]'});
  await cmd('DOM.setFileInputFiles',{nodeId,files:[fileURLToPath(new URL('./demo-note.txt',import.meta.url))]});
  await js("document.querySelector('#knowledge-body [name=approve]').checked=true;document.querySelector('#knowledge-body form:has([type=file])').requestSubmit()");
  await until("document.querySelector('#knowledge-body').textContent.includes('demo-note.txt')");

  await navigate('chat');
  await send('/kb calibration');
  await until("document.querySelector('#stream').textContent.includes('synthetic calibration interval') && document.querySelector('#stop').hidden");
  await click('[data-mode=research]');
  await send('calibration interval');
  await until("document.querySelector('#stream').textContent.includes('Research findings') && document.querySelector('#stop').hidden");

  await navigate('manual');
  await until("!!document.querySelector('#workspace-body [name=kind]')");
  await form('kind',{kind:'pentest',name:'Local assessment'});
  await until("!!document.querySelector('#workspace-body [name=host]')");
  await form('host',{host:'example.org'});
  await until("document.querySelector('#workspace-body [name=target]')?.list?.options[0]?.label==='example.org'");
  await form('notes',{title:'Denied plan',notes:'No grant'});
  await until("document.querySelector('#workspace-body').textContent.includes('authorization required')");
  await form('written_permission',{written_permission:'Fixture grant',rules_of_engagement:'Review supplied records',
    expires:'2099-01-01T00:00:00Z',assessment_plan:true,approve:true});
  await until("[...document.querySelectorAll('#workspace-body h3')].some(el=>el.textContent==='authorization')");
  await form('text',{text:'Workspace note fixture'});
  await until("[...document.querySelectorAll('#workspace-body h3')].some(el=>el.textContent==='context')");
  await fill('#workspace-body [name=query]','fixture');
  await js("document.querySelector('#workspace-body form:has([name=query])').requestSubmit()");
  await until("document.querySelector('#workspace-body').textContent.includes('Workspace note fixture')");
  await form('notes',{title:'Approved plan',notes:'Review supplied records'});
  await until("[...document.querySelectorAll('#workspace-body h3')].some(el=>el.textContent==='plan')");
  await form('description',{title:'Recorded finding',description:'Fixture finding text'});
  await until("[...document.querySelectorAll('#workspace-body h3')].some(el=>el.textContent==='finding')");
  await navigate('findings');
  await until("document.querySelector('#fList').textContent.includes('Recorded finding')");
  await click('#fList .btn');
  await until("!!document.querySelector('#aBody [name=text]')");
  await fill('#aBody [name=name]','Fixture evidence');
  await fill('#aBody [name=text]','<img src=x> literal evidence');
  await js("document.querySelector('#aBody form').requestSubmit()");
  await until("document.querySelector('#aBody').textContent.includes('<img src=x> literal evidence')");
  assert.equal(await js("document.querySelector('#aBody img')===null"),true);
  await navigate('manual');
  await form('kind',{kind:'bug_bounty',name:'Separate program'});
  await until("document.querySelector('#workspace-body select').selectedOptions[0]?.text.includes('Separate program')");
  await navigate('findings');
  await until("document.querySelector('#fList').textContent.includes('No findings recorded')");
  assert.equal(await js("document.querySelector('#aBody').textContent.includes('Fixture evidence')"),false);

  await size(390,844);
  assert(await js('document.documentElement.scrollWidth<=innerWidth'));
  await js("document.querySelector('[data-chat-history]').click()");
  assert(await js("getComputedStyle(document.querySelector('#history')).display==='flex'"));
  await click('#log-out');
  await until("!!document.querySelector('.se-pull') && document.getElementById('sora-app').inert");
  const session = await cmd('Runtime.evaluate',{expression:"fetch('/api/v1/auth/session').then(r=>r.status)",awaitPromise:true,returnByValue:true});
  assert.equal(session.result.value,401);
  assert.deepEqual(errors,[]);
  assert.deepEqual(policyErrors,[]);
  assert([...urls].every(url=>url.startsWith(origin+'/') || url==='data:,'));
  console.log('PASS real owner auth, chat history, SSE and cancellation, provider switching, Knowledge Base, cited RAG and research, workspace scope, findings, evidence isolation, mobile history, and local assets');
} finally {
  ws.close();
}
