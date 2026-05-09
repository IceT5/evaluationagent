"""修复协调器 - 只处理幻觉删除"""
from typing import List, Dict, Tuple, Any, Optional
from .models import FixInstruction, FixResult
from .strategy import FixExecutor, MultiFileSync


HALLUCINATION_TYPES = {"workflow_fake", "job_fake", "trigger_fabricated"}

_ACTION_MAP = {
    "job_fake": "delete",
    "workflow_fake": "delete",
    "trigger_fabricated": "delete",
}


class FixCoordinator:
    """修复协调器 - 仅处理幻觉删除，不做内容补充"""

    def __init__(self, ci_data: Dict, llm_client=None):
        self.ci_data = ci_data
        self.executor = FixExecutor()
        self.file_sync = MultiFileSync()

    def fix(
        self,
        report: str,
        issues: List[Dict],
        arch: Dict,
        summary: Dict,
        section_assignment_result: Optional[Dict[str, Any]] = None,
    ) -> FixResult:
        fixable = [i for i in issues if i.get("type") in HALLUCINATION_TYPES]
        if not fixable:
            return FixResult(report=report, architecture=arch, summary=summary,
                             fix_log=[], success=False, message="无可修复幻觉问题")

        fix_log = []
        try:
            instructions = [
                FixInstruction(
                    type=issue.get("type"),
                    severity=issue.get("severity"),
                    anchor=issue.get("anchor") or self._fallback_anchor(issue),
                    action=_ACTION_MAP.get(issue.get("type"), "delete"),
                    content="",
                    target_files=["CI_ARCHITECTURE.md", "architecture.json"],
                    sync_data={
                        "workflow": issue.get("workflow"),
                        "entity": issue.get("entity"),
                    },
                )
                for issue in fixable
            ]

            report, executed = self.executor.execute_batch(
                report, instructions, section_assignment_result
            )

            for inst in executed:
                arch, summary = self.file_sync.sync(inst.type, inst.sync_data, arch, summary)
                fix_log.append({
                    "type": inst.type,
                    "action": inst.action,
                    "status": "fixed",
                    "workflow": inst.sync_data.get("workflow") if inst.sync_data else None,
                    "entity": inst.sync_data.get("entity") if inst.sync_data else None,
                })

            return FixResult(
                report=report,
                architecture=arch,
                summary=summary,
                fix_log=fix_log,
                success=len(executed) > 0,
                message=f"修复 {len(executed)}/{len(fixable)} 个幻觉问题",
            )

        except Exception as e:
            return FixResult(
                report=report,
                architecture=arch,
                summary=summary,
                fix_log=fix_log,
                success=False,
                message=f"修复失败: {e}",
            )

    def _fallback_anchor(self, issue: Dict) -> Dict:
        """无 anchor 时的降级推断（仅用于兼容旧数据）"""
        issue_type = issue.get("type")
        wf = issue.get("workflow")
        entity = issue.get("entity")
        return {
            "job_fake":           {"kind": "job_row",         "workflow_id": wf, "target": entity},
            "workflow_fake":      {"kind": "workflow_section", "workflow_id": entity, "target": entity},
            "trigger_fabricated": {"kind": "trigger_entry",   "workflow_id": wf, "target": entity},
        }.get(issue_type, {})
