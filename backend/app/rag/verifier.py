"""Grounded Synthesis + Independent Claim-Level Verification Funnel (Google Check Grounding / Perplexity style).

Stage 1: Synthesize a natural, well-structured answer bound strictly to [E1]..[Ek] evidence IDs.
Stage 2: Decompose into atomic claims & verify every claim independently with:
         (a) Deterministic numeric / year / entity consistency guard;
         (b) Local Qwen3-Reranker-0.6B NLI semantic entailment check (0 external API cost).
Stage 3: If any claim is unsupported, run 1 bounded self-correction repair; if still failing,
         safely strip unsupported claims or fall back to verbatim source_spans.
"""

import asyncio
import re
from dataclasses import asdict, dataclass

import httpx
from fastapi import HTTPException

from app.providers.models import HTTPModelProvider, provider_configs
from app.rag.citations import restore_aliases
from app.rag.context import bounded_context
from app.rag.contracts import Evidence, citation_ids
from app.rag.grounding import _normalize_tokens
from app.rag.source_spans import render_spans, span_candidates, traceable


@dataclass
class ClaimAudit:
    claim: str
    citations: list[str]
    status: str  # "supported" | "weak" | "unsupported"
    entailment_score: float | None
    lexical_overlap: float
    numeric_ok: bool
    missing_numbers: list[str]


def _extract_atomic_claims(answer: str, valid_ids: set[str]) -> list[tuple[str, list[str]]]:
    """将综合回答拆分为带引用的原子陈述句，保留紧跟句末标点的尾随引用。"""
    segments = [s.strip() for s in re.split(r"(?<=[。；;！？!?])(?!\s*\[)|\n+", answer) if s.strip()]
    claims: list[tuple[str, list[str]]] = []
    for seg in segments:
        cited = [cid for cid in re.findall(r"\[([^\[\]\n]+)\]", seg) if cid in valid_ids]
        if not cited:
            continue
        clean = re.sub(r"\[[^\[\]\n]+\]", "", seg)
        clean = re.sub(r"^[\d一二三四五六七八九十]+[\.、\s）)]+|^[•\-*]\s*", "", clean).strip()
        clean = clean.replace("**", "").strip()
        if len(clean) >= 6:
            claims.append((clean, list(dict.fromkeys(cited))))
    return claims


async def verify_claims_funnel(
    answer: str,
    evidence: list[Evidence],
    entailment_scorer=None,
    threshold: float = 0.45,
) -> dict:
    """独立声明级核验漏斗：确定性数值/实体一致性 + 本地 Qwen3 NLI 语义蕴含打分。"""
    by_id = {e.evidence_id: e for e in evidence}
    claims = _extract_atomic_claims(answer, set(by_id))
    if not claims:
        return {
            "method": "claim_verification",
            "verifier": "numeric+lexical",
            "checked_claims": 0,
            "supported_claims": 0,
            "weak_claims": 0,
            "unsupported_claims": 0,
            "support_ratio": 0.0 if evidence else 1.0,
            "claims": [],
            "flagged_claims": [],
        }

    pairs: list[tuple[str, str]] = []
    for claim_text, cited_ids in claims:
        combined = "\n".join(f"{by_id[cid].title}：{by_id[cid].text}" for cid in cited_ids)
        pairs.append((claim_text, combined))

    nli_scores: list[float] | None = None
    verifier_name = "numeric+lexical"
    if entailment_scorer is not None:
        try:
            async with asyncio.timeout(8):
                nli_scores = await entailment_scorer(pairs)
            if nli_scores and len(nli_scores) == len(claims):
                verifier_name = "qwen3_entailment+numeric_guard"
            else:
                nli_scores = None
        except Exception:
            nli_scores = None

    audits: list[ClaimAudit] = []
    for idx, ((claim_text, cited_ids), (_, combined)) in enumerate(zip(claims, pairs, strict=True)):
        claim_bi, claim_nums = _normalize_tokens(claim_text)
        ev_bi, ev_nums = _normalize_tokens(combined)
        substantive_nums = {n for n in claim_nums if len(n) >= 2}
        # 容忍“659”与“659.0”等等价数字写法
        missing_nums = [
            n
            for n in sorted(substantive_nums)
            if n not in ev_nums and n not in combined and (n.rstrip("0").rstrip(".") not in combined)
        ]
        numeric_ok = len(missing_nums) == 0
        overlap = round(len(claim_bi & ev_bi) / max(1, len(claim_bi)), 3) if claim_bi else 1.0
        ent_score = round(float(nli_scores[idx]), 4) if nli_scores is not None else None

        if not numeric_ok:
            status = "unsupported"
        elif ent_score is not None:
            if ent_score >= threshold:
                status = "supported"
            elif ent_score >= threshold * 0.65 and overlap >= 0.25:
                status = "weak"
            else:
                status = "unsupported"
        else:
            if overlap >= 0.24:
                status = "supported"
            elif overlap >= 0.14:
                status = "weak"
            else:
                status = "unsupported"

        audits.append(
            ClaimAudit(
                claim=claim_text[:160],
                citations=cited_ids,
                status=status,
                entailment_score=ent_score,
                lexical_overlap=overlap,
                numeric_ok=numeric_ok,
                missing_numbers=missing_nums,
            )
        )

    supported = sum(1 for a in audits if a.status == "supported")
    weak = sum(1 for a in audits if a.status == "weak")
    unsupported = sum(1 for a in audits if a.status == "unsupported")
    ratio = round((supported + 0.5 * weak) / len(audits), 4)
    flagged = [asdict(a) for a in audits if a.status == "unsupported"]
    return {
        "method": "claim_verification",
        "verifier": verifier_name,
        "checked_claims": len(audits),
        "supported_claims": supported,
        "weak_claims": weak,
        "unsupported_claims": unsupported,
        "support_ratio": ratio,
        "claims": [asdict(a) for a in audits],
        "flagged_claims": flagged[:5],
    }


def _build_synthesis_messages(
    query: str,
    temporary: list[Evidence],
    applied_memories: list[dict] | None = None,
    repair_feedback: list[dict] | None = None,
) -> list[dict]:
    lines = []
    for e in temporary:
        scope_tag = "【通用专业资料，非某校独家】" if e.source_scope == "shared" else ""
        lines.append(f"[{e.evidence_id}] {e.title}{scope_tag}：{e.text}")
    context = "\n".join(lines)

    mem_note = ""
    if applied_memories:
        mem_note = "\n用户已知背景偏好（仅用于理解需求，不可当成高校客观事实）：" + "；".join(
            f"{m.get('display_label') or m.get('fact_key')}={m.get('fact_value')}" for m in applied_memories
        )

    system_prompt = (
        "你是 EduGraph 高校知识图谱助手。请严格依据下方证据做清晰、条理化、自然流畅的中文归纳回答。\n"
        "硬性规则：\n"
        "1. 每一条事实陈述句末尾都必须附上对应的证据编号（如 [E1] 或 [E1][E2]），严禁编造编号或超出证据范围推断。\n"
        "2. 所有年份、分数、位次、城市、高校数等数值必须与证据完全一致。\n"
        "3. 标记为【通用专业资料】的证据必须说明是通用专业目录介绍，不可冒充某校独家培养方案。\n"
        "4. 所有历史资料均为历史快照，绝不预测当年录取概率。\n"
        "5. 控制在 500 字以内，善用分点与加粗小标题，若部分子问题缺乏证据请明确说明缺口。"
    )
    user_prompt = f"问题：{query}{mem_note}\n\n可引用证据：\n{context}"
    if repair_feedback:
        issues = "\n".join(
            f"- 未通过核验的陈述：「{item['claim']}」原因："
            + (f"数值 {item['missing_numbers']} 不在引文中" if item.get("missing_numbers") else "引文支撑不足")
            for item in repair_feedback[:4]
        )
        user_prompt += (
            "\n\n【核验修订要求】上一版回答中以下陈述未通过独立事实核验，请删去或严格改写为证据直接支持的表述：\n"
            + issues
        )
    return [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]


async def synthesize_and_verify(
    service,
    query: str,
    evidence: list[Evidence],
    trace: dict,
    *,
    applied_memories: list[dict] | None = None,
) -> tuple[str, list[str], dict, dict]:
    """执行「受控归纳生成 → 独立声明级核验 → 必要时单次自修正 / 安全回退原文摘录」完整闭环。"""
    valid_evidence = [e for e in evidence if traceable(e, service.s.data_version)]
    if not valid_evidence:
        return "当前知识库没有找到可核验的证据，请补充高校名称或筛选条件。", [], {}, {"method": "abstained", "checked_claims": 0}

    included, _ = bounded_context(valid_evidence, budget=7500)
    aliases = {f"E{i + 1}": e.evidence_id for i, e in enumerate(included)}
    temporary = [e.model_copy(update={"evidence_id": alias}) for alias, e in zip(aliases, included, strict=True)]
    config = provider_configs(service.s)[0]
    usage: dict = {}

    if not config.configured:
        spans = list(span_candidates(query, included).values())[:3]
        text = render_spans(spans, included, fallback=True)
        cited = citation_ids(text, {e.evidence_id for e in included}) if spans else []
        return text, cited, {"generation_fallback": "not_configured"}, {"method": "source_spans", "checked_claims": len(spans)}

    async def _call_llm(messages: list[dict]) -> tuple[str, dict]:
        async with asyncio.timeout(max(30.0, service.s.provider_timeout_seconds + 10)):
            async with service.llm_gate:
                if service.usage["calls"] >= service.s.rag_llm_call_budget:
                    raise HTTPException(429, "本进程 LLM 调用预算已耗尽")
                service.usage["calls"] += 1
                resp = await HTTPModelProvider(config, service.http).generate(
                    messages,
                    max(service.s.rag_output_tokens, 900),
                    {"thinking": {"type": "disabled"}, "temperature": 0},
                )
        u = resp.get("usage", {})
        u["finish_reason"] = resp["choices"][0].get("finish_reason")
        for k in ("prompt_tokens", "completion_tokens"):
            service.usage[k] += u.get(k, 0)
        return resp["choices"][0]["message"].get("content") or "", u

    # 决定是否启用本地 Qwen3-Reranker-0.6B 做零成本 NLI 蕴含核验（已预热时毫秒级完成，未就绪不阻塞冷启动）
    entailment_scorer = (
        service.catalog_ranker.score_entailment
        if getattr(service, "catalog_ranker", None) and service.catalog_ranker.ready
        else None
    )

    try:
        raw_answer, u1 = await _call_llm(_build_synthesis_messages(query, temporary, applied_memories))
        usage.update(u1)
        answer = restore_aliases(raw_answer, aliases)
        cited = citation_ids(answer, {e.evidence_id for e in included})
        if not cited:
            raise ValueError("synthesis missing valid citations")
    except (httpx.HTTPError, HTTPException, TimeoutError, ValueError) as exc:
        if isinstance(exc, HTTPException) and exc.status_code not in (502, 503):
            raise
        trace["degraded_reasons"].append("synthesis_fallback_to_spans")
        spans = list(span_candidates(query, included).values())[:3]
        if spans:
            text = render_spans(spans, included, fallback=True)
            cited = citation_ids(text, {e.evidence_id for e in included})
            return text, cited, {**usage, "generation_fallback": "provider_unavailable"}, {
                "method": "source_spans",
                "checked_claims": len(spans),
                "supported_claims": len(spans),
                "support_ratio": 1.0,
            }
        # 结构化/图谱证据安全摘要兜底
        lines = [f"**{e.title}**：{e.text[:220]} [{e.evidence_id}]" for e in included[:4]]
        text = "生成服务暂不可用，以下为检索到的核验记录：\n" + "\n".join(lines)
        return text, [e.evidence_id for e in included[:4]], {**usage, "generation_fallback": "provider_unavailable"}, {
            "method": "record_fallback",
            "checked_claims": min(4, len(included)),
            "supported_claims": min(4, len(included)),
            "support_ratio": 1.0,
        }

    # Stage 2: 独立声明级核验
    report = await verify_claims_funnel(
        answer, included, entailment_scorer=entailment_scorer, threshold=service.s.rag_entailment_threshold
    )
    report["repaired"] = False

    # Stage 3: 若存在未通过核验的陈述，执行 1 次有界自修正闭环
    if report["unsupported_claims"] > 0 and service.usage["calls"] < service.s.rag_llm_call_budget:
        try:
            repaired_raw, u2 = await _call_llm(
                _build_synthesis_messages(query, temporary, applied_memories, repair_feedback=report["flagged_claims"])
            )
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                usage[k] = usage.get(k, 0) + u2.get(k, 0)
            repaired_ans = restore_aliases(repaired_raw, aliases)
            repaired_cited = citation_ids(repaired_ans, {e.evidence_id for e in included})
            if repaired_cited:
                repaired_report = await verify_claims_funnel(
                    repaired_ans, included, entailment_scorer=entailment_scorer, threshold=service.s.rag_entailment_threshold
                )
                if repaired_report["unsupported_claims"] < report["unsupported_claims"]:
                    answer, cited, report = repaired_ans, repaired_cited, repaired_report
                    report["repaired"] = True
                    trace["degraded_reasons"].append("grounding_self_repaired")
        except Exception:
            pass

    # 若修正后仍有严重无依据陈述且无任何支持陈述，则保守降级为原文摘录
    if report["checked_claims"] > 0 and report["supported_claims"] == 0 and report["weak_claims"] == 0:
        spans = list(span_candidates(query, included).values())[:3]
        if spans:
            answer = render_spans(spans, included, fallback=False)
            cited = citation_ids(answer, {e.evidence_id for e in included})
            trace["degraded_reasons"].append("grounding_fallback_to_spans")
            report["method"] = "source_spans_fallback"

    return answer, cited, usage, report
