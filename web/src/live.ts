export type Message = {seq:number, id:string, role:string, text:string, time:string, state:string, error:string|null, provider:string};
export type Conversation = {id:string, title:string, created?:string, updated?:string, messages:Message[]};
export type ProviderStatus = {state:string, provider:string, model:string, vision_available?:boolean, paid?:boolean, endpoint?:string, openai_calculator_tool?:boolean,
  paid_budget?:{daily_remaining:number, monthly_remaining:number}|null,
  available?:{provider:string, model:string}[]};

const workspace = new AbortController();
export const sessionSignal = workspace.signal;

// Match Python len(str), including astral characters. Bound work on large pastes.
export function messageTooLong(text:string) {
  const limit = 4000;
  return text.length > 2 * limit || (text.length > limit && [...text].length > limit);
}

// Match memory_capture.memory_request. Only the server may extract or save.
export function memoryCandidate(text:string) {
  const value = text.normalize('NFC').replace(/[\ufeff\u001c-\u001f\u0085]/g,' ').trim();
  if (value.startsWith('/') && !/^\/remember(?=[\s:,]|$)/i.test(value)) return null;
  const compact = value.replace(/\s+/g,' ');
  const veto = /\b(?:(?:not|don['’]t|didn['’]t|shouldn['’]t|never|no need|no permission)\s+(?:(?:want you to|want (?:this|it|that)(?: to be)?|to|to be|consent to)\s+)?(?:(?:ever|automatically|permanently|persistently)\s+){0,2}(?:remember(?:ed|ing)?|sav(?:e[ds]?|ing)|retain(?:ed|ing)?|stor(?:e[ds]?|ing)|persist(?:ed|ing)?|memorize|keep|record|log|(?:add|put|write)\b[^.!?\n]{0,48}\bmemory)|no retention|no (?:persistent|long-term) memory|no memory please|off the record|forget (?:this|that|it)|without saving|without storing|not (?:for|in) memory|keep this between us)\b/i;
  const bengaliVeto = /মনে\s+(?:(?:রেখো|রেখ|রাখো|রাখবেন|রাখুন|রাখিস|রাখ|রাখবে|রাখতে হবে)\s+না|রাখার দরকার নেই)|(?:সংরক্ষণ|সেভ|save|store|remember)\s+(?:(?:করো|করবেন|কর|করুন|করবে)\s+)?না/i;
  if (veto.test(compact) || bengaliVeto.test(compact)) return '';
  const command = value.match(/^(?:\/remember|(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?(?:remember|(?:save|store)\s+(?:(?:this|the following)\s+(?:project (?:details|information|profile)\s+)?)?(?:to|in|into)\s+(?:(?:my|your)\s+)?(?:persistent\s+)?memory|keep\s+in\s+mind)|(?:দয়া করে\s+)?মনে\s+(?:রাখো|রাখুন|রেখো|রাখ))(?=[\s:,]|$)(?:\s+(?:this(?: for future chats)?|that|যে)(?=[\s:,]|$))?[\s:,]*/i);
  if (command) return value.slice(command[0].length).trim();
  const suffix = value.match(/[,। ]+মনে\s+(?:রাখো|রাখুন|রেখো|রাখ)[।.!]*$/);
  return suffix ? value.slice(0,suffix.index).trim() : null;
}

export function recallQuery(text:string) {
  if (/^(?:what are|list) my (?:saved )?preferences[.!?]*$/i.test(text.replace(/\s+/g,' '))) return text;
  if (/^আমার (?:পছন্দগুলো|লক্ষ্যগুলো) (?:কী|দেখাও)[।!?]*$/.test(text)) return text;
  const bengali = text.normalize('NFC').match(/^(.+?) (?:সম্পর্কে|নিয়ে) (?:তোমার )?(?:কী|কি) মনে আছে[?।]*$/);
  if (bengali && !text.trimStart().startsWith('/')) return bengali[1].replace(/^(?:প্রকল্প|প্রজেক্ট) /,'project ');
  const compact = text.replace(/\s+/g,' ');
  if (/^what are (?:the |my )?saved (?:requirements|details|information|profile|specifications) for /i.test(compact)
      || /^(?:please )?(?:retrieve|show me) .+ from (?:persistent )?memory[.!?]*$/i.test(compact)
      || /^(?:please )?tell me the (?:programming language|language|budget|objective)(?: and (?:programming language|language|budget|objective))? (?:of|for) [a-z0-9_ -]{1,80}[.!?]*$/i.test(compact)) return compact;
  const prefix = text.match(/^(?:\/recall(?=\s|$)|what do you remember about\s+)/i);
  return prefix ? text.slice(prefix[0].length).trim() : null;
}

export class ApiError extends Error {
  readonly status:number;
  constructor(status:number, code:string) { super(code); this.status=status; }
}

export function endSession() {
  if (workspace.signal.aborted) return;
  // Conceal the current document before navigation discards its state and controls.
  document.body.hidden = true;
  workspace.abort();
  history.replaceState(null,'','/#signed-out');
  location.reload();
}

export async function api(path:string, body?:object, signal=workspace.signal) {
  const options:RequestInit = body === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json','X-MY-Agent':'1'}, body:JSON.stringify(body)
  };
  const response = await fetch('/api/v1/'+path, {...options, signal});
  if (!response.ok) {
    if (response.status===401 && !path.startsWith('auth/')) endSession();
    const data = await response.json().catch(()=>({}));
    throw new ApiError(response.status, data.error || 'service_error');
  }
  return response.json();
}

export function requestId():string {
  const bytes=crypto.getRandomValues(new Uint8Array(16));
  bytes[6]=(bytes[6]&15)|64;
  bytes[8]=(bytes[8]&63)|128;
  const h=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
  return [h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');
}

// Each subscription replays the persisted prefix. Discard the previous view on reconnect.
export function follow(id:string, update:(text:string,state:string,error:string|null)=>void):Promise<void> {
  return new Promise((resolve,reject)=>{
    const signal=workspace.signal;
    if (signal.aborted) { reject(new Error('session_ended')); return; }
    const events=new EventSource('/api/v1/messages/'+id+'/events');
    const close=()=>{
      events.close();
      signal.removeEventListener('abort', abort);
    };
    const abort=()=>{close();reject(new Error('session_ended'));};
    signal.addEventListener('abort', abort, {once:true});
    let text='', failures=0;
    events.onopen=()=>{text='';};
    events.onerror=async()=>{
      // EventSource does not expose HTTP status. Check the session before retrying.
      try { await api('auth/session'); }
      catch (error) {
        if (error instanceof ApiError && error.status===401) endSession();
      }
      if (++failures>=3 || events.readyState===EventSource.CLOSED) {
        close();reject(new Error('connection_lost'));
      }
    };
    events.onmessage=e=>{
      try {
        const data=JSON.parse(e.data);
        text+=data.delta;update(text,data.state,data.error ?? null);
        if(data.state!=='streaming'){
          close();
          if(data.state==='completed'||data.state==='partial'||data.state==='cancelled')resolve();
          else reject(new Error(data.error||'provider_error'));
        }
      } catch {
        close();reject(new Error('invalid_stream'));
      }
    };
  });
}

// Deliberately narrow owner commands. Never derive grants or destinations from text.
export function toolIntent(raw:string) {
  const text = raw.trim().replace(/\s+/g,' ');
  if (/^(?:who are you|what is your name|who created you)[?.!]*$/i.test(text)) return {id:'identity'};
  const compare = text.match(/^(?:\/local-compare|(?:(?:please|can you|could you) )?compare (?:my |the )?(?:local documents|knowledge base|documents|indexed reports) for)(?:\s+|:\s*|$)(.*)$/i);
  if (compare) return {id:'knowledge',topics:compare[1].split(/\||\s+vs\.?\s+/i).map(value=>value.trim())};
  const guide = text.match(/^(?:\/local-check|(?:please )?check my local guides for)(?:\s+|:\s*|$)(.*)$/i);
  if (guide) return {id:'knowledge',guide:guide[1].trim()};
  const search = text.match(/^(?:\/local-search|(?:(?:can you|could you|please) )?(?:search|find in) (?:my |the )?(?:knowledge base|documents|local documents|indexed reports|indexed code)(?: for)?)(?::|\s|$)\s*(.*)$/i);
  if (search) return {id:'knowledge', query:search[1].trim()};
  if (/^(?:\/tools|what can you do|what (?:tools|connectors|integrations|capabilities) are (?:available|enabled|connected)|(?:show|list) (?:my |available )?(?:tools|connectors|integrations))[?.!]*$/i.test(text)) return {id:'all'};
  if (/^(?:read|fetch|get|open) (?:the )?(?:readme from github|github readme) for \S+ at \S+$/i.test(text)) return null;
  if (/^(?:read|fetch|get|open) (?:the )?(?:github readme|readme from github)\b/i.test(text)) return {id:'github'};
  if (/^can you (?:read|inspect) (?:my |the )?project (?:files|directory)[?.!]*$/i.test(text)) return {id:'inspection'};
  if (/^(?:গিটহাব|github)(?: কানেক্টর)? কি (?:এখন |বর্তমানে )?(?:সক্রিয়|সক্রিয়|সংযুক্ত|কনফিগার করা)(?: আছে)?[?।!]*$/i.test(text))
    return {id:'github'};
  // Strip only an anchored question wrapper. The entire remainder must be a catalog status.
  const status = text.replace(/^(?:can|could|would) you (?:please )?tell me (?:if|whether) (.{1,48}) is /i,'is $1 ')
    .match(/^(?:is |check )?(?:the )?(github repository|github|mcp|pdf|knowledge base|memory|npm|crossref|open-meteo|frankfurter|provider|gemini)(?: connector)? (?:currently )?(?:connected|enabled|available|configured|installed|ready|status)[?.!]*$/i);
  if (!status) return null;
  const key = status[1].toLowerCase();
  return {id:key==='github repository'?'github-repo':key==='knowledge base'?'knowledge':key};
}

export function providerExplanation(state:string) {
  return ({
    DISCONNECTED:'Configured. Connection untested.',
    'LOCAL ONLY':'Local commands still work. Select a configured provider for model replies.',
    CONNECTED:'Last request succeeded. Current reachability is untested.',
    ERROR:'Configuration or request error. Check Models and the last turn.',
    'AUTHENTICATION FAILED':'Check the server’s provider permissions and key configuration.',
    'RATE OR QUOTA LIMITED':'Check the selected provider’s rate limits and usage.',
    'TEMPORARILY UNAVAILABLE':'The provider returned a temporary service error.',
    'REQUEST BUDGET EXHAUSTED':'The local paid request limit has been reached.',
    'REQUEST DECLINED':'The provider declined the last request.',
    'REQUEST REJECTED':'Check the model, supported parameters and context limit.',
    'UNSUPPORTED INPUT':'The selected provider cannot process this input in SORA.',
    'NOT CONFIGURED':'Missing provider configuration.',
    'DEMO / MOCK':'Scripted provider. No live connection.'
  } as Record<string,string>)[state] ?? 'Status unknown.';
}

// Validate the local response against the selection that was explicitly approved.
export function verifiedMcpRead(row:unknown, uri:string) {
  const data = row as {uri:string; mime_type:string; text:string; trusted:boolean};
  if (!data || typeof data!=='object' || 'blob' in data || data.trusted!==false || data.uri!==uri ||
      !['text/plain','text/markdown','application/json'].includes(data.mime_type) ||
      typeof data.text!=='string' || new TextEncoder().encode(data.text).length>8192)
    throw new Error('Unverified resource');
  return data;
}

export function verifiedMcpList(row:unknown, allowed:string[]) {
  const data = row as {resources:string[]; has_more:boolean; trusted:boolean; capabilities:{resources:boolean}};
  if (!data || data.trusted!==false || typeof data.has_more!=='boolean' ||
      typeof data.capabilities?.resources!=='boolean' || !Array.isArray(data.resources) ||
      data.resources.length>allowed.length || new Set(data.resources).size!==data.resources.length ||
      data.resources.some(uri=>!allowed.includes(uri)) ||
      (!data.capabilities.resources && (data.resources.length || data.has_more)))
    throw new Error('Unverified listing');
  return data;
}

type Brief = {
  sections:{topic:string;citations:string[];check?:string;missing?:string}[];
  evidence:{citation:string;name:string;body:string;chunk_id:number;url?:string;version?:string}[];
};

export const comparisonNotice = 'Separate documents may repeat the same source. Independent confirmation is unverified.';

// Render only literal text in temporary local turns. Reject dangling references,
// unsolicited topics and advice without a supporting guide excerpt.
export function briefText(report:Brief, topics?:string[]) {
  const {sections,evidence} = report;
  const invalid = () => new Error('Invalid local comparison');
  if (!Array.isArray(sections) || sections.length<2 || sections.length>4 ||
      (topics && topics.length!==sections.length) || !Array.isArray(evidence) ||
      evidence.length>sections.length*2) throw invalid();
  const refs = new Set(evidence.map((row,i)=>{
    if (row.citation!=='K'+(i+1) || typeof row.body!=='string' || !row.body.trim() ||
        typeof row.name!=='string' || !Number.isInteger(row.chunk_id)) throw invalid();
    return row.citation;
  }));
  const used = new Set<string>();
  const lines = sections.map((section,i)=>{
    const {topic,citations,check,missing} = section;
    if (typeof topic!=='string' || !topic.trim() || (topics && topic!==topics[i]) ||
        !Array.isArray(citations) || citations.length>2 || new Set(citations).size!==citations.length ||
        citations.some(key=>!refs.has(key)) || (topics && (check || missing))) throw invalid();
    citations.forEach(key=>used.add(key));
    if (!topics) {
      if (!citations.length && typeof missing==='string' && missing && !check)
        return topic+' · Needs a current indexed pack · '+missing;
      if (citations.length!==1 || missing || typeof check!=='string' || !check) throw invalid();
    }
    return topic+' · '+(citations.map(key=>'['+key+']').join(' ') || 'No matching local evidence.')+
      (check ? '\nSuggested check · '+check : '');
  });
  if (used.size!==refs.size) throw invalid();
  if (topics && evidence.length>1) lines.push(comparisonNotice);
  if (evidence.length) lines.push('Local excerpts · untrusted document text',...evidence.map(row=>
    ['['+row.citation+'] '+row.name+' · chunk '+row.chunk_id,row.version,row.url,row.body].filter(Boolean).join('\n')));
  return lines.join('\n\n');
}

// A deliberately small subset of npm ranges. Unknown syntax never implies compatibility.
export function engineCheck(version:string, range:unknown) {
  const unknown = 'Node.js '+version+' · cannot determine a match from this declaration.';
  const numeric = /^(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})$/;
  if (!numeric.test(version) || typeof range!=='string' || !range || range.length>96) return unknown;
  const current = version.split('.').map(Number);
  let included = false;
  for (const group of range.split('||')) {
    let matches = true;
    for (const bound of group.trim().split(/\s+/)) {
      const parsed = /^(>=|<=|>|<|=)?(.+)$/.exec(bound);
      if (!parsed || !numeric.test(parsed[2])) return unknown;
      const target = parsed[2].split('.').map(Number);
      const diff = current[0]-target[0] || current[1]-target[1] || current[2]-target[2];
      const op = parsed[1];
      matches &&= op==='>=' ? diff>=0 : op==='<=' ? diff<=0 : op==='>' ? diff>0 : op==='<' ? diff<0 : diff===0;
    }
    included ||= matches;
  }
  return 'Node.js '+version+(included?' matches':' falls outside')+' the declared range. Runtime behavior is untested.';
}

// Navigate an already-approved text preview. Matches are line hints, never parsed facts.
export function outline(path:string, text:string) {
  const pattern = /\.py$/i.test(path) ? /^(?:from\s+[\w.]+\s+import|import |(?:async )?def |class )/ :
    /\.(?:[jt]sx?)$/i.test(path) ? /^(?:import |export |class |(?:async )?function )/ :
    /\.md$/i.test(path) ? /^#{1,6}\s+\S/ : null;
  if (!pattern) return '';
  const rows:string[] = [];
  for (const [i,line] of text.split(/\r\n?|\n/).entries()) {
    if (pattern.test(line)) rows.push('L'+(i+1)+'  '+line.slice(0,120));
    if (rows.length===12) break;
  }
  return rows.length ? 'Preview outline · first matching lines\n'+rows.join('\n') : '';
}
