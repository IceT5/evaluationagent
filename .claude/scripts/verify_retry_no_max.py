# -*- coding: utf-8 -*-
"""测 initial_state 不含 max_retries 时 retry 循环的行为。
LangGraph keep_last channel 对未赋值字段：放 None（→ state.get 返回 None）还是缺失（→ 返回默认 3）？
"""
import sys
sys.path.insert(0, r'F:\code\evaluationagent\src')
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from langgraph.graph import StateGraph, END as E
from evaluator.state import EvaluatorState
from evaluator.agents.cicd.multi_round_check_agent import MultiRoundCheckAgent
from evaluator.agents.cicd.retry_handling_agent import RetryHandlingAgent
from evaluator.agents.cicd.orchestrator import CICDOrchestrator

CI_DATA = {"workflows": {"a.yml": {"name": "a.yml"}, "b.yml": {"name": "b.yml"}, "c.yml": {"name": "c.yml"}}}
def make_rounds():
    return {"schema_version": "v1", "rounds": [
        {"round_id": "round_0", "stage_type": "overview", "raw_response": "x", "parsed_artifacts": {"overview": "ov"}, "protocol_status": "ok"},
        {"round_id": "round_1", "stage_type": "stage_division", "raw_response": "x", "parsed_artifacts": {"stage_division": "sd"}, "protocol_status": "ok"},
        {"round_id": "round_2", "stage_type": "architecture_json", "raw_response": "x",
         "parsed_artifacts": {"architecture_json": {"layers": [{"id": "l1", "name": "L1", "nodes": [{"label": "a.yml"}, {"label": "b.yml"}]}]}}, "protocol_status": "ok"},
        {"round_id": "round_3", "stage_type": "architecture_diagram", "raw_response": "x", "parsed_artifacts": {"architecture_diagram": "d"}, "protocol_status": "ok"},
        {"round_id": "round_4", "stage_type": "call_tree", "raw_response": "x", "parsed_artifacts": {"call_tree": "t"}, "protocol_status": "ok"},
    ]}

mrc = MultiRoundCheckAgent(); rh = RetryHandlingAgent(); orch = CICDOrchestrator()
invoke_count = {"n": 0}
def mock_invoke(state):
    invoke_count["n"] += 1
    # 探测 retry 节点收到的 max_retries 实际值
    return {**state, "cicd_rounds_data": make_rounds(), "ci_data": CI_DATA}

def retry_wrapper(state):
    # 探测 retry 收到的 max_retries 值
    mr_in = state.get("max_retries", "MISSING_KEY")
    print(f"  >>> [retry 收到的 state] max_retries={mr_in!r} (type={type(state.get('max_retries')).__name__}) cicd_retry_count={state.get('cicd_retry_count')}")
    try:
        s = rh.safe_run(state)
        rr = s.get("cicd_retry_result", {})
        print(f"  >>> [retry 输出] requested={rr.get('requested')} exhausted={rr.get('exhausted')} attempt={rr.get('attempt_count')}/{rr.get('max_attempts')} cicd_retry_count={s.get('cicd_retry_count')}")
        if s.get("errors"):
            print(f"  >>> [retry errors] {s.get('errors')}")
        return s
    except Exception as e:
        print(f"  >>> [retry 异常] {type(e).__name__}: {e}")
        raise

wf = StateGraph(EvaluatorState)
wf.add_node("invoke_multi_round", mock_invoke)
wf.add_node("check_multi_round", lambda s: mrc.safe_run(s))
wf.add_node("retry", retry_wrapper)
wf.add_node("fail_finalize", orch._fail_finalize)
wf.set_entry_point("invoke_multi_round")
wf.add_edge("invoke_multi_round", "check_multi_round")
wf.add_conditional_edges("check_multi_round", orch._route_after_multi_round_check, {"retry": "retry", "continue": E})
wf.add_conditional_edges("retry", orch._route_after_retry, {"invoke_multi_round": "invoke_multi_round", "fail": "fail_finalize"})
wf.add_edge("fail_finalize", E)
graph = wf.compile()

# 关键：initial 不含 max_retries（模拟真实 cli initial_state 未设该字段）
initial = {"ci_data": CI_DATA, "cicd_retry_count": 0, "main_rounds": ["r0","r1","r2","r3","r4"], "errors": []}
print("=== initial_state 不含 max_retries 键 ===")
print(f"initial max_retries: {initial.get('max_retries', 'MISSING')}")
try:
    final = graph.invoke(initial, {"recursion_limit": 50})
    print(f"\ninvoke 执行次数: {invoke_count['n']}")
    print(f"final cicd_retry_count: {final.get('cicd_retry_count')}")
    print(f"final errors: {final.get('errors')}")
except Exception as e:
    print(f"\n图执行异常: {type(e).__name__}: {e}")
    print(f"invoke 执行次数（异常前）: {invoke_count['n']}")
