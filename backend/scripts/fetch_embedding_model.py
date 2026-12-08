"""Download the pinned MiniLM files into a model directory, then verify them.

Development and Docker build stage only; the runtime never downloads anything.
Needs ``huggingface_hub`` (installed with ``requirements-eval.txt``)::

    python scripts/fetch_embedding_model.py --dest models/all-MiniLM-L6-v2/1110a243fdf4

Downloads exactly the files listed in
``app/services/embeddings/model_manifest.json`` at the pinned revision, then
checks every size and SHA-256 against the manifest. Exit codes: 0 verified,
1 verification failed, 2 bad arguments.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.embeddings.errors import EmbeddingUnavailable  # noqa: E402
from app.services.embeddings.loader import load_manifest, verify_files  # noqa: E402

Downloader = Callable[[str, str, str], str]
"""(repo_id, filename, revision) -> local path of the downloaded file."""


def _hub_download(repo_id: str, filename: str, revision: str) -> str:
    from huggingface_hub import hf_hub_download

    return hf_hub_download(repo_id=repo_id, filename=filename, revision=revision)


def fetch(dest: Path, *, download: Downloader = _hub_download) -> None:
    """Copy every manifest file into ``dest``, then verify them all.

    Raises:
        EmbeddingUnavailable: a file is missing or does not match the manifest.
    """
    manifest = load_manifest()
    for relative in manifest["files"]:
        source = Path(download(manifest["model_id"], relative, manifest["revision"]))
        target = dest.joinpath(*relative.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    verify_files(dest, manifest)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dest", type=Path, required=True, help="model directory to fill")
    args = parser.parse_args(argv)
    try:
        fetch(args.dest)
    except EmbeddingUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"verified: {args.dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
