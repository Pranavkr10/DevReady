"""Model loading and verification (plan section 2.2), with stubs: no model files."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.services.embeddings.errors import EmbeddingUnavailable
from app.services.embeddings.loader import (
    configure_tokenizers,
    load_manifest,
    load_onnx_embedder,
)
from tests.fakes.model_stubs import STUB_DIM, StubSession, StubTokenizer, write_model_dir


def _load(model_dir: Path, manifest: dict, *, tokenizer=None, session=None, batch_size: int = 16):
    return load_onnx_embedder(
        model_dir,
        threads=2,
        batch_size=batch_size,
        manifest=manifest,
        tokenizer_loader=tokenizer or (lambda _path: StubTokenizer()),
        session_factory=lambda _path, _threads: session or StubSession(),
    )


def test_a_valid_model_directory_loads(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    embedder = _load(model_dir, manifest)
    vectors = embedder.embed(["one two", "three"])
    assert vectors.shape == (2, STUB_DIM)
    np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1.0, rtol=1e-5)
    assert (embedder.dim, embedder.max_seq_length, embedder.batch_size) == (STUB_DIM, 256, 16)


def test_the_committed_manifest_pins_the_approved_files() -> None:
    manifest = load_manifest()
    assert manifest["revision"] == "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    assert manifest["files"]["onnx/model.onnx"] == {
        "bytes": 90405214,
        "sha256": "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452",
    }
    assert len(manifest["files"]) == 8
    assert {k: v["id"] for k, v in manifest["special_tokens"].items()} == {
        "cls_token": 101,
        "sep_token": 102,
        "pad_token": 0,
        "unk_token": 100,
    }
    assert (manifest["dim"], manifest["max_seq_length"]) == (384, 256)


# --- files --------------------------------------------------------------------------------


def test_missing_file(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    (model_dir / "tokenizer.json").unlink()
    with pytest.raises(EmbeddingUnavailable, match=r"\(files\).*tokenizer.json is missing"):
        _load(model_dir, manifest)


def test_size_mismatch(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    (model_dir / "config.json").write_bytes(b"{ }")
    with pytest.raises(EmbeddingUnavailable, match="config.json has 3 bytes"):
        _load(model_dir, manifest)


def test_hash_mismatch_with_the_same_size(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    onnx = model_dir / "onnx" / "model.onnx"
    onnx.write_bytes(b"X" * onnx.stat().st_size)
    with pytest.raises(EmbeddingUnavailable, match="model.onnx does not match its pinned SHA-256"):
        _load(model_dir, manifest)


# --- pipeline ---------------------------------------------------------------------------


def test_wrong_modules(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(
        tmp_path, modules=[{"path": "", "type": "sentence_transformers.models.Transformer"}]
    )
    with pytest.raises(EmbeddingUnavailable, match="Transformer -> Pooling -> Normalize"):
        _load(model_dir, manifest)


@pytest.mark.parametrize("mode", ["pooling_mode_cls_token", "pooling_mode_max_tokens"])
def test_pooling_must_be_mean_only(tmp_path: Path, mode: str) -> None:
    pooling = {"word_embedding_dimension": STUB_DIM, "pooling_mode_mean_tokens": True, mode: True}
    model_dir, manifest = write_model_dir(tmp_path, pooling=pooling)
    with pytest.raises(EmbeddingUnavailable, match="mean only"):
        _load(model_dir, manifest)


def test_wrong_dimension(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    manifest["dim"] = 384
    with pytest.raises(EmbeddingUnavailable, match="dimension is not 384"):
        _load(model_dir, manifest)


def test_max_seq_length_below_the_window(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path, max_seq_length=64)
    with pytest.raises(EmbeddingUnavailable, match="exceed max_seq_length"):
        _load(model_dir, manifest)


# --- tokenizer ------------------------------------------------------------------------------


def test_tokenizers_are_configured_explicitly(tmp_path: Path) -> None:
    created: list[StubTokenizer] = []

    def loader(_path: Path) -> StubTokenizer:
        created.append(StubTokenizer())
        return created[-1]

    model_dir, manifest = write_model_dir(tmp_path)
    counting, inference = configure_tokenizers(model_dir / "tokenizer.json", manifest, loader)
    assert counting.calls == ["no_truncation", "no_padding"]
    assert inference.calls == ["enable_truncation(256)", "enable_padding(0,[PAD])"]
    assert (counting.truncation, inference.truncation) == (None, 256)


def test_special_token_named_differently(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path, special_names={"cls_token": "<s>"})
    with pytest.raises(EmbeddingUnavailable, match="does not name cls_token"):
        _load(model_dir, manifest)


@pytest.mark.parametrize("token", ["[CLS]", "[SEP]", "[PAD]", "[UNK]"])
def test_special_token_with_a_wrong_or_missing_id(tmp_path: Path, token: str) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    for override in (999, None):
        with pytest.raises(EmbeddingUnavailable, match=f"{re_escape(token)} does not resolve"):
            _load(
                model_dir,
                manifest,
                tokenizer=lambda _p, o=override: StubTokenizer(id_overrides={token: o}),
            )


def re_escape(token: str) -> str:
    return token.replace("[", r"\[").replace("]", r"\]")


def test_leftover_truncation_is_caught(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    with pytest.raises(EmbeddingUnavailable, match="token counts are truncated"):
        _load(model_dir, manifest, tokenizer=lambda _p: StubTokenizer(ignore_no_truncation=True))


def test_lower_casing_must_be_applied_when_configured(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    with pytest.raises(EmbeddingUnavailable, match="lower-casing"):
        _load(model_dir, manifest, tokenizer=lambda _p: StubTokenizer(lowercase=False))


def test_an_unexpected_tokenizer_error_names_the_stage(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)

    def broken(_path: Path):
        raise ValueError("corrupt tokenizer file with SECRET-ish content")

    with pytest.raises(EmbeddingUnavailable) as info:
        _load(model_dir, manifest, tokenizer=broken)
    assert str(info.value) == "embedding model unusable (tokenizer): ValueError"
    assert isinstance(info.value.__cause__, ValueError)


# --- session and probe ---------------------------------------------------------------------------


def test_wrong_session_inputs(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    with pytest.raises(EmbeddingUnavailable, match=r"\(session\).*inputs"):
        _load(model_dir, manifest, session=StubSession(inputs=("input_ids", "attention_mask")))


def test_probe_rejects_a_wrong_output_dimension(tmp_path: Path) -> None:
    model_dir, manifest = write_model_dir(tmp_path)
    with pytest.raises(EmbeddingUnavailable, match=r"\(probe\).*output shape"):
        _load(model_dir, manifest, session=StubSession(dim=STUB_DIM + 1))


def test_embed_batches_and_checks_the_stop_flag(tmp_path: Path) -> None:
    from app.services.embeddings.base import RunControl
    from app.services.embeddings.errors import InferenceTerminated

    model_dir, manifest = write_model_dir(tmp_path)
    session = StubSession()
    embedder = _load(model_dir, manifest, session=session, batch_size=2)
    session.runs = 0
    assert embedder.embed([f"t{i}" for i in range(5)]).shape == (5, STUB_DIM)
    assert session.runs == 3  # batches of 2, 2, 1

    control = RunControl()
    control.request_stop("timeout")
    with pytest.raises(InferenceTerminated):
        embedder.embed(["a", "b"], control=control)
