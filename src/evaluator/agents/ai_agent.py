"""AI 工程化分析 Agent - 分析项目的 AI Agent/Skill 配置

使用子 Agent 架构，由 AIOrchestrator 编排各个子 Agent：

1. AIDataExtractionAgent: 扫描 AI 配置文件
2. AIAnalysisPlanningAgent: 生成分析 prompt
3. AILLMInvocationAgent: 执行 LLM 调用（多轮 + batch + tool use）
4. AIBatchInputBuildAgent: 验证 batch 输入契约
5. AIResultMergingAgent: 合并 batch 输出
6. AIQualityCheckAgent: 质量检查
7. AIRetryHandlingAgent: 重试处理
8. AIStageOrganizationAgent: 按域组织结构
9. AISummaryGenerationAgent: 生成评分与建议
10. AIReportGenerationAgent: 生成 Markdown 报告

编排流程：
extract → plan → invoke → build_batch_input → merge → check → retry? → organize → summary → report
"""
from typing import Optional, Dict, Any

try:
    from evaluator.core.interrupt import InterruptException
    HAS_INTERRUPT = True
except ImportError:
    HAS_INTERRUPT = False
    InterruptException = Exception

from evaluator.agents.base_agent import BaseAgent, AgentMeta


class AIAgent(BaseAgent):
    """AI 工程化分析 Agent

    使用子 Agent 架构，由 AIOrchestrator 编排。

    输入（EvaluatorState）:
    - project_path: 项目路径
    - storage_dir: 存储目录
    - display_name: 显示名称

    输出（EvaluatorState）:
    - ai_report_md: AI 工程化分析报告
    - ai_analysis_summary: 评分与建议
    - errors: 错误列表
    """

    def __init__(self, llm: Optional[Any] = None):
        super().__init__()
        self.llm = llm
        self._orchestrator = None

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIAgent",
            description="分析项目的 AI Agent/Skill 配置",
            category="analysis",
            inputs=["project_path", "storage_dir", "display_name"],
            outputs=["ai_report_md", "ai_analysis_summary", "ai_data", "errors"],
            dependencies=["LoaderAgent"],
        )

    def _get_orchestrator(self):
        """延迟初始化编排器"""
        if self._orchestrator is None:
            from evaluator.agents.ai import AIOrchestrator
            self._orchestrator = AIOrchestrator(llm=self.llm)
        return self._orchestrator

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """执行 AI 工程化分析"""
        project_path = state.get("project_path")
        storage_dir = state.get("storage_dir")

        if not project_path:
            return {
                **state,
                "current_step": "ai",
                "errors": state.get("errors", []) + ["AIAgent: 项目路径未设置"],
            }

        # Check if AI analysis is disabled
        if not state.get("run_ai", True):
            return {
                **state,
                "current_step": "ai",
                "ai_strategy": "skip",
            }

        print(f"\n{'='*50}")
        print("  AI 工程化分析 (Agent 架构)")
        print(f"{'='*50}")

        max_retries = 2  # Max 2 retries (3 attempts total)
        result_state = None

        for attempt in range(max_retries + 1):
            if attempt > 0:
                print(f"\n[AIAgent] 重试 ({attempt + 1}/{max_retries + 1})...")

            try:
                orchestrator = self._get_orchestrator()

                # Inject retry state
                invoke_state = {
                    **state,
                    "ai_retry_count": state.get("ai_retry_count", 0) + attempt,
                }

                if orchestrator.graph:
                    result_state = orchestrator.graph.invoke(invoke_state)
                else:
                    result_state = orchestrator.safe_run(invoke_state)

                # Check if retry is needed (from internal quality check)
                retry_result = result_state.get("ai_retry_result", {})
                if retry_result.get("requested") and not retry_result.get("exhausted"):
                    print(f"  [AIAgent] 检测到需要重试: {retry_result.get('retry_reason', '')}")
                    state = {**state, **result_state}
                    continue

                # Success or retry exhausted
                break

            except InterruptException:
                print(f"\n  用户中断，停止执行")
                return {
                    **state,
                    "current_step": "ai",
                    "ai_report_md": None,
                    "errors": state.get("errors", []) + ["用户中断"],
                }

            except Exception as e:
                import traceback
                traceback.print_exc()

                if attempt < max_retries:
                    print(f"  [AIAgent] 发生异常，准备重试...")
                    continue
                else:
                    return {
                        **state,
                        "current_step": "ai",
                        "ai_report_md": None,
                        "errors": state.get("errors", []) + [f"AIAgent: {e}"],
                    }

        if result_state is None:
            return {
                **state,
                "current_step": "ai",
                "ai_report_md": None,
                "errors": state.get("errors", []) + ["AIAgent: 未知错误"],
            }

        item_count = result_state.get("ai_item_count", 0)
        report_md = result_state.get("ai_report_md")

        print(f"\n{'='*50}")
        if report_md:
            print(f"  AI 工程化分析完成! ({item_count} items)")
        else:
            print(f"  AI 工程化分析未产出报告")
        print(f"{'='*50}")

        # Return result with error propagation
        result_errors = result_state.get("errors", [])
        return {
            **result_state,
            "current_step": "ai",
            "errors": state.get("errors", []) + result_errors,
        }
