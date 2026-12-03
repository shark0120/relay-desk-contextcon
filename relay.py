"""Relay Desk: supervised support decisions, grounded in versioned device runbooks."""
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from meko import ROOT, Meko, fixture

ESCALATE = {"action":"?", "source":"", "answer":"Escalate for specialist review."}

def now():
    return datetime.now(timezone.utc).isoformat()

def applies(card, t):
    return card["device"] == t["device"] and card["alert"] == t["alert"]

class Resolver:
    def __init__(self):
        from llama_cpp import Llama, LlamaGrammar
        self.model = Llama(model_path=os.getenv("RELAY_MODEL", str(ROOT / ".runtime/qwen.gguf")),
                           n_ctx=1024, n_threads=5, n_threads_batch=5, n_batch=512, seed=91, verbose=False)
        self.grammar = LlamaGrammar.from_string('root ::= [ABCDEX]', verbose=False)

    def choose(self, t, cards):
        listing = "\n".join(f"{c['device']} error {c['alert']} -> {c['action']}" for c in cards)
        prompt = (f"Customer report: {t['message']}\nUse this lookup table.\n{listing}\n"
                  f"Unlisted device or alert -> X\n"
                  f"Question: Which letter corresponds to {t['device']} error {t['alert']}?\nAnswer: ")
        self.model.reset()
        out = self.model(prompt, grammar=self.grammar, max_tokens=1, temperature=0, seed=91)
        return out["choices"][0]["text"].strip(), out["usage"]

class Desk:
    def __init__(self, path, model, mode, *, promoted_first=True):
        self.path = Path(path)
        self.model = model
        self.promoted_first = promoted_first
        self.meko = Meko() if mode == "meko" else None
        if self.path.exists():
            self.state = json.loads(self.path.read_text(encoding="utf-8"))
            if self.state["mode"] != mode:
                raise ValueError("Workspace backend mismatch")
        else:
            self.state = {"mode":mode,"pack":self.meko.provision() if self.meko else "",
                          "fixes":{}, "tickets":[]}
            self.save()
        self.manual = fixture("manual")
        self.specialist = fixture("specialist")

    def save(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def call(self, row, name, **args):
        row["steps"].append(name)
        start = time.perf_counter_ns()
        result = self.meko.call(name, **args)
        row.setdefault("mcp_ms", {})[name] = round((time.perf_counter_ns() - start) / 1e6, 3)
        return result

    def verified_fix(self, ticket, memory_id, text):
        try:
            payload = json.loads(text)
        except (TypeError, ValueError):
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("fix"), str):
            return None
        fix = self.state["fixes"].get(payload["fix"])
        if not fix or fix["status"] != "approved" or fix["memory"] != memory_id or not applies(fix, ticket):
            return None
        fields = ("device", "alert", "source", "answer", "origin", "author", "reviewer", "status")
        return fix if all(payload.get(k) == fix[k] for k in fields) else None

    def promoted_match(self, row, args):
        """An exact local scope selects candidates. Meko must still confirm the promotion."""
        candidates = [f for f in self.state["fixes"].values()
                      if f["status"] == "approved" and applies(f, row)]
        if not candidates:
            return None
        page = self.call(row, "memory_get_all", promoted=True, **args)
        for record in page["promoted_memories"]:
            fix = self.verified_fix(row, record["id"], record["data"])
            if not fix or record["agent_id"] != fix["author"] or record["conversation_id"] != fix["conversation"]:
                continue
            row["retrieved"].append({"memory": record["id"], "source": "promoted_memories"})
            return fix
        return None

    def abstention_card(self, ticket, manual):
        return None

    def handoff_basis(self, ticket):
        return None

    def solve(self, t, scripted_review=False):
        start = time.perf_counter_ns()
        row = {**t,"event":uuid.uuid4().hex,"time":now(),"steps":[],"usage":{"prompt_tokens":0,
               "completion_tokens":0,"total_tokens":0},"route":"manual","reuse":None,"candidate":None,
               "retrieved":[],"conversation":"","pack":self.state["pack"]}
        args = {"datapack_id":self.state["pack"], "agent_id":t["agent"]}
        card = None
        manual = self.manual
        handoff = self.handoff_basis(t)
        if self.meko:
            conv = self.call(row,"conversation_create", title=t["id"], **args)
            row["conversation"] = args["conversation_id"] = conv["id"]
            if self.promoted_first and not handoff:
                card = self.promoted_match(row, args)
                if card:
                    row.update(route="reuse", reuse=card["fix"])
        if self.meko and card is None and not handoff:
            found = self.call(row,"context_search",query=f"{t['device']} {t['alert']}. {t['message']}",
                              limit=8, **args)["results"]
            if found["knowledge_base"] is None:
                raise RuntimeError("Meko knowledge search unavailable")
            for hit in found["knowledge_base"]:
                meta = hit.get("metadata_filters") or {}
                rid = meta.get("memory_id")
                row["retrieved"].append({"chunk":hit["id"], "memory":rid, "score":hit.get("rerank_score")})
                if rid:
                    fix = self.verified_fix(t, rid, hit["chunk_text"])
                    if card is None and fix:
                        card = fix
                        row.update(route="reuse",reuse=fix["fix"])
                else:
                    try:
                        retrieved_manual = json.loads(hit["chunk_text"])
                    except ValueError:
                        continue
                    if retrieved_manual == self.manual:
                        manual = retrieved_manual
                        row["manual_chunk"] = hit["id"]
        if handoff:
            row.update(route="escalated", handoff=handoff)
            row["steps"].append("handoff_" + handoff["reason"])
        elif not card:
            if not row.get("manual_chunk"):
                row["steps"].append("open_runbook")
            row["steps"].append("choose_procedure_llm")
            action, row["usage"] = self.model.choose(t, manual)
            row["model_choice"] = action
            row["steps"].append("verify_applicability")
            card = next((c for c in manual if c["action"] == action and applies(c,t)),None)
            if action == "X" and card is None:
                card = self.abstention_card(t, manual)
                if card:
                    row["steps"].append("verify_unique_runbook_scope")
            if not card:
                row["steps"].append("consult_specialist_fixture")
                card = next((c for c in self.specialist if applies(c,t)),None)
                row["route"] = "specialist" if card else "escalated"
            if card and self.meko:
                key = uuid.uuid4().hex
                self.state["fixes"][key] = {**card,"fix":key,"origin":t["id"],"author":t["agent"],
                    "conversation":row["conversation"],"status":"pending","reviewer":None,"reviewed":None,
                    "memory":None}
                row["candidate"] = key
                row["steps"].append("queue_for_review")
        row.update({k:(card or ESCALATE)[k] for k in ("answer","action","source")})
        if handoff:
            row["answer"] = ("Refer to a specialist. The customer reports that the documented procedure failed."
                             if handoff["reason"] == "prior_attempt" else
                             "Refer to a specialist to determine which documented procedure applies.")
        if self.meko:
            self.call(row,"conversation_add_message",input=f"{t['device']} / {t['alert']}: {t['message']}",
                      output=row["answer"],seed=row["event"],metadata={"route":row["route"],
                      "source":row["source"],"reused_fix":row["reuse"] or ""},**args)
        row["steps"].append("record_resolution")
        self.state["tickets"].append(row)
        self.save()
        if scripted_review and row["candidate"]:
            self.review(row["candidate"], True, "synthetic-review-policy")
        row["ms"] = round((time.perf_counter_ns()-start)/1e6,3)
        self.save()
        return row

    def review(self, key, approve, reviewer):
        fix = self.state["fixes"][key]
        if fix["status"] in ("approved","rejected"):
            return fix
        row = next(r for r in self.state["tickets"] if r["candidate"] == key)
        args = dict(agent_id=fix["author"],conversation_id=fix["conversation"],datapack_id=self.state["pack"])
        if approve:
            if not any(applies(c,fix) and c["answer"]==fix["answer"] and c["source"]==fix["source"]
                       for c in self.manual+self.specialist):
                raise ValueError("Source mismatch")
            if not fix["memory"]:
                payload = {k:fix[k] for k in ("fix","device","alert","answer","source","origin","author")}
                payload.update(status="approved",reviewer=reviewer)
                write = self.call(row,"memory_add",text=json.dumps(payload,ensure_ascii=False),**args)
                fix["memory"] = write["results"][0]["id"]
                self.save()
            promoted = self.call(row,"memory_promote",memory_ids=[fix["memory"]],**args)
            if fix["memory"] not in promoted["inserted_ids"] + promoted["updated_ids"]:
                raise RuntimeError("Meko did not confirm promotion")
        fix.update(status="approved" if approve else "rejected", reviewer=reviewer,reviewed=now())
        self.save()
        return fix


