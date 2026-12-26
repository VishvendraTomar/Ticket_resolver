"""docs/failure-modes/ingestion.md #18-#20: ending a policy, and withdrawing a mistake."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.knowledge.helpers import get_version, rows
from tests.retrieval.test_retrieval import KB, kb, leave  # noqa: F401  (fixture)

# ruff: noqa: F811
pytestmark = pytest.mark.db


async def days(kb: KB, on: str, country: str = "DE") -> list[str]:
    """Which leave rules someone sees for that date, e.g. ["20"]."""
    result = await kb.ask("paid annual leave days", country=country, event_date=on)
    return sorted(h["text"].split(" receive ")[1].split(" ")[0] for h in result["hits"])


async def end(kb: KB, vid: str, on: str | None, expect: int = 200) -> Any:
    return await kb.post(f"/versions/{vid}/end", {"effective_to": on}, expect)


async def withdraw(kb: KB, vid: str, expect: int = 200) -> Any:
    return await kb.post(f"/versions/{vid}/withdraw", {"reason": "Wrong file"}, expect)


async def test_ended_policy_still_answers_for_earlier_dates(kb: KB) -> None:
    _, vid = await kb.add("Leave", leave(20), "DE")
    body = await end(kb, vid, "2026-07-01")
    assert (body["status"], body["effective_to"]) == ("published", "2026-07-01")
    assert await days(kb, "2026-03-10") == ["20"]
    assert await days(kb, "2026-06-30") == ["20"]  # the last day it applies
    assert await days(kb, "2026-07-01") == []


async def test_withdrawn_policy_is_never_used(kb: KB, app_engine: AsyncEngine) -> None:
    _, vid = await kb.add("Leave", leave(99), "DE")
    await kb.post(f"/versions/{vid}/withdraw", {"reason": " "}, 422)
    body = await withdraw(kb, vid)
    assert body["version"]["status"] == "retired"
    assert body["reopened"] == []
    assert await days(kb, "2026-03-10") == []
    logged = await rows(
        app_engine,
        kb.ws,
        "SELECT data->>'reason' FROM audit_events WHERE action = 'version.withdrawn'",
    )
    assert logged == [("Wrong file",)]
    await withdraw(kb, vid, 409)
    await end(kb, vid, "2026-07-01", 409)


async def test_withdrawing_gives_the_dates_back(kb: KB) -> None:
    """Version 2 closed version 1. Without version 2, version 1 must be open again."""
    doc, v1 = await kb.add("Leave", leave(20), "DE")
    _, v2 = await kb.add("Leave", leave(99), "DE", document=doc, effective_from=date(2026, 7, 1))
    assert await days(kb, "2026-08-01") == ["99"]
    (reopened,) = (await withdraw(kb, v2))["reopened"]
    assert (reopened["id"], reopened["effective_to"]) == (v1, None)
    assert await days(kb, "2026-08-01") == ["20"]


async def test_withdrawing_from_the_middle(kb: KB) -> None:
    doc, v1 = await kb.add("Leave", leave(20), "DE")
    _, v2 = await kb.add("Leave", leave(99), "DE", document=doc, effective_from=date(2026, 4, 1))
    _, v3 = await kb.add("Leave", leave(30), "DE", document=doc, effective_from=date(2026, 8, 1))
    await withdraw(kb, v2)
    assert await days(kb, "2026-05-01") == ["20"]
    assert await days(kb, "2026-08-01") == ["30"]
    # Version 1 now runs up to version 3, so withdrawing that one reopens it too.
    await withdraw(kb, v3)
    assert (await get_version(kb.client, kb.who, kb.ws, v1))["effective_to"] is None
    assert await days(kb, "2026-09-01") == ["20"]


async def test_end_date_set_by_hand_is_not_undone(kb: KB) -> None:
    """Version 1 was ended by an editor, not by version 2: withdrawing 2 leaves it alone."""
    doc, v1 = await kb.add("Leave", leave(20), "DE")
    await end(kb, v1, "2026-07-01")
    _, v2 = await kb.add("Leave", leave(99), "DE", document=doc, effective_from=date(2026, 7, 1))
    assert (await withdraw(kb, v2))["reopened"] == []
    assert await days(kb, "2026-08-01") == []


async def test_end_date_is_checked_and_can_be_corrected(kb: KB) -> None:
    doc, v1 = await kb.add("Leave", leave(20), "DE")
    error = await end(kb, v1, "2026-01-01", 422)
    assert "withdraw it" in error["error"]["message"]
    await end(kb, v1, "2026-05-01")
    await end(kb, v1, "2026-06-01")  # a typo, corrected
    assert await days(kb, "2026-05-15") == ["20"]
    await kb.add("Leave", leave(30), "DE", document=doc, effective_from=date(2026, 8, 1))
    for overlapping in ("2026-09-01", None):
        error = await end(kb, v1, overlapping, 409)
        assert "another version" in error["error"]["message"]
    assert await days(kb, "2026-08-15") == ["30"]


async def test_ended_override_lets_the_general_rule_back(kb: KB) -> None:
    """While the German rule applies it replaces the Global one; afterwards Global is back."""
    _, world = await kb.add("Global leave", leave(20), "GLOBAL")
    _, german = await kb.add("German leave", leave(30), "DE", supersedes=[world])
    await end(kb, german, "2026-07-01")
    assert await days(kb, "2026-03-01") == ["30"]
    assert await days(kb, "2026-08-01") == ["20"]


async def test_relations_come_from_the_version_that_was_right(kb: KB) -> None:
    """A withdrawn version's settings may be the mistake; prefer the one still in use."""
    _, world = await kb.add("Global leave", leave(20), "GLOBAL")
    doc, _ = await kb.add("German leave", leave(30), "DE", supersedes=[world])
    _, wrong = await kb.add(
        "German leave",
        leave(99),
        "DE",
        document=doc,
        effective_from=date(2026, 4, 1),
        supersedes=[],
    )
    await withdraw(kb, wrong)
    await kb.add("German leave", leave(31), "DE", document=doc, effective_from=date(2026, 5, 1))
    assert await days(kb, "2026-06-01") == ["31"]
