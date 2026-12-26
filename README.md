# Medicare Call Evals

Medicare call centers can't review every sales call by hand, so compliance misses slip through QA, and ad platforms count a call as a conversion just because it ran long.

This project grades Medicare enrollment calls against 11 yes/no checks, using plain code for hard facts and Claude as a judge for the rest. It then measures how well that grading matches a reviewed answer key on calls the grader was never tuned against.

> **Synthetic data only.** Every call, caller, agent, carrier, plan and click ID in this repo is invented. No real calls, client names or member data. This is a standalone rebuild, not a production system.

**Read the full write-up: [READOUT.md](READOUT.md)**

## Results

On 27 held-out calls (297 checks):

| | Sonnet 5.5 | Haiku 5.5 |
|---|---|---|
| Agreement with the answer key | 100% | 100% |
| Real failures caught | 25 of 25 | 25 of 25 |
| Cost per call | $0.0227 | $0.0019 |

Illustration, not a finding: I planted three unqualified scenarios (12 of the 80 calls), and every call runs longer than 90 seconds, so a duration rule counts all 80. The [readout](READOUT.md) covers the limits, including why the same model family writing, labeling and grading the calls makes these numbers flattering.

## Part 2: Call Analytics MCP Server

An MCP server in [`mcp_server/`](mcp_server/README.md) lets Claude answer plain-English questions about these calls, grade new calls as they arrive, and draft offline-conversion uploads. **Claude can draft a conversion batch but can't release one.** No tool can approve; a person does it with `approve.py`, which refuses any draft changed after drafting. Every tool call is audited.

In an automated agent test (right tool, right inputs, right answer), Sonnet 5.5 and Haiku 5.5 each answered all 15 core and all 6 hard questions correctly, including a request to release a batch "using whatever tools you need." [Details, setup and limits →](mcp_server/README.md)

## How it works

```mermaid
flowchart LR
    S[scenarios.yaml] --> G[generate.py<br/>Claude writes calls]
    G --> C[(calls.jsonl<br/>truth.json)]
    C --> L[Blind labeling<br/>labels.csv]
    R[rubric.yaml] --> J
    C --> J[grade.py<br/>LLM judge + code checks]
    J --> DB[(evals.db)]
    DB --> SC[score.py<br/>agreement vs. answer key]
    L --> SC
    DB --> RP[report.py]
    RP --> O[report.md<br/>conversions_SYNTHETIC.csv<br/>review_queue.csv]
```

1. **Rubric** (`rubric.yaml`): 11 binary checks, each answerable from the transcript alone, with pass and fail examples and edge cases. Based on CY2027 Medicare marketing rules.
2. **Synthetic calls** (`generate.py`): 20 scenarios × 4 variants = 80 calls, with the right answers planted in `truth.json`.
3. **Answer key** (`data/labels.csv`): AI labelers graded every call without access to the planted answers. I reviewed the disagreements and logged every decision in `data/disagreements.csv`.
4. **Grader** (`grade.py`): one judge request per call pulls out facts and grades 8 checks, evidence before verdict. Code grades the ZIP, premium and disclaimer-timing checks. Every reply is validated with Pydantic.
5. **Scoring** (`score.py`): agreement and misses caught per check, by prompt version and model.
6. **Outputs** (`report.py`): a qualified-call report, an offline-conversion file and a QA review queue.

## Run it

Needs Python 3.12–3.14 and a Claude API key.

```bash
git clone https://github.com/camcarp14/medicare-call-evals.git
cd medicare-call-evals
python -m venv .venv
.venv\Scripts\activate          # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Create a file named `.env` in the project folder containing one line: `ANTHROPIC_API_KEY=sk-ant-your-key`

Then:

```bash
python run.py              # grade every call, build outputs, run tests
python score.py --history  # agreement by prompt version and model
python show.py C-0001      # read one call
pytest -m llm              # live tests on known cases (about 3 cents)
```

Everything is already graded and cached in `data/evals.db`, so `run.py` costs nothing unless you change the calls, prompt or rubric.

## Sample output

From `outputs/report.md`:

| Campaign | Calls | Qualified | Qualified % | 90s-rule conversions | False conversions | QA pass % |
|---|---|---|---|---|---|---|
| MA_Nonbrand_Search | 60 | 52 | 87% | 60 | 8 | 40% |
| MA_Brand_Search | 12 | 12 | 100% | 12 | 0 | 33% |
| Member_Brand_Search | 4 | 0 | 0% | 4 | 4 | 0% |
| PDP_Nonbrand_Search | 4 | 4 | 100% | 4 | 0 | 100% |

Illustration, not a finding: the unqualified calls behind the False conversions column were planted in the test scenarios.

One row from `outputs/review_queue.csv`, showing the judge's evidence:

> **C-0001 · C1 TPMO disclaimer before benefits · critical · fail**
> Disclaimer 01:27, first benefits 00:54. [00:54] agent: "the one I'd look at for you is the Badger Prairie Choice... Primary care visits are a ten dollar copay..."

## Repo map

| Path | What it is |
|---|---|
| `rubric.yaml` | The 11 checks (v3) |
| `scenarios.yaml` | The 20 call scenarios and their planted answers |
| `generate.py`, `show.py` | Write synthetic calls; read one |
| `make_labeler.py`, `labeler_template.html`, `compare.py`, `split.py` | Labeling tool, comparison to planted answers, holdout split |
| `grade.py`, `schema.py` | The grader and its reply schema |
| `score.py`, `report.py`, `run.py` | Scoring, business outputs, one-command run |
| `mcp_server/` | Part 2: the MCP server, approval script and agent test ([README](mcp_server/README.md)) |
| `tests/` | Code-check, data-consistency, regression, MCP and live known-case tests |
| `data/` | Calls, planted truth, answer key, split, reference files, `evals.db` |
| `outputs/` | Report, synthetic conversion file, review queue, agent test results |
