"""docs/failure-modes/evaluation.md #10-#12: the break switches."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import AuthProvider, Environment, Settings, get_settings
from app.ingestion.tagging import TagSuggestions
from app.providers import breaker
from app.providers.breaker import Mode, Step, broken
from app.providers.embeddings import get_embedder
from app.providers.embeddings.base import EmbeddingUnavailable, InputType
from app.providers.embeddings.fake import FakeRawEmbedder
from app.providers.llm import get_llm
from app.providers.llm.base import LLMUnavailable
from app.providers.llm.fake import FakeLLM
from app.providers.parser import get_parser
from app.providers.parser.fake import FakeParser
from app.providers.reranker import get_reranker
from app.providers.reranker.base import RerankerError
from app.providers.reranker.fake import FakeReranker
from app.retrieval.translate import Translations

GETTERS: list[Callable[[], Any]] = [get_embedder, get_llm, get_parser, get_reranker]


@pytest.fixture
def switches(tmp_path: Path) -> Path:
    return tmp_path / "switches"


@pytest.mark.parametrize("env", [Environment.STAGING, Environment.PRODUCTION])
def test_refused_outside_local_and_test(env: Environment, switches: Path) -> None:
    with pytest.raises(ValidationError, match="BREAK_FILE is only allowed"):
        Settings(  # type: ignore[call-arg]
            environment=env,
            break_file=switches,
            auth_provider=AuthProvider.CLERK,
            _env_file=None,
        )


@pytest.mark.parametrize("line", ["serach=down", "search=dwon", "search"])
def test_typing_mistakes_are_errors(switches: Path, line: str) -> None:
    switches.write_text(line)
    with pytest.raises(ValueError, match="is not a valid"):
        broken(switches, Step.JUDGE)  # whichever step looks first


def test_read_at_every_call(switches: Path) -> None:
    assert broken(switches, Step.SEARCH) is None  # no file
    switches.write_text("# today\nsearch = down  # outage\njudge=nonsense\n")
    assert broken(switches, Step.SEARCH) is Mode.DOWN
    assert broken(switches, Step.TAG) is None
    switches.write_text("")
    assert broken(switches, Step.SEARCH) is None


@pytest.fixture
def fresh() -> Iterator[None]:
    def clear() -> None:
        for cached in (get_settings, *GETTERS):
            cached.cache_clear()  # type: ignore[attr-defined]

    clear()
    yield
    clear()


@pytest.mark.parametrize("on", [True, False])
def test_every_service_gets_its_switch(
    monkeypatch: pytest.MonkeyPatch, fresh: None, switches: Path, on: bool
) -> None:
    monkeypatch.setenv("RERANKER_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-key")
    monkeypatch.setenv("BREAK_FILE", str(switches) if on else "")
    with monkeypatch.context() as mp:
        embedder: Any = get_embedder()
        services = [embedder.raw, get_llm(), get_parser(), get_reranker()]
        mp.undo()
    names = [type(s).__name__.startswith("Breakable") for s in services]
    assert names == [on] * 4


async def test_down(switches: Path) -> None:
    switches.write_text("".join(f"{s}=down\n" for s in Step))
    embedder = breaker.BreakableEmbedder(FakeRawEmbedder(8), switches)
    llm = breaker.BreakableLLM(FakeLLM(), switches)
    with pytest.raises(EmbeddingUnavailable):
        await embedder.embed_one("x", InputType.QUERY)
    for schema in (TagSuggestions, Translations):
        with pytest.raises(LLMUnavailable):
            await llm.structured(system="", user="", schema=schema)
    with pytest.raises(RerankerError):
        await breaker.BreakableReranker(FakeReranker(), switches).rerank("q", ["p"])
    with pytest.raises(ConnectionError):
        breaker.BreakableParser(FakeParser(), switches).parse(b"# x", "text/markdown", "x.md")


async def test_nonsense_is_well_formed(switches: Path) -> None:
    switches.write_text("".join(f"{s}=nonsense\n" for s in Step))
    raw = FakeRawEmbedder(8)
    embedder = breaker.BreakableEmbedder(raw, switches)
    a, b = [await embedder.embed_one(t, InputType.QUERY) for t in ("leave", "sick pay")]
    assert a == b
    assert len(a) == 8
    said = {"question_language": "en", "translations": [{"language": "de", "text": "Urlaub"}]}
    llm = breaker.BreakableLLM(FakeLLM(lambda *_: said), switches)
    out = await llm.structured(system="", user="", schema=Translations)
    assert out.value.translations[0].text == breaker.UNRELATED
    judged = await breaker.BreakableReranker(FakeReranker(), switches).rerank("q", ["p", "p"])
    assert judged.scores == [0.0, 0.0]


async def test_one_switch_leaves_the_others_alone(switches: Path) -> None:
    switches.write_text("search=down\ntranslate=down")
    embedder = breaker.BreakableEmbedder(FakeRawEmbedder(8), switches)
    assert await embedder.embed_one("x", InputType.DOCUMENT)
    llm = breaker.BreakableLLM(FakeLLM(), switches)
    assert await llm.structured(system="", user="", schema=TagSuggestions)
