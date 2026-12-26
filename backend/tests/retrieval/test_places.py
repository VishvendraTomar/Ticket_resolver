"""docs/failure-modes/tagging.md #10 — a table with a row per country, asked from France."""

from __future__ import annotations

from typing import Any

import pytest

from tests.knowledge.helpers import confirm, unique_md, upload
from tests.retrieval.test_retrieval import KB, kb  # noqa: F401  (fixture)

pytestmark = pytest.mark.db

MD = """# Notice Policy

## 1. Notice periods

The notice period depends on where you work.

| Country | Notice period |
|---|---|
| Germany | Four weeks |
| France | Three months |
"""


async def _publish(kb: KB, title: str, parts: list[dict[str, Any]] | None) -> None:  # noqa: F811
    doc = await upload(kb.client, kb.who, kb.ws, unique_md(MD), title=title)
    vid = doc["versions"][0]["id"]
    url = f"/v1/workspaces/{kb.ws}/versions/{vid}/sections"
    section = (await kb.client.get(url, headers=kb.who.headers)).json()[0]
    tags = []
    if parts:
        new = await kb.post(f"/versions/{vid}/sections/{section['id']}/split", {"parts": parts})
        tags = [
            {"section_id": s["id"], "jurisdiction_code": p["jurisdiction_code"]}
            for s, p in zip(new, parts, strict=False)
        ]
    await confirm(kb.client, kb.who, kb.ws, vid, jurisdiction="GLOBAL", sections=tags)
    checked = [] if parts else [section["id"]]
    await kb.post(
        f"/versions/{vid}/publish", {"acknowledge_conflicts": True, "acknowledge_places": checked}
    )


async def _seen_from(kb: KB, country: str) -> str:  # noqa: F811
    result = await kb.ask("notice period", country=country, event_date="2026-08-01")
    return " ".join(h["text"] for h in result["hits"])


async def test_whole_table_shows_other_countries(kb: KB) -> None:  # noqa: F811
    """Why publishing asks: the filter lets a GLOBAL chunk through, whatever is inside it."""
    await _publish(kb, "Whole table", None)
    assert "Four weeks" in await _seen_from(kb, "FR")


async def test_split_table_shows_only_your_country(kb: KB) -> None:  # noqa: F811
    parts = [
        {"jurisdiction_code": "DE", "units": [0, 1, 3]},
        {"jurisdiction_code": "FR", "units": [0, 2, 3]},
        {"jurisdiction_code": None, "units": [0, 3]},
    ]
    await _publish(kb, "Split table", parts)
    france, germany, japan = [await _seen_from(kb, c) for c in ("FR", "DE", "JP")]
    assert "Three months" in france
    assert "Four weeks" not in france
    assert "Four weeks" in germany
    assert "Three months" not in germany
    assert "depends on where you work" in japan
    assert "weeks" not in japan
    assert "months" not in japan
