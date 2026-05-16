"""AI 工程化分析工具集 - 用于 Tool Use 增量补证

设计原则：
- 静态 Prompt 主链不降级
- Tool 仅做增量深挖补证
- 对齐 CICD 的 Tool Use 架构
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Any, Optional

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field


class ListItemsInput(BaseModel):
    """list_items 工具的输入参数"""
    item_type: Optional[str] = Field(
        default=None,
        description="过滤类型：skill/agent/rule/command，null 返回全部"
    )


class ListItemsTool(BaseTool):
    """列出项目中所有 AI 相关 items"""
    name: str = "list_items"
    description: str = "列出项目中所有 AI 相关 items。可选过滤类型: skill/agent/rule/command。"
    args_schema: type[BaseModel] = ListItemsInput
    ai_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, item_type: Optional[str] = None) -> List[Dict[str, Any]]:
        if item_type in (None, "null", ""):
            item_type = None
        items = self.ai_data.get("items", [])
        if item_type:
            items = [i for i in items if i.get("type") == item_type]
        return [{"name": i.get("name"), "type": i.get("type"), "path": i.get("path")} for i in items]


class ListFilesInput(BaseModel):
    """list_files 工具的输入参数"""
    dir_path: str = Field(description="相对于项目根目录的目录路径")
    recursive: bool = Field(default=False, description="是否递归")


class ListFilesTool(BaseTool):
    """列出目录下的文件元信息"""
    name: str = "list_files"
    description: str = "列出目录下的文件元信息（不读内容）。"
    args_schema: type[BaseModel] = ListFilesInput
    project_path: str = Field(default="")

    def _run(self, dir_path: str, recursive: bool = False) -> List[Dict[str, str]]:
        import os
        full_path = Path(self.project_path) / dir_path
        if not full_path.exists():
            return []

        files = []
        if recursive:
            for root, _, filenames in os.walk(full_path):
                for filename in filenames:
                    file_path = Path(root) / filename
                    rel_path = file_path.relative_to(self.project_path)
                    files.append({"path": str(rel_path), "name": filename, "type": "file"})
        else:
            for item in sorted(full_path.iterdir()):
                rel_path = item.relative_to(self.project_path)
                if item.is_file():
                    files.append({"path": str(rel_path), "name": item.name, "type": "file"})
                elif item.is_dir():
                    files.append({"path": str(rel_path), "name": item.name, "type": "dir"})
        return files


class ReadFileInput(BaseModel):
    """read_file 工具的输入参数"""
    path: str = Field(description="相对于项目根目录的路径")
    start_line: Optional[int] = Field(default=None, description="起始行(1-indexed)")
    end_line: Optional[int] = Field(default=None, description="结束行(含)")
    max_chars: Optional[int] = Field(default=50000, description="最大返回字符数")


class ReadFileTool(BaseTool):
    """读取文件原始文本"""
    name: str = "read_file"
    description: str = "读取文件原始文本。支持分段读取。"
    args_schema: type[BaseModel] = ReadFileInput
    project_path: str = Field(default="")

    def _run(
        self,
        path: str,
        start_line: Optional[int] = None,
        end_line: Optional[int] = None,
        max_chars: Optional[int] = 50000,
    ) -> str:
        full_path = Path(self.project_path) / path
        if not full_path.exists():
            return f"Error: File not found: {path}"

        try:
            with open(full_path, "r", encoding="utf-8") as f:
                lines = f.readlines()

            if start_line is not None or end_line is not None:
                start = (start_line - 1) if start_line else 0
                end = end_line if end_line else len(lines)
                lines = lines[start:end]

            content = "".join(lines)
            if max_chars and len(content) > max_chars:
                content = content[:max_chars] + f"\n... (truncated, total {len(content)} chars)"

            return content
        except Exception as e:
            return f"Error reading file: {str(e)}"


class SearchKeywordInput(BaseModel):
    """search_keyword 工具的输入参数"""
    keyword: str = Field(description="搜索关键词")
    scope: str = Field(default="all", description="搜索范围：all/ai_items/item:{name}")
    context_lines: int = Field(default=2, description="上下文行数")


class SearchKeywordTool(BaseTool):
    """在项目中搜索关键词"""
    name: str = "search_keyword"
    description: str = "在项目中搜索关键词。"
    args_schema: type[BaseModel] = SearchKeywordInput
    project_path: str = Field(default="")
    ai_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, keyword: str, scope: str = "all", context_lines: int = 2) -> List[Dict[str, Any]]:
        # Determine search paths
        if scope == "all":
            search_paths = [self.project_path]
        elif scope == "ai_items":
            items = self.ai_data.get("items", [])
            search_paths = [str(Path(self.project_path) / i.get("path", "")) for i in items if Path(self.project_path, i.get("path", "")).exists()]
        elif scope.startswith("item:"):
            item_name = scope[5:]
            items = self.ai_data.get("items", [])
            item = next((i for i in items if i.get("name") == item_name), None)
            if not item:
                return []
            search_paths = [str(Path(self.project_path) / item.get("path", ""))]
        else:
            search_paths = [self.project_path]

        matches = []
        try:
            import subprocess
            result = subprocess.run(
                ["grep", "-rn", f"-C{context_lines}", keyword] + search_paths,
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode in (0, 1):  # 0=found, 1=not found
                for line in result.stdout.split("\n")[:50]:
                    if line.strip():
                        matches.append({"line": line})
                return matches
        except (FileNotFoundError, OSError):
            pass  # grep not available (Windows), fall through to Python impl

        # Python fallback: walk files and search line by line
        import os
        for search_path in search_paths:
            for root, _, filenames in os.walk(search_path):
                for filename in filenames:
                    if not filename.endswith((".md", ".py", ".sh", ".toml", ".yaml", ".yml", ".json", ".txt")):
                        continue
                    filepath = Path(root) / filename
                    try:
                        lines = filepath.read_text(encoding="utf-8", errors="ignore").splitlines()
                    except Exception:
                        continue
                    for i, line in enumerate(lines):
                        if keyword.lower() in line.lower():
                            rel = str(filepath.relative_to(self.project_path))
                            ctx_start = max(0, i - context_lines)
                            ctx_end = min(len(lines), i + context_lines + 1)
                            for j in range(ctx_start, ctx_end):
                                sep = ":" if j == i else "-"
                                matches.append({"line": f"{rel}:{j+1}{sep}{lines[j]}"})
                            if len(matches) >= 50:
                                return matches
        return matches


class GetRelationshipsInput(BaseModel):
    """get_relationships 工具的输入参数"""
    item_name: Optional[str] = Field(default=None, description="item 名称，null 返回全部")


class GetRelationshipsTool(BaseTool):
    """获取预提取的调用关系"""
    name: str = "get_relationships"
    description: str = "获取预提取的调用关系。"
    args_schema: type[BaseModel] = GetRelationshipsInput
    ai_data: Dict[str, Any] = Field(default_factory=dict)

    def _run(self, item_name: Optional[str] = None) -> Dict[str, Any]:
        if item_name in (None, "null", ""):
            item_name = None
        relationships = self.ai_data.get("relationships", {})
        if item_name:
            return relationships.get(item_name, {})
        return relationships


class AIToolkit:
    """AI 工程化分析工具集"""

    def __init__(self, ai_data: Dict[str, Any], project_path: Optional[str] = None):
        self.ai_data = ai_data
        self.project_path = project_path or ""

    def get_tools(self) -> List[BaseTool]:
        return [
            ListItemsTool(ai_data=self.ai_data),
            ListFilesTool(project_path=self.project_path),
            ReadFileTool(project_path=self.project_path),
            SearchKeywordTool(project_path=self.project_path, ai_data=self.ai_data),
            GetRelationshipsTool(ai_data=self.ai_data),
        ]
