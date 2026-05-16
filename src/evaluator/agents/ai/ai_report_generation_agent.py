"""AI 报告生成 Agent - 生成 AI_ENGINEERING.md

消费摘要卡片 + 详细分析 + Final Summary 评分，生成完整 Markdown 报告。
"""
from pathlib import Path
from typing import Any, Dict

from evaluator.agents.base_agent import BaseAgent, AgentMeta


class AIReportGenerationAgent(BaseAgent):
    """AI 报告生成 Agent

    职责：生成 AI_ENGINEERING.md 报告
    输入：ai_organized_domain_details, ai_analysis_summary, ai_rounds_data
    输出：ai_report_md, ai_report_html
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIReportGenerationAgent",
            description="生成 AI 工程化分析 Markdown 报告",
            category="analysis",
            inputs=["ai_organized_domain_details", "ai_analysis_summary", "ai_rounds_data"],
            outputs=["ai_report_md"],
            dependencies=["AISummaryGenerationAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        organized = state.get("ai_organized_domain_details") or {}
        summary = state.get("ai_analysis_summary") or {}
        rounds_data = state.get("ai_rounds_data") or {}
        storage_dir = state.get("storage_dir")

        # Build report sections
        sections = []

        # 1. Overview (from Round 0)
        overview = self._extract_overview(rounds_data)
        if overview:
            sections.append(overview)

        # 2. Domain division (from organized data)
        domain_section = self._build_domain_section(organized)
        if domain_section:
            sections.append(domain_section)

        # 3. Detailed analysis by domain
        detail_sections = self._build_detail_sections(organized)
        sections.extend(detail_sections)

        # 4. Scores and recommendations (from summary)
        summary_section = self._build_summary_section(summary)
        if summary_section:
            sections.append(summary_section)

        # 5. Notable observations
        observations = self._build_observations(summary, state.get("ai_structural_features"))
        if observations:
            sections.append(observations)

        report_md = "\n\n".join(sections)

        # Save report
        if storage_dir:
            output_dir = Path(storage_dir) / "ai"
            output_dir.mkdir(parents=True, exist_ok=True)
            report_path = output_dir / "AI_ENGINEERING.md"
            report_path.write_text(report_md, encoding="utf-8")
            print(f"  [AIReport] 报告已保存: {report_path}")

        return {
            **state,
            "ai_report_md": report_md,
        }

    def _extract_overview(self, rounds_data: Dict) -> str:
        """从 Round 0 提取概述"""
        for round_item in rounds_data.get("rounds", []):
            if round_item.get("round_id") == "round_0":
                response = round_item.get("response", "")
                if response:
                    # Clean: remove the prompt instruction prefix
                    if "## " in response:
                        idx = response.index("## ")
                        return response[idx:].strip()
                    return response.strip()
        return ""

    def _build_domain_section(self, organized: Dict) -> str:
        """构建域划分章节"""
        domains = organized.get("domains", [])
        if not domains:
            return ""

        lines = ["## 功能域划分\n"]
        lines.append("| 域名 | Item 数量 | 说明 |")
        lines.append("|------|----------|------|")

        for domain in domains:
            name = domain.get("name", "")
            count = domain.get("item_count", 0)
            items_desc = ", ".join(i["name"] for i in domain.get("items", [])[:5])
            if count > 5:
                items_desc += f" ...等{count}个"
            lines.append(f"| {name} | {count} | {items_desc} |")

        lines.append("")

        # Cross-domain links
        links = organized.get("cross_domain_links", [])
        if links:
            lines.append("### 跨域关系\n")
            for link in links:
                lines.append(f"- {link.get('source', '')} → {link.get('target', '')}: {link.get('reason', '')}")
            lines.append("")

        return "\n".join(lines)

    def _build_detail_sections(self, organized: Dict) -> list:
        """构建各域详细分析（完全从 summary_cards 结构化字段渲染）"""
        sections = []
        for domain in organized.get("domains", []):
            lines = [f"## {domain.get('name', '未命名域')}\n"]
            for item in domain.get("items", []):
                lines.append(f"### {item['name']}\n")

                if item.get("responsibility"):
                    lines.append("#### 职责\n")
                    lines.append(item["responsibility"])
                    lines.append("")

                if item.get("boundary"):
                    lines.append("#### 边界\n")
                    lines.append(item["boundary"])
                    lines.append("")

                if item.get("detail_markdown"):
                    lines.append("#### 详细分析\n")
                    lines.append(item["detail_markdown"])
                    lines.append("")

                if item.get("call_relations"):
                    lines.append("#### 调用关系\n")
                    lines.append(item["call_relations"])
                    lines.append("")

                issues = item.get("issues", [])
                if issues:
                    lines.append("#### 问题点\n")
                    for issue in issues:
                        sev = issue.get("severity", "")
                        desc = issue.get("description", "")
                        lines.append(f"- **[{sev.title()}]** {desc}")
                    lines.append("")
                elif item.get("responsibility"):
                    lines.append("#### 问题点\n无明显问题\n")

                evidence = item.get("evidence", [])
                if evidence:
                    lines.append("#### 证据\n")
                    for ev in evidence:
                        lines.append(f"- {ev}")
                    lines.append("")

            sections.append("\n".join(lines))
        return sections

    def _build_summary_section(self, summary: Dict) -> str:
        """构建评分与建议章节"""
        if not summary:
            return ""

        lines = ["## 评分与建议\n"]

        # Scores
        scores = summary.get("scores", {})
        if scores:
            lines.append("### 评分\n")
            lines.append("| 维度 | 评分 | 说明 |")
            lines.append("|------|------|------|")
            dim_names = {
                "architecture_design": "架构设计",
                "modularity": "模块化",
                "documentation": "文档覆盖度",
                "reusability": "复用性",
                "maintainability": "可维护性",
            }
            for key, value in scores.items():
                if isinstance(value, dict):
                    score = value.get("score", "-")
                    rationale = value.get("rationale", "")
                    lines.append(f"| {dim_names.get(key, key)} | {score}/10 | {rationale} |")
            lines.append("")

        # Strengths
        strengths = summary.get("strengths", [])
        if strengths:
            lines.append("### 优势\n")
            for s in strengths:
                if isinstance(s, dict):
                    lines.append(f"- **{s.get('title', '')}**: {s.get('description', '')}")
                else:
                    lines.append(f"- {s}")
            lines.append("")

        # Weaknesses
        weaknesses = summary.get("weaknesses", [])
        if weaknesses:
            lines.append("### 不足\n")
            for w in weaknesses:
                if isinstance(w, dict):
                    lines.append(f"- **{w.get('title', '')}**: {w.get('description', '')} (影响: {w.get('impact', '')})")
                else:
                    lines.append(f"- {w}")
            lines.append("")

        # Recommendations
        recommendations = summary.get("recommendations", [])
        if recommendations:
            lines.append("### 建议\n")
            lines.append("| 优先级 | 建议 | 预期收益 |")
            lines.append("|--------|------|----------|")
            priority_map = {"high": "高", "medium": "中", "low": "低"}
            for r in recommendations:
                if isinstance(r, dict):
                    p = priority_map.get(r.get("priority", ""), r.get("priority", ""))
                    lines.append(f"| {p} | {r.get('content', '')} | {r.get('expected_benefit', '')} |")
            lines.append("")

        # Spec analysis
        spec = summary.get("spec_analysis", {})
        if spec:
            lines.append("### 规范文档分析\n")
            if spec.get("consistency"):
                lines.append(f"**一致性**: {spec['consistency']}\n")
            for gap in spec.get("gaps", []):
                lines.append(f"- 缺失: {gap}")
            for dev in spec.get("deviations", []):
                lines.append(f"- 偏差: {dev}")
            lines.append("")

        return "\n".join(lines)

    def _build_observations(self, summary: Dict, structural: Dict) -> str:
        """构建 notable observations"""
        if not summary and not structural:
            return ""

        lines = ["## 补充观察\n"]

        # From summary
        observations = summary.get("notable_observations", [])
        for obs in observations:
            if isinstance(obs, dict):
                obs_type = obs.get("type", "")
                items = obs.get("items", [])
                note = obs.get("note", "")
                if items:
                    lines.append(f"- **{obs_type}**: {', '.join(items)}")
                    if note:
                        lines.append(f"  - {note}")

        # From structural features
        if structural:
            isolated = structural.get("isolated_items", [])
            if isolated:
                lines.append(f"\n- **孤立 items**: {', '.join(isolated)}")
                lines.append("  - 以下 item 未被其他 item 引用，建议核实是否为预期设计")
            cycles = structural.get("cycles", [])
            if cycles:
                lines.append(f"\n- **循环依赖**: {len(cycles)} 个循环")
                for cycle in cycles[:3]:
                    lines.append(f"  - {' → '.join(cycle)}")

        return "\n".join(lines) if len(lines) > 2 else ""
