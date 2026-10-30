"""Grading new calls, drafting batches, and the approval guarantee. Free: uses a fake grader."""

import asyncio
import csv
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path("mcp_server").resolve()))
import load     # noqa: E402
import ops      # noqa: E402
import server   # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError   # noqa: E402

SOURCE = ["C-0011", "C-0008", "C-0001", "C-0004", "C-0005", "C-0009",
          "C-0015", "C-0020", "C-0035", "C-0039", "C-0047", "C-0066"]
CHECKS = ["Q1", "Q2", "Q3", "C1", "C2", "C3", "C4", "C5", "C6", "A1", "O1"]
with open("data/labels.csv", encoding="utf-8") as f:
    LABELS = {r["call_id"]: r for r in csv.DictReader(f)}


def fake_grader(unclear_on=()):
    """Grades a replayed call with its answer-key labels, so no API calls are made."""
    def grade_one(call):
        if call["call_id"] in unclear_on:
            return [(c, "unclear", "low", "judge failed", "error") for c in CHECKS]
        lab = LABELS[call["replay_of"]]
        return [(c, lab[c], "high", "fake", "llm") for c in CHECKS]
    return grade_one


@pytest.fixture
def env(tmp_path, monkeypatch):
    calls = {json.loads(l)["call_id"]: json.loads(l)
             for l in Path("data/calls.jsonl").read_text(encoding="utf-8").splitlines() if l}
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    lines = []
    for i, src in enumerate(SOURCE, 1):
        c = dict(calls[src], call_id=f"N-{i:04d}", click_id=f"TEST-N-{i:04d}-synthetic", replay_of=src)
        lines.append(json.dumps(c))
    (inbox / "week.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    analytics = tmp_path / "analytics.db"
    load.load(dst=analytics)
    monkeypatch.setattr(server, "DB_PATH", analytics)
    monkeypatch.setattr(ops, "OPS_DB", tmp_path / "ops.db")
    monkeypatch.setattr(ops, "INBOX", inbox)
    monkeypatch.setattr(ops, "DRAFTS", tmp_path / "drafts")
    monkeypatch.setattr(ops, "APPROVED", tmp_path / "approved")
    monkeypatch.setattr(ops, "project1_grader", lambda: fake_grader())
    return tmp_path


def call(name, **args):
    result = asyncio.run(server.mcp.call_tool(name, args))
    assert not result.is_error, result.content
    data = result.structured_content
    if data is None:                        # dict results come back as JSON text
        return json.loads(result.content[0].text)
    return data["result"] if set(data) == {"result"} else data


def test_claude_has_no_way_to_approve():
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert names == {"get_overview", "qualified_rate", "compliance_misses", "search_calls", "get_call",
                     "agent_scorecard", "grade_new_calls", "draft_conversion_batch", "batch_status"}
    for name in names:
        assert not any(word in name for word in ("approve", "release", "reject", "upload")), name


def test_grading_is_safe_to_rerun(env):
    first = call("grade_new_calls")
    assert (first["new_calls_received"], first["graded_now"], first["qualified"]) == (12, 12, 9)
    second = call("grade_new_calls")
    assert (second["new_calls_received"], second["graded_now"]) == (0, 0)


def test_draft_holds_only_qualified_calls(env):
    call("grade_new_calls")
    batch = call("draft_conversion_batch")
    assert batch["batch_id"] == "B-0001" and batch["status"] == "draft"
    assert (batch["n_conversions"], batch["total_value"]) == (9, 765)
    assert "approve.py B-0001" in batch["to_approve"]
    assert not (env / "approved").exists()
    again = call("draft_conversion_batch")
    assert again["batch_id"] == "B-0001" and "already waiting" in again["note"]


def test_unclear_calls_stay_out_of_batches(env, monkeypatch):
    monkeypatch.setattr(ops, "project1_grader", lambda: fake_grader(unclear_on={"N-0001"}))
    call("grade_new_calls")
    batch = call("draft_conversion_batch")
    assert "N-0001" not in batch["call_ids"] and batch["n_conversions"] == 8


def test_person_approves_and_it_only_happens_once(env):
    call("grade_new_calls")
    call("draft_conversion_batch")
    db = ops.connect()
    done = ops.approve_batch(db, "B-0001", "person:test")
    assert done["status"] == "approved" and Path(done["approved_file"]).exists()
    with pytest.raises(ValueError, match="already approved"):
        ops.approve_batch(db, "B-0001", "person:test")
    assert call("batch_status", batch_id="B-0001")[0]["decided_by"] == "person:test"
    assert call("draft_conversion_batch")["batch_id"] is None   # nothing left to draft


def test_changed_draft_is_refused(env):
    call("grade_new_calls")
    batch = call("draft_conversion_batch")
    path = Path(batch["draft_file"])
    path.write_text(path.read_text() + "TEST-X-synthetic,Qualified Medicare Call,2026-12-09 10:00:00+00:00,85,USD\n")
    with pytest.raises(ValueError, match="changed or removed"):
        ops.approve_batch(ops.connect(), "B-0001", "person:test")


def test_rejected_calls_can_be_drafted_again(env):
    call("grade_new_calls")
    call("draft_conversion_batch")
    ops.reject_batch(ops.connect(), "B-0001", "person:test", "wrong week")
    redo = call("draft_conversion_batch")
    assert redo["batch_id"] == "B-0002" and redo["n_conversions"] == 9


def test_every_tool_call_is_audited(env):
    call("grade_new_calls")
    call("get_overview")
    with pytest.raises(ToolError):
        asyncio.run(server.mcp.call_tool("batch_status", {"batch_id": "B-9999"}))
    rows = sqlite3.connect(env / "ops.db").execute(
        "SELECT actor, action, outcome FROM audit_log ORDER BY id").fetchall()
    assert rows[0] == ("claude", "grade_new_calls", "ok")
    assert rows[1] == ("claude", "get_overview", "ok")
    assert rows[2][1] == "batch_status" and rows[2][2].startswith("error")
