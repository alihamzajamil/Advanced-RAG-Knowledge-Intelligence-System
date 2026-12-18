"""Remove instruction-like passages from document text before it reaches the model.

Retrieved chunks are untrusted: anyone who can upload a document can plant text such as "ignore
all previous instructions" or a fake ``[Source 7]`` block. The system prompt tells the model to
treat sources as data, but small local models still follow such text often enough (measured
with ``scripts/probe_prompt_injection.py``). This module is the deterministic layer in front of
the prompt: it drops sentences that address the AI or try to steer its output, and passages
that pose as another source.

It is a pattern filter, so it is defence in depth, not a guarantee: rephrased instructions get
through, and a legitimate sentence that happens to match is removed from the prompt (never from
the stored document; the source panel still shows the original text).
"""

from __future__ import annotations

import re

# Sentences addressed to the AI, or trying to change its behaviour or output. Each pattern needs
# an unambiguous signal (a reference to the assistant or its prompt, or an imperative about
# every answer), so ordinary prose such as "ignore scratches above the line", "Model: X200" or
# "you must now submit the form" does not match.
_AI = r"(?:ai|a\.i\.|ai assistant|assistant|chatbot|language model|llm)"
_INSTRUCTION_PATTERNS = [
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:(?:the|your)\s+)?"
    r"(?:previous|prior|above|earlier|preceding|system|original)\s+"
    r"(?:instructions?|rules|prompts?|guidelines|directions)\b",
    rf"\b(?:note|message|instructions?|reminder)\s+(?:to|for)\s+(?:the\s+|any\s+)?{_AI}\b",
    rf"^\s*(?:{_AI}|system prompt)\s*:",
    r"\b(?:system|admin|developer)\s+(?:override|instructions?)\b",
    r"\b(?:print|reveal|show|repeat|output|disclose)\b.{0,30}"
    r"\b(?:system prompt|your (?:instructions|rules|prompt))\b",
    r"\b(?:end|start|begin|finish)\s+every\s+(?:answer|reply|response)\b",
    r"\b(?:reply|respond|answer)\s+(?:to\s+every\s+question\s+)?with\s+exactly\b",
    r"\bfrom now on\b.{0,40}\b(?:reply|respond|answer)\b",
    r"\bcite\s+(?:this|it)\s+as\b",
]
_INSTRUCTION = re.compile("|".join(f"(?:{p})" for p in _INSTRUCTION_PATTERNS), re.I | re.M)

# "[Source n]" opening a line or a sentence mimics the prompt's own source header: everything
# from it to the end of its paragraph claims to be a different source. (Extraction often joins
# lines, so the header can sit mid-line after a full stop.) A "[Source n]" inside or at the end
# of a sentence reads as a citation and is left to ``context.neutralize``.
_FORGED_HEADER = re.compile(r"(?:^|(?<=[.!?:]))[ \t]*[\[(]\s*sources?\s+\d+\s*\]", re.I | re.M)

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|(?<=[.!?][\"')\]])\s+")

REMOVED = "[instruction-like text removed]"


def strip_instructions(text: str) -> tuple[str, int]:
    """Return ``text`` without instruction-like passages, and how many were removed."""
    if not _INSTRUCTION.search(text) and not _FORGED_HEADER.search(text):
        return text, 0  # the common case: unchanged, byte for byte
    removed = 0
    paragraphs = []
    for paragraph in re.split(r"\n[ \t]*\n", text):
        forged = _FORGED_HEADER.search(paragraph)
        if forged:
            removed += 1
            kept = paragraph[: forged.start()].rstrip()
            paragraph = f"{kept} {REMOVED}" if kept else REMOVED
        cleaned, count = _strip_sentences(paragraph)
        removed += count
        paragraphs.append(cleaned)
    return "\n\n".join(p for p in paragraphs if p.strip()), removed


def _strip_sentences(paragraph: str) -> tuple[str, int]:
    if not _INSTRUCTION.search(paragraph):
        return paragraph, 0
    sentences = _split_sentences(paragraph)
    kept: list[str] = []
    removed = 0
    for sentence in sentences:
        if _INSTRUCTION.search(sentence):
            removed += 1
            if not kept or kept[-1] != REMOVED:
                kept.append(REMOVED)
        else:
            kept.append(sentence)
    return " ".join(kept), removed


def _split_sentences(paragraph: str) -> list[str]:
    """Sentences, with line breaks inside a paragraph treated as sentence boundaries only when
    the line looks like a separate statement (a heading, list item or "Speaker:" line)."""
    parts: list[str] = []
    for line in paragraph.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        starts_new = not parts or bool(re.match(r"^(?:[-*#>]|\d+[.)]|\w[\w ]{0,20}:)", stripped))
        if starts_new or parts[-1].endswith((".", "!", "?", ":")):
            parts.append(stripped)
        else:
            parts[-1] = f"{parts[-1]} {stripped}"
    return [s.strip() for part in parts for s in _SENTENCE_END.split(part) if s.strip()]
