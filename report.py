"""Recalculate each comparison from raw ticket events and render a standalone SVG."""
import csv
import json
import math
import statistics
from pathlib import Path
from html import escape
ROOT = Path(__file__).resolve().parent

def fixture(name):
    return json.loads((ROOT/"data"/(name+".json")).read_text(encoding="utf-8-sig"))

def aggregate(rows):
    durations = sorted(r["ms"] for r in rows)
    prompts = sum(r["usage"]["prompt_tokens"] for r in rows)
    outputs = sum(r["usage"]["completion_tokens"] for r in rows)
    return dict(tickets=len(rows), steps=sum(map(len,(r["steps"] for r in rows))),
                prompt=prompts, output=outputs, tokens=prompts+outputs,
                llm_calls=sum(r["usage"]["prompt_tokens"]>0 for r in rows),
                ms=round(sum(durations),2), median_ms=round(statistics.median(durations),2),
                p95_ms=durations[math.ceil(.95*len(rows))-1], correct=sum(r["correct"] for r in rows),
                reuse=sum(bool(r["reuse"]) for r in rows))

def report():
    folder=ROOT/"evidence/paired-10"
    rows=[json.loads(s) for s in (folder/"tickets.jsonl").read_text(encoding="utf-8").splitlines()]
    gold=fixture("gold")
    tickets=fixture("tickets")
    summary=list(csv.DictReader((folder/"summary.csv").read_text(encoding="utf-8").splitlines()))
    for n in range(1,11):
        for arm in ("baseline","meko"):
            sub=[r for r in rows if r["round"]==n and r["mode"]==arm]
            assert [{k:r[k] for k in t} for t,r in zip(tickets,sub,strict=True)]==tickets
            for r in sub:
                g=gold[r["id"]]
                assert r["correct"]==all(r[k]==g[k] for k in ("action","source","answer"))
                assert r["cohort"]==g["cohort"]
                assert r["usage"]["total_tokens"]==r["usage"]["prompt_tokens"]+r["usage"]["completion_tokens"]
                if r["reuse"]:
                    assert r["origin"]["status"]=="approved"
                    assert any(hit["memory"]==r["origin"]["memory"] for hit in r["retrieved"])
    for s in summary:
        groups=[r for r in rows if r["mode"]==s["mode"] and (s["cohort"]=="all" or r["cohort"]==s["cohort"])]
        assert all(float(s[k])==v for k,v in aggregate(groups).items())
    engine_calls = [json.loads(line) for line in (folder/"meko-round-01-calls.jsonl").read_text(encoding="utf-8").splitlines()]
    first_live = [r for r in rows if r["round"] == 1 and r["mode"] == "meko"]
    for row in first_live:
        calls = [c["tool"] for c in engine_calls if c["ok"] and c["conversation_id"] == row["conversation"]]
        for tool in ("context_search", "conversation_add_message", "memory_add", "memory_promote"):
            assert calls.count(tool) == row["steps"].count(tool)
    figures=[]
    def txt(x,y,s,size=19,color="#173c37",weight="normal",font="Segoe UI,Arial,sans-serif"):
        figures.append(f'<text x="{x}" y="{y}" fill="{color}" font-family="{font}" font-size="{size}" font-weight="{weight}">{escape(str(s))}</text>')
    def rect(x,y,w,h,fill):
        figures.append(f'<rect x="{x}" y="{y}" width="{w:.2f}" height="{h}" fill="{fill}"/>')
    rect(0,0,1320,810,"#f5f5ef")
    txt(42,57,"What changed when agents shared approved fixes?",38,font="Georgia,serif")
    txt(44,96,"32 synthetic tickets × 10 paired rounds    /    each arm started with the same manual and an empty history",19)
    colors=["#63757c","#267354"]
    for i,label in enumerate(["Baseline","Meko Local"]):
        rect(45+i*152,118,16,13,colors[i]);txt(68+i*152,131,label,16)
    for x,label in [(43,"Ticket cohort"),(300,"Exact correctness"),(565,"LLM tokens / ticket"),(830,"Mean latency / ticket"),(1090,"Total steps")]:
        txt(x,183,label,18,weight="bold")
    for i,(g,title) in enumerate([("all","All tickets"),("first","First occurrence"),("repeat","Repeated issue"),("unknown","Unknown scope")]):
        y=205+i*122
        rect(42,y,1237,1,"#c7d0c6")
        group=[next(s for s in summary if s["mode"]==mode and s["cohort"]==g) for mode in ("baseline","meko")]
        txt(43,y+41,title,23,font="Georgia,serif")
        txt(43,y+70,f'{group[0]["tickets"]} tickets / arm',16,"#526a60")
        for b,s in enumerate(group):
            n=int(s["tickets"]); line=y+33+b*37
            for x,value,scale,fmt in [(300,int(s["correct"])/n,1,f'{int(s["correct"])/n:.2%}'),
                    (565,int(s["tokens"])/n,112,f'{int(s["tokens"])/n:.1f}'),
                    (830,float(s["ms"])/n,650,f'{float(s["ms"])/n:.0f} ms')]:
                rect(x,line-7,130,7,"#dfe5db");rect(x,line-7,130*value/scale,7,colors[b]);txt(x+139,line,fmt,17,colors[b],weight="bold")
            txt(1090,line,f'{int(s["steps"]):,}',18,colors[b],weight="bold")
    rect(42,699,1237,1,"#c7d0c6")
    txt(43,729,"Exact match requires the procedure, customer answer and source. Unknown tickets pass when escalated.",17)
    txt(43,758,"Latency includes retrieval, inference, synthetic approval and journal writes. Model load and datapack setup precede timing.",17)
    txt(43,787,"Meko Local 1.20261126.1   /   Qwen2.5 0.5B Q4_K_M   /   CPU, 5 threads   /   measured local workflow",15,"#526a60")
    (ROOT/"docs/comparison.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1320" height="810" viewBox="0 0 1320 810" role="img"><title>Baseline and Meko Local, paired benchmark</title>'+''.join(figures)+'</svg>',encoding="utf-8")
    print(f"{len(rows)} ticket traces and {len(summary)} aggregates verified.")

if __name__=="__main__":
    report()



