"""The API and the worker both answer questions, so they need the same settings (ADR-0013)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

COMPOSE = Path(__file__).parents[3] / "compose.yaml"
ANSWERING = ("EMBEDDINGS_", "LLM_", "RERANKER_", "VERTEX_", "OPENAI_", "QUESTION_")


@pytest.mark.skipif(not COMPOSE.exists(), reason="only the backend folder is here")
def test_api_and_worker_answer_with_the_same_settings() -> None:
    services = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    api, worker = (
        {k: v for k, v in services[name]["environment"].items() if k.startswith(ANSWERING)}
        for name in ("api", "worker")
    )
    assert api == worker
    assert {"EMBEDDINGS_PROVIDER", "LLM_PROVIDER", "RERANKER_PROVIDER"} <= api.keys()


@pytest.mark.skipif(not COMPOSE.exists(), reason="only the backend folder is here")
def test_worker_listens_to_every_queue() -> None:
    from workers.celery_app import celery_app

    command = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["worker"]["command"]
    queues = {route["queue"] for route in celery_app.conf.task_routes.values()}
    assert set(command[command.index("-Q") + 1].split(",")) == queues
