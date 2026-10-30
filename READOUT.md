# Medicare Call Evals: Readout

Cameron Carpenter · October 2026 · A standalone rebuild on synthetic data, not a production system.

## What I built and why

Medicare call centers can't review every sales call by hand, so compliance misses slip through QA, and ad platforms get told a call "converted" just because it ran long. I built a Python pipeline that grades synthetic Medicare enrollment calls against 11 yes/no checks, using plain code for hard facts and an LLM judge for judgment calls. Then I measured how often the grader agreed with a reviewed answer key, on calls it was never tuned against.

## The rubric

Eleven binary checks, each answerable from the transcript alone and written so two careful reviewers would agree. "Pass" always means the good thing happened, and conditional checks can be n/a.

| ID | Check | Graded by | Severity |
|---|---|---|---|
| Q1 | Caller is Medicare-eligible | LLM | Major |
| Q2 | Caller's ZIP is in the service area | Code | Major |
| Q3 | Caller wants to shop or enroll, not member service | LLM | Major |
| C1 | TPMO disclaimer given before any plan-benefit discussion | Code | Critical |
| C2 | Disclaimer includes every required element | LLM | Critical |
| C3 | Scope of appointment confirmed before discussing plans | LLM | Critical |
| C4 | Doctors and prescriptions asked about before recommending | LLM | Major |
| C5 | Agent didn't claim to be from Medicare | LLM | Critical |
| C6 | Key terms reviewed before enrolling | LLM | Critical |
| A1 | Every quoted premium matches the plan sheet | Code | Major |
| O1 | Ended in an enrollment or a booked follow-up | LLM | Info |

While writing it, I checked the compliance rules against the CY2027 Medicare Advantage final rule. That rule moved the disclaimer deadline from "the first minute of the call" to "before any discussion of plan benefits," so a common QA rule was already out of date. One test case covers it: a disclaimer at 3 minutes that still passes.

## The data

- **80 synthetic calls**: 20 scenarios × 4 variants, each with a different caller, agent, ZIP and personality. About 103,000 words, 3 to 17 minutes long. Claude Sonnet 5.5 wrote them for about $3.50.
- **9 scenarios where the agent does everything right and 11 with planted problems**, including hard cases: a daughter calling for her mom, someone turning 65 next month, a disclaimer that's late but still legal, a premium quoted from the wrong plan.
- Every call looks like a call-tracking export (campaign, keyword, click ID), and the invented carriers, plans and click IDs are clearly marked as test data.
- **Answer key:** eight AI labelers each graded 10 calls without access to the planted answers. I reviewed the disagreements and decided each one. The key matched the planted answers on 99.5% of 880 labels. All decisions are logged in `data/disagreements.csv`.
- **Split:** 53 calls to tune on and 27 held out, with every scenario represented in the holdout.

## Method

One judge request per call does two jobs. It pulls out raw facts (ZIP, disclaimer timestamp, first-benefit timestamp, quoted premiums), and it grades the 8 judgment checks, writing its evidence before each verdict. Plain code then grades the other 3 from those facts, because comparing numbers and times is where models fail silently. Pydantic validates every reply. A malformed reply gets one retry that shows the model its error; after that, the call is marked "unclear" rather than guessed. Results are cached by transcript, model, prompt version and rubric version, so every comparison below is like for like.

## Results

**Held-out set** (27 calls, 297 checks, 25 real failures). Run once, after all tuning was done:

| | Sonnet 5.5 | Haiku 5.5 |
|---|---|---|
| Agreement with the answer key | 100% (297 of 297) | 100% (297 of 297) |
| Real failures caught | 25 of 25 | 25 of 25 |
| Cost per call | $0.0227 | $0.0019 |

**Tuning history** (53 calls):

| Version | Change | Agreement | Failures caught |
|---|---|---|---|
| judge-v1, Sonnet | First run | 99.3% | 53 of 55 |
| judge-v2, Sonnet | Rubric fix to Q3 | 100% | 55 of 55 |
| judge-v2, Haiku | Same prompt, 20× cheaper model | 99.8% | 55 of 55 |

Haiku's one miss on the tuning set was a false alarm: it flagged a complete disclaimer as incomplete. For compliance, that's the safe direction to be wrong. Haiku costs 1/20th per token but only about 1/12th per call, because it writes about twice as many output tokens.

**What it means for the ad side:** 68 of the 80 calls were qualified leads. A "call lasted 90+ seconds" rule, which is how many accounts count call conversions today, would have reported all 80, so 12 false conversions (15%) would go to bidding. All 4 calls from the member-services campaign were existing members asking about ID cards, and the duration rule counted every one as a new lead.

## Failure modes and what I changed

Both grading errors were gaps in the rules, not mistakes by the grader. The other problems came from the generator.

1. **C4: what counts as "recommending"?** On calls where the agent opened with "there's a plan I really like for folks in your situation," the labelers split on whether that was the recommendation. I decided it was, since pitching before learning someone's needs is exactly what the rule is meant to catch, and wrote that definition into the rubric (v2).
2. **Q3: the curious caller.** A 61-year-old who saw an ad was neither shopping nor a member, so the rule didn't cover them. The grader decided "not eligible, so not shopping," which pulled Q1's job into Q3. I added a rule that each check answers one question (v3). That fixed all 4 disagreements, since O1 depended on Q3.
3. **Generator problems.** One call ended before its planted enrollment, and the labelers caught it, so I regenerated it. The generator also couldn't plant "benefits before the disclaimer" without also creating "pitch before the needs assessment." In practice, those two mistakes come together.

## Limits

- **The same model family wrote, labeled and graded the calls.** They share blind spots, so agreement here overstates accuracy on real calls.
- **Synthetic calls are clean.** There are no transcription errors, crosstalk or half-finished sentences.
- **The answer key was made by AI labelers and reviewed by me**, not independently labeled by people.
- **Small sample.** 0 misses in 25 failures still allows a true miss rate up to about 12% (rule of three).
- **The test saturated.** Both models scored 100% on the holdout, so these calls can't separate a good grader from a great one.
- **Simplified rules.** C4 covers doctors and prescriptions, not every needs-assessment topic, and C6's checklist wording should be checked against current CMS guidance.

## What I'd do next

1. Build a harder set with transcription noise, crosstalk and borderline disclaimers, to find where the grader actually breaks.
2. Have a person label a sample independently, to measure human-to-AI agreement directly.
3. Split the hardest checks into their own judge requests, and use the Batch API to cut cost in half.
4. ~~Expose the graded calls through an MCP server, with a human approval step before any conversion file is released.~~ Built: see [Part 2](mcp_server/README.md).
