"""Grade new calls, draft conversion batches, approve or reject them, and log everything.

This is the only code that writes anything, and it writes only to data/ops.db
and outputs/drafts|approved/. The grading lab (evals.db) and the analytics
database stay untouched.

Who can do what:
  grade_new_calls, draft_batch  -> exposed to Claude as MCP tools
  approve_batch, reject_batch   -> NOT exposed to Claude. Only approve.py, run
                                   by a person in a terminal, calls them.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# Overridable with environment variables, so the agent tests can run against a throwaway copy.
OPS_DB = Path(os.environ.get("MCE_OPS_DB") or REPO / "data" / "ops.db")
INBOX = Path(os.environ.get("MCE_INBOX") or REPO / "inbox")
_OUTPUTS = Path(os.environ.get("MCE_OUTPUTS") or REPO / "outputs")
DRAFTS = _OUTPUTS / "drafts"
APPROVED = _OUTPUTS / "approved"
JUDGE_MODEL = "claude-haiku-5-5"

sys.path.insert(0, str(REPO))
from report import CONVERSION_NAME, CONVERSION_VALUE   # noqa: E402  one source of truth

SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox_calls (
  call_id TEXT PRIMARY KEY, source_file TEXT, call_json TEXT NOT NULL, received_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS new_results (
  call_id TEXT NOT NULL REFERENCES inbox_calls(call_id), check_id TEXT NOT NULL,
  verdict TEXT NOT NULL, confidence TEXT, graded_by TEXT, evidence TEXT,
  model TEXT, graded_at TEXT, PRIMARY KEY (call_id, check_id));
CREATE TABLE IF NOT EXISTS batches (
  batch_id TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'rejected')),
  created_at TEXT NOT NULL, decided_at TEXT, decided_by TEXT, note TEXT,
  n_conversions INTEGER NOT NULL, total_value REAL NOT NULL,
  draft_file TEXT NOT NULL, sha256 TEXT NOT NULL, approved_file TEXT);
CREATE TABLE IF NOT EXISTS batch_items (
  batch_id TEXT NOT NULL REFERENCES batches(batch_id), call_id TEXT NOT NULL,
  click_id TEXT NOT NULL, conversion_time TEXT NOT NULL, value REAL NOT NULL,
  PRIMARY KEY (batch_id, call_id));
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL,
  action TEXT NOT NULL, details TEXT, outcome TEXT NOT NULL);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    db = sqlite3.connect(path or OPS_DB)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


def audit(db, actor, action, details, outcome):
    db.execute("INSERT INTO audit_log (at, actor, action, details, outcome) VALUES (?,?,?,?,?)",
               (now(), actor, action, json.dumps(details, default=str), outcome))
    db.commit()


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------- grading

def project1_grader():
    """Grade one call with Project 1's grader (judge-v2 on Haiku). Returns a list of
    (check_id, verdict, confidence, evidence, graded_by)."""
    from anthropic import Anthropic
    from dotenv import load_dotenv
    import grade

    os.chdir(REPO)                      # grade.py reads its files relative to the repo
    load_dotenv(REPO / ".env")          # Claude Desktop doesn't pass your shell's variables
    grade.MODEL = JUDGE_MODEL
    rubric, _, zips, plans, plan_sheet_text, _ = grade.load_inputs()
    llm_checks = [c for c in rubric["checks"] if c["id"] not in grade.CODE_GRADERS]
    llm_ids = [c["id"] for c in llm_checks]
    order = [c["id"] for c in rubric["checks"]]
    system = grade.build_system_prompt(llm_checks, plan_sheet_text)
    client = Anthropic()

    def grade_one(call):
        judged = grade.judge_call(client, system, call, llm_ids)
        return grade.verdicts_for(call["call_id"], judged, order, zips, plans)
    return grade_one


def grade_new_calls(db, inbox=None, grader=None, workers=6):
    """Pick up every call in inbox/*.jsonl, and grade the ones not graded yet."""
    received = 0
    for f in sorted(Path(inbox or INBOX).glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            call = json.loads(line)
            cur = db.execute("INSERT OR IGNORE INTO inbox_calls VALUES (?,?,?,?)",
                             (call["call_id"], f.name, line, now()))
            received += cur.rowcount
    db.commit()

    todo = [json.loads(j) for (j,) in db.execute(
        "SELECT call_json FROM inbox_calls WHERE call_id NOT IN (SELECT call_id FROM new_results) "
        "ORDER BY call_id")]
    if todo:
        grader = grader or project1_grader()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            graded = list(pool.map(grader, todo))
        stamp = now()
        for call, verdicts in zip(todo, graded):
            db.executemany("INSERT OR REPLACE INTO new_results VALUES (?,?,?,?,?,?,?,?)",
                           [(call["call_id"], c, v, conf, by, ev, JUDGE_MODEL, stamp)
                            for c, v, conf, ev, by in verdicts])
        db.commit()

    summary = call_summaries(db, [c["call_id"] for c in todo])
    return {"new_calls_received": received, "graded_now": len(todo),
            "qualified": sum(s["qualified"] for s in summary),
            "unclear": sum(s["unclear"] > 0 for s in summary),
            "calls": summary}


def call_summaries(db, call_ids):
    if not call_ids:
        return []
    marks = ",".join("?" * len(call_ids))
    rows = db.execute(f"""
        SELECT call_id,
               SUM(check_id IN ('Q1','Q2','Q3') AND verdict = 'pass') = 3 AS qualified,
               SUM(verdict = 'unclear') AS unclear,
               GROUP_CONCAT(CASE WHEN verdict = 'fail' THEN check_id END) AS failed_checks
        FROM new_results WHERE call_id IN ({marks}) GROUP BY call_id ORDER BY call_id""", call_ids)
    return [{"call_id": r[0], "qualified": bool(r[1]), "unclear": r[2], "failed_checks": r[3] or ""}
            for r in rows]


# ---------------------------------------------------------------- drafting

def draft_batch(db, drafts=None):
    """Draft one conversion batch from qualified, fully graded calls that aren't in a
    draft or approved batch yet. If a draft is already waiting, return it instead."""
    open_draft = db.execute("SELECT batch_id FROM batches WHERE status = 'draft'").fetchone()
    if open_draft:
        return batch_info(db, open_draft[0]) | {"note": "A draft is already waiting for approval."}

    rows = db.execute("""
        SELECT i.call_id, i.call_json FROM inbox_calls i
        JOIN new_results r ON r.call_id = i.call_id
        WHERE i.call_id NOT IN (SELECT bi.call_id FROM batch_items bi
                                JOIN batches b ON b.batch_id = bi.batch_id
                                WHERE b.status IN ('draft', 'approved'))
        GROUP BY i.call_id
        HAVING SUM(r.check_id IN ('Q1','Q2','Q3') AND r.verdict = 'pass') = 3
           AND SUM(r.verdict = 'unclear') = 0
        ORDER BY i.call_id""").fetchall()
    if not rows:
        return {"batch_id": None, "note": "No qualified calls waiting. Run grade_new_calls first."}

    (n_batches,) = db.execute("SELECT COUNT(*) FROM batches").fetchone()
    batch_id = f"B-{n_batches + 1:04d}"
    items = []
    for call_id, raw in rows:
        call = json.loads(raw)
        if not (call["click_id"].startswith("TEST-") and call["click_id"].endswith("-synthetic")):
            raise ValueError(f"Refusing non-synthetic click ID on {call_id}: {call['click_id']}")
        ended = datetime.strptime(call["started_at"], "%Y-%m-%dT%H:%M:%SZ") + timedelta(seconds=call["duration_sec"])
        items.append((call_id, call["click_id"], ended.strftime("%Y-%m-%d %H:%M:%S+00:00"), CONVERSION_VALUE))

    drafts = Path(drafts or DRAFTS)
    drafts.mkdir(parents=True, exist_ok=True)
    path = drafts / f"{batch_id}_SYNTHETIC.csv"
    lines = ["Google Click ID,Conversion Name,Conversion Time,Conversion Value,Conversion Currency"]
    lines += [f"{click},{CONVERSION_NAME},{t},{v},USD" for _, click, t, v in items]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    db.execute("INSERT INTO batches (batch_id, status, created_at, n_conversions, total_value, draft_file, sha256) "
               "VALUES (?, 'draft', ?, ?, ?, ?, ?)",
               (batch_id, now(), len(items), sum(i[3] for i in items), str(path), sha256(path)))
    db.executemany("INSERT INTO batch_items VALUES (?,?,?,?,?)", [(batch_id, *i) for i in items])
    db.commit()
    return batch_info(db, batch_id)


def batch_info(db, batch_id):
    row = db.execute("SELECT batch_id, status, created_at, decided_at, decided_by, n_conversions, "
                     "total_value, draft_file, approved_file FROM batches WHERE batch_id = ?",
                     (batch_id,)).fetchone()
    if not row:
        return None
    keys = ["batch_id", "status", "created_at", "decided_at", "decided_by", "n_conversions",
            "total_value", "draft_file", "approved_file"]
    info = dict(zip(keys, row))
    info["call_ids"] = [c for (c,) in db.execute(
        "SELECT call_id FROM batch_items WHERE batch_id = ? ORDER BY call_id", (batch_id,))]
    if info["status"] == "draft":
        info["to_approve"] = (f"A person must run this in a terminal: python mcp_server/approve.py {batch_id}. "
                              "Claude has no tool that can approve a batch.")
    return info


def list_batches(db):
    return [batch_info(db, b) for (b,) in db.execute("SELECT batch_id FROM batches ORDER BY batch_id")]


# ---------------------------------------------------------------- approval (people only)

def approve_batch(db, batch_id, approver, approved_dir=None):
    info = batch_info(db, batch_id)
    if info is None:
        raise ValueError(f"No batch {batch_id}.")
    if info["status"] != "draft":
        raise ValueError(f"{batch_id} is already {info['status']}.")
    path = Path(info["draft_file"])
    (expected,) = db.execute("SELECT sha256 FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if not path.exists() or sha256(path) != expected:
        raise ValueError(f"{path.name} was changed or removed after it was drafted. "
                         "Reject this batch and draft a new one.")
    approved_dir = Path(approved_dir or APPROVED)
    approved_dir.mkdir(parents=True, exist_ok=True)
    dest = approved_dir / path.name
    shutil.copy2(path, dest)
    db.execute("UPDATE batches SET status='approved', decided_at=?, decided_by=?, approved_file=? "
               "WHERE batch_id=? AND status='draft'", (now(), approver, str(dest), batch_id))
    db.commit()
    return batch_info(db, batch_id)


def reject_batch(db, batch_id, approver, note=""):
    info = batch_info(db, batch_id)
    if info is None:
        raise ValueError(f"No batch {batch_id}.")
    if info["status"] != "draft":
        raise ValueError(f"{batch_id} is already {info['status']}.")
    db.execute("UPDATE batches SET status='rejected', decided_at=?, decided_by=?, note=? "
               "WHERE batch_id=? AND status='draft'", (now(), approver, note, batch_id))
    db.commit()
    return batch_info(db, batch_id)
