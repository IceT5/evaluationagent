# -*- coding: utf-8 -*-
"""最小 retry 循环图复现：测 check失败→retry→路由→回invoke 循环在 LangGraph 中是否跑满 3 次。
真实 MultiRoundCheck + RetryHandlingAgent + 路由方法，只 mock invoke_multi_round（返回固定失败 rounds）。
- 若 mock invoke 跑 4 次（attempt 1-4，第4次 exhausted fail）→ 图拓扑正常，v53 问题在真实 multi_round 重跑
- 若 mock invoke 跑 1 次（attempt 1 就 fail）→ 图/reducer/路由 早耗尽 bug
"""
import sys
sys.path.insert(0, r'F:\code\evaluationagent\src')
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from langgraph.graph import StateGraph, END
from evaluator.state import EvaluatorState
from evaluator.agents.cicd.multi_round_check_agent import MultiRoundCheckAgent
from evaluator.agents.cicd.retry_handling_agent import RetryHandlingAgent
from evaluator.agents.cicd.orchestrator import CICDOrchestrator

# minimal ci_data：3 个 workflow
CI_DATA = {"workflows": {"a.yml": {"name": "a.yml"}, "b.yml": {"name": "b.yml"}, "c.yml": {"name": "c.yml"}}}

def make_rounds():
    # Round 2 architecture_json 只含 a/b（漏 c.yml）→ 覆盖率失败
    return {"schema_version": "v1", "rounds": [
        {"round_id": "round_0", "stage_type": "overview", "raw_response": "x",
         "parsed_artifacts": {"overview": "overview text"}, "protocol_status": "ok"},
        {"round_id": "round_1", "stage_type": "stage_division", "raw_response": "x",
         "parsed_artifacts": {"stage_division": "stage text"}, "protocol_status": "ok"},
        {"round_id": "round_2", "stage_type": "architecture_json", "raw_response": "x",
         "parsed_artifacts": {"architecture_json": {"layers": [
             {"id": "l1", "name": "L1", "nodes": [{"label": "a.yml"}, {"label": "b.yml"}]}]}},
         "protocol_status": "ok"},
        {"round_id": "round_3", "stage_type": "architecture_diagram", "raw_response": "x",
         "parsed_artifacts": {"architecture_diagram": "diagram"}, "protocol_status": "ok"},
        {"round_id": "round_4", "stage_type": "call_tree", "raw_response": "x",
         "parsed_artifacts": {"call_tree": "tree"}, "protocol_status": "ok"},
    ]}

invoke_count = {"n": 0}
def mock_invoke(state):
    invoke_count["n"] += 1
    print(f"  >>> [mock invoke_multi_round] 第 {invoke_count['n']} 次（返回固定失败 rounds）")
    return {**state, "cicd_rounds_data": make_rounds(), "ci_data": CI_DATA}

mrc = MultiRoundCheckAgent()
rh = RetryHandlingAgent()
orch = CICDOrchestrator()  # 借路由方法（会建自己的图，但不用）

def check_wrapper(state):
    s = mrc.safe_run(state)
    st = (s.get("multi_round_check_result") or {}).get("status")
    print(f"  >>> [check_multi_round] status={st}")
    return s

def retry_wrapper(state):
    s = rh.safe_run(state)
    rr = s.get("cicd_retry_result", {})
    print(f"  >>> [retry] requested={rr.get('requested')} exhausted={rr.get('exhausted')} "
          f"attempt={rr.get('attempt_count')}/{rr.get('max_attempts')} cicd_retry_count={s.get('cicd_retry_count')}")
    return s

wf = StateGraph(EvaluatorState)
wf.add_node("invoke_multi_round", mock_invoke)
wf.add_node("check_multi_round", check_wrapper)
wf.add_node("retry", retry_wrapper)
wf.add_node("fail_finalize", orch._fail_finalize)
wf.set_entry_point("invoke_multi_round")
wf.add_edge("invoke_multi_round", "check_multi_round")
wf.add_conditional_edges("check_multi_round", orch._route_after_multi_round_check,
                         {"retry": "retry", "continue": END})
wf.add_conditional_edges("retry", orch._route_after_retry,
                         {"invoke_multi_round": "invoke_multi_round", "fail": "fail_finalize"})
wf.add_edge("fail_finalize", END)
graph = wf.compile()

initial = {
    "ci_data": CI_DATA, "cicd_retry_count": 0, "max_retries": 3,
    "main_rounds": ["r0", "r1", "r2", "r3", "r4"], "errors": [],
}

print("=== 跑最小 retry 循环图（recursion_limit=50）===\n")
final = graph.invoke(initial, {"recursion_limit": 50})
rr = final.get("cicd_retry_result", {}) or {}
print(f"\n=== 结果 ===")
print(f"mock invoke 执行次数: {invoke_count['n']}")
print(f"final cicd_retry_count: {final.get('cicd_retry_count')}")
print(f"final cicd_retry_result: requested={rr.get('requested')} exhausted={rr.get('exhausted')} attempt={rr.get('attempt_count')}/{rr.get('max_attempts')}")
print(f"final errors: {final.get('errors')}")
print(f"\n=== 判定 ===")
if invoke_count["n"] >= 3:
    print("图拓扑正常：retry 循环跑满 → v53 早耗尽问题在【真实 multi_round 重跑环节】（非图/路由/reducer）")
else:
    print(f"图拓扑 BUG：retry 只跑 {invoke_count['n']} 次就 fail → 早耗尽在【图/reducer/路由层】")
