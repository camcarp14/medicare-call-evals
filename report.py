"""Turn graded calls into business outputs.

Usage:
  python report.py                            uses the Haiku judge-v2 results
  python report.py --model claude-sonnet-5-5  use another model's results

Writes to outputs/:
  report.md                  qualified-call rates by campaign, keyword, day and agent,
                             next to what a 90-second duration rule would count
  conversions_SYNTHETIC.csv  offline-conversion upload for qualified calls (never uploaded)
  review_queue.csv           calls with a critical or major miss, for a QA reviewer

All the numbers come from SQL against data/evals.db.
"""

import argparse
import csv
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import yaml

DATA, OUT = Path("data"), Path("outputs")
DEFAULT_MODEL = "claude-haiku-5-5"   # matched Sonnet on the holdout at ~1/12 the cost
CONVERSION_NAME = "Qualified Medicare Call"
CONVERSION_VALUE = 85                # placeholder value per qualified call
DURATION_RULE_SEC = 90               # the baseline ad platforms use today


def sync_tables(db, rubric):
    """Mirror calls.jsonl and the rubric into SQLite so everything can be joined."""
    db.executescript("""
      DROP TABLE IF EXISTS calls;
      CREATE TABLE calls (call_id TEXT PRIMARY KEY, started_at TEXT, duration_sec INTEGER,
                          campaign TEXT, keyword TEXT, click_id TEXT, agent_id TEXT);
      DROP TABLE IF EXISTS checks;
      CREATE TABLE checks (check_id TEXT PRIMARY KEY, name TEXT, type TEXT, severity TEXT);
    """)
    for line in (DATA / "calls.jsonl").read_text(encoding="utf-8").splitlines():
        if line:
            c = json.loads(line)
            db.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,?)",
                       (c["call_id"], c["started_at"], c["duration_sec"], c["campaign"],
                        c["keyword"], c["click_id"], c["agent_id"]))
    for c in rubric["checks"]:
        db.execute("INSERT INTO checks VALUES (?,?,?,?)", (c["id"], c["name"], c["type"], c["severity"]))


# One row per call: is it qualified, did it pass QA, would the duration rule count it?
PER_CALL_SQL = """
WITH r AS (
  SELECT * FROM results
  WHERE model = :model AND prompt_version = :version
    AND rubric_version = (SELECT MAX(rubric_version) FROM results
                          WHERE model = :model AND prompt_version = :version)
)
SELECT
  c.call_id, c.started_at, c.duration_sec, c.campaign, c.keyword, c.click_id, c.agent_id,
  SUM(r.check_id IN ('Q1','Q2','Q3') AND r.verdict = 'pass') = 3            AS qualified,
  SUM(r.verdict = 'unclear') > 0                                            AS any_unclear,
  SUM(k.severity IN ('critical','major') AND r.verdict = 'fail') = 0        AS qa_pass,
  SUM(k.severity = 'critical' AND r.verdict = 'fail')                       AS critical_fails,
  c.duration_sec >= :min_sec                                                AS duration_rule
FROM calls c
JOIN r ON r.call_id = c.call_id
JOIN checks k ON k.check_id = r.check_id
GROUP BY c.call_id
"""


def rollup(db, dimension, order="calls DESC, grp"):
    """Qualified rate vs. the duration rule, grouped by one column of per_call."""
    return db.execute(f"""
      SELECT {dimension} AS grp,
             COUNT(*)                                          AS calls,
             SUM(qualified)                                    AS qualified,
             CAST(ROUND(100.0 * SUM(qualified) / COUNT(*)) AS INT) || '%' AS qualified_pct,
             SUM(duration_rule)                                AS duration_conversions,
             SUM(duration_rule AND NOT qualified)              AS false_conversions,
             CAST(ROUND(100.0 * SUM(qa_pass) / COUNT(*)) AS INT) || '%' AS qa_pass_pct
      FROM per_call GROUP BY grp ORDER BY {order}
    """).fetchall()


def md_table(head, rows):
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join("" if v is None else str(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--version", default="judge-v2")
    args = ap.parse_args()

    rubric = yaml.safe_load(open("rubric.yaml", encoding="utf-8"))
    db = sqlite3.connect(DATA / "evals.db")
    sync_tables(db, rubric)
    db.execute("DROP TABLE IF EXISTS per_call")
    db.execute("CREATE TEMP TABLE per_call AS " + PER_CALL_SQL,
               {"model": args.model, "version": args.version, "min_sec": DURATION_RULE_SEC})
    n_calls, n_total = db.execute("SELECT COUNT(*) FROM per_call").fetchone()[0], \
        db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
    if n_calls == 0:
        raise SystemExit(f"No results for {args.version} / {args.model}. Run grade.py first.")
    OUT.mkdir(exist_ok=True)

    # ---------------- the report
    head = ["", "Calls", "Qualified", "Qualified %", "90s-rule conversions",
            "False conversions", "QA pass %"]
    total = db.execute("""SELECT COUNT(*), SUM(qualified), SUM(duration_rule),
                                 SUM(duration_rule AND NOT qualified), SUM(qa_pass)
                          FROM per_call""").fetchone()
    agents = db.execute("""
      SELECT p.agent_id, COUNT(DISTINCT p.call_id) AS calls,
             SUM(r.verdict = 'fail' AND k.type = 'compliance') AS compliance_misses,
             GROUP_CONCAT(DISTINCT CASE WHEN r.verdict = 'fail' AND k.type = 'compliance'
                                        THEN r.check_id END) AS which_checks
      FROM per_call p
      JOIN results r ON r.call_id = p.call_id AND r.model = :model AND r.prompt_version = :version
      JOIN checks k ON k.check_id = r.check_id
      GROUP BY p.agent_id ORDER BY compliance_misses DESC, p.agent_id
    """, {"model": args.model, "version": args.version}).fetchall()

    report = f"""# Qualified Medicare calls: SYNTHETIC DATA

Graded by `{args.version}` on `{args.model}` ({n_calls} of {n_total} calls).
Every call, campaign and click ID here is invented.

**Qualified** = eligible (Q1), in the service area (Q2) and shopping (Q3).
**90s-rule conversions** = what a "call lasted {DURATION_RULE_SEC}+ seconds" rule would send to the ad platform.
**False conversions** = calls the duration rule would count that aren't qualified.

## Summary

- {total[1]} of {total[0]} calls were qualified ({100 * total[1] / total[0]:.0f}%).
- A {DURATION_RULE_SEC}-second rule would report {total[2]} conversions, and {total[3]} of them aren't qualified leads. Illustration, not a finding: the unqualified calls were planted in the test scenarios.
- {total[4]} of {total[0]} calls passed QA (no critical or major miss).

## By campaign

{md_table(head, rollup(db, "campaign"))}

## By keyword

{md_table(head, rollup(db, "keyword"))}

## By week

{md_table(head, rollup(db, "'Week of ' || date(started_at, '-6 days', 'weekday 1')", order="grp"))}

## Compliance misses by agent

Agents were assigned at random when the synthetic calls were generated, so this table
shows the format of a coaching view, not a real pattern.

{md_table(["Agent", "Calls", "Compliance misses", "Checks missed"], agents)}
"""
    (OUT / "report.md").write_text(report, encoding="utf-8")

    # ---------------- offline-conversion file (Google Ads click-conversion columns)
    rows = db.execute("""SELECT click_id, started_at, duration_sec FROM per_call
                         WHERE qualified AND NOT any_unclear ORDER BY started_at""").fetchall()
    with open(OUT / "conversions_SYNTHETIC.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Google Click ID", "Conversion Name", "Conversion Time",
                    "Conversion Value", "Conversion Currency"])
        for click_id, started, dur in rows:
            # Safety net: refuse anything that doesn't look like our synthetic click IDs.
            if not (click_id.startswith("TEST-") and click_id.endswith("-synthetic")):
                raise SystemExit(f"Refusing to write a non-synthetic click ID: {click_id}")
            ended = datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ") + timedelta(seconds=dur)
            w.writerow([click_id, CONVERSION_NAME, ended.strftime("%Y-%m-%d %H:%M:%S+00:00"),
                        CONVERSION_VALUE, "USD"])

    # ---------------- review queue for a QA reviewer
    queue = db.execute("""
      SELECT r.call_id, c.agent_id, c.started_at, r.check_id, k.name, k.severity,
             r.verdict, r.confidence, r.evidence
      FROM results r
      JOIN checks k ON k.check_id = r.check_id
      JOIN calls c ON c.call_id = r.call_id
      WHERE r.model = :model AND r.prompt_version = :version
        AND ((r.verdict = 'fail' AND k.severity IN ('critical','major'))
             OR r.verdict = 'unclear' OR r.confidence = 'low')
      ORDER BY CASE k.severity WHEN 'critical' THEN 0 ELSE 1 END, r.call_id
    """, {"model": args.model, "version": args.version}).fetchall()
    with open(OUT / "review_queue.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["call_id", "agent_id", "started_at", "check", "check_name", "severity",
                    "verdict", "confidence", "evidence"])
        w.writerows(queue)

    db.commit()
    db.close()
    print(f"{total[1]} of {total[0]} calls qualified. Duration rule: {total[2]} conversions, "
          f"{total[3]} false.")
    print(f"Wrote outputs/report.md, outputs/conversions_SYNTHETIC.csv ({len(rows)} rows), "
          f"outputs/review_queue.csv ({len(queue)} rows)")


if __name__ == "__main__":
    main()
