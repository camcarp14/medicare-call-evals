"""Score the grader against the answer key.

Usage:
  python score.py                         latest prompt version, tuning set
  python score.py --version judge-v1      a specific prompt version
  python score.py --history               every prompt version side by side
  python score.py --set holdout           after the --final grading run

Prints, per check:
  agreement      how often the grader matched data/labels.csv
  caught         of the calls that truly failed this check, how many it flagged
  false alarms   calls it failed that the answer key passes or marks n/a

Writes every disagreement, with the grader's evidence and your label notes,
to data/review_<version>_<set>.csv. Fill in its failure_mode column, then fix
the most common failure mode.
"""

import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

import yaml

DATA = Path("data")


def load():
    rubric = yaml.safe_load(open("rubric.yaml", encoding="utf-8"))
    with open(DATA / "labels.csv", encoding="utf-8") as f:
        labels = {r["call_id"]: r for r in csv.DictReader(f)}
    split = json.loads((DATA / "split.json").read_text(encoding="utf-8"))
    durations = {}
    for line in (DATA / "calls.jsonl").read_text(encoding="utf-8").splitlines():
        if line:
            c = json.loads(line)
            durations[c["call_id"]] = c["duration_sec"]
    db = sqlite3.connect(DATA / "evals.db")
    return rubric, labels, split, durations, db


def grader_verdicts(db, version, model, ids):
    """{call_id: {check_id: (verdict, confidence, graded_by, evidence)}} for one
    prompt version and model, using the newest rubric version graded with them."""
    (rv,) = db.execute("SELECT MAX(rubric_version) FROM results WHERE prompt_version=? AND model=?",
                       (version, model)).fetchone()
    q = ("SELECT call_id, check_id, verdict, confidence, graded_by, evidence FROM results "
         "WHERE prompt_version=? AND model=? AND rubric_version=?")
    out = defaultdict(dict)
    for cid, chk, v, conf, by, ev in db.execute(q, (version, model, rv)):
        if cid in ids:
            out[cid][chk] = (v, conf, by, ev)
    return out


def score(checks, labels, graded):
    rows = {}
    for chk in checks:
        n = agree = fails = caught = false_alarm = unclear = 0
        for cid, verdicts in graded.items():
            if chk not in verdicts:
                continue
            g, want = verdicts[chk][0], labels[cid][chk]
            n += 1
            agree += g == want
            unclear += g == "unclear"
            if want == "fail":
                fails += 1
                caught += g == "fail"
            elif g == "fail":
                false_alarm += 1
        rows[chk] = {"n": n, "agree": agree, "fails": fails, "caught": caught,
                     "false_alarm": false_alarm, "unclear": unclear}
    return rows


def qa_result(verdict_of, rubric):
    """Call-level outcome under the rubric's scoring rule."""
    bad = [c["id"] for c in rubric["checks"]
           if c["severity"] in ("critical", "major") and verdict_of(c["id"]) == "fail"]
    return "fail" if bad else "pass"


def latest_config(db):
    row = db.execute("SELECT prompt_version, model FROM runs WHERE n_calls IS NOT NULL "
                     "ORDER BY run_id DESC LIMIT 1").fetchone()
    if not row:
        raise SystemExit("No grading runs yet. Run grade.py first.")
    return row


def pct(a, b):
    return f"{100 * a / b:5.1f}%" if b else "   -  "


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version")
    ap.add_argument("--model")
    ap.add_argument("--set", choices=["tune", "holdout"], default="tune")
    ap.add_argument("--history", action="store_true")
    args = ap.parse_args()

    rubric, labels, split, durations, db = load()
    checks = [c["id"] for c in rubric["checks"]]
    severity = {c["id"]: c["severity"] for c in rubric["checks"]}
    ids = set(split[args.set])

    if args.history:
        configs = db.execute("SELECT prompt_version, model FROM runs WHERE n_calls IS NOT NULL "
                             "GROUP BY prompt_version, model ORDER BY MIN(run_id)").fetchall()
        versions = [f"{v} {m.split('-')[1]}" for v, m in configs]
        table = {f"{v} {m.split('-')[1]}": score(checks, labels, grader_verdicts(db, v, m, ids))
                 for v, m in configs}
        costs = {f"{v} {m.split('-')[1]}": db.execute(
            "SELECT SUM(cost_usd), SUM(n_calls - n_cached) FROM runs WHERE prompt_version=? AND model=? "
            "AND call_set=?", (v, m, args.set)).fetchone() for v, m in configs}
        print(f"Agreement on the {args.set} set, by prompt version and model\n")
        print("check  " + "".join(f"{v:>18}" for v in versions))
        for chk in checks:
            print(f"{chk:<6} " + "".join(f"{pct(table[v][chk]['agree'], table[v][chk]['n']):>18}" for v in versions))
        tot = lambda v, k: sum(r[k] for r in table[v].values())
        print("ALL    " + "".join(f"{pct(tot(v, 'agree'), tot(v, 'n')):>18}" for v in versions))
        print("caught " + "".join(f"{str(tot(v, 'caught')) + ' of ' + str(tot(v, 'fails')):>18}" for v in versions))
        print("$/call " + "".join(f"{'$' + format(costs[v][0] / costs[v][1], '.4f') if costs[v][1] else '-':>18}"
                                  for v in versions))
        return

    latest_v, latest_m = latest_config(db)
    version, model = args.version or latest_v, args.model or latest_m
    graded = grader_verdicts(db, version, model, ids)
    if not graded:
        raise SystemExit(f"No results for {version} on the {args.set} set.")
    missing = ids - set(graded)
    rows = score(checks, labels, graded)

    print(f"{version} ({model}) on the {args.set} set: {len(graded)} calls graded"
          + (f" ({len(missing)} not graded yet)" if missing else "") + "\n")
    print(f"{'check':<6}{'severity':<10}{'agreement':>10}{'caught':>12}{'false alarms':>14}")
    for chk in checks:
        r = rows[chk]
        caught = f"{r['caught']} of {r['fails']}" if r["fails"] else "-"
        flag = f"  ({r['unclear']} unclear)" if r["unclear"] else ""
        print(f"{chk:<6}{severity[chk]:<10}{pct(r['agree'], r['n']):>10}{caught:>12}{r['false_alarm']:>14}{flag}")

    total_n = sum(r["n"] for r in rows.values())
    total_agree = sum(r["agree"] for r in rows.values())
    comp = [c for c in checks if c.startswith("C")]
    c_fails = sum(rows[c]["fails"] for c in comp)
    c_caught = sum(rows[c]["caught"] for c in comp)
    print(f"\nAll checks:        {pct(total_agree, total_n).strip()} agreement ({total_agree} of {total_n})")
    print(f"Compliance misses: caught {c_caught} of {c_fails}")

    # Call-level: would the grader pass or fail the call the same way the answer key does?
    same = sum(qa_result(lambda k, cid=cid: graded[cid][k][0], rubric)
               == qa_result(lambda k, cid=cid: labels[cid][k], rubric) for cid in graded)
    perfect = sum(all(graded[cid][k][0] == labels[cid][k] for k in checks) for cid in graded)
    print(f"Call-level QA:     same pass/fail on {same} of {len(graded)} calls; "
          f"every check right on {perfect}")

    # Baseline: the ad-platform proxy vs. what the answer key calls qualified.
    q = lambda cid: all(labels[cid][k] == "pass" for k in ("Q1", "Q2", "Q3"))
    proxy = sum((durations[cid] >= 90) == q(cid) for cid in graded)
    long_unq = sum(durations[cid] >= 90 and not q(cid) for cid in graded)
    print(f"Baseline (90s+):   agrees with 'qualified' on {proxy} of {len(graded)} calls; "
          f"{long_unq} unqualified calls would still count as conversions")

    review = []
    for cid in sorted(graded):
        for chk in checks:
            if chk not in graded[cid]:
                continue
            g, conf, by, ev = graded[cid][chk]
            want = labels[cid][chk]
            if g != want:
                review.append({"call_id": cid, "check": chk, "answer_key": want, "grader": g,
                               "confidence": conf, "graded_by": by, "grader_evidence": ev,
                               "label_notes": labels[cid]["notes"], "failure_mode": ""})
    out = DATA / f"review_{version}_{model.split('-')[1]}_{args.set}.csv"
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(review[0]) if review else ["call_id"])
        w.writeheader()
        w.writerows(review)

    by_check = Counter(r["check"] for r in review)
    print(f"\n{len(review)} disagreements -> {out}")
    for chk, n in by_check.most_common():
        print(f"  {chk}: {n}")


if __name__ == "__main__":
    main()
