"""Owner-operated opt-in smoke test. The server owns credentials."""
import argparse
import http.client
import json
import uuid

def call(method, path, body=None):
    conn=http.client.HTTPConnection("127.0.0.1",8001,timeout=190)
    try:
        conn.request(method,"/api/v1/"+path,None if body is None else json.dumps(body),
                     {"Content-Type":"application/json","X-MY-Agent":"1"})
        res=conn.getresponse()
        if res.status not in (200,201,202):
            raise SystemExit(f"API returned HTTP {res.status}")
        if res.getheader("Content-Type")=="text/event-stream":
            return [json.loads(line[6:]) for line in res if line.startswith(b"data: ")]
        return json.load(res)
    finally:
        conn.close()

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--live",action="store_true",required=True,help="Send one billable test prompt")
    parser.parse_args()
    selected=call("GET","provider")
    if selected["state"] in ("NOT CONFIGURED","DEMO / MOCK"):
        raise SystemExit("Configure a genuine provider before running this check.")
    cid=call("POST","conversations",{})["id"]
    mid=call("POST",f"conversations/{cid}/messages",
             {"approved_context":True,"approved_provider":selected["provider"],"text":"Give one short greeting.","request_id":str(uuid.uuid4())})["id"]
    events=call("GET",f"messages/{mid}/events")
    rows=call("GET",f"conversations/{cid}")["messages"]
    text="".join(e["delta"] for e in events)
    if not text or events[-1]["state"]!="completed" or rows[-1]["text"]!=text or call("GET","provider")["state"]!="CONNECTED":
        raise SystemExit("Live inference check did not pass.")
    print(f"Completed {cid} / {mid}; {len(events)} SSE events, {len(text)} persisted characters.")

if __name__=="__main__":
    main()
