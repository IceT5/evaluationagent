"""AI 多轮对话校验 Agent - 检查 3 轮 main rounds 的输出质量"""
from typing import Any, Dict, List

from evaluator.agents.base_agent import BaseAgent, AgentMeta


class AIMultiRoundCheckAgent(BaseAgent):
    """AI 多轮对话校验 Agent

    在 AILLMMultiRoundAgent 之后、AILLMBatchAgent 之前，对 3 轮对话的输出做硬校验。
    任一检查失败即请求重跑多轮对话，避免 batch token 浪费。

    校验规则：
    - Round 0: overview 非空
    - Round 1: domain_division 非空
    - Round 2: domain_mapping JSON 有效且包含 phases 或 ungrouped_phases
    - 覆盖率: domain_mapping 覆盖所有 items（排除 spec_doc 和 rule 类型）= 100%
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIMultiRoundCheckAgent",
            description="校验 AI 多轮对话的输出质量",
            category="analysis",
            inputs=["ai_rounds_data", "ai_domain_mapping_data", "ai_data"],
            outputs=["ai_multi_round_check_result", "validation_result"],
            dependencies=["AILLMMultiRoundAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        rounds_data = state.get("ai_rounds_data") or {}
        domain_mapping = state.get("ai_domain_mapping_data")
        ai_data = state.get("ai_data") or {}

        failures = self._validate_rounds(rounds_data, domain_mapping, ai_data)

        if not failures:
            # Get the number of rounds from the 'rounds' field
            rounds_list = rounds_data.get("rounds", [])
            print(f"  [AIMultiRoundCheck] 通过 (校验 {len(rounds_list)} 轮)")
            return {
                **state,
                "ai_multi_round_check_result": {
                    "status": "passed",
                    "checked_rounds": len(rounds_list),
                    "failed_rounds": [],
                },
                "ai_validation_result": {},
            }

        failed_rounds = [f["round"] for f in failures]
        reasons = [f"Round {f['round']}({f['stage']}): {f['reason']}" for f in failures]
        retry_reason = "多轮对话校验失败: " + "; ".join(reasons)
        print(f"  [AIMultiRoundCheck] 失败: {retry_reason}")

        # Get the number of rounds for the result
        rounds_list = rounds_data.get("rounds", [])
        return {
            **state,
            "ai_multi_round_check_result": {
                "status": "failed",
                "checked_rounds": len(rounds_list),
                "failed_rounds": failed_rounds,
                "failures": failures,
            },
            "ai_validation_result": {
                "status": "failed",
                "valid": False,
                "needs_retry": True,
                "retry_reason": retry_reason,
                "failure_scope": "multi_round",
                "issues": reasons,
                "failed_rounds": failed_rounds,
            },
            "ai_failure_data": {
                "failure_type": "multi_round_check_failure",
                "failure_scope": "multi_round",
                "reason": retry_reason,
            },
        }

    def _validate_rounds(
        self,
        rounds_data: Dict[str, Any],
        domain_mapping: Dict | None,
        ai_data: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        failures: List[Dict[str, Any]] = []
        # The field is 'rounds', not 'round_outputs'
        # Each item is {"round_id": "round_0", "response": "..."}
        rounds_list = rounds_data.get("rounds", [])

        # Round 0: overview
        if len(rounds_list) > 0:
            overview = (rounds_list[0].get("response", "") or "").strip()
            if not overview:
                failures.append({
                    "round": 0,
                    "stage": "overview",
                    "reason": "overview 为空",
                })
        else:
            failures.append({
                "round": 0,
                "stage": "overview",
                "reason": "缺少 Round 0 输出",
            })

        # Round 1: domain division
        if len(rounds_list) > 1:
            division = (rounds_list[1].get("response", "") or "").strip()
            if not division:
                failures.append({
                    "round": 1,
                    "stage": "domain_division",
                    "reason": "domain_division 为空",
                })
        else:
            failures.append({
                "round": 1,
                "stage": "domain_division",
                "reason": "缺少 Round 1 输出",
            })

        # Round 2: domain_mapping JSON
        if not domain_mapping:
            failures.append({
                "round": 2,
                "stage": "domain_mapping",
                "reason": "domain_mapping JSON 提取失败",
            })
            return failures  # 无需继续检查覆盖率

        # Round 2: structure check
        if not isinstance(domain_mapping, dict):
            failures.append({
                "round": 2,
                "stage": "domain_mapping",
                "reason": "domain_mapping 不是 dict",
            })
            return failures

        has_domains = bool(domain_mapping.get("domains"))
        has_ungrouped = bool(domain_mapping.get("ungrouped_phases"))
        if not has_domains and not has_ungrouped:
            failures.append({
                "round": 2,
                "stage": "domain_mapping",
                "reason": "domain_mapping 缺少 domains 和 ungrouped_phases",
            })

        # Coverage check: 100% (after cross-platform sibling attachment)
        coverage_failures = self._check_coverage(domain_mapping, ai_data)
        failures.extend(coverage_failures)

        return failures

    def _check_coverage(
        self,
        domain_mapping: Dict[str, Any],
        ai_data: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """检查 domain_mapping 是否覆盖所有 items（排除 spec_doc 和 rule 类型）"""
        # Collect mapped names
        mapped_names = set()
        for domain in domain_mapping.get("domains", []):
            for item in domain.get("items", []):
                mapped_names.add(item.get("name", ""))
        for phase in domain_mapping.get("ungrouped_phases", []):
            for item in phase.get("items", []):
                mapped_names.add(item.get("name", ""))

        # Get all items that should be mapped (exclude spec_doc and rules)
        all_items = ai_data.get("items", [])
        expected_items = {
            i["name"] for i in all_items
            if i.get("type") != "spec_doc" and not i.get("type", "").endswith("_rule")
        }

        if not expected_items:
            return []

        unmapped = expected_items - mapped_names
        if unmapped:
            coverage = len(mapped_names & expected_items) / len(expected_items)
            unmapped_list = sorted(unmapped)[:5]
            suffix = f" ... 共 {len(unmapped)} 个" if len(unmapped) > 5 else ""
            return [{
                "round": 2,
                "stage": "domain_mapping_coverage",
                "reason": f"覆盖率 {coverage:.0%} ({len(expected_items) - len(unmapped)}/{len(expected_items)})，缺失: {', '.join(unmapped_list)}{suffix}",
            }]

        return []
