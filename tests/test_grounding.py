"""Offline checks for the pieces that decide evidence quality.

    python -m pytest -q
"""
from __future__ import annotations

from src import grounding, verifier


def test_rule_check_rejects_year_scope_mismatch():
    verdict = verifier.rule_check(
        "Will the US House impeach Pete Hegseth before January 3, 2029?",
        "Will Pete Hegseth be impeached by the house in 2026?",
    )
    assert verdict["pass"] is False
    assert "horizon" in verdict["reason"]


def test_rule_check_rejects_all_time_vs_year_scoped():
    verdict = verifier.rule_check(
        "Will Avengers: Doomsday set the all-time domestic gross opening weekend record?",
        "Will Avengers: Doomsday have the best domestic opening weekend in 2026?",
    )
    assert verdict["pass"] is False


def test_rule_check_ignores_dates_as_thresholds():
    verdict = verifier.rule_check(
        "Will the National Popular Vote Interstate Compact govern the 2028 US presidential election?",
        "Will the National Popular Vote Interstate Compact be in effect for the 2028 presidential election?",
    )
    assert verdict["pass"] is True


def test_rule_check_rejects_unrelated_entities():
    verdict = verifier.rule_check(
        "Will the United States attack Oman before 2027?",
        "Will Iran attack Israel before 2027?",
    )
    assert verdict["pass"] is False
    assert verdict["reason"]


def test_rules_pass_the_bird_flu_match_because_the_words_overlap():
    """The stage-1 rules cannot catch everything: both texts talk about "the United States
    during 2027". The model judge is what rejected this one in the traces."""
    verdict = verifier.rule_check(
        "Will the United States attack Oman before 2027?",
        "Above 0 human H5N1 cases in the United States during 2027?",
    )
    assert verdict["pass"] is True


def test_rules_alone_cannot_catch_a_near_miss():
    """Lexical rules pass "People's Power" vs "People's Alliance"; the model judge is what
    rejects it ("Different countries, political parties, and elections.")."""
    verdict = verifier.rule_check(
        "Will the National People's Power win a majority of seats in the next Sri Lankan parliamentary election?",
        "Will People's Alliance win the most seats in the next Fijian parliamentary election?",
    )
    assert verdict["pass"] is True


def test_cited_market_numbers_finds_percentages_and_decimals():
    text = ("Prediction markets price this at about 51.5%, and traders imply 0.62 elsewhere. "
            "The base rate is irrelevant here.")
    found = grounding.cited_market_numbers(text)
    assert 0.515 in found
    assert 0.62 in found


def test_audit_flags_unsupported_market_number():
    run = {
        "config": "v1",
        "post_id": 1,
        "rationale": "Markets imply around 62% that this happens.",
        "evidence": [],
        "tool_events": [{"tool": "search_market_odds", "prob": None, "confidence": 0.0,
                         "shown_to_model": False}],
    }
    audit = grounding.audit_run(run)
    assert audit["unsupported_citations"] == [0.62]
    assert audit["cited_without_evidence"] is True


def test_audit_accepts_supported_number():
    run = {
        "config": "v2",
        "post_id": 2,
        "rationale": "Verified markets put this at 43%.",
        "evidence": [],
        "tool_events": [{"tool": "search_market_odds", "prob": 0.43, "confidence": 0.7,
                         "shown_to_model": True}],
    }
    audit = grounding.audit_run(run)
    assert audit["unsupported_citations"] == []
    assert audit["grounded"] is True
