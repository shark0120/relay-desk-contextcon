"""Tenant-scoped decision service for the single-node, synthetic judging demo."""
import threading
import logging
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from requests.exceptions import RequestException

from ledger import canonical, digest
from handoff_policy import handoff_basis
from meko import Meko, fixture
from relay import Desk, Resolver, applies, now

TENANTS = ("North depot", "Harbor depot")
AGENTS = ("Mara","Jules","Ren")

def scope(ticket):
    return canonical([ticket["device"],ticket["alert"]])

class Conflict(ValueError):
    pass

class RecoveryPending(Exception):
    def __init__(self,entry):
        self.entry=entry
        super().__init__("No decision saved. Check the ticket recovery panel.")

class LookupUnavailable(Exception):
    def __init__(self,stage,conversation):
        self.stage,self.conversation=stage,conversation

class FencedInference:
    def __init__(self,model,checkpoint):
        self.model,self.checkpoint=model,checkpoint

    def choose(self,t,manual):
        entry=self.checkpoint()
        try:
            return self.model.choose(t,manual)
        except Exception as err:
            raise RecoveryPending(entry) from err

class Gate:
    """Concurrent decisions; give queued policy changes priority over new decisions."""
    def __init__(self):
        self.cv=threading.Condition()
        self.readers=0
        self.waiting=0
        self.writer=False

    @contextmanager
    def enter(self, write=False):
        with self.cv:
            if write:
                self.waiting+=1
                self.cv.wait_for(lambda: not self.writer and not self.readers)
                self.waiting-=1
                self.writer=True
            else:
                self.cv.wait_for(lambda: not self.writer and not self.waiting)
                self.readers+=1
        try:
            yield
        finally:
            with self.cv:
                if write:
                    self.writer=False
                else:
                    self.readers-=1
                self.cv.notify_all()

class SharedModel:
    def __init__(self):
        self.resolver=Resolver()
        self.lock=threading.Lock()

    def choose(self,t,manual):
        with self.lock:
            return self.resolver.choose(t,manual)

def unique_runbook_card(ticket, manual):
    """A structured device/alert pair must identify exactly one source procedure."""
    matches = [card for card in manual if applies(card, ticket)]
    return matches[0] if len(matches) == 1 else None

class FinalDesk(Desk):
    """Each decision gets an independent snapshot and MCP connection."""
    abstention_card = staticmethod(unique_runbook_card)

    def handoff_basis(self, ticket):
        return handoff_basis(ticket, self.manual + self.specialist)

    def __init__(self,state,model,tenant,save=lambda:None,private=False):
        self.state=state
        self.model=model
        self.tenant=tenant
        self.private=private
        self.meko=Meko()
        self.manual=fixture("manual")
        self.specialist=fixture("specialist")
        self.promoted_first=True
        self.save=save

    def call(self,row,name,**args):
        if getattr(self,"operation",None) and name in ("conversation_create","memory_get_all","context_search"):
            if name=="conversation_create":
                args["session_id"]=self.operation
            try:
                result=super().call(row,name,**args)
                if name=="context_search" and result["results"]["knowledge_base"] is None:
                    raise RuntimeError("Search unavailable")
                return result
            except (RequestException,ConnectionError,TimeoutError,RuntimeError) as err:
                raise LookupUnavailable(name,row["conversation"]) from err
        if name=="conversation_add_message":
            self.turn=args
            row["steps"].append("queue_meko_turn")
            return
        if name in ("memory_add","memory_promote"):
            row={"steps":[]}
        if name=="memory_add":
            import json
            payload=json.loads(args["text"])
            fix=self.state["fixes"][payload["fix"]]
            payload.update({k:fix[k] for k in ("tenant","version","expires_at","source_hash")})
            args["text"]=canonical(payload)
        return super().call(row,name,**args)

    def verified_fix(self,t,memory_id,text):
        import json
        f=super().verified_fix(t,memory_id,text)
        if not f or not valid(self.state,f,t,self.tenant):
            return None
        p=json.loads(text)
        if not all(p.get(k)==f[k] for k in ("tenant","version","expires_at","source_hash")):
            return None
        if not any(applies(card,t) and source_hash(card)==f["source_hash"] for card in self.manual+self.specialist):
            return None
        if self.private and f["author"]!=t["agent"]:
            return None
        return f

def source_hash(card):
    return digest(canonical({k:card[k] for k in ("device","alert","source","action","answer")}))

def valid(state,fix,t,tenant):
    k=scope(t)
    return (fix["status"]=="approved" and fix["tenant"]==tenant and applies(fix,t)
            and state["active"].get(k)==fix["fix"]
            and state["versions"].get(k,1)==fix["version"]==t["version"]
            and datetime.fromisoformat(fix["expires_at"])>datetime.now(timezone.utc)
            and fix["source_hash"]==source_hash(fix))

class Room:
    def __init__(self,store,tenant,room,model,private=False):
        self.store,self.tenant,self.room,self.model=store,tenant,room,model
        self.private=private
        self.gate=Gate()
        self.commit_lock=threading.Lock()
        self.retry_lock=threading.Lock()
        self.ticket_locks={}
        self.ticket_lock_guard=threading.Lock()
        serial,state=self.load()
        if state is None:
            state={"pack":Meko().provision(),"mode":"meko","tenant":tenant,"fixes":{},
                   "tickets":[],"versions":{},"active":{},"pairs":[]}
            self.store.commit(tenant,room,serial,state)
        for pending_room in (self.store.pending_rooms(tenant) if room=="desk" else [room]):
            self.flush_turns(pending_room)

    def flush_turns(self,room=None):
        target=room or self.room
        for turn in self.store.pending(self.tenant,target):
            self.deliver(Meko(),turn,target)

    def deliver(self,meko,turn,room=None):
        try:
            meko.call("conversation_add_message",**turn)
            self.store.delivered(self.tenant,room or self.room,turn["seed"])
            return True
        except Exception:
            logging.warning("Meko turn %s is committed to the YSQL outbox and pending replay",turn["seed"])
            return False

    def retry_turn(self,event):
        with self.retry_lock:
            turn=self.store.turn_for_retry(self.tenant,self.room,event)
            if turn is None:
                return "already_clear"
            return "delivered" if self.deliver(Meko(),turn) else "pending"

    def load(self):
        return self.store.state(self.tenant,self.room)

    def desk(self,state,checkpoint=lambda:None):
        return FinalDesk(state,self.model,self.tenant,checkpoint,self.private)

    def ticket_lock(self,ticket_id):
        with self.ticket_lock_guard:
            return self.ticket_locks.setdefault(ticket_id,threading.Lock())

    def request(self,ticket,expected,request):
        with self.ticket_lock(ticket["id"]):
            return self.solve(ticket,expected,request)

    def take_manual(self,ticket,operation,reviewer):
        """Assign local follow-up without unlocking inference or creating a decision."""
        with self.ticket_lock(ticket["id"]),self.gate.enter(),self.commit_lock:
            serial,state=self.load()
            entry=state.get("recoveries",{}).get(ticket["id"])
            if not entry or entry["operation"]!=operation:
                if any(r["id"]==ticket["id"] and r.get("operation")==operation for r in state["tickets"]):
                    raise Conflict("A decision was saved while you were reviewing. Open its receipt in the ticket queue.")
                raise KeyError("No matching interruption")
            if entry["status"]=="manual_handoff":
                return {"event":entry["handoff_event"],"owner":entry["owner"]}
            if entry["status"]!="inference_started":
                raise Conflict("This lookup can still be resumed.")
            if any(row.get("operation")==operation for row in state["tickets"]):
                raise Conflict("A decision already exists for this operation.")
            event=uuid.uuid4().hex
            receipt=dict(event=event,kind="manual_handoff",id=ticket["id"],device=ticket["device"],
                         alert=ticket["alert"],operation=operation,version=entry["version"],
                         reviewer=reviewer,owner=reviewer,checkpoint=dict(entry),decision_event=None,
                         inference_result="unknown",inference_usage=None,inference_cost=None)
            entry.update(status="manual_handoff",owner=reviewer,handoff_event=event)
            self.store.commit(self.tenant,self.room,serial,state,[receipt])
            return {"event":event,"owner":reviewer}

    def checkpoint(self,ticket_id,entry):
        with self.commit_lock:
            serial,state=self.load()
            pending=state.setdefault("recoveries",{})
            existing=pending.get(ticket_id)
            if existing and (existing["operation"]!=entry["operation"] or existing["status"]!="waiting"):
                raise RecoveryPending(existing)
            pending[ticket_id]=entry
            self.store.commit(self.tenant,self.room,serial,state)
            return entry

    def solve(self,ticket,expected=None,request=None):
        start=time.perf_counter()
        with self.gate.enter():
            _,snapshot=self.load()
            k=scope(ticket)
            version=snapshot["versions"].get(k,1)
            operation=None
            resumed_by=None
            if request is not None:
                pending=snapshot.get("recoveries",{}).get(ticket["id"])
                rows=[r for r in snapshot["tickets"] if r["id"]==ticket["id"]]
                if "operation" in request:
                    operation=request["operation"]
                    saved=next((r for r in rows if r.get("operation")==operation),None)
                    if saved:return saved
                    if not pending or pending["operation"]!=operation:raise KeyError("Unknown recovery")
                    if pending["status"]!="waiting":raise RecoveryPending(pending)
                    resumed_by=ticket["agent"]
                    ticket={**ticket,"agent":pending["agent"]}
                else:
                    if pending:raise RecoveryPending(pending)
                    if "previous_event" in request:
                        events=[None]+[r["event"] for r in rows]
                        previous=request["previous_event"]
                        if previous not in events:raise Conflict("Refresh the ticket history.")
                        index=events.index(previous)
                        if index<len(rows):return rows[index]
                    operation=uuid.uuid4().hex
                entry=dict(operation=operation,agent=ticket["agent"],version=version)
            if expected is not None and expected!=version:
                raise Conflict("Ticket version has changed. Refresh its source.")
            t={**ticket,"version":version,"tenant":self.tenant}
            worker=self.desk(snapshot)
            if operation:
                worker.operation=operation
                worker.model=FencedInference(self.model,lambda:self.checkpoint(ticket["id"],dict(
                    entry,status="inference_started",stage="choose_procedure_llm")))
            try:
                r=worker.solve(t)
            except LookupUnavailable as failure:
                waiting=dict(entry,status="waiting",stage=failure.stage,conversation=failure.conversation)
                self.checkpoint(ticket["id"],waiting)
                raise RecoveryPending(waiting) from failure
            candidate=snapshot["fixes"].get(r["candidate"])
            if candidate:
                candidate.update(tenant=self.tenant,version=version,expires_at=None,
                                 source_hash=source_hash(candidate))
            with self.commit_lock:
                serial,current=self.load()
                if current["versions"].get(k,1)!=version:
                    raise Conflict("Source version changed during resolution.")
                f=current["fixes"].get(r["reuse"])
                if r["reuse"] and (not f or not valid(current,f,t,self.tenant)):
                    raise Conflict("Memory expired or changed during resolution. Run the ticket again.")
                if candidate:
                    current["fixes"][r["candidate"]]=candidate
                r["reviewer"]=f["reviewer"] if f else None
                r["approval_event"]=f["approval_event"] if f else None
                r["memory"]=f["memory"] if f else None
                r["origin"]=f["origin"] if f else None
                r["expires_at"]=f["expires_at"] if f else None
                r["ms"]=round((time.perf_counter()-start)*1000,3)
                current["tickets"].append(r)
                event={k:r[k] for k in ("event","id","agent","device","alert","route","source","answer","version",
                                        "reviewer","approval_event","origin","reuse","candidate","memory","conversation",
                                        "expires_at","usage","steps","ms")}
                event["kind"]="decision"
                if operation:
                    current.get("recoveries",{}).pop(ticket["id"],None)
                    for item in (r,event):
                        item.update(operation=operation,resumed_by=resumed_by)
                if r.get("handoff"):
                    event["handoff"]=r["handoff"]
                self.store.commit(self.tenant,self.room,serial,current,[event],turn=worker.turn)
            self.deliver(worker.meko,worker.turn)
            return r

    def review(self,key,approve,reviewer,ttl=86400):
        if type(ttl)!=int or not 1<=ttl<=604800:
            raise ValueError("TTL must be 1–604800 seconds")
        with self.gate.enter(write=True):
            serial,state=self.load()
            f=state["fixes"][key]
            k=scope(f)
            if f["status"]!="pending":
                if f["status"]==("approved" if approve else "rejected"):
                    return f
                raise Conflict("The candidate already has a different review decision.")
            if approve and f["version"]!=state["versions"].get(k,1):
                raise Conflict("A newer source version superseded this candidate.")
            active=state["fixes"].get(state["active"].get(k))
            if approve and active and valid(state,active,f,self.tenant):
                raise Conflict("This scope already has a current approved fix.")
            def checkpoint():
                nonlocal serial
                if f["status"]=="pending" and f["memory"]:
                    self.store.commit(self.tenant,self.room,serial,state)
                    serial+=1
            if not f["memory"]:
                f["expires_at"]=(datetime.now(timezone.utc)+timedelta(seconds=ttl)).isoformat()
                f["intended_reviewer"]=reviewer
            elif f.get("intended_reviewer")!=reviewer:
                raise Conflict("Only the initiating reviewer may resume this approval.")
            if approve and datetime.fromisoformat(f["expires_at"])<=datetime.now(timezone.utc):
                raise Conflict("Candidate promotion expired. Resolve again.")
            # A persisted partial write can be resumed by inspecting its actual promoted record.
            desk=self.desk(state,checkpoint)
            resumed=False
            if approve and f["memory"]:
                args=dict(datapack_id=state["pack"],conversation_id=f["conversation"],agent_id=f["author"])
                page=desk.meko.call("memory_get_all",promoted=True,**args)
                import json
                for rec in page["promoted_memories"]:
                    if rec["id"]==f["memory"]:
                        p=json.loads(rec["data"])
                        resumed=(p.get("fix")==key and p.get("reviewer")==reviewer and p.get("source_hash")==f["source_hash"])
                        if not resumed:
                            raise Conflict("The remote approval differs from the pending review.")
                        break
            if resumed:
                f.update(status="approved",reviewer=reviewer,reviewed=now())
            else:
                desk.review(key,approve,reviewer)
            event=uuid.uuid4().hex
            f["approval_event"]=event
            if approve:
                state["active"][k]=key
            receipt={"event":event,"kind":f["status"],"fix":key,"reviewer":reviewer,
                     **{a:f[a] for a in ("source","source_hash","memory","version","expires_at","origin",
                                          "device","alert","answer","author","conversation")}}
            self.store.commit(self.tenant,self.room,serial,state,[receipt])
            return f

    def invalidate(self,key,operation,actor):
        if operation not in ("revoke","advance"):
            raise ValueError("Unknown policy operation")
        with self.gate.enter(write=True):
            serial,state=self.load()
            f=state["fixes"][key]
            k=scope(f)
            if state["active"].get(k)!=key:
                raise Conflict("This fix is no longer the active revision.")
            del state["active"][k]
            f["status"]="revoked" if operation=="revoke" else "superseded"
            if operation=="advance":
                state["versions"][k]=f["version"]+1
            ev={"event":uuid.uuid4().hex,"kind":f["status"],"fix":key,"reviewer":actor,
                "approval_event":f["approval_event"],"memory":f["memory"],"origin":f["origin"],
                "version":f["version"],"current_version":state["versions"].get(k,1)}
            f["invalidation_event"]=ev["event"]
            self.store.commit(self.tenant,self.room,serial,state,[ev])
            return ev

    def pair(self):
        room=Room(self.store,self.tenant,"pair-"+uuid.uuid4().hex,self.model)
        t=fixture("tickets")[0]
        cold=room.solve(t)
        if not cold["candidate"]:
            raise RuntimeError("Reference ticket needs a sourced answer before measurement")
        room.review(cold["candidate"],True,"synthetic-pair-reviewer")
        hit=room.solve({**t,"agent":"Jules"})
        if hit["route"]!="reuse" or hit["answer"]!=cold["answer"]:
            raise RuntimeError("The measured pair did not produce equivalent grounded answers")
        result={"at":now(),"ticket":t["id"],"cold":cold,"hit":hit}
        with self.gate.enter(write=True):
            serial,state=self.load()
            state["pairs"]=(state["pairs"]+[result])[-20:]
            self.store.commit(self.tenant,self.room,serial,state)
        return result

