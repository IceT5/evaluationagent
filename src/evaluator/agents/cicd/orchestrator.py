"""CI/CD 编排器 - 编排各个子 Agent

新的编排流程：
extract → plan → invoke → merge → check → cicd_summary → organize → report → END

可选分支：
- retry: 如果需要重试 (retry/supplement模式)
"""
from typing import Optional, Dict, Any, Literal

try:
    from langgraph.graph import StateGraph, END
    HAS_LANGGRAPH = True
except ImportError:
    HAS_LANGGRAPH = False

try:
    from langsmith import traceable as _traceable
    HAS_LANGSMITH = True
except ImportError:
    HAS_LANGSMITH = False
    def _traceable(**kwargs):
        def decorator(fn):
            return fn
        return decorator

try:
    from evaluator.llm import LLMClient
    HAS_LLM = True
except ImportError:
    HAS_LLM = False
    LLMClient = None

from evaluator.agents.base_agent import BaseAgent, AgentMeta
from evaluator.state import EvaluatorState
from .data_extraction_agent import DataExtractionAgent
from .analysis_planning_agent import AnalysisPlanningAgent
from .llm_invocation_agent import LLMInvocationAgent, LLMMultiRoundAgent, LLMBatchAgent
from .result_merging_agent import ResultMergingAgent
from .multi_round_check_agent import MultiRoundCheckAgent
from .quality_check_agent import QualityCheckAgent
from .retry_handling_agent import RetryHandlingAgent
from .stage_organization_agent import StageOrganizationAgent
from .report_generation_agent import ReportGenerationAgent
from .cicd_summary_generation_agent import CICDSummaryGenerationAgent


class BatchInputBuildAgent(BaseAgent):
    """构建 batch 输入契约对象

    从多轮对话产出中提取必需字段，构建 batch_input_context 契约。
    在 check_multi_round 之后、invoke_batch 之前运行。
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="BatchInputBuildAgent",
            description="构建 batch 输入契约对象",
            category="analysis",
            inputs=["_parsed_main_data", "ci_data", "key_configs", "cicd_global_context", "batch_files", "batch_inputs"],
            outputs=["batch_input_context", "cicd_stage_mapping_data"],
            dependencies=["MultiRoundCheckAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        parsed_main_data = state.get("_parsed_main_data") or {}
        ci_data = state.get("ci_data") or {}
        key_configs = state.get("key_configs") or []
        global_context = state.get("cicd_global_context") or ""
        batch_inputs = state.get("batch_inputs") or []
        batch_files = state.get("batch_files") or []

        # 构建 batch_input_context
        from evaluator.agents.cicd.llm_invocation_agent import build_batch_input_context, build_stage_mapping_data

        batch_input_context = build_batch_input_context(
            ci_data=ci_data,
            parsed_main_data=parsed_main_data,
            key_configs=key_configs,
            global_context=global_context,
            batch_files=[meta.get("path", "") for meta in batch_inputs] or batch_files,
        )

        # 构建 stage_mapping_data
        architecture_json = parsed_main_data.get("architecture_json") or {}
        cicd_stage_mapping_data = build_stage_mapping_data(
            ci_data=ci_data,
            parsed_main_data=parsed_main_data,
            architecture_json=architecture_json,
        )

        return {
            **state,
            "batch_input_context": batch_input_context,
            "cicd_stage_mapping_data": cicd_stage_mapping_data,
        }


class CICDOrchestrator(BaseAgent):
    """CI/CD 分析编排器

    使用 LangGraph 编排以下 Agent：
    - DataExtractionAgent: 数据提取
    - AnalysisPlanningAgent: 策略规划
    - LLMInvocationAgent: LLM 调用
    - ResultMergingAgent: 结果合并
    - QualityCheckAgent: 质量检查
    - RetryHandlingAgent: 重试处理（retry/supplement模式）
    - CICDSummaryGenerationAgent: Final Summary（Tool Use，在 organize 之前）
    - StageOrganizationAgent: 阶段组织
    - ReportGenerationAgent: 报告生成

    编排流程：
    extract → plan → invoke → merge → check → retry? → cicd_summary → organize → report → END
    """
    
    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="CICDOrchestrator",
            description="编排CI/CD分析子Agent",
            category="orchestration",
            inputs=["project_path", "storage_dir", "display_name"],
            outputs=["cicd_analysis", "cicd_report_md", "architecture_json"],
            dependencies=[
                "DataExtractionAgent",
                "AnalysisPlanningAgent",
                "LLMInvocationAgent",
                "ResultMergingAgent",
                "QualityCheckAgent",
                "RetryHandlingAgent",
                "CICDSummaryGenerationAgent",
                "StageOrganizationAgent",
                "ReportGenerationAgent",
            ],
        )
    
    def __init__(self, llm: Optional[Any] = None):
        super().__init__()
        self.llm = llm
        self._init_agents()
        
        if HAS_LANGGRAPH:
            self.graph = self._create_graph()
        else:
            self.graph = None
    
    def _init_agents(self):
        """初始化所有子Agent"""
        self.data_extraction = DataExtractionAgent()
        self.planning = AnalysisPlanningAgent()
        self.invocation = LLMInvocationAgent(self.llm)
        self.invoke_multi_round = LLMMultiRoundAgent(self.llm)
        self.invoke_batch = LLMBatchAgent(self.llm)
        self.batch_input_build = BatchInputBuildAgent()
        self.merging = ResultMergingAgent(self.llm)
        self.multi_round_check = MultiRoundCheckAgent()
        self.quality_check = QualityCheckAgent(self.llm)
        self.retry_handling = RetryHandlingAgent(self.llm)
        self.stage_organization = StageOrganizationAgent(self.llm)
        self.report_generation = ReportGenerationAgent()
        self.summary_generation = CICDSummaryGenerationAgent(self.llm)
    
    def _create_graph(self):
        """创建 LangGraph 工作流

        新流程：
        extract → plan → invoke_multi_round → check_multi_round → build_batch_input → invoke_batch → merge → check → cicd_summary → organize → report
        """
        if not HAS_LANGGRAPH:
            return None

        workflow = StateGraph(EvaluatorState)

        workflow.add_node("extract", self._wrap(self.data_extraction))
        workflow.add_node("plan", self._wrap(self.planning))
        workflow.add_node("invoke_multi_round", self._wrap(self.invoke_multi_round))
        workflow.add_node("check_multi_round", self._wrap(self.multi_round_check))
        workflow.add_node("build_batch_input", self._wrap(self.batch_input_build))
        workflow.add_node("invoke_batch", self._wrap(self.invoke_batch))
        workflow.add_node("merge", self._wrap(self.merging))
        workflow.add_node("check", self._wrap(self.quality_check))
        workflow.add_node("organize", self._wrap(self.stage_organization))
        workflow.add_node("retry", self._wrap(self.retry_handling))
        workflow.add_node("report", self._wrap(self.report_generation))
        workflow.add_node("cicd_summary", self._wrap(self.summary_generation))
        workflow.add_node("fail_finalize", self._fail_finalize)

        workflow.set_entry_point("extract")

        workflow.add_conditional_edges(
            "extract",
            self._route_after_extract,
            {"skip": END, "continue": "plan"}
        )

        workflow.add_conditional_edges(
            "plan",
            self._route_after_plan,
            {"skip": END, "continue": "invoke_multi_round"}
        )

        workflow.add_edge("invoke_multi_round", "check_multi_round")

        workflow.add_conditional_edges(
            "check_multi_round",
            self._route_after_multi_round_check,
            {
                "retry": "retry",
                "continue": "build_batch_input",
            }
        )

        workflow.add_conditional_edges(
            "build_batch_input",
            self._route_after_batch_input,
            {
                "retry": "retry",
                "continue": "invoke_batch",
            }
        )

        workflow.add_edge("invoke_batch", "merge")
        workflow.add_edge("merge", "check")

        workflow.add_conditional_edges(
            "check",
            self._route_after_check,
            {
                "retry": "retry",
                "cicd_summary": "cicd_summary",
            }
        )

        workflow.add_conditional_edges(
            "retry",
            self._route_after_retry,
            {"invoke_multi_round": "invoke_multi_round", "fail": "fail_finalize"}
        )

        workflow.add_edge("fail_finalize", END)
        workflow.add_edge("cicd_summary", "organize")
        workflow.add_edge("organize", "report")
        workflow.add_edge("report", END)

        return workflow.compile()
    
    def _wrap(self, agent):
        """包装 Agent 以适配 LangGraph
        
        使用 safe_run() 确保：
        - 完整的trace支持
        - 输入验证
        - 错误处理
        - 中断支持
        """
        def wrapper(state):
            return agent.safe_run(state)
        return wrapper
    
    def _route_after_extract(self, state: Dict[str, Any]) -> Literal["skip", "continue"]:
        """提取后的路由"""
        if state.get("strategy") == "skip" or state.get("workflow_count", 0) == 0:
            return "skip"
        return "continue"
    
    def _route_after_plan(self, state: Dict[str, Any]) -> Literal["skip", "continue"]:
        """规划后的路由"""
        if state.get("strategy") == "skip":
            return "skip"
        return "continue"
    
    def _route_after_check(self, state: Dict[str, Any]) -> Literal["retry", "cicd_summary"]:
        """质量检查后的路由：只依赖 contract_check_result 和 validation_result"""
        contract_check_result = state.get("contract_check_result", {})
        if contract_check_result.get("status") == "failed":
            return "retry"

        validation_result = state.get("validation_result", {})
        if validation_result.get("needs_retry"):
            return "retry"

        return "cicd_summary"

    def _route_after_multi_round_check(self, state: Dict[str, Any]) -> Literal["retry", "continue"]:
        """多轮对话校验后的路由：失败回 retry，通过则继续 build_batch_input"""
        check_result = state.get("multi_round_check_result", {})
        if check_result.get("status") == "failed":
            return "retry"
        return "continue"

    def _route_after_batch_input(self, state: Dict[str, Any]) -> Literal["retry", "continue"]:
        batch_input_context = state.get("batch_input_context", {})
        if batch_input_context.get("context_status") == "ready":
            return "continue"
        return "retry"
    
    @_traceable(name="CICD_fail_finalize", run_type="chain", tags=["agent", "cicd_orchestrator"])
    def _fail_finalize(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """子图失败终止节点：确保 cicd_analysis 始终被设置"""
        retry_count = state.get("cicd_retry_count", 0)
        errors = list(state.get("errors") or [])
        errors.append(f"CICDAnalysis: check 重试耗尽 ({retry_count} 次)，退出子图")
        return {
            **state,
            "cicd_analysis": {
                "status": "failed",
                "workflows_count": state.get("workflow_count", 0),
                "ci_data_path": state.get("ci_data_path"),
                "report_path": state.get("cicd_report_md"),
                "architecture_json_path": state.get("architecture_json_path"),
            },
            "errors": errors,
        }

    def _route_after_retry(self, state: Dict[str, Any]) -> Literal["invoke_multi_round", "fail"]:
        """重试处理后的路由"""
        retry_result = state.get("cicd_retry_result", {})
        if not retry_result.get("requested"):
            return "fail"
        if retry_result.get("exhausted"):
            return "fail"
        return "invoke_multi_round"
    
    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """执行 CI/CD 分析"""
        if self.graph:
            print(f"  [Orchestrator] 使用 LangGraph 执行")
            return self.graph.invoke(state)

        print(f"  [Orchestrator] LangGraph 不可用，返回失败")
        return {
            **state,
            "errors": state.get("errors", []) + ["CICDOrchestrator: LangGraph 不可用，禁止回退到 run_sequential"],
        }
