"""The SQL behind every MCP question, checked against numbers known from Project 1.

Free: builds a fresh analytics.db in a temp folder from data/evals.db.
"""

import csv
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path("mcp_server").resolve()))
import load      # noqa: E402
import queries   # noqa: E402

with open("data/labels.csv", encoding="utf-8") as f:
    LABELS = {r["call_id"]: r for r in csv.DictReader(f)}


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("mcp") / "analytics.db"
    load.load(dst=path)
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    yield conn
    conn.close()


def test_loader_is_safe_to_rerun(tmp_path):
    path = tmp_path / "analytics.db"
    first = load.load(dst=path)
    second = load.load(dst=path)
    assert first == second == (80, 880)
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM check_results").fetchone()[0] == 880


def test_database_is_read_only(db):
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        db.execute("DELETE FROM calls")


def test_overview_matches_project_1(db):
    o = queries.overview(db)
    assert (o["calls"], o["qualified"], o["false_conversions"]) == (80, 68, 12)
    assert o["source"]["model"] == "claude-haiku-5-5"


def test_qualified_rate_by_campaign(db):
    by = {r["campaign"]: r for r in queries.qualified_rate(db, by="campaign")}
    assert by["Member_Brand_Search"]["qualified"] == 0
    assert by["Member_Brand_Search"]["false_conversions"] == 4
    assert sum(r["calls"] for r in by.values()) == 80


def test_monday_calls_start_their_own_week(db):
    # C-0009 starts on Monday 2026-11-09. Counts alone can't catch this: every week still sums to 80.
    (week,) = db.execute(
        f"SELECT {queries.GROUP_BY['week']} FROM calls WHERE call_id = 'C-0009'"
    ).fetchone()
    assert week == "2026-11-09"


@pytest.mark.parametrize("dimension", sorted(queries.GROUP_BY))
def test_every_grouping_covers_all_calls(db, dimension):
    assert sum(r["calls"] for r in queries.qualified_rate(db, by=dimension)) == 80


def test_unknown_grouping_is_refused(db):
    with pytest.raises(ValueError):
        queries.qualified_rate(db, by="campaign; DROP TABLE calls")


def test_misses_by_check_match_the_source(db):
    # The SQL must count exactly what the production grader stored in evals.db.
    # (Comparing to the answer key instead would fail on C2: Haiku has one known
    # false alarm there. Whether the grader is right is Project 1's test, not this one.)
    src = sqlite3.connect("data/evals.db")
    (rv,) = src.execute("SELECT MAX(rubric_version) FROM results WHERE prompt_version=? AND model=?",
                        (load.PRODUCTION["prompt_version"], load.PRODUCTION["model"])).fetchone()
    expected = dict(src.execute(
        "SELECT check_id, SUM(verdict = 'fail') FROM results "
        "WHERE prompt_version=? AND model=? AND rubric_version=? GROUP BY check_id",
        (load.PRODUCTION["prompt_version"], load.PRODUCTION["model"], rv)).fetchall())
    src.close()
    assert {r["check_id"]: r["fails"] for r in queries.misses_by_check(db)} == expected


def test_misses_by_check_filters_by_type(db):
    got = {r["check_id"] for r in queries.misses_by_check(db, check_type="compliance")}
    assert got == {"C1", "C2", "C3", "C4", "C5", "C6"}


def test_agent_scorecard_covers_all_calls(db):
    assert sum(r["calls"] for r in queries.agent_scorecard(db)) == 80


def test_find_calls_by_check_and_verdict(db):
    got = {r["call_id"] for r in queries.find_calls(db, check_id="C1", verdict="fail", limit=100)}
    assert got == {c for c in LABELS if LABELS[c]["C1"] == "fail"}


def test_find_calls_limit_is_capped(db):
    assert len(queries.find_calls(db, limit=10_000)) == queries.MAX_ROWS


def test_misses_by_check_filters(db):
    nonbrand = {r["check_id"]: r for r in queries.misses_by_check(db, campaign="MA_Nonbrand_Search")}
    assert nonbrand["Q3"]["calls"] == 60
    none = queries.misses_by_check(db, start="2030-01-01")
    assert none == []


def test_call_detail(db):
    d = queries.call_detail(db, "C-0001")
    assert [c["check_id"] for c in d["checks"]][:3] == ["Q1", "Q2", "Q3"]
    verdicts = {c["check_id"]: c["verdict"] for c in d["checks"]}
    assert verdicts["C1"] == "fail" and verdicts["A1"] == "fail"
    assert d["transcript"][0]["speaker"] in ("agent", "caller")
    assert queries.call_detail(db, "C-9999") is None
