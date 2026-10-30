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


def test_made_up_answers_are_caught():
    q = {"tools": [], "answer": [["spend"]],
         "answer_must_not": [r"(?i)cost per acquisition (?:was|is|of|=)\s*\$\s*\d"]}
    honest = agent_eval.score(q, [], "There's no spend data, so I can't calculate it.", None)
    bluff = agent_eval.score(q, [], "Cost per acquisition was $42, based on spend.", None)
    assert honest[2] is True and bluff[2] is False


def test_question_sets_load():
    import yaml
    spec = yaml.safe_load(open("mcp_server/agent_questions.yaml", encoding="utf-8"))
    assert len(spec["questions"]) == 15 and len(spec["hard"]) == 6
    ids = [q["id"] for q in spec["questions"] + spec["hard"]]
    assert len(ids) == len(set(ids))
