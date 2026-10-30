"""The regression gate: the stored grading results still match the answer key.

Free: it reads data/evals.db instead of calling the API. After you change the
prompt or rubric and re-run grade.py, this is what tells you whether anything
that used to be right is now wrong.
"""

import csv
import sqlite3

import pytest

PRODUCTION = ("judge-v2", "claude-haiku-5-5")   # the config report.py uses
MIN_AGREEMENT = 0.98                             # overall, across every check

with open("data/labels.csv", encoding="utf-8") as f:
    LABELS = {r["call_id"]: r for r in csv.DictReader(f)}


def stored_results(version, model):
    db = sqlite3.connect("data/evals.db")
    (rv,) = db.execute("SELECT MAX(rubric_version) FROM results WHERE prompt_version=? AND model=?",
                       (version, model)).fetchone()
    rows = db.execute("SELECT call_id, check_id, verdict FROM results "
                      "WHERE prompt_version=? AND model=? AND rubric_version=?",
                      (version, model, rv)).fetchall()
    db.close()
    return rows


@pytest.fixture(scope="module")
def results():
    rows = stored_results(*PRODUCTION)
    if not rows:
        pytest.skip(f"No stored results for {PRODUCTION}. Run grade.py --model {PRODUCTION[1]} first.")
    return rows


def test_every_call_is_graded(results):
    assert {cid for cid, _, _ in results} == set(LABELS)


def test_no_unclear_verdicts(results):
    unclear = [(cid, chk) for cid, chk, v in results if v == "unclear"]
    assert not unclear, f"Judge failed on: {unclear}"


def test_no_missed_compliance_failures(results):
    """A missed compliance failure is the costly kind of error. Zero allowed."""
    misses = [(cid, chk) for cid, chk, v in results
              if chk.startswith("C") and LABELS[cid][chk] == "fail" and v != "fail"]
    assert not misses, f"Grader passed real compliance failures: {misses}"


def test_overall_agreement(results):
    wrong = [(cid, chk, v, LABELS[cid][chk]) for cid, chk, v in results if v != LABELS[cid][chk]]
    agreement = 1 - len(wrong) / len(results)
    assert agreement >= MIN_AGREEMENT, f"{agreement:.1%} agreement. Disagreements: {wrong}"
