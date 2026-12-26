"""docs/failure-modes/evaluation.md #16: a test run never spends money by accident."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from app.providers.embeddings.base import InputType
from app.providers.embeddings.fake import FakeRawEmbedder
from app.providers.embeddings.validating import ValidatingEmbedder
from app.providers.llm.fake import FakeLLM
from app.providers.reranker.fake import FakeReranker
from app.retrieval.translate import Translations

SCRIPT = Path(__file__).resolve().parents[3] / "eval" / "saved_answers.py"


@pytest.fixture(scope="module")
def saving() -> Any:
    spec = importlib.util.spec_from_file_location("saved_answers", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def ask_all(saving: Any, file: Path, *, paid: bool) -> tuple[list[Any], int, Any]:
    raw, llm, judge = FakeRawEmbedder(8), FakeLLM(), FakeReranker()
    saved = saving.SavedAnswers(file, paid=paid)
    embedder = saving.SavingEmbedder(ValidatingEmbedder(raw, max_tokens=100), saved)
    answers = [
        await embedder.embed(["leave", "sick pay"], InputType.QUERY),
        await saving.SavingLLM(llm, saved, "m").structured(
            system="s", user="u", schema=Translations
        ),
        await saving.SavingReranker(judge, saved, "m").rerank("q", ["p"]),
    ]
    return answers, len(raw.calls) + len(llm.calls) + len(judge.calls), saved


async def test_the_second_time_is_free(saving: Any, tmp_path: Path) -> None:
    file = tmp_path / "answers.jsonl"
    first, calls, saved = await ask_all(saving, file, paid=True)
    assert (calls, sum(saved.calls.values())) == (4, 4)
    again, calls, _ = await ask_all(saving, file, paid=False)
    assert calls == 0
    assert again == first


async def test_nothing_is_spent_without_permission(saving: Any, tmp_path: Path) -> None:
    saved = saving.SavedAnswers(tmp_path / "none", paid=False)
    raw, llm, judge = FakeRawEmbedder(8), FakeLLM(), FakeReranker()
    embedder = saving.SavingEmbedder(ValidatingEmbedder(raw, max_tokens=100), saved)
    with pytest.raises(saving.NotPaidFor):
        await embedder.embed(["leave"], InputType.QUERY)
    with pytest.raises(saving.NotPaidFor):
        await saving.SavingLLM(llm, saved, "m").structured(system="", user="", schema=Translations)
    with pytest.raises(saving.NotPaidFor):
        await saving.SavingReranker(judge, saved, "m").rerank("q", ["p"])
    assert raw.calls == llm.calls == judge.calls == []
