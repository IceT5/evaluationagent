"""reviewer policy 与 fix 幻觉修复单元测试"""
import pytest
from unittest.mock import MagicMock


# ── helpers ──────────────────────────────────────────────────────────────────

def _make_ground_truth(workflows=None, jobs=None, triggers=None):
    from evaluator.agents.reviewer_agent import GroundTruth
    gt = GroundTruth()
    gt.workflows = set(workflows or [])
    gt.jobs = {wf: set(j) for wf, j in (jobs or {}).items()}
    gt.triggers = {wf: set(t) for wf, t in (triggers or {}).items()}
    return gt


def _make_claimed(workflows=None, jobs=None, triggers=None):
    from evaluator.agents.reviewer_agent import ClaimedEntities
    c = ClaimedEntities()
    c.workflows = set(workflows or [])
    c.jobs = {wf: set(j) for wf, j in (jobs or {}).items()}
    c.triggers = {wf: set(t) for wf, t in (triggers or {}).items()}
    return c


def _reviewer():
    from evaluator.agents.reviewer_agent import ReviewerAgent
    return ReviewerAgent.__new__(ReviewerAgent)


# ── ReviewerAgent._compute_review_metrics ────────────────────────────────────

class TestComputeReviewMetrics:
    def test_no_issues_zero_metrics(self):
        r = _reviewer()
        gt = _make_ground_truth(["ci.yml"], {"ci.yml": ["build"]}, {"ci.yml": ["push"]})
        cl = _make_claimed(["ci.yml"], {"ci.yml": ["build"]}, {"ci.yml": ["push"]})
        m = r._compute_review_metrics([], gt, cl)
        assert m["workflow_omission_ratio"] == 0.0
        assert m["job_omission_ratio"] == 0.0
        assert m["hallucination_count"] == 0

    def test_workflow_omission_ratio(self):
        r = _reviewer()
        gt = _make_ground_truth(["a.yml", "b.yml", "c.yml", "d.yml"])
        cl = _make_claimed(["a.yml"])  # 3/4 missing
        m = r._compute_review_metrics([], gt, cl)
        assert m["workflow_omission_ratio"] == pytest.approx(0.75)

    def test_job_omission_ratio(self):
        r = _reviewer()
        gt = _make_ground_truth(["ci.yml"], {"ci.yml": ["build", "test", "deploy", "lint"]})
        cl = _make_claimed(["ci.yml"], {"ci.yml": ["build"]})
        m = r._compute_review_metrics([], gt, cl)
        assert m["job_omission_ratio"] == pytest.approx(0.75)

    def test_hallucination_count(self):
        r = _reviewer()
        gt = _make_ground_truth()
        cl = _make_claimed()
        issues = [
            {"type": "job_fake"},
            {"type": "workflow_fake"},
            {"type": "trigger_fabricated"},
            {"type": "job_missing"},  # omission, not hallucination
        ]
        m = r._compute_review_metrics(issues, gt, cl)
        assert m["hallucination_count"] == 3


# ── ReviewerAgent._classify_and_process (policy) ─────────────────────────────

class TestPolicyDecision:
    def _classify(self, issues, gt=None, cl=None, retry_count=0, state=None):
        r = _reviewer()
        gt = gt or _make_ground_truth()
        cl = cl or _make_claimed()
        return r._classify_and_process(issues, gt, cl, retry_count, state or {})

    def test_no_issues_pass(self):
        result = self._classify([])
        assert result["review_result"]["decision"] == "pass"
        assert result["review_result"]["status"] == "passed"

    def test_hallucination_fix(self):
        issues = [{"type": "job_fake", "severity": "critical", "workflow": "ci.yml", "entity": "ghost"}]
        result = self._classify(issues)
        assert result["review_result"]["decision"] == "fix"

    def test_structure_issue_retry(self):
        issues = [{"type": "md_structure_issue", "severity": "incomplete", "message": "缺失章节"}]
        result = self._classify(issues)
        assert result["review_result"]["decision"] == "retry"

    def test_workflow_omission_over_threshold_retry(self):
        # 4 workflows truth, 0 claimed → 100% omission
        gt = _make_ground_truth(["a.yml", "b.yml", "c.yml", "d.yml"])
        cl = _make_claimed([])
        issues = [
            {"type": "workflow_missing", "severity": "incomplete", "workflow": w}
            for w in ["a.yml", "b.yml", "c.yml", "d.yml"]
        ]
        result = self._classify(issues, gt=gt, cl=cl)
        assert result["review_result"]["decision"] == "retry"
        assert "30%" in result["review_result"]["retry_reason"]

    def test_job_omission_over_threshold_retry(self):
        gt = _make_ground_truth(["ci.yml"], {"ci.yml": ["a", "b", "c", "d"]})
        cl = _make_claimed(["ci.yml"], {"ci.yml": []})
        issues = [
            {"type": "job_missing", "severity": "incomplete", "workflow": "ci.yml", "entity": j}
            for j in ["a", "b", "c", "d"]
        ]
        result = self._classify(issues, gt=gt, cl=cl)
        assert result["review_result"]["decision"] == "retry"

    def test_small_omission_pass(self):
        # 1/10 jobs missing → 10%, below 30%
        gt = _make_ground_truth(["ci.yml"], {"ci.yml": [f"job{i}" for i in range(10)]})
        cl = _make_claimed(["ci.yml"], {"ci.yml": [f"job{i}" for i in range(9)]})
        issues = [{"type": "job_missing", "severity": "incomplete", "workflow": "ci.yml", "entity": "job9"}]
        result = self._classify(issues, gt=gt, cl=cl)
        assert result["review_result"]["decision"] == "pass"

    def test_cicd_retry_limit_forces_pass(self):
        issues = [{"type": "job_fake", "severity": "critical", "workflow": "ci.yml", "entity": "ghost"}]
        result = self._classify(issues, state={"max_retries": 3, "cicd_retry_count": 3})
        assert result["review_result"]["decision"] == "pass"

    def test_issue_signature_generated(self):
        issues = [{"type": "job_fake", "severity": "critical", "workflow": "ci.yml", "entity": "ghost"}]
        result = self._classify(issues)
        assert result["prev_review_issue_signature"] != ""


# ── ReviewerAgent._build_issue_signature ─────────────────────────────────────

class TestBuildIssueSignature:
    def test_empty(self):
        r = _reviewer()
        assert r._build_issue_signature([]) == ""

    def test_deterministic_order(self):
        r = _reviewer()
        issues_a = [
            {"type": "job_fake", "workflow": "ci.yml", "entity": "build"},
            {"type": "workflow_fake", "workflow": "ci.yml", "entity": "ghost.yml"},
        ]
        issues_b = list(reversed(issues_a))
        assert r._build_issue_signature(issues_a) == r._build_issue_signature(issues_b)


# ── route_after_reviewer ──────────────────────────────────────────────────────

class TestRouteAfterReviewer:
    def _route(self, decision, extra_state=None):
        from evaluator.core.routes import route_after_reviewer
        state = {"review_result": {"decision": decision}}
        if extra_state:
            state.update(extra_state)
        return route_after_reviewer(state)

    def test_pass_goes_reporter(self):
        assert self._route("pass") == "reporter"

    def test_fix_goes_apply(self):
        assert self._route("fix") == "report_fix_apply"

    def test_retry_goes_cicd(self):
        assert self._route("retry", {"cicd_review_result": {"needs_retry": True}}) == "cicd"

    def test_retry_goes_ai(self):
        assert self._route("retry", {"ai_review_result": {"needs_retry": True}}) == "ai"

    def test_retry_without_review_result_goes_reporter(self):
        assert self._route("retry") == "reporter"

    def test_unknown_goes_reporter(self):
        assert self._route("unknown") == "reporter"


# ── route_after_report_fix ────────────────────────────────────────────────────

class TestRouteAfterReportFix:
    def _route(self, fix_result, fix_attempt_count=0):
        from evaluator.core.routes import route_after_report_fix
        state = {"fix_result": fix_result, "fix_attempt_count": fix_attempt_count}
        return route_after_report_fix(state)

    def test_success_goes_reviewer(self):
        assert self._route({"success": True}) == "reviewer"

    def test_needs_retry_goes_cicd(self):
        assert self._route({"success": False, "needs_retry": True}) == "cicd"

    def test_attempt_exhausted_goes_cicd(self):
        assert self._route({"success": False}, fix_attempt_count=2) == "cicd"

    def test_partial_goes_reporter(self):
        assert self._route({"success": False, "partial": True}) == "reporter"

    def test_no_result_goes_reporter(self):
        assert self._route({}) == "reporter"


# ── AnchorResolver (single-path via section_assignment_result) ────────────────

class TestAnchorResolver:
    def _resolver(self):
        from evaluator.fix.strategy import AnchorResolver
        return AnchorResolver()

    def _make_sar(self, workflow_id, detail_markdown, section_hint=0):
        return {
            "workflow_assignments": [
                {"workflow_id": workflow_id, "detail_markdown": detail_markdown}
            ]
        }

    def test_workflow_section_found(self):
        detail = "### 1.1 ci.yml\n\nsome content\n"
        report = f"## 阶段一\n\n{detail}\n## 附录\n"
        sar = self._make_sar("ci.yml", detail)
        anchor = {"kind": "workflow_section", "workflow_id": "ci.yml", "section_hint": 0}
        pos = self._resolver().resolve(anchor, report, sar)
        assert pos.is_valid
        assert report[pos.start:pos.end] == detail

    def test_job_row_found(self):
        detail = "### 1.1 ci.yml\n\n| 1 | build | ubuntu-latest | 构建 |\n| 2 | ghost | ubuntu-latest | 幻觉 |\n"
        report = f"## 阶段一\n\n{detail}"
        sar = self._make_sar("ci.yml", detail)
        anchor = {"kind": "job_row", "workflow_id": "ci.yml", "target": "ghost", "section_hint": 0}
        pos = self._resolver().resolve(anchor, report, sar)
        assert pos.is_valid
        assert "ghost" in report[pos.start:pos.end]

    def test_not_found_without_sar(self):
        report = "## 阶段一\n\nsome content\n"
        anchor = {"kind": "workflow_section", "workflow_id": "ci.yml"}
        pos = self._resolver().resolve(anchor, report, None)
        assert not pos.is_valid

    def test_not_found_detail_not_in_report(self):
        detail = "### 1.1 ci.yml\n\nsome content\n"
        report = "## 阶段一\n\ncompletely different content\n"
        sar = self._make_sar("ci.yml", detail)
        anchor = {"kind": "workflow_section", "workflow_id": "ci.yml", "section_hint": 0}
        pos = self._resolver().resolve(anchor, report, sar)
        assert not pos.is_valid

    def test_section_hint_mismatch_falls_back_to_workflow_id(self):
        detail = "### 1.1 ci.yml\n\nsome content\n"
        report = f"## 阶段一\n\n{detail}"
        sar = {
            "workflow_assignments": [
                {"workflow_id": "other.yml", "detail_markdown": "other"},
                {"workflow_id": "ci.yml", "detail_markdown": detail},
            ]
        }
        # section_hint=0 points to other.yml, but workflow_id fallback finds ci.yml at index 1
        anchor = {"kind": "workflow_section", "workflow_id": "ci.yml", "section_hint": 0}
        pos = self._resolver().resolve(anchor, report, sar)
        assert pos.is_valid


# ── FixCoordinator ────────────────────────────────────────────────────────────

class TestFixCoordinator:
    def _coordinator(self):
        from evaluator.fix.coordinator import FixCoordinator
        return FixCoordinator({})

    def test_no_hallucination_returns_failure(self):
        c = self._coordinator()
        issues = [{"type": "job_missing", "severity": "incomplete"}]
        result = c.fix("report", issues, {}, {})
        assert not result.success
        assert "无可修复" in result.message

    def test_hallucination_delete_job_row(self):
        detail = "### 1.1 ci.yml\n\n| 1 | build | ubuntu-latest | 构建 |\n| 2 | ghost | ubuntu-latest | 幻觉 |\n"
        report = f"## 阶段一\n\n{detail}"
        sar = {
            "workflow_assignments": [
                {"workflow_id": "ci.yml", "detail_markdown": detail}
            ]
        }
        issues = [{
            "type": "job_fake",
            "severity": "critical",
            "workflow": "ci.yml",
            "entity": "ghost",
            "anchor": {"kind": "job_row", "workflow_id": "ci.yml", "target": "ghost", "section_hint": 0},
        }]
        c = self._coordinator()
        result = c.fix(report, issues, {}, {}, sar)
        assert result.success
        assert "ghost" not in result.report

    def test_fix_attempt_count_limit(self):
        from evaluator.agents.report_fix_agent import ReportFixApplyAgent
        agent = ReportFixApplyAgent.__new__(ReportFixApplyAgent)
        state = {
            "review_issues": [{"type": "job_fake"}],
            "fix_attempt_count": 2,
            "corrected_report": "report",
            "ci_data": {},
            "storage_dir": "",
        }
        result = agent.run(state)
        assert result["fix_result"]["needs_retry"] is True
        assert result["fix_attempt_count"] == 3
