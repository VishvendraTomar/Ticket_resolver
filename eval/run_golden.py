"""Ask the golden questions and report where rules get lost. docs/failure-modes/evaluation.md

    cd backend && uv run python ../eval/run_golden.py
    cd backend && uv run python ../eval/run_golden.py --report ../eval/reports/m3-golden.md

    ... --set real --without keywords        (large, real policies; needs the internet once)

Builds the knowledge base if needed, asks every question as its person, and follows
each expected rule: written → applies → in force → found → kept by the judge → shown.
Uses the providers from the environment; the fakes only match words, so their score says
nothing about real quality. Real models cost money: without --paid only answers saved by an
earlier run are used, and a question that needs a new one gets no result.

Exit code 1 if a passage came back that doesn't apply to the person, or a request failed.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "seed"), str(ROOT / "eval")]

import demo_m2  # noqa: E402  (also sets the environment and the path to app)
import demo_real  # noqa: E402
import httpx  # noqa: E402
import saved_answers as saving  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import get_engine, get_sessionmaker, set_context  # noqa: E402
from app.evaluation import golden, journey  # noqa: E402
from app.evaluation.golden import Case  # noqa: E402
from app.knowledge.models import Chunk, Document, DocumentVersion, VersionStatus  # noqa: E402
from app.providers.embeddings import get_embedder  # noqa: E402
from app.providers.llm import get_llm  # noqa: E402
from app.providers.reranker import get_reranker  # noqa: E402
from app.retrieval import repo  # noqa: E402
from workers import tasks  # noqa: E402

GOLDEN = ROOT / "eval" / "golden" / "northwind-v0.jsonl"
REAL = ROOT / "eval" / "golden" / "real-v0.jsonl"
SAVED = ROOT / "data" / "eval" / "answers.jsonl"
AT_ONCE = 4
EU = {"DE", "FR", "ES", "IT"}  # the EU countries used in the set
TITLES = {d.key: (d.title, 1) for d in demo_m2.DOCS}
EXPENSES = TITLES.pop("expenses")[0]
TITLES |= {"expenses-v1": (EXPENSES, 1), "expenses-v2": (EXPENSES, 2)}
REAL_SOURCES = [*demo_real.SOURCES, *demo_real.HANDBOOK]
TITLES |= {s.file.rsplit(".", 1)[0]: (s.title, 1) for s in REAL_SOURCES}


def squeeze(text: str) -> str:
    return " ".join(text.split())


@dataclass
class Result:
    case: Case
    problems: list[str] = field(default_factory=list)  # empty = as expected
    lost: list[str] = field(default_factory=list)  # one stage per lost rule
    rank: int | None = None  # of the first expected rule
    breaches: list[str] = field(default_factory=list)  # text that doesn't apply to the person
    failed: bool = False  # no result at all
    unjudged: bool = False  # passages were returned that no judge has seen
    untranslated: bool = False
    tokens: int = 0
    choice: int = 0  # passages left after the filter
    seconds: float = 0.0


def breaches(case: Case, hit: dict[str, Any]) -> list[str]:
    """The hard rules, checked again without the code that enforces them (#4)."""
    country = (case.place or "").split("-")[0]
    places = {case.place, country, "GLOBAL"} | ({"EU"} if country in EU else set())
    out = []
    if hit["jurisdiction_code"] not in places:
        out.append(f"place {hit['jurisdiction_code']}")
    until = hit["effective_to"]
    if date.fromisoformat(hit["effective_from"]) > case.on or (
        until and date.fromisoformat(until) <= case.on
    ):
        out.append("date")
    needs = hit["scope"].get("worker_type", "*")
    if needs not in ("*", case.worker_type):
        out.append(f"worker type {needs}")
    return [f"{hit['document_title']}: {what}" for what in out]


@dataclass
class Passage:
    id: uuid.UUID
    source: tuple[str, int]  # title, version number
    text: str


async def published(workspace_id: uuid.UUID) -> list[Passage]:
    stmt = (
        select(Chunk.id, Document.title, DocumentVersion.version_number, Chunk.text)
        .join(DocumentVersion, DocumentVersion.id == Chunk.version_id)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.version_status == VersionStatus.PUBLISHED)
    )
    async with get_sessionmaker()() as session, session.begin():
        await set_context(session, workspace_id=workspace_id)
        rows = (await session.execute(stmt)).all()
    return [Passage(i, (title, number), squeeze(text)) for i, title, number, text in rows]


async def ask(demo: demo_m2.Demo, case: Case, passages: list[Passage]) -> Result:
    out = Result(case)
    started = time.monotonic()
    body = {"query": case.question, "requester": case.requester}
    url = f"/v1/workspaces/{demo.ws}/retrieve"
    response = await demo.client.post(url, json=body, headers=demo.h)
    out.seconds = time.monotonic() - started
    if response.status_code != 200:
        out.failed, out.problems = True, [f"no result: {response.status_code}"]
        return out
    r = response.json()
    out.unjudged = bool(r["hits"]) and not r["trace"]["reranked"]
    out.untranslated = bool(r["trace"]["untranslated"])
    out.tokens = r["trace"]["reranker_input_tokens"] + r["trace"]["reranker_output_tokens"]
    out.choice = r["trace"]["allowed_chunks"]
    for hit in r["hits"]:
        out.breaches += breaches(case, hit)

    for never in case.never:
        for hit in r["hits"]:
            same = (hit["document_title"], hit["version_number"]) == TITLES[never.doc]
            if same and (never.quote is None or never.quote in squeeze(hit["text"])):
                out.problems.append(f"must not show {never.doc}")
                break
    if case.ask:
        missing = set(case.ask) - set(r["clarify"])
        if missing:
            out.problems.append(f"didn't ask for {', '.join(sorted(missing))}")
        return out
    if r["clarify"]:
        out.problems.append(f"asked for {', '.join(r['clarify'])} without need")
    if not case.rules:
        if r["status"] != "no_evidence":
            titles = dict.fromkeys(h["document_title"] for h in r["hits"])
            out.problems.append(f"should find nothing: {', '.join(titles) or r['status']}")
        return out

    workspace_id, ranks = uuid.UUID(demo.ws), []
    async with get_sessionmaker()() as session, session.begin():
        await set_context(session, workspace_id=workspace_id)
        outcome = await journey.saved_outcome(session, uuid.UUID(r["question_id"]))
        assert outcome is not None
        for rule in case.rules:
            stating = {
                p.id for p in passages if p.source == TITLES[rule.doc] and rule.quote in p.text
            }
            ranks += [i for i, h in enumerate(outcome.hits, 1) if h.chunk_id in stating]
            lost = await journey.lost_at(session, workspace_id, outcome, stating)
            if lost:
                out.lost.append(lost)
                out.problems.append(f"lost at {lost}: {rule.doc}")
    out.rank = min(ranks, default=None)
    return out


def percent(part: float, whole: int) -> str:
    return f"{part:g} of {whole} ({100 * part / whole:.0f}%)" if whole else "none"


def commit() -> str:
    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)  # noqa: S603, S607
        return done.stdout.strip()

    return (git("rev-parse", "--short", "HEAD") or "unknown") + (
        " with uncommitted changes" if git("status", "--porcelain") else ""
    )


def report(results: list[Result], path: Path = GOLDEN, without: Sequence[str] = ()) -> str:
    s = get_settings()
    judge = s.reranker_model if s.reranker_provider != "none" else "none"
    llm = s.llm_small_model if s.llm_provider != "fake" else "fake (doesn't translate)"
    with_rules = [r for r in results if r.case.rules]
    rules = sum(len(r.case.rules or []) for r in with_rules)
    lost = Counter(stage for r in with_rules for stage in r.lost)
    unknown = sum(len(r.case.rules or []) for r in with_rules if r.failed)
    missed_before_judge = sum(lost[s] for s in list(journey.Lost)[:4])
    times = sorted(r.seconds for r in results)
    choice = sorted(r.choice for r in results)
    out = [
        f"# Golden set: {path.stem}",
        "",
        f"- Embeddings `{s.embedding_model_key}`, translation `{llm}`, judge `{judge}`",
        f"- Questions `{path.name}` ({golden.fingerprint(path)}), commit {commit()}",
        *([f"- Switched off: {', '.join(without)}"] if without else []),
        "",
        "| Measure | Result |",
        "|---|---|",
        f"| As expected | {percent(sum(not r.problems for r in results), len(results))} |",
        f"| Expected rules shown (recall@8) | "
        f"{percent(rules - unknown - sum(lost.values()), rules)} |",
        f"| Expected rules found by the search | "
        f"{percent(rules - unknown - missed_before_judge, rules)} |",
        f"| Mean reciprocal rank (1 = always first) | "
        f"{sum(1 / r.rank for r in with_rules if r.rank) / max(len(with_rules), 1):.2f} |",
        # Below 50 the judge reads everything, so the score says nothing about the search (#15).
        f"| Passages to choose from, middle / most | {choice[len(choice) // 2]} / {choice[-1]} |",
        f"| Passages that don't apply to the person | {sum(len(r.breaches) for r in results)} |",
        f"| No result (a service failed) | {sum(r.failed for r in results)} |",
        f"| Judge was down | {sum(r.unjudged for r in results) if judge != 'none' else '(none)'} |",
        f"| Translation was down | "
        f"{sum(r.untranslated for r in results) if s.llm_provider != 'fake' else '(none)'} |",
        f"| Seconds per question, middle / slowest ({AT_ONCE} at once) | "
        f"{times[len(times) // 2]:.1f} / {times[-1]:.1f} |",
        f"| Judge tokens | {sum(r.tokens for r in results)} |",
        "",
        "## Where the rule disappeared",
        "",
        "| Stage | Rules lost |",
        "|---|---|",
        *(f"| {stage} | {lost[stage]} |" for stage in journey.Lost),
        "",
        "## By kind",
        "",
        "| Kind | As expected |",
        "|---|---|",
    ]
    kinds: dict[str, list[Result]] = defaultdict(list)
    for r in results:
        kinds[r.case.kind].append(r)
    out += [f"| {k} | {sum(not r.problems for r in rs)} of {len(rs)} |" for k, rs in kinds.items()]
    out += [
        "",
        "## Not as expected",
        "",
        "| Case | Who | Question | Problem |",
        "|---|---|---|---|",
    ]
    for r in results:
        if r.problems or r.breaches:
            who = f"{r.case.place or 'unknown'}, {r.case.worker_type or 'unknown'}"
            question = r.case.question.replace("|", "/")
            question = question if len(question) <= 90 else question[:87] + "..."
            problems = "; ".join(r.problems + r.breaches)
            out.append(f"| {r.case.id} | {who} | {question} | {problems} |")
    return "\n".join(out) + "\n"


async def nothing(*_: Any) -> list[uuid.UUID]:
    return []


def uses_paid_models() -> bool:
    s = get_settings()
    return "vertex" in (s.embeddings_provider, s.llm_provider) or s.reranker_provider != "none"


def guard_spending(app: Any, saved: saving.SavedAnswers) -> None:
    """Every model this run uses goes through the saved answers (#16)."""
    s = get_settings()
    if s.break_file:  # broken answers must not be saved as real ones
        if not saved.paid:
            raise SystemExit("BREAK_FILE with real models makes new calls: add --paid")
        return
    embedder = saving.SavingEmbedder(get_embedder(), saved)
    llm = get_llm()
    if s.llm_provider == "vertex":  # a stand-in's answers must not be saved as the model's
        llm = saving.SavingLLM(llm, saved, s.llm_small_model)
    app.dependency_overrides[get_embedder] = lambda: embedder
    app.dependency_overrides[get_llm] = lambda: llm
    judge = get_reranker()
    if judge is not None:
        saving_judge = saving.SavingReranker(judge, saved, s.reranker_model)
        app.dependency_overrides[get_reranker] = lambda: saving_judge
    # Building the knowledge base: the jobs run inside this process.
    tasks.get_embedder, tasks.get_llm = lambda: embedder, lambda: llm


async def run(cases: list[Case], real: bool = False, paid: bool = False) -> list[Result]:
    from app.main import create_app

    app = create_app()
    saved = saving.SavedAnswers(SAVED, paid=paid)
    if uses_paid_models():
        guard_spending(app, saved)
    # One workspace per embedding model: vectors of two models can't be compared.
    model = get_settings().embedding_model_key
    workspace = f"Real golden ({model})" if real else f"Northwind golden ({model})"
    if not real and await demo_m2.run(None, workspace) != 0:
        raise SystemExit("The knowledge base couldn't be built")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://eval", timeout=900) as c:
            demo = demo_m2.Demo(c, poll=False, workspace_name=workspace)
            await (demo_real.build(demo, REAL_SOURCES) if real else demo_m2.setup_workspace(demo))
            passages = await published(uuid.UUID(demo.ws))
            turn = asyncio.Semaphore(AT_ONCE)

            async def one(case: Case) -> Result:
                async with turn:
                    return await ask(demo, case, passages)

            return list(await asyncio.gather(*(one(c) for c in cases)))
    finally:
        print(f"\nNew paid calls: {dict(saved.calls) or 'none'}")
        await get_engine().dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--report", type=Path, help="also write the report to this file")
    parser.add_argument("--set", choices=["northwind", "real"], default="northwind")
    parser.add_argument(
        "--without",
        action="append",
        default=[],
        choices=["keywords", "vectors"],
        help="switch off one kind of search, to see what it is worth",
    )
    parser.add_argument("--paid", action="store_true", help="allow new calls to real models")
    args = parser.parse_args()
    for off in args.without:
        setattr(repo, {"keywords": "keyword_ranking", "vectors": "vector_ranking"}[off], nothing)
    real = args.set == "real"
    path = REAL if real else GOLDEN
    logging.disable(logging.WARNING)
    results = asyncio.run(run(golden.load(path), real, args.paid))
    text = report(results, path, args.without)
    print("\n" + text)
    if args.report:
        args.report.write_text(text, encoding="utf-8", newline="\n")
    sys.exit(1 if any(r.breaches or r.failed for r in results) else 0)


if __name__ == "__main__":
    main()
