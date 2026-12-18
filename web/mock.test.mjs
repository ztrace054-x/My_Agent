import test from 'node:test';
import assert from 'node:assert/strict';
import {MockService} from './qa/mock.ts';
import {messageTooLong} from './dist/live.js';
test('chat counts Unicode code points including mode prefixes',()=>{
  const prefix='Reason through this request and explain your conclusion briefly:\n\n';
  for (const start of ['', prefix, 'বাংলা\nMixed ']) {
    const full = start + '🧭'.repeat(4000 - [...start].length);
    assert.equal(messageTooLong(full), false);
    assert.equal(messageTooLong(full+'x'), true);
  }
});
test('isolated conversations, validation, streaming, metadata and history',async()=>{
 const service=new MockService(),one=service.create(),two=service.create();
 assert.throws(()=>service.submit(one.id,' '));assert.throws(()=>service.submit(999,'test'));
 assert.throws(()=>service.submit(one.id,'x'.repeat(4001)));
 service.submit(one.id,'code example','demo.txt');let answer='';
 for await(const chunk of service.reply(one.id))answer+=chunk;
 assert.match(answer,/```json/);assert.equal(one.messages[1].text,answer);
 assert.equal(one.messages[0].file,'demo.txt');assert.equal(two.messages.length,0);assert.equal(service.list().length,2);
});
test('separate messages generate identical deterministic replies',async()=>{
 const service=new MockService();
 async function example(){
   const chat=service.create();
   service.submit(chat.id,'Review findings');
   const chunks=[];
   for await(const chunk of service.reply(chat.id))chunks.push(chunk);
   assert.ok(chunks.length>1);
   return chunks.join('');
 }
 assert.equal(await example(),await example());
});

import {memoryCandidate} from './dist/live.js';
test('local memory commands preserve project scope and do not intercept other commands',()=>{
  for (const prefix of ['Please remember that ', 'Could you please remember ', 'Save to memory: ',
                       'মনে রাখো ', 'মনে রাখুন যে ', '\ufeff\u0085/remember\t']) {
    assert.equal(memoryCandidate(prefix+'project Tulip'), 'project Tulip');
  }
  assert.equal(memoryCandidate('আমার লক্ষ্য বই লেখা, মনে রেখো।'),'আমার লক্ষ্য বই লেখা');
  assert.equal(memoryCandidate("I prefer lists but don't save this"),'');
  for (const refusal of ["don't add this to memory", 'no need to remember this', 'মনে রাখবে না']) {
    assert.equal(memoryCandidate('I prefer lists, '+refusal),'');
  }
  for (const text of ['What do you remember about Tulip?', '/kb remember me','/skill remember',
                      'I remember Tulip', 'remembering Tulip','/research do not remember']) {
    assert.equal(memoryCandidate(text),null);
  }
});

test('equivalent Bengali spellings and indirect retention refusals stay local',()=>{
  for (const prefix of ['দয়া করে', 'দয়া করে']) {
    assert.equal(memoryCandidate(prefix+' মনে রাখো যে আমার লক্ষ্য গান শেখা।'),'আমার লক্ষ্য গান শেখা।');
  }
  for (const veto of ["don't put this in memory", "I do not want you to remember this",
                      "don't want this saved", 'no memory please', 'please forget that', 'no permission to store it',
                      'মনে রেখ না', 'মনে রাখার দরকার নেই', 'save করো না', 'no  need to ever store it']) {
    assert.equal(memoryCandidate('I prefer tea, '+veto),'');
    assert.equal(memoryCandidate('/research '+veto),null);
  }
});

test('persistent memory phrasing stays local without swallowing unrelated commands',()=>{
  for (const prefix of ['Please store this in persistent memory: ', 'Save the following project details in memory: ']) {
    assert.equal(memoryCandidate(prefix+'Project: Swift Lake'),'Project: Swift Lake');
  }
  assert.equal(memoryCandidate('I prefer tables, do not persist this'),'');
  assert.equal(memoryCandidate('Never write this to memory'),'');
  for (const refusal of ["please don't automatically save this", 'do not permanently retain this',
                         'no persistent memory', 'never persistently store this', 'no long-term memory']) {
    assert.equal(memoryCandidate('I prefer document summaries, '+refusal),'');
  }
  assert.equal(memoryCandidate('Save this file to disk'),null);
  assert.equal(memoryCandidate('/kb store this in memory'),null);
});

import {recallQuery} from './dist/live.js';
import {readFileSync} from 'node:fs';

test('project summaries and field requests use local recall without intercepting commands',()=>{
  const queries = readFileSync(new URL('../tests/fixtures/atlas-recall.txt',import.meta.url),'utf8');
  for (const text of [...queries.trim().split('\n'),'Please show me Juniper project details from memory.',
                      'Tell me the objective for Aurora-8.']) {
    assert.ok(recallQuery(text));
    assert.equal(memoryCandidate(text),null);
  }
  for (const text of ['/kb retrieve my project information from memory.', '/research budget of Aurora',
                      'Tell me the history of Aurora.', 'Retrieve a document from disk.']) {
    assert.equal(recallQuery(text),null);
  }
});

import {toolIntent, providerExplanation} from './dist/live.js';

test('owner tool selection keeps commands inert inside ordinary requests',()=>{
  for(const phrase of ['Please search my documents for Quartz','Search my knowledge base for Quartz','Find in my documents: Quartz','/local-search Quartz'])
    assert.deepEqual(toolIntent(phrase),{id:'knowledge',query:'Quartz'});
  for(const phrase of ['Explain "Is GitHub connected?"','Debug my off-by-one loop','Plan a queue architecture',
    'Write a Python sorting function','/kb Quartz','Remember my project budget','How does GitHub work?'])
    assert.equal(toolIntent(phrase),null);
  for(const [phrase,id] of [['Is GitHub connected?','github'],['Read the README from GitHub for example/demo','github'],
    ['Is MCP enabled?','mcp'],['Can you inspect my project files?','inspection'],['What tools are available?','all'],
    ['What can you do?','all'],['Is GitHub installed?','github'],['Is Gemini connected?','gemini'],
    ['Is the provider configured?','provider'],['Check the GitHub connector status','github']]) assert.equal(toolIntent(phrase).id,id);
  assert.equal(toolIntent('/local-search').query,'');
});

test('provider evidence distinguishes configuration from successful requests',()=>{
  assert.match(providerExplanation('DISCONNECTED'),/untested/);
  assert.match(providerExplanation('CONNECTED'),/Last request/);
  assert.match(providerExplanation('NOT CONFIGURED'),/Missing/);
  assert.match(providerExplanation('ERROR'),/error/);
  assert.match(providerExplanation('DEMO \/ MOCK'),/Scripted/);
  assert.equal(providerExplanation('other'),'Status unknown.');
});

import {verifiedMcpRead, verifiedMcpList} from './dist/live.js';

test('MCP reads require exact approved URI and bounded untrusted text',()=>{
  const uri='urn:fixture:notes';
  const row={uri,mime_type:'text/plain',text:'<img src=x>',trusted:false};
  assert.deepEqual(verifiedMcpRead(row,uri),row);
  for(const bad of [{uri:'urn:fixture:other'},{blob:'unexpected'},{trusted:true},{mime_type:'text/html'},
      {text:42},{text:'🌱'.repeat(2049)}])
    assert.throws(()=>verifiedMcpRead({...row,...bad},uri));
});

test('MCP lists distinguish missing capability, empty results and permitted resources',()=>{
  const uri='urn:fixture:notes';
  const row={resources:[uri],has_more:false,trusted:false,capabilities:{resources:true}};
  assert.deepEqual(verifiedMcpList(row,[uri]),row);
  const unsupported={...row,resources:[],capabilities:{resources:false}};
  assert.deepEqual(verifiedMcpList(unsupported,[]),unsupported);
  for(const bad of [{resources:[uri,uri]},{resources:['urn:other']},{trusted:true},
      {has_more:'yes'},{capabilities:{resources:false}}, {capabilities:{}}])
    assert.throws(()=>verifiedMcpList({...row,...bad},[uri,'urn:fixture:second']));
});

test('GitHub status stays local and pinned reads reach the approval parser',()=>{
  assert.equal(toolIntent('Is GitHub repository enabled?').id,'github-repo');
  assert.equal(toolIntent('Read the README from GitHub for example/demo').id,'github');
  assert.equal(toolIntent('Read the README from GitHub for example/demo at '+'a'.repeat(40)),null);
  assert.equal(toolIntent('Read GitHub repository example/demo'),null);
});

import {briefText,engineCheck,outline} from './dist/live.js';

test('comparisons, error guides and version checks stay narrowly scoped',()=>{
  assert.deepEqual(toolIntent('/local-compare alpha | beta'),{id:'knowledge',topics:['alpha','beta']});
  assert.deepEqual(toolIntent('Compare my documents for alpha vs beta'),{id:'knowledge',topics:['alpha','beta']});
  assert.equal(toolIntent('/local-check QueueFull').guide,'QueueFull');
  assert.equal(toolIntent('Explain /local-check QueueFull'),null);
  assert.equal(toolIntent('Read GitHub README for example/demo at '+'a'.repeat(40)),null);
  assert.equal(toolIntent('Compare Node.js vs Python'),null);
  assert.match(engineCheck('22.1.0','>=20.0.0 <23.0.0'),/ matches /);
  assert.match(engineCheck('20.10.0','20.1.0 || >=20.9.0'),/ matches /);
  assert.match(engineCheck('20.9.0','>20.9.0'),/falls outside/);
  for (const value of [null,'>=20','^20.1.0','>=20.0.0 || bad','<2.3.4-alpha','>=0.0.0 ||'])
    assert.match(engineCheck('22.1.0',value),/cannot determine/);
  assert.match(outline('demo.py','import asyncio\nclass Queue:\n    pass'),/L2  class Queue/);
  assert.equal(outline('demo.txt','import asyncio'),'');
});

test('local comparisons reject wrong topics, malformed evidence and invented references',()=>{
  const topics=['job','queue'];
  const sections=[{topic:'job',citations:['K1']},{topic:'queue',citations:[]}];
  const evidence=[{citation:'K1',body:'<img> job',name:'doc',chunk_id:7}];
  const report={sections,evidence};
  assert.match(briefText(report,topics),/No matching local evidence/);
  const pair={sections:[sections[0],{topic:'queue',citations:['K2']}],
    evidence:[...evidence,{...evidence[0],citation:'K2',name:'blog',chunk_id:8}]};
  assert.match(briefText(pair,topics),/Independent confirmation is unverified/);
  assert.throws(()=>briefText(report,['other','queue']));
  assert.throws(()=>briefText({...report,evidence:[]},topics));
  assert.throws(()=>briefText({...report,evidence:[{}]},topics));
  assert.throws(()=>briefText(report));
  assert.throws(()=>briefText({sections:[{...sections[0],check:'unsupported'},sections[1]],evidence},topics));
});

test('status-only questions accept polite wrappers, never embedded or compound instructions',()=>{
  for (const prompt of ['Is the GitHub connector currently configured?',
    'Could you tell me whether GitHub is configured?', 'Can you please tell me if GitHub is currently enabled?',
    'Would you tell me whether the GitHub connector is ready?', 'গিটহাব কি এখন সংযুক্ত?',
    'GitHub কানেক্টর কি কনফিগার করা আছে?'])
    assert.deepEqual(toolIntent(prompt),{id:'github'},prompt);
  for (const prompt of ['Explain what it means for GitHub to be connected.',
    'Do not check GitHub; explain the concept.', 'Is GitHub not configured?', 'GitHub is configured.',
    'Could you tell me whether GitHub is configured and fetch the README?',
    'Is GitHub configured for org/repo?', 'Repeat "Is GitHub configured?"',
    'গিটহাব কি সংযুক্ত? ফাইলটি পড়ো', 'Tell me whether GitHub is disabled for my account'])
    assert.equal(toolIntent(prompt),null,prompt);
});

test('budget-limited partial stream retains the answer and closes normally',async t=>{
  const {follow}=await import('./dist/live.js');
  const original=globalThis.EventSource;
  t.after(()=>{ if(original===undefined) delete globalThis.EventSource; else globalThis.EventSource=original; });
  let events, closed=0;
  globalThis.EventSource=class { constructor(){events=this;} close(){closed++;} };
  let last;
  const pending=follow('fixture',(...args)=>{last=args;});
  events.onmessage({data:JSON.stringify({delta:'Local calculation: 3.',state:'streaming'})});
  events.onmessage({data:JSON.stringify({delta:'',state:'partial',error:'paid_request_budget'})});
  await pending;
  assert.deepEqual(last,['Local calculation: 3.','partial','paid_request_budget']);
  assert.equal(closed,1);
});
