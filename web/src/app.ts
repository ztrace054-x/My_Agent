import {findings} from './mock.js';
import {api,requestId,follow,ApiError,endSession} from './live.js';
import type {Conversation,Message,ProviderStatus} from './live.js';
const $=(selector:string)=>document.querySelector(selector) as HTMLElement;
const esc=(s:string)=>s.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]!));
const paths:Record<string,string>={Conversation:'M3 4h18v13H9l-6 4z',Projects:'M3 6h7l2 3h9v11H3z','Knowledge Base':'M3 4q5-1 9 2 4-3 9-2v15q-5-1-9 2-4-3-9-2z M12 6v15','Security Findings':'M12 2l8 3v6q0 6-8 11-8-5-8-11V5z M12 7v5m0 3v1',Settings:'M3 7h18M3 17h18M8 4v6m8 4v6',link:'M8 7v-3m8 3v-3M6 8h12v3a6 6 0 01-12 0zM12 17v4',model:'M4 4h16v16H4zM8 8h8v8H8z',attach:'M8 14l7-7q4-4 6 0 1 2-1 4l-9 9q-4 4-7 0-2-3 0-6l9-9',send:'M12 20V4m-7 7 7-7 7 7',code:'M8 6l-6 6 6 6m8-12 6 6-6 6',arrow:'M5 18L18 5M7 5h11v11'};
Object.assign(paths,{rename:'M4 20l4-1L20 7l-3-3L5 16z M14 7l3 3',delete:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7'});
const icon=(n:string)=>'<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[n]+'"/></svg>';
let current:Conversation={id:'',title:'',messages:[]};
let recent:Conversation[]=[], provider:ProviderStatus={provider:'',model:'',state:'DISCONNECTED'};
let switching=false,providerRevision=0;
const PAGE_SIZE=100;
let moreChats=false,moreMessages=false,chatOffset=0;
let active='',pending:{cid:string,text:string,key:string}|null=null,loading=false;
let section='Conversation',file='',draft='',busy=false,error='',partial='',selectedFinding='',enter=true,settingsTab='AI Providers';
const assistant=()=>provider.state==='DEMO / MOCK'?'SORA · DEMO / MOCK':'SORA';
const tabs=['Conversation','Projects','Knowledge Base','Security Findings','Settings'];
const settings=['AI Providers','Model preferences','RAG configuration','Data privacy','Usage limits','Application settings'];
function markdown(text:string){
 const inline=(line:string)=>line.split('`').map((part,i)=>i%2?'<code>'+esc(part)+'</code>':esc(part).replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>')).join('');
 return text.split('```').map((part,i)=>{
   if(i%2)return '<pre><code>'+esc(part.replace(/^[\w+-]*\n/,''))+'</code></pre>';
   let list='',html='';
   for(const line of part.split('\n')){
     const item=/^\s*(?:([-*])|\d+\.)\s+(.+)$/.exec(line),kind=item?(item[1]?'ul':'ol'):'';
     if(list!==kind){if(list)html+='</'+list+'>';if(kind)html+='<'+kind+'>';list=kind;}
     if(item){html+='<li>'+inline(item[2])+'</li>';continue;}
     const heading=/^#{1,6}\s+(.+)$/.exec(line);
     if(heading)html+='<h3>'+inline(heading[1])+'</h3>';
     else if(line.startsWith('> '))html+='<blockquote>'+inline(line.slice(2))+'</blockquote>';
     else if(line)html+='<p>'+inline(line)+'</p>';
   }
   return html+(list?'</'+list+'>':'');
 }).join('');
}
function activity(r:Conversation){
 const date=new Date(r.updated||r.created||'');
 return Number.isNaN(date.getTime())?'Saved locally':date.toLocaleDateString([],{month:'short',day:'numeric'});
}
const profileLabel=(profile:Pick<ProviderStatus,'provider'|'model'>)=>[profile.provider||'Connecting',profile.model].filter(Boolean).join(' · ');
function chrome(){
 $('#crumb').textContent=section==='Conversation'?(current.title||'New chat'):section;
 $('#connection').textContent=(provider.state==='CONNECTED'?'● ': '○ ')+(provider.provider||'Connecting');
 $('#connection').title=provider.state+' · '+provider.model;
 const picker=$('#provider-select') as HTMLSelectElement;
 const options=provider.available??[];
 picker.hidden=section!=='Conversation';
 $('#connection').hidden=!picker.hidden;
 if(!picker.hidden){
   picker.replaceChildren(...options.map(option=>new Option(profileLabel(option),option.provider)));
   if(!options.some(option=>option.provider===provider.provider)){
     const current=new Option(profileLabel(provider),'',true,true);
     current.disabled=true;
     current.hidden=true;
     picker.prepend(current);
   }else picker.value=provider.provider;
   picker.disabled=busy||loading||switching||!options.some(option=>option.provider!==provider.provider);
   picker.title=profileLabel(provider)+' · '+provider.state;
 }
 $('#chat-actions').innerHTML=section==='Conversation'&&current.id?'<button data-rename="'+current.id+'" aria-label="Rename current chat" title="Rename chat">'+icon('rename')+'</button><button data-delete="'+current.id+'" aria-label="Delete current chat" title="Delete chat">'+icon('delete')+'</button>':'';
 $('#nav').innerHTML=tabs.map(t=>'<button data-page="'+t+'" '+(section===t?'aria-current="page"':'')+'>'+icon(t)+t+'</button>').join('');
 $('#recent').innerHTML=recent.map(r=>'<div class="chat-row '+(current.id===r.id?'selected':'')+'"><button '+(busy||loading?'disabled ':'')+'data-id="'+r.id+'" '+(current.id===r.id?'aria-current="true"':'')+'><span class="chat-name">'+esc(r.title)+'</span><small>'+activity(r)+'</small></button><button class="row-action" data-rename="'+r.id+'" aria-label="Rename '+esc(r.title)+'" title="Rename chat">'+icon('rename')+'</button><button class="row-action" data-delete="'+r.id+'" aria-label="Delete '+esc(r.title)+'" title="Delete chat">'+icon('delete')+'</button></div>').join('')||'<div class="history-empty">A little room to think.<small>Your conversations will appear here.</small></div>';
 if(moreChats){
   const older=document.createElement('button');
   older.textContent='More conversations';older.disabled=busy||loading;
   older.onclick=()=>void loadOlder('chats');
   $('#recent').append(older);
 }
 document.querySelectorAll<HTMLButtonElement>('[data-rename],[data-delete]').forEach(b=>b.disabled=busy||loading);
 $('#context').textContent=provider.state;
}
function findingCards(){return findings.map(f=>'<button class="finding" data-find="'+f.id+'"><span class="meta">'+f.id+'　·　DEMO</span><b>'+f.title+'</b><span class="severity '+f.severity+'">'+f.severity+'</span></button>').join('');}
function welcome(){return '<div class="welcome"><div class="welcome-mark">S</div><div class="eyebrow">YOUR PERSONAL AI WORKSPACE</div><h1>What’s on your mind?</h1><p>A clear space to explore ideas, solve problems,<br class="desktop"> and move your work forward with SORA.</p><div class="prompts">'+[['Projects','Make a plan','Help me break a project into clear next steps'],['code','Work through code','Help me understand a piece of code'],['Conversation','Explore an idea','Help me think through a new idea']].map(([i,t,p])=>'<button data-prompt="'+p+'">'+icon(i)+'<b>'+t+'</b><span>↗</span></button>').join('')+'</div></div>';}
function bubble(m:Message){return '<article class="msg '+(m.role==='user'?'user':'assistant')+'"><div class="message-heading"><span class="message-avatar">'+(m.role==='user'?'SA':'S')+'</span><b>'+(m.role==='user'?'You':esc(assistant()))+'</b><time>'+new Date(m.time).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})+'</time></div><div class="message-body">'+markdown(m.text)+(m.role==='assistant'&&m.state!=='completed'?'<div class="message-state">'+esc(m.state)+(m.error&&m.error!==m.state?' · '+esc(m.error):'')+'</div>':'')+'</div></article>';}
function chat(){
 $('#main').innerHTML='<div class="chat" aria-busy="'+(loading||busy)+'"><div class="scroll" id="thread">'+(loading?'<div class="loading" role="status">Loading conversation…</div>':'')+(current.messages.length?current.messages.map(bubble).join(''):welcome())+(busy?'<article class="msg assistant" id="live"><div class="message-heading"><span class="message-avatar">S</span><b>'+esc(assistant())+'</b><span class="thinking">Thinking</span></div><div class="message-body" id="stream">'+(partial?markdown(partial):'Waiting for provider…')+'</div></article>':'')+'</div><div class="compose"><label class="sr" for="draft">Message</label><textarea id="draft" maxlength="4000" rows="2" placeholder="Message SORA…"></textarea><div id="fileName"></div><div class="tools"><button id="attach" aria-label="Select an attachment">'+icon('attach')+'</button><input type="file" id="file" hidden><span>'+esc(provider.model||provider.provider||'Local assistant')+'</span>'+(active?'<button id="cancel">Cancel</button>':'')+'<button id="send"  aria-label="Send message">'+icon('send')+'</button></div></div><div class="hint '+(error?'has-error':'')+'" role="status">'+(esc(error)||(busy?'Waiting for response…':'Saved locally · Enter to send · Shift + Enter for a new line'))+'</div></div>';
 if(moreMessages&&current.messages.length){
   const older=document.createElement('button');
   older.textContent='Older messages';older.disabled=busy||loading;
   older.onclick=()=>void loadOlder('messages');
   $('#thread').prepend(older);
 }
 const input=$('#draft') as HTMLTextAreaElement;input.value=draft;input.disabled=busy||loading;
 const send=$('#send') as HTMLButtonElement;send.disabled=busy||loading||switching||!draft.trim();
 input.oninput=()=>{draft=input.value;send.disabled=!draft.trim()||busy||switching;};
 input.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&enter){e.preventDefault();void submit();}};
 send.onclick=()=>void submit();
 if($('#cancel'))$('#cancel').onclick=async()=>{try{await api('messages/'+active+'/cancel',{});}catch{error='Cancellation could not be confirmed.';render();}};
 $('#attach').onclick=()=>$('#file').click();
 ($('#file') as HTMLInputElement).onchange=e=>{const chosen=(e.target as HTMLInputElement).files?.[0];if(chosen){file=chosen.name;showFile();}};
 ($('#attach') as HTMLButtonElement).disabled=busy;
 showFile();if(current.messages.length)$('#thread').scrollTop=$('#thread').scrollHeight;
}
function showFile(){const box=$('#fileName');box.textContent=file?'Local only (not sent) · '+file+'　':'';if(file&&!busy){const b=document.createElement('button');b.textContent='×';b.setAttribute('aria-label','Remove attachment');b.onclick=()=>{file='';showFile();};box.appendChild(b);}}
function explain(e:unknown){
 const code=e instanceof Error?e.message:'service_error';
 if(code==='provider_not_configured')return 'Set the selected provider’s API key on the server (GEMINI_API_KEY or GROQ_API_KEY), then restart.';
 if(code==='invalid_provider_configuration')return 'Check the provider URL, name, model and timeout on the server, then restart.';
 if(code==='groq_quota_stop')return 'Groq quota reached. Requests are paused pending owner review.';
 if(code==='confirm_free_plan')return 'Confirm the organization is on the Free plan before sending.';
 if(code==='provider_auth')return 'Provider rejected its credentials. Check server configuration.';
 if(code==='provider_timeout')return 'Provider timed out. Your conversation was saved.';
 if(code==='turn_in_progress')return 'Another turn is active. Reopen this conversation to follow it.';
 if(code==='provider_changed')return 'The active provider changed. Review the current model and send again.';
 return 'Request interrupted. Check the service and reopen the conversation. ('+code+')';
}
async function refresh(cid:string){
 const revision=providerRevision;
 const [rows,status,chat]=await Promise.all([api('conversations'),api('provider'),cid?api('conversations/'+cid):null]);
 recent=rows;chatOffset=rows.length;moreChats=rows.length===PAGE_SIZE;
 if(revision===providerRevision)provider=status;
 if(chat){current=chat;moreMessages=chat.messages.length===PAGE_SIZE;}
}
async function switchProvider(picker:HTMLSelectElement){
 const selected=picker.value;
 if(!selected||selected===provider.provider||busy||loading||switching)return;
 switching=true;picker.disabled=true;
 const send=$('#send') as HTMLButtonElement;
 if(send)send.disabled=true;
 try{
   provider=await api('provider',{provider:selected});
   providerRevision++;
   error='';
 }catch{
   error='Could not confirm the provider switch.';
   try{provider=await api('provider');providerRevision++;}catch{}
 }finally{
   switching=false;render();
   if(!picker.hidden&&!picker.disabled&&document.activeElement===document.body)picker.focus();
 }
}
($('#provider-select') as HTMLSelectElement).onchange=event=>void switchProvider(event.currentTarget as HTMLSelectElement);
async function loadOlder(kind:'chats'|'messages'){
 if(busy||loading)return;
 loading=true;render();
 try{
   if(kind==='chats'){
     const rows:Conversation[]=await api('conversations?offset='+chatOffset);
     chatOffset+=rows.length;
     const known=new Set(recent.map(row=>row.id));
     recent.push(...rows.filter(row=>!known.has(row.id)));
     moreChats=rows.length===PAGE_SIZE;
   }else{
     const chat:Conversation=await api('conversations/'+current.id+'?before='+current.messages[0].seq);
     current.messages.unshift(...chat.messages);
     moreMessages=chat.messages.length===PAGE_SIZE;
   }
 }catch(e){error=explain(e);}finally{loading=false;render();}
}
async function watch(mid:string){
 active=mid;busy=true;partial='';render();
 try{await follow(mid,text=>{partial=text;const node=document.querySelector('#stream');if(node){node.innerHTML=markdown(text);$('#thread').scrollTop=$('#thread').scrollHeight;}});
 }finally{active='';busy=false;partial='';await refresh(current.id);}
}
async function openChat(cid:string,newChat=false){
 if(busy||loading)return;
 const previous=current;
 loading=true;error='';render();
 try{
   if(newChat)cid=(await api('conversations',{})).id;
   await refresh(cid);
   if(!cid && recent.length)await refresh(recent[0].id);
   draft='';file='';pending=null;
   const running=current.messages.find(m=>m.state==='streaming');
   if(running){current.messages=current.messages.filter(m=>m.id!==running.id);await watch(running.id);}
 }catch(e){current=previous;error=explain(e);}finally{loading=false;render();}
}
async function submit(){
 if(busy||loading||switching||!draft.trim())return;
 const selected=provider.provider;
 const cloud=["GroqCloud","Gemini"].includes(selected);
 if(cloud&&!window.confirm("Approve sending this message and recent conversation history to "+selected+"? Continue only for data authorized for this provider."))return;
 busy=true;error='';render();
 try{
   if(!current.id)current={...await api('conversations',{}),messages:[]};
   if(!pending||pending.cid!==current.id||pending.text!==draft)pending={cid:current.id,text:draft,key:requestId()};
   const result=await api('conversations/'+current.id+'/messages',{text:draft,request_id:pending.key,
     ...(selected?{approved_provider:selected}:{}),...(cloud?{approved_context:true}:{})});
   draft='';file='';pending=null;
   await refresh(current.id);current.messages=current.messages.filter(m=>m.id!==result.id);
   await watch(result.id);
 }catch(e){error=explain(e);try{await refresh(current.id);}catch{provider.state='DISCONNECTED';}}
 finally{busy=false;render();if(section==='Conversation')$('#draft').focus();}
}
function page(){
 let body='';
 if(section==='Projects')body='<div class="panel">'+icon('Projects')+'<h2>MY_AGENT</h2><p>Single-owner local project.</p><button data-page="Conversation">Open workspace →</button></div>';
 if(section==='Knowledge Base')body='<div class="panel">'+icon('Knowledge Base')+'<h2>No indexed documents</h2><p>Knowledge retrieval is not connected. Selected attachments are displayed by name only.</p><button data-setting="RAG configuration">View RAG configuration →</button></div>';
 if(section==='Security Findings')body=findingCards()+(selectedFinding?'<div class="panel"><h2>'+findings.find(f=>f.id===selectedFinding)!.title+'</h2><p>'+findings.find(f=>f.id===selectedFinding)!.detail+'</p></div>':'');
 if(section==='Settings'){const copy=[esc(provider.provider)+' · '+esc(provider.state),esc(provider.model||'No model configured.'),'Retrieval and indexing are not connected.','History is saved in a local SQLite database. Completed history is sent to the configured provider on submission. Files stay local.','Messages support up to 4,000 characters. Usage is billed according to the configured provider.','Choose how the composer sends messages.'];body='<div class="tabset">'+settings.map(t=>'<button aria-pressed="'+(t===settingsTab)+'" data-setting="'+t+'">'+t+'</button>').join('')+'</div><div class="panel"><h2>'+settingsTab+'</h2><p>'+copy[settings.indexOf(settingsTab)]+'</p>'+(settingsTab==='Application settings'?'<label><input type="checkbox" id="enter" '+(enter?'checked':'')+'> Enter to send</label>':'')+'</div>';}
 $('#main').innerHTML='<div class="page"><div class="eyebrow">LOCAL WORKSPACE</div><h1>'+section+'</h1>'+body+'</div>';
 if($('#enter'))($('#enter') as HTMLInputElement).onchange=e=>{enter=(e.target as HTMLInputElement).checked;};
}
function render(){chrome();section==='Conversation'?chat():page();($('#new') as HTMLButtonElement).disabled=busy||loading;}
document.addEventListener('click',e=>{const b=(e.target as Element).closest('button');if(!b)return;
 if(b.id==='scrim'){document.body.classList.remove('open');$('#menu').setAttribute('aria-expanded','false');return;}
 if(b.dataset.rename||b.dataset.delete){manageChat(b.dataset.rename||b.dataset.delete!,!!b.dataset.delete);return;}
 if(b.id==='menu'){document.body.classList.toggle('open');b.setAttribute('aria-expanded',String(document.body.classList.contains('open')));return;}
 if(b.dataset.page)section=b.dataset.page;
 else if(b.dataset.setting){section='Settings';settingsTab=b.dataset.setting;}
 else if(b.dataset.find){section='Security Findings';selectedFinding=b.dataset.find;}
 else if(b.dataset.id||b.id==='new'){
   if(busy||loading)return;
   section='Conversation';document.body.classList.remove('open');$('#menu').setAttribute('aria-expanded','false');
   void openChat(b.dataset.id||'',b.id==='new');return;
 }
 else if(b.dataset.prompt){draft=b.dataset.prompt;chat();$('#draft').focus();return;}else return;
 document.body.classList.remove('open');$('#menu').setAttribute('aria-expanded','false');render();$('#main').focus();
});
function manageChat(cid:string, deleting:boolean){
 if(busy||loading)return;
 const row=recent.find(r=>r.id===cid);if(!row)return;
 const dialog=$('#manage') as HTMLDialogElement,input=$('#chat-title') as HTMLInputElement,confirm=$('#confirm') as HTMLButtonElement,cancel=$('#dismiss') as HTMLButtonElement;
 $('#dialog-title').textContent=deleting?'Delete this chat?':'Rename chat';
 $('#dialog-copy').textContent=deleting?'“'+row.title+'” and all its messages will be permanently deleted from this device. This cannot be undone.':'Give this conversation a name that’s easy to find.';
 $('#dialog-icon').innerHTML=icon(deleting?'delete':'rename');
 input.hidden=deleting;$('#rename-label').hidden=deleting;input.value=row.title;input.required=!deleting;
 confirm.textContent=deleting?'Delete chat':'Save name';confirm.className=deleting?'danger':'primary';confirm.disabled=false;cancel.disabled=false;$('#dialog-error').textContent='';
 let saving=false;
 dialog.oncancel=e=>{if(saving)e.preventDefault();};
 cancel.onclick=()=>dialog.close();
 ($('#manage-form') as HTMLFormElement).onsubmit=async e=>{
   e.preventDefault();if(saving)return;
   saving=true;confirm.disabled=true;cancel.disabled=true;$('#dialog-error').textContent='';
   try{
     await api('conversations/'+cid+(deleting?'/delete':'/rename'),deleting?{}:{title:input.value});
   }catch(e){$('#dialog-error').textContent=deleting?'Chat was not deleted. '+explain(e):'Name was not saved. '+explain(e);saving=false;confirm.disabled=false;cancel.disabled=false;return;}
   // Apply a confirmed mutation before fetching; a failed refresh must not imply deletion failed.
   if(deleting){recent=recent.filter(r=>r.id!==cid);if(current.id===cid){current={id:'',title:'',messages:[]};draft='';pending=null;}}
   else{row.title=input.value.trim();if(current.id===cid)current.title=row.title;}
   error='';dialog.close();render();
   try{await refresh(current.id||(deleting?recent[0]?.id||'':''));}catch{error='Change saved. Could not refresh the conversation list; reload to try again.';}
   render();$('#new').focus();
 };
 dialog.showModal();if(deleting)cancel.focus();else{input.focus();input.select();}
}
document.addEventListener('keydown',e=>{if(e.key==='Escape'){document.body.classList.remove('open');$('#menu').setAttribute('aria-expanded','false');}});
async function launch(){
 const dialog=$('#owner-login') as HTMLDialogElement;
 const form=$('#owner-form') as HTMLFormElement;
 const password=$('#owner-password') as HTMLInputElement;
 const submit=$('#owner-submit') as HTMLButtonElement;
 const status=$('#owner-error');
 const logout=$('#logout') as HTMLButtonElement;
 dialog.addEventListener('cancel',event=>event.preventDefault());
 logout.onclick=async()=>{
   logout.disabled=true;
   $('#logout-error').textContent='';
   try{await api('auth/logout',{});endSession();}
   catch(error){
     if(error instanceof ApiError && error.status===401){endSession();return;}
     logout.disabled=false;
     $('#logout-error').textContent=error instanceof TypeError
       ? 'Network error. Sign-out could not be confirmed.'
       : 'Sign-out could not be confirmed.';
   }
 };
 const openWorkspace=()=>{dialog.close();$('.shell').hidden=false;logout.hidden=false;void openChat('');};
 form.onsubmit=async event=>{
   event.preventDefault();
   if(submit.disabled)return;
   submit.disabled=true;
   status.textContent='';
   try{
     const value=password.value;
     password.value='';
     await api('auth/login',{password:value});
     openWorkspace();
   }catch(error){
     const code=(error as Error).message;
     status.textContent=code==='owner_not_initialized'?'Initialize the owner from the local SORA command line.':
       code==='login_rate_limited'?'Too many attempts. Try again in a minute.':
       code==='invalid_credentials'?'Incorrect password.':'Sign-in failed. Try again.';
     password.focus();
   }finally{submit.disabled=false;}
 };
 if(location.hash==='#signed-out'){
   history.replaceState(null,'','/');
   dialog.showModal();
   return;
 }
 try{await api('auth/session');openWorkspace();}
 catch{dialog.showModal();}
}
void launch();
