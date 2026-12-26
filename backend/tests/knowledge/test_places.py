"""docs/failure-modes/tagging.md #10-#12: sections that hold rules for several places."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

import app.knowledge
from app.ingestion.places import PlaceNames, find_labels, join_units, split_units
from tests.conftest import World
from tests.knowledge.helpers import confirm, get_version, publish, rows, unique_md, upload

_CSV = Path(app.knowledge.__file__).parent / "data" / "jurisdictions.csv"
with _CSV.open(encoding="utf-8", newline="") as _f:
    NAMES = {r["code"]: r["name"] for r in csv.DictReader(_f)}

TABLE = (
    "| Country | Notice period |\n|---|---|\n"
    "| Germany | Four weeks |\n| France | Three months |\n| Japan | 30 days |"
)
MIXED_MD = f"""# Notice Policy

## 1. Scope

This policy applies to all employees.

## 2. Notice periods

The notice period depends on where you work.

{TABLE}

See section 3 for exceptions.

## 3. Exceptions

Managers may agree a longer period. See section 2.
"""


def labels(
    text: str, *, title: str | None = None, tag: tuple[str, ...] = ("GLOBAL",), lang: str = "en"
) -> list[tuple[str, tuple[str, ...]]]:
    found = find_labels(PlaceNames(NAMES, lang), title, text, tag)
    return [(p.text, p.codes) for p in found]


@pytest.mark.parametrize(
    ("text", "places"),
    [
        (TABLE, ["Germany", "France", "Japan"]),
        ("| Topic | US | UK |\n|---|---|---|\n| Leave | 10 | 28 |", ["US", "UK"]),
        ("| C | Days |\n|---|---|\n| DE | 20 |\n| FR | 25 |", ["DE", "FR"]),
        ("USA: Please submit a form. All other locations: tell your manager.", ["USA"]),
        ("- Note: For staff in the Netherlands, the notice is 14 days.", ["Netherlands"]),
        ("Receipts: for Non-US Team Members they are always required.", ["US"]),
        ("These benefits are for Australia based team members.", ["Australia"]),
    ],
)
def test_places_used_as_labels_are_found(text: str, places: list[str]) -> None:
    assert [name for name, _ in labels(text)] == places


@pytest.mark.parametrize(
    "text",
    [
        "Please tell us before you eat turkey at the office.",
        "The consultant, who is based in the Netherlands, can help with the form.",
        "| Team | Contact |\n|---|---|\n| IT | help desk |\n| People | HR team |",
        "The policy was first written for the office opened in France in 2015.",
    ],
)
def test_mentions_are_not_labels(text: str) -> None:
    assert labels(text) == []


def test_own_place_and_what_contains_it_are_fine() -> None:
    german = ("DE", "EU", "GLOBAL")
    assert labels("For employees in Germany, 30 days.", tag=german) == []
    assert labels("For employees in the EU, 20 days.", tag=german) == []
    assert labels("For employees in Bavaria, 31 days.", tag=german) == [("Bavaria", ("DE-BY",))]
    assert labels("", title="Resignation in France", tag=german) == [("France", ("FR",))]


def test_row_shared_with_another_country_is_fine() -> None:
    """After a split, "Austria, Italy" is in both parts. Warning again would be noise."""
    row = "| Country | Days |\n|---|---|\n| Austria, Italy | 30 |"
    assert labels(row, tag=("AT", "EU", "GLOBAL")) == []
    assert [n for n, _ in labels(row)] == ["Austria", "Italy"]
    # Different rules in one paragraph are still a mix.
    text = "In Austria, 30 days apply. In Italy, 26 days apply."
    assert labels(text, tag=("AT", "EU", "GLOBAL")) == [("Italy", ("IT",))]


def test_names_in_the_language_of_the_document() -> None:
    table = "| Land | Tage |\n|---|---|\n| Deutschland | 30 |\n| Frankreich | 25 |"
    assert [n for n, _ in labels(table, lang="de")] == ["Deutschland", "Frankreich"]


def test_ambiguous_name_keeps_both_meanings() -> None:
    assert labels("For employees in Georgia, ask HR.") == [("Georgia", ("GE", "US-GA"))]


def test_pieces_join_back_to_the_same_text() -> None:
    text = f"Intro.\n\n{TABLE}\n\n- One\n\n- Two"
    units = split_units(text)
    assert len(units) == 6
    assert join_units(units) == text
    assert join_units([units[0], units[2]]) == (
        "Intro.\n\n| Country | Notice period |\n|---|---|\n| France | Three months |"
    )


# --- Through the API ---------------------------------------------------------------------


async def _sections(client: AsyncClient, w: World, vid: str) -> list[dict[str, Any]]:
    r = await client.get(f"/v1/workspaces/{w.ws_b}/versions/{vid}/sections", headers=w.bob.headers)
    assert r.status_code == 200, r.text
    return list(r.json())


async def _mixed(client: AsyncClient, w: World) -> tuple[str, dict[str, Any]]:
    doc = await upload(client, w.bob, w.ws_b, unique_md(MIXED_MD), title="Notice Policy")
    vid = str(doc["versions"][0]["id"])
    section = next(s for s in await _sections(client, w, vid) if s["has_table"])
    return vid, section


async def _split(
    client: AsyncClient, w: World, vid: str, sid: str, parts: dict[str | None, list[int]]
) -> Any:
    return await client.post(
        f"/v1/workspaces/{w.ws_b}/versions/{vid}/sections/{sid}/split",
        json={"parts": [{"jurisdiction_code": c, "units": u} for c, u in parts.items()]},
        headers=w.bob.headers,
    )


# Pieces: 0 intro, 1 Germany, 2 France, 3 Japan, 4 "See section 3".
PARTS: dict[str | None, list[int]] = {"DE": [0, 1, 4], "FR": [0, 2, 4], "JP": [0, 3, 4]}


async def _confirm_as_suggested(client: AsyncClient, w: World, vid: str) -> None:
    """What the review form sends when the editor accepts the prefilled tags."""
    version = await get_version(client, w.bob, w.ws_b, vid)
    tags = version["tag_suggestions"]["sections"]
    sections = [{"section_id": s, "jurisdiction_code": t["jurisdiction"]} for s, t in tags.items()]
    await confirm(client, w.bob, w.ws_b, vid, jurisdiction="GLOBAL", sections=sections)


@pytest.mark.db
async def test_mixed_section_blocks_publishing(client: AsyncClient, world: World) -> None:
    vid, section = await _mixed(client, world)
    assert [p["text"] for p in section["other_places"]] == ["Germany", "France", "Japan"]
    await confirm(client, world.bob, world.ws_b, vid, jurisdiction="GLOBAL")

    # "Acknowledge conflicts" doesn't cover it: this needs its own, per-section check.
    r = await publish(client, world.bob, world.ws_b, vid, ack=True, expect=409)
    (place,) = r.json()["error"]["details"]["places"]
    assert place["section_id"] == section["id"]
    assert place["places"] == ["Germany", "France", "Japan"]

    r = await client.post(
        f"/v1/workspaces/{world.ws_b}/versions/{vid}/publish",
        json={"acknowledge_conflicts": True, "acknowledge_places": [section["id"]]},
        headers=world.bob.headers,
    )
    assert r.status_code == 200, r.text


@pytest.mark.db
async def test_split_table_reaches_only_its_country(
    client: AsyncClient, world: World, app_engine: AsyncEngine
) -> None:
    vid, section = await _mixed(client, world)
    r = await _split(client, world, vid, section["id"], PARTS)
    assert r.status_code == 200, r.text
    after = r.json()
    assert [s["ordinal"] for s in after] == [0, 1, 2, 3, 4]
    german = after[1]["text"]
    assert "Four weeks" in german
    assert "| Country | Notice period |" in german
    assert "depends on where you work" in german
    assert "Three months" not in german
    # References survive in every part; "see section 2" no longer has a single target.
    assert all(any(x["target_text"] == "3" for x in s["refs"]) for s in after[1:4])
    assert after[4]["refs"][0]["to_section_id"] is None

    await _confirm_as_suggested(client, world, vid)
    assert all(not s["other_places"] for s in await _sections(client, world, vid))
    await publish(client, world.bob, world.ws_b, vid, ack=True)
    found = await rows(
        app_engine,
        world.ws_b,
        "SELECT jurisdiction_code, text FROM chunks WHERE version_id = :v AND text LIKE '%| Cou%'"
        " ORDER BY ordinal",
        v=vid,
    )
    assert [(c, "Three months" in t) for c, t in found] == [
        ("DE", False),
        ("FR", True),
        ("JP", False),
    ]


@pytest.mark.db
async def test_split_must_place_everything(client: AsyncClient, world: World) -> None:
    vid, section = await _mixed(client, world)
    before = await _sections(client, world, vid)
    for parts, message in (
        ({"DE": [0, 1, 4], "FR": [2]}, "not placed: “| Japan | 30 days |”"),
        ({"DE": [0, 1, 2, 3, 4], "FR": [9]}, "no piece 10"),
        ({"DE": [0, 1, 2, 3, 4], "ZZ": [1]}, "Unknown jurisdiction"),
    ):
        r = await _split(client, world, vid, section["id"], parts)  # type: ignore[arg-type]
        assert r.status_code == 422
        assert message in r.json()["error"]["message"]
    assert await _sections(client, world, vid) == before


@pytest.mark.db
async def test_split_needs_a_new_confirmation(client: AsyncClient, world: World) -> None:
    vid, section = await _mixed(client, world)
    sections = await _sections(client, world, vid)
    tag = {"section_id": sections[2]["id"], "jurisdiction_code": "EU"}
    await confirm(client, world.bob, world.ws_b, vid, jurisdiction="GLOBAL", sections=[tag])
    parts: dict[str | None, list[int]] = {None: [0, 4], "DE": [1], "FR": [2], "JP": [3]}
    r = await _split(client, world, vid, section["id"], parts)
    assert r.status_code == 200, r.text
    # The part for everyone is where "see section 2" leads now.
    assert r.json()[5]["refs"][0]["to_section_id"] == r.json()[1]["id"]

    version = await get_version(client, world.bob, world.ws_b, vid)
    assert version["pipeline_status"] == "awaiting_review"
    assert version["tags_confirmed_at"] is None
    await publish(client, world.bob, world.ws_b, vid, ack=True, expect=409)
    # What was confirmed before isn't lost; it prefills the form.
    assert version["tag_suggestions"]["version"]["jurisdiction"] == "GLOBAL"
    assert version["tag_suggestions"]["sections"][sections[2]["id"]]["jurisdiction"] == "EU"

    await _confirm_as_suggested(client, world, vid)
    await publish(client, world.bob, world.ws_b, vid, ack=True)
    r = await _split(client, world, vid, r.json()[1]["id"], parts)
    assert r.status_code == 409  # published text never changes
