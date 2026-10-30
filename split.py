"""Split the calls into a tuning set and a held-out set.

Usage:
  python split.py

Writes data/split.json. About two-thirds of calls go to "tune" (you can look
at these as much as you like while improving the grader). About one-third go
to "holdout" (don't run the grader on these until the final measurement).

The split is stratified: every scenario gets at least one call in holdout,
so the final test covers every kind of call. Run it once and commit it.
"""

import json
import random
from collections import defaultdict
from pathlib import Path

SEED = 2027
HOLDOUT_SHARE = 1 / 3

out = Path("data/split.json")
if out.exists():
    raise SystemExit("data/split.json already exists. Delete it first if you really mean to re-split.")

truth = json.loads(Path("data/truth.json").read_text(encoding="utf-8"))
rng = random.Random(SEED)

by_scenario = defaultdict(list)
for cid, t in sorted(truth.items()):
    by_scenario[t["scenario"]].append(cid)

holdout, rest = [], []
for scenario, ids in sorted(by_scenario.items()):
    rng.shuffle(ids)
    holdout.append(ids[0])        # one of every scenario
    rest.extend(ids[1:])

rng.shuffle(rest)
target = round(len(truth) * HOLDOUT_SHARE)
holdout += rest[:max(0, target - len(holdout))]
tune = sorted(set(truth) - set(holdout))

out.write_text(json.dumps({"tune": tune, "holdout": sorted(holdout)}, indent=2), encoding="utf-8")
print(f"Wrote data/split.json: {len(tune)} tune, {len(holdout)} holdout.")
