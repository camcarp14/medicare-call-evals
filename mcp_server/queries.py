"""The questions Claude can answer, as tested SQL. The MCP tools in m2 wrap these.

Every function takes an open connection to analytics.db and returns plain
dicts and lists, which is what a tool hands back to Claude.

Values from the user are always passed as ? parameters, never pasted into the
SQL text. The one thing that can't be a parameter, the column to group by, is
picked from a fixed list, so nothing Claude sends can change the query.
"""

import json
import sqlite3

GROUP_BY = {
    "campaign": "campaign",
    "keyword": "keyword",
    "agent": "agent_id",
    "week": "date(started_at, 'weekday 1', '-7 days')",
}


def rows(cursor):
    cols = [d[0] for d in cursor.description]
    return [dict(zip(cols, r)) for r in cursor.fetchall()]


def qualified_rate(db, by="campaign"):
    """Qualified calls vs. what a 90-second duration rule would count, grouped one way."""
    if by not in GROUP_BY:
        raise ValueError(f"by must be one of {sorted(GROUP_BY)}, not {by!r}")
    return rows(db.execute(f"""
        SELECT {GROUP_BY[by]}                                   AS {by},
               COUNT(*)                                         AS calls,
               SUM(qualified)                                   AS qualified,
               ROUND(100.0 * SUM(qualified) / COUNT(*), 1)      AS qualified_pct,
               SUM(duration_rule)                               AS duration_rule_conversions,
               SUM(duration_rule AND NOT qualified)             AS false_conversions,
               ROUND(100.0 * SUM(qa_pass) / COUNT(*), 1)        AS qa_pass_pct
        FROM call_summary
        GROUP BY 1
        ORDER BY calls DESC, 1"""))


def misses_by_check(db, check_type=None):
    """How many calls failed each check, worst first. Optionally one type, e.g. 'compliance'."""
    return rows(db.execute("""
        SELECT k.check_id, k.name, k.type, k.severity,
               SUM(r.verdict = 'fail') AS fails,
               SUM(r.verdict = 'pass') AS passes,
               SUM(r.verdict = 'na')   AS not_applicable,
               COUNT(*)                AS calls
        FROM rubric_checks k
        JOIN check_results r ON r.check_id = k.check_id
        WHERE ? IS NULL OR k.type = ?
        GROUP BY k.check_id
        ORDER BY fails DESC, k.check_id""", (check_type, check_type)))


def agent_scorecard(db):
    """Calls, compliance misses and QA pass rate per agent."""
    return rows(db.execute("""
        SELECT agent_id,
               COUNT(*)                                     AS calls,
               SUM(compliance_misses)                       AS compliance_misses,
               ROUND(100.0 * SUM(qa_pass) / COUNT(*), 1)    AS qa_pass_pct
        FROM call_summary
        GROUP BY agent_id
        ORDER BY compliance_misses DESC, agent_id"""))


def find_calls(db, check_id=None, verdict=None, campaign=None, agent_id=None, limit=25):
    """Calls matching any mix of filters, e.g. every call that failed C1 on one campaign."""
    limit = max(1, min(int(limit), 100))
    return rows(db.execute("""
        SELECT DISTINCT s.call_id, s.started_at, s.campaign, s.agent_id, s.duration_sec,
               s.qualified, s.qa_pass
        FROM call_summary s
        JOIN check_results r ON r.call_id = s.call_id
        WHERE (:check_id IS NULL OR r.check_id = :check_id)
          AND (:verdict  IS NULL OR r.verdict  = :verdict)
          AND (:campaign IS NULL OR s.campaign = :campaign)
          AND (:agent_id IS NULL OR s.agent_id = :agent_id)
        ORDER BY s.call_id
        LIMIT :limit""",
        {"check_id": check_id, "verdict": verdict, "campaign": campaign,
         "agent_id": agent_id, "limit": limit}))


def call_detail(db, call_id, include_transcript=True):
    """Everything about one call: metadata, every verdict with evidence, the transcript."""
    found = rows(db.execute("SELECT * FROM call_summary WHERE call_id = ?", (call_id,)))
    if not found:
        return None
    detail = found[0]
    detail["checks"] = rows(db.execute("""
        SELECT r.check_id, k.name, k.severity, r.verdict, r.confidence, r.graded_by, r.evidence
        FROM check_results r JOIN rubric_checks k ON k.check_id = r.check_id
        WHERE r.call_id = ? ORDER BY k.rowid""", (call_id,)))
    if include_transcript:
        (raw,) = db.execute("SELECT transcript FROM calls WHERE call_id = ?", (call_id,)).fetchone()
        detail["transcript"] = json.loads(raw)
    return detail


def overview(db):
    """Headline numbers plus which grading run they come from."""
    totals = rows(db.execute("""
        SELECT COUNT(*)                              AS calls,
               SUM(qualified)                        AS qualified,
               SUM(duration_rule)                    AS duration_rule_conversions,
               SUM(duration_rule AND NOT qualified)  AS false_conversions,
               SUM(qa_pass)                          AS qa_pass,
               SUM(unclear > 0)                      AS calls_with_unclear
        FROM call_summary"""))[0]
    totals["source"] = dict(db.execute("SELECT key, value FROM meta").fetchall())
    return totals
