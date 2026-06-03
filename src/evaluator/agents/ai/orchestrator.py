"""AI Orchestrator - AI 分析子图编排器

拓扑顺序：extract → plan → invoke_multi_round → check_multi_round → build_batch_input → invoke_batch → merge → check → organize → summary → report → END

关键设计：
- invoke 拆分为 invoke_multi_round 和 invoke_batch，避免 rounds 质量问题浪费 batch token
- check_multi_round 在 batch 执行前校验 rounds 质量和 domain_mapping 覆盖率
- summary 在 report 之前（summary 产出评分，report 消费评分）
- ai_item_count == 0 时快速 skip
- 重试从 invoke_multi_round 节点开始（带 ai_retry_hint）
"""
from typing import Any, Dict, Literal, Optional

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

from evaluator.agents.base_agent import BaseAgent, AgentMeta
from evaluator.state import EvaluatorState
from evaluator.agents.ai.ai_data_extraction_agent import AIDataExtractionAgent
from evaluator.agents.ai.ai_analysis_planning_agent import AIAnalysisPlanningAgent
from evaluator.agents.ai.ai_llm_invocation_agent import AILLMInvocationAgent, AILLMMultiRoundAgent, AILLMBatchAgent
from evaluator.agents.ai.ai_multi_round_check_agent import AIMultiRoundCheckAgent
from evaluator.agents.ai.ai_batch_input_build_agent import AIBatchInputBuildAgent
from evaluator.agents.ai.ai_result_merging_agent import AIResultMergingAgent
from evaluator.agents.ai.ai_quality_check_agent import AIQualityCheckAgent
from evaluator.agents.ai.ai_retry_handling_agent import AIRetryHandlingAgent
from evaluator.agents.ai.ai_stage_organization_agent import AIStageOrganizationAgent
from evaluator.agents.ai.ai_summary_generation_agent import AISummaryGenerationAgent
from evaluator.agents.ai.ai_report_generation_agent import AIReportGenerationAgent


class AIOrchestrator(BaseAgent):
    """AI 分析编排器

    编排 AI 分析子图的完整执行流程。
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIOrchestrator",
            description="AI 分析子图编排器",
            category="orchestrator",
            inputs=["project_path", "storage_dir", "llm"],
            outputs=["ai_report_md", "ai_analysis_summary", "ai_domain_mapping_data"],
            dependencies=[],
        )

    def __init__(self, llm: Optional[Any] = None):
        super().__init__()
        self.llm = llm

        # Initialize sub-agents
        self.data_extraction = AIDataExtractionAgent()
        self.planning = AIAnalysisPlanningAgent()
        self.invocation = AILLMInvocationAgent(llm=llm)  # kept for backward compatibility
        self.invoke_multi_round = AILLMMultiRoundAgent(llm=llm)
        self.invoke_batch = AILLMBatchAgent(llm=llm)
        self.multi_round_check = AIMultiRoundCheckAgent()
        self.batch_input_build = AIBatchInputBuildAgent()
        self.merging = AIResultMergingAgent()
        self.quality_check = AIQualityCheckAgent()
        self.retry_handling = AIRetryHandlingAgent(llm=llm)
        self.stage_organization = AIStageOrganizationAgent()
        self.summary_generation = AISummaryGenerationAgent(llm=llm)
        self.report_generation = AIReportGenerationAgent()

        if HAS_LANGGRAPH:
            self.graph = self._create_graph()
        else:
            self.graph = None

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

    def _create_graph(self):
        """创建 LangGraph 子图

        流程: extract → plan → invoke_multi_round → check_multi_round → build_batch_input → invoke_batch → merge → check → organize → summary → report
        """
        if not HAS_LANGGRAPH:
            raise ImportError("LangGraph 未安装，无法创建 AI 子图")

        workflow = StateGraph(EvaluatorState)

        # Add nodes
        workflow.add_node("extract", self._wrap(self.data_extraction))
        workflow.add_node("plan", self._wrap(self.planning))
        workflow.add_node("invoke_multi_round", self._wrap(self.invoke_multi_round))
        workflow.add_node("check_multi_round", self._wrap(self.multi_round_check))
        workflow.add_node("build_batch_input", self._wrap(self.batch_input_build))
        workflow.add_node("invoke_batch", self._wrap(self.invoke_batch))
        workflow.add_node("merge", self._wrap(self.merging))
        workflow.add_node("check", self._wrap(self.quality_check))
        workflow.add_node("retry", self._wrap(self.retry_handling))
        workflow.add_node("organize", self._wrap(self.stage_organization))
        workflow.add_node("summary", self._wrap(self.summary_generation))
        workflow.add_node("report", self._wrap(self.report_generation))
        workflow.add_node("fail_finalize", self._fail_finalize)

        # Set entry point
        workflow.set_entry_point("extract")

        # Add edges
        workflow.add_conditional_edges(
            "extract",
            self._route_after_extract,
            {"continue": "plan", "skip": END},
        )
        workflow.add_conditional_edges(
            "plan",
            self._route_after_plan,
            {"continue": "invoke_multi_round", "skip": END},
        )
        workflow.add_edge("invoke_multi_round", "check_multi_round")
        workflow.add_conditional_edges(
            "check_multi_round",
            self._route_after_multi_round_check,
            {"continue": "build_batch_input", "retry": "retry"},
        )
        workflow.add_conditional_edges(
            "build_batch_input",
            self._route_after_batch_input,
            {"continue": "invoke_batch", "retry": "retry"},
        )
        workflow.add_edge("invoke_batch", "merge")
        workflow.add_edge("merge", "check")
        workflow.add_conditional_edges(
            "check",
            self._route_after_check,
            {"continue": "organize", "retry": "retry"},
        )
        workflow.add_conditional_edges(
            "retry",
            self._route_after_retry,
            {"invoke_multi_round": "invoke_multi_round", "fail": "fail_finalize"},
        )
        workflow.add_edge("organize", "summary")
        workflow.add_edge("summary", "report")
        workflow.add_edge("report", END)
        workflow.add_edge("fail_finalize", END)

        return workflow.compile()

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """执行 AI 分析子图"""
        if not HAS_LANGGRAPH:
            return self._run_fallback(state)

        result = self.graph.invoke(state)
        return result

    def _run_fallback(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """LangGraph 不可用时的顺序 fallback"""
        state = self.data_extraction.safe_run(state)
        if state.get("ai_strategy") == "skip":
            return state

        state = self.planning.safe_run(state)
        state = self.invoke_multi_round.safe_run(state)
        state = self.multi_round_check.safe_run(state)
        state = self.batch_input_build.safe_run(state)
        state = self.invoke_batch.safe_run(state)
        state = self.merging.safe_run(state)
        state = self.quality_check.safe_run(state)
        state = self.stage_organization.safe_run(state)
        state = self.summary_generation.safe_run(state)
        state = self.report_generation.safe_run(state)
        return state

    # ─── Route methods ───

    @staticmethod
    def _route_after_extract(state: Dict) -> Literal["continue", "skip"]:
        if state.get("ai_item_count", 0) == 0 or state.get("ai_strategy") == "skip":
            return "skip"
        return "continue"

    @staticmethod
    def _route_after_plan(state: Dict) -> Literal["continue", "skip"]:
        if state.get("ai_strategy") == "skip":
            return "skip"
        return "continue"

    @staticmethod
    def _route_after_multi_round_check(state: Dict) -> Literal["continue", "retry"]:
        check_result = state.get("ai_multi_round_check_result") or {}
        if check_result.get("status") == "failed":
            return "retry"
        return "continue"

    @staticmethod
    def _route_after_batch_input(state: Dict) -> Literal["continue", "retry"]:
        ctx = state.get("ai_batch_input_context") or {}
        if ctx.get("context_status") == "incomplete":
            return "retry"
        return "continue"

    @staticmethod
    def _route_after_check(state: Dict) -> Literal["continue", "retry"]:
        quality = state.get("ai_quality_check_result") or {}
        if quality.get("needs_retry"):
            return "retry"
        return "continue"

    @staticmethod
    def _route_after_retry(state: Dict) -> Literal["invoke_multi_round", "fail"]:
        retry_result = state.get("ai_retry_result") or {}
        if retry_result.get("exhausted"):
            return "fail"
        if retry_result.get("requested"):
            return "invoke_multi_round"
        return "fail"

    @_traceable(name="AI_fail_finalize", run_type="chain", tags=["agent", "ai_orchestrator"])
    def _fail_finalize(self, state: Dict) -> Dict[str, Any]:
        """失败终止节点"""
        retry_count = state.get("ai_retry_count", 0)
        errors = list(state.get("errors") or [])
        errors.append(f"AIAnalysis: check 重试耗尽 ({retry_count} 次)，退出子图")
        return {
            **state,
            "ai_report_md": None,
            "ai_analysis_summary": {
                "status": "failed",
                "item_count": state.get("ai_item_count", 0),
                "retry_count": retry_count,
            },
            "errors": errors,
        }
