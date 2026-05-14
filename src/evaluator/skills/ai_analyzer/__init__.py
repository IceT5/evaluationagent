"""AI 工程化分析 Skill

分析项目中的 Agent/Skill/工具配置（Claude、Codex、Cursor 等），
生成 AI 工程化分析报告。

工作流程：
1. scan_ai_files() - 扫描 AI 相关文件，构建 item 目录
2. build_relationships() - 精准名称匹配，构建调用关系图
3. build_global_context() - 生成 Layer 0+1 全局上下文
4. generate_ai_prompts() - 生成多轮分析 prompt
"""
from evaluator.skills.ai_analyzer.ai_data_extractor import (
    scan_ai_files,
    build_relationships,
    build_global_context,
)
from evaluator.skills.ai_analyzer.ai_prompt_generator import (
    generate_ai_prompts,
)

__all__ = [
    "scan_ai_files",
    "build_relationships",
    "build_global_context",
    "generate_ai_prompts",
    "AIAnalyzer",
]


class AIAnalyzer:
    """AI 工程化分析能力"""

    def extract_data(self, project_path: str, output_file: str | None = None) -> dict:
        """提取项目 AI 配置数据"""
        data = scan_ai_files(project_path)
        if output_file:
            import json
            from pathlib import Path
            Path(output_file).parent.mkdir(parents=True, exist_ok=True)
            Path(output_file).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return data

    def generate_prompts(self, ai_data: dict, output_dir: str) -> dict:
        """生成分析 prompt"""
        return generate_ai_prompts(ai_data, output_dir)
