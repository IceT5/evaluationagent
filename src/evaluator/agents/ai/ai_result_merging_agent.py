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

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        batch_outputs = state.get("ai_batch_outputs_data") or {}
        ai_data = state.get("ai_data") or {}

        # Collect all successful batch responses
        all_responses = []
        for batch_idx, batch in enumerate(batch_outputs.get("batches", [])):
            if batch.get("success") and batch.get("response"):
                all_responses.append((batch_idx, batch["response"]))

        # Extract per-item analyses
        items = ai_data.get("items", [])

        # 构建 normalized→original 名称映射，兼容 spec_doc 的 .md 后缀
        # (ai_data_extractor 使用 doc.name，含后缀；_split_into_items 规范化会去掉后缀)
        def _norm_name(n):
            return re.sub(r"\.(md|yaml|yml|json|toml)$", "", n, flags=re.IGNORECASE).strip()

        item_name_map = {_norm_name(i["name"]): i["name"] for i in items}
        item_type_map = {_norm_name(i["name"]): i.get("type", "agent") for i in items}
        item_names = set(item_name_map.keys())

        summary_cards = []
        detailed_analyses = {}

        for batch_idx, response in all_responses:
            # Parse items from batch response
            # Items are separated by ## {item_name} headers
            item_sections = self._split_into_items(response, batch_idx)

            matched = 0
            skipped_mismatch = []
            for item_name, content in item_sections.items():
                if item_name not in item_names:
                    skipped_mismatch.append(item_name)
                    continue
                original_name = item_name_map[item_name]  # 恢复原始名称（含 .md 后缀）
                if original_name in detailed_analyses:
                    continue  # Skip duplicates

                detailed_analyses[original_name] = content
                matched += 1

                # Extract summary card
                # spec_doc has sections: 职责与适用范围 / 架构设计约束 / 特性设计 / 工作流约束 / 质量门禁
                # normal item has sections: 职责 / 边界 / 详细分析 / 调用关系 / 问题点 / 证据
                spec_sections = []
                for sec in ["架构设计约束", "特性设计", "工作流约束", "质量门禁"]:
                    sec_content = _extract_section(content, sec)
                    if sec_content:
                        spec_sections.append(f"### {sec}\n{sec_content}")
                spec_detail = "\n\n".join(spec_sections) if spec_sections else ""

                card = {
                    "name": original_name,
                    "type": item_type_map.get(item_name, "agent"),
                    "responsibility": _extract_section(content, "职责") or _extract_section(content, "职责与适用范围"),
                    "boundary": _extract_section(content, "边界"),
                    "detail_markdown": _extract_section(content, "详细分析") or spec_detail,
                    "call_relations": _extract_section(content, "调用关系"),
                    "issues": _extract_issues(content),
                    "evidence": _extract_evidence(content),
                }
                summary_cards.append(card)

            print(f"  [AIMerge] Batch {batch_idx}: 解析 {len(item_sections)} 个, 匹配 {matched} 个"
                  + (f", 名称不匹配跳过: {skipped_mismatch[:3]}" if skipped_mismatch else ""))

        # Build assembled data
        assembled = {
            "assembly_status": "complete" if len(detailed_analyses) >= len(item_names) * 0.8 else "incomplete",
            "total_items": len(item_names),
            "analyzed_items": len(detailed_analyses),
            "detailed_analyses": detailed_analyses,
            "summary_cards": summary_cards,
            "tool_stats": batch_outputs.get("diagnostics", []),
        }

        print(f"  [AIMerge] 合并完成: {len(detailed_analyses)}/{len(item_names)} items")

        return {
            **state,
            "ai_assembled_data": assembled,
            "ai_item_summary_cards": summary_cards,
        }

    def _split_into_items(self, response: str, batch_idx: int = -1) -> Dict[str, str]:
        """将 batch 响应按 ## {item_name} 分割"""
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
