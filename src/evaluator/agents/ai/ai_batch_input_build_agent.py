"""AI Batch 输入构建 Agent - 构建 batch 输入契约"""
from typing import Dict, Any

from evaluator.agents.base_agent import BaseAgent, AgentMeta


class AIBatchInputBuildAgent(BaseAgent):
    """AI Batch 输入构建 Agent

    职责：构建 batch 输入契约，确保 batch 执行所需的前置条件满足
    输入：ai_batch_inputs, ai_domain_mapping_data
    输出：ai_batch_input_context
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIBatchInputBuildAgent",
            description="构建 AI batch 输入契约",
            category="analysis",
            inputs=["ai_batch_inputs", "ai_domain_mapping_data"],
            outputs=["ai_batch_input_context"],
            dependencies=["AIMultiRoundCheckAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        batch_inputs = state.get("ai_batch_inputs", [])
        domain_mapping = state.get("ai_domain_mapping_data")

        # Validate: batch_inputs exist
        if not batch_inputs:
            return {
                **state,
                "ai_batch_input_context": {
                    "context_status": "incomplete",
                    "reason": "no_batch_inputs",
                },
            }

        # Validate: domain_mapping exists (should have been checked by multi_round_check)
        issues = []
        if not domain_mapping:
            issues.append("domain_mapping_data 缺失（Round 2 JSON 提取失败）")
        elif "domains" not in domain_mapping and "ungrouped_phases" not in domain_mapping:
            issues.append("domain_mapping_data 缺少 domains 和 ungrouped_phases 字段")

        context_status = "ready" if not issues else "incomplete"
        if issues:
            print(f"  [AIBatchInput] context_status=incomplete: {'; '.join(issues)}")

        return {
            **state,
            "ai_batch_input_context": {
                "context_status": context_status,
                "batch_count": len(batch_inputs),
                "domain_mapping_present": domain_mapping is not None,
                "issues": issues,
            },
        }
