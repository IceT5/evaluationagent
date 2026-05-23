"""CICD 脚本章节整理专用工具集

LLM 通过工具按需读取关键配置条目、脚本调用关系、配置优化建议，
避免将全部内容一次性塞入 prompt。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field


# ─── get_analyzed_scripts ─────────────────────────────────────

class GetAnalyzedScriptsTool(BaseTool):
    """获取已在 workflow detail 章节深度分析过的脚本列表（起点工具，必须首先调用）"""
    name: str = "get_analyzed_scripts"
    description: str = (
        "获取已在报告前面章节（各阶段详情）深度分析过的脚本列表。"
        "这些脚本的功能、参数、调用关系已在前文详细说明，"
        "关键配置表格中出现的同名脚本可以省略，避免重复。"
        "必须首先调用此工具。"
    )
    args_schema: type[BaseModel] = BaseModel
    workflow_details_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self) -> str:
        analyzed: set = set()
        for wf_name, entry in self.workflow_details_data.get("workflow_entries", {}).items():
            detail = entry.get("detail_markdown", "")
            for m in re.finditer(r'([\w_-]+\.(?:py|sh|groovy))\b', detail):
                analyzed.add(m.group(1))
        result = sorted(analyzed)
        return json.dumps(
            {"analyzed_scripts": result, "total": len(result)},
            ensure_ascii=False,
            indent=2,
        )


# ─── read_key_config_entries ──────────────────────────────────

class ReadKeyConfigEntriesInput(BaseModel):
    start_index: int = Field(description="起始索引（从 0 开始）")
    count: int = Field(description="读取条目数（建议每次 20-30）")


class ReadKeyConfigEntriesTool(BaseTool):
    """分页读取关键配置表格条目"""
    name: str = "read_key_config_entries"
    description: str = (
        "分页读取关键配置表格条目。"
        "每次返回指定范围的条目，包含文件路径、作用说明、规模。"
        "先用 get_analyzed_scripts 了解已分析脚本，再读取表格判断哪些值得保留。"
        "通过多次调用可读取全部条目（total 字段显示总数）。"
    )
    args_schema: type[BaseModel] = ReadKeyConfigEntriesInput
    config_entries: List[Dict[str, str]] = Field(default_factory=list)

    def _run(self, start_index: int, count: int) -> str:
        total = len(self.config_entries)
        end = min(start_index + count, total)
        selected = self.config_entries[start_index:end]
        return json.dumps(
            {
                "entries": selected,
                "start_index": start_index,
                "end_index": end,
                "total": total,
                "has_more": end < total,
            },
            ensure_ascii=False,
            indent=2,
        )


# ─── read_call_relations ──────────────────────────────────────

class ReadCallRelationsInput(BaseModel):
    batch_index: int = Field(description="批次索引（从 0 开始）")


class ReadCallRelationsTool(BaseTool):
    """读取某批次的脚本调用关系内容"""
    name: str = "read_call_relations"
    description: str = (
        "读取某批次的脚本调用关系内容。"
        "需要读取所有批次（batch_index 从 0 到 total_batches-1）后合并去重。"
        "total_batches 字段显示总批次数。"
    )
    args_schema: type[BaseModel] = ReadCallRelationsInput
    call_relation_subsections: List[str] = Field(default_factory=list)

    def _run(self, batch_index: int) -> str:
        total = len(self.call_relation_subsections)
        if total == 0:
            return json.dumps({"content": "", "total_batches": 0}, ensure_ascii=False)
        if batch_index >= total:
            return json.dumps(
                {"error": f"批次索引 {batch_index} 超出范围，共 {total} 个批次"},
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "content": self.call_relation_subsections[batch_index],
                "batch_index": batch_index,
                "total_batches": total,
            },
            ensure_ascii=False,
            indent=2,
        )


# ─── read_optimizations ───────────────────────────────────────

class ReadOptimizationsInput(BaseModel):
    batch_index: int = Field(description="批次索引（从 0 开始）")


class ReadOptimizationsTool(BaseTool):
    """读取某批次的配置优化建议内容"""
    name: str = "read_optimizations"
    description: str = (
        "读取某批次的配置优化建议内容。"
        "需要读取所有批次（batch_index 从 0 到 total_batches-1）后合并去重。"
        "total_batches 字段显示总批次数。"
    )
    args_schema: type[BaseModel] = ReadOptimizationsInput
    optimization_subsections: List[str] = Field(default_factory=list)

    def _run(self, batch_index: int) -> str:
        total = len(self.optimization_subsections)
        if total == 0:
            return json.dumps({"content": "", "total_batches": 0}, ensure_ascii=False)
        if batch_index >= total:
            return json.dumps(
                {"error": f"批次索引 {batch_index} 超出范围，共 {total} 个批次"},
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "content": self.optimization_subsections[batch_index],
                "batch_index": batch_index,
                "total_batches": total,
            },
            ensure_ascii=False,
            indent=2,
        )


# ─── CICDScriptsToolkit ───────────────────────────────────────

class CICDScriptsToolkit:
    """CICD 脚本章节整理专用工具集"""

    def __init__(
        self,
        workflow_details_data: Dict[str, Any],
        config_entries: List[Dict[str, str]],
        call_relation_subsections: List[str],
        optimization_subsections: List[str],
    ):
        self.workflow_details_data = workflow_details_data
        self.config_entries = config_entries
        self.call_relation_subsections = call_relation_subsections
        self.optimization_subsections = optimization_subsections

    def get_tools(self) -> List[BaseTool]:
        return [
            GetAnalyzedScriptsTool(
                workflow_details_data=self.workflow_details_data,
            ),
            ReadKeyConfigEntriesTool(
                config_entries=self.config_entries,
            ),
            ReadCallRelationsTool(
                call_relation_subsections=self.call_relation_subsections,
            ),
            ReadOptimizationsTool(
                optimization_subsections=self.optimization_subsections,
            ),
        ]
