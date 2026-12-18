"""Follow-up questions: rewrite a question that depends on the conversation into a standalone one.

"And for contractors?" cannot be searched on its own. The local LLM rewrites it using the last
few exchanges ("How many vacation days do contractors get?"); retrieval and the answer then use
the standalone question, so the answer prompt stays small and history-free.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.config import ConversationSettings, RewriteMode
from app.services.generation.grounding import strip_citations
from app.services.llm.client import ChatMessage, LLMClient, TokenDelta

_WORD = re.compile(r"[a-z']+")

# Words that usually point back into the conversation.
_REFERRING = frozenset(
    [
        "it",
        "its",
        "it's",
        "they",
        "them",
        "their",
        "theirs",
        "this",
        "that",
        "these",
        "those",
        "he",
        "she",
        "him",
        "her",
        "his",
        "hers",
        "there",
        "then",
        "same",
        "also",
        "too",
        "else",
        "other",
        "others",
        "another",
        "former",
        "latter",
        "above",
    ]
)
_FOLLOW_UP_OPENERS = (
    "and ",
    "but ",
    "so ",
    "what about",
    "how about",
    "why",
    "what else",
    "tell me more",
    "more ",
    "explain",
    "and?",
)
# A question this short rarely carries its own subject ("Why?", "Since when?", "Per year?").
_MIN_STANDALONE_WORDS = 4

REWRITE_SYSTEM_PROMPT = (
    "You rewrite the user's last question so it can be understood without the conversation. "
    "Replace pronouns and references with what they refer to and add the subject if it is "
    "missing. Keep the user's meaning and wording otherwise; do not answer the question and do "
    "not add facts. If the question is already standalone, repeat it unchanged. Reply with the "
    "rewritten question only."
)


@dataclass(frozen=True)
class Exchange:
    question: str
    answer: str | None  # None: no answer was found


@dataclass(frozen=True)
class Rewrite:
    original: str
    standalone: str
    rewritten: bool  # whether the LLM was asked
    reason: str  # why it was (not) rewritten
    duration_ms: float = 0.0
    prompt_tokens: int | None = None


def looks_dependent(question: str) -> bool:
    """Heuristic: does the question probably rely on earlier turns?"""
    text = question.strip().lower()
    words = _WORD.findall(text)
    if len(words) < _MIN_STANDALONE_WORDS:
        return True
    if text.startswith(_FOLLOW_UP_OPENERS):
        return True
    return any(word in _REFERRING for word in words)


def decide(question: str, history: Sequence[Exchange], mode: RewriteMode) -> str | None:
    """None if the LLM should be asked; otherwise the reason it is not."""
    if not history:
        return "no_history"
    if mode == "never":
        return "disabled"
    if mode == "auto" and not looks_dependent(question):
        return "looks_standalone"
    return None


def build_rewrite_messages(
    question: str, history: Sequence[Exchange], settings: ConversationSettings
) -> list[ChatMessage]:
    lines = []
    for exchange in history[-settings.history_turns :]:
        lines.append(f"User: {exchange.question.strip()}")
        if exchange.answer is None:
            lines.append("Assistant: (no answer found in the documents)")
        else:
            answer = " ".join(strip_citations(exchange.answer).split())
            if len(answer) > settings.history_answer_chars:
                answer = answer[: settings.history_answer_chars].rsplit(" ", 1)[0] + " ..."
            lines.append(f"Assistant: {answer}")
    conversation = "\n".join(lines)
    user = f"Conversation:\n{conversation}\n\nLast question: {question.strip()}"
    return [ChatMessage("system", REWRITE_SYSTEM_PROMPT), ChatMessage("user", user)]


def clean_rewrite(text: str, original: str) -> str:
    """First non-empty line, without quotes or a label; the original if nothing usable."""
    for line in text.strip().splitlines():
        line = line.strip().strip('"“”').strip()
        line = re.sub(r"^(standalone|rewritten)( question)?:\s*", "", line, flags=re.IGNORECASE)
        if line:
            return line[:2000]
    return original


def rewrite_question(
    llm: LLMClient,
    question: str,
    history: Sequence[Exchange],
    settings: ConversationSettings,
    mode: RewriteMode | None = None,
) -> Rewrite:
    skip = decide(question, history, mode or settings.rewrite)
    if skip is not None:
        return Rewrite(question, question, rewritten=False, reason=skip)
    start = time.perf_counter()
    text, prompt_tokens = "", None
    for event in llm.stream_chat(
        build_rewrite_messages(question, history, settings),
        max_tokens=settings.rewrite_max_tokens,
        temperature=0.0,
    ):
        if isinstance(event, TokenDelta):
            text += event.text
        else:
            prompt_tokens = event.prompt_tokens
    return Rewrite(
        original=question,
        standalone=clean_rewrite(text, question),
        rewritten=True,
        reason="follow_up" if (mode or settings.rewrite) == "auto" else "always",
        duration_ms=round((time.perf_counter() - start) * 1000, 2),
        prompt_tokens=prompt_tokens,
    )
