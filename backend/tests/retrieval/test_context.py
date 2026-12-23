"""docs/failure-modes/context.md (no database)."""

from __future__ import annotations

from datetime import date

import pytest

from app.context.schemas import RequesterIn
from app.context.service import build_context
from app.core.errors import Unprocessable
from app.knowledge.jurisdictions import JurisdictionTree
from app.knowledge.models import JurisdictionLevel as L

TREE = JurisdictionTree(
    parents={"GLOBAL": None, "EU": "GLOBAL", "DE": "EU", "DE-BY": "DE", "US": "GLOBAL",
             "US-CA": "US"},
    names={},
    levels={"GLOBAL": L.GLOBAL, "EU": L.REGION, "DE": L.COUNTRY, "DE-BY": L.STATE,
            "US": L.COUNTRY, "US-CA": L.STATE},
)  # fmt: skip


def test_chain_is_most_specific_first() -> None:
    c = build_context(RequesterIn(country="DE", state="DE-BY"), TREE, {})
    assert c.chain == ["DE-BY", "DE", "EU", "GLOBAL"]
    assert build_context(RequesterIn(state="US-CA"), TREE, {}).country == "US"
    assert build_context(RequesterIn(), TREE, {}).chain == []


def test_state_must_belong_to_country() -> None:
    with pytest.raises(Unprocessable, match="US-CA is not in DE"):
        build_context(RequesterIn(country="DE", state="US-CA"), TREE, {})


def test_country_must_be_a_country() -> None:
    for code in ("EU", "GLOBAL", "DE-BY", "ZZ"):
        with pytest.raises(Unprocessable):
            build_context(RequesterIn(country=code), TREE, {})


def test_event_date_defaults_to_today_and_says_so() -> None:
    today = date(2026, 5, 1)
    c = build_context(RequesterIn(country="DE"), TREE, {}, today=today)
    assert (c.event_date, c.event_date_source) == (today, "default")
    c = build_context(RequesterIn(country="DE", event_date=date(2026, 3, 1)), TREE, {})
    assert (c.event_date, c.event_date_source) == (date(2026, 3, 1), "request")
