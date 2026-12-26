"""M3 demo (so far): what Northwind's people would ask, and what the system finds.

    cd backend && uv run python ../seed/demo_m3.py

Builds the Northwind knowledge base (demo_m2) if needed, then asks questions as
different people. "Checks" must hold whatever the models are. "Client questions"
are printed with what a client would expect: with the default fake embeddings
only word overlap counts, so misses there are expected and shown, not hidden.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any

import demo_m2
import httpx

EMP = {"scope": {"worker_type": "employee"}}
CON = {"scope": {"worker_type": "contractor"}}

# (who, requester, question, document a client expects first; None = no policy exists)
QUESTIONS: list[tuple[str, dict[str, Any], str, str | None]] = [
    ("Berlin employee", {"country": "DE", **EMP}, "How many vacation days do I get per year?",
     "Northwind Leave Policy — Germany"),
    ("Paris employee", {"country": "FR", **EMP}, "How many vacation days do I get per year?",
     "Northwind Leave Policy — France"),
    ("London employee", {"country": "GB", **EMP}, "I'm ill, how much SSP will I be paid?",
     "Northwind Sick Pay Policy — United Kingdom"),
    ("Munich employee", {"state": "DE-BY", **EMP}, "Is 24 December a day off at the office?",
     "Northwind Leave Policy — Germany"),
    ("Bangalore employee", {"country": "IN", **EMP}, "When is my salary paid?",
     "Northwind Payroll Policy — India"),
    ("Californian employee", {"state": "US-CA", **EMP}, "My final paycheck is late, what now?",
     "Northwind Payroll Policy — California"),
    ("London employee", {"country": "GB", **EMP}, "How much notice must I give to resign?",
     "Northwind Notice Periods — United Kingdom"),
    ("Berlin employee, in German", {"country": "DE", **EMP}, "Wie viele Urlaubstage habe ich?",
     "Northwind Leave Policy — Germany"),
    ("Madrid employee", {"country": "ES", **EMP}, "What is the daily meal allowance when I travel?",
     "Northwind Global Expenses Policy"),
    ("Paris employee", {"country": "FR", **EMP}, "How much sick pay do I get?", None),
    ("Berlin employee", {"country": "DE", **EMP}, "What is my notice period?", None),
    ("Berlin contractor", {"country": "DE", **CON}, "How many vacation days do I get?", None),
]  # fmt: skip


def places(result: dict[str, Any]) -> set[str]:
    return {h["jurisdiction_code"] for h in result["hits"] + result["overridden"]}


async def checks(demo: demo_m2.Demo, ask: Any) -> None:
    print("\nChecks")
    leave = "How many days of annual leave?"
    de = await ask(leave, country="DE", **EMP)
    demo.check("Germany: only DE, EU and GLOBAL text", places(de) <= {"DE", "EU", "GLOBAL"})
    demo.check(
        "Germany: the Global leave policy is set aside, the EU minimum is kept",
        any(h["document_title"] == "Northwind Global Leave Policy" for h in de["overridden"])
        and any(h["jurisdiction_code"] == "EU" for h in de["hits"]),
    )
    gb = await ask(leave, country="GB", **EMP)
    demo.check("UK: no EU text", places(gb) <= {"GB", "GLOBAL"})
    us = await ask("How much paid sick leave do I accrue?", country="US", **EMP)
    demo.check("US without a state: asks for the state", us["clarify"] == ["state"])
    nobody = await ask(leave)
    demo.check(
        "country unknown: asks, never answers from Global",
        nobody["status"] == "needs_context" and nobody["hits"] == [],
    )
    versions = []
    for day in ("2026-06-30", "2026-07-01"):
        r = await ask("daily meal allowance", country="ES", event_date=day, **EMP)
        versions.append(
            {h["version_number"] for h in r["hits"] if "Expenses" in h["document_title"]}
        )
    demo.check("expenses on 30 June use v1, on 1 July v2", versions == [{1}, {2}])


async def run() -> int:
    # Separate from the M2 demo's own workspace, so either can be re-run alone.
    workspace = "Northwind Global (M3 demo)"
    if await demo_m2.run(None, workspace) != 0:
        return 1
    from app.main import create_app

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://demo", timeout=60) as c:
        demo = demo_m2.Demo(c, poll=False, workspace_name=workspace)
        await demo_m2.setup_workspace(demo)

        async def ask(query: str, **requester: Any) -> Any:
            return await demo.req(
                "POST", "/retrieve", json={"query": query, "requester": requester}
            )

        await checks(demo, ask)
        print("\nClient questions (first result vs what the client expects)")
        right = tokens_in = tokens_out = judged = flagged = 0
        for who, requester, question, expected in QUESTIONS:
            r = await ask(question, **requester)
            top = r["hits"][0] if r["hits"] else None
            judged += r["trace"]["reranked"]
            tokens_in += r["trace"]["reranker_input_tokens"]
            tokens_out += r["trace"]["reranker_output_tokens"]
            got = top["document_title"] if top else None
            right += got == expected
            flagged += r["check_override"]
            print(f"  [{'ok ' if got == expected else 'MISS'}] {who}: {question}")
            print(f"        expected: {expected or 'nothing: no policy covers this'}")
            if top:
                snippet = " ".join(top["text"].split())[:110]
                print(f"        got:      {got} [{top['jurisdiction_code']}] {snippet}")
            else:
                print(f"        got:      {r['status']} {r['clarify']}")
        print(f"\n  {right} of {len(QUESTIONS)} as expected")
        print(f"  told to check an override: {flagged}")
        print(f"  judged: {judged}; reranker tokens: {tokens_in} in, {tokens_out} out")
    from app.core.db import get_engine

    await get_engine().dispose()
    print("\n" + (f"FAILED: {demo.failures} check(s)" if demo.failures else "All checks passed."))
    return 1 if demo.failures else 0


if __name__ == "__main__":
    logging.disable(logging.INFO)
    sys.exit(asyncio.run(run()))
