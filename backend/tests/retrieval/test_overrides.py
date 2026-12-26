"""docs/failure-modes/precedence.md #5–#8: what an override covers, and what survives it."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from httpx import AsyncClient

from app.providers.reranker import get_reranker
from app.providers.reranker.fake import FakeReranker
from tests.knowledge.helpers import rows, topic_id
from tests.retrieval.test_retrieval import KB, kb, leave, titles

__all__ = ["kb"]  # fixture

pytestmark = pytest.mark.db

SICK = "\n\n## 2. Sick pay\n\n2.1 Staff receive ten days of sick pay."
BEREAVEMENT = "\n\n## 2. Bereavement\n\n2.1 Staff receive five days of bereavement leave."


@pytest.fixture
def judge(client: AsyncClient) -> Iterator[Any]:
    """Only text containing the given word helps answer the question."""
    overrides = client._transport.app.dependency_overrides  # type: ignore[attr-defined]

    def use(word: str, partly: str = "(no such text)") -> None:
        fake = FakeReranker(lambda _q, p: 3 if word in p else 2 if partly in p else 1)
        overrides[get_reranker] = lambda: fake

    yield use
    overrides.pop(get_reranker, None)


async def ask_de(kb: KB, query: str = "leave days", day: str = "2026-08-01") -> Any:
    return await kb.ask(query, country="DE", event_date=day)


def texts(result: Any, key: str) -> str:
    return " ".join(h["text"] for h in result[key])


async def test_override_covers_only_the_topics_it_has(kb: KB) -> None:
    sick = await topic_id(kb.client, kb.who, kb.ws, "sick_pay")
    _, world = await kb.add(
        "Global", leave(20) + SICK, "GLOBAL", section_topics={"2. Sick pay": sick}
    )
    await kb.add("Germany", leave(30), "DE", supersedes=[world])
    r = await ask_de(kb)
    assert "30 days" in texts(r, "hits")
    assert "sick pay" in texts(r, "hits")  # Germany says nothing about it: Global still applies
    assert "20 days" in texts(r, "overridden")
    assert "20 days" not in texts(r, "hits")


async def test_override_needs_a_shared_topic(kb: KB) -> None:
    _, world = await kb.add("Global", leave(20), "GLOBAL", topic="sick_pay")
    _, untagged = await kb.add("Untagged", leave(21), "GLOBAL", topic=None)
    for target in (world, untagged):
        with pytest.raises(AssertionError, match="no topic in common"):
            await kb.add("Germany", leave(30), "DE", supersedes=[target])


async def test_new_version_keeps_its_relations(kb: KB) -> None:
    _, world = await kb.add("Global", leave(20), "GLOBAL")
    _, eu = await kb.add("EU", leave(19), "EU")
    doc, _ = await kb.add("Germany", leave(30), "DE", supersedes=[world], supplements=[eu])
    _, v2 = await kb.add("Germany", leave(31), "DE", document=doc, effective_from=date(2026, 7, 1))
    r = await ask_de(kb)
    assert (titles(r), titles(r, "overridden")) == ({"Germany", "EU"}, {"Global"})
    url = f"/v1/workspaces/{kb.ws}/versions/{v2}"
    detail = (await kb.client.get(url, headers=kb.who.headers)).json()
    kinds = {(x["kind"], x["to_version_id"]) for x in detail["relations"]}
    assert kinds == {("supersedes", world), ("supplements", eu)}


async def test_editor_can_end_an_override(kb: KB, app_engine: Any) -> None:
    _, world = await kb.add("Global", leave(20), "GLOBAL")
    doc, _ = await kb.add("Germany", leave(30), "DE", supersedes=[world])
    _, v2 = await kb.add(
        "Germany", leave(31), "DE", document=doc, effective_from=date(2026, 7, 1), supersedes=[]
    )
    r = await ask_de(kb)
    assert (titles(r), r["overridden"]) == ({"Germany", "Global"}, [])
    found = await rows(
        app_engine,
        kb.ws,
        "SELECT data FROM audit_events WHERE action = 'version.published' AND target_id = :v",
        v=v2,
    )
    assert found[0][0]["dropped_supersedes"] == str([world])


async def test_only_a_set_aside_rule_answers(kb: KB, judge: Any) -> None:
    """Too broad a tag: the bereavement section inherits the document's "leave" topic."""
    _, world = await kb.add("Global", leave(20) + BEREAVEMENT, "GLOBAL")
    await kb.add("Germany", leave(30), "DE", supersedes=[world])
    judge("bereavement")
    r = await ask_de(kb, "How many days of bereavement leave?")
    assert (r["status"], r["hits"], r["check_override"]) == ("only_overridden", [], True)
    best = max(r["overridden"], key=lambda h: h["relevance"])
    assert "five days of bereavement" in best["text"]


async def test_replaced_rule_that_answers_better_is_flagged(kb: KB, judge: Any) -> None:
    """Germany's text only partly answers; the carry-over rule exists only in the Global one."""
    carry = leave(20) + "\n\n1.2 Up to 5 unused days may be carried over."
    _, world = await kb.add("Global", carry, "GLOBAL")
    await kb.add("Germany", leave(30), "DE", supersedes=[world])
    judge("carried over", partly="30 days")
    r = await ask_de(kb, "Can I carry leave over?")
    assert (r["status"], titles(r), r["check_override"]) == ("ok", {"Germany"}, True)


async def test_normal_override_is_not_flagged(kb: KB, judge: Any) -> None:
    _, world = await kb.add("Global", leave(20), "GLOBAL")
    await kb.add("Germany", leave(30), "DE", supersedes=[world])
    judge("annual leave")  # both answer the question; the German rule is the one in force
    r = await ask_de(kb)
    assert (r["status"], titles(r), titles(r, "overridden")) == ("ok", {"Germany"}, {"Global"})
    assert r["check_override"] is False
    judge("laptop")
    assert (await ask_de(kb))["status"] == "no_evidence"
