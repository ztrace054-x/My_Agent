import {messageTooLong} from '../dist/live.js';
export type Message = {role:'user'|'assistant', text:string, time:number, file?:string};
export type Conversation = {id:number,title:string,messages:Message[]};
export interface AdvisoryService {
  list():Conversation[];
  create():Conversation;
  submit(id:number,text:string,file?:string):Message;
  reply(id:number):AsyncGenerator<string>;
}
export const findings = [
  {id:'OBS-001',title:'Missing asset owner',severity:'Medium',detail:'Synthetic inventory record E1 has no declared owner. A human reviewer can confirm who maintains this asset.'},
  {id:'OBS-002',title:'Review notes pending',severity:'Low',detail:'The demonstration record has an empty review note. No live review has been opened.'}
];
const response = (text:string) => /finding|owner|inventory/i.test(text)
  ? '### Inventory review\nThe demo fixture contains **one missing owner**. Evidence E1 records an empty ownership field.\n\n- Confirm the responsible team.\n- Record the decision during human review.'
  : /code|example/i.test(text) ? '### Example record\nThis is a synthetic record for review.\n```json\n{"evidence": "E1", "owner": null}\n```'
  : '### Workspace summary\nThis local project contains **two demo findings**. Provider inference and knowledge retrieval are disconnected.\n\n- Inspect the synthetic findings in the context panel.\n- Use an inventory prompt to review E1.';
export class MockService implements AdvisoryService {
  private rows:Conversation[]=[];
  private seq=0;
  list(){return this.rows.slice().reverse();}
  create(){const row={id:++this.seq,title:'New conversation',messages:[] as Message[]};this.rows.push(row);return row;}
  submit(id:number,text:string,file?:string){
    const row=this.rows.find(r=>r.id===id);
    if(!row || !text.trim() || messageTooLong(text))throw Error('Enter a message between 1 and 4,000 characters.');
    const message:Message={role:'user',text,time:Date.now(),file};
    if(!row.messages.length)row.title=message.text.slice(0,46);
    row.messages.push(message);return message;
  }
  async *reply(id:number){
    const row=this.rows.find(r=>r.id===id);
    if(!row || !row.messages.length)throw Error('Conversation unavailable.');
    const text=response(row.messages[row.messages.length-1].text);
    for(let i=0;i<text.length;i+=18){await new Promise(r=>setTimeout(r,35));yield text.slice(i,i+18);}
    row.messages.push({role:'assistant',text,time:Date.now()});
  }
}
