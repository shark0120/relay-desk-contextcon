"""Validate the three-arm experiment from application events and native Meko call exports."""
import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from report import ROOT, aggregate, fixture

ARMS = ("baseline", "meko-semantic", "meko")
LABELS = ("No Meko", "Meko · semantic first", "Meko · promoted first")
COHORTS = ("all", "first", "repeat", "unknown")

def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

def capture_state(folder):
    """Capture the native promotion state after timing. Raw embeddings are excluded."""
    import io
    import zipfile
    from meko import Meko
    m = Meko()
    packs = sorted({r["pack"] for r in records(folder/"tickets.jsonl") if r["pack"]})
    states = {}
    for pack in packs:
        url = m.url.rsplit("/mcp",1)[0] + "/api/v1/datapacks/" + pack + "/export"
        response = m.http.get(url,timeout=45)
        response.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            assert json.loads(z.read("datapack.json"))["datapack"]["id"] == pack
            raw = [json.loads(line) for line in z.read("collective_memories.jsonl").splitlines()]
        states[pack] = [{k:r[k] for k in ("id","agent_id","conversation_id","promoted_at","text")} for r in raw]
    with (folder/"promoted-state.json").open("x",encoding="utf-8") as out:
        json.dump(states,out,ensure_ascii=False,indent=2)

def check_state(part, state, gold):
    actual = Counter()
    expected = {(r["device"],r["alert"],gold[r["id"]]["source"],gold[r["id"]]["answer"])
                for r in part if gold[r["id"]]["action"]!="?"}
    origins = {r["id"]:r for r in part}
    memories = {}
    for record in state:
        p = json.loads(record["text"])
        t = origins[p["origin"]]
        assert t["candidate"] == p["fix"] and t["conversation"] == record["conversation_id"]
        assert record["agent_id"] == p["author"] == t["agent"]
        assert p["status"]=="approved" and p["reviewer"]=="synthetic-review-policy"
        assert (t["device"],t["alert"],t["answer"],t["source"]) == (p["device"],p["alert"],p["answer"],p["source"])
        actual[p["device"],p["alert"],p["source"],p["answer"]]+=1
        memories[record["id"]]=p
    assert actual == Counter(expected)
    for r in part:
        if r["reuse"]:
            p = memories[r["origin"]["memory"]]
            assert p["fix"] == r["reuse"] and p["origin"] == r["origin"]["origin"]
            assert (r["device"],r["alert"],r["answer"],r["source"]) == (p["device"],p["alert"],p["answer"],p["source"])

def check(folder):
    config = json.loads((folder/"config.json").read_text(encoding="utf-8"))
    tickets, gold = fixture("tickets"), fixture("gold")
    states = json.loads((folder/"promoted-state.json").read_text(encoding="utf-8"))
    assert config["fixture_sha256"] == hashlib.sha256((ROOT/"data/tickets.json").read_bytes()).hexdigest()
    assert list(ARMS) == config["arms"]
    groups = defaultdict(list)
    rows = records(folder/"tickets.jsonl")
    for r in rows:
        groups[r["round"], r["mode"]].append(r)
    assert len(groups) == config["rounds"] * len(ARMS)
    assert list(groups) == [(i,a) for i,order in enumerate(config["arm_order"],1) for a in order]
    packs = set()
    for (n,arm), part in groups.items():
        assert [{k:r[k] for k in t} for r,t in zip(part,tickets,strict=True)] == tickets
        native = defaultdict(Counter)
        if arm != "baseline":
            pack = part[0]["pack"]
            assert pack and pack not in packs and all(r["pack"]==pack for r in part)
            packs.add(pack)
            check_state(part, states[pack], gold)
            for c in records(folder/"native"/f"{n:02d}-{arm}.jsonl"):
                assert c["ok"]
                native[c["conversation_id"]][c["tool"]] += 1
        for r in part:
            g = gold[r["id"]]
            assert r["correct"] == all(g[k]==r[k] for k in ("action","answer","source"))
            assert g["cohort"] == r["cohort"]
            u = r["usage"]
            assert u["total_tokens"] == u["prompt_tokens"] + u["completion_tokens"]
            if arm != "baseline":
                for name in ("context_search","conversation_add_message","memory_add","memory_promote","memory_get_all"):
                    assert r["steps"].count(name)==native[r["conversation"]][name], (n,arm,r["id"],name)
            if r["reuse"]:
                assert r["origin"]["status"]=="approved" and u["total_tokens"]==0
                assert any(h["memory"]==r["origin"]["memory"] for h in r["retrieved"])
    with (folder/"summary.csv").open(encoding="utf-8", newline="") as f:
        summary=list(csv.DictReader(f))
    assert {(s["mode"],s["cohort"]) for s in summary} == {(a,c) for a in ARMS for c in COHORTS}
    assert len(summary)==len(ARMS)*len(COHORTS)
    for s in summary:
        subset=[r for r in rows if r["mode"]==s["mode"] and (s["cohort"]=="all" or s["cohort"]==r["cohort"])]
        assert all(v==float(s[k]) for k,v in aggregate(subset).items())
    assert packs == set(states)
    print(f"Verified {len(rows)} traces, {len(packs)} Meko final states, {sum(map(len,states.values()))} promotions and {len(summary)} summary rows.")
    decision_fields = ("action","answer","source","route","usage")
    pairs = [(old,new) for n in range(1,config["rounds"]+1)
             for old,new in zip(groups[n,"meko-semantic"],groups[n,"meko"],strict=True)]
    equal = sum(all(old[k]==new[k] for k in decision_fields) for old,new in pairs)
    print(f"{equal}/{len(pairs)} paired Meko tickets had identical decisions, routes and inference usage.")
    with (folder/"rounds.csv").open("w", encoding="utf-8", newline="") as out:
        w=csv.writer(out); w.writerow(["round","mode","ms","repeat_ms","correct","tokens","steps"])
        for (n,arm),part in groups.items():
            a=aggregate(part)
            w.writerow([n,arm,a["ms"],round(sum(r["ms"] for r in part if r["cohort"]=="repeat"),3),
                        a["correct"],a["tokens"],a["steps"]])
    return {(s["mode"],s["cohort"]):s for s in summary}

def figure(summary, path):
    svg=['<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="740" viewBox="0 0 1280 740" role="img"><title>Paired retrieval experiment, mean ticket latency and exact correctness</title>',
         '<rect width="1280" height="740" fill="#f5f5ef"/>']
    def text(x,y,value,size=20,color="#193c36",family="Segoe UI,Arial,sans-serif"):
        svg.append(f'<text x="{x}" y="{y}" fill="{color}" font-family="{family}" font-size="{size}">{value}</text>')
    text(40,55,"An approved repeat can skip semantic search",40,family="Georgia,serif")
    text(40,91,"Same 32 synthetic tickets × 10 rounds per arm   /   Qwen 0.5B on CPU   /   fresh Meko Local datapacks",19)
    colors=("#758389","#527397","#187551")
    for i,label in enumerate(LABELS):
        x=40+i*270
        svg.append(f'<rect x="{x}" y="119" width="15" height="12" fill="{colors[i]}"/>')
        text(x+23,131,label,17)
    for x,s in ((40,"Cohort"),(245,"Mean latency / ticket"),(725,"Exact answers"),(944,"LLM tokens"),(1125,"Steps")):
        text(x,178,s,19)
    maximum=max(float(s["ms"])/int(s["tickets"]) for s in summary.values())
    for j,(cohort,name) in enumerate(zip(COHORTS,("All tickets","First occurrence","Repeated issue","Unknown scope"))):
        y=195+117*j
        svg.append(f'<path d="M40 {y}H1240" stroke="#bbc9bc"/>')
        text(40,y+43,name,22,family="Georgia,serif")
        for i,arm in enumerate(ARMS):
            s=summary[arm,cohort]
            ms=float(s["ms"])/int(s["tickets"])
            b=y+22+30*i
            width=300*ms/maximum
            svg.append(f'<rect x="246" y="{b-8}" width="{width:.2f}" height="8" fill="{colors[i]}"/>')
            for x,v in ((564,f"{ms:.1f} ms"),(725,f"{s['correct']} / {s['tickets']}"),
                        (944,f"{int(s['tokens']):,}"),(1125,f"{int(s['steps']):,}")):
                text(x,b,v,17,colors[i])
    text(40,691,"Quality requires matching action, answer and source. Timings include retrieval, inference, journal writes and scripted approval.",17)
    text(40,719,"Each round alternates the two Meko policies. The no-Meko arm rotates position. Times apply to this local fixture and hardware.",16)
    path.write_text("".join(svg)+"</svg>",encoding="utf-8")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("folder",type=Path,nargs="?",default=ROOT/"evidence/promoted-10")
    p.add_argument("--figure",type=Path,help="Optional chart output")
    p.add_argument("--capture-state",action="store_true",help="Fetch a new native end-state snapshot using Meko Local")
    a=p.parse_args()
    if a.capture_state:
        capture_state(a.folder)
    summary=check(a.folder)
    if a.figure:
        figure(summary,a.figure)

