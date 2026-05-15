"""AI 分析策略规划 Agent - 生成多轮分析 prompt"""
from pathlib import Path
from typing import Dict, Any

from evaluator.skills.ai_analyzer import generate_ai_prompts
from evaluator.agents.base_agent import BaseAgent, AgentMeta


class AIAnalysisPlanningAgent(BaseAgent):
    """AI 分析策略规划 Agent

    职责：根据 AI items 生成多轮分析 prompt（3 轮 main + batch）
    输入：ai_data, ai_item_count, storage_dir
    输出：ai_main_rounds, ai_batch_files, ai_global_context, ai_prompt_strategy
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIAnalysisPlanningAgent",
            description="生成 AI 分析多轮 prompt",
            category="analysis",
            inputs=["ai_data", "ai_item_count", "storage_dir"],
            outputs=["ai_main_rounds", "ai_batch_files", "ai_global_context"],
            dependencies=["AIDataExtractionAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        ai_data = state.get("ai_data")
        item_count = state.get("ai_item_count", 0)
        storage_dir = state.get("storage_dir")

        if item_count == 0 or not ai_data:
            return {
                **state,
                "ai_strategy": "skip",
                "ai_main_rounds": [],
                "ai_batch_files": [],
            }

        # Generate prompts
        output_dir = Path(storage_dir) / "ai" / "prompts" if storage_dir else Path("ai_prompts")
        output_dir.mkdir(parents=True, exist_ok=True)

        prompt_info = generate_ai_prompts(ai_data, str(output_dir))

        main_rounds = prompt_info.get("main_rounds", [])
        batch_files = prompt_info.get("batch_files", [])
        batch_inputs = prompt_info.get("batch_inputs", [])

        print(f"  [AIPlanning] 生成 {len(main_rounds)} 轮 main + {len(batch_files)} 个 batch prompts")

        # P0: Batch items 统计
        total_items = sum(len(bi.get("items", [])) for bi in batch_inputs)
        if batch_inputs:
            avg_items = total_items / len(batch_inputs)
            print(f"  [AIPlanning] Batch 统计: {len(batch_inputs)} 个 batch, 共 {total_items} 个 items (平均 {avg_items:.1f} 个/batch)")

        return {
            **state,
            "ai_main_rounds": main_rounds,
            "ai_main_system_prompt": prompt_info.get("main_system_prompt", ""),
            "ai_batch_files": batch_files,
            "ai_batch_inputs": batch_inputs,
            "ai_prompt_strategy": prompt_info.get("prompt_strategy", "multi_round_with_tool_use"),
            "ai_global_context": prompt_info.get("global_context", ""),
        }
