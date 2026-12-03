"""Paired cold-datapack experiment; the evaluator alone opens the answer key."""
import argparse
import csv
import hashlib
import json
import platform
import statistics
import uuid
from pathlib import Path
from relay import Desk, Resolver, now
from meko import ROOT, fixture

def aggregate(rows):
    marks = sorted(r["ms"] for r in rows)
    return {"tickets":len(rows),"steps":sum(len(r["steps"]) for r in rows),
            "prompt":sum(r["usage"]["prompt_tokens"] for r in rows),
            "output":sum(r["usage"]["completion_tokens"] for r in rows),
            "tokens":sum(r["usage"]["total_tokens"] for r in rows),
            "llm_calls":sum("choose_procedure_llm" in r["steps"] for r in rows),
            "ms":round(sum(marks),2),"median_ms":round(statistics.median(marks),2),
            "p95_ms":marks[(95*len(marks)+99)//100-1],
            "correct":sum(r["correct"] for r in rows),"reuse":sum(r["route"]=="reuse" for r in rows)}

def run(folder, rounds, compare_retrieval=False):
    if rounds < 1:
        raise ValueError("At least one pair required")
    folder.mkdir(parents=True,exist_ok=False)
    tickets, gold = fixture("tickets"), fixture("gold")
    arms = ("baseline", "meko-semantic", "meko") if compare_retrieval else ("baseline", "meko")
    config = {"started":now(),"rounds":rounds,"python":platform.python_version(),"platform":platform.platform(),
              "model":"Qwen2.5-0.5B-Instruct Q4_K_M","llama_cpp_python":"0.3.19",
              "fixture_sha256":hashlib.sha256((ROOT/"data/tickets.json").read_bytes()).hexdigest(),
              "arms":arms, "arm_order":[], "source_sha256":{
                  name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
                  for name in ("relay.py","meko.py","benchmark.py","data/manual.json","data/specialist.json","data/gold.json")}}
    (folder/"config.json").write_text(json.dumps(config,indent=2))
    model = Resolver()
    scratch = ROOT/".runtime"/"experiments"/uuid.uuid4().hex
    all_rows = []
    with (folder/"tickets.jsonl").open("w",encoding="utf-8") as log:
        for n in range(1,rounds+1):
            # Rotate the baseline position; alternate the two Meko arms within pairs.
            order = list(arms if n%2 else reversed(arms))
            if compare_retrieval:
                order.remove("baseline")
                order.insert((n-1)%3, "baseline")
            config["arm_order"].append(order)
            for mode in order:
                desk = Desk(scratch/f"{n}-{mode}.json",model,"baseline" if mode=="baseline" else "meko",
                            promoted_first=mode!="meko-semantic")
                for t in tickets:
                    row = desk.solve(t,scripted_review=True)
                    g = gold[t["id"]]
                    if row["reuse"]:
                        f = desk.state["fixes"][row["reuse"]]
                        row["origin"] = {k:f[k] for k in ("origin","author","memory","reviewer","status")}
                    row.update(round=n,mode=mode,cohort=g["cohort"],
                        correct=all(row[k]==g[k] for k in ("action","answer","source")))
                    log.write(json.dumps(row,ensure_ascii=False)+"\n")
                    all_rows.append(row)
                log.flush()
                if compare_retrieval and desk.meko:
                    export_calls(desk, folder, n, mode)
                print(n,mode,aggregate(all_rows[-len(tickets):]),flush=True)
    summary=[]
    (folder/"config.json").write_text(json.dumps(config,indent=2))
    for mode in arms:
        arm=[r for r in all_rows if r["mode"]==mode]
        for group in ("all","first","repeat","unknown"):
            summary.append(dict(mode=mode,cohort=group,**aggregate([r for r in arm if group=="all" or r["cohort"]==group])))
    with (folder/"summary.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=summary[0].keys());w.writeheader();w.writerows(summary)

def export_calls(desk, folder, round_id, mode):
    import io
    import zipfile
    m = desk.meko
    url = m.url.rsplit("/mcp",1)[0] + "/api/v1/datapacks/" + desk.state["pack"] + "/export"
    response = m.http.get(url, timeout=60)
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        calls = z.read("call_log.jsonl")
    path = folder/"native"/f"{round_id:02d}-{mode}.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(calls)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--rounds",type=int,default=10)
    p.add_argument("--compare-retrieval", action="store_true",
                   help="Add semantic-only Meko as a contemporaneous control and export native calls")
    p.add_argument("--out",type=Path,required=True,help="New directory for immutable evidence")
    a=p.parse_args()
    run(a.out,a.rounds,a.compare_retrieval)

