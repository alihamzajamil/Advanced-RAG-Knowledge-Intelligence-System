"""Markdown extraction with markdown-it-py (CommonMark plus tables).

Markdown is parsed rather than split with regexes, so headings inside code fences are not
mistaken for structure. Inline markup is reduced to its visible text: ``**bold**`` becomes
``bold`` and ``[label](url)`` becomes ``label``. Raw HTML blocks and YAML front matter are
skipped.
"""

from __future__ import annotations

import re
from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.token import Token

from app.models.document import DocumentFormat
from app.services.ingestion.types import BlockKind, RawBlock, RawDocument, RawPage
from app.services.ingestion.validation import decode_text

_FRONT_MATTER = re.compile(r"\A---[ \t]*\n.*?\n(?:---|\.\.\.)[ \t]*(?:\n|\Z)", re.DOTALL)


def inline_text(token: Token) -> str:
    """Visible text of an ``inline`` token."""
    parts: list[str] = []
    for child in token.children or []:
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type == "softbreak":
            parts.append(" ")
        elif child.type == "hardbreak":
            parts.append("\n")
        elif child.type == "image":
            parts.append(child.content)  # alt text
    return "".join(parts)


def _table_rows(tokens: list[Token], start: int) -> tuple[list[str], int]:
    """Collect table rows from ``table_open`` at ``start``; return rows and the closing index."""
    rows: list[str] = []
    cells: list[str] = []
    index = start
    while index < len(tokens) and tokens[index].type != "table_close":
        token = tokens[index]
        if token.type == "tr_open":
            cells = []
        elif token.type == "inline":
            cells.append(inline_text(token).strip())
        elif token.type == "tr_close" and any(cells):
            rows.append(" | ".join(cells))
        index += 1
    return rows, index


class MarkdownExtractor:
    def __init__(self) -> None:
        self._parser = MarkdownIt("commonmark").enable("table")

    def extract(self, path: Path) -> RawDocument:
        source = decode_text(path.read_bytes()).replace("\r\n", "\n").replace("\r", "\n")
        source = _FRONT_MATTER.sub("", source, count=1)
        tokens = self._parser.parse(source)

        blocks: list[RawBlock] = []
        list_depth = 0
        index = 0
        while index < len(tokens):
            token = tokens[index]
            kind = token.type
            if kind == "heading_open":
                text = inline_text(tokens[index + 1])
                blocks.append(RawBlock(text=text, kind=BlockKind.HEADING, level=int(token.tag[1])))
                index += 2
            elif kind == "paragraph_open":
                text = inline_text(tokens[index + 1])
                block_kind = BlockKind.LIST_ITEM if list_depth else BlockKind.PARAGRAPH
                blocks.append(RawBlock(text=text, kind=block_kind))
                index += 2
            elif kind in ("bullet_list_open", "ordered_list_open"):
                list_depth += 1
            elif kind in ("bullet_list_close", "ordered_list_close"):
                list_depth -= 1
            elif kind in ("fence", "code_block"):
                code = token.content.rstrip("\n")
                blocks.append(
                    RawBlock(text=code, kind=BlockKind.CODE, line_count=code.count("\n") + 1)
                )
            elif kind == "table_open":
                rows, index = _table_rows(tokens, index)
                if rows:
                    blocks.append(
                        RawBlock(text="\n".join(rows), kind=BlockKind.TABLE, line_count=len(rows))
                    )
            index += 1

        title = next((b.text for b in blocks if b.kind is BlockKind.HEADING and b.level == 1), None)
        return RawDocument(
            format=DocumentFormat.MARKDOWN,
            pages=[RawPage(number=None, blocks=[b for b in blocks if b.text.strip()])],
            title=title,
        )
