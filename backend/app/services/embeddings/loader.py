"""Load and verify the pinned MiniLM ONNX model (plan section 2.2).

Nothing is downloaded: only local files are read (``Tokenizer.from_file``,
``InferenceSession(path)``), and the Hugging Face hub is put in offline mode
before anything is imported. Every check failure raises ``EmbeddingUnavailable``
naming the failed stage; messages never contain secrets or user text.

Order: files and checksums -> pipeline configs -> tokenizers (explicitly
configured; special tokens resolved and their behaviour checked) -> session
-> a 128-token probe -> INFO log of the verified values.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from app.services.embedding_text import CONTENT_TOKENS, WINDOW_TOKENS
from app.services.embeddings.errors import EmbeddingUnavailable
from app.services.embeddings.onnx_minilm import OnnxMiniLMEmbedder

logger = logging.getLogger(__name__)

MANIFEST_PATH = Path(__file__).with_name("model_manifest.json")
_EXPECTED_MODULES = (
    ("sentence_transformers.models.Transformer", ""),
    ("sentence_transformers.models.Pooling", "1_Pooling"),
    ("sentence_transformers.models.Normalize", "2_Normalize"),
)
_TRUNCATION_PROBE_TOKENS = 300
_HASH_BLOCK = 1 << 20

TokenizerLoader = Callable[[Path], Any]
SessionFactory = Callable[[Path, int], Any]


def set_offline_environment() -> None:
    """The Hugging Face hub must never be contacted from the runtime."""
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _fail(stage: str, detail: str) -> EmbeddingUnavailable:
    return EmbeddingUnavailable(f"embedding model unusable ({stage}): {detail}")


# --- 1. files ------------------------------------------------------------------------------


def _model_path(model_dir: Path, relative: str) -> Path:
    return model_dir.joinpath(*relative.split("/"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(_HASH_BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_files(model_dir: Path, manifest: dict[str, Any]) -> None:
    for relative, expected in manifest["files"].items():
        path = _model_path(model_dir, relative)
        if not path.is_file():
            raise _fail("files", f"{relative} is missing")
        size = path.stat().st_size
        if size != expected["bytes"]:
            raise _fail("files", f"{relative} has {size} bytes, expected {expected['bytes']}")
        if sha256_file(path) != expected["sha256"]:
            raise _fail("files", f"{relative} does not match its pinned SHA-256")


# --- 2-3. pipeline configs ----------------------------------------------------------------------


def _read_json(model_dir: Path, relative: str) -> Any:
    return json.loads(_model_path(model_dir, relative).read_text(encoding="utf-8"))


def verify_pipeline(model_dir: Path, manifest: dict[str, Any]) -> None:
    modules = _read_json(model_dir, "modules.json")
    found = tuple((m.get("type"), m.get("path", "")) for m in modules)
    if found != _EXPECTED_MODULES:
        raise _fail("pipeline", "modules.json is not Transformer -> Pooling -> Normalize")

    pooling = _read_json(model_dir, "1_Pooling/config.json")
    modes = {k: v for k, v in pooling.items() if k.startswith("pooling_mode_")}
    if modes.get("pooling_mode_mean_tokens") is not True or any(
        value for key, value in modes.items() if key != "pooling_mode_mean_tokens"
    ):
        raise _fail("pipeline", "pooling must be attention-masked mean only")
    if pooling.get("word_embedding_dimension") != manifest["dim"]:
        raise _fail("pipeline", f"dimension is not {manifest['dim']}")

    max_seq_length = _read_json(model_dir, "sentence_bert_config.json").get("max_seq_length")
    if max_seq_length != manifest["max_seq_length"]:
        raise _fail("pipeline", f"max_seq_length is not {manifest['max_seq_length']}")
    if WINDOW_TOKENS > max_seq_length:
        raise _fail("pipeline", f"windows of {WINDOW_TOKENS} tokens exceed max_seq_length")


# --- 4-5. tokenizers -------------------------------------------------------------------------------


def _load_tokenizer(path: Path) -> Any:
    from tokenizers import Tokenizer

    return Tokenizer.from_file(str(path))


def configure_tokenizers(
    tokenizer_file: Path, manifest: dict[str, Any], load: TokenizerLoader = _load_tokenizer
) -> tuple[Any, Any]:
    """(counting, inference) tokenizers; the file's built-in 128 truncation/padding is replaced."""
    pad = manifest["special_tokens"]["pad_token"]
    counting = load(tokenizer_file)
    counting.no_truncation()
    counting.no_padding()
    inference = load(tokenizer_file)
    inference.enable_truncation(max_length=manifest["max_seq_length"])
    inference.enable_padding(pad_id=pad["id"], pad_token=pad["token"])  # pad to longest
    return counting, inference


def verify_tokenizers(
    counting: Any, inference: Any, model_dir: Path, manifest: dict[str, Any]
) -> None:
    specials = manifest["special_tokens"]
    names_map = _read_json(model_dir, "special_tokens_map.json")
    names_config = _read_json(model_dir, "tokenizer_config.json")
    for key, expected in specials.items():
        for source, names in (
            ("special_tokens_map.json", names_map),
            ("tokenizer_config.json", names_config),
        ):
            if names.get(key) != expected["token"]:
                raise _fail("tokenizer", f"{source} does not name {key} {expected['token']}")
        for tokenizer in (counting, inference):
            if tokenizer.token_to_id(expected["token"]) != expected["id"]:
                raise _fail(
                    "tokenizer", f"{expected['token']} does not resolve to id {expected['id']}"
                )
    cls_id, sep_id = specials["cls_token"]["id"], specials["sep_token"]["id"]
    pad_id = specials["pad_token"]["id"]

    long_text = " ".join(["token"] * (_TRUNCATION_PROBE_TOKENS + 10))
    if len(counting.encode(long_text, add_special_tokens=False).ids) <= _TRUNCATION_PROBE_TOKENS:
        raise _fail("tokenizer", "token counts are truncated")

    probe = "Hello world"
    with_specials = inference.encode(probe)
    ids = list(with_specials.ids)
    if len(ids) < 3 or ids[0] != cls_id or ids[-1] != sep_id:
        raise _fail("tokenizer", "encoded text is not wrapped in [CLS] ... [SEP]")
    if list(with_specials.special_tokens_mask) != [1] + [0] * (len(ids) - 2) + [1]:
        raise _fail("tokenizer", "special_tokens_mask does not mark exactly [CLS] and [SEP]")
    if any(list(with_specials.type_ids)):
        raise _fail("tokenizer", "type_ids are not all 0")

    without = list(counting.encode(probe, add_special_tokens=False).ids)
    if cls_id in without or sep_id in without or len(without) != len(ids) - 2:
        raise _fail("tokenizer", "encoding without special tokens is inconsistent")

    short, longer = inference.encode_batch(["hi", "hello there my good friend"])
    padded = [i for i, m in enumerate(short.attention_mask) if m == 0]
    if (
        not padded
        or any(short.ids[i] != pad_id for i in padded)
        or len(short.ids) != len(longer.ids)
    ):
        raise _fail("tokenizer", "padding is not [PAD] with attention mask 0 to the longest text")

    if names_config.get("do_lower_case") is True:
        upper = counting.encode("Hello", add_special_tokens=False).ids
        lower = counting.encode("hello", add_special_tokens=False).ids
        if list(upper) != list(lower):
            raise _fail("tokenizer", "lower-casing is configured but not applied")


# --- 6. session ----------------------------------------------------------------------------------------


def create_session(model_path: Path, threads: int) -> Any:
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(
        str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
    )


def verify_session(session: Any, manifest: dict[str, Any]) -> None:
    names = sorted(i.name for i in session.get_inputs())
    if names != sorted(manifest["onnx_inputs"]):
        raise _fail("session", f"model inputs are {names}")


# --- 7. probe ----------------------------------------------------------------------------------------------


def probe_embedder(embedder: OnnxMiniLMEmbedder, inference: Any) -> None:
    text = " ".join(["word"] * CONTENT_TOKENS)
    if embedder.count_tokens(text) != CONTENT_TOKENS:
        raise _fail("probe", f"probe text is not {CONTENT_TOKENS} content tokens")
    if len(inference.encode(text).ids) != WINDOW_TOKENS:
        raise _fail("probe", f"probe window is not {WINDOW_TOKENS} tokens")
    vectors = embedder.embed([text])
    if vectors.shape != (1, embedder.dim) or not np.isfinite(vectors).all():
        raise _fail("probe", f"output shape {vectors.shape}, expected (1, {embedder.dim})")
    if not math.isclose(float(np.linalg.norm(vectors[0])), 1.0, abs_tol=1e-3):
        raise _fail("probe", "output is not unit length")


# --- all together ------------------------------------------------------------------------------------------


def load_onnx_embedder(
    model_dir: Path,
    *,
    threads: int,
    batch_size: int,
    manifest: dict[str, Any] | None = None,
    tokenizer_loader: TokenizerLoader = _load_tokenizer,
    session_factory: SessionFactory = create_session,
) -> OnnxMiniLMEmbedder:
    """Verify everything in plan section 2.2 and return a ready embedder.

    Raises:
        EmbeddingUnavailable: any check failed (the message names the stage).
    """
    set_offline_environment()
    manifest = manifest or load_manifest()
    model_dir = Path(model_dir)

    def stage(name: str, action: Callable[[], Any]) -> Any:
        try:
            return action()
        except EmbeddingUnavailable:
            raise
        except Exception as exc:
            raise _fail(name, type(exc).__name__) from exc

    stage("files", lambda: verify_files(model_dir, manifest))
    stage("pipeline", lambda: verify_pipeline(model_dir, manifest))
    counting, inference = stage(
        "tokenizer",
        lambda: configure_tokenizers(model_dir / "tokenizer.json", manifest, tokenizer_loader),
    )
    stage("tokenizer", lambda: verify_tokenizers(counting, inference, model_dir, manifest))
    session = stage("session", lambda: session_factory(model_dir / "onnx" / "model.onnx", threads))
    stage("session", lambda: verify_session(session, manifest))
    embedder = OnnxMiniLMEmbedder(
        session=session,
        counting_tokenizer=counting,
        inference_tokenizer=inference,
        model_id=manifest["model_id"],
        revision=manifest["revision"],
        dim=manifest["dim"],
        max_seq_length=manifest["max_seq_length"],
        batch_size=batch_size,
        intra_op_threads=threads,
    )
    stage("probe", lambda: probe_embedder(embedder, inference))
    logger.info(
        "Embedding model verified: %s@%s, dim=%d, max_seq_length=%d, special ids=%s, "
        "threads=%d, batch_size=%d",
        manifest["model_id"],
        manifest["revision"][:12],
        manifest["dim"],
        manifest["max_seq_length"],
        {v["token"]: v["id"] for v in manifest["special_tokens"].values()},
        threads,
        batch_size,
        extra={"event": "embedding_model_loaded"},
    )
    return embedder
