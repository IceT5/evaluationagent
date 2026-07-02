"""CompareAgent / compare_dimensions / core.compare 单测。

覆盖 spec docs/specs/ai-compare-align-cicd.md §7：
- AI 对比单测（calculate_ai_metrics / _diff_items / winner / empty scores / domains 源 / 端到端 / both 透传）
- bug 回归（bug#1 compare_projects analysis_type / bug#2 winner tie+N/A / bug#2 对 CICD 报告影响）
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch


# ---------------------------------------------------------------------------
# Fixture：内存版假 StorageManager（仅实现 CompareAgent 用到的接口）
# ---------------------------------------------------------------------------
class FakeStorage:
    """最小可用存储：在 tmp 下建 projects/<name>/<version>/ai/*.json。"""

    def __init__(self, root: Path):
        self.data_dir = root
        self.root = root

    def project_exists(self, name: str) -> bool:
        return (self.root / "projects" / name).exists()

    def get_version_dir(self, project_name: str, version=None):
        proj_dir = self.root / "projects" / project_name
        if not proj_dir.exists():
            return None
        if version:
            vdir = proj_dir / version
        else:
            versions = sorted(
                [d.name for d in proj_dir.iterdir() if d.is_dir() and d.name.startswith("v")]
            )
            if not versions:
                return None
            vdir = proj_dir / versions[-1]
        return vdir if vdir.exists() else None

    def load_project(self, project_name: str, version=None):
        vdir = self.get_version_dir(project_name, version)
        if not vdir:
            return None
        meta_path = vdir / "metadata.json"
        meta = {}
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return {"metadata": meta, "ci_data": {}, "version_dir": str(vdir)}

    def save_comparison(
        self,
        project_a,
        project_b,
        version_a,
        version_b,
        compare_md,
        compare_html,
        dimensions,
    ):
        comp_dir = self.root / "comparisons" / "comp-001"
        comp_dir.mkdir(parents=True, exist_ok=True)
        (comp_dir / "compare.md").write_text(compare_md, encoding="utf-8")
        (comp_dir / "compare.html").write_text(compare_html, encoding="utf-8")
        return "comp-001"


def _write_ai_project(
    root: Path,
    name: str,
    version: str,
    ai_data: dict,
    analysis_summary: dict,
    domain_mapping: dict,
):
    """在 FakeStorage 下落盘一个 AI 分析项目。"""
    vdir = root / "projects" / name / version
    aidir = vdir / "ai"
    aidir.mkdir(parents=True, exist_ok=True)
    (aidir / "ai_data.json").write_text(
        json.dumps(ai_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (aidir / "analysis_summary.json").write_text(
        json.dumps(analysis_summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (aidir / "domain_mapping.json").write_text(
        json.dumps(domain_mapping, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (vdir / "metadata.json").write_text(
        json.dumps(
            {"version_id": version, "analyzed_at": "2026-07-02T00:00:00"}, ensure_ascii=False
        ),
        encoding="utf-8",
    )


def _sample_summary(arch=8, mod=7, doc=6, reuse=7, maint=6, total_rel=4, cycles=None):
    return {
        "scores": {
            "architecture_design": {"score": arch, "rationale": "x"},
            "modularity": {"score": mod, "rationale": "x"},
            "documentation": {"score": doc, "rationale": "x"},
            "reusability": {"score": reuse, "rationale": "x"},
            "maintainability": {"score": maint, "rationale": "x"},
        },
        "strengths": [],
        "weaknesses": [],
        "recommendations": [{"recommendation": "提升模块化"}],
        "notable_observations": [],
        "structural_features": {
            "total_relationships": total_rel,
            "isolated_items": [],
            "cycles": cycles or [],
        },
    }


def _sample_ai_data(items=None, pairs=None):
    return {
        "items": items or [],
        "relationships": {
            "all_pairs": pairs or [],
            "skill_calls_agent": [],
            "agent_calls_skill": [],
        },
        "project_name": "p",
        "scan_stats": {},
    }


# ---------------------------------------------------------------------------
# calculate_ai_metrics
# ---------------------------------------------------------------------------
class TestCalculateAIMetrics:
    def test_calculate_ai_metrics(self):
        from evaluator.agents.compare_dimensions import DimensionCalculator

        ai_data = _sample_ai_data(
            items=[{"name": "a"}, {"name": "b"}, {"name": "c"}, {"name": "d"}],
            pairs=[{"to": "a"}, {"to": "b"}],
        )
        sf = {"total_relationships": 4, "cycles": [{"items": ["x", "y"]}]}
        m = DimensionCalculator.calculate_ai_metrics(ai_data, sf)
        assert m["reuse_ratio"] == 50.0  # 2 被调用 / 4 item * 100
        assert m["relationship_density"] == 1.0  # 4 / 4
        assert m["cycle_count"] == 1

    def test_calculate_ai_metrics_zero_items(self):
        from evaluator.agents.compare_dimensions import DimensionCalculator

        m = DimensionCalculator.calculate_ai_metrics({"items": [], "relationships": {}}, {})
        assert m["reuse_ratio"] == 0
        assert m["relationship_density"] == 0
        assert m["cycle_count"] == 0


# ---------------------------------------------------------------------------
# _diff_items
# ---------------------------------------------------------------------------
class TestDiffItems:
    def _agent(self):
        from evaluator.agents.compare_agent import CompareAgent

        return CompareAgent(storage_manager=MagicMock(), llm=None)

    def test_diff_items_detects_changes(self):
        agent = self._agent()
        items_a = {
            "s1": {
                "type": "skill",
                "tools": ["t1"],
                "description": "d",
                "content": "c1",
                "support_files": [],
            },
            "s2": {
                "type": "skill",
                "tools": [],
                "description": "same",
                "content": "same",
                "support_files": [],
            },
        }
        items_b = {
            "s1": {
                "type": "agent",
                "tools": ["t1", "t2"],
                "description": "diff",
                "content": "c2",
                "support_files": ["f1"],
            },
            "s2": {
                "type": "skill",
                "tools": [],
                "description": "same",
                "content": "same",
                "support_files": [],
            },
        }
        changed = agent._diff_items(items_a, items_b)
        names = [c["name"] for c in changed]
        assert names == ["s1"]  # s2 无变化不进列表
        fields = {ch["field"] for ch in changed[0]["changes"]}
        assert fields == {"type", "tools", "description", "content", "support_files"}


# ---------------------------------------------------------------------------
# DimensionResult.winner（bug#2 回归）
# ---------------------------------------------------------------------------
class TestDimensionWinner:
    def test_dimension_result_winner_tie(self):
        from evaluator.agents.compare_dimensions import DimensionResult

        d = DimensionResult(name="x", metrics=[], score_a=5.0, score_b=5.0)
        assert d.winner == "tie"

    def test_dimension_result_winner_none(self):
        from evaluator.agents.compare_dimensions import DimensionResult

        d = DimensionResult(name="x", metrics=[], score_a=None, score_b=5.0)
        assert d.winner == "N/A"

    def test_ai_score_dimension_winner_ab(self):
        from evaluator.agents.compare_dimensions import DimensionResult

        assert DimensionResult(name="x", metrics=[], score_a=8, score_b=6).winner == "A"
        assert DimensionResult(name="x", metrics=[], score_a=4, score_b=9).winner == "B"


# ---------------------------------------------------------------------------
# _build_ai_dimensions（含 empty scores 防护）
# ---------------------------------------------------------------------------
class TestBuildAIDimensions:
    def _agent(self):
        from evaluator.agents.compare_agent import CompareAgent

        return CompareAgent(storage_manager=MagicMock(), llm=None)

    def test_ai_compare_empty_scores(self):
        agent = self._agent()
        dims = agent._build_ai_dimensions({}, {}, {"items": []}, {"items": []}, {}, {})
        score_dims = [d for d in dims if d.name != "结构健康度"]
        # 5 评分维度全部 score None → winner N/A，不崩
        for d in score_dims:
            assert d.score_a is None
            assert d.score_b is None
            assert d.winner == "N/A"
        # 结构维度仍存在且指标为 0
        struct = next(d for d in dims if d.name == "结构健康度")
        for m in struct.metrics:
            assert m.value_a == 0


# ---------------------------------------------------------------------------
# 端到端 _run_ai_compare
# ---------------------------------------------------------------------------
class TestRunAICompare:
    def test_run_ai_compare_full(self, tmp_path):
        from evaluator.agents.compare_agent import CompareAgent

        storage = FakeStorage(tmp_path)
        _write_ai_project(
            tmp_path,
            "projA",
            "v1",
            ai_data=_sample_ai_data(
                items=[
                    {
                        "name": "s1",
                        "type": "skill",
                        "tools": ["t1"],
                        "description": "d",
                        "content": "c",
                        "support_files": [],
                    }
                ],
                pairs=[{"to": "s1"}],
            ),
            analysis_summary=_sample_summary(arch=8, mod=7, total_rel=1),
            domain_mapping={"domains": [{"name": "domain-a"}]},
        )
        _write_ai_project(
            tmp_path,
            "projB",
            "v1",
            ai_data=_sample_ai_data(
                items=[
                    {
                        "name": "s1",
                        "type": "skill",
                        "tools": ["t1"],
                        "description": "d",
                        "content": "c",
                        "support_files": [],
                    },
                    {
                        "name": "s2",
                        "type": "agent",
                        "tools": [],
                        "description": "x",
                        "content": "y",
                        "support_files": [],
                    },
                ],
                pairs=[],
            ),
            analysis_summary=_sample_summary(arch=6, mod=9, total_rel=0),
            domain_mapping={"domains": ["domain-a", "domain-b"]},
        )

        agent = CompareAgent(storage_manager=storage, llm=None)
        state = {
            "project_a": "projA",
            "project_b": "projB",
            "version_a": "v1",
            "version_b": "v1",
            "analysis_type": "ai",
            "errors": [],
        }
        result = agent.safe_run(state)
        cr = result["comparison_result"]
        assert cr is not None
        assert cr["analysis_type"] == "ai"
        assert "dimensions" in cr and len(cr["dimensions"]) == 6  # 5 评分 + 1 结构
        assert "changed_items" in cr
        assert "recommendations" in cr and len(cr["recommendations"]) > 0
        assert "compare_html" in cr and cr["compare_html"]
        # domains 来自 domain_mapping.json（bug#3）：projB 多一个 domain-b
        assert "domain-b" in cr["added_domains"]

    def test_run_both_compare_passthrough(self, tmp_path):
        from evaluator.agents.compare_agent import CompareAgent

        storage = FakeStorage(tmp_path)
        # CICD 侧需要 ci_data（_run_cicd_compare 检查非空）
        for name in ("projA", "projB"):
            _write_ai_project(
                tmp_path,
                name,
                "v1",
                ai_data=_sample_ai_data(
                    items=[
                        {
                            "name": "s1",
                            "type": "skill",
                            "tools": [],
                            "description": "",
                            "content": "",
                            "support_files": [],
                        }
                    ],
                    pairs=[],
                ),
                analysis_summary=_sample_summary(),
                domain_mapping={"domains": []},
            )
            vdir = tmp_path / "projects" / name / "v1"
            (vdir / "cicd").mkdir(exist_ok=True)
            (vdir / "cicd" / "ci_data.json").write_text(
                json.dumps({"workflows": {}, "actions": [], "scripts": []}), encoding="utf-8"
            )
        # 重写 load_project 让 ci_data 非空
        orig_load = storage.load_project

        def patched_load(project_name, version=None):
            data = orig_load(project_name, version)
            data["ci_data"] = {"workflows": {}, "actions": [], "scripts": []}
            return data

        storage.load_project = patched_load

        agent = CompareAgent(storage_manager=storage, llm=None)
        state = {
            "project_a": "projA",
            "project_b": "projB",
            "version_a": "v1",
            "version_b": "v1",
            "analysis_type": "both",
            "errors": [],
            "dimensions": ["complexity", "best_practices", "maintainability"],
        }
        result = agent.safe_run(state)
        cr = result["comparison_result"]
        assert cr is not None
        assert cr["analysis_type"] == "both"
        # 阻塞#1 回归：ai_diff 含 changed_items/ai_dimensions/ai_recommendations
        ai_diff = cr.get("ai_diff", {})
        assert "changed_items" in ai_diff
        assert "ai_dimensions" in ai_diff
        assert "ai_recommendations" in ai_diff


# ---------------------------------------------------------------------------
# bug#1 回归：compare_projects analysis_type 参数
# ---------------------------------------------------------------------------
class TestCompareProjectsAnalysisType:
    def test_compare_projects_ai_type(self):
        """compare_projects 接受 analysis_type 参数且透传进 initial_state。"""
        from evaluator.core import compare as compare_mod

        captured = {}

        class FakeGraph:
            def invoke(self, initial_state):
                captured["state"] = initial_state
                return {
                    "comparison_result": {
                        "comparison_id": "c1",
                        "project_a": "pA",
                        "project_b": "pB",
                        "analysis_type": "ai",
                        "dimensions": [
                            {"name": "架构设计", "score_a": 8, "score_b": 6, "winner": "A"}
                        ],
                        "changed_items": [],
                        "summary": "s",
                        "recommendations": [],
                    },
                    "errors": [],
                }

        def fake_create_main_graph(llm_config=None):
            return FakeGraph()

        orig = compare_mod.create_main_graph if hasattr(compare_mod, "create_main_graph") else None
        compare_mod.create_main_graph = fake_create_main_graph  # type: ignore[attr-defined]
        # compare_projects 内部用 from evaluator.core.graphs import create_main_graph
        import evaluator.core.graphs as graphs_mod

        orig_graphs_create = graphs_mod.create_main_graph
        graphs_mod.create_main_graph = fake_create_main_graph  # type: ignore[attr-defined]
        try:
            result = compare_mod.compare_projects("pA", "pB", analysis_type="ai")
            # analysis_type 透传到 state
            assert captured["state"]["analysis_type"] == "ai"
            # AI 类型不强转 dimensions
            assert result.analysis_type == "ai"
            assert result.ai_dimensions is not None
            assert result.dimensions == []
        finally:
            if orig is not None:
                compare_mod.create_main_graph = orig  # type: ignore[attr-defined]
            graphs_mod.create_main_graph = orig_graphs_create  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# bug#2 对 CICD 报告影响：winner 打平时 HTML 渲染
# ---------------------------------------------------------------------------
class TestCICDWinnerTieHTML:
    def test_cicd_compare_html_winner_tie(self):
        from evaluator.agents.compare_agent import CompareAgent
        from evaluator.agents.compare_dimensions import MetricResult, DimensionResult
        from evaluator.core.types import ComparisonResult

        agent = CompareAgent(storage_manager=MagicMock(), llm=None)
        dim = DimensionResult(
            name="复杂度",
            metrics=[MetricResult(name="m", value_a=1, value_b=1, unit="", higher_is_better=True)],
            score_a=50.0,
            score_b=50.0,
        )
        result = ComparisonResult(
            success=True,
            comparison_id="",
            project_a="pA",
            project_b="pB",
            dimensions=[],
        )
        data_a = {"metadata": {"version_id": "v1", "analyzed_at": "2026-07-02"}}
        data_b = {"metadata": {"version_id": "v1", "analyzed_at": "2026-07-02"}}
        html = agent._generate_compare_html(result, data_a, data_b, [dim])
        # winner 打平 → "平手" 文案 + card-tie class，score_bar 不崩
        assert "平手" in html
        assert "card-tie" in html
        assert "width: 50.0%" in html


# ---------------------------------------------------------------------------
# bug#1：_run_cicd_compare LLM 分支 version_a/version_b NameError 回归
# (spec compare-cli-fixes §2.1)
# ---------------------------------------------------------------------------
class TestCicdCompareLlmPathNameError:
    def test_cicd_compare_llm_path_no_nameerror(self, tmp_path):
        """配 LLM（mock）跑 cicd 对比：version_a/version_b 不再 NameError，
        LLM 分支正常返回 semantic_diff（非 None）。"""
        from evaluator.agents.compare_agent import CompareAgent

        storage = MagicMock()
        storage.get_version_dir = MagicMock(return_value=tmp_path)

        # mock LLM：让 HAS_LLM 分支走通，_analyze_semantic_diff 返回非空
        llm = MagicMock()
        with patch("evaluator.agents.compare_agent.HAS_LLM", True):
            agent = CompareAgent(storage_manager=storage, llm=llm)
            agent._analyze_semantic_diff = MagicMock(return_value="SEMANTIC_DIFF_OK")
            agent._generate_summary_with_llm = MagicMock(return_value="SUMMARY_OK")
            agent._generate_recommendations_with_llm = MagicMock(return_value=[])

            state = {
                "project_a": "pA",
                "project_b": "pB",
                "version_a": "v1_20260701_120000",
                "version_b": "v1_20260701_120000",
                "dimensions": None,
                "llm_config": {"api_key": "k"},
            }
            # 提供非空 ci_data，否则 _run_cicd_compare 会以"数据不完整"提前返回
            data_a = {"ci_data": {"workflows": {"w1": {"jobs": {"j1": {}}}}}}
            data_b = {"ci_data": {"workflows": {"w1": {"jobs": {"j1": {}}}}}}
            meta_a = {"version_id": "v1_20260701_120000", "analyzed_at": "2026-07-02"}
            meta_b = {"version_id": "v1_20260701_120000", "analyzed_at": "2026-07-02"}

            result = agent._run_cicd_compare(
                state,
                data_a,
                data_b,
                meta_a,
                meta_b,
                ["complexity", "best_practices", "maintainability"],
            )

        cr = result.get("comparison_result")
        assert cr is not None
        # 不再因 NameError 降级 → semantic_diff 有值
        assert cr.get("semantic_diff") == "SEMANTIC_DIFF_OK"
        assert cr.get("summary") == "SUMMARY_OK"


# ---------------------------------------------------------------------------
# review blocker 回归：both 模式单次 save（避免 CICD/AI 各落一份致 AI 报告孤儿）
# (spec compare-cli-fixes 收尾；code-reviewer blocker 修复)
# ---------------------------------------------------------------------------
class TestBothCompareSingleSave:
    def test_both_compare_single_save(self, tmp_path):
        """both 模式只 save_comparison 一次，合并 md 含 CICD + AI 两段，ai_diff 仍透传。"""
        from evaluator.agents.compare_agent import CompareAgent

        storage = FakeStorage(tmp_path)
        save_calls = []
        orig_save = storage.save_comparison

        def counting_save(*args, **kwargs):
            save_calls.append(kwargs.get("compare_md", ""))
            return orig_save(*args, **kwargs)

        storage.save_comparison = counting_save

        for name in ("projA", "projB"):
            _write_ai_project(
                tmp_path,
                name,
                "v1",
                ai_data=_sample_ai_data(
                    items=[
                        {
                            "name": "s1",
                            "type": "skill",
                            "tools": [],
                            "description": "",
                            "content": "",
                            "support_files": [],
                        }
                    ],
                    pairs=[],
                ),
                analysis_summary=_sample_summary(),
                domain_mapping={"domains": []},
            )
            vdir = tmp_path / "projects" / name / "v1"
            (vdir / "cicd").mkdir(exist_ok=True)
            (vdir / "cicd" / "ci_data.json").write_text(
                json.dumps({"workflows": {}, "actions": [], "scripts": []}), encoding="utf-8"
            )
        orig_load = storage.load_project

        def patched_load(project_name, version=None):
            data = orig_load(project_name, version)
            data["ci_data"] = {"workflows": {}, "actions": [], "scripts": []}
            return data

        storage.load_project = patched_load

        agent = CompareAgent(storage_manager=storage, llm=None)
        state = {
            "project_a": "projA",
            "project_b": "projB",
            "version_a": "v1",
            "version_b": "v1",
            "analysis_type": "both",
            "errors": [],
            "dimensions": ["complexity", "best_practices", "maintainability"],
        }
        result = agent.safe_run(state)
        cr = result["comparison_result"]

        # review blocker 核心：both 只 save 一次（原为两次 → AI 报告孤儿）
        assert len(save_calls) == 1, f"both 应只 save 一次，实际 {len(save_calls)}"
        # comparison_dir 唯一且非空
        assert result.get("comparison_dir")
        # ai_diff 仍透传（不回归阻塞#1）
        assert "ai_diff" in cr and "ai_dimensions" in cr["ai_diff"]
        # 合并报告含 CICD 段 + AI 段
        merged_md = save_calls[0]
        assert "CI/CD 架构对比报告" in merged_md
        assert "AI 工程化对比报告" in merged_md
