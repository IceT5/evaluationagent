"""AI 重试处理 Agent - 处理 AI 子图内部重试决策"""
from typing import Any, Dict, Optional

from evaluator.agents.base_agent import BaseAgent, AgentMeta


class AIRetryHandlingAgent(BaseAgent):
    """AI 重试处理 Agent

    职责：根据质量检查结果决定是否重试
    输入：ai_quality_check_result, ai_batch_input_context, ai_retry_count
    输出：ai_retry_result
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIRetryHandlingAgent",
            description="处理 AI 子图内部重试决策",
            category="analysis",
            inputs=["ai_retry_count"],  # ai_quality_check_result 为可选，batch_input_incomplete 路径下不存在
            outputs=["ai_retry_result"],
            dependencies=["AIQualityCheckAgent"],
        )

    def __init__(self, llm: Optional[Any] = None):
        super().__init__()
        self.llm = llm

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        quality_result = state.get("ai_quality_check_result") or {}
        batch_ctx = state.get("ai_batch_input_context") or {}
        multi_round_check = state.get("ai_multi_round_check_result") or {}
        retry_count = state.get("ai_retry_count", 0)
        try:
            from evaluator.config import config
            max_retries = config.max_retries  # 对齐 CICD（默认 3）
        except ImportError:
            max_retries = 3

        # Debug: log what we're checking
        print(f"  [AIRetry] Debug: multi_round_check status = {multi_round_check.get('status', 'N/A')}")
        print(f"  [AIRetry] Debug: quality_result needs_retry = {quality_result.get('needs_retry', 'N/A')}")
        print(f"  [AIRetry] Debug: batch_ctx status = {batch_ctx.get('context_status', 'N/A')}")

        requested = False
        trigger_source = ""
        retry_reason = ""
        retry_mode = "full"  # 默认全量重试
        issues = []
        missing_items = []

        # Check multi-round check result first (happens before batch)
        if multi_round_check.get("status") == "failed":
            requested = True
            trigger_source = "multi_round_check"
            failed_rounds = multi_round_check.get("failed_rounds", [])
            failures = multi_round_check.get("failures", [])
            for failure in failures:
                issues.append(f"Round {failure.get('round', '?')} ({failure.get('stage', '?')}): {failure.get('reason', '?')}")
            retry_reason = "; ".join(issues) or "multi_round_check_failed"

        # Check quality
        elif quality_result.get("needs_retry"):
            requested = True
            trigger_source = "quality_check"
            cov = quality_result.get("coverage", {})
            sec = quality_result.get("sections", {})
            missing_items = state.get("ai_missing_items", [])

            if not cov.get("passed", True):
                issues.append(f"item 覆盖率 {cov.get('coverage', 0):.0%} < 100%")
            if not sec.get("passed", True):
                issues.append(f"章节完整性不足 ({sec.get('incomplete_ratio', 0):.0%})")
            retry_reason = "; ".join(issues) or "quality_check_failed"

            # 选择性重试：如果只缺失 ≤3 个 items，只重试缺失的 batch
            if len(missing_items) > 0 and len(missing_items) <= 3:
                retry_mode = "selective_batch"
                print(f"  [AIRetry] 选择性重试模式: 只重试 {len(missing_items)} 个缺失 items")

        # Check batch input context
        elif batch_ctx.get("context_status") == "incomplete":
            requested = True
            trigger_source = "batch_input_incomplete"
            batch_issues = batch_ctx.get("issues", [])
            retry_reason = "; ".join(batch_issues) or "batch_input_incomplete"

        # Calculate exhausted
        attempt_count = retry_count + 1 if requested else retry_count
        exhausted = requested and attempt_count > max_retries

        # Build retry result
        retry_result = {
            "requested": requested,
            "trigger_source": trigger_source,
            "retry_reason": retry_reason,
            "retry_mode": retry_mode,  # "full" 或 "selective_batch"
            "attempt_count": attempt_count,
            "max_attempts": max_retries,
            "exhausted": exhausted,
        }

        # If retry requested but not exhausted, prepare hint and quota
        ai_retry_hint = None
        ai_tool_quota = 10

        if requested and not exhausted:
            # 保持配额不变：覆盖率不足通常是 batch 超时或格式问题，减少配额反而更差
            ai_tool_quota = state.get("ai_tool_quota_per_item", 10)

            ai_retry_hint = {
                "previous_issues": issues or [retry_reason],
                "previous_warnings": [],
                "attempt": attempt_count,
            }

        status = "重试" if requested and not exhausted else ("耗尽" if exhausted else "通过")
        print(f"  [AIRetry] 状态: {status} (attempt {attempt_count}/{max_retries})")

        if requested:
            if trigger_source == "multi_round_check":
                print(f"  [AIRetry] 原因: {retry_reason}")
            else:
                ev = quality_result.get("evidence", {})
                cov = quality_result.get("coverage", {})
                sec = quality_result.get("sections", {})
                if not ev.get("passed", True):
                    print(f"  [AIRetry] 原因: 证据无效率 {ev.get('invalid_ratio', 0):.0%} > 20%")
                if not cov.get("passed", True):
                    print(f"  [AIRetry] 原因: 覆盖率 {cov.get('coverage', 0):.0%} < 100%")
                if not sec.get("passed", True):
                    print(f"  [AIRetry] 原因: 不完整率 {sec.get('incomplete_ratio', 0):.0%} > 30%")
                if trigger_source == "batch_input_incomplete":
                    print(f"  [AIRetry] 原因: batch 输入不完整")

        if requested and not exhausted:
            print(f"  [AIRetry] 下次配额: {ai_tool_quota}/item (保持不变)")

        return {
            **state,
            "ai_retry_result": retry_result,
            "ai_retry_hint": ai_retry_hint,
            "ai_tool_quota_per_item": ai_tool_quota,
            "ai_retry_count": attempt_count,
        }
