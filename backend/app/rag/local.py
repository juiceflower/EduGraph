"""进程内复用 BGE；同步 CUDA 推理在受限线程中执行，不阻塞事件循环。"""

import asyncio
import time

QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："


class LocalModels:
    def __init__(self, settings):
        self.s = settings
        self.encoder = self.reranker = None
        self.gate = asyncio.Semaphore(1)
        self.calls = {"embedding": 0, "reranker": 0}
        self.metadata = {}

    async def _thread(self, function):
        await self.gate.acquire()
        task = asyncio.create_task(asyncio.to_thread(function))

        def release_when_finished(done):
            # 请求可以按时返回。正在运行的线程继续持有 GPU 槽，直到真正退出。
            self.gate.release()
            if not done.cancelled():
                done.exception()

        task.add_done_callback(release_when_finished)
        return await asyncio.shield(task)

    async def load_encoder(self):
        if self.encoder is not None:
            return

        def initialize():
            if self.encoder is not None:
                return
            import json
            from pathlib import Path

            import torch
            from sentence_transformers import SentenceTransformer

            from app.core.config import PROJECT_ROOT

            path = PROJECT_ROOT / "data/manifests/phase3-models.json"
            if not self.s.rag_embedding_revision:
                if not path.exists():
                    raise RuntimeError("请先运行 prepare_phase3_models.py 冻结模型版本")
                revisions = json.loads(path.read_text(encoding="utf8"))
                self.s = self.s.model_copy(
                    update={
                        "rag_embedding_revision": revisions["embedding"]["revision"],
                        "rag_reranker_revision": self.s.rag_reranker_revision
                        or revisions["reranker"]["revision"],
                    }
                )
            started = time.perf_counter()
            snapshot = (
                Path(self.s.rag_model_cache)
                / ("models--" + "BAAI/bge-base-zh-v1.5".replace("/", "--"))
                / "snapshots"
                / self.s.rag_embedding_revision
            )
            source = str(snapshot) if snapshot.exists() else "BAAI/bge-base-zh-v1.5"
            device = (
                "cuda" if self.s.rag_device == "auto" and torch.cuda.is_available() else self.s.rag_device
            )
            device = "cpu" if device == "auto" else device
            if device == "cuda" and not torch.cuda.is_available():
                raise RuntimeError("已要求 CUDA，但当前 PyTorch 无可用 CUDA")
            encoder = SentenceTransformer(
                source,
                revision=self.s.rag_embedding_revision,
                cache_folder=str(self.s.rag_model_cache),
                device=device,
                trust_remote_code=False,
                model_kwargs={"use_safetensors": False},
            )
            if device == "cuda":
                encoder.half()
            self.metadata.update(
                {
                    "device": device,
                    "torch": torch.__version__,
                    "cuda_runtime": torch.version.cuda,
                    "dimensions": encoder.get_sentence_embedding_dimension(),
                    "load_ms": (time.perf_counter() - started) * 1000,
                    "embedding_max_length": encoder.max_seq_length,
                    "gpu_allocated_bytes": torch.cuda.memory_allocated() if device == "cuda" else None,
                }
            )
            self.encoder = encoder

        await self._thread(initialize)

    async def load_reranker(self):
        if self.reranker is not None:
            return

        def initialize():
            if self.reranker is not None:
                return
            import json
            from pathlib import Path

            import torch
            from sentence_transformers import CrossEncoder

            from app.core.config import PROJECT_ROOT

            path = PROJECT_ROOT / "data/manifests/phase3-models.json"
            if not self.s.rag_reranker_revision:
                if not path.exists():
                    raise RuntimeError("请先运行 prepare_phase3_models.py 冻结模型版本")
                revisions = json.loads(path.read_text(encoding="utf8"))
                self.s = self.s.model_copy(
                    update={"rag_reranker_revision": revisions["reranker"]["revision"]}
                )
            snapshot = (
                Path(self.s.rag_model_cache)
                / ("models--" + "BAAI/bge-reranker-base".replace("/", "--"))
                / "snapshots"
                / self.s.rag_reranker_revision
            )
            source = str(snapshot) if snapshot.exists() else "BAAI/bge-reranker-base"
            device = (
                "cuda" if self.s.rag_device == "auto" and torch.cuda.is_available() else self.s.rag_device
            )
            device = "cpu" if device == "auto" else device
            reranker = CrossEncoder(
                source,
                revision=self.s.rag_reranker_revision,
                cache_folder=str(self.s.rag_model_cache),
                device=device,
                max_length=512,
                trust_remote_code=False,
            )
            if device == "cuda":
                reranker.model.half()
            self.reranker = reranker

        await self._thread(initialize)

    async def load(self):
        await self.load_encoder()
        await self.load_reranker()

    async def embed(self, texts, query=False):
        # 仅加载 Embedding 模型，避免未启用重排时额外等待 1.1GB Reranker 权重加载。
        await self.load_encoder()

        def encode():
            import numpy as np
            import torch

            prepared = [QUERY_INSTRUCTION + t if query else t for t in texts]
            if any(len(self.encoder.tokenizer.encode(t)) > self.encoder.max_seq_length for t in prepared):
                raise ValueError("Embedding 输入超长，拒绝静默截断")
            with torch.inference_mode():
                vectors = self.encoder.encode(
                    prepared, batch_size=self.s.rag_batch_size, normalize_embeddings=True
                )
            if not np.isfinite(vectors).all():
                raise ValueError("Embedding 包含非有限数值")
            self.calls["embedding"] += 1
            return vectors.tolist()

        return await self._thread(encode)

    async def rank(self, query, documents):
        await self.load_reranker()

        def predict():
            import torch

            # 使用 reranker 自己的 tokenizer 预算 query + document；超长显式报错。
            if any(len(self.reranker.tokenizer.encode(query, d)) > 512 for d in documents):
                raise ValueError("Reranker query-document pair 超长")
            with torch.inference_mode():
                values = self.reranker.predict(
                    [(query, d) for d in documents], batch_size=self.s.rag_batch_size
                )
            self.calls["reranker"] += 1
            import math

            if not all(math.isfinite(float(value)) for value in values):
                raise ValueError("Reranker 返回非有限分数")
            return [{"index": i, "score": float(value)} for i, value in enumerate(values)]

        return await self._thread(predict)

    async def close(self):
        def release():
            if self.encoder is None and self.reranker is None:
                return
            import torch

            self.encoder = self.reranker = None
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

        await self._thread(release)
