"""docs/failure-modes/retrieval.md, context.md, precedence.md — through the API, as app_user."""

from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import get_sessionmaker, set_context
from app.retrieval import repo
from app.retrieval.fusion import SearchText
from tests.conftest import Person, World
from tests.knowledge.helpers import add_version, confirm, rows, unique_md, upload

pytestmark = pytest.mark.db

EMPLOYEE = {"worker_type": "employee"}


@dataclass
class KB:
    client: AsyncClient
    who: Person
    ws: str

    async def post(self, path: str, body: dict[str, Any], expect: int = 200) -> Any:
        r = await self.client.post(
            f"/v1/workspaces/{self.ws}{path}", json=body, headers=self.who.headers
        )
        assert r.status_code == expect, r.text
        return r.json()

    async def add(
        self, title: str, body: str, code: str, *, document: str | None = None, **kw: Any
    ) -> tuple[str, str]:
        """Publish a policy. Returns (document_id, version_id)."""
        relations = {k: kw.pop(k) for k in ("supersedes", "supplements") if k in kw}
        overrides = kw.pop("annex", {})
        topics = kw.pop("section_topics", {})
        language = kw.pop("language", "en")
        md = unique_md(f"# {title}\n\n{body}")
        if document is None:
            doc = await upload(self.client, self.who, self.ws, md, title=title, language=language)
            document, vid = doc["id"], doc["versions"][0]["id"]
        else:
            vid = (await add_version(self.client, self.who, self.ws, document, md)).json()["id"]
        url = f"/v1/workspaces/{self.ws}/versions/{vid}/sections"
        found = (await self.client.get(url, headers=self.who.headers)).json()
        sections = [
            {
                "section_id": s["id"],
                "jurisdiction_code": overrides.get(s["title"]),
                "topic_id": topics.get(s["title"]),
            }
            for s in found
            if s["title"] in overrides or s["title"] in topics
        ]
        await confirm(
            self.client, self.who, self.ws, vid, jurisdiction=code, sections=sections, **kw
        )
        await self.post(f"/versions/{vid}/publish", {"acknowledge_conflicts": True, **relations})
        return document, vid

    async def ask(self, query: str, expect: int = 200, limit: int = 20, **requester: Any) -> Any:
        body = {"query": query, "limit": limit, "requester": requester}
        return await self.post("/retrieve", body, expect)


@pytest.fixture
async def kb(client: AsyncClient, world: World) -> KB:
    kb = KB(client, world.bob, world.ws_b)
    field = {"key": "worker_type", "name": "Type", "allowed_values": ["employee", "contractor"]}
    await kb.post("/scope-fields", field, 201)
    return kb


def titles(result: Any, key: str = "hits") -> set[str]:
    return {h["document_title"] for h in result[key]}


def leave(days: int) -> str:
    return f"## 1. Annual leave\n\n1.1 Staff receive {days} days of paid annual leave per year."


async def test_only_applicable_chunks_come_back(kb: KB, app_engine: AsyncEngine) -> None:
    """Near-identical rules everywhere; compare with an independent check per requester."""
    places = ["GLOBAL", "EU", "DE", "DE-BY", "FR", "GB", "US", "US-CA", "US-NY"]
    for n, code in enumerate(places):
        scope = [{}, EMPLOYEE, {"worker_type": "contractor"}, {"worker_type": "*"}][n % 4]
        to = date(2026, 7, 1) if n % 3 == 0 else None
        await kb.add(f"Leave {code}", leave(20 + n), code, scope=scope, effective_to=to)
        await kb.add(
            f"Later {code}", leave(40 + n), code, scope=EMPLOYEE, effective_from=date(2026, 7, 1)
        )
    # A draft must never appear.
    await upload(kb.client, kb.who, kb.ws, unique_md(leave(99)), title="Draft")

    chunks = await rows(
        app_engine,
        kb.ws,
        "SELECT c.id::text, c.jurisdiction_code, c.scope, c.effective_from, c.effective_to, "
        "c.version_status::text FROM chunks c",
    )
    chains = {
        "DE": ["DE", "EU", "GLOBAL"],
        "DE-BY": ["DE-BY", "DE", "EU", "GLOBAL"],
        "FR": ["FR", "EU", "GLOBAL"],
        "GB": ["GB", "GLOBAL"],
        "US": ["US", "GLOBAL"],
        "US-CA": ["US-CA", "US", "GLOBAL"],
        "IN": ["IN", "GLOBAL"],
    }
    days = [date(2025, 12, 31), date(2026, 1, 1), date(2026, 6, 30), date(2026, 7, 1)]
    seen = 0
    for (code, chain), worker, day in itertools.product(
        chains.items(), (None, "employee", "contractor"), days
    ):
        expected = {
            cid
            for cid, where, scope, start, end, status in chunks
            if status == "published"
            and where in chain
            and start <= day
            and (end is None or day < end)
            and scope.get("worker_type", "*") in ("*", worker)
        }
        who = {"state": code} if "-" in code else {"country": code}
        scope = {"worker_type": worker} if worker else {}
        r = await kb.ask("annual leave days", event_date=day.isoformat(), scope=scope, **who)
        assert {h["chunk_id"] for h in r["hits"]} == expected, (code, worker, day)
        assert r["trace"]["allowed_chunks"] == len(expected)
        seen += len(expected)
    assert seen > 100  # the check would be worthless if everything were empty


async def test_unknown_country_is_never_global(kb: KB) -> None:
    await kb.add("Global", leave(25), "GLOBAL")
    r = await kb.ask("annual leave days")
    assert (r["status"], r["clarify"], r["hits"]) == ("needs_context", ["country"], [])


async def test_event_date_picks_the_version(kb: KB) -> None:
    doc, _ = await kb.add("Leave", leave(25), "GB")
    await kb.add("Leave", leave(28), "GB", document=doc, effective_from=date(2026, 7, 1))
    june = await kb.ask("annual leave", country="GB", event_date="2026-06-30")
    july = await kb.ask("annual leave", country="GB", event_date="2026-07-01")
    assert ["25 days" in h["text"] for h in june["hits"]] == [True]
    assert ["28 days" in h["text"] for h in july["hits"]] == [True]


async def test_misspelled_facts_are_refused(kb: KB) -> None:
    """Dropped silently, each of these gives a confident answer for someone else."""
    for wrong in ({"date": "2026-03-01"}, {"worker_type": "contractor"}, {"Country": "FR"}):
        error = await kb.ask("annual leave", expect=422, country="DE", **wrong)
        assert next(iter(wrong)) in str(error)


async def test_no_evidence_when_nothing_applies(kb: KB) -> None:
    await kb.add("Germany", leave(30), "DE")
    r = await kb.ask("annual leave days", country="FR")
    assert (r["status"], r["hits"], r["clarify"]) == ("no_evidence", [], [])


async def test_cross_reference_cannot_leave_the_chain(kb: KB) -> None:
    body = leave(30) + " See Annex A and Annex B.\n\n## Annex A\n\nForms.\n\n## Annex B\n\nMunich."
    await kb.add("Germany", body, "DE", annex={"Annex B": "DE-BY"})

    async def links(**who: str) -> list[str]:
        r = await kb.ask("paid annual leave staff receive", **who)
        hit = next(h for h in r["hits"] if "30 days" in h["text"])
        return [link["target_text"] for link in hit["linked"]]

    assert await links(country="DE") == ["Annex A"]
    assert await links(state="DE-BY") == ["Annex A", "Annex B"]


async def test_missing_state_is_asked_for_when_it_matters(kb: KB) -> None:
    await kb.add("US", "## 1. Laptops\n\n1.1 Laptops are replaced every four years.", "US")
    await kb.add("CA", "## 1. Sick leave\n\n1.1 Accrue one sick hour per 30 worked.", "US-CA")
    r = await kb.ask("sick leave hours accrue", country="US")
    assert r["clarify"] == ["state"]
    assert "CA" not in titles(r)  # the field is named; the text isn't leaked
    assert (await kb.ask("sick leave hours accrue", state="US-NY"))["clarify"] == []


async def test_unknown_worker_type_is_asked_for(kb: KB) -> None:
    await kb.add("Germany", leave(30), "DE", scope=EMPLOYEE)
    r = await kb.ask("annual leave days", country="DE")
    assert (r["status"], r["clarify"], r["hits"]) == ("needs_context", ["worker_type"], [])
    r = await kb.ask("annual leave days", country="DE", scope={"worker_type": "contractor"})
    assert (r["status"], r["clarify"]) == ("no_evidence", [])


async def test_unknown_scope_value_is_rejected(kb: KB) -> None:
    await kb.ask("leave", 422, country="DE", scope={"worker_type": "freelancer"})
    await kb.ask("leave", 422, country="DE", scope={"grade": "7"})


async def test_question_words_missing_from_the_policy_do_not_block_keywords(
    kb: KB, app_engine: AsyncEngine
) -> None:
    await kb.add("Germany", leave(30), "DE")
    await kb.add("Laptops", "## 1. Laptops\n\n1.1 Replaced every four years.", "DE")
    await rows(app_engine, kb.ws, "DELETE FROM chunk_embeddings RETURNING 1")  # keywords only
    r = await kb.ask("Hello, could someone please confirm my annual leave?", country="DE")
    assert titles(r) == {"Germany"}


async def test_only_rare_words_count_as_keywords(kb: KB) -> None:
    """ "days" is everywhere and says nothing; "COBRA" is in one passage and says everything."""
    for i in range(5):
        await kb.add(f"Leave {i}", leave(20 + i), "DE")
    await kb.add("Leaving", "## 1. Leaving\n\n1.1 COBRA lasts for 60 days.", "DE")
    f = repo.Filter(uuid.UUID(kb.ws), ["DE", "EU", "GLOBAL"], date(2026, 3, 1), {})

    async def found(question: str) -> list[str]:
        async with get_sessionmaker()() as session, session.begin():
            await set_context(session, workspace_id=uuid.UUID(kb.ws))
            ids = await repo.keyword_ranking(session, f, SearchText(question))
            chunks = await repo.chunks_by_id(session, ids)
            return [chunks[i].text for i in ids]

    assert await found("How many days?") == []
    (only,) = await found("How many days does COBRA last?")
    assert "COBRA" in only
    assert await found("???") == []


async def test_glossary_bridges_vocabulary(kb: KB, app_engine: AsyncEngine) -> None:
    await kb.add("Germany", leave(30), "DE")
    await rows(app_engine, kb.ws, "DELETE FROM chunk_embeddings RETURNING 1")
    assert (await kb.ask("PTO?", country="DE"))["hits"] == []
    await kb.post("/glossary", {"term": "annual leave", "synonyms": ["PTO"]}, 201)
    assert titles(await kb.ask("PTO?", country="DE")) == {"Germany"}


async def test_missing_embeddings_are_reported(kb: KB, app_engine: AsyncEngine) -> None:
    await kb.add("Germany", leave(30), "DE")
    assert (await kb.ask("leave", country="DE"))["trace"]["chunks_without_embedding"] == 0
    async with app_engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": kb.ws})
        await conn.execute(text("UPDATE chunk_embeddings SET model = 'old/model@768'"))
    r = await kb.ask("annual leave", country="DE")
    assert r["trace"]["chunks_without_embedding"] == r["trace"]["allowed_chunks"] == 1
    assert titles(r) == {"Germany"}


async def test_country_policy_overrides_global(kb: KB) -> None:
    _, world_v = await kb.add("Global", leave(25), "GLOBAL")
    _, de_v = await kb.add("Germany", leave(30), "DE", supersedes=[world_v])
    r = await kb.ask("annual leave days", country="DE")
    assert (titles(r), titles(r, "overridden")) == ({"Germany"}, {"Global"})
    assert r["overridden"][0]["overridden_by_version_id"] == de_v
    assert titles(await kb.ask("annual leave days", country="FR")) == {"Global"}


async def test_supplement_is_kept(kb: KB) -> None:
    _, eu = await kb.add("EU", leave(20), "EU")
    await kb.add("Germany", leave(30), "DE", supplements=[eu])
    r = await kb.ask("annual leave days", country="DE")
    assert {(h["document_title"], h["level"]) for h in r["hits"]} == {
        ("EU", "region"),
        ("Germany", "country"),
    }


async def test_override_survives_a_new_global_version(kb: KB) -> None:
    doc, v1 = await kb.add("Global", leave(25), "GLOBAL")
    await kb.add("Germany", leave(30), "DE", supersedes=[v1])
    await kb.add("Global", leave(26), "GLOBAL", document=doc, effective_from=date(2026, 7, 1))
    r = await kb.ask("annual leave days", country="DE", event_date="2026-08-01")
    assert (titles(r), titles(r, "overridden")) == ({"Germany"}, {"Global"})


async def test_override_needs_to_apply_to_the_person(kb: KB) -> None:
    _, v1 = await kb.add("Global", leave(25), "GLOBAL")
    await kb.add("Germany", leave(30), "DE", supersedes=[v1], scope=EMPLOYEE)
    r = await kb.ask("annual leave days", country="DE", scope={"worker_type": "contractor"})
    assert (titles(r), r["overridden"]) == ({"Global"}, [])
