"""Try the pipeline on real public policies, not our own tidy demo files.

    cd backend && uv run python ../seed/demo_real.py            (add --no-pdf to skip PDFs)

Downloads the documents once into data/real_policies/ (git-ignored; not
redistributed), ingests them into their own workspace and asks questions. The
PDFs need Docling's models, which Docling downloads on first use (~700 MB).

Needs the internet, so it isn't part of the tests. Pages change: treat the
output as something to read, not as a pass mark. Not legal advice.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import demo_m2
import httpx

FILES = Path(__file__).resolve().parents[1] / "data" / "real_policies"
WORKSPACE = "Real public policies"


@dataclass(frozen=True)
class Source:
    file: str
    title: str
    jurisdiction: str
    topic: str
    language: str
    url: str


SOURCES = [
    # GOV.UK: Open Government Licence v3.0
    Source("gb-holiday.html", "GOV.UK Holiday entitlement", "GB", "leave", "en",
           "https://www.gov.uk/holiday-entitlement-rights/print"),
    Source("gb-ssp.html", "GOV.UK Statutory Sick Pay", "GB", "sick_pay", "en",
           "https://www.gov.uk/statutory-sick-pay/print"),
    Source("us-ca-sick.html", "California DIR Paid Sick Leave FAQ", "US-CA", "sick_pay", "en",
           "https://www.dir.ca.gov/dlse/paid_sick_leave.htm"),
    Source("fr-conges.html", "Service-Public Congés payés", "FR", "leave", "fr",
           "https://www.service-public.gouv.fr/particuliers/vosdroits/F2258"),
    # German statutes are official works, free of copyright (UrhG § 5)
    Source("de-burlg-de.pdf", "Bundesurlaubsgesetz", "DE", "leave", "de",
           "https://www.gesetze-im-internet.de/burlg/BUrlG.pdf"),
    Source("de-entgfg-de.pdf", "Entgeltfortzahlungsgesetz", "DE", "sick_pay", "de",
           "https://www.gesetze-im-internet.de/entgfg/EntgFG.pdf"),
    # GitLab handbook: CC BY-SA 4.0. A real company's worldwide policy.
    Source("gitlab-timeoff.html", "GitLab Time Off Types", "GLOBAL", "leave", "en",
           "https://handbook.gitlab.com/handbook/people-group/time-off-and-absence/time-off-types/"),
]  # fmt: skip

HANDBOOK_URL = "https://handbook.gitlab.com/handbook/"
# More of the same handbook, so that one person has hundreds of passages to choose from. Only
# eval/run_golden.py --set real uses them. Tagged GLOBAL as a whole, which a real editor wouldn't
# do: some sections are about one country.
HANDBOOK = [
    Source(f"gitlab-{name}.html", f"GitLab {title}", "GLOBAL", topic, "en", HANDBOOK_URL + path)
    for name, title, topic, path in [
        ("expenses", "Expenses", "expenses", "finance/expenses/"),
        ("contracts", "Contracts and Probation", "notice_period",
         "people-group/contracts-probation-periods/"),
        ("employment", "Employment Solutions", "notice_period",
         "people-group/employment-solutions/"),
        ("offboarding", "Offboarding", "notice_period", "people-group/offboarding/"),
        ("relocation", "Relocation", "payroll", "people-group/relocation/"),
        ("absence", "Time Off and Absence", "leave", "people-group/time-off-and-absence/"),
        ("benefits", "Benefits", "payroll", "total-rewards/benefits/general-and-entity-benefits/"),
        ("compensation", "Compensation", "payroll", "total-rewards/compensation/"),
    ]
]  # fmt: skip

QUESTIONS: list[tuple[dict[str, str], str]] = [
    ({"country": "GB"}, "How much is Statutory Sick Pay per week?"),
    ({"country": "GB"}, "Can I carry over my leave if I was off sick?"),
    ({"state": "US-CA"}, "How many hours of paid sick leave do I accrue?"),
    ({"country": "US"}, "How many hours of paid sick leave do I accrue?"),
    ({"country": "FR"}, "Combien de jours de congés payés par mois de travail ?"),
    ({"country": "FR"}, "How many days of paid leave do I earn per month?"),
    ({"country": "DE"}, "Wie viele Werktage Urlaub habe ich mindestens?"),
    ({"country": "DE"}, "How long does my employer keep paying me when I am sick?"),
    ({"country": "IN"}, "How do I request paid time off?"),
]


async def download(sources: list[Source]) -> list[Source]:
    FILES.mkdir(parents=True, exist_ok=True)
    ok = []
    async with httpx.AsyncClient(follow_redirects=True, timeout=45) as c:
        for s in sources:
            path = FILES / s.file
            if not path.exists():
                try:
                    r = await c.get(s.url, headers={"User-Agent": "Mozilla/5.0 (policy-test)"})
                    r.raise_for_status()
                except httpx.HTTPError as exc:
                    print(f"  ! {s.title}: download failed ({type(exc).__name__}), skipped")
                    continue
                path.write_bytes(r.content)
            ok.append(s)
    return ok


async def ingest(demo: demo_m2.Demo, s: Source, topics: dict[str, str]) -> None:
    documents = await demo.req("GET", "/documents")
    found = next((d for d in documents if d["title"] == s.title), None)
    if found and found["latest_version"]["status"] == "published":
        print(f"  = {s.title}: already published")
        return
    if found:
        version_id = found["latest_version"]["id"]
    else:
        mime = "application/pdf" if s.file.endswith(".pdf") else "text/html"
        body = await demo.req(
            "POST",
            "/documents",
            expect=(201,),
            data={"title": s.title, "language": s.language, "source": s.url},
            files={"file": (s.file, (FILES / s.file).read_bytes(), mime)},
        )
        version_id = body["versions"][0]["id"]
    report = (await demo.wait(version_id, {"awaiting_review", "ready"}))["parse_report"]
    tags = {
        "jurisdiction_code": s.jurisdiction,
        "topic_id": topics[s.topic],
        "effective_from": "2026-01-01",
    }
    await demo.req("PUT", f"/versions/{version_id}/tags", json=tags)
    await demo.wait(version_id, {"ready"})
    sections = await demo.req("GET", f"/versions/{version_id}/sections")
    mixed = [x for x in sections if x["other_places"]]
    for x in mixed:
        names = ", ".join(dict.fromkeys(p["text"] for p in x["other_places"]))
        print(f"  ! {s.title} › {x['title']}: also names {names[:80]}")
    # The demo ticks them off. A real editor would tag or split them (tagging.md #10).
    checked = {"acknowledge_conflicts": True, "acknowledge_places": [x["id"] for x in mixed]}
    await demo.req("POST", f"/versions/{version_id}/publish", json=checked)
    print(
        f"  + {s.title} [{s.jurisdiction}]: {report['sections']} sections, "
        f"{report['chunks']} chunks; {'; '.join(report['warnings'])[:150] or 'no warnings'}"
    )


async def build(demo: demo_m2.Demo, sources: list[Source]) -> None:
    await demo.client.get("/v1/me", headers=demo.h)
    await demo_m2.setup_workspace(demo)
    topics = {t["key"]: t["id"] for t in await demo.req("GET", "/topics")}
    for s in await download(sources):
        await ingest(demo, s, topics)


async def run(pdf: bool) -> int:
    from app.main import create_app
    from app.providers.embeddings import get_embedder

    sources = [s for s in SOURCES if pdf or not s.file.endswith(".pdf")]
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://demo", timeout=900) as c:
        demo = demo_m2.Demo(c, poll=False, workspace_name=WORKSPACE)
        await build(demo, sources)
        print(f"\nQuestions (embeddings: {get_embedder().model_key})")
        for requester, question in QUESTIONS:
            body = {"query": question, "requester": requester}
            r = await demo.req("POST", "/retrieve", json=body)
            where = next(iter(requester.values()))
            print(f"\n  {where}: {question}   -> {r['status']} ask for: {r['clarify'] or '-'}")
            print(f"     judged: {r['trace']['reranked']}")
            for h in r["hits"][:2]:
                heading = " › ".join(h["heading_path"])[-60:]
                snippet = " ".join(h["text"].split())[:130]
                print(
                    f"     [{h['jurisdiction_code']}] {h['document_title']} › {heading}: {snippet}"
                )
            chain = set(r["context"]["chain"])
            demo.check(
                f"only {', '.join(r['context']['chain'])}",
                all(h["jurisdiction_code"] in chain for h in r["hits"]),
            )
    from app.core.db import get_engine

    await get_engine().dispose()
    return 1 if demo.failures else 0


if __name__ == "__main__":
    logging.disable(logging.INFO)
    parser = argparse.ArgumentParser(description="Ingest real public policies and ask questions")
    parser.add_argument("--no-pdf", action="store_true", help="skip PDFs (no model download)")
    sys.exit(asyncio.run(run(pdf=not parser.parse_args().no_pdf)))
