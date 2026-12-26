# Qualified Medicare calls: SYNTHETIC DATA

Graded by `judge-v2` on `claude-haiku-5-5` (80 of 80 calls).
Every call, campaign and click ID here is invented.

**Qualified** = eligible (Q1), in the service area (Q2) and shopping (Q3).
**90s-rule conversions** = what a "call lasted 90+ seconds" rule would send to the ad platform.
**False conversions** = calls the duration rule would count that aren't qualified.

## Summary

- 68 of 80 calls were qualified (85%).
- A 90-second rule would report 80 conversions, and 12 of them aren't qualified leads. Illustration, not a finding: the unqualified calls were planted in the test scenarios.
- 32 of 80 calls passed QA (no critical or major miss).

## By campaign

|  | Calls | Qualified | Qualified % | 90s-rule conversions | False conversions | QA pass % |
|---|---|---|---|---|---|---|
| MA_Nonbrand_Search | 60 | 52 | 87% | 60 | 8 | 40% |
| MA_Brand_Search | 12 | 12 | 100% | 12 | 0 | 33% |
| Member_Brand_Search | 4 | 0 | 0% | 4 | 4 | 0% |
| PDP_Nonbrand_Search | 4 | 4 | 100% | 4 | 0 | 100% |

## By keyword

|  | Calls | Qualified | Qualified % | 90s-rule conversions | False conversions | QA pass % |
|---|---|---|---|---|---|---|
| medicare advantage plans near me | 22 | 18 | 82% | 22 | 4 | 41% |
| medicare advantage plans madison wi | 21 | 19 | 90% | 21 | 2 | 52% |
| best medicare advantage plans 2027 | 17 | 15 | 88% | 17 | 2 | 24% |
| northwind benefits phone number | 7 | 7 | 100% | 7 | 0 | 29% |
| northwind benefits medicare | 5 | 5 | 100% | 5 | 0 | 40% |
| medicare part d plans 2027 | 4 | 4 | 100% | 4 | 0 | 100% |
| lakeshore medicare phone number | 3 | 0 | 0% | 3 | 3 | 0% |
| lakeshore health plans member services | 1 | 0 | 0% | 1 | 1 | 0% |

## By week

|  | Calls | Qualified | Qualified % | 90s-rule conversions | False conversions | QA pass % |
|---|---|---|---|---|---|---|
| Week of 2026-10-12 | 8 | 8 | 100% | 8 | 0 | 50% |
| Week of 2026-10-19 | 7 | 5 | 71% | 7 | 2 | 57% |
| Week of 2026-10-26 | 9 | 8 | 89% | 9 | 1 | 33% |
| Week of 2026-11-02 | 9 | 9 | 100% | 9 | 0 | 33% |
| Week of 2026-11-09 | 12 | 11 | 92% | 12 | 1 | 25% |
| Week of 2026-11-16 | 13 | 11 | 85% | 13 | 2 | 69% |
| Week of 2026-11-23 | 8 | 4 | 50% | 8 | 4 | 13% |
| Week of 2026-11-30 | 14 | 12 | 86% | 14 | 2 | 36% |

## Compliance misses by agent

Agents were assigned at random when the synthetic calls were generated, so this table
shows the format of a coaching view, not a real pattern.

| Agent | Calls | Compliance misses | Checks missed |
|---|---|---|---|
| A-02 | 10 | 7 | C1,C3,C4,C6 |
| A-03 | 12 | 7 | C1,C3,C4,C6 |
| A-01 | 8 | 6 | C1,C3,C4,C6,C5,C2 |
| A-10 | 5 | 5 | C2,C4,C1 |
| A-05 | 5 | 4 | C5,C1,C4,C2 |
| A-11 | 6 | 4 | C3,C4,C6 |
| A-12 | 4 | 4 | C1,C3,C4,C6 |
| A-04 | 6 | 3 | C5,C1,C4 |
| A-09 | 7 | 3 | C4,C2,C3 |
| A-06 | 4 | 2 | C5,C6 |
| A-07 | 5 | 2 | C6 |
| A-08 | 8 | 2 | C3 |
