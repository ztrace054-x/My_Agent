



export async function api(path       , body        ) {
  const options             = body === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json','X-MY-Agent':'1'}, body:JSON.stringify(body)
  };
  const response = await fetch('/api/v1/'+path, options);
  if (!response.ok) {
    if(response.status===401 && !path.startsWith("auth/"))location.reload();
    const data = await response.json();
    throw new Error(data.error || 'service_error');
  }
  return response.json();
}

export function requestId()        {
  const bytes=crypto.getRandomValues(new Uint8Array(16));
  bytes[6]=(bytes[6]&15)|64;
  bytes[8]=(bytes[8]&63)|128;
  const h=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
  return [h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-');
}

// Each subscription replays the persisted prefix. Discard the previous view on reconnect.
export function follow(id       , update                    )               {
  return new Promise((resolve,reject)=>{
    const events=new EventSource('/api/v1/messages/'+id+'/events');
    let text='', failures=0;
    events.onopen=()=>{text='';update('');};
    events.onerror=()=>{
      if (++failures>=3 || events.readyState===EventSource.CLOSED) {
        events.close();reject(new Error('connection_lost'));
      }
    };
    events.onmessage=e=>{
      try {
        const data=JSON.parse(e.data);
        text+=data.delta;update(text);
        if(data.state!=='streaming'){
          events.close();
          if(data.state==='completed'||data.state==='cancelled')resolve();
          else reject(new Error(data.error||'provider_error'));
        }
      } catch {
        events.close();reject(new Error('invalid_stream'));
      }
    };
  });
}
