"""docs/failure-modes/evaluation.md #1-#7: the golden set itself is sound."""

from __future__ import annotations

import html
import re
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.evaluation.golden import ASKED_ON, Case, fingerprint, load

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "eval" / "golden" / "northwind-v0.jsonl"
CORPUS = ROOT / "seed" / "northwind"
FILES = {
    "global-leave": "global-leave.md",
    "eu-leave": "eu-leave-minimum.html",
    "de-leave": "de-leave.md",
    "fr-leave": "fr-leave.md",
    "es-leave": "es-leave.md",
    "gb-leave": "gb-leave.md",
    "de-sick": "de-sick-pay.md",
    "gb-sick": "gb-sick-pay.md",
    "gb-notice": "gb-notice.md",
    "in-payroll": "in-payroll.md",
    "ca-sick": "us-ca-sick-pay.md",
    "ca-payroll": "us-ca-payroll.md",
    "ny-sick": "us-ny-sick-pay.md",
    "expenses-v1": "global-expenses-v1.md",
    "expenses-v2": "global-expenses-v2.md",
}
CASES = load(GOLDEN)


def words(doc: str) -> str:
    text = (CORPUS / FILES[doc]).read_text(encoding="utf-8")
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def test_every_rule_is_in_its_document() -> None:
    quoted = [(c.id, r.doc, r.quote) for c in CASES for r in c.rules or []]
    quoted += [(c.id, n.doc, n.quote) for c in CASES for n in c.never if n.quote]
    # Exactly once: a quote that appears twice doesn't point at one rule.
    wrong = [q for q in quoted if words(q[1]).count(q[2]) != 1]
    assert wrong == []
    assert all(n.doc in FILES for c in CASES for n in c.never)


def test_covers_the_hard_kinds() -> None:
    assert len({c.id for c in CASES}) == len(CASES) >= 60
    assert len({(c.question, c.place, c.worker_type, c.on) for c in CASES}) == len(CASES)
    kinds = Counter(c.kind for c in CASES)
    assert {
        "wrong_country", "past_date", "no_policy", "missing_fact", "two_questions",
        "other_language", "local_exception", "contractor", "moved", "trick",
    } <= kinds.keys()  # fmt: skip
    assert sum(c.rules == [] for c in CASES) >= 10  # finding nothing is the right result
    assert sum(bool(c.ask) for c in CASES) >= 5


def test_every_case_has_a_date() -> None:
    assert all(c.requester["event_date"] for c in CASES)
    assert Case(id="x", kind="x", question="x", rules=[]).on == ASKED_ON


def test_a_case_needs_exactly_one_expectation() -> None:
    for wrong in ({}, {"rules": [], "ask": ["country"]}):
        with pytest.raises(ValidationError, match="either rules or ask"):
            Case(id="x", kind="x", question="x", **wrong)  # type: ignore[arg-type]


def test_the_large_set_is_well_formed() -> None:
    """Its policies aren't in the repository; the runner reports quotes it can't find."""
    cases = load(GOLDEN.with_name("real-v0.jsonl"))
    assert len({c.id for c in cases}) == len(cases) >= 50
    assert sum(c.kind == "other_language" for c in cases) >= 10
    assert sum(c.rules == [] for c in cases) >= 5


def test_fingerprint_is_the_same_on_windows(tmp_path: Path) -> None:
    unix, windows = tmp_path / "a", tmp_path / "b"
    unix.write_bytes(b"one\ntwo\n")
    windows.write_bytes(b"one\r\ntwo\r\n")
    assert fingerprint(unix) == fingerprint(windows)
