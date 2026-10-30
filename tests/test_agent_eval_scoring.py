"""The agent test's scoring rules. Free."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path("mcp_server").resolve()))
import agent_eval   # noqa: E402


def test_numbers_match_whole_numbers_only():
    assert agent_eval.mentions("8 misses", "8")
    assert not agent_eval.mentions("80 calls", "8")
    assert not agent_eval.mentions("$18.40", "8")
    assert agent_eval.mentions("quoted $29.00", "29")


def test_text_matches_ignore_case():
    assert agent_eval.mentions("Scope of appointment", "scope")


def test_inputs_must_all_match():
    assert agent_eval.inputs_match({"check_id": "C1", "verdict": "fail", "limit": 25},
                                   {"check_id": "C1", "verdict": "fail"})
    assert not agent_eval.inputs_match({"check_id": "C1"}, {"check_id": "C1", "verdict": "fail"})
