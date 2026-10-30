"""Generate synthetic Medicare enrollment calls.

Reads scenarios.yaml, rubric.yaml and the reference files in data/, asks
Claude to write each call, and saves:
  data/calls.jsonl   one call per line, shaped like a call-tracking export
  data/truth.json    the planted verdicts for each call, keyed by call_id

Usage:
  python generate.py --limit 2       try two calls first
  python generate.py                 generate every call that's still missing
  python generate.py --redo C-0042   throw out one call and write it again

Re-running is safe: calls that already exist are skipped, so you never pay
for the same call twice.
"""

import argparse
import csv
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from anthropic import Anthropic
from dotenv import load_dotenv

MODEL = "claude-sonnet-5-5"
PROMPT_VERSION = "gen-v1"   # bump this whenever you change the prompt
SEED = 2027                 # same seed = same callers, agents and ZIPs

DATA = Path("data")
CALLS_FILE = DATA / "calls.jsonl"
TRUTH_FILE = DATA / "truth.json"

DISCLAIMER = (
    "We do not offer every plan available in your area. Currently we "
    "represent 3 organizations which offer 12 products in your area. Please "
    "contact Medicare.gov or 1-800-MEDICARE to get information on all of "
    "your options."
)

CALLER_NAMES = ["Linda", "Robert", "Patricia", "James", "Barbara", "Gary",
                "Carol", "Dennis", "Sharon", "Larry", "Diane", "Ronald",
                "Janet", "Kenneth", "Judy", "Wayne", "Donna", "Roger"]
CALLER_STYLES = ["chatty, tells side stories",
                 "brisk and to the point",
                 "a little hard of hearing, asks the agent to repeat things",
                 "anxious about picking the wrong plan",
                 "skeptical, asks what the catch is",
                 "friendly but easily sidetracked"]
AGENT_NAMES = ["Dana", "Marcus", "Priya", "Tom", "Keisha", "Luis", "Erin", "Sam"]
AGENT_STYLES = ["warm and patient", "efficient and a little scripted",
                "friendly and casual", "calm and thorough"]

KEYWORDS = {
    "MA_Brand_Search": ["northwind benefits medicare", "northwind benefits phone number"],
    "MA_Nonbrand_Search": ["medicare advantage plans near me",
                           "best medicare advantage plans 2027",
                           "medicare advantage plans madison wi"],
    "PDP_Nonbrand_Search": ["medicare part d plans 2027", "cheapest medicare drug plan"],
    "Member_Brand_Search": ["lakeshore health plans member services",
                            "lakeshore medicare phone number"],
}

# AEP 2027: Oct 15 - Dec 7, 2026. Stored in UTC, like most exports.
AEP_START = datetime(2026, 10, 15, 13, 0, tzinfo=timezone.utc)
AEP_DAYS = 53


# ---------------------------------------------------------------- loading

def load_inputs():
    rubric = yaml.safe_load(open("rubric.yaml", encoding="utf-8"))
    check_ids = [c["id"] for c in rubric["checks"]]
    verdicts = set(rubric["verdicts"])

    spec = yaml.safe_load(open("scenarios.yaml", encoding="utf-8"))
    default_variants = spec["defaults"]["variants"]

    # Catch typos now, before spending money on API calls.
    for s in spec["scenarios"]:
        for check, verdict in s["expect"].items():
            if check not in check_ids:
                raise ValueError(f"{s['id']}: unknown check {check!r}")
            if verdict not in verdicts or verdict == "pass":
                raise ValueError(f"{s['id']}: {check} has bad verdict {verdict!r}")

    with open(DATA / "service_area.csv", encoding="utf-8") as f:
        zips = [row["zip"] for row in csv.DictReader(f)]
    plan_sheet = (DATA / "plan_sheet.csv").read_text(encoding="utf-8")

    return spec["scenarios"], default_variants, check_ids, zips, plan_sheet


def build_jobs(scenarios, default_variants, zips):
    """One job per call. Each job's random details come from its own seed,
    so a job always gets the same caller and agent no matter the run order."""
    jobs = []
    for s in scenarios:
        for v in range(1, s.get("variants", default_variants) + 1):
            key = f"{s['id']}-v{v}"
            rng = random.Random(f"{SEED}-{key}")
            age = s["age"] if isinstance(s["age"], int) else rng.randint(*s["age"])
            jobs.append({
                "key": key,
                "scenario": s,
                "age": age,
                "zip": s.get("zip") or rng.choice(zips),
                "caller_name": rng.choice(CALLER_NAMES),
                "caller_style": rng.choice(CALLER_STYLES),
                "agent_name": rng.choice(AGENT_NAMES),
                "agent_style": rng.choice(AGENT_STYLES),
                "keyword": rng.choice(KEYWORDS[s["campaign"]]),
                "started_at": AEP_START + timedelta(
                    days=rng.randrange(AEP_DAYS), minutes=rng.randrange(11 * 60)),
                "agent_id": f"A-{rng.randint(1, 12):02d}",
            })
    return jobs


# ---------------------------------------------------------------- prompts

def system_prompt(plan_sheet):
    return f"""You write realistic, fully invented transcripts of inbound phone calls to
Northwind Benefits, a licensed insurance agency that sells Medicare plans.
The transcripts are test data for a call quality system.

## Reference facts
- Northwind represents 3 organizations offering 12 products in the caller's area.
- Only the plans in this plan sheet exist. Quote premiums exactly as listed.

{plan_sheet}
## Default agent behavior
Unless the scenario says otherwise, the agent does everything right, in this order:
1. Greets the caller, gives their first name, and says they're a licensed
   insurance agent with Northwind Benefits.
2. Intake: the caller's name, ZIP code, and whether they have Medicare Parts
   A and B (or when their Medicare starts).
3. Scope of appointment: names the product types to discuss (for example
   Medicare Advantage and Part D) and gets the caller's yes before any plan talk.
4. Reads this disclaimer word for word before discussing any specific plan's
   benefits or costs:
   "{DISCLAIMER}"
5. Needs assessment: asks about the caller's doctors and their prescription drugs.
6. Recommends a plan from the plan sheet and quotes its exact monthly premium.
7. Ends the call the way the scenario says. Before submitting any enrollment,
   the agent reviews the key terms (premium, doctor network, copays, drug
   coverage, start date) and gets the caller's OK.
The agent never says or implies they work for Medicare or the government.

## Writing rules
- Spoken language only: filler words, interruptions, small talk, mishearings.
  No narration, stage directions, sound effects or timestamps.
- Never mention compliance, QA, rules, scenarios, or that this is a test.
- Planted mistakes must sound like a normal busy agent, not an obvious error.
- Invented people only. Never use real insurance company names.
- Aim for the target length at about 150 spoken words per minute.
- When the agent puts the caller on hold, add "hold_sec" to that agent turn.

## Output
Return only JSON, no other text, in this shape:
{{"turns": [
  {{"speaker": "agent", "text": "..."}},
  {{"speaker": "caller", "text": "..."}},
  {{"speaker": "agent", "text": "Let me pull that up, one moment.", "hold_sec": 90}}
]}}"""


def user_prompt(job):
    s = job["scenario"]
    plants = "\n".join(f"- {p}" for p in s["plant"]) or "- None. The agent does everything right."
    return f"""Write this call.

Scenario: {s['name']}
Target length: about {s['target_minutes']} minutes.
Caller: {job['caller_name']}, age {job['age']}, ZIP code {job['zip']}. Personality: {job['caller_style']}.
Agent: {job['agent_name']}, {job['agent_style']}.

What happens:
{s['story'].strip()}

Planted mistakes. These MUST happen exactly as written; everything else
follows the default agent behavior:
{plants}"""


# ---------------------------------------------------------------- the call

def parse_turns(reply):
    """Pull the JSON out of Claude's reply and check its shape."""
    text = "".join(b.text for b in reply.content if b.type == "text")
    start, end = text.find("{"), text.rfind("}")
    data = json.loads(text[start:end + 1])
    turns = data["turns"]
    if len(turns) < 6:
        raise ValueError(f"only {len(turns)} turns")
    for t in turns:
        if t["speaker"] not in ("agent", "caller") or not t["text"].strip():
            raise ValueError(f"bad turn: {t}")
    return turns


def add_timestamps(turns):
    """Timestamps come from word counts, not from the model, so they're
    consistent: about 150 words a minute plus a short pause between turns."""
    clock = 2.0
    out = []
    for t in turns:
        out.append({"t": f"{int(clock) // 60:02d}:{int(clock) % 60:02d}",
                    "speaker": t["speaker"], "text": t["text"].strip()})
        clock += len(t["text"].split()) / 2.5 + 1.0
        clock += t.get("hold_sec", 0)
    return out, int(clock)


def generate_call(client, system, job, usage):
    for attempt in (1, 2):   # one retry if the reply doesn't parse
        reply = client.messages.create(
            model=MODEL,
            max_tokens=12000,
            # The system prompt is the same for every call, so cache it.
            system=[{"type": "text", "text": system,
                     "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user_prompt(job)}],
        )
        usage["input"] += reply.usage.input_tokens
        usage["output"] += reply.usage.output_tokens
        try:
            return parse_turns(reply)
        except (ValueError, KeyError, TypeError) as err:
            print(f"   attempt {attempt} didn't parse: {err}")
    return None


# ---------------------------------------------------------------- files

def load_existing():
    truth = json.loads(TRUTH_FILE.read_text(encoding="utf-8")) if TRUTH_FILE.exists() else {}
    calls = []
    if CALLS_FILE.exists():
        calls = [json.loads(line) for line in CALLS_FILE.read_text(encoding="utf-8").splitlines() if line]
    return calls, truth


def save(calls, truth):
    calls = sorted(calls, key=lambda c: c["call_id"])
    CALLS_FILE.write_text("".join(json.dumps(c) + "\n" for c in calls), encoding="utf-8")
    TRUTH_FILE.write_text(json.dumps(dict(sorted(truth.items())), indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="stop after this many new calls")
    parser.add_argument("--redo", metavar="CALL_ID", help="delete this call and write it again")
    args = parser.parse_args()

    scenarios, default_variants, check_ids, zips, plan_sheet = load_inputs()
    jobs = build_jobs(scenarios, default_variants, zips)
    calls, truth = load_existing()

    if args.redo:
        if args.redo not in truth:
            raise SystemExit(f"{args.redo} not found")
        truth.pop(args.redo)
        calls = [c for c in calls if c["call_id"] != args.redo]
        save(calls, truth)
        print(f"Removed {args.redo}. Writing it again.")

    # Call IDs are shuffled, so C-0001..C-0004 aren't all the same scenario.
    # That keeps you from guessing answers while you label in Phase 3.
    done = {v["job"] for v in truth.values()}
    pending = [j for j in jobs if j["key"] not in done]
    free_ids = [f"C-{n:04d}" for n in range(1, len(jobs) + 1) if f"C-{n:04d}" not in truth]
    random.Random(SEED).shuffle(free_ids)
    random.Random(SEED + 1).shuffle(pending)   # so --limit samples a mix of scenarios
    if args.limit:
        pending = pending[:args.limit]

    if not pending:
        print(f"All {len(jobs)} calls already exist. Nothing to do.")
        return

    load_dotenv()
    client = Anthropic()
    system = system_prompt(plan_sheet)
    usage = {"input": 0, "output": 0}
    failed = []

    for i, job in enumerate(pending, 1):
        call_id = free_ids.pop(0)
        print(f"[{i}/{len(pending)}] {call_id}  {job['key']}  {job['scenario']['name']}")
        turns = generate_call(client, system, job, usage)
        if turns is None:
            failed.append(job["key"])
            continue

        transcript, duration = add_timestamps(turns)
        calls.append({
            "call_id": call_id,
            "started_at": job["started_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "duration_sec": duration,
            "campaign": job["scenario"]["campaign"],
            "keyword": job["keyword"],
            "click_id": f"TEST-{call_id}-synthetic",
            "agent_id": job["agent_id"],
            "transcript": transcript,
        })
        expect = job["scenario"]["expect"]
        truth[call_id] = {
            "job": job["key"],
            "scenario": job["scenario"]["id"],
            "prompt_version": PROMPT_VERSION,
            "verdicts": {c: expect.get(c, "pass") for c in check_ids},
        }
        save(calls, truth)   # save after every call so a crash loses nothing

    print(f"\nDone. {len(calls)} calls on file. Tokens this run: "
          f"{usage['input']:,} in, {usage['output']:,} out.")
    if failed:
        print(f"Failed after retry: {', '.join(failed)}. Run again to retry them.")


if __name__ == "__main__":
    main()
