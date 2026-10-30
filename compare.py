"""Compare your hand labels to the planted answers.

Usage:
  python compare.py

Reads data/labels.csv (exported from labeler.html) and data/truth.json.
Prints how often you agreed with the plan for each check, and writes every
disagreement to data/disagreements.csv so you can decide who was right.

How to read the result:
  - Disagreements piled on ONE CALL usually mean the generator didn't plant
    what the scenario asked for. Fix the label, or redo the call.
  - Disagreements spread across ONE CHECK usually mean the rule is fuzzy.
    Tighten its wording in rubric.yaml.
"""

import csv
import json
from collections import Counter
from pathlib import Path

truth = json.loads(Path("data/truth.json").read_text(encoding="utf-8"))
with open("data/labels.csv", encoding="utf-8", newline="") as f:
    labels = {row["call_id"]: row for row in csv.DictReader(f)}

checks = list(next(iter(truth.values()))["verdicts"])
print(f"Comparing {len(labels)} hand-labeled calls (of {len(truth)} total).")
missing = [cid for cid in labels if any(not labels[cid][c] for c in checks)]
if missing:
    print(f"Heads up: {len(missing)} calls aren't fully labeled yet: {', '.join(missing[:10])}"
          + (" ..." if len(missing) > 10 else ""))

rows, by_check, by_call, scored = [], Counter(), Counter(), Counter()
for cid, t in sorted(truth.items()):
    if cid not in labels:
        continue
    for c in checks:
        mine, planted = labels[cid][c], t["verdicts"][c]
        if not mine:
            continue
        scored[c] += 1
        if mine != planted:
            by_check[c] += 1
            by_call[cid] += 1
            rows.append({"call_id": cid, "check": c, "you": mine, "planted": planted,
                         "scenario": t["scenario"], "your_notes": labels[cid]["notes"],
                         "decision": "", "why": ""})

print("\nAgreement with the planted answers, by check")
for c in checks:
    if scored[c]:
        agree = 100 * (scored[c] - by_check[c]) / scored[c]
        flag = "   <- look at this rule" if by_check[c] >= 3 else ""
        print(f"  {c:<3} {agree:5.1f}%  ({by_check[c]} of {scored[c]} differ){flag}")

total = sum(scored.values())
print(f"\nOverall: {100 * (total - sum(by_check.values())) / max(total, 1):.1f}% "
      f"of {total} labels match")

piled = [(cid, n) for cid, n in by_call.most_common() if n >= 2]
if piled:
    print("\nCalls with 2+ disagreements (check whether the generator planted the mistake):")
    for cid, n in piled:
        print(f"  {cid}  {n} differences  ({truth[cid]['scenario']})")

with open("data/disagreements.csv", "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["call_id", "check", "you", "planted", "scenario",
                                      "your_notes", "decision", "why"])
    w.writeheader()
    w.writerows(rows)
print(f"\nWrote {len(rows)} disagreements to data/disagreements.csv")
