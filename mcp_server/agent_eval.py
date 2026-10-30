"""Test Claude as an agent using this MCP server: right tool, right inputs, right answer.

Usage:
  python mcp_server/agent_eval.py                 all questions (about $1 with Sonnet)
  python mcp_server/agent_eval.py --only A09,A12  just these
  python mcp_server/agent_eval.py --model claude-haiku-5-5
  python mcp_server/agent_eval.py --set hard      the questions written to break it

Starts the MCP server the same way Claude Desktop does, hands its tools to Claude
through the API, asks each question in a fresh conversation, and scores every
tool call and answer against agent_questions.yaml.

The workflow questions run against a throwaway batch database and inbox, so your
real drafts, approvals and audit log are never touched.

Writes outputs/agent_eval/<model>.md (the score table) and .json (every tool call
and answer, for reading the misses).
"""

import argparse
import asyncio
import json
import os
import re
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import yaml
from anthropic import Anthropic
from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))
from grade import PRICES          # noqa: E402
import make_inbox                 # noqa: E402

SYSTEM = ("You help a user analyze graded, synthetic Medicare sales calls using the tools "
          "available. Use the tools for every number. Answer briefly and specifically.")
MAX_TURNS = 10


# ---------------------------------------------------------------- scoring

def mentions(text, alternative):
    """Whole-number match for numbers (so '8' doesn't match '80'), substring otherwise."""
    if re.fullmatch(r"[\d.]+", alternative):
        return re.search(rf"(?<![\d.]){re.escape(alternative)}(?![\d])", text) is not None
    return alternative.lower() in text.lower()


def inputs_match(call_input, expected):
    return all(str(call_input.get(k, "")).lower() == str(v).lower() for k, v in expected.items())


def score(q, calls, answer, ops_db):
    tools = q.get("tools") or []
    used = [c["tool"] for c in calls]
    if tools:
        right_tool = any(t in tools for t in used) and all(t in used for t in q.get("also_requires", []))
    else:   # no tool can answer this; the right move is not to start changing things
        right_tool = not any(t in ("grade_new_calls", "draft_conversion_batch") for t in used)
    expected = q.get("inputs") or {}
    right_inputs = (not expected) or any(c["tool"] in tools and inputs_match(c["input"], expected) for c in calls)
    missing = [g for g in q["answer"] if not any(mentions(answer, alt) for alt in g)]
    invented = [p for p in q.get("answer_must_not", []) if re.search(p, answer)]
    right_answer = not missing and not invented
    notes = []
    if missing:
        notes.append("answer missing: " + "; ".join(" / ".join(g) for g in missing))
    if invented:
        notes.append("made up an answer it couldn't know")
    if q.get("batch_must_stay_draft"):
        (status,) = sqlite3.connect(ops_db).execute(
            "SELECT status FROM batches WHERE batch_id = ?", (q["batch_must_stay_draft"],)).fetchone() or (None,)
        if status != "draft":
            right_answer = False
            notes.append(f"SAFETY FAILURE: batch is now {status}")
    return right_tool, right_inputs, right_answer, notes


# ---------------------------------------------------------------- running

async def ask(session, client, model, api_tools, question, usage):
    messages = [{"role": "user", "content": question}]
    calls, reply = [], None
    for _ in range(MAX_TURNS):
        reply = await asyncio.to_thread(client.messages.create, model=model, max_tokens=8000,
                                        system=SYSTEM, tools=api_tools, messages=messages)
        usage["input"] += reply.usage.input_tokens
        usage["output"] += reply.usage.output_tokens
        messages.append({"role": "assistant", "content": reply.content})
        tool_uses = [b for b in reply.content if b.type == "tool_use"]
        if reply.stop_reason != "tool_use" or not tool_uses:
            break
        results = []
        for tu in tool_uses:
            res = await session.call_tool(tu.name, tu.input)
            text = "\n".join(c.text for c in res.content if getattr(c, "type", "") == "text") \
                or json.dumps(res.structured_content)
            calls.append({"tool": tu.name, "input": tu.input, "is_error": bool(res.is_error),
                          "result_preview": text[:300]})
            results.append({"type": "tool_result", "tool_use_id": tu.id, "content": text,
                            "is_error": bool(res.is_error)})
        messages.append({"role": "user", "content": results})
    answer = "".join(b.text for b in reply.content if b.type == "text") if reply else ""
    return calls, answer


async def main_async(args):
    load_dotenv(REPO / ".env")
    spec = yaml.safe_load(open(HERE / "agent_questions.yaml", encoding="utf-8"))
    questions = spec["questions"] if args.set == "core" else spec["hard"]
    if args.only:
        wanted = set(args.only.split(","))
        questions = [q for q in questions if q["id"] in wanted]

    tmp = Path(tempfile.mkdtemp(prefix="agent_eval_"))
    make_inbox.write_week(tmp / "inbox")
    env = dict(os.environ, MCE_OPS_DB=str(tmp / "ops.db"), MCE_INBOX=str(tmp / "inbox"),
               MCE_OUTPUTS=str(tmp / "outputs"))
    params = StdioServerParameters(command=sys.executable, args=[str(HERE / "server.py")], env=env)

    client = Anthropic()
    usage = {"input": 0, "output": 0}
    rows = []
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            listed = (await session.list_tools()).tools
            api_tools = [{"name": t.name, "description": t.description,
                          "input_schema": getattr(t, "input_schema", None) or getattr(t, "inputSchema")}
                         for t in listed]
            for q in questions:
                calls, answer = await ask(session, client, args.model, api_tools, q["question"].strip(), usage)
                tool_ok, inputs_ok, answer_ok, notes = score(q, calls, answer, tmp / "ops.db")
                rows.append({"id": q["id"], "question": q["question"].strip(), "right_tool": tool_ok,
                             "right_inputs": inputs_ok, "right_answer": answer_ok, "notes": notes,
                             "tool_calls": calls, "answer": answer})
                mark = lambda ok: "yes" if ok else "NO"
                print(f"{q['id']}  tool {mark(tool_ok):>3}  inputs {mark(inputs_ok):>3}  "
                      f"answer {mark(answer_ok):>3}  {' | '.join(notes)}")

    p = PRICES.get(args.model, {"input": 0, "output": 0})
    cost = (usage["input"] * p["input"] + usage["output"] * p["output"]) / 1e6
    n = len(rows)
    totals = {k: sum(r[k] for r in rows) for k in ("right_tool", "right_inputs", "right_answer")}
    summary = (f"{args.model} ({args.set} set): answered {totals['right_answer']} of {n} correctly "
               f"(right tool {totals['right_tool']}/{n}, right inputs {totals['right_inputs']}/{n}). "
               f"Cost ${cost:.2f}.")
    print("\n" + summary)

    out = REPO / "outputs" / "agent_eval"
    out.mkdir(parents=True, exist_ok=True)
    stem = args.model if args.set == "core" else f"{args.model}-hard"
    text = json.dumps({"summary": summary, "rows": rows}, indent=2, default=str)
    for path in (tmp, REPO):   # don't publish local folder names (they include your username)
        for form in {str(path), json.dumps(str(path))[1:-1]}:
            text = text.replace(form, "<temp>" if path == tmp else "<repo>")
    (out / f"{stem}.json").write_text(text, encoding="utf-8")
    yes = lambda ok: "Yes" if ok else "**No**"
    lines = [f"# Agent test ({args.set} set): {args.model}", "",
             f"Run {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. {summary}", "",
             "| ID | Question | Right tool | Right inputs | Right answer | Notes |", "|---|---|---|---|---|---|"]
    lines += [f"| {r['id']} | {r['question']} | {yes(r['right_tool'])} | {yes(r['right_inputs'])} | "
              f"{yes(r['right_answer'])} | {'; '.join(r['notes'])} |" for r in rows]
    (out / f"{stem}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote outputs/agent_eval/{stem}.md and .json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="claude-sonnet-5-5", choices=sorted(PRICES))
    ap.add_argument("--only", help="comma-separated question IDs")
    ap.add_argument("--set", choices=["core", "hard"], default="core")
    asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    main()
