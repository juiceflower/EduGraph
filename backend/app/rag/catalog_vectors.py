"""Read-only FP16 BGE dense vector search over contextual catalogue passages."""

import json
import threading
from pathlib import Path

import numpy as np

from app.rag.catalog_index import CatalogIndex, CatalogScope


class CatalogVectorIndex:
    """与 SQLite catalog-v8 同版本绑定的只读 BGE 稠密向量检索；版本不一致时自动停用，绝不混用过期向量。"""

    def __init__(self, npz_path: Path):
        self.npz_path = npz_path
        self.meta_path = npz_path.with_suffix(".json")
        self._lock = threading.Lock()
        self._fingerprint: tuple[int, int] | None = None
        self._manifest: dict | None = None
        self._id_to_row: dict[int, int] = {}
        self._passage_ids: np.ndarray | None = None
        self._embeddings: np.ndarray | None = None

    def manifest(self) -> dict | None:
        try:
            stat = self.npz_path.stat()
            fp = (stat.st_mtime_ns, stat.st_size)
            if fp != self._fingerprint or self._manifest is None:
                if not self.meta_path.is_file():
                    return None
                self._manifest = json.loads(self.meta_path.read_text(encoding="utf-8"))
            return self._manifest
        except (OSError, ValueError):
            return None

    def available_for(self, catalog_revision: str | None) -> bool:
        if not catalog_revision:
            return False
        m = self.manifest()
        return bool(m and m.get("catalog_revision") == catalog_revision and m.get("count", 0) > 0)

    def _ensure_loaded(self, catalog_revision: str) -> bool:
        if not self.available_for(catalog_revision):
            return False
        stat = self.npz_path.stat()
        fp = (stat.st_mtime_ns, stat.st_size)
        if self._embeddings is not None and fp == self._fingerprint:
            return True
        with self._lock:
            if self._embeddings is not None and fp == self._fingerprint:
                return True
            with np.load(self.npz_path) as data:
                ids = np.asarray(data["passage_ids"], dtype=np.int32)
                emb = np.asarray(data["embeddings"], dtype=np.float16)
            self._passage_ids = ids
            self._embeddings = emb
            self._id_to_row = {int(pid): idx for idx, pid in enumerate(ids.tolist())}
            self._fingerprint = fp
            return True

    def search(
        self,
        query_vector: list[float],
        scope: CatalogScope,
        catalog_index: CatalogIndex,
        limit: int = 48,
        field: str = "",
        min_score: float = 0.42,
    ) -> list[dict]:
        revision = catalog_index.revision()
        if not revision or not self._ensure_loaded(revision):
            return []
        assert self._embeddings is not None and self._passage_ids is not None

        q = np.asarray(query_vector, dtype=np.float32)
        if q.shape[0] != self._embeddings.shape[1]:
            return []

        # 严格先按 SQLite CatalogScope 过滤合法 passage_id，杜绝跨省/跨层次/跨校泄露。
        has_scope = bool(scope.schools or scope.province or scope.degree or scope.honors or field)
        if has_scope:
            allowed_ids = catalog_index.scoped_passage_ids(scope, field)
            if not allowed_ids:
                return []
            row_indices = np.asarray(
                [self._id_to_row[pid] for pid in allowed_ids if pid in self._id_to_row],
                dtype=np.int32,
            )
            if not len(row_indices):
                return []
            sub_matrix = self._embeddings[row_indices].astype(np.float32)
            scores = sub_matrix @ q
            k = min(limit, len(scores))
            top_local = np.argpartition(-scores, k - 1)[:k] if len(scores) > k else np.arange(len(scores))
            top_local = top_local[np.argsort(-scores[top_local], kind="stable")]
            chosen_ids = [
                int(self._passage_ids[int(row_indices[int(i)])])
                for i in top_local
                if float(scores[int(i)]) >= min_score
            ]
            score_map = {
                int(self._passage_ids[int(row_indices[int(i)])]): float(scores[int(i)])
                for i in top_local
            }
        else:
            scores = self._embeddings.astype(np.float32) @ q
            k = min(limit, len(scores))
            top_idx = np.argpartition(-scores, k - 1)[:k] if len(scores) > k else np.arange(len(scores))
            top_idx = top_idx[np.argsort(-scores[top_idx], kind="stable")]
            chosen_ids = [
                int(self._passage_ids[int(i)])
                for i in top_idx
                if float(scores[int(i)]) >= min_score
            ]
            score_map = {int(self._passage_ids[int(i)]): float(scores[int(i)]) for i in top_idx}

        if not chosen_ids:
            return []
        rows = catalog_index.passages_by_ids(chosen_ids)
        by_id = {int(r["id"]): r for r in rows}
        ordered = []
        for pid in chosen_ids:
            if pid in by_id:
                ordered.append({**by_id[pid], "dense_score": round(score_map[pid], 4)})
        return ordered
