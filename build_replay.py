"""Embed round 1 of the recorded benchmark in docs/index.html. Standard Python only."""
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).parent
PAGE = ROOT / "docs" / "index.html"
MARK = re.compile(r'(<script type="application/json" id="replay">).*?(</script>)', re.S)

def rows():
    traces = [json.loads(line) for line in (ROOT / "evidence/promoted-10/tickets.jsonl").read_text(encoding="utf-8").splitlines()]
    traces = [r for r in traces if r["round"] == 1]
    out = {}
    for mode in ("baseline", "meko-semantic", "meko"):
        arm = [r for r in traces if r["mode"] == mode]
        learned = {r["candidate"]: r for r in arm if r["candidate"]}
        out[mode] = [dict(id=r["id"], message=r["message"], agent=r["agent"], route=r["route"], answer=r["answer"],
                          source=r["source"], ms=round(r["ms"], 1), tokens=r["usage"]["total_tokens"],
                          steps=len(r["steps"]), correct=r["correct"],
                          learned=[learned[r["reuse"]]["id"], learned[r["reuse"]]["agent"]] if r["reuse"] else None)
                     for r in arm]
    return out

if __name__ == "__main__":
    page = PAGE.read_bytes().decode("utf-8")
    data = json.dumps(rows(), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    page, n = MARK.subn(lambda m: m[1] + data + m[2], page)
    if n != 1:
        raise SystemExit("Replay block not found")
    PAGE.write_bytes(page.encode("utf-8"))
    print("Embedded", {k: len(v) for k, v in rows().items()})
