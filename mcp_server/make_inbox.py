"""Drop a week of "new" synthetic calls into inbox/ to test the pipeline.

Usage:
  python mcp_server/make_inbox.py

Replays 12 existing synthetic transcripts as a new week (Dec 8-12, 2026) with
new call IDs (N-0001...) and new synthetic click IDs. It's a mix of clean
calls, compliance misses and unqualified calls. Grading them costs about 3 cents.
"""

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SOURCE = ["C-0011", "C-0008", "C-0001", "C-0004", "C-0005", "C-0009",
          "C-0015", "C-0020", "C-0035", "C-0039", "C-0047", "C-0066"]

calls = {}
for line in (REPO / "data" / "calls.jsonl").read_text(encoding="utf-8").splitlines():
    if line:
        c = json.loads(line)
        calls[c["call_id"]] = c



def build_week():
    rng = random.Random(1208)
    out = []
    for i, src in enumerate(SOURCE, 1):
        c = dict(calls[src])
        new_id = f"N-{i:04d}"
        start = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc) + timedelta(
            days=rng.randrange(5), minutes=rng.randrange(9 * 60))
        c.update(call_id=new_id, started_at=start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                 click_id=f"TEST-{new_id}-synthetic", replay_of=src)
        out.append(c)
    return out


def write_week(inbox):
    inbox = Path(inbox)
    inbox.mkdir(parents=True, exist_ok=True)
    path = inbox / "week-2026-12-08.jsonl"
    week = build_week()
    path.write_text("".join(json.dumps(c) + "\n" for c in week), encoding="utf-8")
    return path, len(week)


if __name__ == "__main__":
    path, n = write_week(REPO / "inbox")
    print(f"Wrote {n} calls to {path.relative_to(REPO)}")
