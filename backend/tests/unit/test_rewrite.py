"""Follow-up detection, rewrite prompt and output cleaning, conversation history."""

from __future__ import annotations

import pytest

from app.core.config import ConversationSettings
from app.models.conversation import Message
from app.services.conversations.rewrite import (
    REWRITE_SYSTEM_PROMPT,
    Exchange,
    build_rewrite_messages,
    clean_rewrite,
    decide,
    looks_dependent,
    rewrite_question,
)
from app.services.conversations.service import _title, history_of
from tests.fakes import ExtractiveLLM

HISTORY = [Exchange("How many vacation days do employees get?", "Twenty five days [Source 1].")]


@pytest.mark.parametrize(
    "question",
    [
        "And contractors?",
        "Why?",
        "What about the travel policy for managers?",
        "Does it carry over to next year?",
        "How were those numbers calculated in the report?",
        "Tell me more about the hotel reimbursement rules",
    ],
)
def test_follow_ups_are_detected(question: str) -> None:
    assert looks_dependent(question)


@pytest.mark.parametrize(
    "question",
    [
        "How many vacation days do employees get?",
        "What is the hotel limit per night in Berlin?",
        "Which region brought in the most revenue in 2025?",
    ],
)
def test_standalone_questions_are_left_alone(question: str) -> None:
    assert not looks_dependent(question)


def test_decide_respects_history_and_mode() -> None:
    assert decide("And contractors?", [], "always") == "no_history"
    assert decide("And contractors?", HISTORY, "never") == "disabled"
    assert decide("What is the hotel limit per night?", HISTORY, "auto") == "looks_standalone"
    assert decide("What is the hotel limit per night?", HISTORY, "always") is None
    assert decide("And contractors?", HISTORY, "auto") is None


def test_rewrite_prompt_shows_recent_turns_without_citations() -> None:
    settings = ConversationSettings(history_turns=2, history_answer_chars=60)
    history = [
        Exchange("Oldest question?", "Old answer."),
        Exchange("How many vacation days?", "Employees receive twenty five days [Source 1]. " * 5),
        Exchange("Who is the CEO?", None),
    ]
    system, user = build_rewrite_messages("  And contractors? ", history, settings)
    assert system.content == REWRITE_SYSTEM_PROMPT
    assert "Oldest" not in user.content  # only the last two exchanges
    assert "[Source" not in user.content
    lines = user.content.splitlines()
    assert lines[0] == "Conversation:"
    assert lines[2].startswith("Assistant: Employees receive twenty five days.")
    assert lines[2].endswith(" ...") and len(lines[2]) <= len("Assistant: ") + 60 + 4
    assert lines[4] == "Assistant: (no answer found in the documents)"
    assert user.content.endswith("\n\nLast question: And contractors?")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "How many vacation days do contractors get?",
            "How many vacation days do contractors get?",
        ),
        ('"How many days?"\n', "How many days?"),
        ("Standalone question: How many days?", "How many days?"),
        ("\n\nRewritten: X?\nextra commentary", "X?"),
        ("   ", "original?"),
    ],
)
def test_rewrite_output_is_cleaned(raw: str, expected: str) -> None:
    assert clean_rewrite(raw, "original?") == expected


def test_rewrite_calls_the_llm_only_when_needed() -> None:
    llm = ExtractiveLLM()
    settings = ConversationSettings()
    skipped = rewrite_question(llm, "What is the hotel limit per night?", HISTORY, settings)
    assert not skipped.rewritten and skipped.reason == "looks_standalone"
    assert skipped.standalone == "What is the hotel limit per night?" and llm.calls == []

    done = rewrite_question(llm, "And contractors?", HISTORY, settings)
    assert done.rewritten and done.reason == "follow_up"
    assert done.standalone == ("And contractors regarding How many vacation days do employees get?")
    assert llm.calls[0][0].content == REWRITE_SYSTEM_PROMPT
    forced = rewrite_question(llm, "What is the limit?", HISTORY, settings, mode="always")
    assert forced.rewritten and forced.reason == "always"


def test_history_keeps_completed_exchanges_only() -> None:
    def msg(
        role: str, content: str, status: str | None = None, standalone: str | None = None
    ) -> Message:
        return Message(role=role, content=content, status=status, standalone_question=standalone)

    history = history_of(
        [
            msg("user", "Q1"),
            msg("assistant", "A1", "answered"),
            msg("user", "And Q2?", standalone="Q2 standalone"),
            msg("assistant", "refusal text", "refused"),
            msg("user", "Q3"),
            msg("assistant", "", "failed"),
            msg("user", "Q4"),
            msg("assistant", "", "pending"),
        ]
    )
    assert history == [Exchange("Q1", "A1"), Exchange("Q2 standalone", None)]


def test_titles_are_shortened_at_a_word_boundary() -> None:
    assert _title("  How   many days?  ") == "How many days?"
    long = _title("word " * 40)
    assert long.endswith("…") and len(long) <= 81 and "  " not in long
