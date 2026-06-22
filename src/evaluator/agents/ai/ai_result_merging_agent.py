"""AI 结果合并 Agent - 合并 batch 输出，提取摘要卡片"""
import re
from typing import Any, Dict, List, Optional

from evaluator.agents.base_agent import BaseAgent, AgentMeta


def _extract_section(content: str, title: str) -> str:
    """从 markdown 内容中提取指定标题的章节内容"""
    lines = content.split("\n")
    result = []
    in_section = False
    for line in lines:
        # Match the title as a section header
        if re.match(rf"^#+\s*{re.escape(title)}", line):
            in_section = True
            continue
        if in_section:
            # Stop at next same-or-higher-level header
            if re.match(r"^#{1,3}\s+", line) and not re.match(rf"^#+\s*{re.escape(title)}", line):
                break
            result.append(line)
    return "\n".join(result).strip()


def _extract_issues(content: str) -> List[Dict[str, str]]:
    """提取问题点列表"""
    issues_text = _extract_section(content, "问题点")
    if not issues_text or "无明显问题" in issues_text:
        return []

    issues = []
    for line in issues_text.split("\n"):
        line = line.strip()
        if line.startswith("- **"):
            line_upper = line.upper()
            if "[CRITICAL]" in line_upper:
                severity = "critical"
            elif "[MAJOR]" in line_upper:
                severity = "major"
            elif "[MINOR]" in line_upper:
                severity = "minor"
            else:
                severity = "minor"  # 未知级别 fallback 到 minor
            # Extract description
            desc = re.sub(r"^\s*-\s*\*\*\[?\w+\]?\*\*\s*", "", line)
            if desc:
                issues.append({"severity": severity, "description": desc})

    return issues


def _extract_evidence(content: str) -> List[str]:
    """提取证据列表"""
    evidence_text = _extract_section(content, "证据")
    if not evidence_text:
        return []
    evidence = []
    for line in evidence_text.split("\n"):
        line = line.strip()
        if line.startswith("- ") or line.startswith("* "):
            evidence.append(line.lstrip("-* ").strip())
        elif line.startswith("`") or line.startswith("."):
            evidence.append(line)
    return evidence


class AIResultMergingAgent(BaseAgent):
    """AI 结果合并 Agent

    职责：合并 batch 输出，提取摘要卡片 + 保留详细分析
    输入：ai_batch_outputs_data, ai_data
    输出：ai_assembled_data, ai_item_summary_cards

    去重原则（L4092 决策：spec 用 path 唯一标识，其他用 name）：
    - spec_doc：按 path 去重——不同目录下的同名规范文档（如 3 个 AGENTS.md）各自保留
    - 其他类型：按 name 去重——跨平台同名 skill（.claude/.codex 同名）合并为一份
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIResultMergingAgent",
            description="合并 batch 输出，提取摘要卡片",
            category="analysis",
            inputs=["ai_batch_outputs_data", "ai_data"],
            outputs=["ai_assembled_data", "ai_item_summary_cards"],
            dependencies=["AILLMInvocationAgent"],
        )

    @staticmethod
    def _norm_name(n: str) -> str:
        """规范化名称：去除文件后缀

        ai_data_extractor 用含后缀的 name（AGENTS.md），LLM 输出的 ## 标题通常不含后缀，
        规范化后两者可匹配。
        """
        return re.sub(r"\.(md|yaml|yml|json|toml)$", "", n or "", flags=re.IGNORECASE).strip()

    @staticmethod
    def _dedup_key(item: Dict[str, Any]) -> str:
        """生成去重 key（兼作 detailed_analyses 的存储 key）

        - spec_doc → path（不同目录的同名规范文档各自独立）
        - 其他 → 规范化 name（跨平台同名 skill 合并）
        """
        if item.get("type") == "spec_doc":
            return item.get("path") or item.get("name", "")
        return AIResultMergingAgent._norm_name(item.get("name", ""))

    @staticmethod
    def _strip_preamble(response: str) -> str:
        """剥除 LLM 前言（'I now have sufficient context...' 等），从第一个 ## 标题开始

        单 item batch 的响应整体就是该 item 的分析（前言 + '## {name}' + 正文），
        剥到首个 ## 即得到与 _split_into_items 一致的内容格式，便于 _extract_section 解析。
        无 ## 标题时原样返回（兜底）。
        """
        m = re.search(r"^##\s+", response or "", re.MULTILINE)
        if m:
            return response[m.start():]
        return response or ""

    def _build_card(self, item: Dict[str, Any], content: str) -> Dict[str, Any]:
        """从 item 元信息 + 分析内容构建 summary card"""
        spec_sections = []
        for sec in ["架构设计约束", "特性设计", "工作流约束", "质量门禁"]:
            sec_content = _extract_section(content, sec)
            if sec_content:
                spec_sections.append(f"### {sec}\n{sec_content}")
        spec_detail = "\n\n".join(spec_sections) if spec_sections else ""

        return {
            "name": item.get("name", ""),
            "type": item.get("type", "agent"),
            "path": item.get("path", ""),
            "responsibility": _extract_section(content, "职责") or _extract_section(content, "职责与适用范围"),
            "boundary": _extract_section(content, "边界"),
            "detail_markdown": _extract_section(content, "详细分析") or spec_detail,
            "call_relations": _extract_section(content, "调用关系"),
            "issues": _extract_issues(content),
            "evidence": _extract_evidence(content),
        }

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        batch_outputs = state.get("ai_batch_outputs_data") or {}
        ai_data = state.get("ai_data") or {}
        batches = batch_outputs.get("batches", [])
        items = ai_data.get("items", [])

        # 全量 item 的去重 key（用于 assembly 覆盖率分母）
        all_keys = {self._dedup_key(i) for i in items}

        summary_cards: List[Dict[str, Any]] = []
        detailed_analyses: Dict[str, str] = {}  # dedup_key -> content
        produced_keys = set()

        for batch in batches:
            if not (batch.get("success") and batch.get("response")):
                continue
            batch_idx = batch.get("batch_index", batch.get("batch_id", "?"))
            response = batch.get("response", "")
            batch_items = batch.get("items") or []

            matched = 0
            skipped_dup: List[str] = []

            if len(batch_items) <= 1:
                # 单 item batch（本项目默认 max_items=1）：直接用 batch 自带的 item 定位，
                # 不再依赖解析 LLM 响应里的 ## 标题——避免同名 spec 互相覆盖。
                item = batch_items[0] if batch_items else None
                if item is None:
                    print(f"  [AIMerge] Batch {batch_idx}: 无 item 映射，跳过")
                    continue
                key = self._dedup_key(item)
                if key in produced_keys:
                    skipped_dup.append(item.get("name", "?"))
                else:
                    content = self._strip_preamble(response)
                    detailed_analyses[key] = content
                    produced_keys.add(key)
                    summary_cards.append(self._build_card(item, content))
                    matched += 1
            else:
                # 多 item batch：按 ## 标题拆分后，用 batch_items 的 name 匹配回对应 item
                norm_to_item = {self._norm_name(i.get("name", "")): i for i in batch_items}
                sections = self._split_into_items(response, batch_idx)
                for sec_name, content in sections.items():
                    item = norm_to_item.get(sec_name)
                    if item is None:
                        continue
                    key = self._dedup_key(item)
                    if key in produced_keys:
                        skipped_dup.append(item.get("name", "?"))
                        continue
                    detailed_analyses[key] = content
                    produced_keys.add(key)
                    summary_cards.append(self._build_card(item, content))
                    matched += 1

            msg = f"  [AIMerge] Batch {batch_idx}: 解析 {len(batch_items)} 个, 匹配 {matched} 个"
            if skipped_dup:
                msg += f", 同名重复跳过: {skipped_dup[:3]}"
            print(msg)

        total_keys = len(all_keys) if all_keys else 1
        assembled = {
            "assembly_status": "complete" if len(detailed_analyses) >= total_keys * 0.8 else "incomplete",
            "total_items": total_keys,
            "analyzed_items": len(detailed_analyses),
            "detailed_analyses": detailed_analyses,
            "summary_cards": summary_cards,
            "tool_stats": batch_outputs.get("diagnostics", []),
        }

        print(f"  [AIMerge] 合并完成: {len(detailed_analyses)}/{total_keys} items")

        return {
            **state,
            "ai_assembled_data": assembled,
            "ai_item_summary_cards": summary_cards,
        }

    def _split_into_items(self, response: str, batch_idx: int = -1) -> Dict[str, str]:
        """将 batch 响应按 ## {item_name} 分割（仅多 item batch 使用）"""
        items = {}
        # Split by ## headers
        sections = re.split(r"^##\s+(.+)$", response, flags=re.MULTILINE)

        # 诊断：打印响应前缀和分割结果
        preview = response[:120].replace("\n", "\\n")
        print(f"  [AIMerge] Batch {batch_idx} 响应前缀: {preview!r}")
        print(f"  [AIMerge] Batch {batch_idx} ## 分割段数: {len(sections)} (期望奇数, 含前言)")

        # sections[0] is preamble, then alternating: name, content
        for i in range(1, len(sections), 2):
            raw_name = sections[i].strip()
            # 规范化：去掉"（规范文档）"后缀和文件扩展名
            name = re.sub(r"[（(]\s*规范文档\s*[）)]", "", raw_name).strip()
            name = re.sub(r"\.(md|yaml|yml|json|toml)$", "", name, flags=re.IGNORECASE).strip()
            # 去掉类型标注后缀，如"（claude_skill）"、"（claude_agent）"等
            name = re.sub(r"[（(][^）)]*[）)]", "", name).strip()
            content = sections[i + 1].strip() if i + 1 < len(sections) else ""
            if name and content:
                items[name] = f"## {raw_name}\n{content}"
            elif name and not content:
                print(f"  [AIMerge] Batch {batch_idx} 跳过空内容: {raw_name!r}")

        return items
