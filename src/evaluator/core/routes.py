"""LangGraph 路由函数 - 条件分支定义"""
from typing import Literal, Dict, Any, List, Union
from langsmith import traceable

from evaluator.state import EvaluatorState


@traceable(name="route_by_orchestrator", run_type="chain", tags=['router', 'orchestrator'])
def route_by_orchestrator(state: EvaluatorState) -> Literal["input", "loader", "cicd", "reviewer", "reporter", "end"]:
    """基于 OrchestratorAgent 决策的路由
    
    Args:
        state: 当前状态，包含 orchestrator_decision
    
    Returns:
        下一个节点名称
    """
    decision = state.get("orchestrator_decision", {})
    
    next_step = decision.get("next_step", "end")
    
    return next_step


@traceable(name="route_after_input", run_type="chain", tags=['router', 'input'])
def route_after_input(state: EvaluatorState) -> Literal["loader", "error_handler", "skip", "orchestrator"]:
    """输入后的路由
    
    Returns:
        loader: 继续加载
        error_handler: 处理错误
        skip: 跳过（无需下载）
        orchestrator: 正常完成，返回编排器
    """
    if state.get("errors"):
        return "error_handler"
    if state.get("should_download", False):
        return "orchestrator"
    return "skip"


@traceable(name="route_after_loader", run_type="chain", tags=['router', 'loader'])
def route_after_loader(state: EvaluatorState) -> Union[List[str], str]:
    """加载后的路由（支持并行触发 cicd + ai）

    Returns:
        ["cicd", "ai"]: 并行触发两个子图（analyze 意图，默认行为）
        ["cicd"]: 只触发 CICD
        ["ai"]: 只触发 AI
        "orchestrator": 非分析意图，回到编排器
        "error_handler": 处理错误
        "skip": 跳过
        "finalize": 都不运行
    """
    if state.get("errors"):
        return "error_handler"

    project_path = state.get("project_path")
    if not project_path:
        return "skip"

    # 非 analyze 意图，回到编排器处理
    intent = state.get("intent", "")
    if intent not in ("analyze", ""):
        return "orchestrator"

    # 分析意图：根据 run_cicd / run_ai 标志决定触发哪些子图
    run_cicd = state.get("run_cicd", True)
    run_ai = state.get("run_ai", True)

    targets = []
    if run_cicd:
        targets.append("cicd")
    if run_ai:
        targets.append("ai")

    if not targets:
        return "finalize"

    return targets


@traceable(name="route_after_cicd", run_type="chain", tags=['router', 'cicd'])
def route_after_cicd(state: EvaluatorState) -> Literal["reviewer", "error_handler", "skip", "cicd", "orchestrator"]:
    """CI/CD 分析后的路由
    
    Returns:
        reviewer: 继续验证
        error_handler: 处理错误
        skip: 跳过（无 CI/CD 数据）
        cicd: 重试 CI/CD 分析
        orchestrator: 正常完成，返回编排器
    """
    cicd_analysis = state.get("cicd_analysis", {})
    status = cicd_analysis.get("status")
    cicd_retry_result = state.get("cicd_retry_result", {})

    if cicd_retry_result.get("requested"):
        if cicd_retry_result.get("exhausted"):
            return "error_handler"
        if cicd_retry_result.get("retry_mode") in {"reassemble", "revalidate_only", "rerun_batch", "rerun_multi_round"}:
            return "orchestrator"
        return "cicd"
    
    if status == "no_cicd":
        return "skip"

    if status == "failed":
        retry_count = state.get("cicd_retry_count", 0)
        if retry_count < 3:
            return "cicd"
        return "error_handler"

    if status == "success":
        return "reviewer"

    return "reviewer"


@traceable(name="route_after_review", run_type="chain", tags=['router', 'review'])
def route_after_review(state: EvaluatorState) -> Literal["reporter", "cicd", "error_handler", "orchestrator"]:
    """验证后的路由
    
    注意: 此函数只返回路由决策，不修改状态。
    状态修改由对应的 Agent 节点负责。
    
    Returns:
        reporter: 继续生成报告
        cicd: 重做分析
        error_handler: 处理错误
        orchestrator: 正常完成，返回编排器
    """
    review_result = state.get("review_result", {})
    status = review_result.get("status", "unknown")
    
    if status in ["passed", "corrected"]:
        return "orchestrator"
    
    if status == "critical" or status == "incomplete":
        retry_count = state.get("cicd_retry_count", 0)
        if retry_count < 3:
            return "cicd"
        return "reporter"
    
    return "orchestrator"


@traceable(name="route_after_reporter", run_type="chain", tags=['router', 'reporter'])
def route_after_reporter(state: EvaluatorState) -> Literal["success", "error_handler"]:
    """报告生成后的路由
    
    Returns:
        success: 完成
        error_handler: 处理错误
    """
    if state.get("errors"):
        return "error_handler"
    return "success"


@traceable()
def should_use_parallel(state: EvaluatorState) -> bool:
    """判断是否应该使用并行分析
    
    Returns:
        True: 使用并行
        False: 使用串行
    """
    cicd_analysis = state.get("cicd_analysis", {})
    workflow_count = cicd_analysis.get("workflows_count", 0)
    
    if workflow_count > 30:
        return True
    
    return False


@traceable()
def evaluate_quality(state: EvaluatorState) -> Dict[str, Any]:
    """评估结果质量
    
    Returns:
        质量评估结果，包含 score, passed, message
    """
    errors = state.get("errors", [])
    
    if errors:
        error_count = len(errors)
        score = max(0, 1.0 - error_count * 0.1)
        return {
            "score": score,
            "passed": score >= 0.7,
            "message": f"存在 {error_count} 个错误",
        }
    
    cicd_analysis = state.get("cicd_analysis", {})
    status = cicd_analysis.get("status")
    
    if status == "success":
        return {
            "score": 0.95,
            "passed": True,
            "message": "分析成功",
        }
    elif status == "no_cicd":
        return {
            "score": 0.5,
            "passed": True,
            "message": "无 CI/CD 数据",
        }
    else:
        return {
            "score": 0.3,
            "passed": False,
            "message": f"状态异常: {status}",
        }


@traceable()
def decide_next_action(state: EvaluatorState) -> str:
    """决定下一步操作
    
    Returns:
        下一个节点名称
    """
    completed_steps = state.get("completed_steps", [])
    
    workflow = ["input", "loader", "cicd", "reviewer", "reporter"]
    
    for step in workflow:
        if step not in completed_steps:
            return step
    
    return "END"


@traceable()
def prepare_cicd_retry(state: EvaluatorState) -> Dict[str, Any]:
    """准备 CI/CD 重试的状态更新

    由 CICDAgent 在重试前调用，更新重试相关状态。
    统一字段名供 CICDOrchestrator 和 RetryHandlingAgent 使用。

    Returns:
        状态更新字典
    """
    retry_result = state.get("cicd_retry_result") or {}
    retry_count = state.get("cicd_retry_count", 0) + 1
    retry_mode = retry_result.get("retry_mode") or state.get("cicd_retry_mode")
    retry_issues = state.get("cicd_retry_issues", [])
    existing_report = state.get("cicd_existing_report")

    return {
        "retry_mode": retry_mode,
        "retry_issues": retry_issues,
        "cicd_existing_report": existing_report,
        "cicd_retry_mode": retry_mode,
        "cicd_retry_count": retry_count,
    }


@traceable(name="prepare_cicd_reviewer_retry", run_type="chain", tags=['router', 'cicd_retry'])
def prepare_cicd_reviewer_retry(state: EvaluatorState) -> Dict[str, Any]:
    """准备 reviewer 触发的 CICD 外层重试参数（独立于子图内部 check 计数器）"""
    retry_count = state.get("cicd_reviewer_retry_count", 0)
    return {
        "cicd_reviewer_retry_count": retry_count + 1,
        "cicd_retry_count": 0,
    }


INTENT_WORKFLOWS = {
    "analyze": ["input", "loader", "cicd", "reviewer", "reporter"],
    "compare": ["compare"],
    "list": ["list_handler"],
    "info": ["info_handler"],
    "delete": ["delete_handler"],
    "help": ["help_handler"],
    "unknown": [],
}


@traceable(name="route_intent", run_type="chain", tags=['router', 'intent'])
def route_intent(state: EvaluatorState) -> Literal[
    "input", "loader", "cicd", "reviewer", "reporter",
    "compare", "list_handler", "info_handler", "delete_handler",
    "help_handler", "insights_handler", "recommend_handler",
    "similar_handler", "analyzers_handler", "version_handler",
    "clear_handler", "quit_handler", "end"
]:
    """基于意图的路由 - OrchestratorAgent 决策后调用
    
    Args:
        state: 当前状态，包含 intent, orchestrator_decision
    
    Returns:
        下一个节点名称
    """
    intent = state.get("intent", "unknown")
    orchestrator_decision = state.get("orchestrator_decision", {})
    
    if orchestrator_decision.get("needs_clarification"):
        return "end"
    
    next_step = orchestrator_decision.get("next_step")
    if next_step:
        return next_step
    
    workflow = INTENT_WORKFLOWS.get(intent, INTENT_WORKFLOWS["unknown"])
    
    if not workflow:
        return "end"
    
    completed_steps = state.get("completed_steps", [])
    
    for step in workflow:
        if step not in completed_steps:
            return step
    
    return "end"


@traceable(name="route_error", run_type="chain", tags=['router', 'error'])
def route_error(state: EvaluatorState) -> Literal["retry", "recover", "end"]:
    """错误处理后的路由

    根据错误类型决定下一步：
    - retry: 可恢复错误，返回上一步重试
    - recover: 错误已处理，继续执行
    - end: 致命错误，终止流程

    Args:
        state: 当前状态，包含 errors, error_recoverable

    Returns:
        下一个节点名称
    """
    errors = state.get("errors", [])
    error_recoverable = state.get("error_recoverable", False)

    if not errors:
        return "end"

    fatal_errors = [e for e in errors if _is_fatal_error(e)]

    if fatal_errors:
        return "end"

    if error_recoverable:
        return "retry"

    return "end"


def _is_fatal_error(error: str) -> bool:
    """判断是否为致命错误
    
    Args:
        error: 错误信息
    
    Returns:
        True: 致命错误，False: 可恢复错误
    """
    fatal_patterns = [
        "authentication failed",
        "permission denied",
        "invalid api key",
        "not found: project",
        "timeout: exceeded",
    ]
    
    error_lower = error.lower()
    return any(pattern in error_lower for pattern in fatal_patterns)


@traceable(name="route_after_validate", run_type="chain", tags=['router', 'validate'])
def route_after_validate(state: EvaluatorState) -> Literal["input", "orchestrator", "end"]:
    """验证后的路由
    
    Returns:
        input: 验证失败，需要修正输入
        orchestrator: 验证通过，继续执行
        end: 致命错误，终止流程
    """
    validation_result = state.get("validation_result")
    
    if not validation_result:
        return "orchestrator"
    
    valid = validation_result.get("valid", True)
    issues = validation_result.get("issues", [])
    
    if not valid:
        critical_issues = [i for i in issues if "missing" in i.lower() or "required" in i.lower()]
        if critical_issues:
            return "end"
        return "input"
    
    return "orchestrator"


@traceable(name="route_after_reviewer", run_type="chain", tags=['router', 'reviewer'])
def route_after_reviewer(state: EvaluatorState) -> Literal["report_fix_apply", "reporter", "cicd", "ai"]:
    """ReviewerAgent 后的路由（支持 CICD + AI）

    按 policy decision 分流：
    - fix: 进入 report_fix_apply
    - retry: 根据 cicd_review_result / ai_review_result 独立判断重试谁
    - pass: 继续 reporter
    """
    review_result = state.get("review_result", {}) or {}
    decision = review_result.get("decision", "pass")

    if decision == "fix":
        return "report_fix_apply"

    if decision == "retry":
        cicd_needs_retry = state.get("cicd_review_result", {}).get("needs_retry", False)
        ai_needs_retry = state.get("ai_review_result", {}).get("needs_retry", False)

        cicd_reviewer_retry_count = state.get("cicd_reviewer_retry_count", 0)
        ai_reviewer_retry_count = state.get("ai_reviewer_retry_count", 0)

        if cicd_needs_retry and cicd_reviewer_retry_count < 3:
            return "cicd"
        if ai_needs_retry and ai_reviewer_retry_count < 3:
            return "ai"

    return "reporter"


@traceable(name="route_after_report_fix", run_type="chain", tags=['router', 'fix'])
def route_after_report_fix(state: EvaluatorState) -> Literal["reviewer", "reporter", "cicd", "orchestrator"]:
    """ReportFixAgent 后的路由

    fix 仅处理幻觉删除：
    - success: 回 reviewer 复检
    - needs_retry / attempt_exhausted: 回 cicd
    - 其他: 继续 reporter
    """
    fix_result = state.get("fix_result", {}) or {}
    fix_attempt_count = state.get("fix_attempt_count", 0)

    if fix_attempt_count >= 2:
        print("  ⚠️ fix 尝试次数已达上限，重试 CICD")
        return "cicd"

    if fix_result.get("needs_retry"):
        return "cicd"

    if fix_result.get("success"):
        print("  🔄 幻觉修复完成，重新验证")
        return "reviewer"

    if fix_result.get("partial"):
        return "reporter"

    return "reporter"


@traceable(name="route_after_handler", run_type="chain", tags=['router', 'handler'])
def route_after_handler(state: EvaluatorState) -> Literal["error_handler", "end"]:
    """handler 之后的路由

    检查是否有错误，决定是否进入 error_handler。

    Args:
        state: 当前状态，包含 errors

    Returns:
        error_handler: 有错误，进入错误处理
        end: 无错误，结束流程
    """
    errors = state.get("errors", [])

    if errors:
        return "error_handler"

    return "end"


# ========== AI 分析路由 ==========

@traceable(name="finalize_node", run_type="chain", tags=['router', 'finalize'])
def finalize_node(state: EvaluatorState) -> Dict[str, Any]:
    """汇聚 CICD 和 AI 子图的执行状态

    轻量汇总，不做 LLM 调用或复杂计算。
    """
    try:
        cicd_analysis = state.get("cicd_analysis") or {}
        ai_summary = state.get("ai_analysis_summary") or {}

        cicd_success = state.get("cicd_report_md") is not None
        ai_success = state.get("ai_report_md") is not None

        cicd_completed = cicd_success or cicd_analysis.get("status") in ["no_cicd", "failed"]
        ai_completed = ai_success or ai_summary.get("status") in ["no_ai", "failed"]

        if cicd_success and ai_success:
            analysis_type = "both"
        elif cicd_success:
            analysis_type = "cicd"
        elif ai_success:
            analysis_type = "ai"
        else:
            analysis_type = "none"

        return {
            "analysis_type": analysis_type,
            "overall_status": {
                "cicd": {
                    "run": state.get("run_cicd", True),
                    "completed": cicd_completed,
                    "success": cicd_success,
                    "retry_count": state.get("cicd_retry_count", 0),
                },
                "ai": {
                    "run": state.get("run_ai", True),
                    "completed": ai_completed,
                    "success": ai_success,
                    "retry_count": state.get("ai_retry_count", 0),
                },
                "any_completed": cicd_completed or ai_completed,
            },
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {
            "errors": state.get("errors", []) + [f"FinalizeNode: {type(e).__name__}: {e}"],
            "overall_status": {
                "cicd": {"run": True, "completed": False, "success": False, "retry_count": 0},
                "ai": {"run": True, "completed": False, "success": False, "retry_count": 0},
                "any_completed": False,
            },
        }


@traceable(name="route_after_finalize", run_type="chain", tags=['router', 'finalize'])
def route_after_finalize(state: EvaluatorState) -> Literal["reviewer", "error_handler"]:
    """finalize 后的路由 — 混合策略：用户期望的分析必须完成（含 no_cicd/failed 终态）"""
    overall = state.get("overall_status", {})
    cicd_status = overall.get("cicd", {})
    ai_status = overall.get("ai", {})

    # 未运行 或 已完成（success/no_cicd/failed 均视为完成，不是卡住）
    cicd_ok = not cicd_status.get("run", True) or cicd_status.get("completed", False)
    ai_ok = not ai_status.get("run", True) or ai_status.get("completed", False)

    if cicd_ok and ai_ok:
        return "reviewer"
    return "error_handler"


@traceable(name="prepare_ai_retry", run_type="chain", tags=['router', 'ai_retry'])
def prepare_ai_retry(state: EvaluatorState) -> Dict[str, Any]:
    """准备 AI 重试参数"""
    ai_review_result = state.get("ai_review_result") or {}
    retry_count = state.get("ai_reviewer_retry_count", 0)

    quotas = [10, 7, 5]
    next_quota = quotas[min(retry_count + 1, len(quotas) - 1)]

    # 提取 message 字符串，过滤 warning 级别
    issues = [
        i.get("message", str(i))
        for i in ai_review_result.get("issues", [])
        if i.get("severity") != "warning"
    ]

    return {
        "ai_reviewer_retry_count": retry_count + 1,
        "ai_retry_hint": {
            "previous_issues": issues[:5],
            "previous_warnings": [],
            "attempt": retry_count + 1,
        },
        "ai_tool_quota_per_item": next_quota,
    }
