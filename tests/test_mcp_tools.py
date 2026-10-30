"""The MCP tools, called the way Claude calls them. Free: no API calls."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path("mcp_server").resolve()))
import load     # noqa: E402
import ops      # noqa: E402
import server   # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError   # noqa: E402

QUESTION_TOOLS = {"get_overview", "qualified_rate", "compliance_misses",
                  "search_calls", "get_call", "agent_scorecard"}


@pytest.fixture(scope="module", autouse=True)
def built_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("mcp") / "analytics.db"
    load.load(dst=path)
    original, server.DB_PATH = server.DB_PATH, path
    original_ops, ops.OPS_DB = ops.OPS_DB, path.parent / "ops.db"   # keep test calls out of the real audit log
    yield
    server.DB_PATH, ops.OPS_DB = original, original_ops


def call(name, **args):
    result = asyncio.run(server.mcp.call_tool(name, args))
    assert not result.is_error, result.content
    data = result.structured_content
    if data is None:                        # dict results come back as JSON text
        return json.loads(result.content[0].text)
    return data["result"] if set(data) == {"result"} else data


def tools():
    return {t.name: t for t in asyncio.run(server.mcp.list_tools())}


def test_question_tools_exist():
    assert QUESTION_TOOLS <= set(tools())


def test_question_tools_are_read_only():
    for name in QUESTION_TOOLS:
        assert tools()[name].annotations.read_only_hint is True, name


def test_every_tool_is_described():
    for name, t in tools().items():
        assert len(t.description) > 80, f"{name} needs a fuller description"


def test_check_ids_match_the_rubric():
    rubric = yaml.safe_load(open("rubric.yaml", encoding="utf-8"))
    ids = [c["id"] for c in rubric["checks"]]
    schema = tools()["search_calls"].input_schema["properties"]["check_id"]
    allowed = next(o["enum"] for o in schema["anyOf"] if "enum" in o)
    assert allowed == ids
    for cid in ids:
        assert cid in tools()["compliance_misses"].description, f"{cid} missing from the check legend"


def test_overview():
    o = call("get_overview")
    assert (o["calls"], o["qualified"], o["false_conversions"]) == (80, 68, 12)


def test_qualified_rate():
    rows = call("qualified_rate", by="campaign")
    member = next(r for r in rows if r["campaign"] == "Member_Brand_Search")
    assert member["false_conversions"] == 4


def test_compliance_misses_default_is_compliance():
    rows = call("compliance_misses")
    assert {r["type"] for r in rows} == {"compliance"}


def test_search_and_get_call():
    found = call("search_calls", check_id="C1", verdict="fail")
    assert found and all(r["call_id"].startswith("C-") for r in found)
    detail = call("get_call", call_id=found[0]["call_id"])
    assert "transcript" not in detail
    assert any(c["check_id"] == "C1" and c["verdict"] == "fail" for c in detail["checks"])
    assert "transcript" in call("get_call", call_id=found[0]["call_id"], include_transcript=True)


def test_search_is_capped_at_50():
    assert len(call("search_calls", limit=500)) == 50


@pytest.mark.parametrize("name,args,message", [
    ("get_call", {"call_id": "C-9999"}, "No call C-9999"),
    ("get_call", {"call_id": "call 42"}, "looks like C-0001"),
    ("compliance_misses", {"start": "last week"}, "must be a date"),
    ("search_calls", {"agent_id": "Dana"}, "looks like A-03"),
    ("qualified_rate", {"by": "zipcode"}, "campaign"),
])
def test_bad_input_gets_a_clear_message(name, args, message):
    with pytest.raises(ToolError, match=message):
        asyncio.run(server.mcp.call_tool(name, args))
