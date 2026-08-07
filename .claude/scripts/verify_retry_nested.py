# -*- coding: utf-8 -*-
"""嵌套复现：把最小 CICD retry 图嵌套进 wrapper（模拟 main_graph 的 cicd_core 嵌入），
测不同 recursion_limit 下 retry 循环是否被截断。主图默认 recursion_limit=25。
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
        {"round_id": "round_0", "stage_type": "overview", "raw_response": "x",
         "parsed_artifacts": {"overview": "ov"}, "protocol_status": "ok"},
        {"round_id": "round_1", "stage_type": "stage_division", "raw_response": "x",
         "parsed_artifacts": {"stage_division": "sd"}, "protocol_status": "ok"},
        {"round_id": "round_2", "stage_type": "architecture_json", "raw_response": "x",
         "parsed_artifacts": {"architecture_json": {"layers": [
             {"id": "l1", "name": "L1", "nodes": [{"label": "a.yml"}, {"label": "b.yml"}]}]}},
         "protocol_status": "ok"},
        {"round_id": "round_3", "stage_type": "architecture_diagram", "raw_response": "x",
         "parsed_artifacts": {"architecture_diagram": "d"}, "protocol_status": "ok"},
        {"round_id": "round_4", "stage_type": "call_tree", "raw_response": "x",
         "parsed_artifacts": {"call_tree": "t"}, "protocol_status": "ok"},
    ]}

mrc = MultiRoundCheckAgent()
rh = RetryHandlingAgent()
orch = CICDOrchestrator()

def build_cicd_subgraph(invoke_counter):
    def mock_invoke(state):
        invoke_counter["n"] += 1
        return {**state, "cicd_rounds_data": make_rounds(), "ci_data": CI_DATA}
    wf = StateGraph(EvaluatorState)
    wf.add_node("invoke_multi_round", mock_invoke)
    wf.add_node("check_multi_round", lambda s: mrc.safe_run(s))
    wf.add_node("retry", lambda s: rh.safe_run(s))
    wf.add_node("fail_finalize", orch._fail_finalize)
    wf.set_entry_point("invoke_multi_round")
    wf.add_edge("invoke_multi_round", "check_multi_round")
    wf.add_conditional_edges("check_multi_round", orch._route_after_multi_round_check,
                             {"retry": "retry", "continue": E})
    wf.add_conditional_edges("retry", orch._route_after_retry,
                             {"invoke_multi_round": "invoke_multi_round", "fail": "fail_finalize"})
    wf.add_edge("fail_finalize", E)
    return wf.compile()

def run_test(recursion_limit, label):
    invoke_counter = {"n": 0}
    cicd_sub = build_cicd_subgraph(invoke_counter)
    # wrapper 嵌套（模拟 main_graph: prep → cicd_core → finalize）
    wrapper = StateGraph(EvaluatorState)
    wrapper.add_node("prep", lambda s: {**s, "_prep": True})
    wrapper.add_node("cicd_core", cicd_sub)
    wrapper.add_node("finalize", lambda s: {**s, "_finalized": True})
    wrapper.set_entry_point("prep")
    wrapper.add_edge("prep", "cicd_core")
    wrapper.add_edge("cicd_core", "finalize")
    wrapper.add_edge("finalize", E)
    main = wrapper.compile()

    initial = {"ci_data": CI_DATA, "cicd_retry_count": 0, "max_retries": 3,
               "main_rounds": ["r0", "r1", "r2", "r3", "r4"], "errors": []}
    print(f"\n=== {label}: recursion_limit={recursion_limit} ===")
    try:
        final = main.invoke(initial, {"recursion_limit": recursion_limit})
        rr = final.get("cicd_retry_result", {}) or {}
        errs = final.get("errors") or []
        retry_count = final.get("cicd_retry_count")
        print(f"  invoke 执行次数: {invoke_counter['n']}")
        print(f"  cicd_retry_count: {retry_count}  exhausted: {rr.get('exhausted')}  attempt: {rr.get('attempt_count')}/{rr.get('max_attempts')}")
        print(f"  errors: {errs}")
        has_fail_finalize = any("重试耗尽" in str(e) for e in errs)
        print(f"  走到 fail_finalize: {has_fail_finalize}")
        return invoke_counter["n"], has_fail_finalize, retry_count
    except Exception as e:
        print(f"  异常: {type(e).__name__}: {e}")
        print(f"  invoke 执行次数（异常前）: {invoke_counter['n']}")
        return invoke_counter["n"], False, None

print("############ 嵌套 wrapper + 不同 recursion_limit ############")
n25, ff25, rc25 = run_test(25, "默认主图")
n50, ff50, rc50 = run_test(50, "宽松")
n100, ff100, rc100 = run_test(100, "极宽")

print(f"\n=== 判定 ===")
print(f"recursion_limit=25: invoke={n25}次, fail_finalize={ff25}, retry_count={rc25}")
print(f"recursion_limit=50: invoke={n50}次, fail_finalize={ff50}, retry_count={rc50}")
print(f"recursion_limit=100: invoke={n100}次, fail_finalize={ff100}, retry_count={rc100}")
if n25 < n50:
    print(f"\n>>> 根因确认: recursion_limit=25 时 retry 循环被截断（invoke 只跑 {n25} 次而非 4 次）")
    print(">>> v53 主图默认 recursion_limit=25 + 嵌套子图 retry 循环 → 早退出")
