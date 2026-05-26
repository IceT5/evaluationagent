"""AI 数据提取 Agent - 扫描项目中的 AI 配置文件"""
import json
from pathlib import Path
from typing import Dict, Any

from evaluator.skills.ai_analyzer import scan_ai_files, build_relationships
from evaluator.agents.base_agent import BaseAgent, AgentMeta


class AIDataExtractionAgent(BaseAgent):
    """AI 数据提取 Agent

    职责：扫描项目中的 AI 工具化配置文件，构建 item 目录和调用关系图
    输入：project_path, storage_dir
    输出：ai_data, ai_item_count, ai_strategy
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIDataExtractionAgent",
            description="扫描项目 AI 配置文件，构建 item 目录",
            category="analysis",
            inputs=["project_path", "storage_dir"],
            outputs=["ai_data", "ai_item_count", "ai_strategy"],
            dependencies=[],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        project_path = state.get("project_path")
        storage_dir = state.get("storage_dir")

        if not project_path:
            return {
                **state,
                "errors": state.get("errors", []) + ["AIExtract: 项目路径未设置"],
            }

        # Scan AI files
        ai_data = scan_ai_files(project_path)
        items = ai_data.get("items", [])
        item_count = len(items)

        # Build relationships
        relationships = build_relationships(items)
        ai_data["relationships"] = relationships

        # Save to ai/ subdirectory
        output_dir = Path(storage_dir) / "ai" if storage_dir else Path(project_path) / "ai_output"
        output_dir.mkdir(parents=True, exist_ok=True)
        ai_data_path = str(output_dir / "ai_data.json")
        output_dir.joinpath("ai_data.json").write_text(
            json.dumps(ai_data, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        print(f"  [AIExtract] 发现 {item_count} 个 AI items")
        for t, c in ai_data.get("scan_stats", {}).get("by_type", {}).items():
            print(f"    {t}: {c}")

        if item_count == 0:
            return {
                **state,
                "ai_data": ai_data,
                "ai_data_path": ai_data_path,
                "ai_item_count": 0,
                "ai_strategy": "skip",                                         # 子图内部流程控制
                "ai_analysis_summary": {"status": "no_ai", "item_count": 0},  # 外层 wrapper 透传
            }

        return {
            **state,
            "ai_data": ai_data,
            "ai_data_path": ai_data_path,
            "ai_item_count": item_count,
            "ai_strategy": "multi_round_with_tool_use",
        }
