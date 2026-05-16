"""AI Batch 输入构建 Agent - 契约验证，检查 batch_input_context 状态"""
from typing import Dict, Any

from evaluator.agents.base_agent import BaseAgent, AgentMeta


class AIBatchInputBuildAgent(BaseAgent):
    """AI Batch 输入构建 Agent

    职责：验证 batch 输入契约，检查 context_status
    输入：ai_batch_inputs, ai_domain_mapping_data
    输出：ai_batch_input_context
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIBatchInputBuildAgent",
            description="验证 AI batch 输入契约",
            category="analysis",
            inputs=["ai_batch_inputs", "ai_domain_mapping_data"],
            outputs=["ai_batch_input_context"],
            dependencies=["AILLMInvocationAgent"],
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

        # domain_mapping 仅用于报告组织，缺失时记录警告但不阻塞 batch 分析
        warnings = []
        if not domain_mapping:
            warnings.append("domain_mapping_data 缺失（Round 2 JSON 提取失败），将跳过域组织")
        elif "domains" not in domain_mapping:
            warnings.append("domain_mapping_data 缺少 domains 字段，将跳过域组织")

        if warnings:
            for w in warnings:
                print(f"  [AIBatchInput] ⚠️ {w}")

        return {
            **state,
            "ai_batch_input_context": {
                "context_status": "ready",
                "batch_count": len(batch_inputs),
                "domain_mapping_present": domain_mapping is not None,
                "issues": warnings,
            },
        }
