"""eval/run_golden.py must keep working, and its numbers must mean what they say (offline)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from app import main
from app.evaluation import golden
from app.providers.breaker import BreakableReranker
from app.providers.parser.docling import DoclingParser
from app.providers.reranker import get_reranker
from app.providers.reranker.fake import FakeReranker

SCRIPT = Path(__file__).resolve().parents[3] / "eval" / "run_golden.py"

pytestmark = pytest.mark.db


@pytest.fixture
def runner(app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """The script, with a judge that keeps everything until `runner.switches` breaks it."""
    docling = DoclingParser(max_pages=300, timeout_seconds=120)
    monkeypatch.setattr("workers.tasks.get_parser", lambda: docling)
    monkeypatch.setattr(sys, "path", [str(SCRIPT.parents[1] / "seed"), *sys.path])
    spec = importlib.util.spec_from_file_location("run_golden", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module: Any = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "run_golden", module)
    spec.loader.exec_module(module)
    module.switches = tmp_path / "switches"
    create = main.create_app

    def app_with_judge() -> FastAPI:
        app = create()
        judge = BreakableReranker(FakeReranker(), module.switches)
        app.dependency_overrides[get_reranker] = lambda: judge
        return app

    monkeypatch.setattr(main, "create_app", app_with_judge)
    return module


async def test_golden_set(runner: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    cases = golden.load(runner.GOLDEN)
    good = await runner.run(cases)
    assert [b for r in good for b in r.breaches] == []  # the hard rules, whatever the models are
    assert not any(r.failed for r in good)
    text = runner.report(good)
    assert golden.fingerprint(runner.GOLDEN) in text
    assert "`fake/hash@768`" in text
    # The stand-in models match words only. This notices a big drop, not quality.
    assert sum(not r.lost for r in good if r.case.rules) >= 40

    # A judge that rejects everything raises no error anywhere, but shows up here (#14).
    runner.switches.write_text("judge=nonsense")
    bad = await runner.run([c for c in cases if c.kind == "plain"])
    assert [r.lost for r in bad] == [["judge"]] * len(bad)
    assert "| judge | 7 |" in runner.report(bad)


async def test_report_says_when_a_service_was_down(
    runner: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = golden.Case(id="x", kind="plain", question="x", rules=[])
    results = [runner.Result(case, unjudged=True), runner.Result(case, failed=True)]

    class WithJudge:
        embedding_model_key, llm_provider = "e", "vertex"
        llm_small_model, reranker_model, reranker_provider = "l", "j", "openai"

    monkeypatch.setattr(runner, "get_settings", lambda: WithJudge)
    text = runner.report(results)
    assert "| Judge was down | 1 |" in text
    assert "| No result (a service failed) | 1 |" in text


def test_breaches_are_noticed(runner: Any) -> None:
    case = golden.Case(id="x", kind="x", question="x", place="DE", worker_type="employee", rules=[])
    hit = {
        "document_title": "T", "jurisdiction_code": "EU", "scope": {"worker_type": "employee"},
        "effective_from": "2026-01-01", "effective_to": None,
    }  # fmt: skip
    assert runner.breaches(case, hit) == []
    for wrong in (
        {"jurisdiction_code": "FR"}, {"scope": {"worker_type": "contractor"}},
        {"effective_from": "2026-12-02"}, {"effective_to": "2026-12-01"},
    ):  # fmt: skip
        assert len(runner.breaches(case, hit | wrong)) == 1, wrong
