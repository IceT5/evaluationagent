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

        # Validate: domain_mapping exists (from Round 2)
        issues = []
        if not domain_mapping:
            issues.append("domain_mapping_data 缺失（Round 2 JSON 提取失败）")
        elif "domains" not in domain_mapping:
            issues.append("domain_mapping_data 缺少 domains 字段")

        # Validate: item coverage (check both domains and ungrouped_phases)
        if domain_mapping and (domain_mapping.get("domains") or domain_mapping.get("ungrouped_phases")):
            mapped_items = set()
            for domain in domain_mapping.get("domains", []):
                for item in domain.get("items", []):
                    mapped_items.add(item.get("name", ""))
            for phase in domain_mapping.get("ungrouped_phases", []):
                for item in phase.get("items", []):
                    mapped_items.add(item.get("name", ""))

            # Normalize mapped names: treat hyphens and underscores as equivalent
            # (e.g., "ad-debug-agent" ↔ "ad_debug_agent")
            mapped_normalized = {name.replace("-", "_") for name in mapped_items}

            ai_data = state.get("ai_data", {})
            # Only check coverage for items that participate in domain mapping
            # (exclude spec_doc and rule types, same filter as Round 1 prompt)
            all_items = {
                i["name"] for i in ai_data.get("items", [])
                if i.get("type") != "spec_doc" and not i.get("type", "").endswith("_rule")
            }
            # Check coverage using normalized names
            unmapped = {
                name for name in all_items
                if name not in mapped_items and name.replace("-", "_") not in mapped_normalized
            }
            if unmapped:
                issues.append(f"domain_mapping 未覆盖 {len(unmapped)} 个 items: {', '.join(list(unmapped)[:5])}")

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
