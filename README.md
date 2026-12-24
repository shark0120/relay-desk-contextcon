# Relay Desk

**Yugabyte ContextCon · Never Solve It Twice · submission v1.0.1**

Mara solves a synthetic label-alignment ticket. A reviewer approves the sourced procedure. Jules retrieves it for another report from the same tenant. When the reviewer withdraws that revision, the next investigation starts fresh and the supervisor can trace each earlier reuse.

[English film, 2:30](https://drive.google.com/file/d/1T7yDbGw63VkAc2a5ZQUZlvZ0UMBnP3i-/view) · [Presentation](docs/Relay-Desk-presentation.pdf) · [Architecture](docs/architecture.svg)

## Try the browser viewer

Open `docs/index.html` locally or serve the release from localhost and open `/docs/`. **Work the queue** steps through all 32 recorded tickets under three lookup methods. Select one of the five recorded events. **Verify stored SHA-256** recomputes the digest over the exact UTF-8 receipt in your browser. This interactive viewer works against exported synthetic receipts. The live queue below executes Meko, inference, review and YSQL commits.

## Reproduce on Windows x64

Install Python 3.12 and enable WSL 1. Allow about 10 GB free. Open PowerShell in this source tree and run the following commands. Setup downloads checksum-pinned Meko, YugabyteDB, Ubuntu and model assets into `.runtime`. The dedicated distro is named `ContextCon-Meko-09`. Use a clean host or the original prepared install for this bootstrap.

```powershell
.\setup.ps1
.\start.ps1 -Port 8773 -Workspace .runtime/relay-judges
```

Open http://127.0.0.1:8773 locally. In **Ticket queue**, resolve T-101 as its assigned agent, approve its fix, then resolve T-107. Open **Audit decision** for the incoming ticket and its approval. In **Fix library**, withdraw the fix, then inspect version history. **Live comparison** runs a fresh cold case and an approved-memory hit. The console binds to loopback. This demo uses named synthetic agents and one server process per workspace.

## Where records live

Meko Local 1.20261126.1 uses SQLite and sqlite-vec for conversations, per-tenant datapacks, indexed manuals and promoted learnings. Relay calls its MCP endpoint on port 17777. Local YugabyteDB 2.18.0.0 serves YSQL on port 15433 for policy state, decisions, approval receipts and pending conversation delivery. The database supplies the receipt write time. Qwen2.5-0.5B-Instruct runs locally on a miss. The browser shows the actual storage backend for each exported receipt.

## Audit the evaluation

```powershell
python -B -S verify_judge_film.py
python -B -S verify_retrieval.py evidence/promoted-10
python -B -S build_replay.py
.runtime/venv/Scripts/python.exe -B benchmark.py --rounds 10 --compare-retrieval --out .runtime/my-study
```

The first two commands need standard Python only. The second regenerates `rounds.csv` from the individual traces. The third rebuilds the ticket replay in `docs/index.html` from the same traces. The fourth is a fresh run against Meko Local and the pinned model. Each historical arm used 32 synthetic tickets × 10 rounds. Compared with no memory, promoted-first Meko used 2,920 versus 23,460 model tokens on 240 repeat observations. It took 16.41 versus 65.32 seconds and used 1,070 versus 1,050 steps. First occurrences were slower with Meko.

The time saving depends on lookup order. A third arm ran a Meko context search before checking promoted fixes. Its repeats used the same 2,920 tokens but took 68.51 seconds, slightly longer than no memory, and its full run took 106.03 versus 87.11 seconds. The faster arm first checks approved fixes for the exact device and alert. Decisions were identical in every round, so ten rounds describe timing rather than ten independent samples. `relay.py` has changed since this run; the source hashes recorded in `config.json` identify the version that was measured.

The receipt walkthrough and this benchmark have separate workspaces and timing boundaries. [Per-ticket observations](evidence/promoted-10/tickets.jsonl) · [All cohorts](evidence/promoted-10/summary.csv)

Original Relay Desk code, documentation and synthetic examples are released under the root MIT license. External dependencies retain their upstream terms and are downloaded separately. [Upstream projects](NOTICE.md). Codex assisted software, tests, fixtures and copy. The film uses synthetic English narration over real local interactions.
