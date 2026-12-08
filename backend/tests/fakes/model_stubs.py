"""Stand-ins for the tokenizer, the ONNX session and a model directory (plan 2.2 tests).

The stub tokenizer behaves like the real BERT tokenizer on everything the
loader checks (special tokens, masks, padding, lower-casing, truncation), and
each behaviour can be broken on purpose. The stub session returns
deterministic token embeddings.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

SPECIAL_IDS = {"[PAD]": 0, "[UNK]": 100, "[CLS]": 101, "[SEP]": 102}
SPECIAL_NAMES = {
    "cls_token": "[CLS]",
    "sep_token": "[SEP]",
    "pad_token": "[PAD]",
    "unk_token": "[UNK]",
}
STUB_DIM = 8


@dataclass
class StubEncoding:
    ids: list[int]
    attention_mask: list[int]
    type_ids: list[int]
    special_tokens_mask: list[int]
    offsets: list[tuple[int, int]]
    word_ids: list[int | None] = field(default_factory=list)


class StubTokenizer:
    """Word-level tokenizer with BERT-style special tokens.

    Starts like ``tokenizer.json``: truncation and padding at 128 built in.
    ``ignore_no_truncation`` leaves that truncation in place (a loader bug).
    """

    def __init__(
        self,
        *,
        id_overrides: dict[str, int | None] | None = None,
        ignore_no_truncation: bool = False,
        lowercase: bool = True,
    ) -> None:
        self._ids = {**SPECIAL_IDS, **(id_overrides or {})}
        self._ignore_no_truncation = ignore_no_truncation
        self._lowercase = lowercase
        self.truncation: int | None = 128
        self.pad_to: int | None = 128
        self.pad_id = 0
        self.calls: list[str] = []

    def token_to_id(self, token: str) -> int | None:
        return self._ids.get(token)

    def no_truncation(self) -> None:
        self.calls.append("no_truncation")
        if not self._ignore_no_truncation:
            self.truncation = None

    def no_padding(self) -> None:
        self.calls.append("no_padding")
        self.pad_to = None

    def enable_truncation(self, max_length: int) -> None:
        self.calls.append(f"enable_truncation({max_length})")
        self.truncation = max_length

    def enable_padding(self, pad_id: int = 0, pad_token: str = "[PAD]") -> None:
        self.calls.append(f"enable_padding({pad_id},{pad_token})")
        self.pad_id = pad_id
        self.pad_to = None  # longest in batch, signalled by padding in encode_batch only

    def _word_id(self, word: str) -> int:
        if self._lowercase:
            word = word.lower()
        return 1000 + int(hashlib.sha256(word.encode()).hexdigest(), 16) % 20000

    def encode(self, text: str, add_special_tokens: bool = True) -> StubEncoding:
        words = list(re.finditer(r"\S+", text))
        limit = self.truncation
        if limit is not None:
            words = words[: max(limit - (2 if add_special_tokens else 0), 0)]
        ids = [self._word_id(w.group()) for w in words]
        offsets = [(w.start(), w.end()) for w in words]
        word_ids: list[int | None] = list(range(len(words)))
        special = [0] * len(ids)
        if add_special_tokens:
            ids = [self._ids["[CLS]"], *ids, self._ids["[SEP]"]]
            offsets = [(0, 0), *offsets, (0, 0)]
            word_ids = [None, *word_ids, None]
            special = [1, *special, 1]
        return StubEncoding(
            ids=ids,
            attention_mask=[1] * len(ids),
            type_ids=[0] * len(ids),
            special_tokens_mask=special,
            offsets=offsets,
            word_ids=word_ids,
        )

    def encode_batch(self, texts: list[str]) -> list[StubEncoding]:
        encodings = [self.encode(t) for t in texts]
        longest = max((len(e.ids) for e in encodings), default=0)
        for e in encodings:
            missing = longest - len(e.ids)
            e.ids += [self.pad_id] * missing
            e.attention_mask += [0] * missing
            e.type_ids += [0] * missing
            e.special_tokens_mask += [1] * missing
        return encodings


@dataclass
class _Input:
    name: str


class StubSession:
    def __init__(
        self,
        *,
        inputs: tuple[str, ...] = ("input_ids", "attention_mask", "token_type_ids"),
        dim: int = STUB_DIM,
    ) -> None:
        self._inputs = inputs
        self.dim = dim
        self.runs = 0

    def get_inputs(self) -> list[_Input]:
        return [_Input(name) for name in self._inputs]

    def run(self, output_names: Any, feeds: dict[str, np.ndarray], run_options: Any = None):
        self.runs += 1
        ids = feeds["input_ids"]
        rng = np.random.default_rng(int(ids.sum()) % (2**32))
        return [rng.normal(size=(ids.shape[0], ids.shape[1], self.dim)).astype(np.float32)]


def write_model_dir(
    root: Path,
    *,
    dim: int = STUB_DIM,
    max_seq_length: int = 256,
    modules: list[dict] | None = None,
    pooling: dict | None = None,
    special_names: dict[str, str] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """A small model directory and a manifest that matches it exactly."""
    names = {**SPECIAL_NAMES, **(special_names or {})}
    files: dict[str, bytes] = {
        "onnx/model.onnx": b"stub onnx bytes",
        "tokenizer.json": b"{}",
        "tokenizer_config.json": json.dumps({**names, "do_lower_case": True}).encode(),
        "config.json": b"{}",
        "sentence_bert_config.json": json.dumps({"max_seq_length": max_seq_length}).encode(),
        "modules.json": json.dumps(
            modules
            or [
                {"idx": 0, "path": "", "type": "sentence_transformers.models.Transformer"},
                {"idx": 1, "path": "1_Pooling", "type": "sentence_transformers.models.Pooling"},
                {"idx": 2, "path": "2_Normalize", "type": "sentence_transformers.models.Normalize"},
            ]
        ).encode(),
        "1_Pooling/config.json": json.dumps(
            pooling
            or {
                "word_embedding_dimension": dim,
                "pooling_mode_cls_token": False,
                "pooling_mode_mean_tokens": True,
                "pooling_mode_max_tokens": False,
                "pooling_mode_mean_sqrt_len_tokens": False,
            }
        ).encode(),
        "special_tokens_map.json": json.dumps(names).encode(),
    }
    for relative, content in files.items():
        path = root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    manifest = {
        "model_id": "stub/model",
        "revision": "0" * 40,
        "dim": dim,
        "max_seq_length": max_seq_length,
        "onnx_inputs": ["attention_mask", "input_ids", "token_type_ids"],
        "special_tokens": {
            key: {"token": SPECIAL_NAMES[key], "id": SPECIAL_IDS[SPECIAL_NAMES[key]]}
            for key in SPECIAL_NAMES
        },
        "files": {
            relative: {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
            for relative, content in files.items()
        },
    }
    return root, manifest
