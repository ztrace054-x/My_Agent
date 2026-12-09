import {api, ApiError, endSession, follow, requestId} from './live.js';
import type {Conversation, Message, ProviderStatus} from './live.js';

declare global {
  interface Window {
    soraShow(view:string):void;
    soraNotify(message:string):void;
    soraMenuSync?(view:string):void;
    soraToastTimer?:number;
    enterSora():void;
    lockSora():void;
    showSoraPassword(returnToEntrance:()=>void):void;
    showSoraLogin(focus?:boolean):void;
  }
}

const $ = <T extends HTMLElement = HTMLElement>(id:string) => document.getElementById(id) as T;
const views = ['dashboard','chat','findings','analysis','manual','models','knowledge'];
const input = $<HTMLTextAreaElement>('input');
const stream = $('stream');
const notice = (message:string) => window.soraNotify(message);
let chats:Conversation[] = [];
let current:Conversation|null = null;
let provider:ProviderStatus|null = null;
let messageId = '';
let busy = false;
let sending = false;
let switching = false;
let request: {chat:string,text:string,id:string}|null = null;
let historyOffset = 0;
let moreChats = false;

function describe(error:unknown) {
  return (error instanceof Error ? error.message : 'Service unavailable').replaceAll('_',' ');
}

function node<K extends keyof HTMLElementTagNameMap>(tag:K, text='', className='') {
  const result = document.createElement(tag);
  result.textContent = text;
  result.className = className;
  return result;
}

function button(text:string, action:()=>void, className='btn') {
  const result = node('button',text,className);
  result.type = 'button';
  result.onclick = action;
  return result;
}

function showView(view:string) {
  if (!views.includes(view)) return;
  for (const name of views) $('v-'+name).hidden = name !== view;
  $('sora-app').dataset.screen = view;
  $('history').classList.remove('history-open');
  window.soraMenuSync?.(view);
  for (const selector of document.querySelectorAll('[data-view]')) {
    if (selector.getAttribute('data-view') === view) selector.setAttribute('aria-current','true');
    else selector.removeAttribute('aria-current');
  }
  if ($('sora-app').inert) return;
  if (view === 'findings' || view === 'manual') void loadProjects(view);
  if (view === 'knowledge') void refreshKnowledge();
  if (view === 'models' && !switching) void loadProvider().catch(error=>notice(describe(error)));
}

for (const item of document.querySelectorAll<HTMLButtonElement>('[data-view]')) {
  item.addEventListener('click',()=>window.soraShow(item.dataset.view));
}

async function signOut() {
  try {
    await api('auth/logout',{});
    endSession();
  } catch(error) {
    if (error instanceof ApiError && error.status === 401) endSession();
    else notice('Sign-out failed. '+describe(error));
  }
}

function setOrb(state:string) {
  $('v-chat').dataset.orbState = state;
  $('orb-status').hidden = state === 'idle';
  $('orb-status').textContent = state === 'idle' ? '' : state;
}

function syncChat() {
  $<HTMLButtonElement>('send').disabled = busy || switching || !provider || !input.value.trim();
  $<HTMLButtonElement>('new').disabled = busy;
  for (const id of ['rename-chat','delete-chat']) {
    const action = $<HTMLButtonElement>(id);
    action.disabled = busy;
    action.hidden = !current;
  }
  $<HTMLButtonElement>('stop').hidden = !messageId;
  input.readOnly = sending;
  $<HTMLButtonElement>('mSave').disabled = busy || switching || !provider;
}

function renderHistory() {
  const term = $<HTMLInputElement>('q').value.trim().toLowerCase();
  const list = $('list');
  list.replaceChildren();
  let group = '';
  const today = new Date().toDateString();
  for (const chat of chats) {
    if (!chat.title.toLowerCase().includes(term)) continue;
    const type = new Date(chat.updated ?? chat.created ?? '').toDateString() === today ? 'Today' : 'Earlier';
    if (type !== group) {
      group = type;
      list.append(node('div',group,'grp'));
    }
    const item = button('',()=>void openChat(chat.id),'item');
    item.append(node('b',chat.title));
    item.disabled = busy;
    if (current?.id === chat.id) item.setAttribute('aria-current','true');
    list.append(item);
  }
  if (!list.childElementCount) list.append(node('p',term ? 'No matching conversations.' : 'No conversations yet.','empty'));
  if (moreChats) list.append(button('More conversations',()=>void loadHistory(false).catch(error=>notice(describe(error))),'btn ghost'));
}

async function loadHistory(reset=true) {
  const offset = reset ? 0 : historyOffset;
  const rows:Conversation[] = await api('conversations?offset='+offset);
  if (!reset && offset !== historyOffset) return;
  chats = reset ? rows : [...chats,...rows.filter(row=>!chats.some(chat=>chat.id===row.id))];
  historyOffset = offset + rows.length;
  moreChats = rows.length === 100;
  renderHistory();
}

function renderProvider() {
  const select = $<HTMLSelectElement>('provider-select');
  const choices = provider?.available ?? [];
  select.replaceChildren(...choices.map(item=>new Option(item.provider+' · '+item.model,item.provider)));
  select.value = provider?.provider ?? '';
  select.disabled = switching || !choices.length;
  $('modelName').textContent = 'SORA · '+(provider?.model || 'Provider unavailable');
  if (provider?.state && provider.state !== 'LIVE') $('modelName').append(' · '+provider.state);
  syncChat();
}

async function loadProvider() {
  const observed = await api('provider');
  if (!switching) {
    provider = observed;
    renderProvider();
  }
}

async function refreshHome() {
  try {
    await Promise.all([loadProvider(),loadHistory()]);
  } catch(error) {
    notice(describe(error));
  }
}

$<HTMLButtonElement>('mSave').onclick = async () => {
  const name = $<HTMLSelectElement>('provider-select').value;
  if (!name || switching || busy) return;
  switching = true;
  syncChat();
  $('mNote').textContent = 'Switching…';
  try {
    provider = await api('provider',{provider:name});
    $('mNote').textContent = 'Active model updated.';
  } catch(error) {
    $('mNote').textContent = describe(error);
  } finally {
    switching = false;
    renderProvider();
  }
};

function messageBody(target:HTMLElement, text:string) {
  // Retain literal evidence and only link validated HTTP(S) URLs.
  const parts = text.split(/(https?:\/\/[^\s<>"`]+)/gi);
  target.replaceChildren(...parts.map((part,index)=>{
    if (index % 2) {
      try {
        const url = new URL(part);
        if ((url.protocol === 'https:' || url.protocol === 'http:') && !url.username && !url.password) {
          const link = node('a',part);
          link.href = url.href;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          return link;
        }
      } catch { /* Keep malformed URLs as text. */ }
    }
    return document.createTextNode(part);
  }));
}

function bubble(message:Message) {
  const item = node('div','','msg '+(message.role === 'user' ? 'me' : 'ai'));
  messageBody(item,message.text);
  if (message.state !== 'completed' && message.state !== 'streaming') {
    item.append(node('small','\n'+(message.error || message.state).replaceAll('_',' '),'empty'));
  }
  return item;
}

function renderChat() {
  stream.querySelectorAll('.msg,.older-messages').forEach(item=>item.remove());
  const messages = current?.messages ?? [];
  $('welcome').hidden = !!messages.length || !!messageId;
  if (messages.length >= 100) {
    stream.append(button('Older messages',()=>void olderMessages(),'btn ghost older-messages'));
  }
  for (const message of messages) if (message.id !== messageId) stream.append(bubble(message));
  stream.scrollTop = stream.scrollHeight;
  renderHistory();
  syncChat();
}

async function olderMessages() {
  if (!current?.messages.length || busy) return;
  const id = current.id;
  const before = current.messages[0].seq;
  try {
    const older:Conversation = await api('conversations/'+id+'?before='+before);
    if (current?.id !== id || current.messages[0]?.seq !== before) return;
    current.messages = [...older.messages,...current.messages];
    renderChat();
    if (older.messages.length < 100) stream.querySelector('.older-messages')?.remove();
    stream.scrollTop = 0;
  } catch(error) {
    notice(describe(error));
  }
}

async function watch(id:string) {
  messageId = id;
  setOrb('thinking');
  renderChat();
  const response = node('div','','msg ai');
  response.append(node('span','Thinking…','typing'));
  stream.append(response);
  try {
    await follow(id,text=>{
      setOrb('responding');
      messageBody(response,text);
      stream.scrollTop = stream.scrollHeight;
    });
  } finally {
    messageId = '';
    setOrb('idle');
    syncChat();
  }
}

async function openChat(id?:string) {
  if (busy) return;
  busy = true;
  syncChat();
  $('chat-status').textContent = '';
  let resumed = false;
  try {
    current = id ? await api('conversations/'+id) : null;
    request = null;
    input.value = '';
    window.soraShow('chat');
    renderChat();
    const running = current?.messages.find(message=>message.state==='streaming');
    if (running) {
      resumed = true;
      await watch(running.id);
    }
  } catch(error) {
    $('chat-status').textContent = describe(error);
  } finally {
    try {
      if (resumed && current?.id) current = await api('conversations/'+current.id);
    } catch(error) {
      $('chat-status').textContent ||= describe(error);
    }
    busy = false;
    renderChat();
    input.focus();
  }
}

function chatText(text:string) {
  if (document.querySelector('[data-mode=research][aria-pressed=true]') && !/^\/research(?:\s|$)/i.test(text)) {
    return '/research '+text;
  }
  if (document.querySelector('[data-mode=reasoning][aria-pressed=true]') && !text.startsWith('/')) {
    return 'Reason through this request and explain your conclusion briefly:\n\n'+text;
  }
  return text;
}

async function send() {
  if (busy || switching || !provider || !input.value.trim()) return;
  const text = chatText(input.value.trim());
  if (text.length > 4000) {
    $('chat-status').textContent = 'The message and mode prefix must fit within 4,000 characters.';
    return;
  }
  const selected = provider.provider;
  const cloud = selected === 'Gemini' || selected === 'GroqCloud';
  if (cloud && !confirm('Approve sending this request and applicable conversation context to '+selected+'? Deep Research may also search Wikipedia if enabled on the server.')) return;
  busy = true;
  sending = true;
  $('chat-status').textContent = '';
  syncChat();
  try {
    if (!current) current = {...await api('conversations',{}),messages:[]};
    if (!request || request.chat !== current.id || request.text !== text) {
      request = {chat:current.id,text,id:requestId()};
    }
    const result = await api('conversations/'+current.id+'/messages',{
      text,request_id:request.id,approved_provider:selected,...(cloud?{approved_context:true}:{})
    });
    request = null;
    input.value = '';
    sending = false;
    // Stream immediately. The next snapshot will load the authoritative conversation.
    current.messages.push({id:'pending-user',seq:0,role:'user',text,state:'completed',time:'',error:null,provider:''});
    await watch(result.id);
  } catch(error) {
    $('chat-status').textContent = describe(error);
  } finally {
    try {
      if (current?.id) current = await api('conversations/'+current.id);
      await Promise.all([loadHistory(),loadProvider()]);
    } catch(error) {
      $('chat-status').textContent ||= describe(error);
    }
    busy = false;
    sending = false;
    renderChat();
    if (!$('v-chat').hidden) input.focus();
  }
}

input.addEventListener('input',syncChat);
input.addEventListener('keydown',event=>{
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    void send();
  }
});
$('send').onclick = ()=>void send();
$('stop').onclick = async ()=>{
  if (!messageId) return;
  try { await api('messages/'+messageId+'/cancel',{}); }
  catch(error) { notice(describe(error)); }
};
$('new').onclick = ()=>void openChat();
$('q').oninput = renderHistory;
$('history-close').onclick = ()=>$('history').classList.remove('history-open');
$('rename-chat').onclick = async ()=>{
  if (!current || busy) return;
  const chat = current;
  const title = prompt('Rename conversation',chat.title)?.trim();
  if (!title || title === chat.title) return;
  try {
    const updated:Conversation = await api('conversations/'+chat.id+'/rename',{title});
    if (current?.id === chat.id) current.title = updated.title;
    await loadHistory();
  } catch(error) {
    notice(describe(error));
  }
};
$('delete-chat').onclick = async ()=>{
  if (!current || busy || !confirm('Delete this conversation and its messages?')) return;
  const id = current.id;
  busy = true;
  syncChat();
  try {
    await api('conversations/'+id+'/delete',{});
    if (current?.id === id) {
      current = null;
      request = null;
      input.value = '';
    }
    await loadHistory();
  } catch(error) {
    notice(describe(error));
  } finally {
    busy = false;
    renderChat();
  }
};
for (const chip of document.querySelectorAll<HTMLButtonElement>('.chip[data-mode]')) {
  chip.onclick = ()=>{
    const wasOn = chip.getAttribute('aria-pressed') === 'true';
    for (const mode of document.querySelectorAll('.chip[data-mode]')) mode.setAttribute('aria-pressed',String(mode===chip && !wasOn));
  };
}
const hour = new Date().getHours();
document.querySelector('#welcome h1')!.textContent = (hour<5?'Good night':hour<12?'Good morning':hour<17?'Good afternoon':hour<21?'Good evening':'Good night')+'! I’m SORA. How can I assist you?';

(() => {
  'use strict';
  const app=document.getElementById('sora-app');
  const pop=document.getElementById('orb-popover');
  const orb=document.getElementById('orb-trigger');
  const notice=document.getElementById('sora-notice');
  const show=showView;
  function panel(open,focus=false){pop.hidden=!open;orb.setAttribute('aria-expanded',String(open));if(focus)(open?pop.querySelector('button'):orb).focus();}
  window.soraNotify=(text)=>{
    notice.className='sora-toast';notice.textContent=text;
    clearTimeout(window.soraToastTimer);window.soraToastTimer=setTimeout(()=>{notice.className='sr-only';notice.textContent='';},3000);
  };
  window.enterSora=()=>{
    document.body.classList.remove('sora-locked');app.inert=false;app.removeAttribute('aria-hidden');
    show('dashboard');void refreshHome();requestAnimationFrame(()=>(app.querySelector('.sora-menu-mark') || app.querySelector('.logo')).focus({preventScroll:true}));
  };
  window.lockSora=()=>{app.inert=true;app.setAttribute('aria-hidden','true');document.body.classList.add('sora-locked');panel(false);};
  window.soraShow=(view)=>{panel(false);show(view);};
  function openChat(mode){
    document.querySelectorAll('.chip[data-mode]').forEach(b=>{const on=mode===b.dataset.mode;if(on!==(b.getAttribute('aria-pressed')==='true'))b.click()});
    window.soraShow('chat');document.getElementById('input').focus();
  }
  document.addEventListener('click',e=>{
    const target=e.target.closest('button');
    if(target?.id==='orb-trigger'){panel(pop.hidden,true);return;}
    if(target?.id==='orb-close'){panel(false,true);return;}
    if(target?.dataset.chatMode){openChat(target.dataset.chatMode);return;}
    if(target?.dataset.open){window.soraShow(target.dataset.open);if(target.dataset.open==='chat')document.getElementById('input').focus();return;}
    if(!pop.hidden&&!pop.contains(e.target))panel(false);
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!pop.hidden)panel(false,true);});
  document.getElementById('log-out').addEventListener('click',()=>signOut());
  document.getElementById('chat-help').addEventListener('click',()=>notice('Use /kb for shared Knowledge Base sources or enable Deep Research for a cited report.'));
  document.getElementById('attach').addEventListener('click',()=>window.soraShow('knowledge'));
  document.getElementById('voice-info').addEventListener('click',()=>notice('Voice input is unavailable.'));
  // Restore the dashboard label and active rail state at initial load.
  show('dashboard');
})();



(() => {
  "use strict";
  const icon = path => '<span class="sora-menu-symbol" aria-hidden="true"><svg viewBox="0 0 24 24">' + path + '</svg></span>';
  const spark=icon('<path d="M12 2c.8 6.2 3.8 9.2 10 10-6.2.8-9.2 3.8-10 10C11.2 15.8 8.2 12.8 2 12c6.2-.8 9.2-3.8 10-10Z"/>');
  const dash=icon('<rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><rect x="14" y="14" width="6" height="6" rx="1"/>');
  const chat=icon('<path d="M20 11.5A7.7 7.7 0 0 1 12 19c-1.1 0-2.15-.2-3.1-.6L4 20l1.5-4.1A7 7 0 0 1 4 11.5 7.7 7.7 0 0 1 12 4a7.7 7.7 0 0 1 8 7.5Z"/>');
  const help=icon('<circle cx="12" cy="12" r="8"/><path d="M10 9a2 2 0 1 1 3 1.7c-.7.5-1 .9-1 2.1M12 16h.01"/>');
  const person=icon('<circle cx="12" cy="8" r="3"/><path d="M5 20v-1.7a4.3 4.3 0 0 1 4.3-4.3h5.4a4.3 4.3 0 0 1 4.3 4.3V20"/>');
  const chevron='<svg class="sora-menu-chevron" viewBox="0 0 12 12" aria-hidden="true"><path d="m2 4 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';

  function init(){
    const root = document.querySelector(".top");
    if (!root || root.classList.contains("sora-menu-root")) return;
    root.classList.add("sora-menu-root");
    root.innerHTML = `<nav class="sora-topbar" aria-label="Main">
      <div class="sora-top-start">
        <button type="button" class="sora-menu-mark" data-sora-route="dashboard" aria-label="SORA home">${spark}</button>
        <div class="sora-top-links">
          <button type="button" class="sora-menu-link" data-sora-route="dashboard">${dash}Dashboard</button>
          <button type="button" class="sora-menu-link" data-sora-route="chat">${chat}AI Chat</button>
          <button type="button" class="sora-menu-link" data-sora-open="help" aria-controls="sora-menu-help" aria-expanded="false">${help}Help ${chevron}</button>
        </div>
      </div>
      <button type="button" class="sora-menu-link sora-menu-account" data-sora-open="account" aria-controls="sora-menu-account" aria-expanded="false">${person}Account ${chevron}</button>
    </nav>
    <section class="sora-menu-flyout" id="sora-menu-help" data-panel="help" aria-label="Help" hidden>
      <div class="sora-menu-kicker">Workspace guide</div>
      <p>Choose a section in your workspace.</p>
      <button type="button" data-sora-route="findings">Findings</button>
      <button type="button" data-sora-route="analysis">Analysis</button>
      <button type="button" data-sora-route="manual">Workspaces</button>
      <button type="button" data-sora-route="knowledge">Knowledge Base</button>
      <button type="button" data-chat-history>Chat history</button>
    </section>
    <section class="sora-menu-flyout" id="sora-menu-account" data-panel="account" aria-label="Account" hidden>
      <div class="sora-menu-kicker">SORA workspace</div>
      <button type="button" data-sora-route="models">Models</button>
      <button type="button" data-sora-lock>Sign out</button>
    </section>`;
    root.querySelector('[data-chat-history]').addEventListener('click',()=>{
      window.soraShow('chat');
      close();
      $('history').classList.add('history-open');
      $('q').focus();
    });
    let opener=null;
    function close(restore=false){
      const old=opener;
      if(old){
        old.setAttribute("aria-expanded","false");
        const panel=document.getElementById(old.getAttribute("aria-controls"));
        if(panel)panel.hidden=true;
      }
      opener=null;
      if(restore && old)old.focus();
    }
    function open(button){
      const already=opener===button;
      close();
      if(already)return;
      opener=button;
      opener.setAttribute("aria-expanded","true");
      const panel=document.getElementById(button.getAttribute("aria-controls"));
      panel.hidden=false;
      panel.querySelector("button").focus();
    }
    window.soraMenuSync=view=>{
      root.querySelectorAll(".sora-top-links [data-sora-route]").forEach(b=>{
        if(b.dataset.soraRoute===view)b.setAttribute("aria-current","page");
        else b.removeAttribute("aria-current");
      });
      close();
    };
    window.soraMenuSync(document.querySelector('.rail [aria-current="true"]')?.dataset.view||"dashboard");
    root.addEventListener("click", e=>{
      const button=e.target.closest("button");
      if(!button)return;
      if(button.hasAttribute("data-sora-open"))open(button);
      else if(button.hasAttribute("data-sora-route")){
        const page=button.dataset.soraRoute;
        if(typeof window.soraShow==="function")window.soraShow(page);
        window.soraMenuSync(page);
      }else if(button.hasAttribute("data-sora-lock")){
        close();
        void signOut();
      }
    });
    document.addEventListener("click",e=>{if(opener&&!root.contains(e.target))close()});
    document.addEventListener("focusin",e=>{if(opener&&!root.contains(e.target))close()});
    root.addEventListener("keydown",e=>{
      if(e.key==="Escape"&&opener){e.preventDefault();close(true);return;}
      const panel=e.target.closest(".sora-menu-flyout");
      if(!panel||!["ArrowUp","ArrowDown","Home","End"].includes(e.key))return;
      const list=[...panel.querySelectorAll("button")], at=list.indexOf(e.target);
      const next=e.key==="Home"?0:e.key==="End"?list.length-1:e.key==="ArrowUp"?(at-1+list.length)%list.length:(at+1)%list.length;
      e.preventDefault();list[next].focus();
    });
  }
  if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",init,{once:true});
  else init();
})();



(() => {
  'use strict';
  const layer=document.createElement('section');
  layer.id='sora-password';layer.className='sp-screen';layer.hidden=true;
  layer.setAttribute('aria-labelledby','sp-title');
  layer.innerHTML=`
    <div class="sp-art" aria-hidden="true"><svg viewBox="0 0 1440 900" preserveAspectRatio="xMidYMid slice">
      <defs>
        <linearGradient id="satin" x1="0" x2="1" y1="0" y2="1" gradientUnits="objectBoundingBox"><stop stop-color="#263649"/><stop offset=".16" stop-color="#09121d"/><stop offset=".35" stop-color="#151e27"/><stop offset=".52" stop-color="#020508"/><stop offset=".72" stop-color="#224259"/><stop offset=".8" stop-color="#65c2ed"/><stop offset=".86" stop-color="#0b364b"/><stop offset="1" stop-color="#05080d"/></linearGradient>
        <linearGradient id="edge" x1="0" x2="1" y1="0" y2="1" gradientUnits="objectBoundingBox"><stop stop-color="#092133"/><stop offset=".4" stop-color="#71c9f4"/><stop offset=".53" stop-color="#193449"/><stop offset=".69" stop-color="#a1e6ff"/><stop offset="1" stop-color="#040910"/></linearGradient>
        <radialGradient id="fog"><stop stop-color="#3096c3" stop-opacity=".22"/><stop offset="1" stop-color="#163950" stop-opacity="0"/></radialGradient>
      </defs>
      <rect width="1440" height="900" fill="#05090e"/>
      <g fill="url(#satin)">
        <path d="M-170-50H190C360 42 425 193 623 253c200 65 474 39 914 185v63C1017 361 784 392 562 338 335 283 161 107-170-50Z"/>
        <path d="M92-90h410c160 104 251 207 507 233 168 16 288 56 443 118v99c-181-85-315-99-496-118C619 203 544 85 92-90Z"/>
        <path d="M-109 390c281 41 466 141 652 286 212 168 418 247 696 279H976c-235-62-377-130-547-253C247 570 88 534-109 529Z"/>
        <path d="M-124 575c326 56 458 196 625 325H379C175 763 89 718-124 713Z"/>
        <path d="M705 446c308-10 519 66 795 201v76c-241-139-495-221-795-277Z"/>
      </g>
      <g fill="none" stroke="url(#edge)" stroke-width="2">
        <path d="M-75 28C228 82 290 268 581 333c253 56 520 30 902 169"/>
        <path d="M351-5C532 82 591 169 889 212c224 33 365 66 580 160"/>
        <path d="M-65 428c270 36 447 139 641 291 156 122 359 202 649 219"/>
        <path d="M-56 555c241 60 361 142 564 303"/>
      </g>
      <ellipse cx="804" cy="418" rx="540" ry="390" fill="url(#fog)"/>
    </svg></div>
    <header class="sp-head"><button type="button" class="sp-back" aria-label="Back to entrance">‹ <span>Entrance</span></button><span class="sp-brand"><i aria-hidden="true">✦</i> SORA <small>AI WORKSPACE</small></span><span class="sp-head-tag">UI PREVIEW</span></header>
    <div class="sp-wrap">
      <div class="sp-shell" data-step="ready">
        <div class="sp-cut" aria-hidden="true"></div><span class="sp-corner sp-corner-a" aria-hidden="true"></span><span class="sp-corner sp-corner-b" aria-hidden="true"></span>
        <div class="sp-content">
          <div class="sp-emblem" aria-hidden="true"><svg viewBox="0 0 24 24"><rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 1 1 8 0v3m-4 5v2"/></svg></div>
          <div class="sp-kicker">SORA AI / WORKSPACE ACCESS</div>
          <h1 id="sp-title">Unlock your workspace</h1>
          <p class="sp-intro">Enter the owner password to open SORA.</p>
          <form class="sp-form" autocomplete="current-password" novalidate>
            <label for="sp-pass">Password</label>
            <div class="sp-field">
              <span aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M5 10h14v10H5zM8 10V7a4 4 0 1 1 8 0v3"/></svg></span>
              <input id="sp-pass" type="password" inputmode="text" autocomplete="current-password" spellcheck="false" autocapitalize="off" placeholder="Type your password" aria-describedby="sp-keyboard sp-note" maxlength="120">
              <button type="button" class="sp-peek" aria-label="Show password" aria-pressed="false"><svg viewBox="0 0 24 24"><path d="M2 12s3.6-6 10-6 10 6 10 6-3.6 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/></svg></button>
            </div>
            <small id="sp-keyboard">QWERTY keyboard · one full password field</small>
            <p id="sp-note" role="status" aria-live="polite"></p>
            <button type="submit" class="sp-submit"><span>Unlock workspace</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h15m-6-6 6 6-6 6"/></svg></button>
          </form>
          <div class="sp-success" hidden>
            <div class="sp-check" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="m5 13 4 4L20 6"/></svg></div>
            <p>Owner session authenticated.</p>
            <button type="button" class="sp-submit sp-continue"><span>Continue to SORA</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h15m-6-6 6 6-6 6"/></svg></button>
          </div>
        </div>
      </div>
    </div>
    <footer class="sp-foot"><span>SORA OWNER ACCESS</span><span>02 / WORKSPACE ACCESS</span></footer>`;
  document.body.appendChild(layer);
  const $=s=>layer.querySelector(s);
  const field=$('#sp-pass'), form=$('.sp-form'), note=$('#sp-note'), shell=$('.sp-shell');
  const reveal=$('.sp-peek'), submit=$('.sp-submit'), success=$('.sp-success'), next=$('.sp-continue');
  let back;
  const reset=()=>{
    field.value=''; field.type='password'; field.removeAttribute('aria-invalid');reveal.setAttribute('aria-pressed','false');reveal.setAttribute('aria-label','Show password');
    note.textContent='';submit.disabled=false;field.readOnly=false;submit.firstElementChild.textContent='Unlock workspace';
    form.hidden=false;success.hidden=true;shell.dataset.step='ready';
    $('#sp-title').textContent='Unlock your workspace';$('.sp-intro').textContent='Enter the owner password to open SORA.';
  };
  window.showSoraPassword=(returnToEntrance)=>{
    reset();back=returnToEntrance;layer.hidden=false;
    requestAnimationFrame(()=>field.focus({preventScroll:true}));
  };
  function leave(){if(submit.disabled)return;layer.hidden=true;reset();back?.();}
  $('.sp-back').addEventListener('click',leave);
  layer.addEventListener('keydown',e=>{if(e.key==='Escape'){e.stopPropagation();leave();}});
  reveal.addEventListener('click',()=>{
    const open=field.type==='password';field.type=open?'text':'password';reveal.setAttribute('aria-pressed',String(open));reveal.setAttribute('aria-label',open?'Hide password':'Show password');field.focus();
  });
  field.addEventListener('input',()=>{if(shell.dataset.step==='error'){shell.dataset.step='ready';field.removeAttribute('aria-invalid');note.textContent='';}});
  form.addEventListener('submit',async e=>{
    e.preventDefault();
    if(submit.disabled || !field.value)return;
    const password=field.value;
    field.value='';field.type='password';field.readOnly=true;
    reveal.setAttribute('aria-pressed','false');reveal.setAttribute('aria-label','Show password');
    submit.disabled=true;shell.dataset.step='checking';note.textContent='Signing in…';
    try {
      await api('auth/login',{password});
      shell.dataset.step='success';
      form.hidden=true;success.hidden=false;
      $('#sp-title').textContent='Access granted';$('.sp-intro').textContent='Your SORA workspace is ready.';next.focus();
    } catch(error) {
      submit.disabled=false;field.readOnly=false;shell.dataset.step='error';
      field.setAttribute('aria-invalid','true');note.textContent=error instanceof ApiError && error.status===401
        ? 'The owner password was not accepted.' : 'Sign-in failed. '+describe(error);
      field.focus();
    }
  });
  next.addEventListener('click',()=>{layer.hidden=true;reset();window.enterSora();});
})();



/* Standalone reference-inspired, lamp entrance. */
(() => {
  const ready = () => {
    if (document.getElementById('sora-entry')) return;
    const room = document.createElement('section');
    room.id = 'sora-entry';
    room.className = 'sora-entry';
    room.setAttribute('aria-label', 'SORA workspace entrance');
    room.innerHTML = `
      <header class="se-header"><span class="se-sigil" aria-hidden="true">S</span><b>SORA</b><span class="se-header-tag">WORKSPACE PREVIEW</span></header>
      <div class="se-inner">
        <div class="se-lamp" aria-hidden="false">
          <svg class="se-lamp-svg" viewBox="0 0 500 565" aria-hidden="true">
            <defs>
              <linearGradient id="se-metal"><stop stop-color="#443425"/><stop offset=".37" stop-color="#d6a873"/><stop offset=".63" stop-color="#775836"/><stop offset="1" stop-color="#30251c"/></linearGradient>
              <linearGradient id="se-fabric" x2="0" y2="1" gradientUnits="objectBoundingBox"><stop stop-color="#b67a48"/><stop offset="1" stop-color="#f9cf95"/></linearGradient>
              <linearGradient id="se-beam-g" x2="0" y2="1" gradientUnits="objectBoundingBox"><stop stop-color="currentColor" stop-opacity=".58"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient>
              <pattern id="se-pleat" width="6" height="6" patternUnits="userSpaceOnUse"><path d="M0 0v6" stroke="#472e1f" stroke-opacity=".34"/></pattern>
              <radialGradient id="se-shadow"><stop stop-color="#050406" stop-opacity=".9"/><stop offset="1" stop-color="#050406" stop-opacity="0"/></radialGradient>
            </defs>
            <path class="se-beam" d="M190 160H334L550 488Q250 572 -25 490Z" fill="url(#se-beam-g)"/>
            <ellipse cx="257" cy="526" rx="149" ry="23" fill="url(#se-shadow)"/>
            <path class="se-legs" d="M257 178v164m0-1-95 182m96-181 93 181m-95-183v179" fill="none" stroke="url(#se-metal)" stroke-width="5.5" stroke-linecap="round"/>
            <path d="M257 178v157m-2 9-93 176m97-176 91 176" fill="none" stroke="#f7c99b" stroke-opacity=".32" stroke-width="1"/>
            <path d="M169 504l76-116m27-1 76 116" fill="none" stroke="#51402e" stroke-width="2"/>
            <path d="M243 338h28" stroke="url(#se-metal)" stroke-width="7" stroke-linecap="round"/>
            <circle cx="258" cy="52" r="5" fill="url(#se-metal)"/>
            <path class="se-shade" d="M205 62q53-15 106 0l29 103q-82 21-164 0z" fill="url(#se-fabric)"/>
            <path d="M205 62q53-15 106 0l29 103q-82 21-164 0z" fill="url(#se-pleat)"/>
            <ellipse class="se-rim" cx="258" cy="165" rx="82" ry="12"/>
            <ellipse class="se-bulb" cx="258" cy="165" rx="23" ry="6"/>
            <path d="M175 166q80 21 165 0" fill="none" stroke="#f8cc9f" stroke-opacity=".45" stroke-width="1.5"/>
          </svg>
          <button class="se-pull" type="button" aria-label="Pull the lamp cord to turn on the light" aria-pressed="false"><span class="se-cord"></span><span class="se-knob"></span><span class="se-pull-caption">PULL TO LIGHT</span></button>
        </div>
        <div class="se-side">
          <div class="se-wait">A little light goes a long way.</div>
          <div class="se-card" inert aria-hidden="true">
            <div class="se-card-top"><span class="se-sigil" aria-hidden="true">S</span><span>SORA STUDIO</span><span class="se-preview">WORKSPACE</span></div>
            <h1>Welcome back.<br><em>The light is on for you.</em></h1>
            <p>Follow the light to your SORA workspace.</p>
            <button type="button" class="se-enter">Enter workspace <span aria-hidden="true"><svg class="diagonal-arrow" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 19L19 5M8 5h11v11"/></svg></span></button>
            <small>Owner access</small>
          </div>
        </div>
      </div>
      <footer class="se-footer"><span>STUDIO SORA</span><span>DESIGN PREVIEW / 01</span></footer>`;
    document.body.prepend(room);
    const pull = room.querySelector('.se-pull'), card = room.querySelector('.se-card'), enter = room.querySelector('.se-enter');
    let startY = null, pointer = null, dragged = false, blockClick = false;
    const setLight = lit => {
      room.classList.toggle('se-lit', lit);
      pull.setAttribute('aria-pressed', String(lit));
      pull.setAttribute('aria-label', lit ? 'Pull the lamp cord to turn off the light' : 'Pull the lamp cord to turn on the light');
      room.querySelector('.se-pull-caption').textContent = lit ? 'PULL TO DIM' : 'PULL TO LIGHT';
      card.inert = !lit;
      card.setAttribute('aria-hidden', String(!lit));
    };
    const toggle = () => setLight(!room.classList.contains('se-lit'));
    pull.addEventListener('pointerdown', e => {
      if (e.button !== 0 || pointer !== null) return;
      pointer = e.pointerId; startY = e.clientY; dragged = false;
      try { pull.setPointerCapture(pointer); } catch {}
    });
    pull.addEventListener('pointermove', e => {
      if (e.pointerId !== pointer || startY === null) return;
      const delta = Math.max(0, e.clientY - startY);
      pull.style.setProperty('--se-pull', Math.min(delta, 62) + 'px');
      dragged ||= delta >= 26;
    });
    function stop(e) {
      if (e.pointerId !== pointer) return;
      if (e.type === 'pointerup' && (dragged || e.clientY - startY >= 26)) {
        toggle(); blockClick = true;
        setTimeout(() => { blockClick = false; }, 400);
      }
      pointer = null; startY = null; dragged = false;
      pull.style.setProperty('--se-pull', '0px');
    }
    pull.addEventListener('pointerup', stop);
    pull.addEventListener('pointercancel', stop);
    pull.addEventListener('lostpointercapture', stop);
    pull.addEventListener('click', () => { if (!blockClick) toggle(); blockClick = false; });
    enter.addEventListener('click', async () => {
      if (typeof window.showSoraPassword !== 'function') return;
      room.hidden = true; document.body.classList.remove('se-login-mode');
      try {
        await api('auth/session');
        window.enterSora();
        return;
      } catch(error) {
        if(!(error instanceof ApiError && error.status===401))window.soraNotify(describe(error));
      }
      window.showSoraPassword(() => {
        room.hidden = false; document.body.classList.add('se-login-mode');
        enter.focus({preventScroll:true});
      });
    });
    window.showSoraLogin = (focus = true) => {
      window.lockSora?.();
      room.hidden = false;
      document.body.classList.add('se-login-mode');
      setLight(false);
      if (focus) pull.focus({preventScroll:true});
    };
    window.showSoraLogin(false);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ready, {once:true});
  else ready();
})();



(() => {
  const dashboard=document.getElementById('v-dashboard');
  const trigger=document.getElementById('orb-trigger');
  const reduce=matchMedia('(prefers-reduced-motion: reduce)');
  const flight=document.createElement('div');
  flight.className='orb-flight';
  flight.hidden=true;
  flight.setAttribute('aria-hidden','true');
  flight.innerHTML='<div class="orb sora-mascot"><span class="orb-core"></span><i></i><b></b></div>';
  const mascot=flight.firstElementChild;
  document.body.appendChild(flight);
  let motion, entrance, first=true, frame=0;

  function gaze(orb,x,y){
    orb.style.setProperty('--gaze-x',x+'px');
    orb.style.setProperty('--gaze-y',y+'px');
  }
  function clearFlight(){
    clearTimeout(entrance);
    motion?.cancel();
    motion=null;
    flight.hidden=true;
    trigger.classList.remove('orb-in-transit');
  }
  function ready(){
    return !dashboard.hidden && !document.hidden &&
      !document.body.classList.contains('sora-locked') && !reduce.matches;
  }
  function fly(){
    if(!ready() || motion || trigger.matches(':focus') || trigger.getAttribute('aria-expanded')==='true')return;
    const anchor=trigger.parentElement.getBoundingClientRect();
    const size=trigger.offsetWidth;
    const x=anchor.left+anchor.width/2-size/2;
    const y=anchor.top+anchor.height/2-size/2;
    if(y<0 || y+size>innerHeight)return;
    const width=innerWidth, height=innerHeight;
    const pose=(left,top,scale,angle=0)=>`translate3d(${left}px,${top}px,0) rotate(${angle}deg) scale(${scale})`;
    const route=first?[
      {transform:pose(width+size,-size,.58,16),opacity:0,offset:0},
      {transform:pose(width*.72-size/2,height*.23,.86,8),opacity:1,offset:.28},
      {transform:pose(width*.52-size/2,height*.42-size/2,1.13,-6),offset:.59},
      {transform:pose(x-12,y-18,.99,-4),offset:.86},
      {transform:pose(x,y,1),offset:1}
    ]:[
      {transform:pose(x-72,y+38,.77,-13),opacity:0,offset:0},
      {transform:pose(x-30,y-17,1.01,-5),opacity:1,offset:.56},
      {transform:pose(x,y,1),offset:1}
    ];
    mascot.style.setProperty('--orb-size',size+'px');
    gaze(mascot,first?-3:3,1);
    trigger.classList.add('orb-in-transit');
    flight.hidden=false;
    motion=flight.animate(route,{duration:first?1850:740,easing:'cubic-bezier(.34,.12,.25,1)',fill:'both'});
    first=false;
    motion.onfinish=()=>{
      clearFlight();
      trigger.animate([{scale:.97},{scale:1.035,offset:.46},{scale:1}],{duration:260,easing:'ease-out'});
    };
  }
  function onViewChange(){
    clearFlight();
    if(ready())entrance=setTimeout(fly,first?480:160);
  }
  new MutationObserver(onViewChange).observe(dashboard,{attributes:true,attributeFilter:['hidden']});
  new MutationObserver(onViewChange).observe(document.body,{attributes:true,attributeFilter:['class']});
  addEventListener('resize',clearFlight);
  dashboard.addEventListener('scroll',clearFlight,{passive:true});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)clearFlight();});
  reduce.addEventListener('change',()=>{clearFlight();gaze(trigger,0,0);});
  trigger.addEventListener('focus',clearFlight);
  addEventListener('pointermove',event=>{
    if(event.pointerType==='touch' || !ready() || motion || frame)return;
    const {clientX,clientY}=event;
    frame=requestAnimationFrame(()=>{
      frame=0;
      if(!ready() || motion)return;
      const rect=trigger.getBoundingClientRect();
      const dx=clientX-rect.left-rect.width/2;
      const dy=clientY-rect.top-rect.height/2;
      const distance=Math.max(155,Math.hypot(dx,dy));
      gaze(trigger,dx/distance*5,dy/distance*4);
    });
  },{passive:true});
  document.documentElement.addEventListener('pointerleave',()=>gaze(trigger,0,0));
  trigger.addEventListener('click',()=>{
    clearFlight();
    if(!reduce.matches)trigger.animate(
      [{translate:'0 0'},{translate:'0 -8px',offset:.38},{translate:'0 0'}],
      {duration:410,easing:'cubic-bezier(.22,.75,.28,1)'}
    );
  });
})();

type Project = {id:string,kind:'pentest'|'bug_bounty',name:string};
type RecordEntry = {id:string,seq:number,kind:string,parent:string|null,created:string,data:Record<string,unknown>};
type AuditEntry = Omit<RecordEntry,'data'>;
type Field = {name:string,label:string,type?:'textarea'|'select'|'checkbox'|'file'|'search'|'suggest',options?:[string,string][],max?:number,required?:boolean,accept?:string};

function makeForm(title:string, fields:Field[], label:string, complete:(data:FormData,form:HTMLFormElement)=>Promise<void>) {
  const form = node('form','','card');
  form.append(node('h3',title));
  for (const field of fields) {
    const wrapper = node('label',field.label,'field');
    let control:HTMLInputElement|HTMLTextAreaElement|HTMLSelectElement;
    if (field.type === 'select') {
      control = node('select');
      control.append(...(field.options ?? []).map(([value,text])=>new Option(text,value)));
      if (!control.options.length) control.append(new Option('No records available',''));
    } else if (field.type === 'textarea') {
      control = node('textarea');
      control.rows = 3;
      control.maxLength = field.max ?? 8000;
    } else {
      control = node('input');
      control.type = field.type === 'suggest' ? 'text' : field.type ?? 'text';
      if (field.type === 'suggest') {
        const suggestions = node('datalist');
        suggestions.id = 'options-'+requestId();
        suggestions.append(...(field.options ?? []).map(([value,label])=>{
          const option = new Option();
          option.value = value;
          option.label = label;
          return option;
        }));
        control.setAttribute('list',suggestions.id);
        control.value = field.options?.[0]?.[0] ?? '';
        control.maxLength = 36;
        wrapper.append(suggestions);
      }
      if (field.type === 'file') control.accept = field.accept ?? '.txt,.md,.json,.html,.htm,.docx,.pdf';
      if (!field.type || field.type === 'search') control.maxLength = field.max ?? 200;
    }
    control.name = field.name;
    control.required = field.required ?? true;
    wrapper.append(control);
    form.append(wrapper);
  }
  const submit = node('button',label,'btn');
  const status = node('p','','empty');
  status.setAttribute('role','status');
  form.append(submit,status);
  form.onsubmit = async event=>{
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    status.textContent = 'Working…';
    try {
      await complete(new FormData(form),form);
      status.textContent = 'Done.';
    } catch(error) {
      status.textContent = describe(error);
    } finally {
      submit.disabled = false;
    }
  };
  return form;
}

const field = (name:string,label:string,max=200):Field=>({name,label,max});
const long = (name:string,label:string,max=8000):Field=>({name,label,type:'textarea',max});
const selection = (name:string,label:string,options:[string,string][]):Field=>({name,label,type:'select',options});
const check = (name:string,label:string,required=false):Field=>({name,label,type:'checkbox',required});

function card(title:string, text?:string) {
  const item = node('article','','card');
  item.append(node('h3',title));
  if (text) item.append(node('p',text,'record-content'));
  return item;
}

let projects:Project[] = [];
let projectsOffset = 0;
let moreProjects = false;
let selectedProject = '';
let workspaceVersion = 0;
let analysisVersion = 0;
let projectsVersion = 0;
const kinds:[string,string][] = [['pentest','Penetration Testing'],['bug_bounty','Bug Bounty']];
const projectPath = (project:string)=>'workspaces/'+project;
const projectLabel = (project:Project)=>kinds.find(([id])=>id===project.kind)![1]+' · '+project.name;

async function fetchProjects(reset=true) {
  const version = ++projectsVersion;
  const offset = reset ? 0 : projectsOffset;
  const page:Project[] = await api('workspaces?offset='+offset);
  if (version !== projectsVersion) return;
  projects = reset ? page : [...projects,...page.filter(row=>!projects.some(project=>project.id===row.id))];
  projectsOffset = offset + page.length;
  moreProjects = page.length === 50;
  if (!projects.some(project=>project.id===selectedProject)) selectedProject = projects[0]?.id ?? '';
}

async function loadProjects(view:string) {
  try {
    if (projects.length === 0) await fetchProjects();
    if ($('sora-app').dataset.screen !== view) return;
    if (view === 'findings') renderFindingPicker();
    else renderWorkspaces();
  } catch(error) {
    notice(describe(error));
  }
}

function projectChoices(select:HTMLSelectElement) {
  select.replaceChildren(...projects.map(project=>new Option(projectLabel(project),project.id)));
  if (!projects.length) select.append(new Option('No workspaces available',''));
  select.value = selectedProject;
}

function chooseProject(id:string) {
  if (selectedProject === id) return;
  selectedProject = id;
  ++workspaceVersion;
  ++analysisVersion;
  $('aBody').replaceChildren(node('p','Select a finding in this workspace.','empty'));
}

async function addProjectPage(view:string) {
  try {
    await fetchProjects(false);
    if ($('sora-app').dataset.screen !== view) return;
    if (view === 'findings') renderFindingPicker();
    else renderWorkspaces();
  } catch(error) {
    notice(describe(error));
  }
}

function renderWorkspaces() {
  const host = $('workspace-body');
  const picker = node('label','Workspace','field');
  const select = node('select');
  projectChoices(select);
  picker.append(select);
  select.onchange = ()=>{
    chooseProject(select.value);
    void workspaceDetails();
  };
  const create = makeForm('Create workspace',[selection('kind','Workspace type',kinds),field('name','Name')],'Create workspace',async data=>{
    const project:Project = await api('workspaces',Object.fromEntries(data));
    chooseProject(project.id);
    await fetchProjects();
    if (!$('v-manual').hidden) renderWorkspaces();
  });
  const details = node('section');
  details.id = 'workspace-details';
  host.replaceChildren(picker,create,details);
  if (moreProjects) picker.append(button('More workspaces',()=>void addProjectPage('manual'),'btn ghost'));
  void workspaceDetails();
}

function showPages<T extends {seq:number}>(host:HTMLElement, route:string, draw:(row:T)=>HTMLElement|null, empty:string) {
  const load = async (after:number)=>{
    host.querySelector('.page-more')?.remove();
    try {
      const records:T[] = await api(route+'?after='+after);
      if (!host.isConnected) return;
      if (!after) host.replaceChildren();
      for (const item of records) {
        const rendered = draw(item);
        if (rendered) host.append(rendered);
      }
      if (!host.childElementCount && records.length < 50) host.append(node('p',empty,'empty'));
      if (records.length === 50) {
        host.append(button('Load more',()=>void load(records.at(-1)!.seq),'btn ghost page-more'));
      }
    } catch(error) {
      if (host.isConnected) {
        host.append(node('p',describe(error),'empty'),button('Retry',()=>void load(after),'btn ghost page-more'));
      }
    }
  };
  void load(0);
}

type ObservedComponent = {ecosystem:string,name:string,version:string,exposure:string};

function componentLabel(component:ObservedComponent) {
  return [component.ecosystem,component.name,component.version].join(' ');
}

function recordCard(record:RecordEntry) {
  const title = record.data.title ?? record.data.name ?? record.data.host ?? record.kind;
  const element = card(String(title));
  for (const [key,value] of Object.entries(record.data)) {
    if (['title','name','host'].includes(key)) continue;
    if (key === 'component' && record.kind === 'evidence') {
      const component = value as ObservedComponent;
      element.append(node('p','Observed component · '+componentLabel(component)+
        ' · Reported exposure '+component.exposure,'record-content'));
    } else if (record.kind === 'artifact_import' && key === 'records') {
      for (const link of value as {finding:string,evidence:string}[]) {
        element.append(node('p','Finding '+link.finding+' · Evidence '+link.evidence,'record-content'));
      }
    } else {
      element.append(node('p',key.replaceAll('_',' ')+': '+String(value),'record-content'));
    }
  }
  element.append(node('small',record.created+' · '+record.id,'empty'));
  return element;
}

async function workspaceDetails() {
  const target = $('workspace-details');
  if (!target) return;
  const project = selectedProject;
  const version = ++workspaceVersion;
  if (!project) {
    target.replaceChildren(node('p','Create a workspace to register targets and manage records.','empty'));
    return;
  }
  target.replaceChildren(node('p','Loading workspace…','empty'));
  const path = projectPath(project);
  const mutate = (kind:string, fields:Field[], label:string, normalize=(d:FormData):object=>Object.fromEntries(d))=>
    makeForm(label,fields,label,async data=>{
      await api(path+'/'+kind,normalize(data));
      if (version === workspaceVersion) {
        notice(label+' saved.');
        await workspaceDetails();
      }
    });

  try {
    const targets:RecordEntry[] = await api(path+'/target');
    if (version !== workspaceVersion || !target.isConnected) return;
    const t:Field = {name:'target',label:'Registered target ID',type:'suggest',
      options:targets.map(record=>[record.id,String(record.data.host)])};
    const operations:[string,string][] = [['assessment_plan','Assessment planning'],['evidence_review','Evidence review']];
    const result = node('div');
    const scope = makeForm('Check scope',[t,selection('operation','Operation',operations)],'Check scope',async data=>{
      const outcome = await api(path+'/scope',Object.fromEntries(data));
      result.replaceChildren(card(outcome.allowed ? 'Within recorded scope' : 'Scope denied',
        describe(new Error(outcome.reason))+(outcome.authorization?' · Authorization '+outcome.authorization:'')));
    });
    const artifactResult = node('p','','empty');
    artifactResult.setAttribute('role','status');
    const importArtifact = makeForm('Import security artifact',[
      t,selection('format','Artifact format',[
        ['burp','Burp Suite XML'],['nmap','Nmap XML'],['zap','OWASP ZAP JSON or XML'],
        ['har','Sanitized HAR'],['sarif','SARIF 2.1.0'],['evidence','Structured evidence JSON']
      ]),{name:'artifact',label:'Report file (up to 480 KiB)',type:'file',accept:'.xml,.json,.har,.sarif'}
    ],'Import artifact',async (data,form)=>{
      artifactResult.textContent = '';
      const file = data.get('artifact');
      if (!(file instanceof File) || !file.size || file.size > 480 * 1024) {
        throw new Error('Choose a report file up to 480 KiB.');
      }
      const summary = await api(path+'/artifacts/import',{
        target:data.get('target'),format:data.get('format'),content:await encodeFile(file)
      });
      if (version !== workspaceVersion || !form.isConnected) return;
      form.reset();
      artifactResult.textContent = (summary.duplicate ? 'Artifact already imported.' :
        `${summary.findings_created} findings and ${summary.evidence_created} evidence records added.`) +
        (summary.skipped ? ` ${summary.skipped} observations for other hosts skipped.` : '');
      browseRecords();
    });
    const context = node('div');
    const resolveContext = makeForm('Resolve project context',[
      field('query','Query',1000),check('include_shared_knowledge','Include shared Knowledge Base excerpts'),
      check('include_evidence','Include matching workspace evidence')
    ],'Resolve context',async data=>{
      const records = await api(path+'/context/resolve',{
        query:data.get('query'),include_shared_knowledge:data.has('include_shared_knowledge'),
        include_evidence:data.has('include_evidence')
      });
      context.replaceChildren(
        ...records.notes.map(recordCard),
        ...(records.evidence ?? []).map(recordCard),
        ...records.memory.map(row=>card(row.topic,row.content)),
        ...records.knowledge.map(row=>card(row.citation+' · '+row.name,row.body))
      );
      if (!context.childElementCount) context.append(node('p','No matching context.','empty'));
    });
    target.replaceChildren(
      mutate('target',[field('host','Exact DNS name or IP address',253)],'Register target'),
      mutate('context',[long('text','Project note')],'Save project note'),
      resolveContext,context,
      mutate('authorization',[t,long('written_permission','Written permission'),long('rules_of_engagement','Rules of Engagement'),
        field('expires','Expires in UTC (YYYY-MM-DDTHH:MM:SSZ)',20),
        check('assessment_plan','Allow assessment planning'),check('evidence_review','Allow evidence review'),
        check('approve','I confirm the written authorization and Rules of Engagement',true)
      ],'Record authorization',data=>({
        target:data.get('target'),written_permission:data.get('written_permission'),
        rules_of_engagement:data.get('rules_of_engagement'),expires:data.get('expires'),
        operations:operations.map(([id])=>id).filter(id=>data.has(id)),approve:data.has('approve')
      })),
      mutate('revocation',[t,long('reason','Revocation reason',1000)],'Revoke authorization'),
      scope,result,
      mutate('plan',[t,field('title','Title'),long('notes','Assessment plan')],'Save assessment plan'),
      mutate('finding',[t,field('title','Title'),long('description','Description')],'Record finding'),
      ...(targets.length ? [importArtifact,artifactResult] : []),
      button('Open project findings',()=>window.soraShow('findings'),'btn ghost')
    );
    const browse = node('section');
    const kind = node('select');
    kind.setAttribute('aria-label','Workspace record type');
    for (const [value,label] of [['history','Audit history'],['target','Registered targets'],['authorization','Written authorizations'],
      ['revocation','Revocations'],['plan','Assessment plans'],['context','Project notes'],['artifact_import','Artifact imports']]) kind.append(new Option(label,value));
    const records = node('div');
    function browseRecords() {
      const page = node('div');
      records.replaceChildren(page);
      if (kind.value === 'history') showPages<AuditEntry>(page,path+'/history',row=>{
        const item = card(row.kind,row.created+' · '+row.id);
        item.append(button('View record',async ()=>{
          try {
            const record = await api(path+'/records/'+row.id);
            if (item.isConnected) item.replaceWith(recordCard(record));
          } catch(error) {
            notice(describe(error));
          }
        },'btn ghost'));
        return item;
      },'No workspace activity yet.');
      else showPages<RecordEntry>(page,path+'/'+kind.value,recordCard,'No records of this type.');
    }
    kind.onchange = browseRecords;
    browse.append(node('h3','Workspace records'),kind,records);
    target.append(browse);
    browseRecords();
  } catch(error) {
    if (version === workspaceVersion) target.replaceChildren(node('p',describe(error),'empty'));
  }
}

function renderFindingPicker() {
  const select = $<HTMLSelectElement>('finding-project');
  projectChoices(select);
  select.onchange = ()=>{
    chooseProject(select.value);
    renderFindingPicker();
  };
  const project = selectedProject;
  const page = node('div');
  $('fList').replaceChildren(page);
  if (moreProjects) $('fList').append(button('More workspaces',()=>void addProjectPage('findings'),'btn ghost'));
  if (!project) {
    page.append(node('p','Create a Penetration Testing or Bug Bounty workspace to record findings.','empty'),
      button('Open workspaces',()=>window.soraShow('manual'),'btn ghost'));
    return;
  }
  showPages<RecordEntry>(page,projectPath(project)+'/finding',finding=>{
    const row = node('article','','row');
    const text = node('div','','t');
    const source = finding.data.artifact_format;
    text.append(node('b',String(finding.data.title)),node('span',
      (source ? 'Imported '+String(source).toUpperCase()+' · ' : '')+finding.created));
    row.append(text,button('Analyze',()=>void showFinding(project,finding.id),'btn ghost'));
    return row;
  },'No findings recorded in this workspace.');
}

type TriageObservation = {finding:string,evidence:string,format:string,artifact_import:string,
  component:ObservedComponent|null};
type Triage = {
  applicability:string, false_positive:string, priority:{level:string,reason:string}, review_signals:string[],
  advisories:{key:string,id:string,source:string,url:string,retrieved:string,active:boolean,kev:boolean}[],
  observations:TriageObservation[],
  correlations:(TriageObservation & {shared_identifiers:string[],component_match:boolean,
    different_format:boolean,repeated_text:boolean})[],
  evaluations:{advisory:string,status:string,component:ObservedComponent,evidence:string[]}[],
  recommendations:{advisory:string,fixed_version:string,component:ObservedComponent}[],
  next_step:string
};

function triageSection(triage:Triage, project:string) {
  const section = card('Finding triage');
  const label = (value:string)=>value.replaceAll('_',' ');
  const advisories = new Map(triage.advisories.map(advisory=>[advisory.key,advisory]));
  section.append(node('p','Advisory applicability · '+label(triage.applicability)),
    node('p','False-positive assessment · '+label(triage.false_positive)),
    node('p','Triage priority · '+label(triage.priority.level)+' · '+triage.priority.reason));
  for (const signal of triage.review_signals) section.append(node('p',signal));
  if (triage.observations.length) section.append(node('h3','Observed components'));
  for (const row of triage.observations) {
    if (row.component) section.append(node('p',componentLabel(row.component)+' · '+row.format.toUpperCase()+
      ' import '+row.artifact_import+' · Evidence '+row.evidence));
  }
  if (triage.correlations.length) section.append(node('h3','Related imported evidence'));
  for (const row of triage.correlations) {
    const basis = [
      row.shared_identifiers.length ? 'Shared advisory '+row.shared_identifiers.join(', ') : '',
      row.component_match ? 'Matching component' : '',
      row.different_format ? 'Different artifact format' : '',
      row.repeated_text ? 'Repeated evidence text' : ''
    ].filter(Boolean).join(' · ');
    section.append(node('p',basis+' · '+row.format.toUpperCase()+' import '+row.artifact_import+
      ' · Evidence '+row.evidence),
      button('Open related finding',()=>void showFinding(project,row.finding),'btn ghost'));
  }
  if (triage.advisories.length) section.append(node('h3','Cached advisory sources'));
  for (const advisory of triage.advisories) {
    const line = node('p');
    const link = node('a',advisory.source+' · '+advisory.id);
    if (advisory.url.startsWith('https://')) link.href = advisory.url;
    line.append(link,document.createTextNode(' · Retrieved '+advisory.retrieved+
      (advisory.active ? '' : ' · Withdrawn or rejected')+(advisory.kev ? ' · CISA KEV' : '')));
    section.append(line);
  }
  for (const result of triage.evaluations) {
    const advisory = advisories.get(result.advisory);
    section.append(node('p',componentLabel(result.component)+' · '+label(result.status)+
      ' · '+advisory?.source+' '+advisory?.id+' · Evidence '+result.evidence.join(', ')));
  }
  section.append(node('h3','Remediation'));
  for (const remedy of triage.recommendations) {
    const advisory = advisories.get(remedy.advisory);
    section.append(node('p',remedy.component.name+' · Candidate fixed version '+remedy.fixed_version+
      ' · '+advisory?.source+' '+advisory?.id));
  }
  section.append(node('p',triage.next_step));
  return section;
}

function findingTasks(path:string, finding:string) {
  const section = card('Agent tasks');
  const rows = node('div');
  const status = node('p','','empty');
  status.setAttribute('role','status');
  async function refresh() {
    const tasks = await api(path+'/findings/'+finding+'/tasks');
    rows.replaceChildren();
    for (const task of tasks) {
      const item = card(task.goal.replaceAll('_',' '),task.state.replaceAll('_',' '));
      item.append(node('p',task.steps.map(step=>step.capability+' · '+step.state).join(' / ')),
        node('p','Attempts '+task.attempts+'/'+task.step_budget+' · Output '+task.output_bytes+'/'+task.byte_budget+
          ' bytes · Expires '+new Date(task.expires*1000).toLocaleString()));
      if (task.error) item.append(node('p',task.error.replaceAll('_',' ')));
      const token = task.generation ? {generation:task.generation} : {};
      function action(label:string, action:string, body:object) {
        item.append(button(label,async ()=>{
          try {
            await api(path+'/tasks/'+task.id+'/'+action,body);
            await refresh();
          } catch(error) { status.textContent = describe(error); }
        },'btn ghost'));
      }
      if (task.state === 'awaiting_approval') action('Approve plan','approve',{approve:true});
      if (['interrupted','paused'].includes(task.state)) action('Authorize resume','resume',{approve:true,...token});
      const next = task.steps.find(step=>step.state==='pending');
      if (task.state === 'ready' && next) action('Run '+next.capability,'advance',{step:next.capability,...token});
      if (task.state === 'ready') {
        const reads = task.steps.filter(step=>step.state==='pending' && step.capability!=='synthesize')
          .map(step=>step.capability);
        if (reads.length) action('Approve and run '+reads.join(' → '),'automate',{approve:true,steps:reads,...token});
      }
      if (['ready','running'].includes(task.state)) action('Pause task','pause',token);
      if (task.state === 'paused' && task.checkpoint_reason) item.append(node('p',task.checkpoint_reason.replaceAll('_',' ')));
      for (const step of task.steps) {
        if (step.started) item.append(node('p',step.capability+' · '+step.mode+' · '+step.started+
          (step.snapshot ? ' · Evidence snapshot '+step.snapshot : '')));
      }
      if (['awaiting_approval','interrupted','paused','ready','running'].includes(task.state)) action('Cancel task','cancel',{});
      if (task.state === 'completed') item.append(button('View result',async ()=>{
        try {
          const current = await api(path+'/tasks/'+task.id);
          status.textContent = JSON.stringify(current.result,null,2);
        } catch(error) { status.textContent = describe(error); }
      },'btn ghost'));
      rows.append(item);
    }
  }
  section.append(makeForm('Create task',[selection('goal','Goal',[
    ['review_evidence','Review evidence'],['research_remediation','Research remediation']
  ])],'Create plan',async data=>{
    await api(path+'/tasks',{finding,goal:data.get('goal')});
    await refresh();
  }),button('Refresh tasks',()=>void refresh().catch(error=>{status.textContent=describe(error);}),
    'btn ghost'),status,rows);
  void refresh().catch(error=>{status.textContent=describe(error);});
  return section;
}

async function showFinding(project:string,id:string) {
  if (project !== selectedProject) return;
  const version = ++analysisVersion;
  const path = projectPath(project);
  const host = $('aBody');
  host.replaceChildren(node('p','Loading finding…','empty'));
  window.soraShow('analysis');
  try {
    const finding:RecordEntry = await api(path+'/records/'+id);
    const target:RecordEntry = await api(path+'/records/'+finding.parent);
    if (version !== analysisVersion || project !== selectedProject) return;
    const summary = recordCard(finding);
    summary.append(node('p','Registered target: '+String(target.data.host)));
    const evidence = node('div');
    const loadEvidence = ()=>{
      const page = node('div');
      evidence.replaceChildren(page);
      showPages<RecordEntry>(page,path+'/evidence',record=>
        record.parent === id ? recordCard(record) : null,'No evidence attached.');
    };
    const form = makeForm('Add text evidence',[field('name','Name'),field('source','Source or collection reference'),long('text','Redacted evidence')],'Add evidence',async (data,form)=>{
      await api(path+'/evidence',{...Object.fromEntries(data),finding:id});
      form.reset();
      if (version === analysisVersion) await showFinding(project,id);
    });
    const analysis = card('Evidence analysis');
    host.replaceChildren(summary,analysis,form,node('h3','Evidence'),evidence);
    loadEvidence();
    const endpoint = path+'/findings/'+id;
    const report = await api(endpoint+'/report').catch(error=>{
      analysis.append(node('p',describe(error),'empty'));
      return null;
    });
    if (!report || version !== analysisVersion) return;
    analysis.append(node('p','Hypothesis: '+report.hypothesis),
      node('p','Review: '+report.status+' · Confidence: '+report.confidence),
      node('p',report.guidance),node('h3','Observed excerpts'));
    for (const obs of report.observations) analysis.append(node('p',obs.excerpt+' — '+obs.source+
      ' · '+obs.id+(obs.duplicate_of ? ' · Duplicate of '+obs.duplicate_of : '')));
    if (!report.complete) analysis.append(node('p','Partial report: latest 40 evidence records.'));
    for (const id of report.integrity_failures) analysis.append(node('p','Integrity check failed: '+id));
    for (const link of report.related) analysis.append(node('p','Matching evidence '+link.evidence+' in finding '+link.finding));
    if (report.review) analysis.append(node('p',report.review.reason));
    if (report.review?.risk) analysis.append(node('p','Owner-reported CVSS '+report.review.risk.version+
      ': '+report.review.risk.score+' ('+report.review.risk.severity+')'));
    host.append(findingTasks(path,id));
    if (report.triage) analysis.append(triageSection(report.triage,project));
    analysis.append(makeForm('Owner review',[
      selection('outcome','Decision',[['inconclusive','Inconclusive'],['false_positive','False positive'],['verified','Verify finding']]),
      long('reason','Review rationale',1000),{...field('score','Optional CVSS 3.1 base score'),required:false},
      check('approve','I reviewed this evidence and approve this decision',true)
    ],'Record decision',async data=>{
      const score = String(data.get('score')).trim();
      if (score && !/^(?:10(?:\.0)?|[0-9](?:\.[0-9])?)$/.test(score)) throw new Error('Enter a score from 0 to 10.');
      await api(endpoint+'/review',{snapshot:report.snapshot,outcome:data.get('outcome'),reason:data.get('reason'),
        approve:data.has('approve'),cvss_score:score ? Number(score) : null,cvss_version:score ? '3.1' : null});
      if (version === analysisVersion) await showFinding(project,id);
    }));
    const references = node('div');
    analysis.append(button('Load project memory, shared knowledge and cached advisories',async ()=>{
      try {
        const result = await api(endpoint+'/references',{});
        references.replaceChildren(node('h3','Background references'));
        for (const [category,rows] of Object.entries(result)) {
          for (const row of rows as {source:string,excerpt:string}[]) references.append(node('p',category+' · '+row.source+' · '+row.excerpt));
        }
        if (references.childElementCount === 1) references.append(node('p','No matching references.'));
      } catch(error) { references.replaceChildren(node('p',describe(error))); }
    },'btn ghost'),references);
  } catch(error) {
    if (version === analysisVersion) host.replaceChildren(node('p',describe(error),'empty'));
  }
}

type KnowledgeDocument = {id:string,name:string,share:number};
type KnowledgeExcerpt = {citation:string,name:string,heading?:string,version?:string,chunk_id:number,body:string};
let knowledgeVersion = 0;

function encodeFile(file:File):Promise<string> {
  return new Promise((resolve,reject)=>{
    const reader = new FileReader();
    reader.onerror = ()=>reject(reader.error);
    reader.onload = ()=>resolve(String(reader.result).split(',')[1]);
    reader.readAsDataURL(file);
  });
}

async function refreshKnowledge() {
  const host = $('knowledge-body');
  const version = ++knowledgeVersion;
  host.replaceChildren(node('p','Loading approved documents…','empty'));
  try {
    const docs:KnowledgeDocument[] = await api('kb');
    if (version !== knowledgeVersion) return;
    const matches = node('div');
    const search = makeForm('Search documents',[{name:'query',label:'Search query',type:'search',max:4000}],'Search',async data=>{
      const rows:KnowledgeExcerpt[] = await api('kb/search',{query:data.get('query')});
      matches.replaceChildren(...rows.map(row=>card([
        row.citation,row.name,row.heading,row.version,'chunk '+row.chunk_id
      ].filter(Boolean).join(' · '),row.body)));
      if (!rows.length) matches.append(node('p','No matching excerpts.','empty'));
    });
    const upload = makeForm('Upload document',[
      {name:'file',label:'Text, Markdown, JSON, HTML, DOCX or PDF',type:'file'},
      check('approve','Approve indexing on this device',true),
      check('share','Allow quoted excerpts in model context')
    ],'Upload',async data=>{
      const file = data.get('file');
      if (!(file instanceof File) || !file.size || file.size > 512000) throw new Error('Choose a file up to 512 KB.');
      await api('kb/upload',{name:file.name,content:await encodeFile(file),approve:true,share:data.has('share')});
      notice('Document uploaded.');
      await refreshKnowledge();
    });
    const list = node('section');
    list.append(node('h3','Approved documents'));
    for (const doc of docs) {
      const row = card(doc.name,doc.share?'Shared with SORA':'Local search only');
      row.append(button('Delete',async ()=>{
        if (!confirm('Delete '+doc.name+' from the Knowledge Base?')) return;
        try {
          await api('kb/'+doc.id+'/delete',{approve:true});
          await refreshKnowledge();
        } catch(error) {
          notice(describe(error));
        }
      },'btn ghost'));
      list.append(row);
    }
    if (!docs.length) list.append(node('p','No approved documents yet.','empty'));
    host.replaceChildren(search,matches,upload,list);
  } catch(error) {
    if (version === knowledgeVersion) host.replaceChildren(node('p',describe(error),'empty'));
  }
}
