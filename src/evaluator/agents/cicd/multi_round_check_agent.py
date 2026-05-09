"""多轮对话校验 Agent - 6 个 round 的 parsed_artifacts 硬校验"""
from typing import Any, Dict, List, Tuple

from evaluator.agents.base_agent import BaseAgent, AgentMeta


class MultiRoundCheckAgent(BaseAgent):
    """多轮对话校验 Agent

    在 LLMInvocationAgent 之后、ResultMergingAgent 之前，对 6 个 round 的
    parsed_artifacts 做硬校验。任一 round 失败即请求整组多轮对话重跑。

    校验规则：
    - Round 0: overview 非空
    - Round 1: stage_division 非空
    - Round 2: architecture_json 是 dict 且含 layers 键且 layers 非空
    - Round 3: architecture_diagram 非空字符串
    - Round 4: call_tree 非空字符串
    - Round 5: scores/strengths/weaknesses/recommendations 至少一项非空

    通过时：清空 cicd_retry_result 和 validation_result，避免上一轮 retry 意图残留
    失败时：写入 validation_result(needs_retry=True, failure_scope='multi_round')，
            由 RetryHandlingAgent 转为 rerun_multi_round 并回到 invoke 节点
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="MultiRoundCheckAgent",
            description="校验多轮对话 6 个 round 的结构化产物",
            category="analysis",
            inputs=["cicd_rounds_data"],
            outputs=["multi_round_check_result", "validation_result"],
            dependencies=["LLMInvocationAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        rounds_data = state.get("cicd_rounds_data") or {}
        rounds = rounds_data.get("rounds", [])

        failures = self._validate_rounds(rounds)

        if not failures:
            failed_rounds: List[int] = []
            print(f"  [MultiRoundCheck] 通过 (校验 {len(rounds)} 个 round)")
            return {
                **state,
                "multi_round_check_result": {
                    "status": "passed",
                    "checked_rounds": len(rounds),
                    "failed_rounds": failed_rounds,
                },
                "cicd_retry_result": {},
                "validation_result": {},
            }

        failed_rounds = [f["round"] for f in failures]
        reasons = [f"Round {f['round']}({f['stage']}): {f['reason']}" for f in failures]
        retry_reason = "多轮对话校验失败: " + "; ".join(reasons)
        print(f"  [MultiRoundCheck] 失败: {retry_reason}")

        return {
            **state,
            "multi_round_check_result": {
                "status": "failed",
                "checked_rounds": len(rounds),
                "failed_rounds": failed_rounds,
                "failures": failures,
            },
            "validation_result": {
                "status": "failed",
                "valid": False,
                "needs_retry": True,
                "retry_reason": retry_reason,
                "failure_scope": "multi_round",
                "issues": reasons,
                "failed_rounds": failed_rounds,
            },
            "cicd_failure_data": {
                "failure_type": "multi_round_check_failure",
                "failure_scope": "multi_round",
                "reason": retry_reason,
            },
        }

    def _validate_rounds(self, rounds: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        failures: List[Dict[str, Any]] = []

        for idx, round_item in enumerate(rounds):
            stage = round_item.get("stage_type", f"round_{idx}")
            parsed = round_item.get("parsed_artifacts") or {}
            protocol_status = round_item.get("protocol_status")

            if protocol_status != "ok":
                failures.append({
                    "round": idx,
                    "stage": stage,
                    "reason": f"protocol_status={protocol_status}",
                })
                continue

            ok, reason = self._check_round(idx, parsed)
            if not ok:
                failures.append({"round": idx, "stage": stage, "reason": reason})

        return failures

    def _check_round(self, round_num: int, parsed: Dict[str, Any]) -> Tuple[bool, str]:
        if round_num == 0:
            overview = (parsed.get("overview") or "").strip()
            if not overview:
                return False, "overview 为空"
            return True, ""

        if round_num == 1:
            stage_division = (parsed.get("stage_division") or "").strip()
            if not stage_division:
                return False, "stage_division 为空"
            return True, ""

        if round_num == 2:
            arch = parsed.get("architecture_json")
            if not isinstance(arch, dict):
                return False, "architecture_json 不是 dict"
            layers = arch.get("layers")
            if not isinstance(layers, list) or not layers:
                return False, "architecture_json.layers 缺失或为空"
            return True, ""

        if round_num == 3:
            diagram = (parsed.get("architecture_diagram") or "").strip()
            if not diagram:
                return False, "architecture_diagram 为空"
            return True, ""

        if round_num == 4:
            tree = (parsed.get("call_tree") or "").strip()
            if not tree:
                return False, "call_tree 为空"
            return True, ""

        if round_num == 5:
            scores = parsed.get("scores") or {}
            strengths = parsed.get("strengths") or []
            weaknesses = parsed.get("weaknesses") or []
            recommendations = parsed.get("recommendations") or []
            if not (scores or strengths or weaknesses or recommendations):
                return False, "summary 四字段全空"
            return True, ""

        return True, ""
