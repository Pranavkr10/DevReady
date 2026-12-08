"""Embedding input text, sentence packing and long-sentence splitting (plan 4.1-4.2).

Uses the fake tokenizer and purpose-built encoders; no model files.
"""

from __future__ import annotations

import random
import re

import numpy as np
import pytest

from app.services.embedding_text import (
    CONTENT_TOKENS,
    MAX_WINDOWS,
    WINDOW_TOKENS,
    TokenSpans,
    aggregate_windows,
    job_input_text,
    split_by_tokens,
    split_sentences,
    window_text,
)
from app.services.embeddings.errors import WindowingError
from tests.fakes.embedder import FakeEmbedder


def _non_ws(text: str) -> str:
    return re.sub(r"\s+", "", text)


def assert_split_invariants(text: str, pieces: list[str], max_tokens: int, count) -> None:
    """The section 4.2 invariants."""
    position = 0
    for piece in pieces:
        assert piece, "empty piece"
        assert piece == piece.strip()
        assert count(piece) <= max_tokens, (count(piece), piece)
        found = text.find(piece, position)
        assert found >= position, "pieces out of order or overlapping"
        position = found + len(piece)
    assert "".join(_non_ws(p) for p in pieces) == _non_ws(text), "content lost"


# --- input text and sentences ------------------------------------------------------------


def test_job_input_text_template() -> None:
    text = job_input_text(
        title="Backend Engineer",
        required_skills=["python", "fastapi", "python"],
        preferred_skills=["docker", "fastapi"],
        description="Build APIs.",
    )
    assert text == "Backend Engineer\nSkills: docker, fastapi, python\nBuild APIs."


def test_window_constants_match_the_plan() -> None:
    assert (WINDOW_TOKENS, CONTENT_TOKENS, MAX_WINDOWS) == (128, 126, 16)


def test_split_sentences_on_ends_newlines_and_bullets() -> None:
    text = (
        "We build APIs. You ship code!  Really?\n"
        "• Python\n"
        "- FastAPI and   PostgreSQL\n"
        "* Docker\n"
        "-5 degrees is cold\n"
        "\n   \n"
        "Ünïcode works; fine."
    )
    assert split_sentences(text) == [
        "We build APIs.",
        "You ship code!",
        "Really?",
        "Python",
        "FastAPI and PostgreSQL",
        "Docker",
        "-5 degrees is cold",
        "Ünïcode works; fine.",
    ]


def test_split_sentences_of_empty_text() -> None:
    assert split_sentences("") == []
    assert split_sentences(" \n\t \r\n") == []


# --- packing ----------------------------------------------------------------------------------


def test_short_text_is_one_window() -> None:
    fake = FakeEmbedder()
    result = window_text("Python developer. Remote.", fake)
    assert result.windows == ("Python developer. Remote.",)
    # 6-character pieces: "Python" 1 + "developer." 2 + "Remote." 2
    assert result.token_count == 5
    assert result.windows_truncated is False


def test_packing_is_greedy_non_overlapping_and_within_the_limit() -> None:
    fake = FakeEmbedder()
    sentences = [f"Sentence {i} has a few short words here." for i in range(60)]
    result = window_text(" ".join(sentences), fake, content_tokens=20)

    assert all(fake.count_tokens(w) <= 20 for w in result.windows)
    # No overlap and nothing lost: the windows are the sentences, in order.
    assert " ".join(result.windows) == " ".join(sentences[: _sentences_in(result.windows)])
    # Greedy: no window could have taken the next sentence.
    for window, following in zip(result.windows, result.windows[1:], strict=False):
        next_sentence = following.split(". ")[0] + "." if ". " in following else following
        assert fake.count_tokens(f"{window} {next_sentence}") > 20


def _sentences_in(windows: tuple[str, ...]) -> int:
    return sum(window.count("Sentence ") for window in windows)


def test_window_cap_drops_and_flags_but_counts_all_tokens() -> None:
    fake = FakeEmbedder()
    sentences = [f"Item {i} alpha beta gamma." for i in range(100)]  # 5 tokens each
    result = window_text("\n".join(sentences), fake, content_tokens=10, max_windows=3)

    assert len(result.windows) == 3
    assert result.windows_truncated is True
    assert result.token_count == 5 * 100  # every window before the cap


def test_exactly_max_windows_is_not_truncated() -> None:
    fake = FakeEmbedder()
    text = "\n".join(f"w{i} x y z q" for i in range(6))  # 5 tokens per sentence
    result = window_text(text, fake, content_tokens=5, max_windows=6)
    assert (len(result.windows), result.windows_truncated) == (6, False)


def test_empty_text_has_no_windows() -> None:
    result = window_text("   ", FakeEmbedder())
    assert (result.windows, result.token_count, result.windows_truncated) == ((), 0, False)


def test_long_sentence_is_cut_and_its_pieces_are_whole_windows() -> None:
    fake = FakeEmbedder()
    long_sentence = " ".join(f"word{i}" for i in range(300))  # 300 one-token words... mostly
    text = f"Intro sentence. {long_sentence}. Outro sentence."
    result = window_text(text, fake, content_tokens=CONTENT_TOKENS)

    assert result.windows[0] == "Intro sentence."
    assert result.windows[-1] == "Outro sentence."
    assert all(fake.count_tokens(w) <= CONTENT_TOKENS for w in result.windows)
    middle = " ".join(result.windows[1:-1])
    assert _non_ws(middle) == _non_ws(long_sentence + ".")


# --- long-sentence splitting (4.2) -------------------------------------------------------------


def test_split_prefers_word_boundaries() -> None:
    fake = FakeEmbedder(piece_chars=100)  # every word is one token
    text = " ".join(f"w{i}" for i in range(25))
    pieces = fake.split_tokens(text, 10)
    assert [len(p.split()) for p in pieces] == [10, 10, 5]
    assert_split_invariants(text, pieces, 10, fake.count_tokens)


def test_split_never_cuts_inside_a_word_that_fits() -> None:
    fake = FakeEmbedder(piece_chars=2)  # "abcdef" = 3 tokens
    text = " ".join(["abcdef"] * 7)  # 21 tokens
    pieces = fake.split_tokens(text, 10)  # 3 words = 9 tokens per piece
    assert all(set(p.split()) == {"abcdef"} for p in pieces)
    assert_split_invariants(text, pieces, 10, fake.count_tokens)


def test_an_over_long_word_is_cut_inside_at_token_offsets() -> None:
    fake = FakeEmbedder(piece_chars=2)
    word = "x" * 50  # 25 tokens, one word
    pieces = fake.split_tokens(word, 10)
    assert pieces == ["x" * 20, "x" * 20, "x" * 10]
    assert_split_invariants(word, pieces, 10, fake.count_tokens)


def test_re_tokenization_triggers_a_bounded_back_off() -> None:
    """Pieces count 2 more tokens when tokenized on their own, as real tokenizers can."""
    text = "abc def ghi jkl mno pqr"  # 18 characters = 18 tokens

    def encode(value: str) -> TokenSpans:
        # One token per character; characters of one word share a word id.
        offsets: list[tuple[int, int]] = []
        word_ids: list[int | None] = []
        for word_id, word in enumerate(re.finditer(r"\S+", value)):
            for i in range(word.start(), word.end()):
                offsets.append((i, i + 1))
                word_ids.append(word_id)
        if value != text and offsets:  # a piece on its own counts 2 more tokens
            offsets += [offsets[-1]] * 2
            word_ids += [word_ids[-1]] * 2
        return TokenSpans(offsets=offsets, word_ids=word_ids)

    pieces = split_by_tokens(text, 10, encode)
    # Without re-validation the first piece would be "abc def ghi" (9 + 2 = 11 > 10).
    assert pieces[0] == "abc def"
    assert_split_invariants(text, pieces, 10, lambda p: len(encode(p).offsets))


def test_unsatisfiable_pieces_raise_instead_of_passing_silently() -> None:
    def encode(text: str) -> TokenSpans:
        spans = [(m.start(), m.end()) for m in re.finditer(r"\S", text)]
        if text != "abcdef":  # pieces always count too many
            spans = spans + spans * 10
        return TokenSpans(offsets=spans, word_ids=[0] * len(spans))

    with pytest.raises(WindowingError):
        split_by_tokens("abcdef", 3, encode)


def test_split_rejects_a_non_positive_limit() -> None:
    with pytest.raises(ValueError):
        FakeEmbedder().split_tokens("a b", 0)


def test_split_of_empty_text() -> None:
    assert FakeEmbedder().split_tokens("  ", 10) == []


@pytest.mark.parametrize("piece_chars", [1, 3, 7])
def test_split_invariants_on_seeded_random_text(piece_chars: int) -> None:
    fake = FakeEmbedder(piece_chars=piece_chars)
    alphabet = "abcdefghijklmnopqrstuvwxyzÄÖÜ漢字😀0123456789+#./-"
    rng = random.Random(5430 + piece_chars)
    for _ in range(300):
        words = [
            "".join(rng.choice(alphabet) for _ in range(rng.choice([1, 2, 5, 12, 40, 150])))
            for _ in range(rng.randint(1, 60))
        ]
        text = rng.choice([" ", "  ", "\t", " \r\n "]).join(words)
        limit = rng.choice([1, 2, 5, 17, CONTENT_TOKENS])
        pieces = fake.split_tokens(text, limit)
        assert_split_invariants(text, pieces, limit, fake.count_tokens)
        assert pieces == fake.split_tokens(text, limit)  # deterministic


# --- aggregation --------------------------------------------------------------------------------


def test_aggregate_is_the_normalized_mean() -> None:
    vectors = np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    result = aggregate_windows(vectors)
    assert result.dtype == np.float32
    np.testing.assert_allclose(result, [2**-0.5, 2**-0.5], rtol=1e-6)
    assert np.linalg.norm(result) == pytest.approx(1.0)


def test_aggregate_of_one_window_is_that_window_normalized() -> None:
    np.testing.assert_allclose(aggregate_windows(np.array([[3.0, 4.0]])), [0.6, 0.8], rtol=1e-6)


def test_aggregate_needs_at_least_one_window() -> None:
    with pytest.raises(ValueError):
        aggregate_windows(np.zeros((0, 4)))
