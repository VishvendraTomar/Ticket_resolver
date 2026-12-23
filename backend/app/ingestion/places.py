"""Places used as labels inside a section: the sign that one section holds rules for several
places. docs/failure-modes/tagging.md #10.

The jurisdiction filter works on a whole chunk's tag. A Global table with a row per country
passes it for everyone, so this has to be found before publishing. Only labels count (a table
cell, a heading, "USA: …", "For team members in the Netherlands, …"); a place that is merely
mentioned in a sentence doesn't say who a rule is for. Nothing is changed here: a person decides.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache

from babel import Locale, UnknownLocaleError

# Everyday names that neither our reference table nor CLDR has.
_ALIASES = {
    "USA": "US", "US": "US", "U.S.": "US", "U.S.A.": "US", "United States of America": "US",
    "UK": "GB", "U.K.": "GB", "Great Britain": "GB", "England": "GB",
    "Turkey": "TR", "Czech Republic": "CZ", "Holland": "NL", "EU": "EU",
    "Bavaria": "DE-BY", "Hesse": "DE-HE", "Lower Saxony": "DE-NI", "Saxony": "DE-SN",
    "North Rhine-Westphalia": "DE-NW", "Rhineland-Palatinate": "DE-RP",
    "Saxony-Anhalt": "DE-ST", "Thuringia": "DE-TH",
}  # fmt: skip
_CODE = re.compile(r"[A-Z]{2}(?:-[A-Z]{2,3})?")
_RULE = re.compile(r"\|[\s:|-]+\|?")  # the |---|---| line of a Markdown table
_LEAD = re.compile(r"(?:- )?(?:(?:Please )?[Nn]ote:? )?")  # list marker, "Note:"
_OPENING = re.compile(r"(?:For|In|If|Within|Employees|Team members|Staff|Für|Bei|Pour|En|Au|Aux)\b")
_PEOPLE = r"(?:team members?|employees?|staff|workers?|contractors?|Mitarbeiter|salariés)\b"
_LABEL_WORDS = 8  # "USA - Federal and Inc employees: …" is a label; a long clause isn't


class Where(StrEnum):
    HEADING = "heading"
    ROW = "row"
    COLUMN = "column"
    TEXT = "text"


@dataclass(frozen=True)
class Unit:
    """The smallest piece an editor can give to a place: a paragraph, list item or table row."""

    text: str
    table_head: str | None = None  # header and rule lines, for a table row


@dataclass(frozen=True)
class Label:
    where: Where
    text: str
    codes: tuple[str, ...]  # more than one when the name is ambiguous ("Georgia")
    unit: int | None = None  # index into split_units(); None for headings and columns


def split_units(section_text: str) -> list[Unit]:
    units: list[Unit] = []
    for block in section_text.split("\n\n"):
        lines = block.split("\n")
        if len(lines) > 2 and lines[0].startswith("|") and _RULE.fullmatch(lines[1].strip()):
            head = "\n".join(lines[:2])
            units += [Unit(line, head) for line in lines[2:] if line.strip()]
        elif block.strip():
            units.append(Unit(block))
    return units


def join_units(units: Sequence[Unit]) -> str:
    """The inverse: neighbouring rows of one table become a table again, with its header."""
    blocks: list[str] = []
    head: str | None = None
    for unit in units:
        if unit.table_head is not None and unit.table_head == head:
            blocks[-1] += "\n" + unit.text
        else:
            blocks.append(f"{unit.table_head}\n{unit.text}" if unit.table_head else unit.text)
        head = unit.table_head
    return "\n\n".join(blocks)


def _cells(row: str) -> list[str]:
    return [c.strip().strip("*") for c in row.strip().strip("|").split("|")]


class PlaceNames:
    """Names of the known jurisdictions in English and the document's language."""

    def __init__(self, names: Mapping[str, str], language: str) -> None:
        self._codes: dict[str, set[str]] = {}
        self._known = {c for c in names if c != "GLOBAL"}
        for code in self._known:
            self._add(names[code], code)
        for alias, code in _ALIASES.items():
            if code in self._known:
                self._add(alias, code)
        for tag in {"en", language.split("-")[0].lower()}:
            for code, name in _territories(tag).items():
                if code in self._known:
                    self._add(name, code)
        ordered = sorted(self._codes, key=len, reverse=True)
        name = "|".join(map(re.escape, ordered))
        self._pattern = re.compile(rf"(?<![\w-])(?:{name})(?![\w-])")
        # "US team members", "Non-US employees", "Australia based staff"
        self._audience = re.compile(rf"(?<!\w)({name})(?:[ -]based)? (?i:{_PEOPLE})")

    def _add(self, name: str, code: str) -> None:
        self._codes.setdefault(name, set()).add(code)

    def find(self, text: str) -> list[tuple[str, tuple[str, ...]]]:
        """Case-sensitive, so "us" and "turkey" in a sentence aren't places."""
        return [
            (m.group(), tuple(sorted(self._codes[m.group()]))) for m in self._pattern.finditer(text)
        ]

    def audiences(self, text: str) -> list[tuple[str, tuple[str, ...]]]:
        return [
            (m.group(1), tuple(sorted(self._codes[m.group(1)])))
            for m in self._audience.finditer(text)
        ]

    def in_cell(self, cell: str) -> list[tuple[str, tuple[str, ...]]]:
        """Places a cell starts with: "Germany", "USA - Federal", "Austria, Germany"."""
        found = self.find(cell)
        return found if found and cell.removeprefix("The ").startswith(found[0][0]) else []

    def is_code(self, cell: str) -> bool:
        return bool(_CODE.fullmatch(cell)) and cell in self._known


@lru_cache
def _territories(language: str) -> dict[str, str]:
    try:
        return dict(Locale(language).territories)
    except (UnknownLocaleError, ValueError):
        return {}


def find_labels(
    names: PlaceNames, title: str | None, section_text: str, applies_to: Sequence[str]
) -> list[Label]:
    """Labels for places other than the ones this section is tagged for.

    `applies_to` is the tag's chain (DE → DE, EU, GLOBAL): "EU" in a German policy is fine,
    "Bavaria" or "France" isn't.
    """
    labels: list[Label] = []

    def add(
        where: Where, found: list[tuple[str, tuple[str, ...]]], unit: int | None = None
    ) -> None:
        for text, codes in found:
            if not set(codes) & set(applies_to):
                label = Label(where, text, codes, unit)
                if label not in labels:
                    labels.append(label)

    add(Where.HEADING, names.find(title or "") + names.audiences(title or ""))
    units = split_units(section_text)
    heads_seen: set[str] = set()
    for i, unit in enumerate(units):
        if unit.table_head is None:
            add(Where.TEXT, names.find(_opening(unit.text)) + names.audiences(unit.text), i)
            continue
        if unit.table_head not in heads_seen:
            heads_seen.add(unit.table_head)
            for cell in _cells(unit.table_head.split("\n")[0]):
                add(Where.COLUMN, names.in_cell(cell))
        rows = [_cells(u.text) for u in units if u.table_head == unit.table_head]
        for column, cell in enumerate(_cells(unit.text)):
            places = names.in_cell(cell)
            # "Austria, Italy" in the Austrian part: one rule, and it is theirs.
            if not any(set(codes) & set(applies_to) for _, codes in places):
                add(Where.ROW, places, i)
            # "IT" alone may be a department; two codes in a column make it a list of places.
            if names.is_code(cell):
                codes = {r[column] for r in rows if column < len(r) and names.is_code(r[column])}
                if len(codes) > 1:
                    add(Where.ROW, [(cell, (cell,))], i)
    return labels


def _opening(text: str) -> str:
    """The parts of a paragraph that can say who it is for."""
    parts: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        sentence = sentence[_LEAD.match(sentence).end() :]  # type: ignore[union-attr]
        before, colon, _ = sentence.partition(":")
        if colon and len(before.split()) <= _LABEL_WORDS:
            parts.append(before)
        elif _OPENING.match(sentence):
            parts.append(re.split(r"[,:]| must | should | will | can | may ", sentence)[0])
    return " ; ".join(parts)
