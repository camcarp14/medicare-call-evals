"""Print a call as a readable transcript.

Usage:
  python show.py                  list every call
  python show.py C-0042           read one call
  python show.py C-0042 --truth   read it with the planted answers
"""

import json
import sys
import textwrap
from pathlib import Path

calls = {}
for line in Path("data/calls.jsonl").read_text(encoding="utf-8").splitlines():
    if line:
        call = json.loads(line)
        calls[call["call_id"]] = call
truth = json.loads(Path("data/truth.json").read_text(encoding="utf-8"))

if len(sys.argv) < 2:
    for cid, call in calls.items():
        print(f"{cid}  {call['duration_sec'] // 60:>2}m {call['duration_sec'] % 60:02d}s  {call['campaign']}")
    sys.exit()

call = calls[sys.argv[1]]
print(f"{call['call_id']}  |  {call['started_at']}  |  {call['duration_sec']}s  |  "
      f"{call['campaign']}  |  \"{call['keyword']}\"\n")
for turn in call["transcript"]:
    who = turn["speaker"].upper().ljust(6)
    body = textwrap.fill(turn["text"], width=88, subsequent_indent=" " * 16)
    print(f"[{turn['t']}] {who}  {body}")

if "--truth" in sys.argv:
    t = truth[call["call_id"]]
    misses = {c: v for c, v in t["verdicts"].items() if v != "pass"}
    print(f"\nScenario {t['scenario']} ({t['job']}). Not passing: {misses or 'none'}")
