# ruff: noqa: E402
"""从原模型仓库解析固定 commit，下载只允许需要的模型文件，缓存留在新项目。"""

import asyncio
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


async def main():
    from app.core.config import get_settings
    from app.rag.local import LocalModels

    path = ROOT / "data/manifests/phase3-models.json"
    manifest = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    if not manifest:
        async with httpx.AsyncClient(timeout=30, trust_env=True) as client:
            for kind, name in [
                ("embedding", "BAAI/bge-base-zh-v1.5"),
                ("reranker", "BAAI/bge-reranker-base"),
            ]:
                response = await client.get("https://huggingface.co/api/models/" + name)
                response.raise_for_status()
                manifest[kind] = {"model": name, "revision": response.json()["sha"]}
        path.write_text(json.dumps(manifest, indent=2), encoding="utf8")
    settings = get_settings().model_copy(
        update={
            "rag_embedding_revision": manifest["embedding"]["revision"],
            "rag_reranker_revision": manifest["reranker"]["revision"],
        }
    )
    models = LocalModels(settings)
    from huggingface_hub import snapshot_download

    for kind, entry in manifest.items():
        weight = "pytorch_model.bin" if kind == "embedding" else "model.safetensors"
        snapshot = (
            Path(settings.rag_model_cache)
            / ("models--" + entry["model"].replace("/", "--"))
            / "snapshots"
            / entry["revision"]
        )
        if not (snapshot / weight).exists():
            await asyncio.to_thread(
                snapshot_download,
                entry["model"],
                revision=entry["revision"],
                cache_dir=str(settings.rag_model_cache),
                allow_patterns=[
                    "*.json",
                    "*.txt",
                    "*.model",
                    "1_Pooling/*.json",
                    weight,
                ],
                max_workers=2,
            )
    await models.load()
    vectors = await models.embed(["高校信息服务"])
    scores = await models.rank("高校", ["大学提供高等教育。", "今天下雨。"])
    result = {
        "models": manifest,
        "runtime": models.metadata,
        "vector_dimension": len(vectors[0]),
        "scores": scores,
        "calls": models.calls,
    }
    (ROOT / "docs/evidence/phase3-local-models.json").write_text(
        json.dumps(result, indent=2), encoding="utf8"
    )
    print(json.dumps(result))


if __name__ == "__main__":
    asyncio.run(main())
