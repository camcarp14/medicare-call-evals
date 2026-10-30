"""The project's files agree with each other. Free and instant."""

import csv
import json
from pathlib import Path

import yaml

import grade

RUBRIC = yaml.safe_load(open("rubric.yaml", encoding="utf-8"))
CHECK_IDS = [c["id"] for c in RUBRIC["checks"]]
TRUTH = json.loads(Path("data/truth.json").read_text(encoding="utf-8"))
SPLIT = json.loads(Path("data/split.json").read_text(encoding="utf-8"))
with open("data/labels.csv", encoding="utf-8") as f:
    LABELS = {r["call_id"]: r for r in csv.DictReader(f)}
CALL_IDS = {json.loads(l)["call_id"] for l in Path("data/calls.jsonl").read_text(encoding="utf-8").splitlines() if l}


def test_hybrid_checks_have_code_graders():
    hybrid = {c["id"] for c in RUBRIC["checks"] if c["graded_by"] == "hybrid"}
    assert hybrid == set(grade.CODE_GRADERS)


def test_every_check_is_complete():
    for c in RUBRIC["checks"]:
        for field in ("question", "pass_when", "fail_when", "pass_example", "fail_example"):
            assert c.get(field), f"{c['id']} is missing {field}"
        if c["applies_when"] != "always":
            assert c.get("na_when"), f"{c['id']} can be n/a but has no na_when"


def test_ids_line_up_everywhere():
    assert set(TRUTH) == CALL_IDS == set(LABELS)


def test_labels_are_complete_and_valid():
    for cid, row in LABELS.items():
        for check in CHECK_IDS:
            assert row[check] in ("pass", "fail", "na"), f"{cid} {check} = {row[check]!r}"


def test_split_is_clean():
    tune, holdout = set(SPLIT["tune"]), set(SPLIT["holdout"])
    assert not tune & holdout, "a call is in both tune and holdout"
    assert tune | holdout == CALL_IDS
    scenarios = {TRUTH[c]["scenario"] for c in holdout}
    assert scenarios == {t["scenario"] for t in TRUTH.values()}, "holdout is missing a scenario"


def test_scenario_expectations_use_real_checks():
    spec = yaml.safe_load(open("scenarios.yaml", encoding="utf-8"))
    for s in spec["scenarios"]:
        for check, verdict in s["expect"].items():
            assert check in CHECK_IDS, f"{s['id']} expects unknown check {check}"
            assert verdict in ("fail", "na"), f"{s['id']} {check}: {verdict}"
