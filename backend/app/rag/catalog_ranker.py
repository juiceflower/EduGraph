"""Local Qwen3 reranking for fixed catalogue candidates."""

PREFIX = (
    '<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct provided. '
    'Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n'
)
SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
INSTRUCTION = "查找与学习目标匹配的高校专业。判断专业资料中的具体培养内容、技能或就业描述是否能直接支持问题。"


class CatalogReranker:
    def __init__(self, settings, model_thread):
        self.settings = settings
        self.model_thread = model_thread
        self.model = self.tokenizer = None
        self._has_scored = False

    def signature(self) -> tuple[int, int] | None:
        try:
            stats = (self.settings.rag_catalog_qwen_path / "model.safetensors").stat()
            return (stats.st_size, stats.st_mtime_ns) if stats.st_size == 1191588280 else None
        except OSError:
            return None

    @property
    def ready(self) -> bool:
        return self._has_scored

    async def warm(self):
        await self.rank("高校专业学习方向", ["一条目录培养说明。"])

    def _load(self):
        if self.model is not None:
            return
        path = self.settings.rag_catalog_qwen_path
        if not (path / "model.safetensors").is_file():
            raise RuntimeError("Qwen catalogue reranker weights are missing")
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        device = self.settings.rag_device
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        tokenizer = AutoTokenizer.from_pretrained(path, padding_side="left", local_files_only=True, trust_remote_code=False)
        model = AutoModelForCausalLM.from_pretrained(
            path, dtype=torch.float16 if device.startswith("cuda") else torch.float32,
            local_files_only=True, trust_remote_code=False, use_safetensors=True,
        ).to(device).eval()
        self.tokenizer, self.model = tokenizer, model

    async def rank(self, query, contexts):
        def predict():
            import torch

            self._load()
            tokenizer = self.tokenizer
            model = self.model
            prefix = tokenizer.encode(PREFIX, add_special_tokens=False)
            suffix = tokenizer.encode(SUFFIX, add_special_tokens=False)
            positive = tokenizer.convert_tokens_to_ids("yes")
            negative = tokenizer.convert_tokens_to_ids("no")
            samples = [f"<Instruct>: {INSTRUCTION}\n<Query>: {query}\n<Document>: {doc}" for doc in contexts]
            encoded = tokenizer(samples, max_length=768-len(prefix)-len(suffix), truncation=True, add_special_tokens=False)
            scores = []
            with torch.inference_mode():
                for start in range(0, len(samples), 4):
                    batch = tokenizer.pad({"input_ids": [prefix + row + suffix for row in encoded["input_ids"][start:start+4]]}, return_tensors="pt")
                    result = model(**{k: v.to(model.device) for k, v in batch.items()}, logits_to_keep=1)
                    logits = result.logits[:, -1, [negative, positive]].float()
                    scores.extend(torch.softmax(logits, dim=-1)[:, 1].cpu().tolist())
            self._has_scored = True
            return [{"index": i, "score": score} for i, score in enumerate(scores)]

        return await self.model_thread(predict)

    async def close(self):
        def release():
            self.model = self.tokenizer = None
            self._has_scored = False

        await self.model_thread(release)
