"""Final Summary 专用工具集 - 从 state 中间产物按需读取分析数据

工具从内存（state 字段）读取，不访问磁盘。
LLM 通过工具按需查询，避免将全部内容一次性塞入 prompt 导致超时。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field


# ─── list_items_summary ───────────────────────────────────────

class ListItemsSummaryInput(BaseModel):
    item_type: Optional[str] = Field(
        default=None,
        description="过滤类型：claude_agent/claude_skill/codex_agent/spec_doc，null 返回全部"
    )


class ListItemsSummaryTool(BaseTool):
    """列出所有 items 的职责和问题摘要（轻量，不含详细分析全文）"""
    name: str = "list_items_summary"
    description: str = (
        "列出所有 items 的职责摘要和问题数量。"
        "可按类型过滤：claude_agent/claude_skill/codex_agent/spec_doc。"
        "返回轻量摘要，如需某 item 详情请用 get_item_analysis。"
    )
    args_schema: type[BaseModel] = ListItemsSummaryInput
    summary_cards: List[Dict[str, Any]] = Field(default_factory=list)
    ai_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, item_type: Optional[str] = None) -> List[Dict[str, Any]]:
        if item_type in (None, "null", ""):
            item_type = None
        items = self.ai_data.get("items", [])
        type_map = {i["name"]: i.get("type", "") for i in items}
        card_map = {c["name"]: c for c in self.summary_cards}

        # 统计每个 item 被调用的次数（incoming）
        all_pairs = self.ai_data.get("relationships", {}).get("all_pairs", [])
        incoming_count: Dict[str, int] = {}
        for pair in all_pairs:
            tgt = pair.get("to", "")
            if tgt:
                incoming_count[tgt] = incoming_count.get(tgt, 0) + 1

        result = []
        for name, itype in type_map.items():
            if item_type and itype != item_type:
                continue
            card = card_map.get(name, {})
            issues = card.get("issues", [])
            result.append({
                "name": name,
                "type": itype,
                "responsibility": card.get("responsibility", ""),
                "boundary": card.get("boundary", ""),
                "issues_count": len(issues),
                "issues": [f"[{i.get('severity','?').upper()}] {i.get('description','')}" for i in issues[:3]],
                "incoming_calls": incoming_count.get(name, 0),  # 被多少个 item 调用
            })
        return result


# ─── get_item_analysis ────────────────────────────────────────

class GetItemAnalysisInput(BaseModel):
    item_name: str = Field(description="要查询的 item 名称")


class GetItemAnalysisTool(BaseTool):
    """读取某个 item 的完整分析文本（详细分析、调用关系、问题点、证据等）"""
    name: str = "get_item_analysis"
    description: str = (
        "读取某个 item 的完整分析文本，包含详细分析、调用关系、问题点、证据。"
        "先用 list_items_summary 找到目标 item 名称，再用此工具深入读取。"
    )
    args_schema: type[BaseModel] = GetItemAnalysisInput
    detailed_analyses: Dict[str, str] = Field(default_factory=dict)

    def _run(self, item_name: str) -> str:
        text = self.detailed_analyses.get(item_name, "")
        if not text:
            return f"未找到 item '{item_name}' 的分析数据。请用 list_items_summary 确认正确的 item 名称。"
        return text


# ─── get_domain_mapping ───────────────────────────────────────

class GetDomainMappingTool(BaseTool):
    """读取功能域划分（domains + cross_domain_links）"""
    name: str = "get_domain_mapping"
    description: str = "读取功能域划分结构，包含各域包含的 items 和跨域调用关系。"
    args_schema: type[BaseModel] = BaseModel
    domain_mapping: Dict[str, Any] = Field(default_factory=dict)

    def _run(self) -> str:
        if not self.domain_mapping:
            return "未找到域划分数据。"
        return json.dumps(self.domain_mapping, ensure_ascii=False, indent=2)


# ─── get_round_output ─────────────────────────────────────────

class GetRoundOutputInput(BaseModel):
    round_id: str = Field(description="round_0（全局概览）或 round_1（功能域划分分析）")


class GetRoundOutputTool(BaseTool):
    """读取 Round 0 或 Round 1 的 LLM 分析输出文本"""
    name: str = "get_round_output"
    description: str = (
        "读取前置分析轮次的输出文本。"
        "round_0：项目 AI 工具化全局概览（工具类型、孤立 items、初步风险）。"
        "round_1：功能域划分分析（各域的展开说明）。"
    )
    args_schema: type[BaseModel] = GetRoundOutputInput
    rounds_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, round_id: str) -> str:
        for r in self.rounds_data.get("rounds", []):
            if r.get("round_id") == round_id:
                return r.get("response", f"round '{round_id}' 响应为空。")
        return f"未找到 round '{round_id}'。可用值：round_0、round_1。"


# ─── get_structural_features ──────────────────────────────────

class GetStructuralFeaturesTool(BaseTool):
    """读取结构特征：孤立 items、循环依赖、统计数据"""
    name: str = "get_structural_features"
    description: str = (
        "读取项目的结构特征：孤立 items（无调用关系）、循环依赖、"
        "总 items 数、总关系数。"
    )
    args_schema: type[BaseModel] = BaseModel
    structural_features: Dict[str, Any] = Field(default_factory=dict)

    def _run(self) -> str:
        if not self.structural_features:
            return "未找到结构特征数据。"
        return json.dumps(self.structural_features, ensure_ascii=False, indent=2)


# ─── get_spec_analysis ────────────────────────────────────────

class GetSpecAnalysisTool(BaseTool):
    """读取所有规范文档（AGENTS.md、CLAUDE.md 等）的分析结论"""
    name: str = "get_spec_analysis"
    description: str = (
        "读取 AGENTS.md、CLAUDE.md 等规范文档的完整分析，"
        "包含架构约束、工作流约束、质量门禁等内容。"
    )
    args_schema: type[BaseModel] = BaseModel
    spec_analyses: Dict[str, str] = Field(default_factory=dict)

    def _run(self) -> str:
        if not self.spec_analyses:
            return "未找到规范文档分析数据。"
        parts = []
        for name, text in self.spec_analyses.items():
            parts.append(f"## {name}\n\n{text}")
        return "\n\n---\n\n".join(parts)


# ─── AISummaryToolkit ─────────────────────────────────────────

class AISummaryToolkit:
    """Final Summary 专用工具集，从 state 中间产物按需读取"""

    def __init__(
        self,
        assembled_data: Dict[str, Any],
        summary_cards: List[Dict[str, Any]],
        domain_mapping: Dict[str, Any],
        rounds_data: Dict[str, Any],
        structural_features: Dict[str, Any],
        ai_data: Dict[str, Any],
    ):
        self.assembled_data = assembled_data
        self.summary_cards = summary_cards
        self.domain_mapping = domain_mapping
        self.rounds_data = rounds_data
        self.structural_features = structural_features
        self.ai_data = ai_data

        # 提取 spec_doc 的详细分析（按 path 建 key，避免不同目录的同名规范文档被合并）
        detailed = assembled_data.get("detailed_analyses", {})
        self._spec_analyses = {
            (i.get("path") or i.get("name", "")): detailed[i.get("path") or i.get("name", "")]
            for i in ai_data.get("items", [])
            if i.get("type") == "spec_doc" and (i.get("path") or i.get("name", "")) in detailed
        }

    def get_tools(self) -> List[BaseTool]:
        return [
            ListItemsSummaryTool(
                summary_cards=self.summary_cards,
                ai_data=self.ai_data,
            ),
            GetItemAnalysisTool(
                detailed_analyses=self.assembled_data.get("detailed_analyses", {}),
            ),
            GetDomainMappingTool(
                domain_mapping=self.domain_mapping,
            ),
            GetRoundOutputTool(
                rounds_data=self.rounds_data,
            ),
            GetStructuralFeaturesTool(
                structural_features=self.structural_features,
            ),
            GetSpecAnalysisTool(
                spec_analyses=self._spec_analyses,
            ),
        ]
