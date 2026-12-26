from __future__ import annotations

import uuid

from app.retrieval.fusion import expand_query, rrf

A, B, C = (uuid.UUID(int=i) for i in (1, 2, 3))


def test_rrf_rewards_agreement_and_is_repeatable() -> None:
    fused = rrf([[A, B], [B, C]])
    assert [i for i, _ in fused] == [B, A, C]
    assert [i for i, _ in rrf([[B], [A]])] == [A, B]  # tie: ordered by id


def test_glossary_expansion() -> None:
    glossary = [("annual leave", ["PTO", "holiday"]), ("sick pay", ["SSP"])]
    assert expand_query("How much PTO do I get?", glossary) == [
        "How much PTO do I get?",
        "How much PTO do I get? annual leave holiday",
    ]
    assert expand_query("Is my laptop a ptosis?", glossary) == ["Is my laptop a ptosis?"]
