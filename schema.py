"""The shape every judge reply must have. Pydantic rejects anything else.

Field order matters: `evidence` comes before `verdict`, so the model writes
down what it found in the transcript before it decides.
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class CheckResult(BaseModel):
    id: str
    evidence: str = Field(description="Timestamp and short quote from the transcript, or why none exists")
    verdict: Literal["pass", "fail", "na"]
    confidence: Literal["high", "medium", "low"]


class QuotedPremium(BaseModel):
    t: str                       # timestamp, "mm:ss"
    plan_as_said: str            # the plan name the way the agent said it
    plan_id: Optional[str]       # matching plan_id from the plan sheet, or null
    monthly_premium: float


class Facts(BaseModel):
    """Raw facts the judge pulls out. Code turns these into verdicts for
    Q2, A1 and C1, because comparing numbers and times is code's job."""
    caller_zip: Optional[str]
    zip_evidence: str
    disclaimer_t: Optional[str]          # when the TPMO disclaimer starts
    first_benefit_t: Optional[str]       # first discussion of a specific plan's benefits or costs
    timing_evidence: str
    premiums: list[QuotedPremium]


class JudgeOutput(BaseModel):
    call_id: str
    facts: Facts
    checks: list[CheckResult]
