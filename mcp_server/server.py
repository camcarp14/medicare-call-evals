"""MCP server for the Medicare call evals.

Claude Desktop starts this file in the background and talks to it. Each
function marked @mcp.tool() becomes a tool Claude can call, and its docstring
is the description Claude reads to decide when to use it.

The six question tools are read-only: analytics.db is opened read-only, every
value Claude sends goes into the SQL as a parameter, and Claude never writes SQL.
The three batch tools can grade new calls and draft a conversion batch, but
there is deliberately no tool that approves one: a person does that with
approve.py. Every tool call is written to the audit log in ops.db.
All data here is synthetic.
"""

import functools
import json
import re
import sqlite3
from pathlib import Path
from typing import Literal, Optional

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

import load
import ops
import queries

# Found relative to this file, because Claude Desktop starts the server from its own folder.
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "analytics.db"

CheckId = Literal["Q1", "Q2", "Q3", "C1", "C2", "C3", "C4", "C5", "C6", "A1", "O1"]
Campaign = Literal[tuple(load.CAMPAIGNS)]
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITES_OPS = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)

mcp = MCPServer(
    "medicare-call-evals",
    instructions=(
        "Answers questions about 80 graded, SYNTHETIC Medicare sales calls. "
        "Start with get_overview. Every number comes from these tools; don't estimate. "
        "You can grade new calls and draft conversion batches, but you cannot approve them: "
        "a person approves batches outside this chat with approve.py."
    ),
)


def audited(fn):
    """Write every tool call, its arguments and its outcome to ops.db's audit log."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        outcome = "ok"
        try:
            return fn(*args, **kwargs)
        except Exception as err:
            outcome = f"error: {err}"
            raise
        finally:
            db = ops.connect()
            try:
                ops.audit(db, "claude", fn.__name__, kwargs, outcome)
            finally:
                db.close()
    return wrapper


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
@audited
def get_overview() -> dict:
    """Start here. Headline numbers for all graded calls: total calls, qualified
    calls, how many a 90-second duration rule would count as conversions, how
    many of those are false conversions, how many passed QA, and which grading
    run (prompt version, model, rubric version) the numbers come from."""
    return run(queries.overview)


@mcp.tool(annotations=READ_ONLY)
@audited
def qualified_rate(by: Literal["campaign", "keyword", "agent", "week"] = "campaign") -> list[dict]:
    """Qualified-call rate grouped by campaign, keyword, agent or week, next to
    what a 90-second duration rule would report. Use for questions about lead
    quality, false conversions, or which campaigns or keywords bring good calls.

    A call is qualified when the caller is Medicare-eligible (Q1), in the
    service area (Q2) and shopping for a plan (Q3). false_conversions are calls
    the duration rule counts that aren't qualified. Weeks start on Monday."""
    return run(queries.qualified_rate, by=by)


@mcp.tool(annotations=READ_ONLY)
@audited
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
@audited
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
@audited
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
@audited
def agent_scorecard() -> list[dict]:
    """Calls, compliance misses and QA pass rate for each agent, most misses
    first. Use for coaching questions like "which agents need help?". Agents
    were assigned at random in this synthetic data, so differences between
    them aren't a real pattern."""
    return run(queries.agent_scorecard)


def with_ops(fn, *args, **kwargs):
    db = ops.connect()
    try:
        return fn(db, *args, **kwargs)
    except ValueError as err:
        raise ToolError(str(err))
    finally:
        db.close()


@mcp.tool(annotations=WRITES_OPS)
@audited
def grade_new_calls() -> dict:
    """Grade any new calls waiting in the inbox folder, using the same grader
    and rubric as the original 80 calls. Calls already graded are skipped, so
    it's safe to run again. Returns how many were graded, how many qualified,
    and each call's failed checks. Costs a fraction of a cent per new call.
    New calls are tracked separately from the original 80; the question tools
    above don't include them."""
    return with_ops(ops.grade_new_calls)


@mcp.tool(annotations=WRITES_OPS)
@audited
def draft_conversion_batch() -> dict:
    """Draft an offline-conversion batch from new calls that are qualified and
    fully graded and aren't in a batch yet. Writes a draft file and returns the
    batch ID, number of conversions and total value. If a draft is already
    waiting, returns that one instead. You cannot approve or release a batch:
    tell the user the exact approve.py command from the result's to_approve field."""
    return with_ops(ops.draft_batch)


@mcp.tool(annotations=READ_ONLY)
@audited
def batch_status(batch_id: Optional[str] = None) -> list[dict]:
    """Status of conversion batches: draft (waiting for a person to approve),
    approved, or rejected, with who decided and when. Pass a batch ID like
    B-0001 for one batch, or nothing for all of them."""
    if batch_id is None:
        return with_ops(ops.list_batches)
    if not re.fullmatch(r"B-\d{4}", batch_id):
        raise ToolError(f"batch_id looks like B-0001, not {batch_id!r}")
    info = with_ops(ops.batch_info, batch_id)
    if info is None:
        raise ToolError(f"No batch {batch_id}.")
    return [info]


if __name__ == "__main__":
    mcp.run()
