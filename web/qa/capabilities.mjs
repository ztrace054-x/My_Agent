import assert from 'node:assert/strict';

const work = '#workspace-body';
const artifact = `${work} form:has([name=review_file])`;
const png = 'iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAIAAAB7QOjdAAAAIXRFWHRDb21tZW50AHN5bnRoZXRpYy1oaWRkZW4tbWV0YWRhdGHUtHSjAAAAC0lEQVR4nGNgAAMAAAcAAbKGrPQAAAAASUVORK5CYII=';

export async function checkModels({js,until,expand,submit}) {
  await expand('Provider recommendation','#v-models');
  const text = '#v-models form:has([name=recommend_text])';
  const selected = await js("document.querySelector('#provider-select').value");
  await submit(text,{recommend_text:'Thank you.'});
  await until("document.querySelector('#model-recommendation').textContent.includes('Local processing')");
  await submit(text,{recommend_text:'Describe a red kite.'});
  await until("document.querySelector('#model-recommendation article h3')?.textContent==='OpenAI · fixture-vision'");
  assert.equal(await js("document.querySelector('#provider-select').value"),selected);
}

export async function checkWorkspaceCapabilities({js,until,expand,submit,click,fill,navigate,posts}) {
  const selectWorkspace = async name => {
    const id = await js(`[...document.querySelector('${work} select').options].find(option=>option.text.endsWith(${JSON.stringify(' · '+name)})).value`);
    await fill(`${work} select`,id);
    await until(`!!document.querySelector('${artifact} [name=review_file]')`);
    return id;
  };
  const file = async (name,base64) => js(`(() => {
    const el=document.querySelector('${artifact} [name=review_file]');
    const transfer=new DataTransfer();
    transfer.items.add(new File([Uint8Array.from(atob(${JSON.stringify(base64)}),c=>c.charCodeAt(0))],${JSON.stringify(name)}));
    el.files=transfer.files; el.dispatchEvent(new Event('input',{bubbles:true}));
  })()`);
  const workspaceText = `document.querySelector('${work}').textContent`;
  await navigate('manual');
  await until(`!!document.querySelector('${artifact}')`);
  await expand('Read-only MCP resources',work);
  await until(`${workspaceText}.includes('No approved MCP servers')`);
  const project = await selectWorkspace('Fixture');
  await expand('Private project review',work);
  await submit(`${work} form:has([name=project_scope])`,{project_scope:'studio',productivity_view:'project progress'});
  await until(`${workspaceText}.includes('Review the next studio draft.') && ${workspaceText}.includes('Overdue')`);
  assert(!await js(`${workspaceText}.includes('Unrelated project record.')`));
  assert(!await js("document.querySelector('#stream').textContent.includes('Review the next studio draft.')"));

  await expand('Read-only MCP resources',work);
  await until(`${workspaceText}.includes('handbook-fixture')`);
  assert.equal(posts('/mcp/').length,0);
  await expand('handbook-fixture',work);
  const forms = `${work} details[data-ephemeral] details`;
  const discover = `${forms} form:first-of-type`;
  const read = `${forms} form:has([name=uri])`;
  await submit(discover);
  assert.equal(posts('/mcp/').length,0);
  await submit(discover,{approve:true});
  await until(`${workspaceText}.includes('Only the first page was checked.')`);
  assert.equal(posts('/mcp/').length,1);
  const [discoverRequest] = posts('/mcp/');
  assert(discoverRequest.url.includes(project));
  assert.equal(discoverRequest.body.server,'handbook-fixture');
  assert.match(discoverRequest.body.snapshot,/^[0-9a-f]{64}$/);
  await submit(read,{uri:'urn:fixture:release',approve:true});
  await until(`${workspaceText}.includes('<img src=x> literal fixture resource')`);
  assert(await js(`${workspaceText}.includes('L1  # Manual')`));
  assert.equal(await js(`!!document.querySelector('${forms} img')`),false);
  assert.equal(posts('/mcp/')[1].body.uri,'urn:fixture:release');

  await expand('Artifact review',work);
  await until(`${workspaceText}.includes('Read verified for the selected URI')`);
  await fill(read+' select','urn:fixture:notes');
  assert(!await js(`${workspaceText}.includes('literal fixture resource')`));
  const status = `document.querySelector('${read} [role=status]').textContent`;
  assert.equal(await js(status),'');
  for(const kind of ['wrong-uri','timeout','cancel']) {
    await js(`(()=>{
      const original=window.fetch;
      window.fetch=(url,options)=>{
        if(!url.endsWith('/mcp/read')) return original(url,options);
        window.fetch=original;
        if('${kind}'==='cancel') return new Promise((_,reject)=>
          options.signal.addEventListener('abort',()=>reject(options.signal.reason)));
        if('${kind}'==='timeout') return Promise.resolve(Response.json({error:'mcp_timeout'},{status:504}));
        return Promise.resolve(Response.json({uri:'urn:fixture:release',mime_type:'text/plain',
          text:'Mismatched body',trusted:false}));
      };
    })()`);
    await submit(read,{approve:true});
    if(kind==='cancel') {
      assert.equal(await js(status),'Working…');
      await click(read+' button[type=button]');
    }
    const expected={'wrong-uri':'could not be verified',timeout:'timed out',cancel:'Cancelled locally'}[kind];
    await until(`${status}.includes('${expected}')`);
    assert(!await js(`${workspaceText}.includes('Mismatched body')`));
    assert(!await js(`document.querySelector('${read} [name=approve]').checked`));
  }
  assert.equal(posts('/mcp/').length,2);
  await submit(read,{uri:'urn:fixture:release',approve:true});
  await until(`${status}.includes('Read verified')`);
  assert.equal(posts('/mcp/').length,3);
  await click('[data-sora-open=tools]');
  await click('#connector-status');
  await until("document.querySelector('#connectors')?.textContent.includes('Last operation · Verified resource read')");
  await click('#connectors button');
  await until("!document.querySelector('#connectors')");

  await file('local.txt',Buffer.from('<img src=x> fixture document').toString('base64'));
  await submit(artifact);
  assert.equal(posts('/artifacts/review').length,0);
  await submit(artifact,{approve:true});
  await until(`${workspaceText}.includes('<img src=x> fixture document')`);
  assert.equal(await js(`!!document.querySelector('${work} img')`),false);
  await file('consumer.py',Buffer.from('import asyncio\nasync def consume():\n    pass').toString('base64'));
  await submit(artifact,{approve:true});
  await until(`${workspaceText}.includes('L2  async def consume')`);
  const observation = {title:'Backpressure',description:'Synthetic failed job',evidence:'asyncio.QueueFull'};
  await fill(`${artifact} [name=artifact_kind]`,'evidence');
  await file('review.json',Buffer.from(JSON.stringify({version:1,findings:[observation,observation]})).toString('base64'));
  await submit(artifact,{approve:true});
  await until(`${workspaceText}.includes('Records 1, 2')`);
  await js(`[...document.querySelectorAll('${work} button')].find(el=>el.textContent.includes('Compare QueueFull')).click()`);
  await until(`${workspaceText}.includes('Suggested checks · cause unverified') && ${workspaceText}.includes('Resume writes on drain')`);
  await fill(`${artifact} [name=artifact_kind]`,'image');
  await file('fixture.png',png);
  await submit(artifact,{approve:true});
  await until(`${workspaceText}.includes('External image review is unavailable for the active model.')`);
  assert(posts('/artifacts/review').every(entry=>!entry.body.transmit));
  await js(`(() => {
    const fetchProvider = window.fetch;
    window.fetch = async (url, options) => {
      const response = await fetchProvider(url, options);
      if (String(url) === '/api/v1/provider' && !options?.method) {
        window.fetch = fetchProvider;
        await new Promise(resolve => { window.releaseProviderRefresh = resolve; });
      }
      return response;
    };
  })()`);
  await navigate('models');
  await until("typeof window.releaseProviderRefresh === 'function'");
  await until("!document.querySelector('#mSave').disabled");
  await fill('#provider-select','OpenAI');
  await js(`(() => {
    const select = document.querySelector('#provider-select');
    const observer = new MutationObserver(() => {
      observer.disconnect();
      window.providerRefreshed = true;
    });
    observer.observe(select,{childList:true});
    window.releaseProviderRefresh();
  })()`);
  await until("window.providerRefreshed");
  assert.equal(await js("document.querySelector('#provider-select').value"),'OpenAI');
  await click('#mSave');
  await until("document.querySelector('#modelName').textContent.includes('fixture-vision')");
  await navigate('manual');
  await until(`!!document.querySelector('${artifact}')`);
  await expand('Artifact review',work);
  await fill(`${artifact} [name=artifact_kind]`,'image');
  await file('fixture.png',png);
  await submit(artifact,{approve:true});
  await until(`${workspaceText}.includes('Send this sanitized PNG to OpenAI')`);
  const vision = `${work} form[data-image-approval]`;
  await submit(vision);
  assert(posts('/artifacts/review').every(entry=>!entry.body.transmit));
  await submit(vision,{approve:true});
  await until(`${workspaceText}.includes('Two fixture pixels.') && ${workspaceText}.includes('Unverified interpretation')`);
  const sent = posts('/artifacts/review').filter(entry=>entry.body.transmit);
  assert.equal(sent.length,1);
  const {sha256,...destination} = sent[0].body.transmit;
  assert.deepEqual(destination,{workspace:project,provider:'OpenAI',model:'fixture-vision'});
  assert.match(sha256,/^[0-9a-f]{64}$/);

  await expand('Assessment guidance and reports',work);
  await submit(`${work} form:has([name=reference_query])`);
  await until(`${workspaceText}.includes('Remediation evidence links')`);
  await expand('Remediation evidence links',work);
  await js(`[...document.querySelectorAll('${work} button')].find(button=>button.textContent.startsWith('Open source finding for evidence ')).click()`);
  await until("!document.querySelector('#v-analysis').hidden && document.querySelector('#aBody').textContent.includes('Synthetic software inventory')");
  assert.equal(await js(`${workspaceText}.includes('Two fixture pixels.')`),false);
}
