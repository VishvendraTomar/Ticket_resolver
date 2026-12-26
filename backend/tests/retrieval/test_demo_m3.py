"""seed/demo_m3.py must keep working: questions asked as different people."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.providers.parser.docling import DoclingParser

DEMO = Path(__file__).resolve().parents[3] / "seed" / "demo_m3.py"

pytestmark = pytest.mark.db


async def test_demo_m3_answers_for_the_right_person(
    app_engine: AsyncEngine, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Markdown and HTML go through Docling's non-ML backends: fast, offline.
    docling = DoclingParser(max_pages=300, timeout_seconds=120)
    monkeypatch.setattr("workers.tasks.get_parser", lambda: docling)
    monkeypatch.syspath_prepend(str(DEMO.parent))  # it imports demo_m2
    spec = importlib.util.spec_from_file_location("demo_m3", DEMO)
    assert spec is not None
    assert spec.loader is not None
    demo = importlib.util.module_from_spec(spec)
    sys.modules["demo_m3"] = demo
    spec.loader.exec_module(demo)

    assert await demo.run() == 0, capsys.readouterr().out
    out = capsys.readouterr().out
    assert "[FAIL]" not in out
    assert out.count("[PASS]") == 9 + 6
