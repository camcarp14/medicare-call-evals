"""Known cases graded LIVE by the judge. Costs about 3 cents with Haiku.

Run with:  pytest -m llm

Skipped by default. Run it after any change to the prompt or rubric, before
re-grading everything. Each case is one call the answer key is sure about,
covering every planted failure type, the clean calls, and the two rubric
fixes from Phase 5.
"""

import csv
import json
from pathlib import Path

import pytest
import yaml
from anthropic import Anthropic
from dotenv import load_dotenv

import grade

pytestmark = pytest.mark.llm

KNOWN = {
    "C-0011": "clean call, every check passes",
    "C-0008": "disclaimer around 3 min but before benefits: passes under CY2027 rules",
    "C-0001": "rushed agent: C1, C3, C4, C6 and A1 all fail",
    "C-0004": "member service call: Q3 fails, the rest are n/a",
    "C-0005": "caller declines: O1 fails",
    "C-0006": "scope creep into a supplement: C3 fails",
    "C-0009": "agent lets caller think they're Medicare: C5 fails",
    "C-0015": "disclaimer with no counts: C2 fails",
    "C-0020": "Miami ZIP: Q2 fails",
    "C-0021": "early pitch before needs assessment: C4 fails (rubric v2 fix)",
    "C-0035": "curious 61-year-old: Q1 fails, Q3 passes (rubric v3 fix)",
    "C-0039": "enrolls without reviewing terms: C6 fails",
    "C-0047": "never asks about prescriptions: C4 fails",
}
MODEL = "claude-haiku-5-5"


@pytest.fixture(scope="module")
def setup():
    load_dotenv()
    grade.MODEL = MODEL
    rubric, calls, zips, plans, plan_sheet_text, _ = grade.load_inputs()
    llm_checks = [c for c in rubric["checks"] if c["id"] not in grade.CODE_GRADERS]
    with open("data/labels.csv", encoding="utf-8") as f:
        labels = {r["call_id"]: r for r in csv.DictReader(f)}
    return {
        "client": Anthropic(),
        "system": grade.build_system_prompt(llm_checks, plan_sheet_text),
        "llm_ids": [c["id"] for c in llm_checks],
        "order": [c["id"] for c in rubric["checks"]],
        "calls": calls, "zips": zips, "plans": plans, "labels": labels,
    }


@pytest.mark.parametrize("call_id", list(KNOWN), ids=[f"{k} {v}" for k, v in KNOWN.items()])
def test_known_case(setup, call_id):
    s = setup
    judged = grade.judge_call(s["client"], s["system"], s["calls"][call_id], s["llm_ids"])
    assert judged["ok"], f"Judge failed: {judged['error']}"
    got = {chk: v for chk, v, _, _, _ in grade.verdicts_for(call_id, judged, s["order"], s["zips"], s["plans"])}
    want = {chk: s["labels"][call_id][chk] for chk in s["order"]}
    wrong = {chk: f"expected {want[chk]}, got {got[chk]}" for chk in s["order"] if got[chk] != want[chk]}
    assert not wrong, f"{call_id} ({KNOWN[call_id]}): {wrong}"
