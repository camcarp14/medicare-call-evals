"""Build data/analytics.db: the clean, production-only database the MCP server reads.

Usage:
  python mcp_server/load.py

evals.db is the lab notebook: every prompt version, every model, raw judge
replies. analytics.db holds only the production results, in four simple tables,
so Claude can't mix up versions.

Safe to run any number of times: it rebuilds the file from scratch, then swaps
it into place, so you never get duplicates or a half-written database.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
SRC_DB = REPO / "data" / "evals.db"
DST_DB = REPO / "data" / "analytics.db"
PRODUCTION = {"prompt_version": "judge-v2", "model": "claude-haiku-5-5"}

# What each campaign is for. A new campaign in the calls file fails loudly
# here instead of showing up in reports with no context.
CAMPAIGNS = {
    "MA_Brand_Search":     ("Medicare Advantage", 1, "acquisition"),
    "MA_Nonbrand_Search":  ("Medicare Advantage", 0, "acquisition"),
    "PDP_Nonbrand_Search": ("Part D", 0, "acquisition"),
    "Member_Brand_Search": ("Existing members", 1, "member service"),
}

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE campaigns (
  campaign  TEXT PRIMARY KEY,
  product   TEXT NOT NULL,
  is_brand  INTEGER NOT NULL CHECK (is_brand IN (0, 1)),
  purpose   TEXT NOT NULL
);

CREATE TABLE calls (
  call_id      TEXT PRIMARY KEY,
  started_at   TEXT NOT NULL,
  duration_sec INTEGER NOT NULL,
  campaign     TEXT NOT NULL REFERENCES campaigns(campaign),
  keyword      TEXT,
  click_id     TEXT,
  agent_id     TEXT,
  transcript   TEXT NOT NULL            -- JSON list of {t, speaker, text}
);

CREATE TABLE rubric_checks (
  check_id  TEXT PRIMARY KEY,
  name      TEXT NOT NULL,
  type      TEXT NOT NULL,             -- qualification, compliance, accuracy, outcome
  severity  TEXT NOT NULL,             -- critical, major, info
  question  TEXT NOT NULL
);

CREATE TABLE check_results (
  call_id    TEXT NOT NULL REFERENCES calls(call_id),
  check_id   TEXT NOT NULL REFERENCES rubric_checks(check_id),
  verdict    TEXT NOT NULL CHECK (verdict IN ('pass', 'fail', 'na', 'unclear')),
  confidence TEXT,
  graded_by  TEXT,                     -- llm, code, error
  evidence   TEXT,
  PRIMARY KEY (call_id, check_id)
);

-- One row per call with the roll-ups most questions need.
CREATE VIEW call_summary AS
SELECT
  c.call_id, c.started_at, c.duration_sec, c.campaign, c.keyword, c.agent_id, c.click_id,
  SUM(r.check_id IN ('Q1','Q2','Q3') AND r.verdict = 'pass') = 3      AS qualified,
  SUM(k.severity IN ('critical','major') AND r.verdict = 'fail') = 0  AS qa_pass,
  SUM(k.type = 'compliance' AND r.verdict = 'fail')                   AS compliance_misses,
  SUM(r.verdict = 'unclear')                                          AS unclear,
  c.duration_sec >= 90                                                AS duration_rule
FROM calls c
JOIN check_results r ON r.call_id = c.call_id
JOIN rubric_checks k ON k.check_id = r.check_id
GROUP BY c.call_id;
"""


def load(src=SRC_DB, dst=DST_DB, repo=REPO):
    rubric = yaml.safe_load(open(repo / "rubric.yaml", encoding="utf-8"))
    calls = [json.loads(line) for line in (repo / "data" / "calls.jsonl").read_text(encoding="utf-8").splitlines() if line]

    source = sqlite3.connect(Path(src).as_uri() + "?mode=ro", uri=True)
    (rubric_version,) = source.execute(
        "SELECT MAX(rubric_version) FROM results WHERE prompt_version=? AND model=?",
        (PRODUCTION["prompt_version"], PRODUCTION["model"])).fetchone()
    if rubric_version is None:
        raise SystemExit(f"No results for {PRODUCTION} in {src}. Run grade.py --model {PRODUCTION['model']} first.")
    results = source.execute(
        "SELECT call_id, check_id, verdict, confidence, graded_by, evidence FROM results "
        "WHERE prompt_version=? AND model=? AND rubric_version=?",
        (PRODUCTION["prompt_version"], PRODUCTION["model"], rubric_version)).fetchall()
    source.close()

    tmp = Path(dst).with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    for name, (product, is_brand, purpose) in CAMPAIGNS.items():
        db.execute("INSERT INTO campaigns VALUES (?,?,?,?)", (name, product, is_brand, purpose))
    for c in rubric["checks"]:
        db.execute("INSERT INTO rubric_checks VALUES (?,?,?,?,?)",
                   (c["id"], c["name"], c["type"], c["severity"], " ".join(c["question"].split())))
    for c in calls:
        if c["campaign"] not in CAMPAIGNS:
            raise SystemExit(f"Unknown campaign {c['campaign']!r} on {c['call_id']}. Add it to CAMPAIGNS in load.py.")
        db.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,?,?)",
                   (c["call_id"], c["started_at"], c["duration_sec"], c["campaign"], c["keyword"],
                    c["click_id"], c["agent_id"], json.dumps(c["transcript"])))
    db.executemany("INSERT INTO check_results VALUES (?,?,?,?,?,?)", results)
    for key, value in {"prompt_version": PRODUCTION["prompt_version"], "model": PRODUCTION["model"],
                       "rubric_version": str(rubric_version),
                       "loaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}.items():
        db.execute("INSERT INTO meta VALUES (?,?)", (key, value))
    db.commit()
    db.close()
    os.replace(tmp, dst)   # swap in the finished file all at once
    return len(calls), len(results)


if __name__ == "__main__":
    n_calls, n_results = load()
    print(f"Built {DST_DB.name}: {n_calls} calls, {n_results} check results "
          f"({PRODUCTION['prompt_version']} on {PRODUCTION['model']}).")
