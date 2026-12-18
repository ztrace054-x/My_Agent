import {comparisonNotice, briefText, engineCheck, outline, verifiedMcpRead, verifiedMcpList, toolIntent, providerExplanation, api, ApiError, endSession, follow, memoryCandidate, recallQuery, messageTooLong, requestId, sessionSignal} from './live.js';
import type {Conversation, Message, ProviderStatus} from './live.js';
import {ChatVoice} from './voice.js';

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
const shell = $('sora-app');
const history = $('history');
let historyOpener:HTMLElement|null = null;

function toggleHistory(open:boolean, opener?:HTMLElement, restoreFocus=false) {
  history.hidden = !open;
  document.querySelectorAll('[data-chat-history]').forEach(control=>control.setAttribute('aria-expanded',String(open)));
  if (open) {
    historyOpener = opener ?? null;
    $('q').focus();
  } else {
    const trigger = opener ?? historyOpener;
    if (restoreFocus) (trigger?.getClientRects().length ? trigger : $('toolbar-history')).focus();
    historyOpener = null;
  }
}
const notice = (message:string) => window.soraNotify(message);
let chats:Conversation[] = [];
let current:Conversation|null = null;
type LookupPreview = {status:'approval_required'; approval_id:string; source:string; host:string;
  parameters:Record<string,string>};
type LookupResult = {untrusted:boolean;source:string; source_url:string; retrieved_at:string;
  record:Record<string,string|number|boolean|null>};
type LocalTurn = {after:string|null; question:string; answer:string;
  preview?:LookupPreview; result?:LookupResult; recall?:true; nodeVersion?:string};
// Local recall and tool turns stay in this view and out of provider history.
let localTurns:LocalTurn[] = [];
let provider:ProviderStatus|null = null;
let messageId = '';
let busy = false;
let sending = false;
let switching = false;
let request: {chat:string,text:string,id:string}|null = null;
// In-memory only. The empty key belongs to the unsent new conversation.
const drafts = new Map<string, {text:string, pending:typeof request}>();
let historyOffset = 0;
let moreChats = false;

const voice = new ChatVoice({
  input, mic:$<HTMLButtonElement>('voice-input'), read:$<HTMLButtonElement>('voice-read'),
  language:$<HTMLSelectElement>('voice-language'), status:$('voice-status'),
  allowed:()=>!$('sora-app').inert && !$('v-chat').hidden && !document.hidden && !busy && !switching,
  reply:()=>current?.messages.findLast(message=>message.role === 'assistant' && message.state === 'completed' && message.text.trim())?.text ?? '',
  stateChanged:state=>{
    if (state === 'starting') setOrb('processing','Starting microphone');
    else if (state === 'listening') setOrb('processing','Listening');
    else if (state === 'ready') setOrb('processing','Release to finish');
    else if (state === 'transcribing') setOrb('processing','Transcribing');
    else if (state === 'speaking') setOrb('responding','Speaking');
    else setOrb('idle');
    syncChat();
  },
});
sessionSignal.addEventListener('abort',()=>voice.cancel());

function describe(error:unknown) {
  if (error instanceof ApiError && error.message === 'openai_calculator_not_available') return 'OpenAI calculator testing is not enabled for this configuration. Use /calc for a free local result.';
  if (error instanceof ApiError && error.message === 'local_only_unsupported') return 'This draft no longer matches a local operation. Nothing was sent to a provider.';
  if (error instanceof ApiError && error.message === 'request_locality_changed') return 'This request already belongs to an earlier provider turn. Its result is unchanged.';
  if (error instanceof ApiError && error.message === 'invalid_calculator_expression') return 'Use a valid short arithmetic expression. Nothing was sent.';
  if (error instanceof ApiError && error.message === 'offline_mode') return 'Local mode is active. Select a configured provider in Models for this request.';
  if (error instanceof ApiError && error.message === 'endpoint_approval_required') return 'Approve the selected API endpoint before sending this paid request.';
  if (error instanceof ApiError && error.message === 'model_approval_required') return 'Approve the selected model before sending this paid request.';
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
  if (view !== 'manual') {
    document.querySelectorAll<HTMLDetailsElement>('#workspace-body details[data-ephemeral][open]')
      .forEach(panel=>{panel.open=false;});
  }
  for (const name of views) $('v-'+name).hidden = name !== view;
  if (view !== 'chat') voice.cancel();
  $('sora-app').dataset.screen = view;
  toggleHistory(false);
  $<HTMLDetailsElement>('conversation-actions').open = false;
  $<HTMLDetailsElement>('voice-options').open = false;
  window.soraMenuSync?.(view);
  for (const selector of document.querySelectorAll('[data-view]')) {
    if (selector.getAttribute('data-view') === view) selector.setAttribute('aria-current','true');
    else selector.removeAttribute('aria-current');
  }
  if ($('sora-app').inert) return;
  if (view === 'chat') void voice.refresh();
  if (view === 'findings' || view === 'manual') void loadProjects(view);
  if (view === 'knowledge') void refreshKnowledge();
  if (view === 'models' && !switching) void loadProvider().catch(error=>notice(describe(error)));
}

for (const item of document.querySelectorAll<HTMLButtonElement>('[data-view]')) {
  item.addEventListener('click',()=>window.soraShow(item.dataset.view));
}

async function signOut() {
  voice.cancel();
  try {
    await api('auth/logout',{});
    endSession();
  } catch(error) {
    if (error instanceof ApiError && error.status === 401) endSession();
    else notice('Sign-out failed. '+describe(error));
  }
}

function setOrb(state:'idle'|'thinking'|'responding'|'error'|'processing', label='') {
  $('v-chat').dataset.orbState = state;
  if ($('orb-status').textContent !== label) $('orb-status').textContent = label;
}

function chatStatus(text='', error=false) {
  const status = $('chat-status');
  status.textContent = text;
  status.classList.toggle('chat-error',error);
  if (error) setOrb('error','Needs attention');
}

const localMemory = location.protocol === 'http:' && ['localhost','127.0.0.1'].includes(location.hostname);

function projectReviewQuery(text:string) {
  if (!localMemory || document.querySelector('[data-mode=research][aria-pressed=true]')) return false;
  return /^(?:what have we completed|what['’]s the progress|what did we decide|what should we do next) for project(?:[ .!?]|$)/i
    .test(text.replace(/\s+/g,' '));
}

type AssessmentTask = {id:string; goal:string; state:string; freshness?:'current_verified'|'stale'|'unverified'};

function assessmentTaskText(task:AssessmentTask) {
  const evidence = {
    current_verified:'Current owner-verified evidence',
    stale:'Historical completion · evidence or review changed',
    unverified:'Historical completion · current result not verified'
  };
  return [label(task.goal),label(task.state),task.freshness && evidence[task.freshness],task.id]
    .filter(Boolean).join(' · ');
}

type ProjectReview = {
  project:string; as_of:string; task_counts?:Record<string,number>;
  projects?:PlanningRecord[]; goals?:PlanningRecord[]; decisions?:PlanningRecord[]; recent_tasks?:PlanningRecord[];
  next_action?:{action:string; task?:PlanningRecord};
  assessment_tasks?:{records:AssessmentTask[]; truncated:boolean};
};

function projectReviewText(result:ProjectReview) {
  const lines = ['Private project review · '+result.project,'Recorded as of '+result.as_of];
  const record = (row:PlanningRecord) => [row.topic,row.content+(row.excerpt_truncated ? ' …' : ''),
    row.planning && ('Owner-recorded '+label(row.planning.state)),
    row.source,'revision '+row.version].filter(Boolean).join(' · ');
  if (result.task_counts) lines.push(Object.entries(result.task_counts)
    .map(([state,count])=>'Recorded '+label(state)+': '+count).join(' · ') || 'No recorded tasks.');
  if (result.next_action) {
    lines.push('Suggested next action · '+label(result.next_action.action));
    if (result.next_action.task) lines.push(record(result.next_action.task));
  }
  for (const [name,rows] of [['Projects',result.projects],['Goals',result.goals],['Decisions',result.decisions],['Tasks',result.recent_tasks]] as const) {
    if (rows) lines.push(name,...(rows.length ? rows.map(record) : ['No matching current records.']));
  }
  if (result.assessment_tasks) {
    const {records,truncated} = result.assessment_tasks;
    lines.push('Authorized assessment tasks',...(records.length ? records.map(assessmentTaskText) : ['No matching authorized tasks.']));
    if (truncated) lines.push('The task window is bounded.');
  }
  return lines.join('\n');
}

// A local receipt never echoes potentially sensitive input or enters chat history.
function memoryReceipt(answer:string, failed=false, detail='') {
  chatStatus(answer,failed);
  localTurns.push({after:current?.messages.at(-1)?.id ?? null,question:'Local memory request',
    answer:answer+detail,recall:true});
}

async function localMemoryRequest(text:string, candidate:string|null, recall:string|null, projectReview:boolean) {
  const status = $('chat-status');
  const submitted = input.value;
  chatStatus();
  setOrb('processing',projectReview ? 'Checking recorded project work' : 'Checking local memory');
  busy = true;
  syncChat();
  try {
    if (projectReview) {
      const result:ProjectReview = await api('productivity/review',{query:text});
      localTurns.push({after:current?.messages.at(-1)?.id ?? null,question:text,answer:projectReviewText(result),recall:true});
    } else if (recall !== null) {
      if (!recall) {
        status.textContent = 'Ask what you remember about a topic or project.';
        return;
      }
      const result: {records:OwnerMemory[]} = await api('memory/recall',{text:recall});
      const answer = result.records.map(row=>[row.project,row.content].filter(Boolean).join(' · ')).join('\n')
        || 'No matching current memory was found locally.';
      localTurns.push({after:current?.messages.at(-1)?.id ?? null,question:text,answer,recall:true});
      status.textContent = '';
    } else {
      const result = await api('memory/remember',{text});
      if (result.status === 'disabled' || result.status === 'review') {
        const reason = result.status === 'disabled' ? 'Automatic memory is off.' : 'Review required.';
        memoryReceipt(reason+' Nothing was saved.');
        openMemory(candidate ?? '',submitted,result.draft ?? undefined,reason+' Nothing was saved.');
        return;
      }
      if (result.status === 'rejected') {
        memoryReceipt(candidate === '' ? 'Nothing was saved. Check the request and any instructions against saving.'
          : 'Nothing was saved. Check for sensitive, quoted or temporary details.',true);
        return;
      }
      if (!['existing','updated','saved'].includes(result.status)) throw new Error('Unconfirmed memory write');
      const outcome = result.status === 'existing' ? 'Already saved locally.'
        : result.status === 'updated' ? 'Private memory updated.' : 'Saved privately.';
      const detail = result.status === 'existing' ? ' No duplicate was created.'
        : result.status === 'updated' ? ' This replaces the previous version.'
        : ' You can ask me to recall it in a new chat.';
      memoryReceipt(outcome + (result.project ? ' Project '+result.project+'.' : '')
        + (result.version ? ' Revision '+result.version+'.' : ''),false,detail);
    }
    if (input.value === submitted) input.value = '';
  } catch(error) {
    const message = projectReview && error instanceof ApiError && error.message === 'explicit_project_required'
      ? 'Enter one exact project slug or workspace ID.' : describe(error);
    if (candidate !== null) memoryReceipt('Could not verify local storage. Check Memory before retrying.',true);
    else chatStatus(message,true);
  } finally {
    if ($('v-chat').dataset.orbState === 'processing') setOrb('idle');
    busy = false;
    // History buttons inherit busy when rendered. Restore navigation on every outcome.
    renderChat();
    if (!$('v-chat').hidden && !memoryDialog.open && !voice.capturing) input.focus();
  }
}

type Capability = {id:string;name:string;purpose:string;state:string;configuration:string;
  inputs:string[];outputs:string[];permission:string;limits:string;timeout_seconds:number|null;
  verification:string;action:string;failure:string};
type Catalog = {capabilities:Capability[];provider:string;provider_state:string};
let toolRequest:AbortController|null=null;
const recent = new Map<string,string>(); // tab-only outcomes, never inputs, excerpts or endpoints

async function connectorCall(id:string,path:string,data:object) {
  recent.set(id,'Running');
  try {
    const result=await api(path,data);
    recent.set(id,'Request succeeded');
    return result;
  } catch (error) {
    recent.set(id,'Request failed');
    throw error;
  }
}

function capabilityText(row:Capability) {
  const last = recent.get(row.id);
  const detail = (row.id==='mcp' || Object.hasOwn(publicSources,row.id)) && row.state==='available'
    ? (last?' Last operation in this tab · '+last+'.':' No verified result in this tab.') : '';
  return row.name+' · '+row.state+' · '+row.configuration+'. '+row.permission+'. '+row.action+detail;
}

async function runLocalTool(text:string, intent:NonNullable<ReturnType<typeof toolIntent>>) {
  const submitted = input.value;
  const request = new AbortController();
  const signal = AbortSignal.any([request.signal,sessionSignal,AbortSignal.timeout(8000)]);
  toolRequest=request;
  busy=true;
  const search = intent.query !== undefined;
  const brief = intent.topics !== undefined || intent.guide !== undefined;
  const title = brief ? 'Local evidence' : search ? 'Local document search' : 'Connector status';
  if (intent.query || brief) recent.set('knowledge','Running');
  chatStatus();
  setOrb('processing',title);
  syncChat();
  let answer='';
  try {
    if (intent.id==='identity') {
      answer="I'm SORA, Saad’s personal engineering assistant. Saad created me.";
    } else if (brief) {
      if (intent.topics) {
        const topics = intent.topics;
        if (topics.length<2 || topics.length>4 || topics.some(q=>!q || [...q].length>300)) {
          answer='Enter two to four topics of up to 300 characters each, separated by |.';
          recent.set('knowledge','Needs comparison topics');
          return;
        }
        answer=briefText(await api('kb/brief',{topics},signal),topics);
      } else {
        const guides:string[] = await api('kb/guides',undefined,signal);
        signal.throwIfAborted();
        const query = intent.guide?.toLowerCase();
        const choices = guides.filter(name=>query && (name.toLowerCase()===query ||
          (query.length>=5 && name.toLowerCase().startsWith(query+' '))));
        if (choices.length!==1) {
          answer='Choose a local check with /local-check followed by a title.\n'+guides.join('\n');
          recent.set('knowledge','Listed checks');
          return;
        }
        const guide = choices[0];
        answer=guide+'\n'+briefText(await api('kb/brief',{guide},signal));
      }
      signal.throwIfAborted();
      recent.set('knowledge','Local evidence checked');
    } else if (search) {
      if (!intent.query) {
        answer='Enter a search phrase after /local-search.';
        return;
      }
      const rows:KnowledgeExcerpt[] = await api('kb/search',{query:intent.query,limit:4},signal);
      signal.throwIfAborted();
      if (!Array.isArray(rows) || rows.length>4 || rows.some((r,i)=>r.citation!=='K'+(i+1)
        || typeof r.body!=='string' || !r.body.trim() || typeof r.name!=='string' || !Number.isInteger(r.chunk_id)))
        throw new Error('Invalid local result');
      answer=rows.length ? 'Local excerpts · untrusted document text\n'+rows.map(r=>
        '['+r.citation+'] '+r.name+' · chunk '+r.chunk_id+'\n'+r.body).join('\n\n') : 'No matching local excerpts.';
      recent.set('knowledge',rows.length?'Search succeeded':'Search completed without matches');
    } else {
      const result:Catalog=await api('capabilities',undefined,signal);
      signal.throwIfAborted();
      if (intent.id==='provider' || intent.id==='gemini') {
        answer=intent.id==='gemini' && result.provider!=='Gemini' ? 'Gemini is not selected. Check Models.'
          : 'Selected provider · '+result.provider_state+'. '+providerExplanation(result.provider_state);
      } else {
        const rows=result.capabilities.filter(row=>intent.id==='all'||row.id===intent.id);
        answer=rows.map(capabilityText).join('\n') || 'No matching connector in the catalog.';
      }
    }
    if(input.value===submitted) input.value='';
  } catch {
    const reason=request.signal.aborted?'Cancelled':signal.aborted?'Timed out':'Failed';
    if (search || brief) recent.set('knowledge',reason);
    answer=reason+' · '+title+'. No result verified. Your draft is preserved.';
  } finally {
    // Render excerpts literally. They must never enter stored messages or model context.
    localTurns.push({after:current?.messages.at(-1)?.id ?? null,question:text,answer});
    busy=false;
    toolRequest=null;
    setOrb('idle');
    renderChat();
    if (!$('v-chat').hidden) input.focus();
  }
}

// Generate a server setting for owner review. A checkbox never changes policy.
function sourceSetup(rows:Capability[]) {
  const panel=detailsCard('Configure public sources');
  panel.append(node('p','Select public sources to add. Apply the setting to the SORA server process and restart it. Existing sources are preserved.'));
  const setting=node('textarea');
  setting.readOnly=true;
  setting.setAttribute('aria-label','Server setting');
  setting.rows=3;
  const enabled = new Set(rows.filter(row=>row.state==='available').map(row=>row.id));
  const update=()=>{setting.value='SORA_PUBLIC_API_SOURCES='+[...enabled].join(',');};
  for (const row of rows) {
    const label=node('label',publicSources[row.id],'field');
    const box=node('input');
    box.type='checkbox';
    box.checked=box.disabled=enabled.has(row.id);
    box.onchange=()=>{
      if (box.checked) enabled.add(row.id); else enabled.delete(row.id);
      update();
    };
    label.prepend(box);
    panel.append(label);
  }
  update();
  panel.append(setting);
  return panel;
}

function lookupForm(source:string,dialog:HTMLDialogElement) {
  const fields:Record<string,Field[]>={
    github:[field('repo','Public owner/repository'),field('path','File path',240),field('commit','Full commit SHA',40)],
    'github-repo':[field('repo','Public owner/repository')],
    npm:[field('package','Public package name',214)],
    crossref:[field('doi','DOI or doi.org URL',260)]
  };
  if (!Object.hasOwn(fields,source)) return;
  return makeForm('Public lookup',fields[source],'Preview lookup',async data=>{
    if (busy || switching || voice.capturing) throw new Error('Finish the current turn first.');
    const value=(key:string)=>String(data.get(key)).trim();
    for (const key of data.keys()) if (!value(key) || /[\s?]/.test(value(key)))
      throw new Error('Enter a single public identifier in each field.');
    const text=source==='github' ? 'Read GitHub file '+value('repo')+' '+value('path')+' at '+value('commit') :
      source==='github-repo' ? 'Show GitHub repository '+value('repo') :
      source==='npm' ? 'npm package '+value('package') : 'Look up DOI '+value('doi');
    // Only the existing local preview can issue an approval. Never fall through to chat.
    if (!await previewLookup(text,{source,dialog})) return;
    dialog.close();
    window.soraShow('chat');
    renderChat();
    stream.querySelector<HTMLButtonElement>('.msg.ai:last-child [data-lookup-approve]')?.focus();
  });
}

async function connectors() {
  if ($('connectors')) return;
  const dialog=node('dialog','','card memory-dialog');
  dialog.id='connectors';
  dialog.setAttribute('aria-label','Connectors');
  const content=node('div','Loading connector status…');
  dialog.append(node('h3','Connectors'),button('Close',()=>dialog.close(),'btn ghost'),content);
  dialog.onclose=()=>dialog.remove();
  $('sora-app').append(dialog);
  dialog.showModal();
  try {
    const {capabilities,provider_state}:Catalog=await api('capabilities',undefined,
      AbortSignal.any([sessionSignal,AbortSignal.timeout(8000)]));
    content.replaceChildren(node('p','Provider · '+providerExplanation(provider_state)),
      node('p','Availability does not grant permission. Last results apply to this tab.'));
    const sources=capabilities.filter(row=>Object.hasOwn(publicSources,row.id));
    if (sources.length) content.append(sourceSetup(sources));
    for (const row of capabilities) {
      const panel=detailsCard((publicSources[row.id] ?? row.name)+' · '+row.state);
      panel.dataset.connector=row.id;
      if (row.state==='available' && Object.hasOwn(publicSources,row.id)) {
        const form=lookupForm(row.id,dialog);
        if (form) panel.append(form);
      }
      if (row.id==='inspection') {
        panel.append(node('p','For a single file or offline report, select a workspace and open Artifact review.'),
          button('Open Workspaces',()=>{dialog.close();window.soraShow('manual');},'btn ghost'));
        if (row.state==='available') panel.append(button('Use a granted operation',()=>{
          dialog.close();void showSecuritySkills();
        },'btn ghost'));
      }
      panel.append(node('p',row.configuration+'. '+row.purpose),
        node('p',row.permission+'. '+row.limits+(row.timeout_seconds?' · '+row.timeout_seconds+' s':'')),
        node('p',row.verification+' '+row.action));
      if (recent.has(row.id)) panel.append(node('p','Last operation · '+recent.get(row.id)));
      const view=({knowledge:'knowledge',pdf:'knowledge',mcp:'manual'} as Record<string,string>)[row.id];
      if (view) panel.append(button(view==='manual'?'Open Workspaces':'Open Knowledge Base',()=>{
        dialog.close();window.soraShow(view);
      },'btn ghost'));
      content.append(panel);
    }
  } catch {content.textContent='Connector status unavailable. Close and reopen to retry.';}
}

function syncChat() {
  const text = input.value.trim();
  const localRequest = localMemory && (memoryCandidate(text) !== null || recallQuery(text) !== null || projectReviewQuery(text) || toolIntent(text));
  $<HTMLButtonElement>('send').disabled = busy || switching || voice.capturing || !text || (!provider && !localRequest);
  document.querySelectorAll<HTMLButtonElement>('[data-new-chat]').forEach(control=>{control.disabled = busy;});
  for (const id of ['rename-chat','delete-chat']) {
    const action = $<HTMLButtonElement>(id);
    action.disabled = busy;
    action.hidden = !current;
  }
  $<HTMLButtonElement>('stop').hidden = !messageId && !toolRequest;
  input.readOnly = sending;
  $<HTMLButtonElement>('mSave').disabled = busy || switching || !provider;
  voice.sync();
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

function renderProvider(selection?:string) {
  const select = $<HTMLSelectElement>('provider-select');
  const choices = provider?.available ?? [];
  select.replaceChildren(...choices.map(item=>new Option(item.provider+' · '+item.model,item.provider)));
  select.value = selection && choices.some(item=>item.provider === selection) ? selection : (provider?.provider ?? '');
  select.disabled = switching || !choices.length;
  $('modelName').textContent = provider?.model || 'Provider unavailable';
  if (provider?.state && provider.state !== 'LIVE') $('modelName').append(' · '+provider.state);
  const budget = provider?.paid_budget;
  const allowance = budget ? ` · Paid attempts left: ${budget.daily_remaining} today / ${budget.monthly_remaining} this month`
    : provider?.paid ? ' · Paid request budget not available' : '';
  const calculator = provider?.openai_calculator_tool ? ' · OpenAI calculator protocol enabled for /verify-calc; live status unverified' : '';
  const hint = provider ? ' · '+providerExplanation(provider.state)+allowance+calculator : '';
  $('model-control').title = 'Models: '+$('modelName').textContent+hint;
  $('model-control').setAttribute('aria-label','Models, '+$('modelName').textContent+hint);
  syncChat();
}

async function loadProvider() {
  const previous = provider;
  const observed = await api('provider');
  if (!switching && provider === previous) {
    const selection = $<HTMLSelectElement>('provider-select').value;
    provider = observed;
    renderProvider(selection === previous?.provider ? undefined : selection);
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
    const link = index % 2 ? safeLink(part,part) : undefined;
    return link ?? document.createTextNode(part);
  }));
}

function safeLink(text:string, destination:string) {
  try {
    const url = new URL(destination);
    if ((url.protocol === 'https:' || url.protocol === 'http:') && !url.username && !url.password) {
      const link = node('a',text);
      link.href = url.href;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      return link;
    }
  } catch { /* Keep an invalid or incomplete destination literal. */ }
}

function markdownInline(target:HTMLElement, text:string) {
  // Build DOM nodes from a small Markdown subset. HTML and image syntax stay literal.
  const tokens = /(?:`([^`\n]{1,500})`|!?\[([^\]\n]{1,300})\]\(([^()\s]{1,2048})\)|\*\*([^*\n]{1,500})\*\*|\*([^*\n]{1,500})\*|\[((?:[A-Z]{1,2})\d{1,4})\]|https?:\/\/[^\s<>"`\])]+)/gi;
  let offset = 0;
  for (const token of text.matchAll(tokens)) {
    const [raw,code,label,destination,strong,emphasis,citation] = token;
    target.append(text.slice(offset,token.index));
    if (code) target.append(node('code',code));
    else if (label) target.append((raw.startsWith('!') ? undefined : safeLink(label,destination)) ?? raw);
    else if (strong) target.append(node('strong',strong));
    else if (emphasis) target.append(node('em',emphasis));
    else if (citation) target.append(node('span',raw,'citation-token'));
    else {
      const url = raw.replace(/[.,;!?]+$/,'');
      target.append(safeLink(url,url) ?? url,raw.slice(url.length));
    }
    offset = token.index + raw.length;
  }
  target.append(text.slice(offset));
}

function tableCells(line:string) {
  return line.trim().replace(/^\||\|$/g,'').split(/(?<!\\)\|/).map(cell=>cell.replaceAll('\\|','|').trim());
}

function renderMarkdown(target:HTMLElement, text:string) {
  const lines = text.replaceAll('\r\n','\n').split('\n');
  const output = document.createDocumentFragment();
  const fenceStart = /^ {0,3}(`{3,}|~{3,})(?:[\w.+-]{1,40})?\s*$/;
  const heading = /^ {0,3}(#{1,6})\s+(.+)$/;
  const listItem = /^ {0,3}([-+*]|\d{1,9}\.)\s+(.+)$/;
  const quote = /^ {0,3}>\s?/;
  const divider = /^ {0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,})$/;
  function tableAt(index:number) {
    if (!lines[index]?.includes('|') || !lines[index + 1]?.includes('|')) return false;
    const columns = tableCells(lines[index + 1]);
    return columns.length > 1 && columns.every(cell=>/^:?-{3,}:?$/.test(cell))
      && tableCells(lines[index]).length === columns.length;
  }
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) { index++; continue; }
    const fence = line.match(fenceStart);
    const title = line.match(heading);
    const item = line.match(listItem);
    if (fence) {
      index++;
      const closing = new RegExp('^ {0,3}'+fence[1][0]+'{'+fence[1].length+',}\\s*$');
      const first = index;
      while (index < lines.length && !closing.test(lines[index])) index++;
      const pre = node('pre');
      pre.tabIndex = 0;
      pre.setAttribute('role','region');
      pre.setAttribute('aria-label','Code block');
      pre.append(node('code',lines.slice(first,index).join('\n')));
      output.append(pre);
      index++;
    } else if (title) {
      const level = Math.min(6,title[1].length + 1);
      const section = node('h'+level as 'h2'|'h3'|'h4'|'h5'|'h6');
      markdownInline(section,title[2]);
      output.append(section);
      index++;
    } else if (divider.test(line)) {
      output.append(node('hr'));
      index++;
    } else if (tableAt(index)) {
      const scroller = node('div','','message-table');
      scroller.tabIndex = 0;
      scroller.setAttribute('role','region');
      scroller.setAttribute('aria-label','Response table');
      const table = node('table');
      const header = table.createTHead().insertRow();
      const columns = tableCells(line);
      for (const cell of columns) {
        const th = node('th');
        th.scope = 'col';
        markdownInline(th,cell);
        header.append(th);
      }
      const body = table.createTBody();
      index += 2;
      while (lines[index]?.includes('|')) {
        const cells = tableCells(lines[index]);
        if (cells.length !== columns.length) break;
        const row = body.insertRow();
        cells.forEach(cell=>markdownInline(row.insertCell(),cell));
        index++;
      }
      scroller.append(table);
      output.append(scroller);
    } else if (item) {
      const ordered = item[1].endsWith('.');
      const list = ordered ? node('ol') : node('ul');
      if (list instanceof HTMLOListElement) list.start = Number.parseInt(item[1],10);
      while (index < lines.length) {
        const entry = lines[index].match(listItem);
        if (!entry || entry[1].endsWith('.') !== ordered || divider.test(lines[index])) break;
        const row = node('li');
        markdownInline(row,entry[2]);
        list.append(row);
        index++;
      }
      output.append(list);
    } else if (quote.test(line)) {
      const first = index;
      while (index < lines.length && quote.test(lines[index])) index++;
      const block = node('blockquote');
      markdownInline(block,lines.slice(first,index).map(value=>value.replace(quote,'')).join('\n'));
      output.append(block);
    } else {
      const first = index++;
      while (index < lines.length && lines[index].trim() && !fenceStart.test(lines[index])
        && !heading.test(lines[index]) && !listItem.test(lines[index])
        && !quote.test(lines[index]) && !divider.test(lines[index]) && !tableAt(index)) index++;
      const paragraph = node('p');
      markdownInline(paragraph,lines.slice(first,index).join('\n'));
      output.append(paragraph);
    }
  }
  target.replaceChildren(output);
}

function bubble(message:Message) {
  const item = node('div','','msg '+(message.role === 'user' ? 'me' : 'ai'));
  if (message.role === 'assistant') {
    const body = node('div','','message-body');
    if (message.state === 'streaming') body.textContent = message.text;
    else renderMarkdown(body,message.text);
    item.append(body);
  } else {
    const body = node('span','','message-text');
    messageBody(body,message.text);
    item.append(body);
  }
  if (localMemory && message.role === 'user' && message.state === 'completed') {
    item.append(button('Review as memory',()=>openMemory(memoryCandidate(message.text) ?? message.text),'btn ghost memory-action'));
  }
  if (message.state !== 'completed' && message.state !== 'streaming') {
    const partial = message.state === 'partial';
    const status = partial ? 'Partial answer. The local result is verified. The budget blocked provider confirmation.'
      : (message.error || message.state).replaceAll('_',' ');
    item.append(node('small',status,
      partial || message.state === 'cancelled' ? 'message-status' : 'message-status chat-error'));
  }
  return item;
}

const publicSources:Record<string,string> = {
  'github-repo':'GitHub repository', github:'GitHub', crossref:'Crossref', npm:'npm Registry', 'open-meteo':'Open-Meteo (CC BY 4.0)', frankfurter:'Frankfurter'
};

function lookupText({source, record, retrieved_at}:LookupResult) {
  let text:string;
  switch (source) {
    case 'github-repo':
      text = record.repository+' · public · '+(record.archived?'archived':'not archived')+
        '\nDefault branch: '+record.default_branch+' · Language: '+(record.language || 'unspecified');
      break;
    case 'github':
      text = 'Untrusted public file · '+record.repository+'/'+record.path+' · '+record.bytes+
        ' bytes\nCommit '+record.commit+'\nGit blob '+record.blob+'\n\n'+
        [outline(String(record.path),String(record.text)),record.text].filter(Boolean).join('\n\n');
      break;
    case 'crossref':
      text = [record.title || 'Title unavailable', record.publication_year, record.venue, 'DOI '+record.doi].filter(Boolean).join(' · ');
      break;
    case 'npm':
      text = record.package+' · latest '+record.latest_version+(record.declared_license ? ' · '+record.declared_license : '')+
        (record.declared_node ? ' · Declared Node.js range '+record.declared_node : '');
      break;
    case 'open-meteo':
      text = `${record.temperature_c} °C · ${record.relative_humidity_percent}% humidity · wind ${record.wind_speed_kmh} km/h\nModel time ${record.model_time}`;
      break;
    default:
      text = `${record.amount} ${record.base} = ${record.converted} ${record.quote}\nReference rate ${record.rate} on ${record.rate_date}`;
  }
  return text+'\nRetrieved '+retrieved_at;
}

const lookupErrors:Record<string,string> = {
  github_access_denied:'GitHub denied the public read. Check repository access and API limits.',
  public_approval_expired:'This approval has expired or was already used. Send the request again to review a new lookup.',
  public_source_cooldown:'This source is cooling down. Wait before submitting a new lookup.',
  public_source_rate_limited:'The source is limiting requests. Try again later.',
  public_source_unavailable:'Lookup unavailable. No response could be verified.',
  public_source_timeout:'The lookup did not respond in time. No result verified.',
  public_record_not_found:'The source has no matching record. Check the submitted values.',
  public_source_rejected_lookup:'The source rejected these values. Check the identifier, coordinates, or currency pair.',
  public_response_limit:'The source response exceeded the lookup size limit.',
  invalid_public_response:'The source returned an unsupported response.',
  public_source_http_error:'The source returned an HTTP error. Try again later.',
};

async function executeLookup(turn:LocalTurn) {
  if (busy || !turn.preview) return;
  const {approval_id,source,parameters} = turn.preview;
  const controller = new AbortController();
  const signal = AbortSignal.any([controller.signal,sessionSignal,AbortSignal.timeout(8000)]);
  toolRequest = controller;
  recent.set(source,'Running');
  delete turn.preview;
  turn.answer = 'Looking up the approved values…';
  busy = true;
  setOrb('processing','Looking up');
  renderChat();
  try {
    const result:LookupResult = await api('public-intelligence/execute',{approval_id,approve:true},signal);
    signal.throwIfAborted();
    if (result.source!==source || result.untrusted!==true) throw new Error('Unexpected source');
    if (source==='github-repo') {
      const {repository,archived,default_branch} = result.record;
      if (typeof repository!=='string' || repository.toLowerCase()!==parameters.repository.toLowerCase() ||
          result.source_url!=='https://github.com/'+repository || typeof archived!=='boolean' ||
          typeof default_branch!=='string') throw new Error('Unexpected repository');
    }
    if (source==='github') {
      const {repository,path,commit} = parameters;
      const {record} = result;
      if (record.repository!==repository || record.path!==path || record.commit!==commit ||
          result.source_url!=='https://github.com/'+repository+'/blob/'+commit+'/'+path ||
          typeof record.text!=='string' || new TextEncoder().encode(record.text).length!==record.bytes ||
          typeof record.blob!=='string' || !/^[0-9a-f]{40}$/.test(record.blob))
        throw new Error('Unexpected file');
    }
    if (source==='npm' && (result.record.package!==parameters.package ||
        result.source_url!=='https://www.npmjs.com/package/'+parameters.package ||
        typeof result.record.latest_version!=='string')) throw new Error('Unexpected package');
    if (source==='crossref' && (result.record.doi!==parameters.doi ||
        result.source_url!=='https://doi.org/'+encodeURIComponent(parameters.doi)
          .replaceAll('%2F','/').replaceAll('(','%28').replaceAll(')','%29'))) throw new Error('Unexpected publication');
    turn.answer = lookupText(result);
    if (source==='npm' && turn.nodeVersion)
      turn.answer+='\n'+engineCheck(turn.nodeVersion,result.record.declared_node);
    turn.result = result;
    recent.set(source,'Lookup succeeded');
  } catch (error) {
    const failure = error instanceof ApiError ? lookupErrors[error.message] : undefined;
    recent.set(source,controller.signal.aborted?'Cancelled locally':failure ?? 'Lookup failed');
    turn.answer = controller.signal.aborted?'Stopped waiting. The source may already have received the request.'
      : signal.aborted?'Local wait timed out. No result verified.'
      : error instanceof ApiError
      ? lookupErrors[error.message] ?? 'Lookup unavailable. Send the request again when ready.'
      : 'Lookup interrupted or result not verified. Review a new lookup before retrying.';
  } finally {
    toolRequest = null;
    busy = false;
    setOrb('idle');
    renderChat();
    if (!$('v-chat').hidden) input.focus();
  }
}

async function previewLookup(text:string, form?:{source:string;dialog:HTMLDialogElement}, setLocalOnly?:()=>void) {
  // The runtime is a local comparison input. Only the package enters the approval.
  const check = text.match(/^(?:(?:please|can you|could you) )?check npm (\S+) against node(?:\.js)? v?(\d{1,9}\.\d{1,9}\.\d{1,9})\??$/i);
  if (!check && /^(?:(?:please|can you|could you) )?check npm \S+ against node\b/i.test(text)) {
    chatStatus('Use a full Node.js version, for example Check npm typescript against Node 22.1.0.',true);
    return true;
  }
  const response = await api('public-intelligence/preview',{text:check?'npm package '+check[1]:text},
    AbortSignal.any([sessionSignal,AbortSignal.timeout(8000)]));
  if (form) {
    if (!form.dialog.open || !form.dialog.isConnected) return false;
    if (response.source!==form.source) throw new Error('Check the public identifier.');
    if (response.status==='clarify') throw new Error(response.message);
    if (response.status!=='approval_required') throw new Error('Reopen Connectors to check availability.');
  }
  if (check && (response.source!=='npm' && response.status!=='clarify' ||
      response.status==='approval_required' && response.parameters.package!==check[1]))
    throw new Error('Unverified package preview');
  if (response.status === 'no_match') {
    if (response.local_only === true) setLocalOnly?.();
    return false;
  }
  const turn:LocalTurn = {after:current?.messages.at(-1)?.id ?? null, question:text, answer:''};
  if (response.status === 'approval_required') {
    const preview:LookupPreview = response;
    const values = Object.entries(preview.parameters)
      .filter(([key])=>preview.source !== 'frankfurter' || key !== 'amount')
      .map(([key,value])=>key+' = '+value).join(' · ');
    turn.preview = preview;
    if (check) turn.nodeVersion=check[2];
    turn.answer = 'Send to '+publicSources[preview.source]+' ('+preview.host+')?\n'+values;
    if (check) turn.answer += '\nCompare Node.js '+check[2]+' locally.';
    if (preview.source === 'frankfurter') turn.answer += '\nConvert '+preview.parameters.amount+' locally.';
  } else if (response.status === 'clarify') turn.answer = response.message;
  else if (response.source==='github-repo') turn.answer = 'GitHub repository metadata is disabled. Add github-repo to SORA_PUBLIC_API_SOURCES.';
  else if (response.source==='github') turn.answer = 'GitHub file lookup is disabled. Add github to SORA_PUBLIC_API_SOURCES or import an approved file in Knowledge Base.';
  else turn.answer = publicSources[response.source]+' is disabled. Add '+response.source+' to SORA_PUBLIC_API_SOURCES.';
  localTurns.push(turn);
  if (!form) input.value = '';
  return true;
}

function renderChat() {
  stream.querySelectorAll('.msg,.older-messages').forEach(item=>item.remove());
  const messages = current?.messages ?? [];
  const active = !!(messages.length || messageId || localTurns.length);
  $('welcome').hidden = active;
  $('v-chat').dataset.empty = String(!active);
  if (messages.length >= 100) {
    stream.append(button('Older messages',()=>void olderMessages(),'btn ghost older-messages'));
  }
  const addLocalTurn = (turn:LocalTurn) => {
    const question = node('div','','msg me');
    const answer = node('div','','msg ai');
    if (turn.recall) {
      messageBody(question,turn.question);
      messageBody(answer,turn.answer);
    } else {
      question.textContent = turn.question;
      answer.textContent = turn.answer;
    }
    if (turn.result) {
      const link = safeLink('Source · '+publicSources[turn.result.source],turn.result.source_url);
      if (link) answer.append(node('br'),link);
    }
    if (turn.preview) {
      const approve = button('Approve lookup',()=>void executeLookup(turn),'btn');
      approve.dataset.lookupApprove = '';
      const dismiss = button('Cancel lookup',()=>{
        delete turn.preview;
        turn.answer = 'Lookup cancelled.';
        renderChat();
        input.focus();
      },'btn ghost');
      approve.disabled = dismiss.disabled = busy;
      answer.append(node('br'),approve,dismiss);
    }
    stream.append(question,answer);
  };
  const messageIds = new Set(messages.map(message=>message.id));
  localTurns.filter(turn=>turn.after === null || !messageIds.has(turn.after)).forEach(addLocalTurn);
  for (const message of messages) {
    if (message.id !== messageId) stream.append(bubble(message));
    localTurns.filter(turn=>turn.after === message.id).forEach(addLocalTurn);
  }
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
    if (busy || current?.id !== id || current.messages[0]?.seq !== before) return;
    current.messages = [...older.messages,...current.messages];
    renderChat();
    if (older.messages.length < 100) stream.querySelector('.older-messages')?.remove();
    stream.scrollTop = 0;
  } catch(error) {
    notice(describe(error));
  }
}

async function watch(id:string) {
  const chat = current;
  if (!chat) return;
  let answer = chat.messages.find(message=>message.id===id);
  if (!answer) {
    answer = {id,seq:0,role:'assistant',text:'',time:'',state:'streaming',error:null,provider:''};
    chat.messages.push(answer);
  }
  messageId = id;
  setOrb('thinking','Thinking…');
  renderChat();
  const response = node('div','','msg ai');
  const body = node('div','Thinking…','message-body');
  response.append(body);
  stream.append(response);
  try {
    await follow(id,(text,state,error)=>{
      Object.assign(answer,{text,state,error});
      if (text && state === 'streaming') setOrb('responding','Responding…');
      if (state === 'streaming') body.textContent = text || 'Thinking…';
      else renderMarkdown(body,text);
      stream.scrollTop = stream.scrollHeight;
    });
  } catch(error) {
    if (answer.state === 'streaming') {
      answer.state = 'interrupted';
      answer.error = error instanceof Error ? error.message : 'connection_lost';
    }
    throw error;
  } finally {
    messageId = '';
    if (answer.state === 'partial') setOrb('idle','Partial answer');
    else if (!['completed','cancelled'].includes(answer.state)) {
      setOrb('error',(answer.error || 'Response interrupted').replaceAll('_',' '));
    }
    else setOrb('idle');
    syncChat();
  }
}

async function openChat(id?:string) {
  if (busy) return;
  voice.cancel();
  busy = true;
  syncChat();
  chatStatus();
  setOrb('processing','Opening chat…');
  let resumed = false;
  try {
    const selected:Conversation|null = id ? await api('conversations/'+id) : null;
    if (current?.id !== id) {
      if (input.value) drafts.set(current?.id ?? '', {text:input.value, pending:request});
      const draft = drafts.get(id ?? '');
      drafts.delete(id ?? '');
      input.value = draft?.text ?? '';
      request = draft?.pending ?? null;
    }
    if (!id || current?.id !== id) localTurns = [];
    current = selected;
    window.soraShow('chat');
    renderChat();
    const running = current?.messages.find(message=>message.state==='streaming');
    if (running) {
      resumed = true;
      await watch(running.id);
    } else setOrb('idle');
  } catch(error) {
    if (!resumed) chatStatus(describe(error),true);
  } finally {
    try {
      if (resumed && current?.id) current = await api('conversations/'+current.id);
    } catch(error) {
      if (!$('chat-status').textContent) chatStatus(describe(error),true);
    }
    busy = false;
    renderChat();
    input.focus();
  }
}

function slashCommand(text:string) {
  // Match Python whitespace plus U+FEFF (already in JavaScript's \s).
  return text.match(/^[\s\u001c-\u001f\u0085]*(\/[^\s\u001c-\u001f\u0085]*)/)?.[1];
}

function chatText(text:string) {
  const command = slashCommand(text);
  if (command === '/kb' || command === '/skill' || command === '/research' || ['/calc','/verify-calc','/verify-calc-roundtrip'].includes(command?.toLowerCase() ?? '')) return text;
  if (document.querySelector('[data-mode=research][aria-pressed=true]')) {
    return '/research '+text;
  }
  if (document.querySelector('[data-mode=reasoning][aria-pressed=true]') && !command) {
    return 'Reason through this request and explain your conclusion briefly:\n\n'+text;
  }
  return text;
}

async function send() {
  if (busy || switching || voice.capturing || !input.value.trim()) return;
  const raw = input.value.trim();
  const candidate = localMemory ? memoryCandidate(raw) : null;
  const recall = localMemory && candidate === null ? recallQuery(raw) : null;
  const projectReview = projectReviewQuery(raw);
  const local = candidate !== null || recall !== null || projectReview;
  const tool = !local ? toolIntent(raw) : null;
  if (tool && !localMemory) {
    chatStatus('Open the local interface to use connector commands.',true);
    return;
  }
  const text = local || tool ? input.value : chatText(input.value);
  if (messageTooLong(text)) {
    chatStatus('Shorten your message to 4,000 characters including any mode prefix. Your draft is unchanged.',true);
    input.focus();
    return;
  }
  if (tool) return runLocalTool(raw,tool);
  if (local) {
    await localMemoryRequest(raw,candidate,recall,projectReview);
    return;
  }
  if (!provider) return;
  const selected = provider.provider;
  const model = provider.model;
  const paid = Boolean(provider.paid);
  const endpoint = provider.endpoint;
  const roundtrip = slashCommand(text)?.toLowerCase() === '/verify-calc-roundtrip';
  const cloud = ['Gemini', 'GroqCloud', 'OpenAI', 'Anthropic'].includes(selected);
  voice.cancel();
  busy = true;
  sending = true;
  chatStatus();
  setOrb('thinking','Submitting…');
  syncChat();
  let watching = false;
  let submittingChat = false;
  let localLookup = false;
  let localOnly = false;
  try {
    // Classify standalone input before the Reasoning prefix changes its grammar.
    // Explicit slash commands and Research mode still use the model path.
    if ((!slashCommand(text) || slashCommand(text)?.toLowerCase() === '/calc') &&
        await previewLookup(raw, undefined, () => { localOnly = text.trim() === raw; })) {
      localLookup = true;
      setOrb('idle');
      return;
    }
    if (!localOnly && cloud && !confirm('Approve sending this request and applicable conversation context to '+selected+(paid ? ' ('+model+(endpoint ? ', '+endpoint+' API' : '')+(roundtrip ? ', up to two billed requests including the local arithmetic result)' : ', billed request)') : '')+'? Deep Research may also search Wikipedia if enabled on the server.')) {
      setOrb('idle');
      return;
    }
    submittingChat = true;
    if (!current) current = {...await api('conversations',{}),messages:[]};
    if (!request || request.chat !== current.id || request.text !== text) {
      request = {chat:current.id,text,id:requestId()};
    }
    const result = await api('conversations/'+current.id+'/messages',{
      text,request_id:request.id,...(localOnly ? {local_only:true} :
        {approved_provider:selected,...(cloud?{approved_context:true}:{}),...(paid?{approved_model:model,...(endpoint?{approved_endpoint:endpoint}:{}),...(roundtrip?{approved_tool_roundtrip:true}:{})}:{})})
    });
    request = null;
    input.value = '';
    sending = false;
    // Stream immediately. The next snapshot will load the authoritative conversation.
    current.messages.push({id:'pending-user',seq:0,role:'user',text,state:'completed',time:'',error:null,provider:''});
    watching = true;
    await watch(result.id);
  } catch(error) {
    if (!watching) chatStatus(describe(error),true);
  } finally {
    try {
      if (submittingChat) {
        if (current?.id) current = await api('conversations/'+current.id);
        await Promise.all([loadHistory(),loadProvider()]);
      }
    } catch(error) {
      if (!$('chat-status').textContent) chatStatus(describe(error),true);
    }
    busy = false;
    sending = false;
    renderChat();
    if (!$('v-chat').hidden) {
      const approval = localLookup && !input.value && localTurns.at(-1)?.preview
        ? stream.querySelector<HTMLButtonElement>('.msg.ai:last-child [data-lookup-approve]') : null;
      (approval ?? input).focus();
    }
  }
}

input.addEventListener('input',()=>{
  if ($('chat-status').classList.contains('chat-error')) {
    chatStatus();
    setOrb('idle');
  }
  syncChat();
});
input.addEventListener('keydown',event=>{
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!event.repeat) void send();
  }
});
$('send').onclick = ()=>void send();
$('stop').onclick = async ()=>{
  if (toolRequest) {toolRequest.abort(); return;}
  if (!messageId) return;
  try { await api('messages/'+messageId+'/cancel',{}); }
  catch(error) { notice(describe(error)); }
};
document.querySelectorAll<HTMLElement>('[data-new-chat]').forEach(control=>{
  control.onclick = ()=>void openChat();
});
$('q').oninput = renderHistory;
$('history-close').onclick = ()=>toggleHistory(false,undefined,true);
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
  voice.cancel();
  const id = current.id;
  busy = true;
  syncChat();
  try {
    await api('conversations/'+id+'/delete',{});
    if (current?.id === id) {
      current = null;
      localTurns = [];
      request = null;
      input.value = drafts.get('')?.text ?? '';
      drafts.delete('');
      chatStatus();
      setOrb('idle');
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
    show('chat');void refreshHome();
    // Set initial focus before a composer interaction can take precedence.
    $('workspace-title').focus({preventScroll:true});
  };
  window.lockSora=()=>{
    app.inert=true;voice.cancel();app.setAttribute('aria-hidden','true');
    document.body.classList.add('sora-locked');toggleHistory(false);panel(false);
  };
  window.soraShow=(view)=>{panel(false);show(view);};
  function openMode(mode:string, draft?:string) {
    document.querySelectorAll<HTMLButtonElement>('.chip[data-mode]').forEach(control=>{
      control.setAttribute('aria-pressed',String(control.dataset.mode === mode));
    });
    window.soraShow('chat');
    if (draft && !input.value && !sending) {
      input.value = draft;
      syncChat();
    }
    input.focus();
  }
  document.addEventListener('click',e=>{
    const target=e.target.closest('button');
    if(target?.id==='orb-trigger'){panel(pop.hidden,true);return;}
    if(target?.id==='orb-close'){panel(false,true);return;}
    if(target?.dataset.chatMode){openMode(target.dataset.chatMode,target.dataset.draft);return;}
    if(target?.dataset.open){window.soraShow(target.dataset.open);if(target.dataset.open==='chat')document.getElementById('input').focus();return;}
    if(!pop.hidden&&!pop.contains(e.target))panel(false);
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!pop.hidden)panel(false,true);});
  document.getElementById('log-out').addEventListener('click',()=>signOut());
  $('chat-help').addEventListener('click',()=>void showSecuritySkills());
  document.getElementById('attach').addEventListener('click',()=>window.soraShow('knowledge'));
  show('chat');
})();



(() => {
  "use strict";
  function init() {
    const root = document.querySelector('.top')!;
    const rail = $('workspace-nav');
    const railControl = $('rail-toggle');
    const smallScreen = matchMedia('(max-width: 700px)');

    function setRail(open:boolean) {
      rail.hidden = !open;
      railControl.setAttribute('aria-expanded',String(open));
      shell.dataset.railOpen = String(open);
    }

    setRail(!smallScreen.matches);
    smallScreen.addEventListener('change',()=>{
      if (smallScreen.matches && rail.contains(document.activeElement)) railControl.focus();
      setRail(!smallScreen.matches);
    });
    railControl.addEventListener('click',()=>{
      setRail(rail.hidden);
      if (!rail.hidden && smallScreen.matches) rail.querySelector('button')?.focus();
    });
    rail.addEventListener('click',event=>{
      const target = (event.target as Element).closest<HTMLElement>('button');
      if (smallScreen.matches && (target?.dataset.view || target?.hasAttribute('data-new-chat'))) {
        railControl.focus();
        setRail(false);
      }
    });
    document.querySelectorAll<HTMLElement>('[data-chat-history]').forEach(control=>{
      control.addEventListener('click',()=>{
        if (!history.hidden) {
          toggleHistory(false,control,true);
          return;
        }
        if ($('v-chat').hidden) window.soraShow('chat');
        if (smallScreen.matches) setRail(false);
        toggleHistory(true,control);
      });
    });
    const disclosures = ['conversation-actions','voice-options'].map(id=>$<HTMLDetailsElement>(id));
    document.addEventListener('click',event=>{
      const target = event.target as Node;
      disclosures.forEach(details=>{if (!details.contains(target)) details.open = false;});
    });
    document.addEventListener('keydown',event=>{
      if (event.key !== 'Escape' || event.defaultPrevented || shell.inert) return;
      const disclosure = disclosures.find(details=>details.open && details.contains(document.activeElement));
      if (disclosure) {
        disclosure.open = false;
        disclosure.querySelector('summary')?.focus();
      } else if (!history.hidden) toggleHistory(false,undefined,true);
      else if (smallScreen.matches && !rail.hidden && !opener) {
        setRail(false);
        railControl.focus();
      }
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
      root.querySelectorAll(".sora-top-links [data-sora-route], #model-control").forEach(b=>{
        if(b.dataset.soraRoute===view)b.setAttribute("aria-current","page");
        else b.removeAttribute("aria-current");
      });
      close();
    };
    window.soraMenuSync(shell.dataset.screen!);
    root.addEventListener("click", e=>{
      const button=e.target.closest("button");
      if(!button)return;
      if(button.id==="connector-status"){close(true);void connectors();}
      else if(button.hasAttribute("data-sora-open"))open(button);
      else if(button.hasAttribute("data-sora-route")){
        const page=button.dataset.soraRoute;
        window.soraShow(page);
        if (button.closest('.sora-menu-flyout')) $('workspace-title').focus();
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



type Project = {id:string,kind:'pentest'|'bug_bounty',name:string};
type RecordEntry = {id:string,seq:number,kind:string,parent:string|null,created:string,data:Record<string,unknown>};
type AuditEntry = Omit<RecordEntry,'data'>;
type Field = {name:string,label:string,type?:'textarea'|'select'|'checkbox'|'file'|'search'|'suggest',options?:[string,string][],max?:number,required?:boolean,accept?:string};

function makeForm(title:string, fields:Field[], label:string, complete:(data:FormData,form:HTMLFormElement)=>Promise<void|string>) {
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
      const outcome = await complete(new FormData(form),form);
      status.textContent = typeof outcome==='string' ? outcome : 'Done.';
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

function detailsCard(title:string, ephemeral=false) {
  const panel = node('details','','card');
  panel.append(node('summary',title));
  if (ephemeral) panel.dataset.ephemeral = '';
  return panel;
}

type OwnerMemory = {id:string; category:string; project:string; topic:string; content:string;
  share:number; source:string; updated:string; expires:string|null; version:number};

const memoryDialog = node('dialog','','card memory-dialog');
memoryDialog.setAttribute('aria-labelledby','memory-heading');
memoryDialog.addEventListener('close',()=>memoryDialog.replaceChildren());
$('sora-app').append(memoryDialog);
const memoryButton = $<HTMLButtonElement>('owner-memory');
memoryButton.hidden = !localMemory;
memoryButton.onclick = ()=>openMemory();

function openMemory(candidate='', composerDraft?:string, proposal?:Pick<OwnerMemory,'category'|'project'|'topic'|'content'>, reason='') {
  if (!localMemory || $('sora-app').inert || memoryDialog.open) return;
  const heading = node('h2','Memory');
  heading.id = 'memory-heading';
  const intro = node('p','Save only reviewed, non-sensitive facts. Sharing is optional and still requires provider approval.');
  const notice = node('span',reason ? reason+' ' : '');
  intro.prepend(notice);
  const browser = node('div');
  const editor = node('div');
  const automation = node('div');
  const categories:[string,string][] = [
    ['personal','Personal'],['project','Project'],['preference','Preference'],
    ['goal','Goal'],['decision','Decision'],['task','Task']
  ];
  const selectors = [...candidate.matchAll(/(?<!\w)@project:([a-z0-9_-]+)/gi)];
  const scopes = [...new Set(selectors.map(match=>match[1].toLowerCase()))];
  const scope = scopes.length === 1 ? scopes[0] : '';
  const draft = scope ? candidate.replace(/(?<!\w)@project:[a-z0-9_-]+/gi,' ').trim() : candidate;
  let revision = 0;

  function edit(record?:OwnerMemory, fromCandidate=false) {
    const expiry = record?.expires;
    const fields:Field[] = [
      selection('category','Type',categories),
      {...field('project','Project slug (blank for personal)',64),required:false},
      field('topic','Topic slug',64),
      long('content','Reviewed memory',1000),
      {...field('expires','New expiry (optional, ISO timestamp with timezone)',40),required:false},
      ...(expiry ? [check('clear_expiry','Clear the existing expiry')] : []),
      check('share','Allow relevant excerpts to reach an approved model'),
      check('approve','I reviewed this memory and approve saving it',true)
    ];
    const form = makeForm(record ? 'Update memory' : 'Review a new memory',fields,'Save memory',async (data)=>{
      const content = String(data.get('content')).replace(/\s+/g,' ').trim();
      if (!content || content.length > 1000) throw new Error('Enter up to 1,000 characters of reviewed facts.');
      const project = record?.project ?? String(data.get('project')).trim().toLowerCase();
      const expires = String(data.get('expires')).trim();
      if (expires && data.has('clear_expiry')) throw new Error('Choose a new expiry or clear it.');
      await api('memory/save',{
        category:record?.category ?? data.get('category'), project, topic:record?.topic ?? String(data.get('topic')).trim().toLowerCase(),
        content, share:data.has('share'),approve:data.has('approve'),
        ...(record ? {id:record.id,version:record.version} : {}),
        ...(expires ? {expires} : data.has('clear_expiry') ? {expires:null} : {})
      });
      if (!form.isConnected || !memoryDialog.open) return;
      if (fromCandidate && composerDraft !== undefined && input.value === composerDraft) {
        input.value = '';
        syncChat();
      }
      editor.replaceChildren();
      notice.remove();
      if (composerDraft !== undefined) {
        memoryReceipt('Memory saved.');
        renderChat();
      }
      const saved = node('p','Memory saved.');
      saved.setAttribute('role','status');
      editor.append(saved);
      void load(project,0);
    });
    function control(name:string) {
      return form.elements.namedItem(name) as HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
    }
    control('category').value = record?.category ?? (fromCandidate ? proposal?.category : undefined) ?? (scope && fromCandidate ? 'project' : 'personal');
    control('project').value = record?.project ?? (fromCandidate ? proposal?.project : undefined) ?? (fromCandidate ? scope : '');
    control('topic').value = record?.topic ?? (fromCandidate ? proposal?.topic : undefined) ?? '';
    control('content').value = record?.content ?? (fromCandidate ? proposal?.content : undefined) ?? (fromCandidate ? draft : '');
    if (record) {
      for (const name of ['category','project','topic']) control(name).disabled = true;
      if (expiry) form.prepend(node('p','Current expiry: '+expiry));
    }
    editor.replaceChildren(form);
  }

  const list = node('div');
  const browse = makeForm('Review saved memories',[
    {...field('project','Project slug (blank for personal)',64),required:false}
  ],'Load memories',async data=>{await load(String(data.get('project')).trim().toLowerCase(),0);});
  async function load(project:string, offset:number) {
    const currentRevision = ++revision;
    list.replaceChildren();
    try {
      const result: {records:OwnerMemory[];more:boolean} = await api('memory/list',{project,offset});
      if (currentRevision !== revision || !list.isConnected || !memoryDialog.open) return;
      (browse.elements.namedItem('project') as HTMLInputElement).value = project;
      for (const record of result.records) {
        const entry = detailsCard(record.topic);
        entry.append(node('p',record.content,'record-content'),
          node('p',[record.category,record.source,'Revision '+record.version,record.share ? 'Shared with approved models' : 'Private',
            record.expires ? (Date.parse(record.expires) <= Date.now() ? 'Expired ' : 'Expires ')+record.expires : 'No expiry', 'Updated '+record.updated].join(' · ')),
          button('Edit memory',()=>edit(record),'btn ghost'),
          button('Delete memory',()=>void remove(record),'btn ghost'));
        list.append(entry);
      }
      if (!result.records.length) list.append(node('p','No memories in this scope.','empty'));
      if (offset) list.append(button('Previous',()=>void load(project,offset-20)));
      if (result.more) list.append(button('Next',()=>void load(project,offset+20)));
    } catch(error) {
      if (currentRevision === revision && list.isConnected) list.append(node('p',describe(error),'empty'));
    }
  }

  async function remove(record:OwnerMemory) {
    if (!confirm('Delete this saved memory?')) return;
    try {
      await api('memory/delete',{id:record.id,project:record.project,version:record.version,approve:true});
      editor.replaceChildren();
      await load(record.project,0);
    } catch(error) {
      editor.replaceChildren(node('p',describe(error),'empty'));
    }
  }

  async function settings() {
    try {
      const state = await api('memory/settings',{});
      if (!automation.isConnected) return;
      const toggle = button(state.enabled ? 'Turn off automatic memory' : 'Enable automatic private memory',async ()=>{
        if (!state.enabled && !confirm('Allow SORA to save clear non-sensitive owner statements locally for 90 days? Automatic records stay private until you explicitly share them.')) return;
        toggle.disabled = true;
        try {
          await api('memory/settings',{enabled:!state.enabled,approve:true});
          await settings();
        } catch(error) {
          automation.append(node('p',describe(error),'empty'));
          toggle.disabled = false;
        }
      },'btn ghost');
      automation.replaceChildren(toggle);
    } catch(error) {
      if (automation.isConnected) automation.replaceChildren(node('p',describe(error),'empty'));
    }
  }

  browser.append(browse,list);
  memoryDialog.replaceChildren(heading,intro,button('Close',()=>memoryDialog.close(),'btn ghost'),
    button('New memory',()=>edit(),'btn ghost'),automation,editor,browser);
  memoryDialog.showModal();
  void settings();
  if (candidate || composerDraft !== undefined) {
    edit(undefined,true);
    if (proposal) void load(proposal.project,0);
  }
}

function providerRecommendation() {
  const panel = detailsCard('Provider recommendation');
  const output = node('div');
  const form = makeForm('Preview a standalone request',[long('recommend_text','Request text',4000)],
    'Check model fit',async (data,form)=>{
      const text = String(data.get('recommend_text')).trim();
      output.replaceChildren();
      const result = await api('provider/recommend',{text});
      if (!panel.open || $('v-models').hidden || String(new FormData(form).get('recommend_text')).trim() !== text) return;
      const decision = result.recommended ? result.recommended.provider+' · '+result.recommended.model
        : result.decision === 'local' ? 'Local processing' : 'No eligible model profile';
      const summary = card(decision,[label(result.complexity),
        'Required capabilities: '+(result.required_capabilities.map(label).join(', ') || 'none'),
        'Up to '+result.estimated_calls_upper_bound+' model calls',
        'Input byte floor: '+result.estimated_context_bytes_per_call,
        'Active at preview: '+result.active.provider+' · '+result.active.model].join('\n'));
      for (const candidate of result.candidates) summary.append(node('p',[
        candidate.provider, candidate.model, label(candidate.availability), ...candidate.excluded_by.map(label)
      ].filter(Boolean).join(' · ')));
      output.append(summary);
    });
  form.oninput = ()=>output.replaceChildren();
  panel.append(node('p','Checks local profiles and budgets. Use Switch model to change the active selection.'),form,output);
  return panel;
}

$('model-recommendation').append(providerRecommendation());

type PlanningRecord = {topic:string; content:string; source:string; version:number; updated:string;
  expires:string|null; excerpt_truncated:boolean; planning?:{state:string; priority:string; due:string|null; overdue:boolean}};

function privateProjectReview() {
  const panel = detailsCard('Private project review',true);
  const output = node('div');
  const form = makeForm('Review recorded work',[
    field('project_scope','Exact personal project slug or workspace ID',64),
    selection('productivity_view','Review type',[
      ['project progress','Progress'],['next action','Next action'],['project decisions','Decisions']
    ])
  ],'Review locally',async (data,form)=>{
    output.replaceChildren();
    const scope = String(data.get('project_scope')).trim().toLowerCase();
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(scope)) throw new Error('Enter one exact project slug or workspace ID.');
    const snapshot = JSON.stringify([...data]);
    const result = await api('productivity/review',{query:data.get('productivity_view')+' @project:'+scope});
    if (!form.isConnected || !panel.open || $('v-manual').hidden || snapshot !== JSON.stringify([...new FormData(form)])) return;
    const summary = card('Project '+result.project,'Recorded as of '+result.as_of);
    const record = (row:PlanningRecord)=>card(row.topic,[row.content+(row.excerpt_truncated ? ' …' : ''),
      [row.source,'Revision '+row.version,row.updated].join(' · '),
      ...(row.expires ? ['Expires '+row.expires] : []),
      ...(row.planning ? [[label(row.planning.state), label(row.planning.priority)+' priority',
        row.planning.due ? 'Due '+row.planning.due : '', row.planning.overdue ? 'Overdue' : ''].filter(Boolean).join(' · ')] : [])
    ].join('\n'));
    if (result.task_counts) summary.append(node('p',Object.entries(result.task_counts)
      .map(([state,count])=>label(state)+': '+count).join(' · ') || 'No recorded tasks.'));
    if (result.next_action) {
      summary.append(node('p','Suggested next action · '+label(result.next_action.action)));
      if (result.next_action.task) summary.append(record(result.next_action.task));
    }
    for (const [title,rows] of [['Projects',result.projects],['Goals',result.goals],['Decisions',result.decisions],['Recent tasks',result.recent_tasks]]) {
      if (!rows) continue;
      summary.append(node('h4',title),...rows.map(record));
      if (!rows.length) summary.append(node('p','No current records.','empty'));
    }
    if (result.assessment_tasks) {
      summary.append(node('h4','Scoped assessment tasks'));
      for (const task of result.assessment_tasks.records) summary.append(node('p',assessmentTaskText(task)));
      if (!result.assessment_tasks.records.length) summary.append(node('p','No current authorized tasks.','empty'));
      if (result.assessment_tasks.truncated) summary.append(node('p','The task window is bounded.'));
    }
    output.append(summary);
  });
  form.oninput = ()=>output.replaceChildren();
  panel.ontoggle = ()=>{if (!panel.open) { form.reset(); output.replaceChildren(); }};
  panel.append(node('p','Read goals, decisions and task progress from owner Memory. Use Memory in chat to edit personal and named project records. Use the local CLI for private security workspace records.'),form,output);
  return panel;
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
  document.querySelectorAll<HTMLDetailsElement>('#workspace-body details[data-mcp]').forEach(panel=>panel.open=false);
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
  host.replaceChildren(picker,create,privateProjectReview(),details);
  if (moreProjects) picker.append(button('More workspaces',()=>void addProjectPage('manual'),'btn ghost'));
  void workspaceDetails();
}

function showPages<T extends {seq:number}>(host:HTMLElement, route:string, draw:(row:T)=>HTMLElement|null, empty:string,
                                       onPage?:(rows:T[],more:boolean)=>void) {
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
      onPage?.(records,records.length === 50);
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
    } else if (record.kind === 'evidence' && key === 'reported' && value && typeof value === 'object') {
      for (const [field, judgement] of Object.entries(value)) {
        element.append(node('p','Source-reported '+field+' · '+String(judgement)+' (not independently verified)','record-content'));
      }
    } else if (record.kind === 'artifact_import' && key === 'source_versions' && Array.isArray(value)) {
      for (const [index,digest] of value.entries()) {
        element.append(node('p','Observed source version '+(index+1)+' · SHA-256 '+String(digest),'record-content'));
      }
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
      t,selection('format','Artifact format',reportFormats),
      {name:'artifact',label:'Report file (up to 480 KiB)',type:'file',accept:'.xml,.json,.csv,.har,.sarif'}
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
      artifactReviewPanel(project),mcpPanel(project),
      ...(targets.length ? [assessmentTools(project,targets),importArtifact,artifactResult] : []),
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
    host.append(findingTasks(path,id),lessonPanel(endpoint,report));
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
        appendReferences(references,result);
      } catch(error) { references.replaceChildren(node('p',describe(error))); }
    },'btn ghost'),references);
  } catch(error) {
    if (version === analysisVersion) host.replaceChildren(node('p',describe(error),'empty'));
  }
}

type SourceBinding = {project:string;edition:string;path:string;revision:string};
type KnowledgeDocument = {id:string,name:string,share:number,lifecycle?:string,version?:string,source_binding?:SourceBinding|null};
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

function workspacePanelOpen(panel:HTMLDetailsElement) {
  return panel.isConnected && panel.open && !$('v-manual').hidden;
}

const reportFormats:[string,string][] = [['burp','Burp Suite XML'],['nmap','Nmap XML'],
  ['zap','OWASP ZAP JSON or XML'],['har','Sanitized HAR'],['sarif','SARIF 2.1.0'],['evidence','Structured evidence JSON'],['evidence-csv','Structured evidence CSV']];

function artifactReviewPanel(project:string) {
  const panel = detailsCard('Artifact review',true);
  const output = node('div');
  const path = projectPath(project)+'/artifacts/review';
  let revision = 0;
  const clear = ()=>{++revision; output.replaceChildren();};
  const form = makeForm('Preview one artifact',[
    selection('artifact_kind','Artifact type',[['document','Document or source file'],['image','PNG screenshot'],...reportFormats]),
    {name:'review_file',label:'Choose artifact',type:'file',
      accept:'.txt,.md,.json,.csv,.html,.htm,.docx,.pdf,.py,.js,.ts,.go,.rs,.java,.c,.h,.cpp,.sql,.yaml,.yml,.toml,.log,.xml,.har,.sarif,.png'},
    check('approve','I approve a local preview of this file',true)
  ],'Preview locally',async (data,form)=>{
    if (!data.has('approve')) return;
    form.querySelector<HTMLInputElement>('[name=approve]')!.checked = false;
    clear();
    const at = revision;
    const current = ()=>at === revision && workspacePanelOpen(panel) && selectedProject === project;
    if (!current()) return;
    const file = data.get('review_file');
    const kind = String(data.get('artifact_kind'));
    const max = reportFormats.some(([format])=>format === kind) ? 480*1024 : 512000;
    if (!(file instanceof File) || !file.size || file.size > max) throw new Error('Choose a file up to '+max+' bytes.');
    const content = await encodeFile(file);
    if (!current()) return;
    const payload = {kind,name:file.name,content,approve:data.has('approve')};
    const result = await api(path,payload);
    if (!current()) return;
    if (result.status !== 'local_metadata') {
      const preview = card('Local extraction',[label(result.status),'Source SHA-256 '+result.source_sha256,
        ...(result.truncated ? ['Output limited by the preview bounds.'] : [])].join('\n'));
      if (result.document_class) preview.append(node('p','Document class · '+label(result.document_class)));
      if (typeof result.data_records==='number') preview.append(node('p',
        result.columns+' columns · '+result.data_records+' data records · display only; no formulas run.'));
      if (typeof result.distinct==='number') preview.append(node('p',
        result.distinct+' distinct observations across '+result.observations+
        ' normalized records. Supplied observations only, not independently verified. '+
        'সরবরাহ করা নথির পর্যবেক্ষণ; স্বাধীনভাবে যাচাই করা হয়নি।'));
      for (const row of result.extracted) {
        const index = row.kind==='source_excerpt' ? outline(file.name,row.text) : '';
        if (index) preview.append(node('pre',index,'record-content'));
        const source = row.rows ? ' · Records '+row.rows.join(', ') : '';
        preview.append(card((row.title || label(row.kind))+source,row.text));
      }
      // A report can suggest a local reference, never trigger a request.
      for (const [marker,guide] of [['QueueFull','QueueFull and stream stalls'],
                                   ['TimeoutExpired','TimeoutExpired investigation']]) {
        if (!result.extracted.some((row:{text:string})=>new RegExp('\\b'+marker+'\\b').test(row.text))) continue;
        const notes = node('div');
        const load = button('Compare '+marker+' with local guidance',async ()=>{
          if (!current() || load.disabled) return;
          load.disabled=true;
          notes.textContent='Checking current indexed references…';
          try {
            const report = await api('kb/brief',{guide},AbortSignal.any([sessionSignal,AbortSignal.timeout(8000)]));
            if (current()) notes.replaceChildren(card('Suggested checks · cause unverified',briefText(report)));
          } catch {
            if (current()) notes.textContent='Local references unavailable. The original preview is unchanged.';
          } finally { load.disabled=false; }
        },'btn ghost');
        preview.append(load,notes);
      }
      output.append(preview);
      return;
    }
    const image = result.extracted;
    const preview = card('Local PNG preview',image.width+' × '+image.height+' pixels · Sanitized SHA-256 '+image.sha256);
    const picture = node('img','','artifact-preview');
    picture.alt = 'Selected screenshot pixels';
    picture.width = Math.min(image.width,480);
    picture.src = 'data:image/png;base64,'+content;
    preview.append(picture);
    output.append(preview);
    const selected:ProviderStatus = await api('provider');
    if (!current()) return;
    if (!selected.vision_available) {
      preview.append(node('p','External image review is unavailable for the active model.','empty'));
      return;
    }
    const review = node('div');
    const approval = makeForm('Request visual review',[
      check('approve','Send this sanitized PNG to '+selected.provider+' · '+selected.model,true)
    ],'Send approved image',async (consent,action)=>{
      if (!consent.has('approve') || !current()) return;
      action.reset();
      review.replaceChildren();
      const response = await api(path,{...payload,transmit:{workspace:project,sha256:image.sha256,
        provider:selected.provider,model:selected.model}});
      if (!current()) return;
      review.replaceChildren(card('Unverified visual observations',response.visual_observations),
        card('Unverified interpretation',response.interpretation));
    });
    approval.dataset.imageApproval = '';
    preview.append(node('p','Destination '+selected.provider+' · '+selected.model+
      '. Remove sensitive pixels before approving. Observations and interpretation are unverified.'),approval,review);
  });
  form.oninput = event=>{
    if (!(event.target as HTMLElement).matches('[name=approve]')) {
      form.querySelector<HTMLInputElement>('[name=approve]')!.checked = false;
      clear();
    }
  };
  panel.ontoggle = ()=>{if (!panel.open) { form.reset(); clear(); }};
  panel.append(node('p','Review excerpts or PNG metadata without adding evidence or indexing a document.'),form,output);
  return panel;
}

type McpServer = {server:string; endpoint:string; ipv4:string; snapshot:string; resources:string[]};

function mcpPanel(project:string) {
  const panel = detailsCard('Read-only MCP resources',true);
  const catalog = node('div');
  panel.dataset.mcp = '';
  const path = projectPath(project)+'/mcp';
  let active:{controller:AbortController;form:HTMLFormElement}|null = null;
  const cancelPending = ()=>active?.controller.abort('reset');
  let revision = 0;
  const load = async ()=>{
    if (!workspacePanelOpen(panel) || selectedProject !== project) return;
    cancelPending();
    const at = ++revision;
    const current = ()=>at === revision && workspacePanelOpen(panel) && selectedProject === project;
    catalog.replaceChildren(node('p','Loading approved destinations…','empty'));
    try {
      const {servers}:{servers:McpServer[]} = await api(path,undefined,
        AbortSignal.any([sessionSignal,AbortSignal.timeout(7000)]));
      if (!current()) return;
      catalog.replaceChildren();
      if (!servers.length) catalog.append(node('p','No approved MCP servers are available for this workspace. Check Tools → Connectors for operator setup.','empty'));
      for (const server of servers) {
        const item = detailsCard(server.server);
        const discovery = node('div');
        const resource = node('div');
        const approval = {server:server.server,snapshot:server.snapshot};
        const resets:(()=>void)[] = [];
        const operation = (reading:boolean, output:HTMLElement) => {
          const form = makeForm(reading?'Read one approved resource':'Discover approved resources',[
            ...(reading?[selection('uri','Exact resource URI',server.resources.map(uri=>[uri,uri]))]:[]),
            check('approve',reading?'Contact this destination to read the selected URI':'Contact this destination for discovery',true)
          ],reading?'Read resource':'Discover',async data=>{
            clear(true);
            if (!current() || !item.open || !data.has('approve')) return 'No request sent.';
            if (active) return 'Another MCP request is running. Review and approve again when it finishes.';
            const uri = String(data.get('uri'));
            if (reading && !server.resources.includes(uri)) return 'Select an approved URI.';
            const controller = new AbortController();
            active = {controller,form};
            const signal = AbortSignal.any([controller.signal,sessionSignal,AbortSignal.timeout(7000)]);
            cancel.hidden = false;
            recent.set('mcp','Running');
            try {
              const raw = await api(path+(reading?'/read':'/discover'),
                reading?{...approval,uri,approve:true}:{...approval,approve:true},signal);
              signal.throwIfAborted();
              if (!current() || !item.open || (reading && new FormData(form).get('uri')!==uri)) {
                recent.set('mcp','Result discarded');
                return '';
              }
              if (reading) {
                const result = verifiedMcpRead(raw,uri);
                const preview = card('Untrusted resource text',result.uri+' · '+result.mime_type);
                const index = result.mime_type==='text/markdown' ? outline('resource.md',result.text) : '';
                if (index) preview.append(node('pre',index,'record-content'));
                preview.append(node('pre',result.text || 'Empty resource.','record-content'));
                output.append(preview);
                recent.set('mcp','Verified resource read');
                return 'Read verified for the selected URI.';
              }
              const result = verifiedMcpList(raw,server.resources);
              if (!result.capabilities.resources) {
                recent.set('mcp','Resources unsupported');
                return 'This server does not advertise resources. No read was sent.';
              }
              output.append(card('Advertised approved resources',[
                ...(result.resources.length ? result.resources : ['No approved resources were listed.']),
                ...(result.has_more ? ['Only the first page was checked.'] : [])
              ].join('\n')));
              recent.set('mcp','Discovery succeeded');
              return 'Discovery verified. Each read needs separate approval.';
            } catch (error) {
              const cancelled = controller.signal.aborted;
              const code = error instanceof ApiError ? error.message : '';
              const timedOut = signal.aborted || code==='mcp_timeout';
              recent.set('mcp',cancelled?'Cancelled locally':timedOut?'Timed out':'Failed');
              if (cancelled) return controller.signal.reason==='reset'?'':'Cancelled locally. A request may have reached the server.';
              if (timedOut) return 'MCP timed out. No result verified. No automatic retry.';
              if (code==='mcp_approval_mismatch') return 'Approval no longer matches. Refresh and review the destination.';
              if (code==='mcp_resources_unavailable') return 'This server does not advertise resources.';
              if (code==='mcp_response_rejected') return 'MCP request failed. Check the TLS pin and stateless 2025-11-25 resource support.';
              return 'MCP result could not be verified. Review the configuration before retrying.';
            } finally {
              cancel.hidden = true;
              active = null;
            }
          });
          const cancel = button(reading?'Cancel read':'Cancel discovery',()=>{if (active?.form===form) active.controller.abort();},'btn ghost');
          cancel.hidden = true;
          form.append(cancel);
          const clear = (starting=false)=>{
            if (active?.form===form) active.controller.abort('reset');
            form.querySelector<HTMLInputElement>('[name=approve]')!.checked = false;
            if (!starting) form.querySelector('[role=status]')!.textContent = '';
            output.replaceChildren();
          };
          form.onchange = event=>{if (event.target instanceof HTMLSelectElement) clear();};
          resets.push(clear);
          return form;
        };
        item.append(card('Configured destination',[server.endpoint,'Pinned IPv4 '+server.ipv4,'Snapshot '+server.snapshot].join('\n')),
          operation(false,discovery),discovery);
        if (server.resources.length) item.append(operation(true,resource),resource);
        item.ontoggle = ()=>{if (!item.open) resets.forEach(reset=>reset());};
        catalog.append(item);
      }
    } catch(error) {
      if (current()) catalog.replaceChildren(node('p',describe(error),'empty'));
    }
  };
  panel.ontoggle = ()=>{
    if (panel.open) void load();
    else { cancelPending(); ++revision; catalog.replaceChildren(); }
  };
  panel.append(node('p','Stateless HTTPS · MCP 2025-11-25 · 5 seconds. Discovery and reads require separate approvals. Resource text stays outside chat and evidence.'),
    button('Refresh approved servers',()=>void load(),'btn ghost'),catalog);
  return panel;
}

function sourceBindingPanel(doc:KnowledgeDocument) {
  const prior = doc.source_binding;
  const panel = node('details');
  panel.append(node('summary',prior ? 'Review source association' : 'Set optional source association'));
  panel.append(node('p','Use the same project ID and edition for related files. The relative path is an index label, not a filesystem location. Sharing stays unchanged.'));
  const form = makeForm('Source identity',[
    {name:'project',label:'Project ID (e.g. billing-tools)',max:64},
    {name:'edition',label:'Edition (e.g. v2)',max:64},
    {name:'path',label:'Exact relative path (e.g. src/round.py)',max:240},
    check('approve','Approve this source association',true)
  ],'Save association',async data=>{
    const binding = {project:String(data.get('project') ?? '').trim(),
      edition:String(data.get('edition') ?? '').trim(),path:String(data.get('path') ?? '').trim()};
    await api('kb/'+doc.id+'/source-binding',{approve:true,binding,expected:prior?.revision ?? null});
    await refreshKnowledge();
  });
  if (prior) {
    for (const field of ['project','edition','path'] as const) {
      form.querySelector<HTMLInputElement>('[name='+field+']')!.value = prior[field];
    }
    panel.append(node('p',[prior.project,prior.edition,prior.path].join(' · ')));
  }
  panel.append(form);
  if (prior) panel.append(button('Remove association',async ()=>{
    if (!confirm('Remove the source association for '+doc.name+'? The document and its sharing setting will stay unchanged.')) return;
    try {
      await api('kb/'+doc.id+'/source-binding',{approve:true,binding:null,expected:prior.revision});
      await refreshKnowledge();
    } catch(error) { notice(describe(error)); }
  },'btn ghost'));
  return panel;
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
      {name:'file',label:'Documents or Python, JavaScript and TypeScript source',type:'file',accept:'.txt,.md,.json,.html,.htm,.docx,.pdf,.py,.js,.ts'},
      check('approve','Approve indexing on this device',true),
      check('share','Allow quoted excerpts in model context')
    ],'Upload',async data=>{
      const file = data.get('file');
      if (!(file instanceof File) || !file.size || file.size > 512000) throw new Error('Choose a file up to 512 KB.');
      await connectorCall(/\.pdf$/i.test(file.name)?'pdf':'knowledge','kb/upload',{name:file.name,content:await encodeFile(file),approve:true,share:data.has('share')});
      notice('Document uploaded.');
      await refreshKnowledge();
    });
    const list = node('section');
    list.append(node('h3','Approved documents'));
    for (const doc of docs) {
      const row = card(doc.name,[
        ...(doc.lifecycle ? ['Indexed pack · '+label(doc.lifecycle),doc.version || ''] : []),
        doc.lifecycle && doc.lifecycle !== 'current' ? 'Excluded from retrieval' : doc.share ? 'Shared with SORA' : 'Local search only'
      ].filter(Boolean).join('\n'));
      if (doc.source_binding !== undefined) row.append(sourceBindingPanel(doc));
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
    host.replaceChildren(search,matches,localBrief(),upload,knowledgePacks(),list);
  } catch(error) {
    if (version === knowledgeVersion) host.replaceChildren(node('p',describe(error),'empty'));
  }
}

type Skill = {
  name:string; description:string; triggers:string[]; version:string; grounded:boolean; lesson_eligible:boolean;
  tools:{name:string}[];
};
type SkillCatalog = {skills:Skill[]; inspection_enabled:boolean};

function label(value:string) {
  return value.replaceAll('_',' ').replaceAll('-',' ');
}

function draftChat(text:string) {
  if (busy || switching) { notice('Wait for the current chat turn.'); return; }
  if (input.value.trim() && !confirm('Replace the current message draft?')) return;
  document.querySelectorAll<HTMLButtonElement>('.chip[data-mode][aria-pressed=true]').forEach(mode=>mode.click());
  input.value = text;
  window.soraShow('chat');
  syncChat();
  input.focus();
}

async function showSecuritySkills() {
  if ($('security-skills')) return;
  const dialog = node('dialog','','card');
  dialog.id = 'security-skills';
  const heading = node('h3','Cybersecurity skills');
  heading.id = 'security-skills-title';
  dialog.setAttribute('aria-labelledby',heading.id);
  const content = node('div');
  const catalog = node('div');
  const close = button('Close',()=>dialog.close(),'btn ghost');
  dialog.append(heading,close,node('p','Use /kb for shared documents, or select a skill to draft a focused question.'),catalog,content);
  dialog.onclose = ()=>dialog.remove();
  document.body.append(dialog);
  dialog.showModal();

  const draft = (text:string)=>{
    dialog.close();
    draftChat(text);
  };
  if (current?.messages.some(message=>message.role === 'assistant' && message.state === 'completed')) {
    const style = detailsCard('Revise an earlier answer');
    style.append(node('p','These drafts apply to the latest eligible answer when you send them.'),
      button('Shorter',()=>draft('Make it shorter.'),'btn ghost'),
      button('বাংলায়',()=>draft('বাংলায় বলো।'),'btn ghost'),
      button('En español',()=>draft('En español, por favor.'),'btn ghost'));
    dialog.insertBefore(style,catalog);
  }
  const showInspection = ()=>{
    content.replaceChildren(node('h3','Approved local inspections'),
      node('p','Review and grant the exact operation in the local skill CLI before using it here.'));
    const conversation = current?.id;
    if (!conversation) {
      content.append(node('p','Open a saved chat or create a conversation to obtain its ID.'));
      content.append(button('Create conversation for approval',async ()=>{
        if (busy || switching) return;
        busy = true;
        syncChat();
        try {
          current = {...await api('conversations',{}),messages:[]};
          request = null;
          renderChat();
          if (dialog.open) showInspection();
          await loadHistory();
        } catch(error) {
          if (dialog.open) content.append(node('p',describe(error),'empty'));
        } finally {
          busy = false;
          syncChat();
        }
      },'btn ghost'));
      return;
    }
    const id = node('input');
    id.readOnly = true;
    id.value = conversation;
    id.setAttribute('aria-label','Conversation ID for local approval');
    const wrapper = node('label','Conversation ID','field');
    wrapper.append(id);
    content.append(wrapper,makeForm('Use a granted operation',[
      field('operation','Approved operation ID',36),
      {...field('question','Optional grounded review question',1000),required:false}
    ],'Draft inspection command',async data=>{
      const operation = String(data.get('operation')).trim();
      if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(operation)) {
        throw new Error('Enter the exact operation UUID printed by the local grant command.');
      }
      if (current?.id !== conversation) throw new Error('Reopen the skill picker for the current conversation.');
      const question = String(data.get('question')).trim();
      draft('/skill '+operation+(question ? ' review '+question : ''));
    }));
  };
  try {
    const {skills,inspection_enabled}:SkillCatalog = await api('skills');
    if (!dialog.open) return;
    catalog.append(makeForm('Choose a skill',[
      selection('skill','Skill',skills.map(skill=>[skill.name,label(skill.name)]))
    ],'Draft skill question',async data=>{
      const skill = skills.find(item=>item.name === data.get('skill'));
      if (!skill?.grounded) throw new Error('Use this skill through a local approval.');
      draft(skill.triggers[0]+': ');
    }));
    const select = catalog.querySelector('select')!;
    select.value = skills.find(skill=>skill.grounded)?.name ?? skills[0].name;
    const description = node('p');
    const update = ()=>{
      const skill = skills.find(item=>item.name === select.value)!;
      description.textContent = skill.description+' · v'+skill.version+
        (skill.tools.length ? ' · Exact local approval for '+skill.tools.map(tool=>tool.name).join(', ')+'.' : '');
      catalog.querySelector<HTMLButtonElement>('button')!.disabled = !skill.grounded;
    };
    select.onchange = update;
    catalog.append(description);
    update();
    if (inspection_enabled) showInspection();
    else content.append(node('p','Conversation inspection is disabled on this server. Local CLI approvals remain available.'));
  } catch(error) {
    if (dialog.open) catalog.append(node('p',describe(error),'empty'));
  }
}

type Pack = {id:string; publisher:string; source_version:string; url:string; revision:string;
  reviewed_on:string; review_by:string; freshness:string; rights:string; sha256:string; preview?:string};

function localBrief() {
  const panel = node('details','','card');
  const result = node('div');
  panel.append(node('summary','Compare local evidence'));
  const form = makeForm('Source comparison',[
    long('questions','Two to four topics, one per line',1200)
  ],'Compare sources',async data=>{
    result.replaceChildren();
    const topics = String(data.get('questions')).split('\n').map(s=>s.trim()).filter(Boolean);
    if (topics.length<2 || topics.length>4 || topics.some(s=>s.length>300))
      throw new Error('Enter two to four topics of up to 300 characters each.');
    return render(await api('kb/brief',{topics}));
  });
  const render = (report:{sections:{topic:string;citations:string[];check?:string;missing?:string}[];
    evidence:(KnowledgeExcerpt & {url?:string})[]})=>{
    for (const section of report.sections)
      result.append(card(section.topic,section.missing ? 'Needs a current indexed pack · '+section.missing :
        [section.citations.join(' · ') || 'No matching local evidence.',section.check].filter(Boolean).join('\n')));
    if (report.evidence.length>1 && !report.sections.some(section=>section.check))
      result.append(node('p',comparisonNotice));
    for (const row of report.evidence)
      result.append(card([row.citation,row.name,row.heading,row.version,'chunk '+row.chunk_id].filter(Boolean).join(' · '),
        [row.body,row.url].filter(Boolean).join('\n')));
    return 'Local excerpts only. Check applicability and versions before using them.';
  };
  const guided = node('div');
  panel.ontoggle = async ()=>{
    if (!panel.open || guided.childElementCount) return;
    try {
      const guides:string[] = await api('kb/guides');
      guided.replaceChildren(makeForm('Guided checks',[
        selection('guide','Choose a task',guides.map(name=>[name,name]))
      ],'Prepare checks',async data=>{
        result.replaceChildren();
        render(await api('kb/brief',{guide:data.get('guide')}));
        return 'Suggested checks only. No actions executed.';
      }));
    } catch(error) { guided.textContent = describe(error); }
  };
  panel.append(form,guided,result);
  return panel;
}

function packSync(packs:Pack[]) {
  const panel = node('details','','card');
  const preview = node('div');
  panel.append(node('summary','Update selected packs'));
  const choose = makeForm('Local indexing',[
    long('packs','Pack IDs separated by commas',4000)
  ],'Review changes',async data=>{
    preview.replaceChildren();
    const ids = Array.from(new Set(String(data.get('packs')).split(',').map(s=>s.trim())));
    if (ids.some(id=>!packs.some(pack=>pack.id===id))) throw new Error('Choose valid pack IDs from the catalog.');
    const {plan,snapshot} = await api('kb/sync',{ids});
    for (const item of plan)
      preview.append(card(item.id+' · '+item.state+' · '+item.action,
        [item.version,item.url,'SHA-256 '+item.sha256].join('\n')));
    if (!plan.some(item=>item.action==='index-local')) return 'No eligible changes.';
    preview.append(makeForm('Apply this selection',[
      check('approve','Index new and superseded packs locally. Updated copies become private.',true)
    ],'Index selection',async selected=>{
      const outcome = await api('kb/sync',{ids,snapshot,approve:selected.has('approve')});
      const count = outcome.results.filter(item=>item.status==='indexed-local').length;
      const errors = outcome.results.filter(item=>item.status.startsWith('failed-'));
      await refreshKnowledge();
      const message = count+' indexed locally. '+(ids.length-count-errors.length)+' unchanged or skipped.';
      const host = $('knowledge-body');
      if (host.isConnected) host.prepend(card('Indexing results',message+errors.map(item=>
        '\n'+item.id+' · '+item.status+' · Review and retry.').join('')));
    }));
    return 'Review the source versions and changes below.';
  });
  choose.oninput = ()=>preview.replaceChildren();
  panel.append(choose,preview);
  return panel;
}

function knowledgePacks() {
  const panel = node('details','','card');
  panel.append(node('summary','Technical and security knowledge packs'));
  const body = node('div');
  panel.append(body);
  panel.ontoggle = async ()=>{
    if (!panel.open || body.childElementCount) return;
    const status = node('p','Loading knowledge packs…','empty');
    body.append(status);
    try {
      const packs:Pack[] = await api('kb/packs');
      if (!panel.isConnected) return;
      const preview = node('div');
      const browse = makeForm('Bundled references',[
        selection('pack','Knowledge pack',packs.map(pack=>[pack.id,pack.id+' · '+pack.publisher+' · '+pack.freshness]))
      ],'Preview pack',async (data,form)=>{
        preview.replaceChildren();
        const id = String(data.get('pack'));
        const listed = packs.find(pack=>pack.id === id);
        if (!listed) throw new Error('Choose a published pack.');
        const pack:Pack = listed.freshness === 'reviewed' ? await api('kb/packs/'+encodeURIComponent(id)) : listed;
        if (!panel.isConnected || new FormData(form).get('pack') !== id) return;
        const details = card(label(pack.id),[
          pack.publisher+' · '+pack.source_version, pack.url, 'Notes '+pack.revision+' · '+pack.rights,
          'Reviewed '+pack.reviewed_on+' · Review by '+pack.review_by, 'SHA-256 '+pack.sha256
        ].join('\n'));
        if (pack.preview) details.append(node('p',pack.preview,'record-content'));
        preview.append(details);
        if (pack.freshness !== 'reviewed') {
          preview.append(node('p','Indexing requires a currently reviewed bundle.','empty'));
          return;
        }
        preview.append(makeForm('Index reviewed pack',[
          check('approve','I approve indexing this reviewed pack',true),
          check('share','Allow quoted excerpts in model context'),
          check('replace','Replace the existing indexed copy, if present')
        ],'Index pack',async data=>{
          await api('kb/packs/'+encodeURIComponent(pack.id),{
            approve:data.has('approve'),share:data.has('share'),replace:data.has('replace'),sha256:pack.sha256
          });
          notice('Knowledge pack indexed.');
          if (panel.isConnected) await refreshKnowledge();
        }));
      });
      browse.onchange = ()=>preview.replaceChildren();
      body.replaceChildren(browse,preview,packSync(packs));
    } catch(error) {
      status.textContent = describe(error);
      body.append(button('Retry',()=>{body.replaceChildren();panel.open=false;requestAnimationFrame(()=>panel.open=true);},'btn ghost'));
    }
  };
  return panel;
}

function assessmentTools(project:string,targets:RecordEntry[]) {
  const path = projectPath(project);
  const panel = node('details','','card');
  panel.append(node('summary','Assessment guidance and reports'));
  const target = selection('target','Registered target',targets.map(row=>[row.id,String(row.data.host)]));
  const guidance = node('div');
  const review = makeForm('Assessment guidance',[
    target,{...field('query','Optional review focus',1000),required:false},
    check('include_background','Include local project Memory, shared knowledge and cached advisories'),
    check('include_lessons','Include matching private lessons for this target')
  ],'Load assessment guidance',async (data,form)=>{
    guidance.replaceChildren();
    const query = String(data.get('query')).trim();
    const background = data.has('include_background');
    const lessons = !!query && data.has('include_lessons');
    if (!query && (background || lessons)) throw new Error('Enter a review focus to retrieve background or lessons.');
    const endpoint = path+'/targets/'+data.get('target');
    const selectionAtRequest = JSON.stringify([...data]);
    const result = await api(endpoint+'/assessment',{
      ...(query ? {query} : {}),include_background:background,include_lessons:lessons
    });
    if (!form.isConnected || selectionAtRequest !== JSON.stringify([...new FormData(form)])) return;
    const coverage = result.coverage;
    const method = result.methodology;
    const summary = card('Recorded assessment coverage',[
      method.guidance, coverage.findings_in_window+' recorded findings · '+label(coverage.status),
      'Authorization '+result.authorization,
      result.plan.current ? 'Current recorded plan '+result.plan.id : 'No plan for the current authorization.',
      ...Object.entries(coverage.owner_decisions_in_window).map(([decision,count])=>label(decision)+': '+count)
    ].join('\n'));
    if (method.needs_focus) summary.append(node('p','Choose one security review focus to retrieve supporting context.'));
    else if (method.specialization) summary.append(node('p','Review focus: '+label(method.specialization)));
    for (const finding of result.findings) {
      summary.append(node('p',finding.distinct_evidence_in_window+' distinct evidence records · '+
        (finding.owner_decision ? label(finding.owner_decision) : 'Unreviewed')+
        (finding.gaps.length ? ' · '+finding.gaps.map(label).join(', ') : '')));
      if (finding.handoff) {
        const task = finding.handoff.task;
        const context = task ? 'Local task: '+label(task.state)+
          (task.next_capability && !task.checkpoint_changed ? ' · Next: '+label(task.next_capability) : '')+'. ' : '';
        summary.append(node('p',context+finding.handoff.advice));
        if (task?.checkpoint_changed) summary.append(node('p','Evidence changed since this task checkpoint. Review the current finding.'));
      }
      summary.append(button('Open finding '+finding.finding,()=>void showFinding(project,finding.finding),'btn ghost'));
      for (const id of finding.integrity_failures) summary.append(node('p','Integrity check failed: '+id));
    }
    for (const item of result.recommendations) {
      summary.append(node('p','Review priority '+item.priority+' · '+item.advice+(item.finding ? ' · '+item.finding : '')));
    }
    guidance.append(summary);
    if (result.background) {
      const references = card('Background references');
      appendReferences(references,result.background);
      guidance.append(references);
    }
    if (result.lessons) {
      const privateNotes = card('Private assessment lessons');
      for (const lesson of result.lessons.items) privateNotes.append(card(lesson.title,
        lesson.guidance+'\n'+label(lesson.skill)+' · Version '+lesson.version+' · Expires '+lesson.expires+
        '\nFinding '+lesson.finding+' · Lesson '+lesson.id+' · Owner decision '+lesson.review));
      const draft = result.lessons.proposal;
      if (draft) privateNotes.append(card('Inactive skill proposal · '+draft.title,
        [...draft.steps,'Based on lessons '+draft.lessons.join(' and '),
          'Review applicability and evidence before reuse. No permissions granted.'].join('\n')));
      if (!result.lessons.items.length) privateNotes.append(node('p','No current matching lessons.'));
      if (result.lessons.candidate_window_truncated) privateNotes.append(node('p','Only recent lessons were considered.'));
      guidance.append(privateNotes);
    }
  });
  (review.elements.namedItem('include_lessons') as HTMLInputElement).checked = true;
  review.oninput = ()=>guidance.replaceChildren();
  panel.append(review,guidance,reportPanel(project,target));
  return panel;
}

type Reference = {
  source?:string; excerpt?:string; body?:string; content?:string; topic?:string; id?:string; name?:string; citation?:string;
  version?:string; chunk_id?:string|number; document?:string; url?:string; updated?:string;
};

function appendReferences(host:HTMLElement, references:Record<string,Reference[]>) {
  let found = false;
  for (const [category, rows] of Object.entries(references)) {
    for (const row of rows) {
      const source = [row.citation,row.name,row.topic,row.source,row.id,row.version,row.document,
        row.chunk_id !== undefined ? 'chunk '+row.chunk_id : '',row.updated,row.url].filter(Boolean).join(' · ');
      host.append(node('p',label(category)+' · '+source+' · '+(row.excerpt ?? row.body ?? row.content ?? ''),'record-content'));
      found = true;
    }
  }
  if (!found) host.append(node('p','No matching references.'));
}

function downloadReport(name:string, content:string, type:string) {
  const url = URL.createObjectURL(new Blob([content],{type}));
  const link = node('a');
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

type ReportCandidate = {component:string; observed_version:string; candidate_version:string; advisory:string;
  related_evidence:{finding:string; evidence:string}[]};

function reportProvenance(project:string, findings:{title:string; remediation_candidates:ReportCandidate[];
  remediation_candidates_without_export_links:number}[]) {
  const panel = detailsCard('Remediation evidence links');
  for (const finding of findings) {
    const links = finding.remediation_candidates.filter(candidate=>candidate.related_evidence.length);
    const skipped = finding.remediation_candidates_without_export_links;
    if (!links.length && !skipped) continue;
    const row = card(finding.title);
    if (skipped) row.append(node('p',`${skipped} candidates omitted from the export because supporting records were ineligible.`));
    for (const candidate of links) {
      row.append(node('p',`${candidate.component} · ${candidate.observed_version} → ${candidate.candidate_version} · ${candidate.advisory}`));
      for (const link of candidate.related_evidence) row.append(button('Open source finding for evidence '+link.evidence,
        ()=>void showFinding(project,link.finding),'btn ghost'));
    }
    panel.append(row);
  }
  return panel.childElementCount > 1 ? panel : null;
}

function reportPanel(project:string,target:Field) {
  const path = projectPath(project);
  const panel = node('div');
  const output = node('div');
  const preview = makeForm('Assessment report',[
    target,{...field('reference_query','Optional bundled reference query',1000),required:false}
  ],'Generate report draft',async (data,form)=>{
    output.replaceChildren();
    const selected = String(data.get('target'));
    const query = String(data.get('reference_query')).trim();
    const options = query ? {reference_query:query} : {};
    const route = path+'/targets/'+selected+'/report/';
    const draft = await api(route+'draft',options);
    if (!form.isConnected || JSON.stringify([...data]) !== JSON.stringify([...new FormData(form)])) return;
    const preview = card('Report draft','Snapshot '+draft.snapshot);
    preview.append(node('pre',draft.markdown,'record-content'));
    const provenance = reportProvenance(project,draft.report.findings);
    if (provenance) preview.append(provenance);
    const finalize = makeForm('Approve this report snapshot',[
      check('approve','I reviewed this draft and approve a local export',true)
    ],'Finalize report',async (approval,action)=>{
      try {
        const result = await api(route+'finalize',{...options,snapshot:draft.snapshot,approve:approval.has('approve')});
        if (!action.isConnected) return;
        const approved = card('Approved local export','Receipt '+result.approval.id+' · '+result.approval.created);
        const filename = 'sora-assessment-'+selected;
        approved.append(button('Download Markdown',()=>downloadReport(filename+'.md',result.markdown,'text/markdown'),'btn ghost'),
          button('Download JSON',()=>downloadReport(filename+'.json',JSON.stringify(result,null,2)+'\n','application/json'),'btn ghost'));
        output.replaceChildren(approved);
      } catch(error) {
        if (action.isConnected && error instanceof ApiError && [403,409].includes(error.status)) {
          output.replaceChildren(node('p',describe(error)+'. Generate a new draft before approving.','empty'));
          return;
        }
        throw error;
      }
    });
    finalize.dataset.reportApproval = '';
    output.append(preview,finalize);
  });
  preview.oninput = ()=>output.replaceChildren();
  panel.append(preview,output);
  return panel;
}

type LessonRecord = RecordEntry & {data:{
  title:string; guidance:string; skill:string; skill_version:string; version:number; expires:string;
  reason:string; review:string; snapshot:string; authorization:string; restored_from:string|null; withdrawn?:boolean;
}};

function lessonPanel(endpoint:string, report:{status:string; snapshot:string; complete:boolean;
  integrity_failures:string[]; observations:unknown[]}) {
  const panel = node('details','','card');
  panel.append(node('summary','Private assessment lessons'));
  const history = node('div');
  const controls = node('div');
  panel.append(history,controls);
  let versions:LessonRecord[] = [];
  const refresh = ()=>{
    versions = [];
    controls.replaceChildren();
    const page = node('div');
    history.replaceChildren(page);
    showPages<LessonRecord>(page,endpoint+'/lessons',row=>card('Version '+row.data.version+' · '+row.data.title,[
      row.data.withdrawn ? 'Withdrawn from future guidance' : row.data.guidance,'Reason: '+row.data.reason,label(row.data.skill)+' · Skill v'+row.data.skill_version,
      'Approved '+row.created+' · Expires '+row.data.expires,
      'Owner decision '+row.data.review+' · Authorization '+row.data.authorization+' · Snapshot '+row.data.snapshot,
      ...(row.data.restored_from ? ['Restored revision '+row.data.restored_from] : [])
    ].join('\n')),'No private lessons recorded.',(rows,more)=>{
      versions.push(...rows);
      if (!more) void editor(page);
    });
  };
  const editor = async (page:HTMLElement)=>{
    if (report.status !== 'verified' || !report.complete || report.integrity_failures.length || !report.observations.length) {
      controls.replaceChildren(node('p','Approve a current, complete finding review before saving a lesson.','empty'));
      return;
    }
    try {
      const {skills}:SkillCatalog = await api('skills');
      if (!page.isConnected) return;
      const latest = versions.at(-1)?.data;
      const base_version = latest?.version ?? 0;
      const approvalFields = [
        long('reason','Reason for this revision',240),
        field('expires','Expires in UTC (YYYY-MM-DDTHH:MM:SSZ)',20),
        check('approve','I approve retaining this defensive process guidance privately',true)
      ];
      const save = async (data:FormData,form:HTMLFormElement)=>{
        await api(endpoint+'/lessons',{
          ...Object.fromEntries(data),approve:data.has('approve'),snapshot:report.snapshot,base_version,
          ...(data.has('restore_version') ? {restore_version:Number(data.get('restore_version'))} : {})
        });
        if (form.isConnected) refresh();
      };
      const form = makeForm(latest ? 'Correct private lesson' : 'Create private lesson',[
        selection('skill','Skill',skills.filter(skill=>skill.lesson_eligible).map(skill=>[skill.name,label(skill.name)])),
        field('title','Lesson title',120),long('guidance','Reusable defensive guidance',600),...approvalFields
      ],'Save lesson revision',save);
      if (latest) {
        for (const key of ['skill','title','guidance'] as const) {
          const control = form.elements.namedItem(key) as HTMLInputElement;
          control.value = latest[key];
        }
      }
      const draft = node('details','','card');
      draft.append(node('summary','Draft a lesson from reviewed evidence'));
      const candidate = makeForm('Unsaved draft',[
        field('cause','Verified cause',125),field('fix','Correction',125),
        field('check','Evidence and regression check',150),field('scope','Applies only when',100),
        check('passed','I verified this correction passed the recorded check. Consider it for an inactive skill proposal.')
      ],'Prepare for owner review',async data=>{
        const guidance = form.elements.namedItem('guidance') as HTMLTextAreaElement;
        const text = ['Cause — '+data.get('cause'),'Correction — '+data.get('fix'),
          (data.has('passed')?'Passed':'Evidence')+' — '+data.get('check'),'Scope — '+data.get('scope')].join(' · ');
        if (guidance.value && !confirm('Replace the unsaved guidance in the editor?')) return 'Editor unchanged.';
        guidance.value = text;
        (form.elements.namedItem('approve') as HTMLInputElement).checked = false;
        guidance.focus();
        return 'Draft only. Review the evidence, set expiry and approve separately.';
      });
      draft.append(candidate);
      controls.replaceChildren(form,draft);
      if (latest && !latest.withdrawn) controls.append(makeForm('Withdraw from future guidance',[
        long('withdraw_reason','Reason for withdrawal',240),check('approve','Withdraw this revision and retain its history',true)
      ],'Withdraw lesson',async (data,control)=>{
        await api(endpoint+'/lessons',{withdraw:true,approve:data.has('approve'),snapshot:report.snapshot,
          reason:data.get('withdraw_reason'),base_version});
        if (control.isConnected) refresh();
      }));
      if (base_version > 1) controls.append(makeForm('Restore earlier lesson wording',[
        selection('restore_version','Earlier revision',versions.slice(0,-1).filter(row=>!row.data.withdrawn).map(row=>[
          String(row.data.version),row.data.version+' · '+row.data.title
        ])),...approvalFields
      ],'Approve restored wording',save));
    } catch(error) {
      if (page.isConnected) controls.replaceChildren(node('p',describe(error),'empty'));
    }
  };
  panel.ontoggle = ()=>{
    if (panel.open && !history.childElementCount) refresh();
  };
  return panel;
}
