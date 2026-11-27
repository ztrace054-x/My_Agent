import {MockService,findings} from './mock.js';
                                                                    
const $=(selector       )=>document.querySelector(selector)               ;
const esc=(s       )=>s.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c] ));
const paths                      ={Conversation:'M3 4h18v13H9l-6 4z',Projects:'M3 6h7l2 3h9v11H3z','Knowledge Base':'M3 4q5-1 9 2 4-3 9-2v15q-5-1-9 2-4-3-9-2z M12 6v15','Security Findings':'M12 2l8 3v6q0 6-8 11-8-5-8-11V5z M12 7v5m0 3v1',Settings:'M3 7h18M3 17h18M8 4v6m8 4v6',link:'M8 7v-3m8 3v-3M6 8h12v3a6 6 0 01-12 0zM12 17v4',model:'M4 4h16v16H4zM8 8h8v8H8z',attach:'M8 14l7-7q4-4 6 0 1 2-1 4l-9 9q-4 4-7 0-2-3 0-6l9-9',send:'M12 20V4m-7 7 7-7 7 7',code:'M8 6l-6 6 6 6m8-12 6 6-6 6',arrow:'M5 18L18 5M7 5h11v11'};
const icon=(n       )=>'<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[n]+'"/></svg>';
const service                  = new MockService();
let current             =service.create(),section='Conversation',file='',draft='',busy=false,error='',partial='',selectedFinding='',enter=true,settingsTab='AI Providers';
const tabs=['Conversation','Projects','Knowledge Base','Security Findings','Settings'];
const settings=['AI Providers','Model preferences','RAG configuration','Data privacy','Usage limits','Application settings'];
function markdown(text       ){
 return text.split('```').map((part,i)=>i%2?'<pre><code>'+esc(part.replace(/^\w*\n/,''))+'</code></pre>':esc(part).split('\n').map(line=>line.startsWith('### ')?'<h3>'+line.slice(4)+'</h3>':line?'<p>'+line.replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>').replace(/^- /,'• ')+'</p>':'').join('')).join('');
}
function chrome(){
 $('#crumb').textContent=section;
 $('#nav').innerHTML=tabs.map(t=>'<button data-page="'+t+'" '+(section===t?'aria-current="page"':'')+'>'+icon(t)+t+'</button>').join('');
 $('#recent').innerHTML=service.list().filter(r=>r.messages.length).map(r=>'<button '+(busy?'disabled ':'')+'data-id="'+r.id+'">'+icon('Conversation')+esc(r.title)+'</button>').join('')||'<small>Your chats appear here.</small>';
 $('#context').innerHTML='<div class="label">WORKSPACE CONTEXT</div><div class="project">'+icon('Projects')+'<div>MY_AGENT<small>Local project</small></div></div><div class="label">CONNECTIONS</div>'+[['link','Provider'],['model','Model'],['Knowledge Base','Knowledge base']].map(([i,n])=>'<div class="status">'+icon(i)+'<span>'+n+'</span><em>Not connected</em></div>').join('')+'<hr><div class="label">RECENT FINDINGS　<span>02</span></div>'+findingCards()+'<button class="textbtn" data-page="Security Findings">View findings →</button>';
}
function findingCards(){return findings.map(f=>'<button class="finding" data-find="'+f.id+'"><span class="meta">'+f.id+'　·　DEMO</span><b>'+f.title+'</b><span class="severity '+f.severity+'">'+f.severity+'</span></button>').join('');}
function orb(){
 const canvas=$('#orb')                     ;if(!canvas)return;
 const ctx=canvas.getContext('2d');if(!ctx)return;
 const w=canvas.width=600,h=canvas.height=360;ctx.clearRect(0,0,w,h);
 for(let j=0;j<42;j++){ctx.beginPath();for(let i=0;i<=128;i++){
 const a=i*Math.PI/64,b=j*Math.PI/21,r=90+32*Math.cos(b+2*a),x=r*Math.cos(a),y=r*Math.sin(a),z=32*Math.sin(b+2*a);
 const u=308+1.55*(x*.94-y*.34),v=181+1.55*(x*.24+y*.65+z*.71);
 if(i)ctx.lineTo(u,v);else ctx.moveTo(u,v);}
 ctx.strokeStyle='rgba(84,224,201,'+(.15+.42*(1+Math.sin(j/6))/2)+')';ctx.lineWidth=1;ctx.stroke();}
}
function welcome(){return '<div class="hero"><canvas id="orb" aria-hidden="true"></canvas><div class="heroCopy"><div class="eyebrow">◈　 ADVISORY CONSOLE</div><h1>Workspace<br>assistant<span>.</span></h1><p>Explore your project and review synthetic findings<br class="desktop"> in a local demo conversation.</p></div></div><h2>Start exploring</h2><div class="prompts">'+[['Projects','Project overview','Summarize this workspace'],['Security Findings','Review findings','Review the demo findings'],['code','Inspect a record','Show an example code record']].map(([i,t,p])=>'<button data-prompt="'+p+'">'+icon(i)+'<b>'+t+'</b><small>'+p+' ↗</small></button>').join('')+'</div>';}
function bubble(m        ){return '<article class="msg"><div class="meta">'+(m.role==='user'?'YOU':'MY_AGENT　/　DEMO')+'　·　'+new Date(m.time).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})+'</div>'+markdown(m.text)+(m.file?'<small>Attachment · '+esc(m.file)+'</small>':'')+'</article>';}
function chat(){
 $('#main').innerHTML='<div class="chat"><div class="scroll" id="thread">'+(current.messages.length?current.messages.map(bubble).join(''):welcome())+(busy?'<article class="msg" id="live"><div class="meta">MY_AGENT　/　DEMO</div><div id="stream">'+(partial?markdown(partial):'Preparing demo response…')+'</div></article>':'')+'</div><div class="compose"><label class="sr" for="draft">Message</label><textarea id="draft" maxlength="4000" rows="2" placeholder="Message your workspace assistant…"></textarea><div id="fileName"></div><div class="tools"><button id="attach" aria-label="Select an attachment">'+icon('attach')+'</button><input type="file" id="file" hidden><span>│　 Mock assistant</span><button id="send" aria-label="Send message">'+icon('send')+'</button></div></div><div class="hint" role="status">'+(esc(error)||(busy?'Streaming demo response…':'Local demo　·　Files stay on your device'))+'</div></div>';
 const input=$('#draft')                       ;input.value=draft;input.disabled=busy;
 const send=$('#send')                     ;send.disabled=busy||!draft.trim();
 input.oninput=()=>{draft=input.value;send.disabled=!draft.trim()||busy;};
 input.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&enter){e.preventDefault();void submit();}};
 send.onclick=()=>void submit();
 $('#attach').onclick=()=>$('#file').click();
 ($('#file')                    ).onchange=e=>{const chosen=(e.target                    ).files?.[0];if(chosen){file=chosen.name;showFile();}};
 ($('#attach')                     ).disabled=busy;
 showFile();orb();if(current.messages.length)$('#thread').scrollTop=$('#thread').scrollHeight;
}
function showFile(){const box=$('#fileName');box.textContent=file?'Selected · '+file+'　':'';if(file&&!busy){const b=document.createElement('button');b.textContent='×';b.setAttribute('aria-label','Remove attachment');b.onclick=()=>{file='';showFile();};box.appendChild(b);}}
async function submit(){
 if(busy||!draft.trim())return;
 const row=current;try{service.submit(row.id,draft,file);draft='';file='';error='';busy=true;partial='';render();
 for await(const chunk of service.reply(row.id)){partial+=chunk;const el=document.querySelector('#stream');if(el&&current===row){el.innerHTML=markdown(partial);$('#thread').scrollTop=$('#thread').scrollHeight;}}
 }catch{error='Message unavailable. Please try again.';}finally{busy=false;partial='';render();if(section==='Conversation')$('#draft').focus();}
}
function page(){
 let body='';
 if(section==='Projects')body='<div class="panel">'+icon('Projects')+'<h2>MY_AGENT</h2><p>Single-user local demo project.</p><button data-page="Conversation">Open workspace →</button></div>';
 if(section==='Knowledge Base')body='<div class="panel">'+icon('Knowledge Base')+'<h2>No indexed documents</h2><p>Knowledge retrieval is not connected. Selected attachments are displayed by name only.</p><button data-setting="RAG configuration">View RAG configuration →</button></div>';
 if(section==='Security Findings')body=findingCards()+(selectedFinding?'<div class="panel"><h2>'+findings.find(f=>f.id===selectedFinding) .title+'</h2><p>'+findings.find(f=>f.id===selectedFinding) .detail+'</p></div>':'');
 if(section==='Settings'){const copy=['Provider adapters are not connected. Only the in-process demo service is active.','No inference model is configured. Responses use fixed local examples.','Retrieval and indexing are not connected.','Conversation history lives in this tab’s memory and clears on reload. Selected file contents are never read.','Messages support up to 4,000 characters. No paid provider usage.','Choose how the composer sends messages.'];body='<div class="tabset">'+settings.map(t=>'<button aria-pressed="'+(t===settingsTab)+'" data-setting="'+t+'">'+t+'</button>').join('')+'</div><div class="panel"><h2>'+settingsTab+'</h2><p>'+copy[settings.indexOf(settingsTab)]+'</p>'+(settingsTab==='Application settings'?'<label><input type="checkbox" id="enter" '+(enter?'checked':'')+'> Enter to send</label>':'')+'</div>';}
 $('#main').innerHTML='<div class="page"><div class="eyebrow">LOCAL WORKSPACE　/　DEMO</div><h1>'+section+'</h1>'+body+'</div>';
 if($('#enter'))($('#enter')                    ).onchange=e=>{enter=(e.target                    ).checked;};
}
function render(){chrome();section==='Conversation'?chat():page();($('#new')                     ).disabled=busy;}
document.addEventListener('click',e=>{const b=(e.target           ).closest('button');if(!b)return;
 if(b.id==='menu'){document.body.classList.toggle('open');b.setAttribute('aria-expanded',String(document.body.classList.contains('open')));return;}
 if(b.dataset.page)section=b.dataset.page;
 else if(b.dataset.setting){section='Settings';settingsTab=b.dataset.setting;}
 else if(b.dataset.find){section='Security Findings';selectedFinding=b.dataset.find;}
 else if(b.dataset.id){if(busy)return;current=service.list().find(r=>r.id===Number(b.dataset.id)) ;draft='';file='';error='';section='Conversation';}
 else if(b.id==='new'){if(busy)return;current=service.create();draft='';file='';error='';section='Conversation';}
 else if(b.dataset.prompt){draft=b.dataset.prompt;chat();$('#draft').focus();return;}else return;
 document.body.classList.remove('open');$('#menu').setAttribute('aria-expanded','false');render();$('#main').focus();
});
render();
