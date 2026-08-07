"""统一状态定义 - LangGraph图中各Agent共享的数据

设计原则:
1. 所有字段都有明确的类型
2. 可变集合使用Reducer自动合并
3. 字段按功能分组

Reducer使用:
- errors: Annotated[List[str], merge_errors]  # 多节点追加错误
- completed_steps: Annotated[List[str], merge_steps]  # 多节点去重合并
- warnings: Annotated[List[str], merge_warnings]  # 多节点追加警告
"""
from typing import TypedDict, Optional, Any, List, Dict, Annotated



# === Reducer函数 ===
def merge_errors(left: List[str], right: List[str]) -> List[str]:
    """错误列表reducer - 追加合并并去重（与 merge_steps 语义一致）

    用于多节点返回错误时自动合并。去重避免节点返回含历史 list 时
    被 reducer 二次追加导致的重复累积（如 fail_finalize 的「重试耗尽」重复多次）。
    """
    seen = set(left)
    return left + [x for x in right if x not in seen and not seen.add(x)]


def merge_steps(left: List[str], right: List[str]) -> List[str]:
    """完成步骤reducer - 去重合并（保持顺序）
    
    用于多节点返回completed_steps时去重。
    """
    return list(dict.fromkeys(left + right))


def merge_warnings(left: List[str], right: List[str]) -> List[str]:
    """警告列表reducer - 追加合并
    
    用于多节点追加警告。
    """
    return left + right


def merge_lists(left: list, right: list) -> list:
    """通用列表reducer - 追加合并"""
    return left + right


def keep_last(left, right):
    """保留后者 reducer - 用于并行安全

    语义等同于默认的"新值覆盖旧值"，但显式声明为 reducer 后，
    LangGraph 在并行节点同时写入同一 key 时不会报 InvalidUpdateError。
    """
    return right


class EvaluatorState(TypedDict, total=False):
    """统一状态定义 - 合并原EvaluatorState和CICDState

    使用Reducer的字段会在多节点更新时自动合并。
    所有字段都使用 Annotated reducer 以支持并行节点安全写入：
    - 业务语义的 reducer: merge_errors, merge_steps, merge_warnings
    - 通用"新值覆盖旧值" reducer: keep_last（并行安全兜底）
    """

    # ========== UI管理 ==========
    ui_manager: Annotated[Optional[Any], keep_last]

    # ========== 用户输入 ==========
    user_input: Annotated[Optional[str], keep_last]
    intent: Annotated[Optional[str], keep_last]
    params: Annotated[Dict[str, Any], keep_last]

    # ========== 上下文信息 ==========
    known_projects: Annotated[List[str], keep_last]
    context: Annotated[Dict[str, Any], keep_last]

    # ========== 项目信息 ==========
    project_name: Annotated[Optional[str], keep_last]
    project_path: Annotated[Optional[str], keep_last]
    project_url: Annotated[Optional[str], keep_last]
    display_name: Annotated[Optional[str], keep_last]

    # ========== 存储信息 ==========
    storage_version_id: Annotated[Optional[str], keep_last]
    storage_dir: Annotated[Optional[str], keep_last]

    # ========== 加载阶段 ==========
    clone_status: Annotated[Optional[str], keep_last]
    clone_error: Annotated[Optional[str], keep_last]

    # ========== CI/CD数据 (合并CICDState) ==========
    ci_data: Annotated[Optional[Dict], keep_last]
    ci_data_path: Annotated[Optional[str], keep_last]
    workflow_count: Annotated[int, keep_last]
    actions_count: Annotated[int, keep_last]

    # ========== 分析策略 ==========
    strategy: Annotated[Optional[str], keep_last]  # single/parallel/skip
    prompts: Annotated[List[str], keep_last]
    llm_responses: Annotated[List[Dict[str, Any]], keep_last]
    merged_response: Annotated[Optional[str], keep_last]
    # CICD规划字段
    batch_files: Annotated[List[str], keep_last]  # 批处理文件列表
    batch_inputs: Annotated[List[Dict[str, Any]], keep_last]  # 批处理输入元数据（包含 phase_b_entities）
    prompt_strategy: Annotated[str, keep_last]  # 提示词策略
    main_rounds: Annotated[List[str], keep_last]  # 主轮次列表
    main_system_prompt: Annotated[str, keep_last]  # 主系统提示
    cicd_global_context: Annotated[Optional[str], keep_last]  # 多轮与分批共享的全局上下文

    # ========== 分析结果 ==========
    cicd_analysis: Annotated[Optional[Dict], keep_last]
    validation_result: Annotated[Optional[Dict], keep_last]
    contract_check_result: Annotated[Optional[Dict], keep_last]
    multi_round_check_result: Annotated[Optional[Dict], keep_last]
    cicd_report_md: Annotated[Optional[str], keep_last]
    report_html: Annotated[Optional[str], keep_last]
    architecture_json: Annotated[Optional[Dict], keep_last]
    analysis_summary: Annotated[Optional[Dict], keep_last]
    cicd_rounds_data: Annotated[Optional[Dict[str, Any]], keep_last]
    cicd_batch_outputs_data: Annotated[Optional[Dict[str, Any]], keep_last]
    _parsed_main_data: Annotated[Optional[Dict[str, Any]], keep_last]  # MultiRound → BatchInputBuild 传递
    _round_responses: Annotated[Optional[List[str]], keep_last]  # MultiRound → Batch 传递
    batch_input_context: Annotated[Optional[Dict[str, Any]], keep_last]
    cicd_assembled_data: Annotated[Optional[Dict[str, Any]], keep_last]
    cicd_retry_result: Annotated[Optional[Dict[str, Any]], keep_last]
    cicd_failure_data: Annotated[Optional[Dict[str, Any]], keep_last]
    report_contract: Annotated[Optional[Dict[str, Any]], keep_last]
    cicd_stage_mapping_data: Annotated[Optional[Dict[str, Any]], keep_last]
    workflow_details_data: Annotated[Optional[Dict[str, Any]], keep_last]
    script_analysis_data: Annotated[Optional[Dict[str, Any]], keep_last]
    section_assignment_result: Annotated[Optional[Dict[str, Any]], keep_last]
    report_artifacts: Annotated[Optional[Dict[str, Any]], keep_last]
    organized_stage_details: Annotated[Optional[Dict[str, Any]], keep_last]
    # CICD结果字段
    key_configs: Annotated[List[Dict[str, str]], keep_last]  # 关键配置列表
    architecture_json_path: Annotated[Optional[str], keep_last]  # 架构JSON文件路径

    # ========== Review结果 ==========
    review_result: Annotated[Optional[Dict], keep_last]
    review_issues: Annotated[List[Dict], keep_last]
    review_metrics: Annotated[Optional[Dict[str, Any]], keep_last]
    prev_review_issue_signature: Annotated[Optional[str], keep_last]
    corrected_report: Annotated[Optional[str], keep_last]
    cicd_review_result: Annotated[Optional[Dict], keep_last]    # CICD 审查子结果 {status, needs_retry, issues}
    ai_review_result: Annotated[Optional[Dict], keep_last]      # AI 审查子结果 {status, needs_retry, issues}
    fix_result: Annotated[Optional[Dict], keep_last]
    fix_attempt_count: Annotated[int, keep_last]
    interactive_mode: Annotated[Optional[bool], keep_last]    # 是否允许交互：Studio 默认 False，其它入口默认 True，可被环境变量覆盖

    # ========== 智能Agent输出 ==========
    similar_projects: Annotated[List[Dict], keep_last]
    comparison_suggestions: Annotated[List[Dict], keep_last]
    project_trends: Annotated[Optional[Dict], keep_last]
    recommendations: Annotated[List[Dict], keep_last]
    quick_wins: Annotated[List[Dict], keep_last]
    reflection_result: Annotated[Optional[Dict], keep_last]
    best_practices: Annotated[List[Dict], keep_last]  # RecommendationAgent 输出的最佳实践列表

    # ========== 处理器输出 ==========
    list_result: Annotated[Optional[Dict], keep_last]
    info_result: Annotated[Optional[Dict], keep_last]
    delete_result: Annotated[Optional[Dict], keep_last]
    help_result: Annotated[Optional[Dict], keep_last]
    insights_result: Annotated[Optional[Dict], keep_last]
    recommend_result: Annotated[Optional[Dict], keep_last]
    similar_result: Annotated[Optional[Dict], keep_last]
    analyzers_result: Annotated[Optional[Dict], keep_last]
    version_result: Annotated[Optional[Dict], keep_last]
    clear_result: Annotated[Optional[Dict], keep_last]
    quit_result: Annotated[Optional[Dict], keep_last]

    # ========== 控制流 ==========
    should_download: Annotated[Optional[bool], keep_last]
    current_step: Annotated[Optional[str], keep_last]
    orchestrator_decision: Annotated[Optional[Dict], keep_last]

    # ========== 完成步骤 (使用业务Reducer) ==========
    completed_steps: Annotated[List[str], merge_steps]

    # ========== 重试控制 ==========
    retry_count: Annotated[int, keep_last]
    retry_mode: Annotated[Optional[str], keep_last]  # retry/supplement
    retry_issues: Annotated[List[Dict], keep_last]
    # ⚠️ 死字段：业务链路从不写入此字段，恒为 LangGraph channel 初始值（非 config.max_retries）。
    # 重试上限请读 config.max_retries（见 retry_handling_agent._build_retry_result / reviewer_agent 重试决策），
    # 勿用 state.get("max_retries")——未赋值 int channel 表现为 0，dict.get 的 default 形同虚设且无报错（历史 bug：CICD retry 首次失败即耗尽）。
    max_retries: Annotated[int, keep_last]

    # ========== CI/CD 重试控制 (兼容字段) ==========
    cicd_retry_mode: Annotated[Optional[str], keep_last]
    cicd_retry_issues: Annotated[List[Dict], keep_last]
    cicd_retry_count: Annotated[int, keep_last]
    cicd_existing_report: Annotated[Optional[str], keep_last]
    cicd_reviewer_retry_count: Annotated[int, keep_last]

    # ========== Review 重试控制 ==========
    review_retry_count: Annotated[int, keep_last]

    # ========== 错误和警告 (使用业务Reducer) ==========
    errors: Annotated[List[str], merge_errors]
    warnings: Annotated[List[str], merge_warnings]

    # ========== 对比功能 ==========
    project_a: Annotated[Optional[str], keep_last]
    project_b: Annotated[Optional[str], keep_last]
    version_a: Annotated[Optional[str], keep_last]
    version_b: Annotated[Optional[str], keep_last]
    dimensions: Annotated[Optional[List[str]], keep_last]
    comparison_result: Annotated[Optional[Dict], keep_last]
    comparison_dir: Annotated[Optional[str], keep_last]  # CompareAgent 输出的对比结果目录路径

    # ========== LLM配置 ==========
    llm: Annotated[Optional[Any], keep_last]
    llm_config: Annotated[Dict[str, Any], keep_last]

    # ========== AI 分析 ==========
    ai_data: Annotated[Optional[Dict], keep_last]
    ai_data_path: Annotated[Optional[str], keep_last]
    ai_item_count: Annotated[int, keep_last]
    ai_strategy: Annotated[Optional[str], keep_last]
    ai_global_context: Annotated[Optional[str], keep_last]
    ai_main_rounds: Annotated[List[str], keep_last]
    ai_main_system_prompt: Annotated[str, keep_last]
    ai_batch_files: Annotated[List[str], keep_last]
    ai_batch_inputs: Annotated[Optional[List[Dict[str, Any]]], keep_last]
    ai_prompts: Annotated[Optional[List[str]], keep_last]
    ai_prompt_strategy: Annotated[str, keep_last]
    ai_llm_responses: Annotated[List[Dict[str, Any]], keep_last]
    ai_rounds_data: Annotated[Optional[Dict[str, Any]], keep_last]
    ai_batch_outputs_data: Annotated[Optional[Dict[str, Any]], keep_last]
    ai_batch_input_context: Annotated[Optional[Dict[str, Any]], keep_last]
    ai_multi_round_check_result: Annotated[Optional[Dict[str, Any]], keep_last]  # 多轮检查 agent 产出
    ai_validation_result: Annotated[Optional[Dict[str, Any]], keep_last]  # 校验结果
    ai_failure_data: Annotated[Optional[Dict[str, Any]], keep_last]  # 失败数据
    ai_assembled_data: Annotated[Optional[Dict[str, Any]], keep_last]
    ai_item_summary_cards: Annotated[Optional[List[Dict[str, Any]]], keep_last]
    ai_domain_mapping_data: Annotated[Optional[Dict[str, Any]], keep_last]
    ai_organized_domain_details: Annotated[Optional[Dict[str, Any]], keep_last]
    ai_retry_result: Annotated[Optional[Dict[str, Any]], keep_last]
    ai_missing_items: Annotated[List[str], keep_last]  # 缺失的 items 列表（用于选择性重试）
    ai_analysis_summary: Annotated[Optional[Dict], keep_last]
    ai_report_md: Annotated[Optional[str], keep_last]
    ai_retry_count: Annotated[int, keep_last]
    ai_retry_hint: Annotated[Optional[Dict[str, Any]], keep_last]
    cicd_retry_hint: Annotated[Optional[Dict[str, Any]], keep_last]
    ai_reviewer_retry_count: Annotated[int, keep_last]
    ai_quality_check_result: Annotated[Optional[Dict], keep_last]
    ai_structural_features: Annotated[Optional[Dict], keep_last]

    # ========== 主图协调 ==========
    analysis_type: Annotated[Optional[str], keep_last]  # "cicd" | "ai" | "both"，由 finalize 节点设置
    overall_status: Annotated[Optional[Dict[str, Any]], keep_last]  # finalize 节点产出

    # ========== 触发控制 ==========
    run_cicd: Annotated[bool, keep_last]  # 是否运行 CICD 子图，默认 True
    run_ai: Annotated[bool, keep_last]    # 是否运行 AI 子图，默认 True


# === 向后兼容别名 ===
# 保留旧的字段名作为别名，便于逐步迁移
EvaluatorStateAlias = EvaluatorState
