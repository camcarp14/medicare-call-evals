"""MCP server for the Medicare call evals.

Claude Desktop starts this file in the background and talks to it. Each
function marked @mcp.tool() becomes a tool Claude can call, and its docstring
is the description Claude reads to decide when to use it.

Every tool is read-only: the database is opened in read-only mode, every value
Claude sends goes into the SQL as a parameter, and Claude never writes SQL.
All data here is synthetic.
"""

import re
import sqlite3
from pathlib import Path
from typing import Literal, Optional

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

import load
import queries

# Found relative to this file, because Claude Desktop starts the server from its own folder.
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "analytics.db"

CheckId = Literal["Q1", "Q2", "Q3", "C1", "C2", "C3", "C4", "C5", "C6", "A1", "O1"]
Campaign = Literal[tuple(load.CAMPAIGNS)]
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

mcp = MCPServer(
    "medicare-call-evals",
    instructions=(
        "Answers questions about 80 graded, SYNTHETIC Medicare sales calls. "
        "Start with get_overview. Every number comes from these tools; don't estimate."
    ),
)


def connect():
    if not DB_PATH.exists():
        raise ToolError(f"analytics.db not found at {DB_PATH}. Build it with: python mcp_server/load.py")
    return sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)


def run(fn, *args, **kwargs):
    db = connect()
    try:
        return fn(db, *args, **kwargs)
    finally:
        db.close()


def check_date(value, name):
    if value is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ToolError(f"{name} must be a date like 2026-11-03, not {value!r}")
    return value


@mcp.tool(annotations=READ_ONLY)
def get_overview() -> dict:
    """Start here. Headline numbers for all graded calls: total calls, qualified
    calls, how many a 90-second duration rule would count as conversions, how
    many of those are false conversions, how many passed QA, and which grading
    run (prompt version, model, rubric version) the numbers come from."""
    return run(queries.overview)


@mcp.tool(annotations=READ_ONLY)
def qualified_rate(by: Literal["campaign", "keyword", "agent", "week"] = "campaign") -> list[dict]:
    """Qualified-call rate grouped by campaign, keyword, agent or week, next to
    what a 90-second duration rule would report. Use for questions about lead
    quality, false conversions, or which campaigns or keywords bring good calls.

    A call is qualified when the caller is Medicare-eligible (Q1), in the
    service area (Q2) and shopping for a plan (Q3). false_conversions are calls
    the duration rule counts that aren't qualified. Weeks start on Monday."""
    return run(queries.qualified_rate, by=by)


@mcp.tool(annotations=READ_ONLY)
def compliance_misses(
    check_type: Optional[Literal["qualification", "compliance", "accuracy", "outcome"]] = "compliance",
    campaign: Optional[Campaign] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> list[dict]:
    """How many calls failed each rubric check, worst first. Use for questions
    like "what do agents miss most?" or "how many disclaimer misses on
    non-brand?". Defaults to compliance checks; pass check_type=None for all.
    start and end are optional dates (YYYY-MM-DD, inclusive).

    Checks: Q1 eligible, Q2 in service area, Q3 shopping (qualification);
    C1 TPMO disclaimer before plan benefits, C2 disclaimer complete, C3 scope of
    appointment confirmed, C4 doctors and prescriptions asked before
    recommending, C5 didn't claim to be Medicare, C6 key terms reviewed before
    enrolling (compliance); A1 quoted premium matches plan sheet (accuracy);
    O1 enrollment or booked follow-up (outcome)."""
    return run(queries.misses_by_check, check_type=check_type, campaign=campaign,
               start=check_date(start, "start"), end=check_date(end, "end"))


@mcp.tool(annotations=READ_ONLY)
def search_calls(
    check_id: Optional[CheckId] = None,
    verdict: Optional[Literal["pass", "fail", "na", "unclear"]] = None,
    campaign: Optional[Campaign] = None,
    agent_id: Optional[str] = None,
    limit: int = 25,
) -> list[dict]:
    """Find specific calls. Combine any filters, e.g. check_id="C1" and
    verdict="fail" for every call that gave the TPMO disclaimer too late or not
    at all. Returns call IDs with campaign, agent, length, qualified and
    qa_pass (1 = yes). At most 50 calls. Use get_call for one call's details.
    Agent IDs look like A-03. See compliance_misses for what each check ID means."""
    if agent_id is not None and not re.fullmatch(r"A-\d{2}", agent_id):
        raise ToolError(f"agent_id looks like A-03, not {agent_id!r}")
    return run(queries.find_calls, check_id=check_id, verdict=verdict, campaign=campaign,
               agent_id=agent_id, limit=limit)


@mcp.tool(annotations=READ_ONLY)
def get_call(call_id: str, include_transcript: bool = False) -> dict:
    """Everything about one call: campaign, agent, length, whether it's
    qualified and passed QA, and every check's verdict with the grader's
    evidence (timestamps and quotes). Use to explain why a call passed or
    failed. Set include_transcript=True only when the full conversation is
    needed, since it's long. Call IDs look like C-0001."""
    if not re.fullmatch(r"C-\d{4}", call_id):
        raise ToolError(f"call_id looks like C-0001, not {call_id!r}. Use search_calls to find calls.")
    detail = run(queries.call_detail, call_id, include_transcript=include_transcript)
    if detail is None:
        raise ToolError(f"No call {call_id}. Use search_calls to find calls.")
    return detail


@mcp.tool(annotations=READ_ONLY)
def agent_scorecard() -> list[dict]:
    """Calls, compliance misses and QA pass rate for each agent, most misses
    first. Use for coaching questions like "which agents need help?". Agents
    were assigned at random in this synthetic data, so differences between
    them aren't a real pattern."""
    return run(queries.agent_scorecard)


if __name__ == "__main__":
    mcp.run()
