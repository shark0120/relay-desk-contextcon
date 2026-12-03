"""Threaded loopback judge console. Session tokens scope every stateful API request."""
import argparse
import csv
import hmac
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,parse_qs

from finalist import AGENTS,TENANTS,Conflict,RecoveryPending,Room,SharedModel
from ledger import ExpiredReceipt,Ledger,digest
from meko import ROOT,fixture

def build_server(port,workspace,keys=None,model=None,*,history_only=False):
    ledger=Ledger(digest(str(Path(workspace).resolve()))[:32],read_only=history_only)
    rooms={}
    if not history_only:
        model=model or SharedModel()
        rooms={t:Room(ledger,t,"desk",model) for t in TENANTS}
    sessions={}
    guard=threading.Lock()
    if keys is None:
        keys=json.loads(os.getenv("RELAY_TENANT_KEYS","{}"))
    if keys and (set(keys)!=set(TENANTS) or not all(isinstance(k,str) and len(k)>=12 for k in keys.values())):
        raise ValueError("Configure distinct tenant access keys of at least 12 characters for both tenants.")
    if keys and len(set(keys.values()))!=len(keys):
        raise ValueError("Tenant access keys must differ")
    queue={r["id"]:r for r in fixture("tickets")+fixture("followup-demo")}
    with (ROOT/"evidence/promoted-10/summary.csv").open(encoding="utf-8",newline="") as file:
        metrics=list(csv.DictReader(file))

    class Handler(BaseHTTPRequestHandler):
        def send(self,code,body,mime="application/json"):
            raw=body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type",mime+"; charset=utf-8")
            self.send_header("Content-Length",str(len(raw)))
            self.send_header("Cache-Control","no-store")
            self.end_headers()
            self.wfile.write(raw)

        def handle_api(self,post=False):
            host=self.headers.get("Host","")
            port=self.server.server_address[1]
            if host not in (f"localhost:{port}",f"127.0.0.1:{port}") or self.headers.get("Origin","http://"+host)!="http://"+host:
                return self.send(403,{"error":"Open the loopback demo directly"})
            path=urlsplit(self.path).path
            if not post:
                static={"/":("desk.html","text/html"),"/final.js":("final.js","text/javascript"),
                        "/comparison.svg":("docs/retrieval-comparison.svg","image/svg+xml")}
                if path in static:
                    p,mime=static[path]
                    return self.send(200,(ROOT/p).read_bytes(),mime)
                if path=="/config":
                    return self.send(200,dict(tenants=TENANTS,agents=AGENTS,requires_key=bool(keys),
                                              build="followup-v1",history_only=history_only,turn_recovery=True,predecision_recovery=True,manual_handoff=True))
            data={}
            if post:
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=8192 or self.headers.get_content_type()!="application/json":
                    raise ValueError("Expected a small JSON object")
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict):
                    raise ValueError("Expected a JSON object")
            if post and path=="/session":
                tenant,actor=data.get("tenant"),data.get("agent")
                if tenant not in TENANTS or actor not in (*AGENTS,"Assigned agent"):
                    raise ValueError("Choose a listed workspace and agent")
                if keys and not hmac.compare_digest(str(data.get("key","")).encode(),keys[tenant].encode()):
                    return self.send(403,{"error":"The workspace access key is invalid"})
                token=secrets.token_urlsafe(32)
                with guard:
                    sessions[token]=(tenant,actor)
                return self.send(200,{"token":token,"tenant":tenant,"agent":actor})
            with guard:
                principal=sessions.get(self.headers.get("Authorization","").removeprefix("Bearer "))
            if not principal:
                return self.send(401,{"error":"Select a workspace session"})
            tenant,actor=principal
            if "tenant" in data or "agent" in data:
                raise ValueError("Tenant and agent are bound to the session")
            if not post and path=="/state":
                if history_only:
                    seq,state=ledger.state(tenant,"desk")
                    pending=[]
                else:
                    seq,state,pending=ledger.desk_view(tenant)
                if state is None:
                    raise KeyError("No saved history for this workspace")
                return self.send(200,dict(queue=list(queue.values()),desk=state,metrics=metrics,serial=seq,agent=actor,pending_turns=pending))
            if not post and path=="/audit":
                event=parse_qs(urlsplit(self.path).query).get("event",[""])[0]
                receipt=ledger.receipt(tenant,event)
                parent=receipt["payload"].get("approval_event")
                return self.send(200,dict(decision=receipt,approval=ledger.receipt(tenant,parent) if parent else None))
            if history_only:
                return self.send(405,{"error":"This workspace is open for historical review only."})
            room=rooms[tenant]
            if post and path=="/retry-turn":
                event=data.get("event")
                if set(data)!={"event"} or not isinstance(event,str) or not event:
                    raise ValueError("Supply the original decision event ID")
                status=room.retry_turn(event)
                if status=="pending":
                    return self.send(503,{"status":status,"error":"Meko delivery is still pending. Retry when the writer is available."})
                return self.send(200,{"status":status})
            reviewer=actor if actor!="Assigned agent" else "local-demo-reviewer"
            if post and path=="/manual-handoff":
                if set(data)!={"ticket","operation"} or not isinstance(data["operation"],str) or len(data["operation"])!=32:
                    raise ValueError("Supply the original ticket and operation ID.")
                if actor=="Assigned agent":
                    return self.send(403,{"error":"Select your name to take ownership of manual follow-up."})
                return self.send(200,room.take_manual(queue[data["ticket"]],data["operation"],actor))
            if post and path in ("/solve","/resume"):
                ticket=queue[data["ticket"]]
                if path=="/resume":
                    if set(data)!={"ticket","operation"} or not isinstance(data["operation"],str) or len(data["operation"])!=32:
                        raise ValueError("Supply the ticket's recovery ID.")
                elif "operation" in data:
                    raise ValueError("Use the resume action for a saved attempt.")
                if actor!="Assigned agent":
                    ticket={**ticket,"agent":actor}
                return self.send(200,room.request(ticket,data.get("version"),data))
            if post and path=="/review":
                if type(data.get("approve"))!=bool:
                    raise ValueError("Choose approve or reject")
                return self.send(200,room.review(data["fix"],data["approve"],reviewer,data.get("ttl",86400)))
            if post and path=="/invalidate":
                return self.send(200,room.invalidate(data["fix"],data["operation"],reviewer))
            if post and path=="/compare":
                return self.send(200,room.pair())
            self.send(404,{"error":"Unknown route"})

        def dispatch(self,post):
            try:
                self.handle_api(post)
            except RecoveryPending as e:
                self.send(503 if e.entry["status"]=="waiting" else 409,{"error":str(e),"recovery":e.entry})
            except (Conflict,ExpiredReceipt) as e:
                self.send(409,{"error":str(e)})
            except KeyError:
                self.send(404,{"error":"Record not found in this workspace"})
            except (ValueError,TypeError) as e:
                self.send(400,{"error":str(e)})
            except Exception as e:
                self.log_error("%s",str(e))
                self.send(503,{"error":"The local database, model or memory service could not complete the request."})
        def do_GET(self):
            self.dispatch(False)
        def do_POST(self):
            self.dispatch(True)
    return ThreadingHTTPServer(("127.0.0.1",port),Handler)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--port",type=int,default=8769)
    p.add_argument("--workspace",default=str(ROOT/".runtime/demo.json"))
    p.add_argument("--history-only",action="store_true",help="Read an existing YSQL workspace without starting inference or Meko")
    a=p.parse_args()
    with build_server(a.port,a.workspace,history_only=a.history_only) as server:
        print(f"Relay Desk on http://127.0.0.1:{a.port}",flush=True)
        server.serve_forever()

