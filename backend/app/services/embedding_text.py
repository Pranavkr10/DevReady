"""Embedding input text and windowing (plan sections 4.1 and 4.2).

Pure: no model and no I/O. Token counts and cuts come from the embedder's
tokenizer through ``count_tokens`` / ``split_tokens``; the splitting algorithm
itself lives here as ``split_by_tokens`` so that any tokenizer, including the
test fake, uses exactly the same code.

Windows are non-overlapping and hold at most ``CONTENT_TOKENS`` (126) content
tokens, so with ``[CLS]`` and ``[SEP]`` a window is at most ``WINDOW_TOKENS``
(128) tokens. A text keeps at most ``MAX_WINDOWS`` (16) windows.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import NamedTuple, Protocol

import numpy as np

from app.services.embeddings.errors import WindowingError

WINDOW_TOKENS = 128
SPECIAL_TOKENS_PER_WINDOW = 2  # [CLS] and [SEP]
CONTENT_TOKENS = WINDOW_TOKENS - SPECIAL_TOKENS_PER_WINDOW
MAX_WINDOWS = 16
INPUT_TEMPLATE_VERSION = "prep1"

_LINE_BULLET_RE = re.compile(r"^\s*(?:•\s*|[-*]\s+)")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")
_WHITESPACE_RE = re.compile(r"\s+")


class TokenSpans(NamedTuple):
    """A tokenizer's view of a text: one entry per content token, no specials."""

    offsets: list[tuple[int, int]]
    """Character span of each token in the text."""
    word_ids: list[int | None]
    """Word index of each token; consecutive tokens of one word share it."""


Encode = Callable[[str], TokenSpans]


class TokenCounter(Protocol):
    def count_tokens(self, text: str) -> int: ...

    def split_tokens(self, text: str, max_tokens: int) -> list[str]: ...


@dataclass(frozen=True, slots=True)
class WindowedText:
    """A text cut into windows for embedding."""

    windows: tuple[str, ...]
    token_count: int
    """Content tokens of all windows before the cap was applied."""
    windows_truncated: bool
    """True when windows past ``MAX_WINDOWS`` were dropped."""


# --- input text -------------------------------------------------------------------


def job_input_text(
    *, title: str, required_skills: Iterable[str], preferred_skills: Iterable[str], description: str
) -> str:
    """The ``prep1`` job template (plan section 4.1, item 1)."""
    skills = ", ".join(sorted(set(required_skills) | set(preferred_skills)))
    return f"{title}\nSkills: {skills}\n{description}"


def split_sentences(text: str) -> list[str]:
    """Split on sentence ends, newlines and leading bullet markers; collapse whitespace."""
    sentences: list[str] = []
    for line in text.splitlines():
        line = _LINE_BULLET_RE.sub("", line, count=1)
        for part in _SENTENCE_END_RE.split(line):
            cleaned = _WHITESPACE_RE.sub(" ", part).strip()
            if cleaned:
                sentences.append(cleaned)
    return sentences


# --- long-sentence splitting (plan section 4.2) -----------------------------------------


def _is_word_start(word_ids: Sequence[int | None], index: int) -> bool:
    """True when token ``index`` starts a new word (a safe place to cut before it)."""
    if index <= 0 or index >= len(word_ids):
        return True
    current, previous = word_ids[index], word_ids[index - 1]
    return current is None or previous is None or current != previous


def _cut_before(word_ids: Sequence[int | None], start: int, end: int) -> int:
    """The largest word-start cut in (start, end]; ``end`` itself if none exists.

    ``end`` is an exclusive token index. When the tokens ``start..end-1`` all
    belong to one over-long word, there is no word start and the cut stays
    inside the word.
    """
    for cut in range(end, start, -1):
        if _is_word_start(word_ids, cut):
            return cut
    return end


def split_by_tokens(text: str, max_tokens: int, encode: Encode) -> list[str]:
    """Cut ``text`` into pieces of at most ``max_tokens`` tokens each, re-validated.

    1. Encode once (no special tokens, no truncation).
    2. Choose greedy cuts of at most ``max_tokens`` tokens, preferring word starts;
       an over-long single word is cut inside at token offsets.
    3. Each piece is the text between its first and last token's offsets.
    4. Each piece is tokenized again; if it counts more than ``max_tokens``, its cut
       moves back by one word (or by one token inside an over-long word) and it is
       checked again. Every step removes at least one token, so this ends.

    Invariants: pieces are non-empty, in order, non-overlapping, each re-tokenizes
    to at most ``max_tokens`` tokens, and the text between pieces holds no tokens.

    Raises:
        WindowingError: a piece cannot be made valid (should never happen).
        ValueError: ``max_tokens`` < 1.
    """
    if max_tokens < 1:
        raise ValueError("max_tokens must be >= 1")
    spans = encode(text)
    offsets, word_ids = spans.offsets, spans.word_ids
    total = len(offsets)
    pieces: list[str] = []
    start = 0
    while start < total:
        end = min(start + max_tokens, total)
        if end < total:
            end = _cut_before(word_ids, start, end)
        while True:
            piece = text[offsets[start][0] : offsets[end - 1][1]].strip()
            if piece and len(encode(piece).offsets) <= max_tokens:
                break
            if end - start <= 1:
                raise WindowingError(
                    f"cannot cut a valid piece of at most {max_tokens} tokens "
                    f"at token {start} of {total}"
                )
            # Back off by one word, or by one token inside an over-long word.
            end = _cut_before(word_ids, start, end - 1)
        pieces.append(piece)
        start = end
    return pieces


# --- packing ---------------------------------------------------------------------------


def window_text(
    text: str,
    counter: TokenCounter,
    *,
    content_tokens: int = CONTENT_TOKENS,
    max_windows: int = MAX_WINDOWS,
) -> WindowedText:
    """Greedy, non-overlapping sentence packing (plan section 4.1, items 2-4).

    Sentences are appended to the current window while the joined window text
    counts at most ``content_tokens`` tokens; a sentence longer than that is cut
    by ``split_tokens``. Windows past ``max_windows`` are dropped and flagged.
    """
    windows: list[str] = []
    current: list[str] = []

    def flush() -> None:
        if current:
            windows.append(" ".join(current))
            current.clear()

    for sentence in split_sentences(text):
        if counter.count_tokens(sentence) > content_tokens:
            flush()
            windows.extend(counter.split_tokens(sentence, content_tokens))
            continue
        candidate = " ".join([*current, sentence])
        if current and counter.count_tokens(candidate) > content_tokens:
            flush()
        current.append(sentence)
    flush()

    counts = [counter.count_tokens(window) for window in windows]
    if any(count > content_tokens for count in counts):
        raise WindowingError(f"a window exceeds {content_tokens} content tokens")
    return WindowedText(
        windows=tuple(windows[:max_windows]),
        token_count=sum(counts),
        windows_truncated=len(windows) > max_windows,
    )


# --- aggregation ----------------------------------------------------------------------


def aggregate_windows(vectors: np.ndarray) -> np.ndarray:
    """Unweighted mean of the window vectors, then L2-normalized (``agg-mean-l2``)."""
    matrix = np.asarray(vectors, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[0] == 0:
        raise ValueError(f"expected a non-empty (windows, dim) matrix, got shape {matrix.shape}")
    mean = matrix.mean(axis=0)
    norm = np.linalg.norm(mean)
    return (mean / max(norm, 1e-12)).astype(np.float32)
