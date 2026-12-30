# ruff: noqa: E402
"""Build a local BGE FP16 contextual dense vector index synchronized to catalog-v8.sqlite3."""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import get_settings


def build_vectors(db_path: Path, out_npz: Path, batch_size: int = 64) -> dict:
    if not db_path.is_file():
        raise FileNotFoundError(f"Catalogue SQLite not found: {db_path}")

    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        meta = dict(conn.execute("SELECT key, value FROM metadata").fetchall())
        revision = meta["revision"]
        rows = conn.execute(
            "SELECT p.id, d.heading_context, p.text "
            "FROM passage p JOIN document d ON d.id = p.document_id "
            "ORDER BY p.id ASC"
        ).fetchall()

    if not rows:
        raise ValueError("Catalogue has no passages to encode")

    settings = get_settings()
    model_manifest = ROOT / "data/manifests/phase3-models.json"
    revisions = json.loads(model_manifest.read_text(encoding="utf-8")) if model_manifest.exists() else {}
    emb_rev = settings.rag_embedding_revision or revisions.get("embedding", {}).get("revision", "")
    snapshot = (
        Path(settings.rag_model_cache)
        / ("models--" + "BAAI/bge-base-zh-v1.5".replace("/", "--"))
        / "snapshots"
        / emb_rev
    )
    source = str(snapshot) if snapshot.is_dir() else "BAAI/bge-base-zh-v1.5"

    import torch
    from sentence_transformers import SentenceTransformer

    device = "cuda" if settings.rag_device == "auto" and torch.cuda.is_available() else settings.rag_device
    device = "cpu" if device == "auto" else device

    started = time.perf_counter()
    encoder = SentenceTransformer(
        source,
        revision=emb_rev or None,
        cache_folder=str(settings.rag_model_cache),
        device=device,
        trust_remote_code=False,
        model_kwargs={"use_safetensors": False},
    )
    if device == "cuda":
        encoder.half()

    passage_ids = np.asarray([int(r["id"]) for r in rows], dtype=np.int32)
    # Anthropic Contextual Embedding：将文档上下文标题与原文片段联合编码，提升跨领域泛化召回。
    texts = [f"{r['heading_context']}\n{r['text']}"[:460] for r in rows]

    with torch.inference_mode():
        vectors = encoder.encode(
            texts,
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
    if not np.isfinite(vectors).all():
        raise ValueError("Encoded vectors contain non-finite values")
    embeddings = np.asarray(vectors, dtype=np.float16)

    out_npz.parent.mkdir(parents=True, exist_ok=True)
    tmp_npz = out_npz.with_name(f".{out_npz.stem}.{uuid.uuid4().hex}.tmp.npz")
    try:
        np.savez(tmp_npz, passage_ids=passage_ids, embeddings=embeddings)
        os.replace(tmp_npz, out_npz)
    finally:
        if tmp_npz.exists():
            tmp_npz.unlink(missing_ok=True)

    sha256 = hashlib.sha256(out_npz.read_bytes()).hexdigest()
    elapsed = round(time.perf_counter() - started, 2)
    manifest = {
        "schema": "catalog-vectors-v1",
        "catalog_revision": revision,
        "model": "BAAI/bge-base-zh-v1.5",
        "model_revision": emb_rev,
        "device": device,
        "count": int(len(passage_ids)),
        "dimensions": int(embeddings.shape[1]),
        "dtype": "float16",
        "elapsed_seconds": elapsed,
        "file": out_npz.name,
        "sha256": sha256,
    }
    meta_path = out_npz.with_suffix(".json")
    meta_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "data/retrieval/catalog-v8.sqlite3")
    parser.add_argument("--output", type=Path, default=ROOT / "data/retrieval/catalog-v8-vectors.npz")
    parser.add_argument("--batch-size", type=int, default=64)
    args = parser.parse_args()
    print(json.dumps(build_vectors(args.db, args.output, args.batch_size), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
