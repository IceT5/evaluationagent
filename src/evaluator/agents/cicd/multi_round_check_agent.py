"""多轮对话校验 Agent - 5 个 round 的 parsed_artifacts 硬校验"""
from typing import Any, Dict, List, Tuple

from evaluator.agents.base_agent import BaseAgent, AgentMeta


class MultiRoundCheckAgent(BaseAgent):
    """多轮对话校验 Agent

    在 LLMInvocationAgent 之后、ResultMergingAgent 之前，对 5 个 round 的
    parsed_artifacts 做硬校验。任一 round 失败即请求整组多轮对话重跑。

    校验规则：
    - Round 0: overview 非空
    - Round 1: stage_division 非空
    - Round 2: architecture_json 是 dict 且含 layers 键且 layers 非空
    - Round 3: architecture_diagram 非空字符串
    - Round 4: call_tree 非空字符串

    通过时：清空 cicd_retry_result 和 validation_result，避免上一轮 retry 意图残留
    失败时：写入 validation_result(needs_retry=True, failure_scope='multi_round')，
            由 RetryHandlingAgent 转为 rerun_multi_round 并回到 invoke 节点
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="MultiRoundCheckAgent",
            description="校验多轮对话 5 个 round 的结构化产物",
            category="analysis",
            inputs=["cicd_rounds_data"],
            outputs=["multi_round_check_result", "validation_result"],
            dependencies=["LLMInvocationAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        rounds_data = state.get("cicd_rounds_data") or {}
        rounds = rounds_data.get("rounds", [])

        # 期望轮数：planning 产出的 main_rounds（缺失时 fallback 5，与 ci_diagram_generator 的 5 轮对齐）
        expected_rounds = len(state.get("main_rounds") or []) or 5
        failures = self._validate_rounds(rounds, expected_rounds)

        # 如果基础结构检查通过，再检查 workflow 覆盖率
        if not failures:
            coverage_failures = self._check_workflow_coverage(rounds, state)
            failures.extend(coverage_failures)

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
                "cicd_failure_data": {},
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

    # 与 AI 子图 _validate_rounds 对齐：按期望轮数逐轮 len>idx 检查，
    # 空/不足轮次不再因 for 循环空跑而误判通过
    STAGE_NAMES = ["overview", "stage_division", "architecture_json", "architecture_diagram", "call_tree"]

    def _validate_rounds(self, rounds: List[Dict[str, Any]], expected: int) -> List[Dict[str, Any]]:
        failures: List[Dict[str, Any]] = []

        for idx in range(expected):
            stage = self.STAGE_NAMES[idx] if idx < len(self.STAGE_NAMES) else f"round_{idx}"

            # 不足轮次：append「缺少 Round X」（对齐 AI 的 len(rounds_list) > idx ... else）
            if len(rounds) <= idx:
                failures.append({
                    "round": idx,
                    "stage": stage,
                    "reason": f"缺少 Round {idx} 输出",
                })
                continue

            round_item = rounds[idx]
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

        return True, ""

    def _check_workflow_coverage(self, rounds: List[Dict[str, Any]], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        """检查 workflow 覆盖率：architecture_json 必须包含所有 ci_data.workflows"""
        failures: List[Dict[str, Any]] = []

        # 从 state 获取 ci_data
        ci_data = state.get("ci_data") or {}
        workflows = ci_data.get("workflows", {})
        if not workflows:
            return failures  # 没有 workflow 需要检查

        # 从 Round 2 提取 architecture_json
        round_2 = None
        for round_item in rounds:
            if round_item.get("round_id") == "round_2":
                round_2 = round_item
                break

        if not round_2:
            failures.append({
                "round": 2,
                "stage": "architecture_json",
                "reason": "缺少 Round 2 输出，无法校验 workflow 覆盖率",
            })
            return failures

        parsed = round_2.get("parsed_artifacts") or {}
        arch = parsed.get("architecture_json")
        if not isinstance(arch, dict):
            return failures  # architecture_json 格式错误，基础检查已经失败了

        # 收集 architecture_json 中的所有 workflow 名称
        arch_workflows = set()
        layers = arch.get("layers", [])
        for layer in layers:
            nodes = layer.get("nodes", [])
            for node in nodes:
                label = node.get("label", "")
                # workflow 节点通常以 .yml 或 .yaml 结尾
                if label.endswith(".yml") or label.endswith(".yaml"):
                    arch_workflows.add(label)

        # 检查覆盖率
        expected_workflows = set(workflows.keys())
        missing = expected_workflows - arch_workflows

        if missing:
            coverage = len(arch_workflows & expected_workflows) / len(expected_workflows) if expected_workflows else 1.0
            failures.append({
                "round": 2,
                "stage": "architecture_json",
                "reason": f"workflow 覆盖率 {coverage:.0%} ({len(expected_workflows) - len(missing)}/{len(expected_workflows)})，缺失: {', '.join(sorted(missing)[:5])}",
            })

        return failures
