"""Bounded Agentic GraphRAG Orchestrator (Anthropic Agentic Search + Tencent WeKnora ReAct style).

Plans and invokes strongly-typed read-only GraphRAG tools in parallel over up to `max_steps` iterations,
observing intermediate results (e.g. former-name resolution -> graph comparison -> hybrid program discovery)
before handing verified evidence to the Grounded Synthesis & Claim-Level Verification Funnel.
"""

import asyncio
import json
import re
import time

from fastapi import HTTPException

from app.providers.models import HTTPModelProvider, provider_configs
from app.rag.contracts import Evidence
from app.rag.graph_ir import empty_subgraph
from app.rag.tools import GraphRAGToolbox, merge_subgraphs, openai_tool_definitions


def is_complex_compositional_query(query: str) -> bool:
    """识别需要动态规划的多意图/跨领域/倒装复合问题，路由至 Agentic GraphRAG 而非硬编码正则。"""
    signals = sum(
        [
            bool(re.search(r"前身|原名|曾用名|旧称|校史", query)),
            bool(re.search(r"对比|比较|共同|差异|区别", query)),
            bool(re.search(r"一分一段|同位次|位次|最低分|录取分数|分数", query)),
            bool(re.search(r"想学|感兴趣|就业|岗位|主干课程|培养内容|课程设置|哪些课程", query)),
            bool(re.search(r"办学特色|办学特点|办学定位|学校简介", query)),
            bool(re.search(r"统计|分布|汇总|概览", query)),
        ]
    )
    return signals >= 2


class AgenticGraphRAG:
    """有界 Plan-Execute-Observe 工具调用循环，确保成本、步数、超时与安全全部受控。"""

    def __init__(self, service):
        self.service = service
        self.toolbox = GraphRAGToolbox(service)

    async def run(
        self,
        query: str,
        user_scope: str,
        trace: dict,
        *,
        applied_memories: list[dict] | None = None,
        focus_entities: list[dict] | None = None,
        step_callback=None,
    ) -> tuple[list[Evidence], dict, list[dict], dict]:
        """执行最多 max_steps 步自主工具取证，返回 (evidence, merged_subgraph, entities, llm_usage)。"""
        config = provider_configs(self.service.s)[0]
        if not config.configured:
            raise HTTPException(503, "LLM 未配置，无法执行 Agentic 规划")

        tools = openai_tool_definitions()
        mem_lines = ""
        if applied_memories:
            mem_lines = "\n用户长期记忆偏好（若问题省略省份/科类/分数/兴趣，可结合参考）：" + "；".join(
                f"{m.get('display_label') or m.get('fact_key')}={m.get('fact_value')}" for m in applied_memories
            )
        focus_lines = ""
        if focus_entities:
            focus_lines = "\n当前会话活跃实体：" + "、".join(
                f"{e['name']}({e['type']})" for e in focus_entities[:4]
            )

        messages: list[dict] = [
            {
                "role": "system",
                "content": (
                    "你是 EduGraph 的 Agentic GraphRAG 规划器。你的任务是通过调用下方只读工具收集准确、完整的高校/专业/录取/校史证据。\n"
                    "规划原则：\n"
                    "1. 遇到简称或曾用名（如“华南工学院”“交大”“江西冶金学院”），第一步先调 resolve_entities 确认现校名与 entity_id。\n"
                    "2. 同一轮可并行调用多个无依赖工具；拿到第一步的 entity_id 后再进行第二跳对比、专业培养或录取查证。\n"
                    "3. 涉及按课程/技能/岗位找专业，使用 discover_programs_by_goal（支持语义泛化）。\n"
                    "4. 涉及高校概况+本校某专业课程/培养（即使先问专业后问学校），调 search_school_evidence 并同时传入 school 与 major_name。\n"
                    "5. 严禁预测录取概率；当已收集到足以完整回答问题的证据时，直接停止调用工具并用一句话说明已收集完毕。"
                ),
            },
            {"role": "user", "content": f"用户问题：{query}{mem_lines}{focus_lines}"},
        ]

        evidence_by_id: dict[str, Evidence] = {}
        subgraph = empty_subgraph()
        entities_by_id: dict[str, dict] = {}
        agent_trace: list[dict] = []
        total_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        tool_call_count = 0
        max_steps = self.service.s.rag_agent_max_steps
        max_calls = self.service.s.rag_agent_max_tool_calls

        for step in range(1, max_steps + 1):
            if tool_call_count >= max_calls:
                break
            step_start = time.perf_counter()
            async with asyncio.timeout(max(25.0, self.service.s.provider_timeout_seconds + 5)):
                async with self.service.llm_gate:
                    if self.service.usage["calls"] >= self.service.s.rag_llm_call_budget:
                        raise HTTPException(429, "本进程 LLM 调用预算已耗尽")
                    self.service.usage["calls"] += 1
                    resp = await HTTPModelProvider(config, self.service.http).generate(
                        messages,
                        384,
                        {
                            "thinking": {"type": "disabled"},
                            "temperature": 0,
                            "tools": tools,
                            "tool_choice": "auto",
                        },
                    )
            u = resp.get("usage") or {}
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                total_usage[k] += int(u.get(k, 0))
                if k in self.service.usage:
                    self.service.usage[k] += int(u.get(k, 0))

            msg = resp["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                # 规划器认为证据已齐备
                agent_trace.append(
                    {
                        "step": step,
                        "action": "ready_to_synthesize",
                        "elapsed_ms": round((time.perf_counter() - step_start) * 1000, 1),
                        "evidence_total": len(evidence_by_id),
                    }
                )
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": msg.get("content") or "",
                    "tool_calls": tool_calls[: max_calls - tool_call_count],
                }
            )
            chosen_calls = tool_calls[: max_calls - tool_call_count]

            async def _run_one(tc: dict):
                fn = tc["function"]
                name = fn["name"]
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                result = await self.toolbox.execute(name, args, trace, user_scope)
                return tc["id"], name, args, result

            # 同一步多个工具调用并行执行（Anthropic Multi-Tool Parallelism）
            results = await asyncio.gather(*(_run_one(tc) for tc in chosen_calls))

            for tc_id, name, args, result in results:
                tool_call_count += 1
                added = 0
                for ev in result.get("evidence") or []:
                    if ev.evidence_id not in evidence_by_id:
                        evidence_by_id[ev.evidence_id] = ev
                        added += 1
                if result.get("subgraph"):
                    subgraph = merge_subgraphs(subgraph, result["subgraph"])
                for ent in result.get("entities") or []:
                    if ent.get("entity_id"):
                        entities_by_id.setdefault(ent["entity_id"], ent)

                step_record = {
                    "step": step,
                    "tool": name,
                    "args": args,
                    "status": "ok" if result.get("ok") else "error",
                    "elapsed_ms": result.get("elapsed_ms", 0.0),
                    "evidence_added": added,
                }
                agent_trace.append(step_record)
                if step_callback is not None:
                    await step_callback(step_record)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": json.dumps(result.get("summary") or {}, ensure_ascii=False)[:2200],
                    }
                )

        trace["agent_trace"] = agent_trace
        trace["channels"].append("agentic_orchestrator")
        trace["subgraph"] = subgraph
        # 优先保留图谱/本校专业培养/发现/结构化证据，再补足通用文本片段至最多 8 条
        all_ev = list(evidence_by_id.values())
        priority = {"graph": 0, "structured": 1, "catalog_passage": 2, "text": 3, "derived_entity": 4}
        all_ev.sort(
            key=lambda e: (
                0 if (e.evidence_id.startswith("catalog-") and not e.evidence_id.startswith("catalog-v8-")) else priority.get(e.source_kind, 5),
                e.evidence_id,
            )
        )
        return all_ev[:8], subgraph, list(entities_by_id.values())[:6], total_usage
