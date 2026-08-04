# -*- coding: utf-8 -*-
"""回归：CICD retry max_retries=0 早耗尽 bug（fix-cicd-retry-max-retries-zero）。

state.max_retries（state.py Annotated[int, keep_last]）从未被 cli initial_state
写入 → LangGraph int channel 表现为 0 → 旧逻辑 `state.get("max_retries", 3)` 读到
0（dict.get 对"键存在值=0"返回 0 不用 default）→ CICD retry 首次失败 attempt=1>0
即 exhausted，"重试耗尽 (1 次)"；reviewer 永远 0>=0 强制 pass。

修复：retry_handling_agent / reviewer_agent 直接读 config.max_retries。
"""
from langgraph.graph import StateGraph, END
from evaluator.state import EvaluatorState
from evaluator.agents.cicd.multi_round_check_agent import MultiRoundCheckAgent
from evaluator.agents.cicd.retry_handling_agent import RetryHandlingAgent
from evaluator.agents.cicd.orchestrator import CICDOrchestrator

try:
    from evaluator.config import config as _config
except ImportError:
    _config = None

_EXPECTED_MAX = _config.max_retries if _config else 3

CI_DATA = {"workflows": {"a.yml": {"name": "a.yml"}, "b.yml": {"name": "b.yml"}, "c.yml": {"name": "c.yml"}}}


def _make_rounds_missing_c():
    """5 轮，Round 2 architecture_json 漏 c.yml → workflow 覆盖率失败。"""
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


# ---------------- L1 单测 ----------------

def test_build_retry_result_reads_config_not_state():
    """state 不含 max_retries 时，max_attempts==config.max_retries，首次失败不早耗尽。"""
    rh = RetryHandlingAgent()
    validation_result = {"needs_retry": True, "failure_scope": "multi_round", "retry_reason": "cov"}
    cicd_failure_data = {"failure_scope": "multi_round"}
    state = {"validation_result": validation_result, "cicd_failure_data": cicd_failure_data,
             "cicd_retry_count": 0}  # 故意不设 max_retries（模拟 cli initial_state 未设）
    rr = rh._build_retry_result(
        state=state, contract_check_result={},
        validation_result=validation_result, cicd_failure_data=cicd_failure_data,
    )
    assert rr["max_attempts"] == _EXPECTED_MAX
    assert rr["requested"] is True
    assert rr["exhausted"] is False  # 旧 bug：1 > 0 = True 会失败
    assert rr["attempt_count"] == 1


def test_build_retry_result_exhausts_only_after_max():
    """cicd_retry_count 达 max 后才 exhausted（attempt = max+1）。"""
    rh = RetryHandlingAgent()
    validation_result = {"needs_retry": True, "failure_scope": "multi_round"}
    state = {"cicd_retry_count": _EXPECTED_MAX}  # 已重试 max 次
    rr = rh._build_retry_result(
        state=state, contract_check_result={},
        validation_result=validation_result, cicd_failure_data={},
    )
    assert rr["attempt_count"] == _EXPECTED_MAX + 1
    assert rr["exhausted"] is True  # max+1 > max


# ---------------- L4 图级：最小 retry 循环图 ----------------

def _build_loop_graph(invoke_counter):
    mrc = MultiRoundCheckAgent()
    rh = RetryHandlingAgent()
    orch = CICDOrchestrator()

    def mock_invoke(state):
        invoke_counter["n"] += 1
        return {**state, "cicd_rounds_data": _make_rounds_missing_c(), "ci_data": CI_DATA}

    wf = StateGraph(EvaluatorState)
    wf.add_node("invoke_multi_round", mock_invoke)
    wf.add_node("check_multi_round", lambda s: mrc.safe_run(s))
    wf.add_node("retry", lambda s: rh.safe_run(s))
    wf.add_node("fail_finalize", orch._fail_finalize)
    wf.set_entry_point("invoke_multi_round")
    wf.add_edge("invoke_multi_round", "check_multi_round")
    wf.add_conditional_edges("check_multi_round", orch._route_after_multi_round_check,
                             {"retry": "retry", "continue": END})
    wf.add_conditional_edges("retry", orch._route_after_retry,
                             {"invoke_multi_round": "invoke_multi_round", "fail": "fail_finalize"})
    wf.add_edge("fail_finalize", END)
    return wf.compile()


def test_retry_loop_runs_full_attempts_when_state_has_no_max_retries():
    """initial 不含 max_retries（模拟真实 cli），retry 应跑满 max+1 次才 fail（旧 bug 是 1 次）。"""
    invoke_counter = {"n": 0}
    graph = _build_loop_graph(invoke_counter)
    # 故意不设 max_retries，模拟 cli/app.py 的 initial_state
    initial = {"ci_data": CI_DATA, "cicd_retry_count": 0,
               "main_rounds": ["r0", "r1", "r2", "r3", "r4"], "errors": []}
    final = graph.invoke(initial, {"recursion_limit": 50})
    # 修复后：invoke 跑 max+1 次（attempt 1..max+1，最后一次 exhausted）
    assert invoke_counter["n"] == _EXPECTED_MAX + 1, (
        f"期望 {_EXPECTED_MAX + 1} 次（修复后），实际 {invoke_counter['n']}（旧 bug 会是 1 次）")
    assert any("重试耗尽" in str(e) for e in (final.get("errors") or []))
