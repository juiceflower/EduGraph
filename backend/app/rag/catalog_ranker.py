"""Local Qwen3 reranking for fixed catalogue candidates."""

PREFIX = (
    '<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct provided. '
    'Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n'
)
SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
INSTRUCTION = "查找与学习目标匹配的高校专业。判断专业资料中的具体培养内容、技能或就业描述是否能直接支持问题。"
ENTAILMENT_INSTRUCTION = (
    "严格核查下方原文证据是否充分支持待核验陈述。"
    "只有当陈述中的关键事实、高校/专业主体、地点、年份和数值均可由证据直接支持且无过度推断或矛盾时回答 yes，否则回答 no。"
)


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

    def _score_pairs_sync(self, instruction: str, pairs: list[tuple[str, str]]) -> list[float]:
        import torch

        self._load()
        tokenizer = self.tokenizer
        model = self.model
        prefix = tokenizer.encode(PREFIX, add_special_tokens=False)
        suffix = tokenizer.encode(SUFFIX, add_special_tokens=False)
        positive = tokenizer.convert_tokens_to_ids("yes")
        negative = tokenizer.convert_tokens_to_ids("no")
        samples = [f"<Instruct>: {instruction}\n<Query>: {q}\n<Document>: {doc}" for q, doc in pairs]
        encoded = tokenizer(
            samples, max_length=768 - len(prefix) - len(suffix), truncation=True, add_special_tokens=False
        )
        scores = []
        with torch.inference_mode():
            for start in range(0, len(samples), 4):
                batch = tokenizer.pad(
                    {"input_ids": [prefix + row + suffix for row in encoded["input_ids"][start : start + 4]]},
                    return_tensors="pt",
                )
                result = model(**{k: v.to(model.device) for k, v in batch.items()}, logits_to_keep=1)
                logits = result.logits[:, -1, [negative, positive]].float()
                scores.extend(torch.softmax(logits, dim=-1)[:, 1].cpu().tolist())
        self._has_scored = True
        return scores

    async def rank(self, query, contexts, instruction: str = INSTRUCTION):
        def predict():
            scores = self._score_pairs_sync(instruction, [(query, doc) for doc in contexts])
            return [{"index": i, "score": score} for i, score in enumerate(scores)]

        return await self.model_thread(predict)

    async def score_entailment(self, pairs: list[tuple[str, str]]) -> list[float]:
        """对 (待核验陈述, 所引原文证据) 批量执行本地零成本语义蕴含打分，返回 [0, 1] 支持概率。"""
        if not pairs:
            return []

        def predict():
            return self._score_pairs_sync(ENTAILMENT_INSTRUCTION, pairs)

        return await self.model_thread(predict)

    async def close(self):
        def release():
            self.model = self.tokenizer = None
            self._has_scored = False

        await self.model_thread(release)
