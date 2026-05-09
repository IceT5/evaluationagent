"""报告修复 Agent - 分析问题并等待用户决策，然后执行修复

拆分为两个 Agent：
- ReportFixPlanAgent：纯读取 + 分类 + interrupt 等待用户决策
- ReportFixApplyAgent：根据用户选择执行实际修复

拆分原因：
- LangGraph interrupt() 恢复时从节点开头重跑
- 必须确保 interrupt 前无不可重放的副作用
- Plan 节点只做纯读取/纯计算，Apply 节点执行修复
"""
from typing import Dict, Any, List
from pathlib import Path
import json

from evaluator.agents.base_agent import BaseAgent, AgentMeta
from evaluator.fix.coordinator import FixCoordinator
from evaluator.fix.method import DataFixMethod, LLMFixMethod


class ReportFixPlanAgent(BaseAgent):
    """报告修复决策 Agent
    
    职责：分析问题 → 生成选项 → interrupt 等待用户决策
    注意：此节点只做纯读取和纯计算，不做任何修复执行。
    interrupt 前的所有操作必须幂等（resume 时节点会从头重跑）。
    
    输入：
    - review_issues: 问题列表
    - interactive_mode: 是否允许交互
    
    输出：
    - user_fix_choice: 用户选择
    - fix_result: 仅在无需人工决策时直接产出（如 no_issues / retry）
    """
    
    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="ReportFixPlanAgent",
            description="分析修复问题并等待用户决策",
            category="analysis",
            inputs=["review_issues", "interactive_mode"],
            outputs=["user_fix_choice", "fix_result"],
            dependencies=["ReviewerAgent"],
        )
    
    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """分析问题并等待用户决策"""
        issues = state.get("review_issues", [])
        retry_count = state.get("review_retry_count", 0)
        interactive = state.get("interactive_mode", True)
        
        # 无问题
        if not issues:
            print("  无问题需要修复")
            return {"fix_result": {"status": "no_issues"}, "user_fix_choice": None}
        
        # 报告问题（md_issue / html_issue）→ 直接 retry，不经过 interrupt
        report_issues = [i for i in issues if i.get("type") in ("md_issue", "html_issue")]
        if report_issues:
            print(f"  发现 {len(report_issues)} 个报告问题，需要重试整个分析流程")
            for issue in report_issues:
                print(f"    - [{issue.get('type')}] {issue.get('message')}")
            return {
                "fix_result": {"status": "retry"},
                "review_retry_count": retry_count + 1,
                "cicd_retry_mode": "retry",
                "cicd_retry_issues": report_issues,
                "user_fix_choice": "retry",
            }
        
        # 纯分类（幂等）
        data_completion = [i for i in issues if i.get("type") in DataFixMethod.SUPPORTED_TYPES]
        content_supplement = [i for i in issues if i.get("type") in LLMFixMethod.SUPPORTED_TYPES]
        
        has_data = len(data_completion) > 0
        has_content = len(content_supplement) > 0

        # 无可修复的问题
        if not has_data and not has_content:
            return {"fix_result": {"status": "no_issues"}, "user_fix_choice": None}

        # 非交互模式：使用默认选项，不触发 interrupt
        if not interactive:
            default = "fix_and_supplement" if (has_data and has_content) else \
                      "data_only" if has_data else "supplement"
            print(f"  非交互模式，使用默认选项: {default}")
            return {"user_fix_choice": default}
        
        # 构建动态选项
        options = self._build_options(has_data, has_content)
        
        print(f"\n{'='*50}")
        print("  报告修复 - 等待用户决策")
        print(f"{'='*50}")
        print(f"  问题分类: 数据补全={len(data_completion)}, 内容补充={len(content_supplement)}")
        
        # interrupt：等待用户决策
        from langgraph.types import interrupt
        user_choice = interrupt({
            "kind": "review_fix_decision",
            "question": "Review 发现问题，请选择处理方式",
            "options": options,
            "default": options[0]["value"],
            "data_completion_count": len(data_completion),
            "content_supplement_count": len(content_supplement),
            "retry_count": retry_count,
        })
        
        choice = user_choice or options[0]["value"]
        return {"user_fix_choice": choice}
    
    def _build_options(self, has_data: bool, has_content: bool) -> list:
        """根据问题类型动态构建选项"""
        if has_data and has_content:
            return [
                {"value": "fix_and_supplement", "label": "[1] 数据补全 + 内容补充（推荐）"},
                {"value": "data_only",          "label": "[2] 仅数据补全 - 不调用 LLM"},
                {"value": "retry",              "label": "[3] 完全重做 - 重新执行 CICD 分析"},
                {"value": "skip",               "label": "[4] 跳过 - 不做任何修复，直接生成报告"},
            ]
        elif has_data:
            return [
                {"value": "data_only", "label": "[1] 应用数据补全（推荐）"},
                {"value": "retry",     "label": "[2] 完全重做 - 重新执行 CICD 分析"},
                {"value": "skip",      "label": "[3] 跳过 - 不做任何修复，直接生成报告"},
            ]
        else:  # only has_content
            return [
                {"value": "supplement", "label": "[1] 内容补充 - 调用 LLM 补充缺失内容（推荐）"},
                {"value": "retry",      "label": "[2] 完全重做 - 重新执行 CICD 分析"},
                {"value": "skip",       "label": "[3] 跳过 - 继续生成 HTML 报告"},
            ]


class ReportFixApplyAgent(BaseAgent):
    """报告修复执行 Agent

    仅处理幻觉问题（删除虚构工作流/Job/触发器）。
    """

    HALLUCINATION_TYPES = {"workflow_fake", "job_fake", "trigger_fabricated"}

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="ReportFixApplyAgent",
            description="自动执行幻觉修复",
            category="analysis",
            inputs=["review_issues", "report_md", "ci_data", "architecture_json", "fix_attempt_count"],
            outputs=["corrected_report", "architecture_json", "fix_result", "fix_attempt_count"],
            dependencies=["ReviewerAgent"],
        )

    def __init__(self, llm=None):
        super().__init__()
        self.llm = llm

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        issues = state.get("review_issues", [])
        report = self._read_report(state)
        ci_data = state.get("ci_data", {})
        assembled_data = state.get("cicd_assembled_data") or {}
        arch = state.get("architecture_json") or assembled_data.get("artifacts", {}).get("architecture_json", {})
        summary = state.get("analysis_summary", {})
        storage_dir = state.get("storage_dir", "")

        fix_attempt_count = state.get("fix_attempt_count", 0) + 1
        if fix_attempt_count >= 2:
            return {
                "fix_attempt_count": fix_attempt_count,
                "fix_result": {
                    "success": False,
                    "partial": False,
                    "needs_retry": True,
                    "message": "fix 尝试达到上限，转 CICD 重试",
                },
            }

        hallucination_issues = [i for i in issues if i.get("type") in self.HALLUCINATION_TYPES]
        if not hallucination_issues:
            return {
                "fix_attempt_count": fix_attempt_count,
                "fix_result": {
                    "success": False,
                    "partial": False,
                    "needs_retry": False,
                    "message": "无可修复幻觉问题",
                },
            }

        coordinator = FixCoordinator(ci_data, self.llm)

        print(f"\n{'='*50}")
        print(f"  报告修复 - 自动执行（幻觉） attempt={fix_attempt_count}")
        print(f"{'='*50}")

        section_assignment_result = state.get("section_assignment_result") or {}

        result = coordinator.fix(report, hallucination_issues, arch, summary, section_assignment_result)
        self._save_files(storage_dir, result.report, result.architecture, result.summary)

        return {
            "corrected_report": result.report,
            "architecture_json": result.architecture,
            "analysis_summary": result.summary,
            "fix_attempt_count": fix_attempt_count,
            "fix_result": {
                "success": result.success,
                "partial": len(result.fix_log) > 0 and not result.success,
                "needs_retry": not result.success and len(result.fix_log) == 0,
                "fix_log": result.fix_log,
                "message": result.message,
            },
        }

    def _read_report(self, state: Dict[str, Any]) -> str:
        report = state.get("corrected_report")
        if not report:
            report_path = state.get("report_md", "")
            if report_path and Path(report_path).exists():
                report = Path(report_path).read_text(encoding="utf-8")
            else:
                report = ""
        return report or ""

    def _save_files(self, storage_dir: str, report: str, arch: Dict, summary: Dict):
        if not storage_dir:
            return

        storage_path = Path(storage_dir)

        try:
            if report:
                report_path = storage_path / "CI_ARCHITECTURE.md"
                report_path.write_text(report, encoding="utf-8")

            if arch:
                arch = self._clean_invalid_connections(arch)
                arch_path = storage_path / "architecture.json"
                with open(arch_path, "w", encoding="utf-8") as f:
                    json.dump(arch, f, ensure_ascii=False, indent=2)

            if summary:
                summary_path = storage_path / "analysis_summary.json"
                with open(summary_path, "w", encoding="utf-8") as f:
                    json.dump(summary, f, ensure_ascii=False, indent=2)

        except Exception as e:
            print(f"  [WARN] 保存文件失败: {e}")

    def _clean_invalid_connections(self, arch: Dict) -> Dict:
        if not arch:
            return arch

        all_node_ids = set()
        for layer in arch.get("layers", []):
            for node in layer.get("nodes", []):
                node_id = node.get("id")
                if node_id:
                    all_node_ids.add(node_id)

        original_connections = arch.get("connections", [])
        valid_connections = [
            c for c in original_connections
            if c.get("source") in all_node_ids and c.get("target") in all_node_ids
        ]

        removed_count = len(original_connections) - len(valid_connections)
        if removed_count > 0:
            print(f"  清理了 {removed_count} 个无效连接")

        arch["connections"] = valid_connections
        return arch


# 向后兼容别名：保持旧代码中 ReportFixAgent 的引用不立即断裂
# 注意：ReportFixAgent 已拆分为 ReportFixPlanAgent + ReportFixApplyAgent
# 此别名仅用于过渡期，新代码不应使用
ReportFixAgent = ReportFixApplyAgent
