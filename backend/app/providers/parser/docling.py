"""Docling parser (ADR-0006). Runs in the ingestion worker, never in the API.

Markdown, HTML and DOCX use Docling's non-ML backends. PDF uses the layout model,
table structure and OCR (RapidOCR); models are downloaded once into the worker's
cache. Per-page OCR confidence comes from Docling's confidence report.
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import replace
from functools import cached_property
from importlib.metadata import version

from app.providers.parser.base import (
    MIME_DOCX,
    MIME_HTML,
    MIME_MARKDOWN,
    MIME_PDF,
    Block,
    BlockKind,
    ParsedDocument,
    ParseError,
)

_NO_SPACE_BEFORE = re.compile(r"^[\s.,;:!?)\]%\u2019']")
_NO_SPACE_AFTER = re.compile(r"[\s(\[\u2019'/]$")


def join_inline(parts: list[str]) -> str:
    """Put a sentence split by links or bold text back together (parsing.md #14)."""
    out = ""
    for part in parts:
        glue = (
            "" if not out or _NO_SPACE_BEFORE.search(part) or _NO_SPACE_AFTER.search(out) else " "
        )
        out += glue + part
    return re.sub(r"\s+", " ", out).strip()


def strip_page_chrome(data: bytes) -> tuple[bytes, int]:
    """Drop menus and page furniture from HTML; returns the page and how many
    characters of text were left out (parsing.md #13)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, "html.parser")
    for tag in soup(["script", "style", "template"]):
        tag.decompose()
    before = len(soup.get_text(" ", strip=True))
    mains = soup.select("main, [role=main]")
    if soup.body is not None and len(mains) == 1 and mains[0].get_text(strip=True):
        main = mains[0].extract()
        soup.body.clear()
        soup.body.append(main)
    for tag in soup.select("nav, [role=navigation]"):
        tag.decompose()
    for tag in soup.find_all("footer"):
        tag.name = "div"  # Docling would silently drop it; approval lines live there
    dropped = before - len(soup.get_text(" ", strip=True))
    return str(soup).encode("utf-8"), dropped


def _without_padding(table: str) -> str:
    """Docling lines columns up with spaces and dashes: half the size of a wide table."""
    lines = [" ".join(line.split()) for line in table.splitlines()]
    if len(lines) > 1:
        lines[1] = re.sub(r"-+", "---", lines[1])
    return "\n".join(lines)


class DoclingParser:
    def __init__(self, *, max_pages: int, timeout_seconds: int) -> None:
        self.max_pages = max_pages
        self.timeout_seconds = timeout_seconds
        self.name = f"docling {version('docling')}"

    @cached_property
    def _converter(self):  # type: ignore[no-untyped-def]  # docling is untyped
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pdf = PdfPipelineOptions(
            do_ocr=True,
            ocr_options=RapidOcrOptions(),
            do_table_structure=True,
            document_timeout=float(self.timeout_seconds),
        )
        return DocumentConverter(
            allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.HTML, InputFormat.MD],
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf)},
        )

    def parse(self, data: bytes, mime_type: str, file_name: str) -> ParsedDocument:
        from docling.datamodel.base_models import ConversionStatus
        from docling_core.types.doc.items.group import InlineGroup
        from docling_core.types.doc.items.table.table import TableItem
        from docling_core.types.doc.items.text import (
            ListItem,
            SectionHeaderItem,
            TextItem,
            TitleItem,
        )
        from docling_core.types.io import DocumentStream

        suffix = {MIME_PDF: ".pdf", MIME_DOCX: ".docx", MIME_HTML: ".html", MIME_MARKDOWN: ".md"}
        if mime_type not in suffix:
            raise ParseError(f"unsupported file type: {mime_type}")
        warnings: list[str] = []
        if mime_type == MIME_HTML:
            data, dropped = strip_page_chrome(data)
            if dropped:
                warnings.append(f"left out {dropped} characters of page navigation")
        stream = DocumentStream(name=f"upload{suffix[mime_type]}", stream=io.BytesIO(data))
        try:
            result = self._converter.convert(
                stream, raises_on_error=False, max_num_pages=self.max_pages
            )
        except Exception as exc:  # docling raises many types; editors get the message
            raise ParseError(f"parser error: {exc}") from exc
        if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
            reasons = "; ".join(str(e.error_message) for e in result.errors) or str(result.status)
            raise ParseError(f"could not parse document: {reasons}")

        doc = result.document
        blocks: list[Block] = []
        inline_ref: str | None = None  # the inline group the last block came from
        inline_parts: list[str] = []
        for item, _depth in doc.iterate_items():
            page = item.prov[0].page_no if getattr(item, "prov", None) else None
            group = item.parent.resolve(doc) if item.parent else None
            if isinstance(group, InlineGroup) and isinstance(item, TextItem):
                if group.self_ref != inline_ref:
                    inline_ref, inline_parts = group.self_ref, []
                    owner = group.parent.resolve(doc) if group.parent else None
                    kind = (
                        BlockKind.LIST_ITEM
                        if isinstance(owner, ListItem)
                        else (BlockKind.PARAGRAPH)
                    )
                    blocks.append(Block(kind, "", page=page))
                inline_parts.append(item.text)
                blocks[-1] = replace(blocks[-1], text=join_inline(inline_parts))
                continue
            inline_ref = None
            if isinstance(item, ListItem) and not item.text.strip():
                continue  # its text is in the inline group that follows
            if isinstance(item, TitleItem):
                blocks.append(Block(BlockKind.HEADING, item.text.strip(), level=0, page=page))
            elif isinstance(item, SectionHeaderItem):
                level = item.level
                blocks.append(Block(BlockKind.HEADING, item.text.strip(), level=level, page=page))
            elif isinstance(item, TableItem):
                blocks.append(
                    Block(
                        BlockKind.TABLE, _without_padding(item.export_to_markdown(doc)), page=page
                    )
                )
            elif isinstance(item, ListItem):
                blocks.append(Block(BlockKind.LIST_ITEM, item.text.strip(), page=page))
            elif isinstance(item, TextItem) and item.text.strip():
                blocks.append(Block(BlockKind.PARAGRAPH, item.text.strip(), page=page))

        blocks = [b for b in blocks if b.text]
        ocr: dict[int, float] = {}
        for page_no, scores in (result.confidence.pages or {}).items():
            score = scores.ocr_score
            if score is not None and not math.isnan(score):
                ocr[int(page_no)] = float(score)
        warnings += [str(e.error_message) for e in result.errors]
        if result.status == ConversionStatus.PARTIAL_SUCCESS:
            warnings.append("partial parse: some pages failed (see errors)")
        return ParsedDocument(
            blocks=blocks,
            parser=self.name,
            page_count=len(result.pages) if result.pages else None,
            ocr_confidence=ocr,
            warnings=warnings,
        )
