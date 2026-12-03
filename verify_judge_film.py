"""Verify the five Harbor receipts and recalculate the film's separate benchmark cards."""
import argparse
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def verify_case(live):
    film = json.loads((ROOT / "evidence/judge-film/harbor-receipts.json").read_text(encoding="utf-8"))
    if live:
        from ledger import Ledger, digest
        db = Ledger(digest(str((ROOT / film["workspace"]).resolve()))[:32], read_only=True)
    events = {}
    for key, event in film["events"].items():
        r = film["receipts"][key]
        assert hashlib.sha256(r["canonical_json"].encode()).hexdigest() == r["sha256"]
        p = json.loads(r["canonical_json"])
        assert p["event"] == event and p["written_at"] == r["written_at"]
        assert p["tenant"] == film["tenant"] == "Harbor depot" and p["room"] == "desk"
        if live:
            actual = db.receipt(film["tenant"], event)
            assert actual["verified"] and all(r[k] == actual[k] for k in r)
        events[key] = p
    first, approval, hit, withdrawal, later = [events[k] for k in ("first","approval","reuse","withdrawal","after_withdrawal")]
    stamps = [datetime.fromisoformat(r["written_at"]) for r in (first,approval,hit,withdrawal,later)]
    assert stamps == sorted(stamps) and stamps[2] < datetime.fromisoformat(approval["expires_at"])
    assert len({p["datapack"] for p in events.values()}) == 1
    assert first["id"] == "T-101" and first["agent"] == approval["author"] == "Mara"
    assert first["candidate"] == approval["fix"] == hit["reuse"] == withdrawal["fix"] == film["fix"]
    assert approval["kind"] == "approved" and withdrawal["kind"] == "revoked"
    assert approval["reviewer"] == withdrawal["reviewer"] == "local-demo-reviewer"
    assert hit["approval_event"] == withdrawal["approval_event"] == approval["event"]
    assert hit["memory"] == approval["memory"] == withdrawal["memory"] == film["memory"]
    assert hit["id"] == later["id"] == "T-107" and hit["agent"] == later["agent"] == "Jules"
    assert hit["source"] == approval["source"] == first["source"] == "KB-12 §1"
    assert hit["answer"] == approval["answer"] == first["answer"]
    assert (first["route"],hit["route"],later["route"]) == ("manual","reuse","manual")
    assert not later["reuse"] and not later["approval_event"] and later["event"] != hit["event"]
    assert [(round(p["ms"]),p["usage"]["total_tokens"],len(p["steps"])) for p in (first,hit,later)] == [
        (695,98,7),(181,0,4),(613,98,7)]
    if live:
        serial,state = db.state(film["tenant"],"desk")
        ids = [r["event"] for r in state["tickets"] if r["route"]=="reuse" and r["reuse"]==film["fix"]]
        assert ids == [hit["event"]] and serial >= film["serial"]
    print("Verified five Harbor events and the withdrawal-to-decision link.")


def verify_benchmark():
    folder = ROOT / "evidence/promoted-10"
    with (folder / "tickets.jsonl").open(encoding="utf-8") as f:
        traces = [json.loads(line) for line in f]
    with (folder / "summary.csv").open(encoding="utf-8",newline="") as f:
        totals = {(r["mode"],r["cohort"]):r for r in csv.DictReader(f)}
    cross = 0
    for n in range(1,11):
        queue = lambda mode: [r for r in traces if r["round"]==n and r["mode"]==mode]
        left,right = queue("baseline"),queue("meko")
        assert len(left)==len(right)==32 and len({r["id"] for r in left})==32
        assert [(r["id"],r["agent"],r["message"]) for r in left] == [(r["id"],r["agent"],r["message"]) for r in right]
        writers = {r["candidate"]: r["agent"] for r in right if r["candidate"]}
        cross += sum(r["agent"]!=writers[r["reuse"]] for r in right if r["reuse"])
    assert cross==160
    for cohort,n in (("first",60),("repeat",240),("unknown",20)):
        for mode in ("baseline","meko"):
            rows=[r for r in traces if (r["mode"],r["cohort"])==(mode,cohort)]
            row=totals[mode,cohort]
            assert len(rows)==int(row["tickets"])==n
            assert abs(sum(r["ms"] for r in rows)-float(row["ms"]))<0.02
            assert sum(r["usage"]["total_tokens"] for r in rows)==int(row["tokens"])
            assert sum(len(r["steps"]) for r in rows)==int(row["steps"])
            assert sum(r["correct"] for r in rows)==int(row["correct"])
            if cohort=="unknown": assert all(r["route"]=="escalated" and r["correct"] for r in rows)
            if (mode,cohort)==("meko","repeat"): assert sum(bool(r["reuse"]) for r in rows)==210
            print(f"{mode:8} {cohort:7} {float(row['ms'])/1000:.2f} s, {row['tokens']} tokens, {row['steps']} steps, {row['correct']}/{n} correct")
    print(f"{cross} cross-agent reuses in the promoted-first arm.")


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--ysql",action="store_true",help="Compare canonical receipt bytes to the original local database")
    args=cli.parse_args()
    verify_case(args.ysql)
    verify_benchmark()
