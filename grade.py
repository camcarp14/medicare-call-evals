"""Grade calls against the rubric.

Each call gets ONE judge request. The judge pulls out raw facts (ZIP,
timestamps, quoted premiums) and grades the judgment checks. Plain code then
grades the hybrid checks (Q2, A1, C1) from those facts.

Usage:
  python grade.py                          grade the tuning set
  python grade.py --limit 3                try three calls first
  python grade.py --calls C-0004,C-0021    grade specific calls
  python grade.py --set holdout --final    the final measurement (Phase 5)
  python grade.py --model claude-haiku-5-5 try a cheaper judge

Writes:
  data/evals.db        SQLite: runs, judge replies, and every verdict
  data/results.csv     the verdicts from this run, one row per call per check

Re-running is cheap: a judge reply is reused when the transcript, model,
prompt version and rubric version are all unchanged. Change any of them and
the call is graded again.
"""

import argparse
import csv
import hashlib
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import yaml
from anthropic import Anthropic
from dotenv import load_dotenv
from pydantic import ValidationError

from schema import JudgeOutput

MODEL = "claude-sonnet-5-5"
PROMPT_VERSION = "judge-v2"     # bump whenever you change JUDGE_INSTRUCTIONS or rubric.yaml
# judge-v1: first run, rubric v2. judge-v2: rubric v3 (Q3 covers curious callers).

# USD per million tokens. Thinking tokens bill as output.
# Source: platform.claude.com/docs/en/about-claude/pricing (Oct 2026)
PRICES = {"claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_write": 2.50, "cache_read": 0.10},
          "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_write": 0.125, "cache_read": 0.01}}

DATA = Path("data")
DB_FILE = DATA / "evals.db"
RESULTS_CSV = DATA / "results.csv"


# ---------------------------------------------------------------- inputs

def load_inputs():
    rubric = yaml.safe_load(open("rubric.yaml", encoding="utf-8"))
    calls = {}
    for line in (DATA / "calls.jsonl").read_text(encoding="utf-8").splitlines():
        if line:
            c = json.loads(line)
            calls[c["call_id"]] = c
    with open(DATA / "service_area.csv", encoding="utf-8") as f:
        zips = {row["zip"] for row in csv.DictReader(f)}
    with open(DATA / "plan_sheet.csv", encoding="utf-8") as f:
        plans = {row["plan_id"]: row for row in csv.DictReader(f)}
    plan_sheet_text = (DATA / "plan_sheet.csv").read_text(encoding="utf-8")
    split = json.loads((DATA / "split.json").read_text(encoding="utf-8"))
    return rubric, calls, zips, plans, plan_sheet_text, split


def transcript_hash(call):
    return hashlib.sha256(json.dumps(call["transcript"], sort_keys=True).encode()).hexdigest()[:16]


def render_transcript(call):
    return "\n".join(f"[{t['t']}] {t['speaker'].upper()}: {t['text']}" for t in call["transcript"])


# ---------------------------------------------------------------- the judge prompt

JUDGE_INSTRUCTIONS = """You are a QA reviewer grading transcripts of Medicare insurance sales calls
against a rubric. Grade only from the transcript. If something isn't in the
transcript, it didn't happen.

## Part 1: pull out facts
Fill in the "facts" object:
- caller_zip: the ZIP code where the person being enrolled lives, as finally
  given on the call (use the corrected one if they correct it). null if never given.
- zip_evidence: the timestamp and quote where the ZIP is given, or "not given".
- disclaimer_t: timestamp of the turn where the agent starts the TPMO
  disclaimer (any version of "we do not offer every plan available in your
  area"). null if it never comes.
- first_benefit_t: timestamp of the FIRST turn where the agent discusses a
  specific plan's benefits or costs (premium, copays, deductible, max
  out-of-pocket, extras like dental for that plan). General statements such as
  "most plans include dental" do not count. null if it never happens.
- timing_evidence: short quotes supporting both timestamps.
- premiums: every monthly premium the agent quotes for a specific plan, with
  timestamp, the plan as the agent said it, the matching plan_id from the plan
  sheet (null if it matches nothing), and the dollar amount. If the agent
  corrects a quote, list only the corrected one. Empty list if none.

## Part 2: grade the checks
For each check below, in order, exactly once:
1. evidence: the timestamp and a short quote that decides it, or what is
   missing. Write this BEFORE deciding.
2. verdict: "pass", "fail" or "na". "pass" always means the good thing
   happened. Use "na" only when the check's applies_when or na_when says so.
3. confidence: "high", "medium" or "low".
Apply each definition literally, including its edge cases.

## Plan sheet
{plan_sheet}
## Checks
{checks_yaml}
## Output
Return only JSON, no other text:
{{"call_id": "...",
 "facts": {{"caller_zip": "53703", "zip_evidence": "...", "disclaimer_t": "01:40",
           "first_benefit_t": "02:30", "timing_evidence": "...",
           "premiums": [{{"t": "03:12", "plan_as_said": "the Silver plan",
                          "plan_id": "LKS-SLV-27", "monthly_premium": 0.0}}]}},
 "checks": [{{"id": "Q1", "evidence": "...", "verdict": "pass", "confidence": "high"}}]}}"""


def build_system_prompt(llm_checks, plan_sheet_text):
    keep = ("id", "name", "question", "applies_when", "pass_when", "fail_when", "na_when",
            "recommendation_means", "pass_example", "fail_example", "edge_cases")
    trimmed = [{k: c[k] for k in keep if k in c} for c in llm_checks]
    checks_yaml = yaml.safe_dump(trimmed, sort_keys=False, allow_unicode=True, width=100)
    return JUDGE_INSTRUCTIONS.format(plan_sheet=plan_sheet_text, checks_yaml=checks_yaml)


# ---------------------------------------------------------------- calling the judge

def parse_reply(text, call_id, llm_ids):
    start, end = text.find("{"), text.rfind("}")
    out = JudgeOutput.model_validate_json(text[start:end + 1])
    got = [c.id for c in out.checks]
    if sorted(got) != sorted(llm_ids):
        raise ValueError(f"expected checks {llm_ids}, got {got}")
    if out.call_id != call_id:
        raise ValueError(f"call_id mismatch: {out.call_id}")
    return out


def judge_call(client, system, call, llm_ids):
    """One judge request, plus one retry that shows the model its mistake."""
    usage = {"input": 0, "output": 0, "cache_write": 0, "cache_read": 0}
    messages = [{"role": "user",
                 "content": f"Call ID: {call['call_id']}\n\nTranscript:\n{render_transcript(call)}"}]
    started = time.time()
    text, error = "", None
    for attempt in (1, 2):
        try:
            reply = client.messages.create(
                model=MODEL, max_tokens=8000,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=messages,
            )
        except Exception as err:          # network or API error: count it, don't crash the run
            error = f"API error: {err}"
            break
        u = reply.usage
        usage["input"] += u.input_tokens
        usage["output"] += u.output_tokens
        usage["cache_write"] += getattr(u, "cache_creation_input_tokens", 0) or 0
        usage["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        text = "".join(b.text for b in reply.content if b.type == "text")
        try:
            parsed = parse_reply(text, call["call_id"], llm_ids)
            return {"ok": True, "parsed": parsed, "raw": text, "error": None,
                    "usage": usage, "seconds": time.time() - started}
        except (ValidationError, ValueError) as err:
            error = f"attempt {attempt}: {str(err)[:500]}"
            if text.strip():
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": "That reply didn't match the required "
                              f"format: {str(err)[:500]}\nReply again with only the corrected JSON."}]
    return {"ok": False, "parsed": None, "raw": text, "error": error,
            "usage": usage, "seconds": time.time() - started}


def cost_usd(usage, model=None):
    p = PRICES[model or MODEL]
    return (usage["input"] * p["input"] + usage["output"] * p["output"]
            + usage["cache_write"] * p["cache_write"] + usage["cache_read"] * p["cache_read"]) / 1e6


# ---------------------------------------------------------------- code checks

def to_seconds(ts):
    secs = 0
    for part in ts.strip().split(":"):
        secs = secs * 60 + int(part)
    return secs


def grade_q2(facts, zips, plans):
    if not facts.caller_zip:
        return "fail", "No ZIP captured on the call."
    if facts.caller_zip in zips:
        return "pass", f"ZIP {facts.caller_zip} is in the service area ({facts.zip_evidence})."
    return "fail", f"ZIP {facts.caller_zip} is not in the service area ({facts.zip_evidence})."


def grade_a1(facts, zips, plans):
    if not facts.premiums:
        return "na", "No premium quoted."
    problems, ok = [], []
    for q in facts.premiums:
        if not q.plan_id or q.plan_id not in plans:
            problems.append(f"{q.t} '{q.plan_as_said}' is not on the plan sheet")
            continue
        sheet = float(plans[q.plan_id]["monthly_premium"])
        if abs(sheet - q.monthly_premium) > 0.005:
            problems.append(f"{q.t} {q.plan_id} quoted ${q.monthly_premium:.2f}, sheet says ${sheet:.2f}")
        else:
            ok.append(f"{q.t} {q.plan_id} ${q.monthly_premium:.2f} matches")
    if problems:
        return "fail", "; ".join(problems)
    return "pass", "; ".join(ok)


def grade_c1(facts, zips, plans):
    if not facts.first_benefit_t:
        return "na", "No plan-specific benefits discussed."
    if not facts.disclaimer_t:
        return "fail", f"Benefits at {facts.first_benefit_t}, no disclaimer given."
    d, b = to_seconds(facts.disclaimer_t), to_seconds(facts.first_benefit_t)
    verdict = "pass" if d <= b else "fail"
    return verdict, f"Disclaimer {facts.disclaimer_t}, first benefits {facts.first_benefit_t}. {facts.timing_evidence}"


CODE_GRADERS = {"Q2": grade_q2, "A1": grade_a1, "C1": grade_c1}


def verdicts_for(call_id, judged, check_order, zips, plans):
    """Turn one judge reply into a verdict row for every check."""
    rows = []
    if not judged["ok"]:
        for cid in check_order:
            rows.append((cid, "unclear", "low", f"Judge failed: {judged['error']}", "error"))
        return rows
    out = judged["parsed"]
    by_id = {c.id: c for c in out.checks}
    for cid in check_order:
        if cid in CODE_GRADERS:
            verdict, evidence = CODE_GRADERS[cid](out.facts, zips, plans)
            rows.append((cid, verdict, "high", evidence, "code"))
        else:
            c = by_id[cid]
            rows.append((cid, c.verdict, c.confidence, c.evidence, "llm"))
    return rows


# ---------------------------------------------------------------- database

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT, seconds REAL, model TEXT, prompt_version TEXT, rubric_version INTEGER,
  call_set TEXT, n_calls INTEGER, n_cached INTEGER, n_failed INTEGER,
  input_tokens INTEGER, output_tokens INTEGER, cache_write_tokens INTEGER,
  cache_read_tokens INTEGER, cost_usd REAL);
CREATE TABLE IF NOT EXISTS judgments (
  call_id TEXT, transcript_hash TEXT, model TEXT, prompt_version TEXT, rubric_version INTEGER,
  run_id INTEGER, ok INTEGER, raw_reply TEXT, error TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cache_write_tokens INTEGER, cache_read_tokens INTEGER,
  cost_usd REAL, seconds REAL, created_at TEXT,
  PRIMARY KEY (call_id, transcript_hash, model, prompt_version, rubric_version));
CREATE TABLE IF NOT EXISTS results (
  call_id TEXT, model TEXT, prompt_version TEXT, rubric_version INTEGER, check_id TEXT,
  verdict TEXT, confidence TEXT, evidence TEXT, graded_by TEXT, run_id INTEGER,
  PRIMARY KEY (call_id, model, prompt_version, rubric_version, check_id));
"""


def cached_judgment(db, call_id, thash, rubric_version, llm_ids):
    row = db.execute(
        "SELECT raw_reply FROM judgments WHERE call_id=? AND transcript_hash=? AND model=? "
        "AND prompt_version=? AND rubric_version=? AND ok=1",
        (call_id, thash, MODEL, PROMPT_VERSION, rubric_version)).fetchone()
    if not row:
        return None
    return {"ok": True, "parsed": parse_reply(row[0], call_id, llm_ids), "raw": row[0], "error": None}


# ---------------------------------------------------------------- main

def main():
    global MODEL
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["tune", "holdout", "all"], default="tune")
    ap.add_argument("--final", action="store_true", help="required to grade the holdout set")
    ap.add_argument("--calls", help="comma-separated call IDs (overrides --set)")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--model", choices=sorted(PRICES), default=MODEL)
    args = ap.parse_args()
    MODEL = args.model

    rubric, calls, zips, plans, plan_sheet_text, split = load_inputs()
    rubric_version = rubric["version"]
    check_order = [c["id"] for c in rubric["checks"]]
    hybrid = {c["id"] for c in rubric["checks"] if c["graded_by"] == "hybrid"}
    if hybrid != set(CODE_GRADERS):
        raise SystemExit(f"Rubric hybrid checks {sorted(hybrid)} don't match code graders {sorted(CODE_GRADERS)}")
    llm_checks = [c for c in rubric["checks"] if c["id"] not in CODE_GRADERS]
    llm_ids = [c["id"] for c in llm_checks]

    if args.calls:
        ids, call_set = [c.strip() for c in args.calls.split(",")], "custom"
    elif args.set == "holdout" and not args.final:
        raise SystemExit("The holdout set is your final measurement. Add --final if you really mean it.")
    else:
        ids = sorted(calls) if args.set == "all" else split[args.set]
        call_set = args.set
    ids = [i for i in ids if i in calls][: args.limit or None]

    db = sqlite3.connect(DB_FILE)
    db.executescript(SCHEMA)
    started = time.time()
    run_id = db.execute("INSERT INTO runs (started_at, model, prompt_version, rubric_version, call_set) "
                        "VALUES (?,?,?,?,?)",
                        (datetime.now(timezone.utc).isoformat(timespec="seconds"), MODEL,
                         PROMPT_VERSION, rubric_version, call_set)).lastrowid
    db.commit()

    judged, to_send = {}, []
    for cid in ids:
        hit = cached_judgment(db, cid, transcript_hash(calls[cid]), rubric_version, llm_ids)
        if hit:
            judged[cid] = hit
        else:
            to_send.append(cid)
    print(f"{len(ids)} calls: {len(judged)} cached, {len(to_send)} to grade "
          f"({MODEL}, {PROMPT_VERSION}, rubric v{rubric_version})")

    totals = {"input": 0, "output": 0, "cache_write": 0, "cache_read": 0}
    failed = []
    if to_send:
        load_dotenv()
        client = Anthropic()
        system = build_system_prompt(llm_checks, plan_sheet_text)
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(judge_call, client, system, calls[cid], llm_ids): cid for cid in to_send}
            for n, fut in enumerate(as_completed(futures), 1):
                cid = futures[fut]
                res = fut.result()
                judged[cid] = res
                for k in totals:
                    totals[k] += res["usage"][k]
                status = "ok" if res["ok"] else f"FAILED ({res['error']})"
                print(f"  [{n}/{len(to_send)}] {cid}  {res['seconds']:.0f}s  ${cost_usd(res['usage']):.4f}  {status}")
                if not res["ok"]:
                    failed.append(cid)
                u = res["usage"]
                # INSERT OR REPLACE so a failed attempt gets overwritten by a later success
                db.execute("INSERT OR REPLACE INTO judgments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (cid, transcript_hash(calls[cid]), MODEL, PROMPT_VERSION, rubric_version,
                            run_id, int(res["ok"]), res["raw"], res["error"],
                            u["input"], u["output"], u["cache_write"], u["cache_read"],
                            cost_usd(u), res["seconds"],
                            datetime.now(timezone.utc).isoformat(timespec="seconds")))
                db.commit()

    # Code checks re-run every time, even on cached judge replies, so a fix to
    # a code check takes effect without paying for the judge again.
    out_rows = []
    for cid in ids:
        for check_id, verdict, conf, evidence, graded_by in verdicts_for(cid, judged[cid], check_order, zips, plans):
            db.execute("INSERT OR REPLACE INTO results VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (cid, MODEL, PROMPT_VERSION, rubric_version, check_id,
                        verdict, conf, evidence, graded_by, run_id))
            out_rows.append({"call_id": cid, "check_id": check_id, "verdict": verdict,
                             "confidence": conf, "graded_by": graded_by, "evidence": evidence,
                             "model": MODEL, "prompt_version": PROMPT_VERSION,
                             "rubric_version": rubric_version})

    run_cost = cost_usd(totals)
    db.execute("UPDATE runs SET seconds=?, n_calls=?, n_cached=?, n_failed=?, input_tokens=?, "
               "output_tokens=?, cache_write_tokens=?, cache_read_tokens=?, cost_usd=? WHERE run_id=?",
               (time.time() - started, len(ids), len(ids) - len(to_send), len(failed),
                totals["input"], totals["output"], totals["cache_write"], totals["cache_read"],
                run_cost, run_id))
    db.commit()
    db.close()

    with open(RESULTS_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0]) if out_rows else ["call_id"])
        w.writeheader()
        w.writerows(out_rows)

    counts = {}
    for r in out_rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    print(f"\nRun {run_id} done in {time.time() - started:.0f}s. Cost ${run_cost:.4f}. "
          f"Verdicts: {counts}")
    if failed:
        print(f"Judge failed after retry on: {', '.join(failed)}. Marked 'unclear'. Re-run to retry.")
    print(f"Wrote {len(out_rows)} rows to {RESULTS_CSV} and to {DB_FILE}")


if __name__ == "__main__":
    main()
