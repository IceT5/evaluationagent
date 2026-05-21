"""CICD Final Summary 专用工具集 - 从 state 中间产物按需读取分析数据

工具从内存（state 字段）读取，不访问磁盘。
LLM 通过工具按需查询，避免将全部内容一次性塞入 prompt。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field


# ─── list_workflows_summary ───────────────────────────────────

class ListWorkflowsSummaryTool(BaseTool):
    """列出所有 workflow 的概览摘要（起点工具，必须首先调用）"""
    name: str = "list_workflows_summary"
    description: str = (
        "列出所有 workflow 的概览信息。"
        "返回每个 workflow 的 ID 和是否有 Tool Use 补证（has_phase_b）。"
        "has_phase_b 为 true 的 workflow 含有详细补证分析，建议用 get_workflow_detail 深挖。"
        "这是 summary 分析的起点，必须首先调用。"
    )
    args_schema: type[BaseModel] = BaseModel
    workflow_details_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self) -> str:
        entries = self.workflow_details_data.get("workflow_entries", {})
        if not entries:
            return json.dumps({"workflows": [], "total": 0}, ensure_ascii=False)

        cards = []
        for wf_id, entry in entries.items():
            detail_md = entry.get("detail_markdown", "")
            has_phase_b = "**补证内容（Tool Use）**" in detail_md
            cards.append({
                "workflow_id": wf_id,
                "has_phase_b": has_phase_b,
            })

        return json.dumps(
            {"workflows": cards, "total": len(cards)},
            ensure_ascii=False,
            indent=2,
        )


# ─── get_round_output ─────────────────────────────────────────

class GetRoundOutputInput(BaseModel):
    round_id: str = Field(description="round_0（项目概述）或 round_1（阶段划分分析）")


class GetRoundOutputTool(BaseTool):
    """读取多轮对话前置轮次的 LLM 输出文本"""
    name: str = "get_round_output"
    description: str = (
        "读取多轮对话前置轮次的输出文本。"
        "round_0：项目 CI/CD 全局概述（工具类型、触发方式、整体结构）。"
        "round_1：阶段划分分析（各阶段的详细说明）。"
        "评分 rationale 需要引用这些宏观信息时调用。"
    )
    args_schema: type[BaseModel] = GetRoundOutputInput
    cicd_rounds_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, round_id: str) -> str:
        for r in self.cicd_rounds_data.get("rounds", []):
            if r.get("round_id") == round_id:
                raw = r.get("raw_response", "")
                if raw:
                    return raw
                return f"round '{round_id}' 响应为空。"
        return f"未找到 round '{round_id}'。可用值：round_0、round_1。"


# ─── get_workflow_detail ──────────────────────────────────────

class GetWorkflowDetailInput(BaseModel):
    workflow_id: str = Field(description="要查询的 workflow 文件名，如 build.yml")


class GetWorkflowDetailTool(BaseTool):
    """读取某个 workflow 的完整详情（Phase A 静态分析 + Phase B 补证内容）"""
    name: str = "get_workflow_detail"
    description: str = (
        "读取某个 workflow 的完整分析详情，包含 Phase A 静态分析和 Phase B Tool Use 补证内容。"
        "先用 list_workflows_summary 确认 workflow_id，再用此工具深入读取。"
        "has_phase_b 为 true 的 workflow 必须查询，以获取补证发现的具体问题。"
    )
    args_schema: type[BaseModel] = GetWorkflowDetailInput
    workflow_details_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, workflow_id: str) -> str:
        entries = self.workflow_details_data.get("workflow_entries", {})
        entry = entries.get(workflow_id)
        if not entry:
            available = list(entries.keys())[:10]
            return (
                f"未找到 workflow '{workflow_id}'。"
                f"可用 workflow（前10个）：{available}"
            )
        detail = entry.get("detail_markdown", "")
        if not detail:
            return f"workflow '{workflow_id}' 的详情为空。"
        return detail


# ─── CICDSummaryToolkit ───────────────────────────────────────

class CICDSummaryToolkit:
    """CICD Final Summary 专用工具集，从 state 中间产物按需读取"""

    def __init__(
        self,
        workflow_details_data: Dict[str, Any],
        cicd_rounds_data: Dict[str, Any],
    ):
        self.workflow_details_data = workflow_details_data
        self.cicd_rounds_data = cicd_rounds_data

    def get_tools(self) -> List[BaseTool]:
        return [
            ListWorkflowsSummaryTool(
                workflow_details_data=self.workflow_details_data,
            ),
            GetRoundOutputTool(
                cicd_rounds_data=self.cicd_rounds_data,
            ),
            GetWorkflowDetailTool(
                workflow_details_data=self.workflow_details_data,
            ),
        ]
