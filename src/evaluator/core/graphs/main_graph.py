"""主工作流图 - 统一入口

所有用户输入都通过此图处理：
1. IntentParserAgent 解析用户意图
2. OrchestratorAgent 根据意图规划工作流
3. 执行对应的 Agent 序列
"""
from typing import Optional, Dict, Any, Literal, List

try:
    from langgraph.graph import StateGraph, END
    HAS_LANGGRAPH = True
except ImportError:
    HAS_LANGGRAPH = False

try:
    from evaluator.llm import LLMClient, get_default_client
    HAS_LLM = True
except ImportError:
    HAS_LLM = False
    LLMClient = None
    get_default_client = None

from evaluator.state import EvaluatorState
from evaluator.config import resolve_interactive_mode
from evaluator.core.routes import (
    route_intent,
    route_error,
    route_after_input,
    route_after_loader,
    route_after_cicd,
    route_after_review,
    route_after_validate,
    route_after_reviewer,
    route_after_report_fix,
    route_after_handler,
    finalize_node,
    route_after_finalize,
)


def _create_node(agent, studio_mode: bool = False) -> callable:
    """通用节点工厂函数
    
    包装 Agent 为 LangGraph 节点。
    使用 safe_run 捕获异常。
    
    Args:
        agent: 继承 BaseAgent 的 Agent 实例
    
    Returns:
        LangGraph 节点函数
    """
    def node(state: EvaluatorState) -> EvaluatorState:
        state = _ensure_interactive_mode(state, studio_mode=studio_mode)
        return agent.safe_run(state)
    return node


def _ensure_interactive_mode(state: EvaluatorState, studio_mode: bool = False) -> EvaluatorState:
    """为 state 注入 interactive_mode 默认值。

    仅在调用侧未显式提供 interactive_mode 时注入，避免覆盖用户/入口决定。
    """
    if state.get("interactive_mode") is not None:
        return state
    return {
        **state,
        "interactive_mode": resolve_interactive_mode(studio_mode=studio_mode),
    }


def validate_agent_dependencies(agents: Dict[str, Any]) -> List[str]:
    """验证 Agent 依赖关系
    
    Args:
        agents: Agent 名称到实例的映射
    
    Returns:
        缺失依赖列表
    """
    from evaluator.agents.base_agent import BaseAgent
    
    missing = []
    agent_names = set(agents.keys())
    
    def normalize(name: str) -> str:
        return name.lower().replace("_", "").replace("agent", "")
    
    for name, agent in agents.items():
        if not isinstance(agent, BaseAgent):
            continue
        meta = agent.describe()
        for dep in meta.dependencies:
            dep_normalized = normalize(dep)
            name_normalized = normalize(name)
            if dep_normalized != name_normalized and dep not in agent_names and dep_normalized not in {normalize(a) for a in agent_names}:
                missing.append(f"{name} 依赖 {dep}，但 {dep} 未注册")
    
    return missing


def create_main_graph(
    llm_config: Optional[Dict[str, Any]] = None,
    storage_dir: Optional[str] = None,
    checkpointer: Any = None,
    studio_mode: bool = False,
) -> Any:
    """创建主工作流图 - 统一入口
    
    工作流:
    intent_parser → orchestrator → [功能节点] → END
    
    Args:
        llm_config: LLM 配置
        storage_dir: 存储目录
        checkpointer: LangGraph checkpointer（支持 interrupt/resume 必需）
        studio_mode: 是否为 LangGraph Studio 图预览模式。为 True 时使用
            Studio 兼容的 CICD 包装子图，避免 aget_graph(xray=true)
            在嵌套 safe_run 边界上触发 __root__ 并发更新错误。
    
    Returns:
        编译后的 StateGraph
    """
    if not HAS_LANGGRAPH:
        return None
    
    from storage.manager import StorageManager
    from evaluator.agents import (
        IntentParserAgent,
        OrchestratorAgent,
        InputAgent,
        LoaderAgent,
        CICDAgent,
        ReviewerAgent,
        ReportFixApplyAgent,
        ReporterAgent,
        CompareAgent,
        ErrorHandlerAgent,
        StateValidationAgent,
    )
    from evaluator.agents.ai_agent import AIAgent
    from evaluator.agents.handlers import (
        ListHandlerAgent,
        InfoHandlerAgent,
        DeleteHandlerAgent,
        HelpHandlerAgent,
        InsightsHandlerAgent,
        RecommendHandlerAgent,
        SimilarHandlerAgent,
        AnalyzersHandlerAgent,
        VersionHandlerAgent,
        ClearHandlerAgent,
        QuitHandlerAgent,
    )
    
    llm = None
    if HAS_LLM and get_default_client:
        try:
            llm = get_default_client()
        except Exception as e:
            print(f"  警告: LLM 初始化失败: {e}")
    
    storage = StorageManager(data_dir=storage_dir) if storage_dir else StorageManager()
    
    agents = {
        "intent_parser": IntentParserAgent(llm=llm),
        "orchestrator": OrchestratorAgent(llm=llm),
        "validate": StateValidationAgent(),
        "input": InputAgent(),
        "loader": LoaderAgent(storage_manager=storage),
        "cicd": CICDAgent(llm=llm),
        "ai": AIAgent(llm=llm),
        "reviewer": ReviewerAgent(llm=llm),
        "report_fix_apply": ReportFixApplyAgent(llm=llm),
        "reporter": ReporterAgent(storage_manager=storage),
        "compare": CompareAgent(llm=llm, storage_manager=storage),
        "error_handler": ErrorHandlerAgent(),
        "list_handler": ListHandlerAgent(),
        "info_handler": InfoHandlerAgent(),
        "delete_handler": DeleteHandlerAgent(),
        "help_handler": HelpHandlerAgent(),
        "insights_handler": InsightsHandlerAgent(),
        "recommend_handler": RecommendHandlerAgent(),
        "similar_handler": SimilarHandlerAgent(),
        "analyzers_handler": AnalyzersHandlerAgent(),
        "version_handler": VersionHandlerAgent(),
        "clear_handler": ClearHandlerAgent(),
        "quit_handler": QuitHandlerAgent(),
    }
    
    missing_deps = validate_agent_dependencies(agents)
    if missing_deps:
        print("[WARN] Agent 依赖验证失败:")
        for m in missing_deps:
            print(f"  - {m}")
    
    workflow = StateGraph(EvaluatorState)
    
    workflow.add_node("intent_parser", _create_node(agents["intent_parser"], studio_mode=studio_mode))
    workflow.add_node("orchestrator", _create_orchestrator_node(agents["orchestrator"], studio_mode=studio_mode))
    workflow.add_node("validate", _create_validate_node(agents["validate"], studio_mode=studio_mode))
    workflow.add_node("input", _create_node(agents["input"], studio_mode=studio_mode))
    workflow.add_node("loader", _create_node(agents["loader"], studio_mode=studio_mode))
    # CICD 节点：wrapper 子图（Studio 可展开 core 查看内部子 agent）
    # 并行安全由 EvaluatorState 全字段 keep_last reducer 保证
    cicd_agent = agents["cicd"]
    cicd_orchestrator = cicd_agent._get_orchestrator()
    cicd_subgraph = _create_cicd_subgraph(cicd_orchestrator, studio_mode=studio_mode)
    if cicd_subgraph:
        workflow.add_node("cicd", cicd_subgraph)
    else:
        workflow.add_node("cicd", _create_cicd_node(cicd_agent, studio_mode=studio_mode))

    # AI 节点：wrapper 子图（同 CICD 模式）
    ai_agent = agents["ai"]
    ai_orchestrator = ai_agent._get_orchestrator()
    ai_subgraph = _create_ai_subgraph(ai_orchestrator, studio_mode=studio_mode)
    if ai_subgraph:
        workflow.add_node("ai", ai_subgraph)
    else:
        workflow.add_node("ai", _create_ai_node(ai_agent, studio_mode=studio_mode))

    # Finalize 汇聚节点
    workflow.add_node("finalize", finalize_node)

    workflow.add_node("reviewer", _create_node(agents["reviewer"], studio_mode=studio_mode))
    workflow.add_node("report_fix_apply", _create_node(agents["report_fix_apply"], studio_mode=studio_mode))
    workflow.add_node("reporter", _create_reporter_node(agents["reporter"], studio_mode=studio_mode))
    workflow.add_node("compare", _create_node(agents["compare"], studio_mode=studio_mode))
    workflow.add_node("error_handler", _create_node(agents["error_handler"], studio_mode=studio_mode))
    workflow.add_node("list_handler", _create_node(agents["list_handler"], studio_mode=studio_mode))
    workflow.add_node("info_handler", _create_node(agents["info_handler"], studio_mode=studio_mode))
    workflow.add_node("delete_handler", _create_node(agents["delete_handler"], studio_mode=studio_mode))
    workflow.add_node("help_handler", _create_node(agents["help_handler"], studio_mode=studio_mode))
    workflow.add_node("insights_handler", _create_node(agents["insights_handler"], studio_mode=studio_mode))
    workflow.add_node("recommend_handler", _create_node(agents["recommend_handler"], studio_mode=studio_mode))
    workflow.add_node("similar_handler", _create_node(agents["similar_handler"], studio_mode=studio_mode))
    workflow.add_node("analyzers_handler", _create_node(agents["analyzers_handler"], studio_mode=studio_mode))
    workflow.add_node("version_handler", _create_node(agents["version_handler"], studio_mode=studio_mode))
    workflow.add_node("clear_handler", _create_node(agents["clear_handler"], studio_mode=studio_mode))
    workflow.add_node("quit_handler", _create_node(agents["quit_handler"], studio_mode=studio_mode))
    
    workflow.set_entry_point("intent_parser")
    workflow.add_edge("intent_parser", "orchestrator")
    
    all_steps = {"input", "loader", "cicd", "reviewer", "report_fix_apply", "reporter", "compare",
                 "error_handler", "list_handler", "info_handler", "delete_handler", 
                 "help_handler", "insights_handler", "recommend_handler", "similar_handler",
                 "analyzers_handler", "version_handler", "clear_handler", "quit_handler",
                 "validate", "end"}
    route_targets = {step: step for step in all_steps}
    route_targets["end"] = END
    
    workflow.add_conditional_edges(
        "orchestrator",
        route_intent,
        route_targets
    )
    
    workflow.add_conditional_edges(
        "input",
        route_after_input,
        {"loader": "loader", "skip": "validate", "error_handler": "error_handler", "orchestrator": "orchestrator"}
    )
    
    workflow.add_conditional_edges(
        "loader",
        route_after_loader,
        {"cicd": "cicd", "ai": "ai", "finalize": "finalize", "skip": "validate", "error_handler": "error_handler", "orchestrator": "orchestrator"}
    )
    # 并行节点约定：cicd 和 ai 可能同时运行（route_after_loader 返回列表触发并行）。
    # 并行节点的 run() 必须只返回自己专属的字段（cicd_* / ai_*）+ errors/current_step，
    # 不得展开 **state，否则 LangGraph 会因同一 step 多次写入同一 key 而报 InvalidUpdateError。
    # 新增并行分析器时遵守同样约定，并在 state.py 中为新字段使用独立前缀。
    
    workflow.add_conditional_edges(
        "cicd",
        route_after_cicd,
        {"reviewer": "finalize", "skip": "finalize", "error_handler": "error_handler", "cicd": "cicd", "orchestrator": "orchestrator"}
    )
    
    workflow.add_conditional_edges(
        "reviewer",
        route_after_reviewer,
        {"report_fix_apply": "report_fix_apply", "reporter": "reporter", "cicd": "cicd", "ai": "ai"}
    )

    # AI 子图完成后 → finalize
    workflow.add_edge("ai", "finalize")

    # Finalize → reviewer 或 error_handler
    workflow.add_conditional_edges(
        "finalize",
        route_after_finalize,
        {"reviewer": "reviewer", "error_handler": "error_handler"}
    )

    workflow.add_conditional_edges(
        "report_fix_apply",
        route_after_report_fix,
        {"reviewer": "reviewer", "reporter": "reporter", "cicd": "cicd", "orchestrator": "orchestrator"}
    )
    
    workflow.add_conditional_edges(
        "validate",
        route_after_validate,
        {"input": "input", "orchestrator": "orchestrator", "end": END}
    )
    
    workflow.add_conditional_edges(
        "error_handler",
        route_error,
        {"retry": "orchestrator", "recover": "orchestrator", "end": END}
    )
    
    workflow.add_edge("reporter", END)
    workflow.add_edge("compare", END)
    
    workflow.add_conditional_edges(
        "list_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "info_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "delete_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "help_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "insights_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "recommend_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "similar_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "analyzers_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "version_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "clear_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    workflow.add_conditional_edges(
        "quit_handler",
        route_after_handler,
        {"error_handler": "error_handler", "end": END}
    )
    
    return workflow.compile(checkpointer=checkpointer)


def _create_orchestrator_node(agent, studio_mode: bool = False):
    """创建 OrchestratorAgent 节点"""
    def node(state: EvaluatorState) -> EvaluatorState:
        state = _ensure_interactive_mode(state, studio_mode=studio_mode)
        result = agent.safe_run(state)
        
        completed = state.get("completed_steps", [])
        current = state.get("current_step")
        if current and current not in completed:
            completed.append(current)
            result["completed_steps"] = completed
        
        return result
    return node


def _create_validate_node(agent, studio_mode: bool = False):
    """创建 StateValidationAgent 节点
    
    验证状态完整性，添加验证结果到状态。
    """
    def node(state: EvaluatorState) -> EvaluatorState:
        state = _ensure_interactive_mode(state, studio_mode=studio_mode)
        result = agent.safe_run(state)
        
        validation_result = result.get("validation_result", {})
        if not validation_result.get("valid", True):
            issues = validation_result.get("issues", [])
            for issue in issues:
                result.setdefault("errors", []).append(f"Validation: {issue}")
        
        return result
    return node


def _create_cicd_node(agent, studio_mode: bool = False):
    """创建 CICDAgent 节点 — 输出过滤保证并行安全

    只返回 CICD 拥有的字段 + errors（reducer），避免并行执行时
    与 AI 节点产生 InvalidUpdateError。
    """
    def node(state: EvaluatorState) -> EvaluatorState:
        from evaluator.core.routes import prepare_cicd_reviewer_retry
        state = _ensure_interactive_mode(state, studio_mode=studio_mode)

        cicd_review = state.get("cicd_review_result") or {}
        if cicd_review.get("needs_retry"):
            retry_updates = prepare_cicd_reviewer_retry(state)
            state = {**state, **retry_updates}
        else:
            state = {**state, "cicd_retry_count": 0}

        result = agent.safe_run(state)

        # 过滤输出：只返回 CICD 拥有的字段
        return _select_cicd_output(result)
    return node


def _select_cicd_output(state: EvaluatorState) -> Dict[str, Any]:
    """从 state 中提取 CICD 拥有的字段（字段列表与 _cicd_finalize_impl 一致）"""
    storage_dir = state.get("storage_dir")
    project_path = state.get("project_path")
    output_dir = storage_dir or project_path
    ci_data = state.get("ci_data") or {}
    workflow_count = state.get("workflow_count", 0)
    cicd_analysis = state.get("cicd_analysis") or {}

    # 判断成功/失败
    if cicd_analysis.get("status") != "failed" and not state.get("errors"):
        cicd_analysis = {
            "status": "success",
            "workflows_count": workflow_count,
            "actions_count": len(ci_data.get("actions", [])),
            "ci_data_path": state.get("ci_data_path"),
            "report_path": state.get("cicd_report_md"),
            "architecture_json_path": f"{output_dir}/cicd/architecture.json" if output_dir else None,
        }

    return {
        "cicd_analysis": cicd_analysis,
        "ci_data": ci_data,
        "ci_data_path": state.get("ci_data_path"),
        "workflow_count": workflow_count,
        "actions_count": len(ci_data.get("actions", [])),
        "cicd_rounds_data": state.get("cicd_rounds_data"),
        "cicd_assembled_data": state.get("cicd_assembled_data"),
        "cicd_batch_outputs_data": state.get("cicd_batch_outputs_data"),
        "architecture_json": state.get("architecture_json"),
        "architecture_json_path": state.get("architecture_json_path"),
        "cicd_report_md": state.get("cicd_report_md"),
        "analysis_summary": state.get("analysis_summary"),
        "section_assignment_result": state.get("section_assignment_result"),
        "organized_stage_details": state.get("organized_stage_details"),
        "report_artifacts": state.get("report_artifacts"),
        "contract_check_result": state.get("contract_check_result"),
        "validation_result": state.get("validation_result"),
        "errors": state.get("errors", []),
    }


def _create_ai_node(agent, studio_mode: bool = False):
    """创建 AIAgent 节点 — 输出过滤保证并行安全

    只返回 AI 拥有的字段 + errors（reducer），避免并行执行时
    与 CICD 节点产生 InvalidUpdateError。
    """
    def node(state: EvaluatorState) -> EvaluatorState:
        from evaluator.core.routes import prepare_ai_retry
        state = _ensure_interactive_mode(state, studio_mode=studio_mode)

        ai_review = state.get("ai_review_result") or {}
        if ai_review.get("needs_retry"):
            retry_updates = prepare_ai_retry(state)
            state = {**state, **retry_updates}

        state = {**state, "ai_retry_count": 0}
        result = agent.safe_run(state)

        # 过滤输出：只返回 AI 拥有的字段
        return _select_ai_output(result)
    return node


def _select_ai_output(state: EvaluatorState) -> Dict[str, Any]:
    """从 state 中提取 AI 拥有的字段（字段列表与 _ai_finalize_impl 一致）"""
    return {
        "ai_data": state.get("ai_data"),
        "ai_data_path": state.get("ai_data_path"),
        "ai_item_count": state.get("ai_item_count", 0),
        "ai_strategy": state.get("ai_strategy"),
        "ai_rounds_data": state.get("ai_rounds_data"),
        "ai_assembled_data": state.get("ai_assembled_data"),
        "ai_batch_outputs_data": state.get("ai_batch_outputs_data"),
        "ai_item_summary_cards": state.get("ai_item_summary_cards"),
        "ai_domain_mapping_data": state.get("ai_domain_mapping_data"),
        "ai_organized_domain_details": state.get("ai_organized_domain_details"),
        "ai_structural_features": state.get("ai_structural_features"),
        "ai_quality_check_result": state.get("ai_quality_check_result"),
        "ai_report_md": state.get("ai_report_md"),
        "ai_analysis_summary": state.get("ai_analysis_summary"),
        "ai_retry_count": state.get("ai_retry_count", 0),
        "errors": state.get("errors", []),
    }


# ─── CICD Wrapper Sub-Graph ───


def _cicd_prep(state: EvaluatorState) -> EvaluatorState:
    """CICD 预处理节点

    职责：
    1. run_cicd=False 检查 → 跳过 core（与 _ai_prep 对称）
    2. project_path 前置检查（缺失时设置 failed 状态，跳过 core）
    3. Banner 打印
    4. Reviewer 触发的外层重试预处理
    5. cicd_retry_count 重置
    6. architecture_json_path 设置
    """
    try:
        from evaluator.core.routes import prepare_cicd_reviewer_retry

        # run_cicd=False 时快速跳过，与 _ai_prep 对称
        if not state.get("run_cicd", True):
            return {
                "cicd_analysis": {"status": "no_cicd", "message": "run_cicd=False，跳过 CICD 分析"},
                "workflow_count": 0,
            }

        # project_path 前置检查
        project_path = state.get("project_path")
        if not project_path:
            return {
                "cicd_analysis": {"status": "failed", "error": "项目路径未设置"},
                "errors": state.get("errors", []) + ["CICDAgent: 项目路径未设置"],
            }

        print(f"\n{'='*50}")
        print("  CI/CD 架构分析 (Agent 架构)")
        print(f"{'='*50}")

        # Reviewer 触发的外层重试预处理
        updates = {}
        cicd_review = state.get("cicd_review_result") or {}
        if cicd_review.get("needs_retry"):
            retry_updates = prepare_cicd_reviewer_retry(state)
            updates.update(retry_updates)
            # 补设 cicd_retry_hint（镜像 _ai_prep reviewer 外层路径，对齐 AI：
            # reviewer 触发外层重试时把上轮问题带给 LLM，避免 CICD 盲重试）
            retry_count = state.get("cicd_reviewer_retry_count", 0)
            issues = [
                i.get("message", str(i))
                for i in cicd_review.get("issues", [])
                if i.get("severity") != "warning"
            ]
            updates["cicd_retry_hint"] = {
                "previous_issues": issues[:5],
                "attempt": retry_count + 1,
            }
        else:
            updates["cicd_retry_count"] = 0

        # architecture_json_path 设置
        storage_dir = state.get("storage_dir")
        updates["architecture_json_path"] = f"{storage_dir}/cicd/architecture.json" if storage_dir else None

        return updates
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {
            "cicd_analysis": {"status": "failed", "error": str(e)},
            "errors": state.get("errors", []) + [f"CICDPrep: {type(e).__name__}: {e}"],
        }


def _route_after_cicd_prep(state: EvaluatorState) -> Literal["cicd_core", "finalize"]:
    """project_path 缺失或 run_cicd=False 时跳过 core 直接进入 finalize"""
    status = state.get("cicd_analysis", {}).get("status")
    if status in ("failed", "no_cicd"):
        return "finalize"
    return "cicd_core"


def _cicd_finalize(state: EvaluatorState) -> EvaluatorState:
    """CICD 后处理节点 — 选择性字段提取（不使用 **state，保证并行安全）

    只返回 CICD 拥有的字段，避免并行执行时与 AI 子图产生 InvalidUpdateError。
    字段列表与 CICDAgent.run() 保持一致。
    """
    try:
        return _cicd_finalize_impl(state)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {
            "cicd_analysis": {"status": "failed", "error": str(e)},
            "errors": state.get("errors", []) + [f"CICDFinalize: {type(e).__name__}: {e}"],
        }


def _cicd_finalize_impl(state: EvaluatorState) -> EvaluatorState:
    # prep 阶段失败（project_path 缺失）
    if state.get("cicd_analysis", {}).get("status") == "failed":
        return {
            "cicd_analysis": state["cicd_analysis"],
            "errors": state.get("errors", []),
        }

    # 检查重试需求
    retry_result = state.get("cicd_retry_result") or {}
    if retry_result.get("requested"):
        retry_reason = retry_result.get("retry_reason", "未知原因")
        print(f"  [CICDAgent] 检测到需要重试: {retry_reason}")
        return {
            "cicd_analysis": {"status": "failed", "error": retry_reason},
            "errors": state.get("errors", []),
        }

    # 检查错误
    if state.get("errors"):
        return {
            "cicd_analysis": {"status": "failed", "error": str(state.get("errors"))},
            "ci_data": state.get("ci_data"),
            "ci_data_path": state.get("ci_data_path"),
            "workflow_count": state.get("workflow_count", 0),
            "cicd_rounds_data": state.get("cicd_rounds_data"),
            "cicd_assembled_data": state.get("cicd_assembled_data"),
            "cicd_batch_outputs_data": state.get("cicd_batch_outputs_data"),
            "architecture_json": state.get("architecture_json"),
            "architecture_json_path": state.get("architecture_json_path"),
            "cicd_report_md": state.get("cicd_report_md"),
            "analysis_summary": state.get("analysis_summary"),
            "section_assignment_result": state.get("section_assignment_result"),
            "organized_stage_details": state.get("organized_stage_details"),
            "report_artifacts": state.get("report_artifacts"),
            "contract_check_result": state.get("contract_check_result"),
            "validation_result": state.get("validation_result"),
            "errors": state.get("errors", []),
        }

    # 成功
    storage_dir = state.get("storage_dir")
    project_path = state.get("project_path")
    output_dir = storage_dir or project_path
    workflow_count = state.get("workflow_count", 0)
    ci_data = state.get("ci_data", {})
    actions_count = len(ci_data.get("actions", []))

    # 直接透传已有状态：no_cicd 已在 DataExtractionAgent 或 _cicd_prep 里设置好
    existing_status = state.get("cicd_analysis", {}).get("status")
    cicd_status = existing_status if existing_status == "no_cicd" else "success"
    if cicd_status == "no_cicd":
        print(f"\n{'='*50}")
        print("  CI/CD 分析完成（无工作流）")
        print(f"{'='*50}")
    else:
        print(f"\n{'='*50}")
        print("  CI/CD 分析完成!")
        print(f"{'='*50}")

    return {
        "cicd_analysis": {
            "status": cicd_status,
            "workflows_count": workflow_count,
            "actions_count": actions_count,
            "ci_data_path": state.get("ci_data_path"),
            "report_path": state.get("cicd_report_md"),
            "architecture_json_path": state.get("architecture_json_path"),
            "analysis_summary_path": f"{output_dir}/cicd/analysis_summary.json",
        },
        "ci_data": ci_data,
        "ci_data_path": state.get("ci_data_path"),
        "workflow_count": workflow_count,
        "cicd_rounds_data": state.get("cicd_rounds_data"),
        "cicd_assembled_data": state.get("cicd_assembled_data"),
        "cicd_batch_outputs_data": state.get("cicd_batch_outputs_data"),
        "architecture_json": state.get("architecture_json"),
        "architecture_json_path": state.get("architecture_json_path"),
        "cicd_report_md": state.get("cicd_report_md"),
        "analysis_summary": state.get("analysis_summary"),
        "section_assignment_result": state.get("section_assignment_result"),
        "organized_stage_details": state.get("organized_stage_details"),
        "report_artifacts": state.get("report_artifacts"),
        "contract_check_result": state.get("contract_check_result"),
        "validation_result": state.get("validation_result"),
        "errors": state.get("errors", []),
    }


def _create_cicd_subgraph(cicd_orchestrator, studio_mode: bool = False):
    """创建 CICD 包装子图 — Studio 可展开查看内部节点

    结构：prep → cicd_core → finalize

    - prep:      project_path 检查 + 重试预处理 + architecture_json_path
    - cicd_core: 直接嵌入的编译后子图（Studio 可展开内部子 agent）
    - finalize:  选择性字段提取（保证并行安全）
    """
    if not HAS_LANGGRAPH:
        return None
    if not cicd_orchestrator or not cicd_orchestrator.graph:
        return None

    from langgraph.graph import StateGraph as SG, END as E

    wrapper = SG(EvaluatorState)
    wrapper.add_node("prep", _cicd_prep)
    wrapper.add_node("finalize", _cicd_finalize)
    wrapper.add_node("cicd_core", cicd_orchestrator.graph)

    wrapper.set_entry_point("prep")
    wrapper.add_conditional_edges(
        "prep",
        _route_after_cicd_prep,
        {"cicd_core": "cicd_core", "finalize": "finalize"},
    )
    wrapper.add_edge("cicd_core", "finalize")
    wrapper.add_edge("finalize", E)

    return wrapper.compile()


# ─── AI Wrapper Sub-Graph ───


def _ai_prep(state: EvaluatorState) -> EvaluatorState:
    """AI 预处理节点

    职责：
    1. run_ai=False 检查 → 跳过 core
    2. project_path 前置检查
    3. Banner 打印
    4. Reviewer 触发的外层重试预处理
    5. ai_retry_count 重置
    """
    try:
        # run_ai=False 时快速跳过，外层只看 ai_analysis_summary，不看 ai_strategy
        if not state.get("run_ai", True):
            return {
                "ai_analysis_summary": {"status": "no_ai", "message": "run_ai=False，跳过 AI 分析"},
                "ai_item_count": 0,
            }

        # project_path 前置检查
        project_path = state.get("project_path")
        if not project_path:
            return {
                "ai_analysis_summary": {"status": "failed", "error": "项目路径未设置"},
                "errors": state.get("errors", []) + ["AIAgent: 项目路径未设置"],
            }

        print(f"\n{'='*50}")
        print("  AI 工程化分析 (Agent 架构)")
        print(f"{'='*50}")

        # Reviewer 触发的外层重试预处理（内联 prepare_ai_retry 逻辑）
        updates = {}
        ai_review = state.get("ai_review_result") or {}
        if ai_review.get("needs_retry"):
            retry_count = state.get("ai_reviewer_retry_count", 0)
            issues = [
                i.get("message", str(i))
                for i in ai_review.get("issues", [])
                if i.get("severity") != "warning"
            ]
            updates["ai_reviewer_retry_count"] = retry_count + 1
            updates["ai_retry_hint"] = {
                "previous_issues": issues[:5],
                "previous_warnings": [],
                "attempt": retry_count + 1,
            }

        updates["ai_retry_count"] = 0
        return updates
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {
            "errors": state.get("errors", []) + [f"AIPrep: {type(e).__name__}: {e}"],
        }


def _route_after_ai_prep(state: EvaluatorState) -> Literal["ai_core", "finalize"]:
    """run_ai=False 或 project_path 缺失时跳过 core（与 _route_after_cicd_prep 对称）"""
    status = state.get("ai_analysis_summary", {}).get("status")
    if status in ("no_ai", "failed"):
        return "finalize"
    return "ai_core"


def _ai_finalize(state: EvaluatorState) -> EvaluatorState:
    """AI 后处理节点 — 选择性字段提取（不使用 **state，保证并行安全）

    只返回 AI 拥有的字段，字段列表与 AIAgent.run() 保持一致。
    """
    try:
        return _ai_finalize_impl(state)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {
            "errors": state.get("errors", []) + [f"AIFinalize: {type(e).__name__}: {e}"],
        }


def _ai_finalize_impl(state: EvaluatorState) -> EvaluatorState:
    result_errors = state.get("errors", [])
    report_md = state.get("ai_report_md")

    # 直接透传已有状态：no_ai 已在 AIDataExtractionAgent 或 _ai_prep 里设置好
    ai_summary = state.get("ai_analysis_summary") or {}
    # 兜底：有报告但无 summary 状态时补 success；无报告且无状态时说明子图内部出错
    if report_md and not ai_summary.get("status"):
        ai_summary = {**ai_summary, "status": "success"}
    elif not report_md and not ai_summary.get("status"):
        ai_summary = {"status": "failed", "item_count": state.get("ai_item_count", 0)}

    print(f"\n{'='*50}")
    if report_md:
        print(f"  AI 工程化分析完成! ({state.get('ai_item_count', 0)} items)")
    else:
        status = ai_summary.get("status", "unknown")
        print(f"  AI 工程化分析未产出报告 (status={status})")
        if result_errors:
            seen = set()
            for err in result_errors:
                if err not in seen:
                    seen.add(err)
                    print(f"    [ERROR] {err}")
    print(f"{'='*50}")

    return {
        "ai_data": state.get("ai_data"),
        "ai_data_path": state.get("ai_data_path"),
        "ai_item_count": state.get("ai_item_count", 0),
        "ai_strategy": state.get("ai_strategy"),
        "ai_rounds_data": state.get("ai_rounds_data"),
        "ai_assembled_data": state.get("ai_assembled_data"),
        "ai_batch_outputs_data": state.get("ai_batch_outputs_data"),
        "ai_item_summary_cards": state.get("ai_item_summary_cards"),
        "ai_domain_mapping_data": state.get("ai_domain_mapping_data"),
        "ai_organized_domain_details": state.get("ai_organized_domain_details"),
        "ai_structural_features": state.get("ai_structural_features"),
        "ai_quality_check_result": state.get("ai_quality_check_result"),
        "ai_report_md": report_md,
        "ai_analysis_summary": ai_summary,
        "ai_retry_count": state.get("ai_retry_count", 0),
        "errors": result_errors,
    }



def _create_ai_subgraph(ai_orchestrator, studio_mode: bool = False):
    """创建 AI 包装子图 — Studio 可展开查看内部节点

    结构：prep → ai_core → finalize

    - prep:      run_ai/project_path 检查 + 重试预处理
    - ai_core:   直接嵌入的编译后子图（Studio 可展开内部子 agent）
    - finalize:  选择性字段提取（保证并行安全）
    """
    if not HAS_LANGGRAPH:
        return None
    if not ai_orchestrator or not ai_orchestrator.graph:
        return None

    from langgraph.graph import StateGraph as SG, END as E

    wrapper = SG(EvaluatorState)
    wrapper.add_node("prep", _ai_prep)
    wrapper.add_node("finalize", _ai_finalize)
    wrapper.add_node("ai_core", ai_orchestrator.graph)

    wrapper.set_entry_point("prep")
    wrapper.add_conditional_edges(
        "prep",
        _route_after_ai_prep,
        {"ai_core": "ai_core", "finalize": "finalize"},
    )
    wrapper.add_edge("ai_core", "finalize")
    wrapper.add_edge("finalize", E)

    return wrapper.compile()


def _create_reporter_node(agent, studio_mode: bool = False):
    """创建 ReporterAgent 节点"""
    def node(state: EvaluatorState) -> EvaluatorState:
        state = _ensure_interactive_mode(state, studio_mode=studio_mode)
        return agent.safe_run(state)
    return node
