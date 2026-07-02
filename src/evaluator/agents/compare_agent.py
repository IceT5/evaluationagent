# CI/CD 架构对比 Agent

import json
from pathlib import Path
from typing import Optional, TypedDict, Any, List, Dict

from storage import StorageManager
from .compare_dimensions import (
    COMPARE_DIMENSIONS,
    AI_SCORE_DIMENSIONS,
    AI_STRUCTURE_DIMENSION,
    DimensionCalculator,
    MetricResult,
    DimensionResult,
)
from evaluator.core.types import ComparisonResult
from .base_agent import BaseAgent, AgentMeta

try:
    from evaluator.llm import LLMClient

    HAS_LLM = True
except ImportError:
    HAS_LLM = False

try:
    from markdown_it import MarkdownIt

    HAS_MARKDOWN = True
except ImportError:
    HAS_MARKDOWN = False


class CompareInput(TypedDict):
    project_a: str
    project_b: str
    version_a: Optional[str]
    version_b: Optional[str]
    dimensions: Optional[list[str]]


class CompareAgent(BaseAgent):
    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="CompareAgent",
            description="对比两个已分析项目的 CI/CD 架构",
            category="analysis",
            inputs=["project_a", "project_b"],
            outputs=["comparison_result", "comparison_dir"],
            dependencies=[],
        )

    def __init__(
        self,
        storage_manager: Optional[StorageManager] = None,
        llm: Optional["LLMClient"] = None,
    ):
        super().__init__()
        self.storage = storage_manager or StorageManager()
        self.calculator = DimensionCalculator()
        self.llm = llm

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return self._run_impl(state)
        except Exception as e:
            return {
                **state,
                "comparison_result": None,
                "errors": state.get("errors", []) + [f"CompareAgent: {e}"],
            }

    def _run_impl(self, state: Dict[str, Any]) -> Dict[str, Any]:
        project_a = state.get("project_a")
        project_b = state.get("project_b")
        version_a = state.get("version_a")
        version_b = state.get("version_b")
        analysis_type = state.get("analysis_type", "cicd")
        selected_dimensions = state.get("dimensions") or list(COMPARE_DIMENSIONS.keys())

        if not project_a or not project_b:
            return {
                **state,
                "errors": state.get("errors", []) + ["缺少对比项目参数"],
                "comparison_result": None,
            }

        if not self.storage.project_exists(project_a):
            return {
                **state,
                "errors": state.get("errors", []) + [f"Project not found: {project_a}"],
                "comparison_result": None,
            }
        if not self.storage.project_exists(project_b):
            return {
                **state,
                "errors": state.get("errors", []) + [f"Project not found: {project_b}"],
                "comparison_result": None,
            }

        data_a = self.storage.load_project(project_a, version_a)
        data_b = self.storage.load_project(project_b, version_b)

        if not data_a:
            return {
                **state,
                "errors": state.get("errors", []) + [f"Failed to load {project_a}"],
                "comparison_result": None,
            }
        if not data_b:
            return {
                **state,
                "errors": state.get("errors", []) + [f"Failed to load {project_b}"],
                "comparison_result": None,
            }

        metadata_a = data_a.get("metadata", {})
        metadata_b = data_b.get("metadata", {})

        if analysis_type == "ai":
            return self._run_ai_compare(state, data_a, data_b, metadata_a, metadata_b)
        elif analysis_type == "both":
            return self._run_both_compare(
                state, data_a, data_b, metadata_a, metadata_b, selected_dimensions
            )
        else:
            return self._run_cicd_compare(
                state, data_a, data_b, metadata_a, metadata_b, selected_dimensions
            )

    def _run_cicd_compare(
        self,
        state: Dict[str, Any],
        data_a: Dict,
        data_b: Dict,
        metadata_a: Dict,
        metadata_b: Dict,
        selected_dimensions: List[str],
        *,
        _persist: bool = True,
    ) -> Dict[str, Any]:
        """CICD 对比（原有逻辑）

        _persist=False 时跳过 save_comparison（供 _run_both_compare 合并后单次 save，
        避免 CICD/AI 各落一份造成 AI 报告孤儿）。compare_md/compare_html 仍随返回带出。
        """
        project_a = state.get("project_a")
        project_b = state.get("project_b")
        version_a = state.get("version_a")  # bug#1：原漏取导致下方 :199 NameError
        version_b = state.get("version_b")

        ci_data_a = data_a.get("ci_data") or {}
        ci_data_b = data_b.get("ci_data") or {}

        if not ci_data_a:
            return {
                **state,
                "errors": state.get("errors", [])
                + [f"{project_a} 的 CI/CD 数据不完整，请先完成分析"],
                "comparison_result": None,
            }
        if not ci_data_b:
            return {
                **state,
                "errors": state.get("errors", [])
                + [f"{project_b} 的 CI/CD 数据不完整，请先完成分析"],
                "comparison_result": None,
            }

        metrics_a = self.calculator.calculate_all(ci_data_a)
        metrics_b = self.calculator.calculate_all(ci_data_b)

        dimension_results = []
        dimension_scores = {"A": 0, "B": 0}

        for dim_key in selected_dimensions:
            if dim_key not in COMPARE_DIMENSIONS:
                continue

            dim_config = COMPARE_DIMENSIONS[dim_key]
            dim_results = []

            for metric_key, metric_config in dim_config["metrics"].items():
                val_a = metrics_a.get(dim_key, {}).get(metric_key)
                val_b = metrics_b.get(dim_key, {}).get(metric_key)

                result = MetricResult(
                    name=metric_config["name"],
                    value_a=val_a,
                    value_b=val_b,
                    unit=metric_config["unit"],
                    higher_is_better=metric_config["higher_is_better"],
                )
                dim_results.append(result)

            scores = self._calculate_dimension_score(
                dim_results,
                project_a,
                project_b,
                dim_key,
                metrics_a.get(dim_key, {}),
                metrics_b.get(dim_key, {}),
            )
            dim_results_obj = DimensionResult(
                name=dim_config["name"],
                metrics=dim_results,
                score_a=scores["A"],
                score_b=scores["B"],
            )
            dimension_results.append(dim_results_obj)

            dimension_scores["A"] += scores["A"]
            dimension_scores["B"] += scores["B"]

        # LLM 分析（如果可用）
        semantic_diff = None
        if self.llm and HAS_LLM:
            try:
                version_dir_a = self.storage.get_version_dir(project_a, version_a)
                version_dir_b = self.storage.get_version_dir(project_b, version_b)
                semantic_diff = self._analyze_semantic_diff(
                    project_a, project_b, version_dir_a, version_dir_b
                )
                summary = self._generate_summary_with_llm(
                    project_a, project_b, dimension_results, semantic_diff
                )
                recommendations = self._generate_recommendations_with_llm(
                    project_a, project_b, dimension_results, semantic_diff
                )
            except Exception as e:
                print(f"  [WARN] LLM 分析失败: {e}，使用规则分析")
                summary = self._generate_summary(
                    project_a,
                    project_b,
                    dimension_results,
                    dimension_scores,
                    metadata_a,
                    metadata_b,
                )
                recommendations = self._generate_recommendations(
                    metrics_a, metrics_b, dimension_results
                )
        else:
            summary = self._generate_summary(
                project_a, project_b, dimension_results, dimension_scores, metadata_a, metadata_b
            )
            recommendations = self._generate_recommendations(
                metrics_a, metrics_b, dimension_results
            )

        dimensions_dicts = [self._dim_to_dict(d) for d in dimension_results]

        comparison_result = ComparisonResult(
            success=True,
            comparison_id="",
            project_a=project_a,
            project_b=project_b,
            version_a=metadata_a.get("version_id"),
            version_b=metadata_b.get("version_id"),
            dimensions=dimensions_dicts,
            semantic_diff=semantic_diff,
            summary=summary,
            recommendations=recommendations,
        )

        compare_md = self._generate_compare_markdown(
            comparison_result, data_a, data_b, dimension_results
        )
        compare_html = self._generate_compare_html(
            comparison_result, data_a, data_b, dimension_results
        )

        comparison_id = ""
        comparison_dir = ""
        if _persist:
            comparison_id = self.storage.save_comparison(
                project_a=project_a,
                project_b=project_b,
                version_a=metadata_a.get("version_id"),
                version_b=metadata_b.get("version_id"),
                compare_md=compare_md,
                compare_html=compare_html,
                dimensions=selected_dimensions,
            )
            comparison_dir = str(self.storage.data_dir / "comparisons" / comparison_id)

        return {
            **state,
            "comparison_result": {
                "comparison_id": comparison_id,
                "project_a": project_a,
                "project_b": project_b,
                "version_a": metadata_a.get("version_id"),
                "version_b": metadata_b.get("version_id"),
                "summary": summary,
                "semantic_diff": semantic_diff,
                "dimensions": dimensions_dicts,
                "recommendations": recommendations,
                "compare_md": compare_md,
                "compare_html": compare_html,
            },
            "comparison_dir": comparison_dir,
        }

    def _run_ai_compare(
        self,
        state: Dict[str, Any],
        data_a: Dict,
        data_b: Dict,
        metadata_a: Dict,
        metadata_b: Dict,
        *,
        _persist: bool = True,
    ) -> Dict[str, Any]:
        """AI 工程化分析对比（对齐 CICD：维度体系 + 结构化对比 + 配置差异 + 改进建议 + HTML）

        _persist=False 时跳过 save_comparison（供 _run_both_compare 合并后单次 save）。
        """
        project_a = state.get("project_a")
        project_b = state.get("project_b")

        # 从 ai/ 子目录加载数据（结构化真相源）
        ai_data_a = self._load_ai_data(project_a, state.get("version_a"))
        ai_data_b = self._load_ai_data(project_b, state.get("version_b"))

        if not ai_data_a:
            return {
                **state,
                "errors": state.get("errors", [])
                + [f"{project_a} 的 AI 分析数据不存在，请先完成分析"],
                "comparison_result": None,
            }
        if not ai_data_b:
            return {
                **state,
                "errors": state.get("errors", [])
                + [f"{project_b} 的 AI 分析数据不存在，请先完成分析"],
                "comparison_result": None,
            }

        summary_a = self._load_ai_summary(project_a, state.get("version_a")) or {}
        summary_b = self._load_ai_summary(project_b, state.get("version_b")) or {}
        sf_a = summary_a.get("structural_features", {})
        sf_b = summary_b.get("structural_features", {})

        # 对比 items（集合 diff）
        items_a = {item.get("name", ""): item for item in ai_data_a.get("items", [])}
        items_b = {item.get("name", ""): item for item in ai_data_b.get("items", [])}

        added_items = set(items_b.keys()) - set(items_a.keys())
        removed_items = set(items_a.keys()) - set(items_b.keys())
        common_items = set(items_a.keys()) & set(items_b.keys())

        # 配置差异（同名 item 字段级 diff）
        changed_items = self._diff_items(items_a, items_b)

        # 对比 domains（bug#3：domains 来自 domain_mapping.json，非 ai_data）
        domain_mapping_a = self._load_domain_mapping(project_a, state.get("version_a")) or {}
        domain_mapping_b = self._load_domain_mapping(project_b, state.get("version_b")) or {}
        domains_a = self._domain_names(domain_mapping_a)
        domains_b = self._domain_names(domain_mapping_b)
        added_domains = sorted(domains_b - domains_a)
        removed_domains = sorted(domains_a - domains_b)

        # AI 维度体系：评分维度（消费 analysis_summary.scores，不经 LLM）+ 结构健康度维度
        dimension_results = self._build_ai_dimensions(
            summary_a, summary_b, ai_data_a, ai_data_b, sf_a, sf_b
        )
        dimensions_dicts = [self._dim_to_dict(d) for d in dimension_results]

        # 改进建议：消费两边 recommendations + 结构指标差距规则补充
        recommendations = self._generate_ai_recommendations(
            summary_a, summary_b, dimension_results, project_a, project_b
        )

        # 总结
        summary = self._generate_ai_summary(
            project_a,
            project_b,
            items_a,
            items_b,
            added_items,
            removed_items,
            common_items,
            domains_a,
            domains_b,
            dimension_results,
        )

        # LLM 语义对比（可选，有 LLM 才做）
        semantic_diff = ""
        if summary_a and summary_b and self.llm and HAS_LLM:
            semantic_diff = self._analyze_ai_semantic_diff(
                project_a, project_b, summary_a, summary_b
            )

        comparison_result = {
            "comparison_id": "",
            "project_a": project_a,
            "project_b": project_b,
            "analysis_type": "ai",
            "summary": summary,
            "added_items": sorted(added_items),
            "removed_items": sorted(removed_items),
            "common_items": sorted(common_items),
            "changed_items": changed_items,
            "added_domains": added_domains,
            "removed_domains": removed_domains,
            "dimensions": dimensions_dicts,
            "recommendations": recommendations,
            "semantic_diff": semantic_diff,
        }

        compare_md = self._generate_ai_compare_md(
            comparison_result, items_a, items_b, semantic_diff
        )
        compare_html = self._generate_ai_compare_html(comparison_result, dimension_results)

        comparison_id = ""
        comparison_dir = ""
        if _persist:
            comparison_id = self.storage.save_comparison(
                project_a=project_a,
                project_b=project_b,
                version_a=metadata_a.get("version_id"),
                version_b=metadata_b.get("version_id"),
                compare_md=compare_md,
                compare_html=compare_html,
                dimensions=[],
            )
            comparison_dir = str(self.storage.data_dir / "comparisons" / comparison_id)

        return {
            **state,
            "comparison_result": {
                **comparison_result,
                "comparison_id": comparison_id,
                "compare_md": compare_md,
                "compare_html": compare_html,
            },
            "comparison_dir": comparison_dir,
        }

    def _run_both_compare(
        self,
        state: Dict[str, Any],
        data_a: Dict,
        data_b: Dict,
        metadata_a: Dict,
        metadata_b: Dict,
        selected_dimensions: List[str],
    ) -> Dict[str, Any]:
        """同时对比 CICD 和 AI。

        两次子对比均 _persist=False（不落盘），合并 md/html 后只 save_comparison 一次，
        避免 CICD 与 AI 各落一份造成 AI 报告孤儿（review blocker）。
        """
        # 先跑 CICD 对比（不落盘）
        cicd_result = self._run_cicd_compare(
            state, data_a, data_b, metadata_a, metadata_b, selected_dimensions, _persist=False
        )
        if cicd_result.get("errors"):
            return cicd_result

        # 再跑 AI 对比（不落盘）
        ai_result = self._run_ai_compare(
            state, data_a, data_b, metadata_a, metadata_b, _persist=False
        )

        cicd_cr = cicd_result.get("comparison_result", {})
        ai_cr = ai_result.get("comparison_result", {})

        # 合并报告：CICD 为主，AI 段追加
        merged_md = cicd_cr.get("compare_md", "")
        if ai_cr.get("compare_md"):
            merged_md = (
                merged_md + "\n\n---\n\n" + ai_cr["compare_md"]
                if merged_md
                else ai_cr["compare_md"]
            )
        merged_html = self._merge_html(
            cicd_cr.get("compare_html", ""), ai_cr.get("compare_html", "")
        )

        # 合并 comparison_result（CICD 字段 + ai_diff；剥离内部 compare_md/compare_html）
        comparison_result = {
            k: v for k, v in cicd_cr.items() if k not in ("compare_md", "compare_html")
        }
        if ai_cr:
            comparison_result["ai_diff"] = {
                "added_items": ai_cr.get("added_items", []),
                "removed_items": ai_cr.get("removed_items", []),
                "changed_items": ai_cr.get("changed_items", []),
                "added_domains": ai_cr.get("added_domains", []),
                "removed_domains": ai_cr.get("removed_domains", []),
                "ai_dimensions": ai_cr.get("dimensions", []),
                "ai_summary": ai_cr.get("summary", ""),
                "ai_recommendations": ai_cr.get("recommendations", []),
                "ai_semantic_diff": ai_cr.get("semantic_diff", ""),
            }
        comparison_result["analysis_type"] = "both"

        # 单次落盘（合并报告），确保 AI 报告不再孤儿
        comparison_id = self.storage.save_comparison(
            project_a=state.get("project_a"),
            project_b=state.get("project_b"),
            version_a=metadata_a.get("version_id"),
            version_b=metadata_b.get("version_id"),
            compare_md=merged_md,
            compare_html=merged_html,
            dimensions=selected_dimensions,
        )
        comparison_dir = str(self.storage.data_dir / "comparisons" / comparison_id)
        comparison_result["comparison_id"] = comparison_id

        return {
            **cicd_result,
            "comparison_result": comparison_result,
            "comparison_dir": comparison_dir,
        }

    def _merge_html(self, primary_html: str, secondary_html: str) -> str:
        """把 secondary_html 的 body 内容追加到 primary_html 的 body 末尾，产出单一 HTML 文档。

        both 模式合并 CICD + AI 报告用，避免两份完整 HTML 拼接产生双 doctype。
        """
        if not secondary_html:
            return primary_html
        if not primary_html:
            return secondary_html
        import re

        body_match = re.search(r"<body[^>]*>(.*)</body>", secondary_html, re.DOTALL)
        secondary_body = body_match.group(1) if body_match else secondary_html
        sep = (
            '<div style="border-top: 4px solid #1a1a2e; margin-top: 40px; padding-top: 20px;">'
            '<h2 style="color: #1a1a2e; font-size: 24px;">AI 工程化对比</h2></div>'
        )
        if "</body>" in primary_html:
            return primary_html.replace("</body>", sep + secondary_body + "</body>", 1)
        return primary_html + sep + secondary_body

    def _load_ai_data(self, project_name: str, version_id: Optional[str] = None) -> Optional[Dict]:
        """加载 AI 分析数据"""
        try:
            version_dir = self.storage.get_version_dir(project_name, version_id)
            if not version_dir:
                return None
            version_path = Path(version_dir)

            ai_data_path = version_path / "ai" / "ai_data.json"
            if not ai_data_path.exists():
                return None

            with open(ai_data_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _load_ai_summary(
        self, project_name: str, version_id: Optional[str] = None
    ) -> Optional[Dict]:
        """加载 AI analysis_summary.json"""
        try:
            version_dir = self.storage.get_version_dir(project_name, version_id)
            if not version_dir:
                return None
            summary_path = Path(version_dir) / "ai" / "analysis_summary.json"
            if not summary_path.exists():
                return None
            with open(summary_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _load_domain_mapping(
        self, project_name: str, version_id: Optional[str] = None
    ) -> Optional[Dict]:
        """加载 AI domain_mapping.json（bug#3：domains 数据源）"""
        try:
            version_dir = self.storage.get_version_dir(project_name, version_id)
            if not version_dir:
                return None
            domain_path = Path(version_dir) / "ai" / "domain_mapping.json"
            if not domain_path.exists():
                return None
            with open(domain_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    @staticmethod
    def _domain_names(domain_mapping: Dict) -> set:
        """从 domain_mapping.json 提取 domain 名称集合。

        domain_mapping.domains 形态兼容：list[str] / list[{"name": ...}] / {"name": ...}
        """
        domains = domain_mapping.get("domains", [])
        if isinstance(domains, dict):
            domains = [domains]
        names = set()
        for d in domains:
            if isinstance(d, str):
                names.add(d)
            elif isinstance(d, dict):
                name = d.get("name") or d.get("domain")
                if name:
                    names.add(name)
        return names

    def _diff_items(self, items_a: Dict[str, Dict], items_b: Dict[str, Dict]) -> List[Dict]:
        """对 common items（同 name）做字段级 diff。

        items_a/b 为 {name: item_dict}。返回 [{name, changes:[{field,...}]}]。
        content/description 只判"是否变化 + length 提示"，不逐字 diff（纯 hash 信息量低）。
        """
        changed = []
        for name in sorted(set(items_a) & set(items_b)):
            a, b = items_a[name], items_b[name]
            changes = []
            if a.get("type") != b.get("type"):
                changes.append({"field": "type", "a": a.get("type"), "b": b.get("type")})
            ta, tb = set(a.get("tools", []) or []), set(b.get("tools", []) or [])
            if ta != tb:
                changes.append(
                    {"field": "tools", "added": sorted(tb - ta), "removed": sorted(ta - tb)}
                )
            if a.get("description") != b.get("description"):
                changes.append(
                    {
                        "field": "description",
                        "changed": True,
                        "len_a": len(a.get("description") or ""),
                        "len_b": len(b.get("description") or ""),
                    }
                )
            ca, cb = a.get("content") or "", b.get("content") or ""
            if ca != cb:
                changes.append(
                    {"field": "content", "changed": True, "len_a": len(ca), "len_b": len(cb)}
                )
            sa, sb = a.get("support_files") or [], b.get("support_files") or []
            if len(sa) != len(sb):
                changes.append({"field": "support_files", "count_a": len(sa), "count_b": len(sb)})
            if changes:
                changed.append({"name": name, "changes": changes})
        return changed

    def _build_ai_dimensions(
        self,
        summary_a: Dict,
        summary_b: Dict,
        ai_data_a: Dict,
        ai_data_b: Dict,
        sf_a: Dict,
        sf_b: Dict,
    ) -> List[DimensionResult]:
        """构建 AI 维度体系：5 评分维度（消费 scores，0-10）+ 1 结构健康度维度。"""
        scores_a = summary_a.get("scores", {}) or {}
        scores_b = summary_b.get("scores", {}) or {}
        results: List[DimensionResult] = []

        # 评分维度：每个维度 1 个指标，MetricResult.value 即该维 score（0-10）
        for dim_key, dim_config in AI_SCORE_DIMENSIONS.items():
            sc_a = scores_a.get(dim_key, {})
            sc_b = scores_b.get(dim_key, {})
            val_a = sc_a.get("score") if isinstance(sc_a, dict) else None
            val_b = sc_b.get("score") if isinstance(sc_b, dict) else None
            metric = MetricResult(
                name=dim_config["name"],
                value_a=float(val_a) if val_a is not None else None,
                value_b=float(val_b) if val_b is not None else None,
                unit="/10",
                higher_is_better=True,
            )
            results.append(
                DimensionResult(
                    name=dim_config["name"],
                    metrics=[metric],
                    score_a=metric.value_a,
                    score_b=metric.value_b,
                )
            )

        # 结构健康度维度：3 指标，由 calculate_ai_metrics 计算
        metrics_a = self.calculator.calculate_ai_metrics(ai_data_a, sf_a)
        metrics_b = self.calculator.calculate_ai_metrics(ai_data_b, sf_b)
        struct_metrics: List[MetricResult] = []
        for metric_key, metric_config in AI_STRUCTURE_DIMENSION["metrics"].items():
            struct_metrics.append(
                MetricResult(
                    name=metric_config["name"],
                    value_a=metrics_a.get(metric_key),
                    value_b=metrics_b.get(metric_key),
                    unit=metric_config["unit"],
                    higher_is_better=metric_config["higher_is_better"],
                )
            )
        results.append(
            DimensionResult(
                name=AI_STRUCTURE_DIMENSION["name"],
                metrics=struct_metrics,
                score_a=None,  # 结构维度不进 score_a/score_b（与评分维度 0-10 制不同）
                score_b=None,
            )
        )

        return results

    def _generate_ai_recommendations(
        self,
        summary_a: Dict,
        summary_b: Dict,
        dimension_results: List[DimensionResult],
        project_a: str,
        project_b: str,
    ) -> List[str]:
        """改进建议：消费两边 analysis_summary.recommendations + 结构指标差距规则补充。"""
        recs: List[str] = []
        for proj, summary in ((project_a, summary_a), (project_b, summary_b)):
            for r in summary.get("recommendations", []) or []:
                if isinstance(r, dict):
                    recs.append(f"[{proj}] {r.get('recommendation') or r.get('title') or r}")
                else:
                    recs.append(f"[{proj}] {r}")

        # 结构指标差距规则补充（类比 CICD _generate_recommendations）
        struct_dim = next(
            (d for d in dimension_results if d.name == AI_STRUCTURE_DIMENSION["name"]), None
        )
        if struct_dim:
            for m in struct_dim.metrics:
                if m.value_a is None or m.value_b is None:
                    continue
                if m.value_a == 0 and m.value_b == 0:
                    continue
                ref = max(abs(m.value_a), abs(m.value_b))
                relative_diff = abs(m.value_a - m.value_b) / ref
                if relative_diff < 0.3:
                    continue
                if m.higher_is_better:
                    loser = project_a if m.value_a < m.value_b else project_b
                    recs.append(
                        f"{loser} 的「{m.name}」（{min(m.value_a, m.value_b)}{m.unit}）"
                        f"显著落后，建议对标提升"
                    )
                else:
                    loser = project_a if m.value_a > m.value_b else project_b
                    recs.append(
                        f"{loser} 的「{m.name}」（{max(m.value_a, m.value_b)}{m.unit}）"
                        f"显著偏高，建议优化降低"
                    )

        if not recs:
            recs.append("两个项目在 AI 工程化各维度上表现相近，无需特别优化建议")
        return recs

    def _generate_ai_summary(
        self,
        project_a: str,
        project_b: str,
        items_a: Dict,
        items_b: Dict,
        added_items: set,
        removed_items: set,
        common_items: set,
        domains_a: set,
        domains_b: set,
        dimension_results: List[DimensionResult],
    ) -> str:
        """生成 AI 对比总结（规则，不依赖 LLM）。"""
        a_wins = 0
        b_wins = 0
        for d in dimension_results:
            if d.name == AI_STRUCTURE_DIMENSION["name"]:
                continue  # 结构维度 score=None，不计胜负
            if d.winner == "A":
                a_wins += 1
            elif d.winner == "B":
                b_wins += 1

        if a_wins > b_wins:
            overall = f"{project_a} 整体更优（{a_wins} 维胜出 vs {b_wins} 维）"
        elif b_wins > a_wins:
            overall = f"{project_b} 整体更优（{b_wins} 维胜出 vs {a_wins} 维）"
        else:
            overall = f"两项目评分维度整体相当（各 {a_wins} 维胜出）"

        return (
            f"## 对比总结\n\n"
            f"### 总体评估\n"
            f"- **项目 A**: {project_a}\n"
            f"- **项目 B**: {project_b}\n"
            f"- **综合评估**: {overall}\n\n"
            f"### 概览\n"
            f"- Items: {len(items_a)} vs {len(items_b)}"
            f"（新增 {len(added_items)}, 移除 {len(removed_items)}, 共有 {len(common_items)}）\n"
            f"- Domains: {len(domains_a)} vs {len(domains_b)}\n\n"
            f"> 评分源自 AI 分析摘要（analysis_summary.json），AI 评分为 0-10 制。"
        )

    def _analyze_ai_semantic_diff(
        self,
        project_a: str,
        project_b: str,
        summary_a: Dict,
        summary_b: Dict,
    ) -> str:
        """基于 analysis_summary.json 做 AI 工程化语义对比"""
        if not self.llm or not HAS_LLM:
            return ""

        def _fmt_scores(s: Dict) -> str:
            scores = s.get("scores", {})
            lines = []
            dim_names = {
                "architecture_design": "架构设计",
                "modularity": "模块化",
                "documentation": "文档覆盖度",
                "reusability": "复用性",
                "maintainability": "可维护性",
            }
            for k, v in scores.items():
                if isinstance(v, dict):
                    lines.append(
                        f"- {dim_names.get(k, k)}: {v.get('score', '?')}/10 — {v.get('rationale', '')}"
                    )
            return "\n".join(lines) or "（无评分数据）"

        def _fmt_list(items: list, key: str = "title") -> str:
            return "\n".join(f"- {i.get(key, str(i))}" for i in items[:8]) or "（无）"

        prompt = f"""## 项目 A: {project_a}

### 评分
{_fmt_scores(summary_a)}

### 优势
{_fmt_list(summary_a.get("strengths", []))}

### 不足
{_fmt_list(summary_a.get("weaknesses", []))}

---

## 项目 B: {project_b}

### 评分
{_fmt_scores(summary_b)}

### 优势
{_fmt_list(summary_b.get("strengths", []))}

### 不足
{_fmt_list(summary_b.get("weaknesses", []))}

---

请对比这两个项目的 AI 工程化成熟度，分析：
1. 评分差异及原因
2. 各自的架构优势
3. 各自的主要问题
4. 哪个项目的 AI 工程化实践更值得借鉴，以及具体原因

请用结构化的 Markdown 格式回答，用中文。"""

        system_prompt = (
            "你是一个 AI 工程化架构专家，擅长分析项目的 AI Agent/Skill 配置质量和工程化成熟度。"
        )
        try:
            return self.llm.chat(prompt, system_prompt)
        except Exception:
            return ""

    def _generate_ai_compare_md(
        self, comparison_result: Dict, items_a: Dict, items_b: Dict, semantic_diff: str = ""
    ) -> str:
        """生成 AI 对比的 Markdown 报告（含评分维度表 + 结构健康度表 + 配置差异）"""
        project_a = comparison_result["project_a"]
        project_b = comparison_result["project_b"]
        dimensions = comparison_result.get("dimensions", [])
        score_dims = [d for d in dimensions if d.get("name") != AI_STRUCTURE_DIMENSION["name"]]
        struct_dim = next(
            (d for d in dimensions if d.get("name") == AI_STRUCTURE_DIMENSION["name"]), None
        )

        lines = [
            "# AI 工程化对比报告",
            "",
            "## 概览",
            "",
            f"| 指标 | {project_a} | {project_b} |",
            "|------|------|------|",
            f"| Items 总数 | {len(items_a)} | {len(items_b)} |",
            f"| 新增 | - | {len(comparison_result.get('added_items', []))} |",
            f"| 移除 | {len(comparison_result.get('removed_items', []))} | - |",
            f"| 共有 | {len(comparison_result.get('common_items', []))} | {len(comparison_result.get('common_items', []))} |",
        ]

        if comparison_result.get("summary"):
            lines += ["", "## 对比总结", "", comparison_result["summary"]]

        # 评分维度对比表（5 维 score_a/score_b/winner）
        lines += [
            "",
            "## 评分维度对比",
            "",
            "> 评分源自 AI 分析摘要（analysis_summary.json），AI 评分为 0-10 制。",
            "",
            f"| 维度 | {project_a} | {project_b} | 胜出 |",
            "|------|------|------|------|",
        ]
        for d in score_dims:
            sa = d.get("score_a")
            sb = d.get("score_b")
            winner = d.get("winner", "N/A")
            winner_text = {"A": project_a, "B": project_b, "tie": "平手", "N/A": "N/A"}.get(
                winner, "N/A"
            )
            sa_str = f"{sa}/10" if sa is not None else "N/A"
            sb_str = f"{sb}/10" if sb is not None else "N/A"
            lines.append(f"| {d.get('name')} | {sa_str} | {sb_str} | {winner_text} |")

        # 结构健康度表
        if struct_dim:
            lines += [
                "",
                "## 结构健康度",
                "",
                f"| 指标 | {project_a} | {project_b} | 胜出 |",
                "|------|------|------|------|",
            ]
            for m in struct_dim.get("metrics", []):
                va = m.get("value_a")
                vb = m.get("value_b")
                va_str = f"{va}{m.get('unit', '')}" if va is not None else "N/A"
                vb_str = f"{vb}{m.get('unit', '')}" if vb is not None else "N/A"
                winner = m.get("winner", "N/A")
                winner_text = {"A": project_a, "B": project_b, "tie": "平手", "N/A": "N/A"}.get(
                    winner, "N/A"
                )
                lines.append(f"| {m.get('name')} | {va_str} | {vb_str} | {winner_text} |")

        # 配置差异（同名 item 字段级）
        changed_items = comparison_result.get("changed_items", [])
        if changed_items:
            lines += ["", "## 配置差异（共有 Items）", ""]
            for c in changed_items:
                lines.append(f"### {c['name']}")
                for ch in c.get("changes", []):
                    field = ch.get("field")
                    if field == "type":
                        lines.append(f"- **type**: `{ch.get('a')}` → `{ch.get('b')}`")
                    elif field == "tools":
                        lines.append(
                            f"- **tools**: 新增 {ch.get('added', [])}, 移除 {ch.get('removed', [])}"
                        )
                    elif field in ("description", "content"):
                        lines.append(
                            f"- **{field}**: 变化（长度 {ch.get('len_a')} → {ch.get('len_b')}）"
                        )
                    elif field == "support_files":
                        lines.append(
                            f"- **support_files**: 数量 {ch.get('count_a')} → {ch.get('count_b')}"
                        )
                lines.append("")

        if comparison_result.get("added_items"):
            lines.append("\n## 新增 Items\n")
            for item in comparison_result["added_items"]:
                lines.append(f"- {item}")

        if comparison_result.get("removed_items"):
            lines.append("\n## 移除 Items\n")
            for item in comparison_result["removed_items"]:
                lines.append(f"- {item}")

        if comparison_result.get("added_domains"):
            lines.append("\n## 新增 Domains\n")
            for d in comparison_result["added_domains"]:
                lines.append(f"- {d}")

        if comparison_result.get("removed_domains"):
            lines.append("\n## 移除 Domains\n")
            for d in comparison_result["removed_domains"]:
                lines.append(f"- {d}")

        recommendations = comparison_result.get("recommendations", [])
        if recommendations:
            lines += ["", "## 改进建议", ""]
            for i, rec in enumerate(recommendations, 1):
                lines.append(f"{i}. {rec}")

        if semantic_diff:
            lines += ["", "## 架构设计差异分析", "", semantic_diff]

        return "\n".join(lines)

    def _analyze_semantic_diff(
        self,
        project_a: str,
        project_b: str,
        version_dir_a: str,
        version_dir_b: str,
    ) -> str:
        """使用 LLM 分析架构模式差异"""
        if not self.llm or not HAS_LLM:
            return ""

        system_prompt = """你是一个 CI/CD 架构专家，擅长分析 GitHub Actions 工作流的架构设计模式。
请从以下角度分析：
1. 工作流设计模式（串行/并行/矩阵等）
2. 复用策略（Actions、Reusable Workflows、模板）
3. 依赖管理策略（Caching、依赖预取等）
4. 部署策略（蓝绿、金丝雀、滚动等）
5. 安全最佳实践（权限控制、密钥管理）
6. 可扩展性和可维护性

请用中文回答，使用 Markdown 格式。"""

        dir_a = Path(version_dir_a)
        dir_b = Path(version_dir_b)

        def _resolve_path(d: Path, filename: str) -> Path:
            cicd_path = d / "cicd" / filename
            if cicd_path.exists():
                return cicd_path
            return d / filename

        summary_a = {}
        summary_b = {}
        sa_path = _resolve_path(dir_a, "analysis_summary.json")
        if sa_path.exists():
            with open(sa_path, "r", encoding="utf-8") as f:
                summary_a = json.load(f)
        sb_path = _resolve_path(dir_b, "analysis_summary.json")
        if sb_path.exists():
            with open(sb_path, "r", encoding="utf-8") as f:
                summary_b = json.load(f)

        arch_a = {}
        arch_b = {}
        aa_path = _resolve_path(dir_a, "architecture.json")
        if aa_path.exists():
            with open(aa_path, "r", encoding="utf-8") as f:
                arch_a = json.load(f)
        ab_path = _resolve_path(dir_b, "architecture.json")
        if ab_path.exists():
            with open(ab_path, "r", encoding="utf-8") as f:
                arch_b = json.load(f)

        md_a = ""
        md_b = ""
        ma_path = _resolve_path(dir_a, "CI_ARCHITECTURE.md")
        if ma_path.exists():
            with open(ma_path, "r", encoding="utf-8") as f:
                md_a = f.read()[:8000]
        mb_path = _resolve_path(dir_b, "CI_ARCHITECTURE.md")
        if mb_path.exists():
            with open(mb_path, "r", encoding="utf-8") as f:
                md_b = f.read()[:8000]

        prompt = f"""## 项目 A: {project_a}

### 分析摘要
```json
{json.dumps(summary_a, ensure_ascii=False, indent=2)}
```

### 架构层级
```json
{json.dumps(arch_a, ensure_ascii=False, indent=2)}
```

### Markdown 报告摘要
```
{md_a}
```

---

## 项目 B: {project_b}

### 分析摘要
```json
{json.dumps(summary_b, ensure_ascii=False, indent=2)}
```

### 架构层级
```json
{json.dumps(arch_b, ensure_ascii=False, indent=2)}
```

### Markdown 报告摘要
```
{md_b}
```

---

请分析这两个项目在 CI/CD 架构设计上的主要差异，包括：
1. 各自的优势架构模式
2. 存在的架构问题或反模式
3. 关键的设计选择对比

请用结构化的 Markdown 格式回答。"""

        return self.llm.chat(prompt, system_prompt)

    def _generate_summary_with_llm(
        self,
        project_a: str,
        project_b: str,
        dimension_results: list,
        semantic_diff: str,
    ) -> str:
        """使用 LLM 生成对比总结"""
        if not self.llm or not HAS_LLM:
            return ""

        system_prompt = """你是一个 CI/CD 架构评估专家，擅长总结项目对比结果。
请基于定量指标和定性分析，生成一份清晰、有见地的对比总结。
请用中文回答，使用 Markdown 格式。"""

        dimensions_list = [self._dim_to_dict(d) for d in dimension_results]
        dimensions_str = json.dumps(dimensions_list, ensure_ascii=False, indent=2)

        prompt = f"""## 项目对比
- 项目 A: {project_a}
- 项目 B: {project_b}

## 定量维度得分
```json
{dimensions_str}
```

## 架构模式差异分析
{semantic_diff}

---

请生成一份总结，包括：
1. 总体评估（哪个项目更好，好在哪里）
2. 各维度的关键发现
3. 两个项目的主要差距

请用中文回答。"""

        return self.llm.chat(prompt, system_prompt)

    def _generate_recommendations_with_llm(
        self,
        project_a: str,
        project_b: str,
        dimension_results: list,
        semantic_diff: str,
    ) -> List[str]:
        """使用 LLM 生成改进建议"""
        if not self.llm or not HAS_LLM:
            return []

        system_prompt = """你是一个 CI/CD 架构优化专家，擅长给出可操作的改进建议。
请根据对比分析，为落后的项目提供具体的改进建议。
请用中文回答，输出 JSON 数组格式的建议列表。"""

        dimensions_list = [self._dim_to_dict(d) for d in dimension_results]
        dimensions_str = json.dumps(dimensions_list, ensure_ascii=False, indent=2)

        prompt = f"""## 项目对比
- 项目 A: {project_a}
- 项目 B: {project_b}

## 定量维度得分
```json
{dimensions_str}
```

## 架构模式差异分析
{semantic_diff}

---

请为两个项目分别提供改进建议。输出格式：
```json
[
  {{"project": "{project_a}", "recommendation": "建议内容..."}},
  {{"project": "{project_b}", "recommendation": "建议内容..."}}
]
```

只输出 JSON，不要有其他内容。"""

        try:
            result = self.llm.chat(prompt, system_prompt)
            recs = json.loads(result)
            if isinstance(recs, list):
                return [
                    f"{r.get('project', 'N/A')}: {r.get('recommendation', '')}" for r in recs[:6]
                ]
        except Exception:
            pass

        return []

    def _calculate_dimension_score(
        self,
        metrics: list[MetricResult],
        project_a: str = "",
        project_b: str = "",
        dimension_key: str = "",
        metrics_a: dict = None,
        metrics_b: dict = None,
    ) -> dict:
        """计算维度得分 - 使用 LLM 判定"""
        return self._calculate_dimension_score_with_llm(
            project_a, project_b, dimension_key, metrics_a or {}, metrics_b or {}
        )

    def _calculate_dimension_score_with_llm(
        self,
        project_a: str,
        project_b: str,
        dimension_key: str,
        metrics_a: dict,
        metrics_b: dict,
    ) -> dict:
        """使用 LLM 判定维度得分"""

        dimension_names = {
            "complexity": "架构复杂度",
            "best_practices": "最佳实践",
            "maintainability": "可维护性",
        }
        dimension_name = dimension_names.get(dimension_key, dimension_key)

        prompt = f"""你是一个 CI/CD 架构专家，请评估两个项目在"{dimension_name}"维度的得分。

## 项目 A: {project_a}
指标数据：
```json
{json.dumps(metrics_a, indent=2, ensure_ascii=False)}
```

## 项目 B: {project_b}
指标数据：
```json
{json.dumps(metrics_b, indent=2, ensure_ascii=False)}
```

## 评分要求
1. 考虑项目类型和业务复杂度
2. 不要单纯比较数量，要评估"必要的复杂度"
3. 满分 100 分，两个项目的得分之和应该接近 100
4. 如果一个项目明显更优，得分应该显著高于另一个

## 输出格式
只输出 JSON，不要其他内容：
{{"score_a": <0-100>, "score_b": <0-100>, "reasoning": "<评分理由>"}}
"""

        try:
            response = self.llm.chat(prompt)

            import re

            json_match = re.search(r'\{[^{}]*"score_a"[^{}]*\}', response, re.DOTALL)
            if json_match:
                result = json.loads(json_match.group())
                return {
                    "A": round(float(result.get("score_a", 50)), 1),
                    "B": round(float(result.get("score_b", 50)), 1),
                }
        except Exception as e:
            print(f"  [WARN] LLM 评分失败: {e}，使用规则计算")

        # 回退
        return {"A": 50.0, "B": 50.0}

    def _generate_summary(
        self,
        project_a: str,
        project_b: str,
        dimension_results: list[DimensionResult],
        dimension_scores: dict,
        metadata_a: dict,
        metadata_b: dict,
    ) -> str:
        overall_winner = "平手"
        if dimension_scores["A"] > dimension_scores["B"]:
            overall_winner = project_a
        elif dimension_scores["B"] > dimension_scores["A"]:
            overall_winner = project_b

        dim_winners = []
        for d in dimension_results:
            if d.score_a > d.score_b:
                dim_winners.append(f"{d.name}（{project_a}胜）")
            elif d.score_b > d.score_a:
                dim_winners.append(f"{d.name}（{project_b}胜）")
            else:
                dim_winners.append(f"{d.name}（平手）")

        summary = f"""## 对比总结

### 总体评估
- **项目 A**: {project_a}
- **项目 B**: {project_b}
- **综合胜出**: {overall_winner}

### 各维度表现
"""
        for winner in dim_winners:
            summary += f"- {winner}\n"

        return summary

    def _generate_recommendations(
        self,
        metrics_a: dict,
        metrics_b: dict,
        dimension_results: list[DimensionResult],
    ) -> list[str]:
        recommendations = []

        for dim_result in dimension_results:
            for metric in dim_result.metrics:
                if metric.value_a is None or metric.value_b is None:
                    continue

                diff = abs(metric.value_a - metric.value_b)
                max_val = max(abs(metric.value_a), abs(metric.value_b), 1)

                if max_val == 0:
                    continue

                relative_diff = diff / max_val
                if relative_diff < 0.2:
                    continue

                if metric.higher_is_better:
                    if metric.value_b < metric.value_a * 0.7:
                        recommendations.append(
                            f"{dim_result.name} - {metric.name}: "
                            f"{metric.value_b}{metric.unit} 显著低于 {metric.value_a}{metric.unit}，"
                            f"建议参考 {metric.name} 的实现方式"
                        )
                else:
                    if metric.value_b > metric.value_a * 1.3:
                        recommendations.append(
                            f"{dim_result.name} - {metric.name}: "
                            f"{metric.value_b}{metric.unit} 显著高于 {metric.value_a}{metric.unit}，"
                            f"考虑优化以降低复杂度"
                        )

        if not recommendations:
            recommendations.append("两个项目在各项指标上表现相近，无需特别优化建议")

        return recommendations

    def _markdown_to_html(self, md_text: str) -> str:
        """将 Markdown 转换为 HTML"""
        if not md_text:
            return ""

        if not HAS_MARKDOWN:
            return f"<pre style='white-space: pre-wrap;'>{md_text}</pre>"

        try:
            md = MarkdownIt()
            md.enable("table")  # 启用表格支持
            html = md.render(md_text)
            return html
        except Exception as e:
            print(f"  [WARN] Markdown 转 HTML 失败: {e}")
            return f"<pre style='white-space: pre-wrap;'>{md_text}</pre>"

    def _dim_to_dict(self, dim: DimensionResult) -> dict:
        return {
            "name": dim.name,
            "metrics": [
                {
                    "name": m.name,
                    "value_a": m.value_a,
                    "value_b": m.value_b,
                    "unit": m.unit,
                    "winner": m.winner,
                }
                for m in dim.metrics
            ],
            "score_a": dim.score_a,
            "score_b": dim.score_b,
            "winner": dim.winner,
        }

    def _generate_ai_compare_html(self, comparison_result: Dict, dimension_results: list) -> str:
        """生成 AI 对比的 HTML 报告（独立方法，不改 CICD 的 _generate_compare_html）。

        复用 CICD 的 CSS 与卡片结构，差异点：
        - 标题"AI 工程化对比报告"
        - 评分维度 score_bar 渲染 score * 10（0-10 → 0-100 宽度）
        - 标注"AI 评分 0-10 制"
        - 配置差异 section
        """
        project_a = comparison_result.get("project_a", "A")
        project_b = comparison_result.get("project_b", "B")
        score_dims = [d for d in dimension_results if d.name != AI_STRUCTURE_DIMENSION["name"]]
        struct_dim = next(
            (d for d in dimension_results if d.name == AI_STRUCTURE_DIMENSION["name"]), None
        )

        def _score_pct(score) -> float:
            # 0-10 → 0-100 宽度百分比
            return 0.0 if score is None else max(0.0, min(100.0, float(score) * 10))

        def _winner_text(winner: str) -> str:
            return {"A": project_a, "B": project_b, "tie": "平手", "N/A": "N/A"}.get(winner, "N/A")

        def _winner_class(winner: str) -> str:
            return {"A": "winner-a", "B": "winner-b", "tie": "winner-tie"}.get(winner, "")

        def _card_class(winner: str) -> str:
            return {"A": "card-a", "B": "card-b", "tie": "card-tie"}.get(winner, "")

        # 评分维度卡片
        dimension_cards = ""
        for dim in score_dims:
            metrics_rows = ""
            for m in dim.metrics:
                val_a = f"{m.value_a}/10" if m.value_a is not None else "N/A"
                val_b = f"{m.value_b}/10" if m.value_b is not None else "N/A"
                metrics_rows += f"""
                    <tr class="{_winner_class(m.winner)}">
                        <td>{m.name}</td>
                        <td>{val_a}</td>
                        <td>{val_b}</td>
                        <td>{_winner_text(m.winner)}</td>
                    </tr>"""
            dim_winner_class = _card_class(dim.winner)
            dim_winner_text = _winner_text(dim.winner)
            score_label = (
                f"({max(dim.score_a or 0, dim.score_b or 0):.1f}/10)"
                if (dim.score_a is not None or dim.score_b is not None)
                else "(N/A)"
            )
            dimension_cards += f"""
                <div class="dimension-card {dim_winner_class}">
                    <div class="card-header">
                        <h3>{dim.name}</h3>
                        <span class="winner-badge">胜出: {dim_winner_text} {score_label}</span>
                    </div>
                    <table class="metrics-table">
                        <thead>
                            <tr><th>指标</th><th>{project_a}</th><th>{project_b}</th><th>胜出</th></tr>
                        </thead>
                        <tbody>{metrics_rows}
                        </tbody>
                    </table>
                    <div class="score-bar">
                        <div class="score-a" style="width: {_score_pct(dim.score_a)}%">{dim.score_a if dim.score_a is not None else "N/A"}</div>
                        <div class="score-b" style="width: {_score_pct(dim.score_b)}%">{dim.score_b if dim.score_b is not None else "N/A"}</div>
                    </div>
                </div>"""

        # 结构健康度卡片
        structure_card = ""
        if struct_dim:
            metrics_rows = ""
            for m in struct_dim.metrics:
                val_a = f"{m.value_a}{m.unit}" if m.value_a is not None else "N/A"
                val_b = f"{m.value_b}{m.unit}" if m.value_b is not None else "N/A"
                metrics_rows += f"""
                    <tr class="{_winner_class(m.winner)}">
                        <td>{m.name}</td>
                        <td>{val_a}</td>
                        <td>{val_b}</td>
                        <td>{_winner_text(m.winner)}</td>
                    </tr>"""
            structure_card = f"""
                <div class="dimension-card card-tie">
                    <div class="card-header">
                        <h3>{struct_dim.name}</h3>
                    </div>
                    <table class="metrics-table">
                        <thead>
                            <tr><th>指标</th><th>{project_a}</th><th>{project_b}</th><th>胜出</th></tr>
                        </thead>
                        <tbody>{metrics_rows}
                        </tbody>
                    </table>
                </div>"""

        # 配置差异 section
        config_diff_section = ""
        changed_items = comparison_result.get("changed_items", [])
        if changed_items:
            diff_rows = ""
            for c in changed_items:
                change_texts = []
                for ch in c.get("changes", []):
                    field = ch.get("field")
                    if field == "type":
                        change_texts.append(f"type: {ch.get('a')} → {ch.get('b')}")
                    elif field == "tools":
                        change_texts.append(
                            f"tools +{ch.get('added', [])} -{ch.get('removed', [])}"
                        )
                    elif field in ("description", "content"):
                        change_texts.append(f"{field}: {ch.get('len_a')}→{ch.get('len_b')}")
                    elif field == "support_files":
                        change_texts.append(
                            f"support_files: {ch.get('count_a')}→{ch.get('count_b')}"
                        )
                diff_rows += (
                    f"<tr><td>{c.get('name')}</td><td>{'<br>'.join(change_texts) or '-'}</td></tr>"
                )
            config_diff_section = f"""
        <div class="card">
            <div class="card-header"><h2>配置差异（共有 Items）</h2></div>
            <table>
                <thead><tr><th>Item</th><th>变化</th></tr></thead>
                <tbody>{diff_rows}
                </tbody>
            </table>
        </div>"""

        # 改进建议 section
        recommendations_section = ""
        recommendations = comparison_result.get("recommendations", [])
        if recommendations:
            recommendations_list = "".join(f"<li>{r}</li>" for r in recommendations)
            recommendations_section = f"""
        <div class="card recommendations">
            <h3>改进建议</h3>
            <ul>{recommendations_list}
            </ul>
        </div>"""

        # 总结 section
        summary_section = ""
        if comparison_result.get("summary"):
            summary_html = self._markdown_to_html(comparison_result["summary"])
            summary_section = f"""
        <div class="card">
            <div class="card-header"><h2>对比总结</h2></div>
            <div class="summary-content" style="padding: 20px;">{summary_html}</div>
        </div>"""

        # 架构差异 section
        semantic_diff_section = ""
        if comparison_result.get("semantic_diff"):
            semantic_diff_html = self._markdown_to_html(comparison_result["semantic_diff"])
            semantic_diff_section = f"""
        <div class="card">
            <div class="card-header"><h2>架构设计差异分析</h2></div>
            <div class="analysis-content" style="padding: 20px;">{semantic_diff_html}</div>
        </div>"""

        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>AI 工程化对比报告 - {project_a} vs {project_b}</title>
    <style>
        :root {{ --primary: #3498db; --success: #2ecc71; --warning: #f39c12; --danger: #e74c3c; --dark: #1a1a2e; --gray: #95a5a6; }}
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f5f5f5; color: #333; line-height: 1.6; }}
        .container {{ max-width: 1400px; margin: 0 auto; padding: 20px; }}
        .header {{ background: linear-gradient(135deg, var(--dark) 0%, #2c3e50 100%); color: white; padding: 40px; border-radius: 12px; margin-bottom: 30px; }}
        .header h1 {{ font-size: 28px; margin-bottom: 10px; }}
        .header .subtitle {{ opacity: 0.8; font-size: 14px; }}
        .card {{ background: white; border-radius: 12px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); margin-bottom: 20px; overflow: hidden; }}
        .card-header {{ background: #f8f9fa; padding: 20px; border-bottom: 1px solid #eee; display: flex; justify-content: space-between; align-items: center; }}
        .card-header h2 {{ color: var(--dark); font-size: 20px; }}
        table {{ width: 100%; border-collapse: collapse; }}
        th {{ background: var(--primary); color: white; padding: 12px 15px; text-align: left; font-weight: 600; }}
        td {{ padding: 12px 15px; border-bottom: 1px solid #eee; }}
        tr:hover {{ background: #f8f9fa; }}
        .winner-a {{ background: rgba(52, 152, 219, 0.1); }}
        .winner-b {{ background: rgba(46, 204, 113, 0.1); }}
        .winner-tie {{ background: rgba(243, 156, 18, 0.1); }}
        .dimension-card {{ background: white; border-radius: 12px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); margin-bottom: 20px; overflow: hidden; }}
        .dimension-card.card-a {{ border-left: 4px solid var(--primary); }}
        .dimension-card.card-b {{ border-left: 4px solid var(--success); }}
        .dimension-card.card-tie {{ border-left: 4px solid var(--warning); }}
        .winner-badge {{ background: var(--primary); color: white; padding: 6px 12px; border-radius: 20px; font-size: 12px; }}
        .score-bar {{ display: flex; height: 30px; background: #eee; border-radius: 0 0 12px 12px; overflow: hidden; }}
        .score-a {{ background: var(--primary); color: white; display: flex; align-items: center; justify-content: center; font-weight: 600; font-size: 12px; }}
        .score-b {{ background: var(--success); color: white; display: flex; align-items: center; justify-content: center; font-weight: 600; font-size: 12px; }}
        .recommendations {{ background: #fff3cd; border-radius: 8px; padding: 20px; margin-top: 20px; }}
        .recommendations h3 {{ color: #856404; margin-bottom: 15px; }}
        .recommendations ul {{ margin-left: 20px; }}
        .recommendations li {{ color: #856404; margin-bottom: 8px; }}
        .analysis-content table, .summary-content table {{ width: 100%; border-collapse: collapse; margin: 20px 0; background: white; border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }}
        .analysis-content th, .summary-content th {{ background: var(--primary); color: white; padding: 12px 15px; text-align: left; font-weight: 600; }}
        .analysis-content td, .summary-content td {{ padding: 12px 15px; border-bottom: 1px solid #eee; vertical-align: top; }}
        .analysis-content h2, .summary-content h2 {{ color: var(--dark); font-size: 20px; margin: 30px 0 15px; padding-bottom: 10px; border-bottom: 2px solid #eee; }}
        .analysis-content strong, .summary-content strong {{ color: var(--primary); font-weight: 600; }}
        .footnote {{ color: var(--gray); font-size: 13px; margin: 10px 0 20px; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>AI 工程化对比报告</h1>
            <div class="subtitle">{project_a} vs {project_b}（AI 评分 0-10 制）</div>
        </div>
        <p class="footnote">评分源自 AI 分析摘要（analysis_summary.json）</p>

        <h2 style="margin: 30px 0 20px;">评分维度对比</h2>
        {dimension_cards}

        {structure_card}

        {config_diff_section}

        {summary_section}

        {semantic_diff_section}

        {recommendations_section}
    </div>
</body>
</html>"""

    def _generate_compare_markdown(
        self, result: ComparisonResult, data_a: dict, data_b: dict, dimension_results: list
    ) -> str:
        md = f"""# CI/CD 架构对比报告

## 项目信息

| 项目 | 名称 | 版本 | 分析时间 |
|------|------|------|----------|
| A | {result.project_a} | {data_a.get("metadata", {}).get("version_id", "N/A")} | {data_a.get("metadata", {}).get("analyzed_at", "N/A")[:10]} |
| B | {result.project_b} | {data_b.get("metadata", {}).get("version_id", "N/A")} | {data_b.get("metadata", {}).get("analyzed_at", "N/A")[:10]} |

"""

        # 添加架构分析（如果有）
        if result.semantic_diff:
            md += f"""## 架构分析

{result.semantic_diff}

"""

        md += f"""## 对比总结

{result.summary}

## 详细对比

"""
        for dim in dimension_results:
            md += f"### {dim.name}\n\n"
            md += f"| 指标 | {result.project_a} | {result.project_b} | 胜出 |\n"
            md += f"|------|------|------|------|\n"
            for m in dim.metrics:
                val_a = f"{m.value_a}{m.unit}" if m.value_a is not None else "N/A"
                val_b = f"{m.value_b}{m.unit}" if m.value_b is not None else "N/A"
                winner = {
                    "A": result.project_a,
                    "B": result.project_b,
                    "tie": "平手",
                    "N/A": "N/A",
                }.get(m.winner, "N/A")
                md += f"| {m.name} | {val_a} | {val_b} | {winner} |\n"
            md += f"\n**维度得分**: {result.project_a}={dim.score_a}分, {result.project_b}={dim.score_b}分\n\n"

        if result.recommendations:
            md += "\n## 改进建议\n\n"
            for i, rec in enumerate(result.recommendations, 1):
                md += f"{i}. {rec}\n"

        return md

    def _generate_compare_html(
        self, result: ComparisonResult, data_a: dict, data_b: dict, dimension_results: list
    ) -> str:
        project_info_rows = f"""
            <tr>
                <td><strong>A</strong></td>
                <td>{result.project_a}</td>
                <td>{data_a.get("metadata", {}).get("version_id", "N/A")}</td>
                <td>{data_a.get("metadata", {}).get("analyzed_at", "N/A")[:10]}</td>
            </tr>
            <tr>
                <td><strong>B</strong></td>
                <td>{result.project_b}</td>
                <td>{data_b.get("metadata", {}).get("version_id", "N/A")}</td>
                <td>{data_b.get("metadata", {}).get("analyzed_at", "N/A")[:10]}</td>
            </tr>
        """

        dimension_cards = ""
        for dim in dimension_results:
            metrics_rows = ""
            for m in dim.metrics:
                val_a = f"{m.value_a}{m.unit}" if m.value_a is not None else "N/A"
                val_b = f"{m.value_b}{m.unit}" if m.value_b is not None else "N/A"
                winner_class = {"A": "winner-a", "B": "winner-b", "tie": "winner-tie"}.get(
                    m.winner, ""
                )
                winner_text = {"A": result.project_a, "B": result.project_b, "tie": "平手"}.get(
                    m.winner, "-"
                )
                metrics_rows += f"""
                    <tr class="{winner_class}">
                        <td>{m.name}</td>
                        <td>{val_a}</td>
                        <td>{val_b}</td>
                        <td>{winner_text}</td>
                    </tr>
                """

            dim_winner_class = {"A": "card-a", "B": "card-b", "tie": "card-tie"}.get(dim.winner, "")
            dim_winner_text = {"A": result.project_a, "B": result.project_b, "tie": "平手"}.get(
                dim.winner, ""
            )

            dimension_cards += f"""
                <div class="dimension-card {dim_winner_class}">
                    <div class="card-header">
                        <h3>{dim.name}</h3>
                        <span class="winner-badge">胜出: {dim_winner_text} ({max(dim.score_a, dim.score_b):.1f}分)</span>
                    </div>
                    <table class="metrics-table">
                        <thead>
                            <tr>
                                <th>指标</th>
                                <th>{result.project_a}</th>
                                <th>{result.project_b}</th>
                                <th>胜出</th>
                            </tr>
                        </thead>
                        <tbody>
                            {metrics_rows}
                        </tbody>
                    </table>
                    <div class="score-bar">
                        <div class="score-a" style="width: {dim.score_a}%">{dim.score_a}</div>
                        <div class="score-b" style="width: {dim.score_b}%">{dim.score_b}</div>
                    </div>
                </div>
            """

        recommendations_section = ""
        if result.recommendations:
            recommendations_list = ""
            for i, rec in enumerate(result.recommendations, 1):
                recommendations_list += f"<li>{rec}</li>"

            recommendations_section = f"""
        <div class="card recommendations">
            <h3>改进建议</h3>
            <ul>
                {recommendations_list}
            </ul>
        </div>
"""

        semantic_diff_section = ""
        if result.semantic_diff:
            semantic_diff_html = self._markdown_to_html(result.semantic_diff)
            semantic_diff_section = f"""
        <div class="card">
            <div class="card-header">
                <h2>架构分析</h2>
            </div>
            <div class="analysis-content" style="padding: 20px;">
                {semantic_diff_html}
            </div>
        </div>
"""

        summary_section = ""
        if result.summary:
            summary_html = self._markdown_to_html(result.summary)
            summary_section = f"""
        <div class="card">
            <div class="card-header">
                <h2>对比总结</h2>
            </div>
            <div class="summary-content" style="padding: 20px;">
                {summary_html}
            </div>
        </div>
"""

        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CI/CD 架构对比报告 - {result.project_a} vs {result.project_b}</title>
    <style>
        :root {{
            --primary: #3498db;
            --success: #2ecc71;
            --warning: #f39c12;
            --danger: #e74c3c;
            --dark: #1a1a2e;
            --gray: #95a5a6;
        }}
        
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background: #f5f5f5;
            color: #333;
            line-height: 1.6;
        }}
        
        .container {{
            max-width: 1400px;
            margin: 0 auto;
            padding: 20px;
        }}
        
        .header {{
            background: linear-gradient(135deg, var(--dark) 0%, #2c3e50 100%);
            color: white;
            padding: 40px;
            border-radius: 12px;
            margin-bottom: 30px;
        }}
        
        .header h1 {{
            font-size: 28px;
            margin-bottom: 10px;
        }}
        
        .header .subtitle {{
            opacity: 0.8;
            font-size: 14px;
        }}
        
        .card {{
            background: white;
            border-radius: 12px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
            margin-bottom: 20px;
            overflow: hidden;
        }}
        
        .card-header {{
            background: #f8f9fa;
            padding: 20px;
            border-bottom: 1px solid #eee;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        
        .card-header h2 {{
            color: var(--dark);
            font-size: 20px;
        }}
        
        table {{
            width: 100%;
            border-collapse: collapse;
        }}
        
        th {{
            background: var(--primary);
            color: white;
            padding: 12px 15px;
            text-align: left;
            font-weight: 600;
        }}
        
        td {{
            padding: 12px 15px;
            border-bottom: 1px solid #eee;
        }}
        
        tr:hover {{
            background: #f8f9fa;
        }}
        
        .winner-a {{
            background: rgba(52, 152, 219, 0.1);
        }}
        
        .winner-b {{
            background: rgba(46, 204, 113, 0.1);
        }}
        
        .winner-tie {{
            background: rgba(243, 156, 18, 0.1);
        }}
        
        .dimension-card {{
            background: white;
            border-radius: 12px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
            margin-bottom: 20px;
            overflow: hidden;
        }}
        
        .dimension-card.card-a {{
            border-left: 4px solid var(--primary);
        }}
        
        .dimension-card.card-b {{
            border-left: 4px solid var(--success);
        }}
        
        .dimension-card.card-tie {{
            border-left: 4px solid var(--warning);
        }}
        
        .winner-badge {{
            background: var(--primary);
            color: white;
            padding: 6px 12px;
            border-radius: 20px;
            font-size: 12px;
        }}
        
        .score-bar {{
            display: flex;
            height: 30px;
            background: #eee;
            border-radius: 0 0 12px 12px;
            overflow: hidden;
        }}
        
        .score-a {{
            background: var(--primary);
            color: white;
            display: flex;
            align-items: center;
            justify-content: center;
            font-weight: 600;
            font-size: 12px;
        }}
        
        .score-b {{
            background: var(--success);
            color: white;
            display: flex;
            align-items: center;
            justify-content: center;
            font-weight: 600;
            font-size: 12px;
        }}
        
        .recommendations {{
            background: #fff3cd;
            border-radius: 8px;
            padding: 20px;
            margin-top: 20px;
        }}
        
        .recommendations h3 {{
            color: #856404;
            margin-bottom: 15px;
        }}
        
        .recommendations ul {{
            margin-left: 20px;
        }}
        
        .recommendations li {{
            color: #856404;
            margin-bottom: 8px;
        }}
        
        .analysis-content table,
        .summary-content table {{
            width: 100%;
            border-collapse: collapse;
            margin: 20px 0;
            background: white;
            border-radius: 8px;
            overflow: hidden;
            box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }}
        
        .analysis-content th,
        .summary-content th {{
            background: var(--primary);
            color: white;
            padding: 12px 15px;
            text-align: left;
            font-weight: 600;
        }}
        
        .analysis-content td,
        .summary-content td {{
            padding: 12px 15px;
            border-bottom: 1px solid #eee;
            vertical-align: top;
        }}
        
        .analysis-content tr:hover,
        .summary-content tr:hover {{
            background: #f8f9fa;
        }}
        
        .analysis-content h2,
        .summary-content h2 {{
            color: var(--dark);
            font-size: 20px;
            margin: 30px 0 15px;
            padding-bottom: 10px;
            border-bottom: 2px solid #eee;
        }}
        
        .analysis-content h3,
        .summary-content h3 {{
            color: var(--dark);
            font-size: 18px;
            margin: 25px 0 12px;
        }}
        
        .analysis-content p,
        .summary-content p {{
            margin: 10px 0;
            line-height: 1.8;
        }}
        
        .analysis-content ul,
        .analysis-content ol,
        .summary-content ul,
        .summary-content ol {{
            margin: 10px 0 10px 20px;
        }}
        
        .analysis-content li,
        .summary-content li {{
            margin: 5px 0;
            line-height: 1.6;
        }}
        
        .analysis-content strong,
        .summary-content strong {{
            color: var(--primary);
            font-weight: 600;
        }}
        
        .analysis-content code,
        .summary-content code {{
            background: #f1f1f1;
            padding: 2px 6px;
            border-radius: 3px;
            font-family: 'Courier New', monospace;
            font-size: 0.9em;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>CI/CD 架构对比报告</h1>
            <div class="subtitle">{result.project_a} vs {result.project_b}</div>
        </div>
        
        <div class="card">
            <div class="card-header">
                <h2>项目信息</h2>
            </div>
            <table>
                <thead>
                    <tr>
                        <th>标识</th>
                        <th>项目名称</th>
                        <th>版本</th>
                        <th>分析时间</th>
                    </tr>
                </thead>
                <tbody>
                    {project_info_rows}
                </tbody>
            </table>
        </div>
        
        <h2 style="margin: 30px 0 20px;">维度对比</h2>
        {dimension_cards}
        
        {semantic_diff_section}
        
        {summary_section}
        
        {recommendations_section}
    </div>
</body>
</html>"""
