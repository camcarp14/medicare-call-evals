"""Build labeler.html, a page for hand-labeling calls against the rubric.

Usage:
  python make_labeler.py              every call
  python make_labeler.py --holdout    only the held-out calls in data/split.json
Then open labeler.html in your browser.

The page holds the calls and the rubric, but NOT truth.json, so you label
blind. Your labels save in the browser as you go. When you're done, click
"Export CSV" and move the file to data/labels.csv.
"""

import json
import sys
from pathlib import Path

import yaml

rubric = yaml.safe_load(open("rubric.yaml", encoding="utf-8"))
checks = [
    {k: c.get(k, "") for k in
     ("id", "name", "type", "question", "applies_when", "pass_when", "fail_when", "na_when", "recommendation_means")}
    for c in rubric["checks"]
]
calls = []
for line in Path("data/calls.jsonl").read_text(encoding="utf-8").splitlines():
    if line:
        c = json.loads(line)
        calls.append({k: c[k] for k in ("call_id", "duration_sec", "campaign", "transcript")})
calls.sort(key=lambda c: c["call_id"])

if "--holdout" in sys.argv:
    split = json.loads(Path("data/split.json").read_text(encoding="utf-8"))
    keep = set(split["holdout"])
    calls = [c for c in calls if c["call_id"] in keep]

data = json.dumps({"version": rubric["version"], "checks": checks, "calls": calls})
data = data.replace("</", "<\\/")   # a transcript can't accidentally close the <script> tag

template = Path(__file__).with_name("labeler_template.html").read_text(encoding="utf-8")
Path("labeler.html").write_text(template.replace("__DATA__", data), encoding="utf-8")
print(f"Wrote labeler.html with {len(calls)} calls and {len(checks)} checks.")
