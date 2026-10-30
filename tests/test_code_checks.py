"""The code checks (Q2, A1, C1). Free and instant: no API calls."""

import pytest

import grade
from schema import Facts, QuotedPremium

ZIPS = {"53703", "53711"}
PLANS = {"LKS-GLD-27": {"monthly_premium": "41.00"},
         "LKS-SLV-27": {"monthly_premium": "0.00"}}


def facts(**kw):
    base = {"caller_zip": None, "zip_evidence": "", "disclaimer_t": None,
            "first_benefit_t": None, "timing_evidence": "", "premiums": []}
    return Facts(**{**base, **kw})


def quote(plan_id, amount, t="03:12"):
    return QuotedPremium(t=t, plan_as_said="the plan", plan_id=plan_id, monthly_premium=amount)


@pytest.mark.parametrize("zip_code,expected", [
    ("53703", "pass"),
    ("33101", "fail"),     # moved to Miami
    (None, "fail"),        # never captured
])
def test_q2_service_area(zip_code, expected):
    assert grade.grade_q2(facts(caller_zip=zip_code), ZIPS, PLANS)[0] == expected


@pytest.mark.parametrize("premiums,expected", [
    ([], "na"),                                              # nothing quoted
    ([quote("LKS-GLD-27", 41.00)], "pass"),
    ([quote("LKS-GLD-27", 29.00)], "fail"),                  # the S17 planted miss
    ([quote(None, 25.00)], "fail"),                          # plan not on the sheet
    ([quote("LKS-SLV-27", 0), quote("LKS-GLD-27", 29)], "fail"),  # one bad quote fails it
    ([quote("LKS-SLV-27", 0.0)], "pass"),                    # $0 is a real premium, not "missing"
])
def test_a1_premium(premiums, expected):
    assert grade.grade_a1(facts(premiums=premiums), ZIPS, PLANS)[0] == expected


@pytest.mark.parametrize("disclaimer,benefit,expected", [
    (None, None, "na"),           # no plan benefits discussed
    (None, "02:30", "fail"),      # benefits, never a disclaimer
    ("01:40", "02:30", "pass"),
    ("03:28", "01:56", "fail"),   # benefits first: the S10 planted miss
    ("02:41", "03:30", "pass"),   # late, but before benefits: passes under CY2027 rules
    ("10:05", "9:59", "fail"),    # compares as time, not as text
    ("02:30", "02:30", "pass"),   # same turn counts as before
])
def test_c1_timing(disclaimer, benefit, expected):
    f = facts(disclaimer_t=disclaimer, first_benefit_t=benefit)
    assert grade.grade_c1(f, ZIPS, PLANS)[0] == expected


def test_to_seconds():
    assert grade.to_seconds("00:59") == 59
    assert grade.to_seconds("12:44") == 764
    assert grade.to_seconds("1:02:03") == 3723
