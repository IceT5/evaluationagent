# -*- coding: utf-8 -*-
"""最小复现：验证 MultiRoundCheck 失败后 retry 节点 + 路由的实际行为。
构造 v53 失败场景的 state（workflow 覆盖率 98%，缺 3 个 ROCm），看 requested/exhausted/route。"""
import sys
sys.path.insert(0, r'F:\code\evaluationagent\src')
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from evaluator.agents.cicd.retry_handling_agent import RetryHandlingAgent

# 模拟 v53 MultiRoundCheck 失败后的 state
state = {
    "validation_result": {
        "status": "failed", "valid": False, "needs_retry": True,
        "retry_reason": "多轮对话校验失败: Round 2(architecture_json): workflow 覆盖率 98% (139/142)，缺失: inductor-rocm-mi200.yml, inductor-rocm-mi300.yml, inductor-rocm-mi355.yml",
        "failure_scope": "multi_round",
        "issues": ["workflow 覆盖率 98%"],
        "failed_rounds": [2],
    },
    "cicd_failure_data": {"failure_type": "multi_round_check_failure", "failure_scope": "multi_round", "reason": "覆盖率 98%"},
    "multi_round_check_result": {"status": "failed", "failed_rounds": [2]},
    "cicd_retry_count": 0,
    "max_retries": 3,
}

print("=== 场景1: MultiRoundCheck 失败，cicd_retry_count=0, max_retries=3 ===")
rh = RetryHandlingAgent()
result = rh.run(state)
rr = result["cicd_retry_result"]
print(f"  requested={rr.get('requested')} exhausted={rr.get('exhausted')} retry_mode={rr.get('retry_mode')} entry_stage={rr.get('retry_entry_stage')} attempt={rr.get('attempt_count')}/{rr.get('max_attempts')} cicd_retry_count={result.get('cicd_retry_count')}")
if not rr.get('requested'):
    route = "fail (not requested)"
elif rr.get('exhausted'):
    route = "fail (exhausted)"
else:
    route = "invoke_multi_round (重跑)"
print(f"  _route_after_retry -> {route}")

# 场景2: 重跑后又失败（cicd_retry_count=1）
print("\n=== 场景2: 重跑后又失败，cicd_retry_count=1, max_retries=3 ===")
state2 = {**state, "cicd_retry_count": 1}
result2 = rh.run(state2)
rr2 = result2["cicd_retry_result"]
print(f"  requested={rr2.get('requested')} exhausted={rr2.get('exhausted')} attempt={rr2.get('attempt_count')}/{rr2.get('max_attempts')}")
print(f"  _route_after_retry -> {'fail' if (not rr2.get('requested') or rr2.get('exhausted')) else 'invoke_multi_round'}")

# 场景3: 不设 max_retries（看默认）
print("\n=== 场景3: state 无 max_retries 键（默认值测试）, cicd_retry_count=0 ===")
state3 = {k: v for k, v in state.items() if k != "max_retries"}
result3 = rh.run(state3)
rr3 = result3["cicd_retry_result"]
print(f"  max_attempts={rr3.get('max_attempts')} exhausted={rr3.get('exhausted')}")
