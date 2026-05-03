"""CI/CD 分析工具集 - 用于 Tool Use 增量补证

设计原则：
- 静态 Prompt 主链不降级
- Tool 仅做增量深挖补证
- 现有工具语义保持不变
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Any, Optional

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field


class ListWorkflowsInput(BaseModel):
    """list_workflows 工具的输入参数"""
    pass


class ListWorkflowsTool(BaseTool):
    """列出所有 workflow"""
    name: str = "list_workflows"
    description: str = "列出项目中所有的 workflow 文件名"
    args_schema: type[BaseModel] = ListWorkflowsInput
    ci_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self) -> List[str]:
        workflows = self.ci_data.get("workflows", {})
        return list(workflows.keys())


class GetWorkflowDetailInput(BaseModel):
    """get_workflow_detail 工具的输入参数"""
    name: str = Field(description="Workflow 文件名（如 ci.yml）")
    detail_level: str = Field(
        default="summary",
        description="详细程度：'summary'（摘要）或 'full'（完整）"
    )


class GetWorkflowDetailTool(BaseTool):
    """获取单个 workflow 的详情（基于 ci_data）"""
    name: str = "get_workflow_detail"
    description: str = "获取指定 workflow 的详细信息，包括触发条件、Jobs、步骤等"
    args_schema: type[BaseModel] = GetWorkflowDetailInput
    ci_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, name: str, detail_level: str = "summary") -> Dict[str, Any]:
        workflow = self.ci_data.get("workflows", {}).get(name)
        if not workflow:
            return {"error": f"Workflow '{name}' not found"}

        if detail_level == "summary":
            return self._format_summary(workflow)
        return self._smart_truncate(workflow, max_size=100_000)

    def _format_summary(self, workflow: Dict[str, Any]) -> Dict[str, Any]:
        jobs = workflow.get("jobs", {}) or {}
        return {
            "name": workflow.get("name"),
            "path": workflow.get("path"),
            "triggers": workflow.get("triggers", []),
            "job_count": len(jobs),
            "job_names": list(jobs.keys()),
        }

    def _smart_truncate(self, workflow: Dict[str, Any], max_size: int) -> Dict[str, Any]:
        import json

        size = len(json.dumps(workflow, ensure_ascii=False))
        if size <= max_size:
            return workflow

        truncated = {
            "name": workflow.get("name"),
            "path": workflow.get("path"),
            "triggers": workflow.get("triggers"),
            "jobs": {},
            "metadata": workflow.get("metadata"),
            "truncated": True,
            "original_size": size,
        }

        for job_name, job_data in (workflow.get("jobs", {}) or {}).items():
            steps = (job_data or {}).get("steps", []) or []
            truncated["jobs"][job_name] = {
                "name": (job_data or {}).get("name"),
                "runs-on": (job_data or {}).get("runs-on"),
                "runs_on": (job_data or {}).get("runs_on"),
                "needs": (job_data or {}).get("needs"),
                "steps": steps[:20],
                "truncated": len(steps) > 20,
            }

        return truncated


class GetScriptContentInput(BaseModel):
    """get_script_content 工具的输入参数"""
    path: str = Field(description="脚本文件路径")
    detail_level: str = Field(
        default="summary",
        description="详细程度：'summary'（摘要）或 'full'（完整）"
    )


class GetScriptContentTool(BaseTool):
    """获取脚本内容（基于 ci_data）"""
    name: str = "get_script_content"
    description: str = "获取指定脚本的内容和元信息（基于 ci_data）"
    args_schema: type[BaseModel] = GetScriptContentInput
    ci_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, path: str, detail_level: str = "summary") -> Dict[str, Any]:
        scripts = self.ci_data.get("scripts", []) or []
        script = next((s for s in scripts if s.get("path") == path), None)
        if not script:
            return {"error": f"Script '{path}' not found"}

        if detail_level == "summary":
            return self._format_summary(script)
        return self._smart_truncate(script, max_size=50_000)

    def _format_summary(self, script: Dict[str, Any]) -> Dict[str, Any]:
        content = script.get("content", "") or ""
        return {
            "path": script.get("path"),
            "type": script.get("type"),
            "size": len(content),
            "called_by": script.get("called_by", []),
        }

    def _smart_truncate(self, script: Dict[str, Any], max_size: int) -> Dict[str, Any]:
        content = script.get("content", "") or ""
        if len(content) <= max_size:
            return script

        script_type = (script.get("type") or "").lower()
        if script_type in {"yaml", "yml", "json", "toml"}:
            return script

        truncated = dict(script)
        truncated["content"] = content[:max_size]
        truncated["truncated"] = True
        truncated["original_size"] = len(content)
        return truncated


class ReadScriptRawInput(BaseModel):
    """read_script_raw 工具输入"""
    path: str = Field(description="脚本相对路径（相对于项目根目录）")


class ReadScriptRawTool(BaseTool):
    """读取脚本原文（repo 实时读取）"""
    name: str = "read_script_raw"
    description: str = "按路径读取脚本原文，用于补齐 ci_data 缺失或截断内容"
    args_schema: type[BaseModel] = ReadScriptRawInput
    project_path: str = ""

    def _run(self, path: str) -> Dict[str, Any]:
        try:
            if not self.project_path:
                return {"error": "project_path is not set"}

            base = Path(self.project_path).resolve()
            normalized = str(path).replace("\\", "/")
            target = (base / normalized).resolve()

            if not str(target).startswith(str(base)):
                return {"error": f"Path '{path}' is outside project root"}

            if not target.exists() or not target.is_file():
                return {"error": f"File '{path}' not found"}

            if target.stat().st_size > 1024 * 1024:
                return {
                    "error": f"File '{path}' too large (>1MB)",
                    "path": path,
                    "size": target.stat().st_size,
                }

            content = target.read_text(encoding="utf-8", errors="ignore")
            return {
                "path": path,
                "size": len(content),
                "content": content,
            }
        except Exception as e:
            return {"error": f"read_script_raw failed: {e}", "path": path}


class GetCallGraphInput(BaseModel):
    """get_call_graph 工具的输入参数"""
    pass


class GetCallGraphTool(BaseTool):
    """获取调用关系图"""
    name: str = "get_call_graph"
    description: str = "获取 workflow 调用关系、job 依赖关系和 action 使用统计"
    args_schema: type[BaseModel] = GetCallGraphInput
    ci_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self) -> Dict[str, Any]:
        relationships = self.ci_data.get("relationships", {}) or {}
        return {
            "workflow_calls": relationships.get("workflow_calls", {}),
            "job_dependencies": relationships.get("job_dependencies", {}),
            "action_usages": relationships.get("action_usages", {}),
            # 兼容旧字段命名
            "script_calls": relationships.get("script_calls", {}),
            "action_usage": relationships.get("action_usage", {}),
        }


class SearchWorkflowsInput(BaseModel):
    """search_workflows 工具的输入参数"""
    pattern: str = Field(description="搜索模式（支持正则表达式）")
    field: str = Field(
        default="all",
        description="搜索字段：'trigger'（触发条件）、'job_name'（Job 名称）、'step'（步骤）、'all'（全部）"
    )


class SearchWorkflowsTool(BaseTool):
    """搜索 workflow"""
    name: str = "search_workflows"
    description: str = "根据模式搜索 workflow，支持按触发条件、Job 名称、步骤等字段搜索"
    args_schema: type[BaseModel] = SearchWorkflowsInput
    ci_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, pattern: str, field: str = "all") -> List[Dict[str, Any]]:
        import re

        workflows = self.ci_data.get("workflows", {}) or {}
        results: List[Dict[str, Any]] = []

        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error:
            return [{"error": f"Invalid regex pattern: {pattern}"}]

        for name, workflow in workflows.items():
            matches = []

            if field in {"trigger", "all"}:
                triggers = workflow.get("triggers", []) or []
                if any(regex.search(str(t)) for t in triggers):
                    matches.append("trigger")

            if field in {"job_name", "all"}:
                jobs = workflow.get("jobs", {}) or {}
                if any(regex.search(job_name) for job_name in jobs.keys()):
                    matches.append("job_name")

            if field in {"step", "all"}:
                for job in (workflow.get("jobs", {}) or {}).values():
                    for step in (job.get("steps", []) or []):
                        if regex.search(str(step)):
                            matches.append("step")
                            break
                    if "step" in matches:
                        break

            if matches:
                results.append({
                    "name": name,
                    "path": workflow.get("path"),
                    "matches": matches,
                })

        return results


class GetBatchWorkflowsInput(BaseModel):
    """get_batch_workflows 工具的输入参数"""
    names: List[str] = Field(description="Workflow 文件名列表")
    detail_level: str = Field(
        default="summary",
        description="详细程度：'summary'（摘要）或 'full'（完整）"
    )


class GetBatchWorkflowsTool(BaseTool):
    """批量获取多个 workflow 详情"""
    name: str = "get_batch_workflows"
    description: str = "批量获取多个 workflow 的详情，避免多次调用"
    args_schema: type[BaseModel] = GetBatchWorkflowsInput
    ci_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, names: List[str], detail_level: str = "summary") -> Dict[str, Any]:
        tool = GetWorkflowDetailTool(ci_data=self.ci_data)
        return {name: tool._run(name, detail_level) for name in names}


class ListCIConfigsInput(BaseModel):
    """list_ci_configs 工具输入"""
    system: Optional[str] = Field(
        default=None,
        description="可选：按系统过滤（如 circleci/gitlab_ci/azure_pipelines/jenkins）"
    )


class ListCIConfigsTool(BaseTool):
    """列出外部 CI 配置索引"""
    name: str = "list_ci_configs"
    description: str = "列出外部 CI 配置索引（system/path/size/has_parsed_data）"
    args_schema: type[BaseModel] = ListCIConfigsInput
    ci_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, system: Optional[str] = None) -> List[Dict[str, Any]]:
        configs = self.ci_data.get("other_ci_configs", []) or []
        result: List[Dict[str, Any]] = []
        target_system = (system or "").strip().lower()

        for cfg in configs:
            cfg_system = (cfg.get("system") or "").lower()
            if target_system and cfg_system != target_system:
                continue
            content = cfg.get("content", "") or ""
            result.append({
                "system": cfg.get("system"),
                "path": cfg.get("path"),
                "size": len(content),
                "has_parsed_data": bool(cfg.get("parsed_data")),
            })

        return result


class GetCIConfigDetailInput(BaseModel):
    """get_ci_config_detail 工具输入"""
    path: str = Field(description="外部 CI 配置路径")
    detail_level: str = Field(
        default="summary",
        description="详细程度：'summary'（摘要）或 'full'（完整）"
    )


class GetCIConfigDetailTool(BaseTool):
    """获取外部 CI 配置详情"""
    name: str = "get_ci_config_detail"
    description: str = "获取单个外部 CI 配置详情（content + parsed_data）"
    args_schema: type[BaseModel] = GetCIConfigDetailInput
    ci_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, path: str, detail_level: str = "summary") -> Dict[str, Any]:
        configs = self.ci_data.get("other_ci_configs", []) or []
        cfg = next((c for c in configs if c.get("path") == path), None)
        if not cfg:
            return {"error": f"CI config '{path}' not found"}

        content = cfg.get("content", "") or ""
        summary = {
            "system": cfg.get("system"),
            "path": cfg.get("path"),
            "size": len(content),
            "has_parsed_data": bool(cfg.get("parsed_data")),
            "parsed_keys": list((cfg.get("parsed_data") or {}).keys())[:30],
        }

        if detail_level == "summary":
            return summary

        return {
            **summary,
            "content": content,
            "parsed_data": cfg.get("parsed_data", {}),
        }


class GetScriptCallChainInput(BaseModel):
    """get_script_call_chain 工具输入"""
    entry: str = Field(description="入口脚本名（优先 script.name）或脚本路径")
    max_depth: int = Field(default=3, description="最大展开深度")
    direction: str = Field(default="downstream", description="方向：downstream/upstream")


class GetScriptCallChainTool(BaseTool):
    """获取脚本调用链"""
    name: str = "get_script_call_chain"
    description: str = "基于 script_call_graph 展开脚本多跳调用链"
    args_schema: type[BaseModel] = GetScriptCallChainInput
    ci_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, entry: str, max_depth: int = 3, direction: str = "downstream") -> Dict[str, Any]:
        max_depth = max(1, min(int(max_depth), 8))
        direction = (direction or "downstream").lower()

        graph = self.ci_data.get("script_call_graph", {}) or {}
        scripts = self.ci_data.get("scripts", []) or []

        name_by_path = {s.get("path"): s.get("name") for s in scripts if s.get("path") and s.get("name")}
        path_by_name = {s.get("name"): s.get("path") for s in scripts if s.get("path") and s.get("name")}

        node = entry
        if node not in graph and entry in name_by_path:
            node = name_by_path[entry]

        if direction == "upstream":
            reverse: Dict[str, List[str]] = {}
            for src, targets in graph.items():
                for t in targets or []:
                    reverse.setdefault(t, []).append(src)
            working_graph = reverse
        else:
            working_graph = graph

        visited = set()
        edges: List[Dict[str, str]] = []
        paths: List[List[str]] = []

        def dfs(cur: str, depth: int, chain: List[str]) -> None:
            visited.add(cur)
            if depth >= max_depth:
                paths.append(chain[:])
                return

            nxt = working_graph.get(cur, []) or []
            if not nxt:
                paths.append(chain[:])
                return

            for child in nxt:
                edges.append({"from": cur, "to": child})
                if child in chain:
                    paths.append(chain + [child])
                    continue
                dfs(child, depth + 1, chain + [child])

        if node:
            dfs(node, 0, [node])

        return {
            "entry": entry,
            "resolved_entry": node,
            "direction": direction,
            "max_depth": max_depth,
            "edges": edges,
            "paths": paths,
            "resolved_path": path_by_name.get(node),
        }


class CICDToolkit:
    """CI/CD 分析工具集"""

    def __init__(self, ci_data: Dict[str, Any], project_path: Optional[str] = None):
        self.ci_data = ci_data
        self.project_path = project_path or ci_data.get("repo_path") or ""

    def get_tools(self) -> List[BaseTool]:
        return [
            # 现有工具（语义保持）
            ListWorkflowsTool(ci_data=self.ci_data),
            GetWorkflowDetailTool(ci_data=self.ci_data),
            GetScriptContentTool(ci_data=self.ci_data),
            GetCallGraphTool(ci_data=self.ci_data),
            SearchWorkflowsTool(ci_data=self.ci_data),
            GetBatchWorkflowsTool(ci_data=self.ci_data),
            # 新增补位工具
            ReadScriptRawTool(project_path=self.project_path),
            ListCIConfigsTool(ci_data=self.ci_data),
            GetCIConfigDetailTool(ci_data=self.ci_data),
            GetScriptCallChainTool(ci_data=self.ci_data),
        ]
