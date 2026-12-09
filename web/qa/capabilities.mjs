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
  assert.equal(await js(`!!document.querySelector('${forms} img')`),false);
  assert.equal(posts('/mcp/')[1].body.uri,'urn:fixture:release');

  await expand('Artifact review',work);
  await file('local.txt',Buffer.from('<img src=x> fixture document').toString('base64'));
  await submit(artifact);
  assert.equal(posts('/artifacts/review').length,0);
  await submit(artifact,{approve:true});
  await until(`${workspaceText}.includes('<img src=x> fixture document')`);
  assert.equal(await js(`!!document.querySelector('${work} img')`),false);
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
