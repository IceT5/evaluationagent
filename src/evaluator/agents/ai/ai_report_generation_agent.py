"""AI 报告生成 Agent - 生成 AI_ENGINEERING.md

消费摘要卡片 + 详细分析 + Final Summary 评分，生成完整 Markdown 报告。
"""
import json
from pathlib import Path
from typing import Any, Dict, List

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
        assembled = state.get("ai_assembled_data") or {}
        ai_data = state.get("ai_data") or {}
        storage_dir = state.get("storage_dir")

        # Build report sections
        sections = []

        # 1. Overview (from Round 0)
        overview = self._extract_overview(rounds_data)
        if overview:
            sections.append(overview)

        # 计算 Round 0 已用的顶级编号数，后续章节从此续编
        next_num = self._count_top_level_sections(overview) + 1

        # 在 overview 之后追加调用关系类型分布 + 循环依赖（程序化补充）
        rel_supplement = self._build_relationship_supplement(
            state.get("ai_structural_features"), state.get("ai_data") or {}
        )
        if rel_supplement:
            sections.append(rel_supplement)

        # Domain division (from organized data)
        domain_section = self._build_domain_section(organized, next_num, ai_data)
        if domain_section:
            sections.append(domain_section)
            next_num += 1

        # Detailed analysis by domain
        detail_sections, next_num = self._build_detail_sections(organized, next_num, ai_data)
        sections.extend(detail_sections)

        # Spec doc analysis (独立章节，直接从 detailed_analyses 读取)
        spec_section = self._build_spec_section(assembled, ai_data, next_num)
        if spec_section:
            sections.append(spec_section)
            next_num += 1

        # Scores and recommendations (from summary)
        summary_section = self._build_summary_section(summary, next_num)
        if summary_section:
            sections.append(summary_section)

        report_md = "\n\n".join(sections)

        # Save report and JSON artifacts
        if storage_dir:
            output_dir = Path(storage_dir) / "ai"
            output_dir.mkdir(parents=True, exist_ok=True)

            # AI_ENGINEERING.md
            report_path = output_dir / "AI_ENGINEERING.md"
            report_path.write_text(report_md, encoding="utf-8")
            print(f"  [AIReport] 报告已保存: {report_path}")

            # domain_mapping.json
            domain_mapping = state.get("ai_domain_mapping_data") or {}
            if domain_mapping:
                (output_dir / "domain_mapping.json").write_text(
                    json.dumps(domain_mapping, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

            # analysis_summary.json（Final Summary + item cards 摘要）
            cards = state.get("ai_item_summary_cards") or []
            if summary:
                summary_json = {
                    **{k: v for k, v in summary.items() if not k.startswith("_")},
                    "item_cards": [
                        {
                            "name": c["name"],
                            "responsibility": c.get("responsibility", ""),
                            "boundary": c.get("boundary", ""),
                            "issues": c.get("issues", []),
                        }
                        for c in cards
                    ],
                    "structural_features": state.get("ai_structural_features") or {},
                }
                (output_dir / "analysis_summary.json").write_text(
                    json.dumps(summary_json, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                print(f"  [AIReport] analysis_summary.json 已保存")

        return {
            **state,
            "ai_report_md": report_md,
        }

    def _extract_overview(self, rounds_data: Dict) -> str:
        """从 Round 0 提取概述，规范化为单个 ## 1. 下的 ### 1.x 结构

        兼容两种 LLM 输出格式：
        - 单 ## 格式（v58）：## 项目概述 + ### 1.x 子标题
        - 多 ## 格式（v59）：## 1. 小节A + ## 2. 小节B + ...
        """
        import re
        for round_item in rounds_data.get("rounds", []):
            if round_item.get("round_id") == "round_0":
                response = round_item.get("response", "")
                if response:
                    if "## " in response:
                        idx = response.index("## ")
                        text = response[idx:].strip()
                    else:
                        text = response.strip()

                    h2_count = len(re.findall(r'^## ', text, re.MULTILINE))

                    if h2_count <= 1:
                        # 单个 ## 标题（v58 格式）：去掉已有数字前缀再加 "1."
                        text = re.sub(r'^## \d+\.\s*(.+)$', r'## 1. \1', text, count=1, flags=re.MULTILINE)
                        text = re.sub(r'^## (?!\d)(.+)$', r'## 1. \1', text, count=1, flags=re.MULTILINE)
                        # 规范化 ### 子标题编号为 ### 1.N
                        def renum_sub(m):
                            n = m.group(1)
                            title = m.group(2)
                            return f'### 1.{n} {title}'
                        text = re.sub(r'^### (\d+)\.?\s+(.+)$', renum_sub, text, flags=re.MULTILINE)
                    else:
                        # 多个 ## 标题（v59 格式）：降级为 ### 并包裹在 ## 1. 下，重新编号
                        sub_num = [0]
                        def demote_h2(m):
                            sub_num[0] += 1
                            raw = re.sub(r'^\d+\.\s*', '', m.group(1)).strip()
                            return f'### 1.{sub_num[0]} {raw}'
                        text = re.sub(r'^## (.+)$', demote_h2, text, flags=re.MULTILINE)
                        text = '## 1. 项目 AI 工程化概述\n\n' + text

                    return text
        return ""

    def _count_top_level_sections(self, text: str) -> int:
        """统计文本中 ## 顶级标题的数量（用于续编编号）"""
        if not text:
            return 0
        import re
        return len(re.findall(r'^## ', text, re.MULTILINE))

    def _build_domain_section(self, organized: Dict, section_num: int = 6, ai_data: Dict = None) -> str:
        """构建域划分章节"""
        domains = organized.get("domains", [])
        if not domains:
            return ""

        # 构建 name → type 查找表
        type_map = {}
        for it in (ai_data or {}).get("items", []):
            name = it.get("name", "")
            t = it.get("type", "")
            if name and t:
                type_map[name] = t

        lines = [f"## {section_num}. 功能域划分\n"]
        lines.append("| 域名 | Item 数量 | 说明 |")
        lines.append("|------|----------|------|")

        for domain in domains:
            name = domain.get("name", "")
            # 跳过"规范文档"域，由 _build_spec_section 独立处理
            if '规范文档' in name:
                continue
            count = domain.get("item_count", 0)
            items_desc_parts = []
            for i in domain.get("items", [])[:5]:
                item_type = type_map.get(i["name"], '')
                if 'agent' in item_type:
                    items_desc_parts.append(f"{i['name']} [Agent]")
                elif 'skill' in item_type:
                    items_desc_parts.append(f"{i['name']} [Skill]")
                elif 'tool' in item_type or 'command' in item_type or 'plugin' in item_type:
                    items_desc_parts.append(f"{i['name']} [Tool]")
                else:
                    items_desc_parts.append(i["name"])
            items_desc = ", ".join(items_desc_parts)
            if count > 5:
                items_desc += f" ...等{count}个"
            lines.append(f"| {name} | {count} | {items_desc} |")

        lines.append("")

        # Cross-domain links
        links = organized.get("cross_domain_links", [])
        if links:
            lines.append(f"### {section_num}.1 跨域关系\n")
            for link in links:
                lines.append(f"- {link.get('source', '')} → {link.get('target', '')}: {link.get('reason', '')}")
            lines.append("")

        return "\n".join(lines)

    def _build_detail_sections(self, organized: Dict, start_num: int = 7, ai_data: Dict = None):
        """构建各域详细分析（完全从 summary_cards 结构化字段渲染）"""
        # 构建 name → type 查找表
        type_map = {}
        for it in (ai_data or {}).get("items", []):
            name = it.get("name", "")
            t = it.get("type", "")
            if name and t:
                type_map[name] = t

        sections = []
        section_num = start_num
        for domain in organized.get("domains", []):
            # 跳过"规范文档"域，由 _build_spec_section 独立处理
            if '规范文档' in domain.get('name', ''):
                continue
            lines = [f"## {section_num}. {domain.get('name', '未命名域')}\n"]
            item_num = 1
            for item in domain.get("items", []):
                item_type = type_map.get(item['name'], '')
                if 'agent' in item_type:
                    label = " [Agent]"
                elif 'skill' in item_type:
                    label = " [Skill]"
                elif 'tool' in item_type or 'command' in item_type or 'plugin' in item_type:
                    label = " [Tool]"
                elif item_type in ('spec_doc', 'copilot_instructions'):
                    label = " [规范文档]"
                else:
                    label = ""
                lines.append(f"### {section_num}.{item_num} {item['name']}{label}\n")
                item_num += 1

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

                # 若 item 无任何实质内容，降级展示 description 作为兜底
                has_content = any([
                    item.get("responsibility"), item.get("boundary"),
                    item.get("detail_markdown"), item.get("call_relations"),
                    issues, evidence,
                ])
                if not has_content and item.get("description"):
                    lines.append(f"> *（批次分析内容暂缺，item 说明：{item['description']}）*\n")
                elif not has_content:
                    lines.append("> *（批次分析内容暂缺）*\n")

            sections.append("\n".join(lines))
            section_num += 1
        return sections, section_num

    def _build_summary_section(self, summary: Dict, section_num: int = 0) -> str:
        """构建评分与建议章节"""
        if not summary:
            return ""

        prefix = f"{section_num}. " if section_num else ""
        lines = [f"## {prefix}评分与建议\n"]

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

    def _build_structural_section(self, structural: Dict, ai_data: Dict, section_num: int = 0) -> str:
        """构建结构特征分析章节（统计表 + 孤立 items + 循环依赖）"""
        if not structural:
            return ""

        prefix = f"{section_num}. " if section_num else ""
        lines = [f"## {prefix}结构特征分析\n"]

        # 统计表
        total_items = structural.get("total_items", 0)
        total_rels = structural.get("total_relationships", 0)
        isolated = structural.get("isolated_items", [])
        cycles = structural.get("cycles", [])

        # 按类型统计 items
        items = ai_data.get("items", [])
        type_counts: Dict[str, int] = {}
        for item in items:
            t = item.get("type", "unknown")
            type_counts[t] = type_counts.get(t, 0) + 1

        # 按类型统计关系
        relationships = ai_data.get("relationships", {})
        rel_type_counts = {
            "skill → agent": sum(len(v) for v in relationships.get("skill_calls_agent", {}).values()),
            "agent → skill": sum(len(v) for v in relationships.get("agent_calls_skill", {}).values()),
            "skill → skill": sum(len(v) for v in relationships.get("skill_calls_skill", {}).values()),
            "agent → agent": sum(len(v) for v in relationships.get("agent_calls_agent", {}).values()),
        }

        lines.append("### 统计概览\n")
        lines.append("| 指标 | 数量 |")
        lines.append("|------|------|")
        lines.append(f"| 总 items | {total_items} |")
        for t, cnt in sorted(type_counts.items()):
            lines.append(f"| &nbsp;&nbsp;{t} | {cnt} |")
        lines.append(f"| 总调用关系 | {total_rels} |")
        for rel_t, cnt in rel_type_counts.items():
            if cnt > 0:
                lines.append(f"| &nbsp;&nbsp;{rel_t} | {cnt} |")
        lines.append(f"| 孤立 items | {len(isolated)} |")
        lines.append(f"| 循环依赖 | {len(cycles)} |")
        lines.append("")

        # 孤立 items 表格
        if isolated:
            lines.append("### 孤立 Items\n")
            lines.append("以下 item 未参与任何调用关系，建议核实是否为预期设计（CLI 入口、工具类等）。\n")
            lines.append("| Item | 类型 |")
            lines.append("|------|------|")
            item_type_map = {i["name"]: i.get("type", "") for i in items}
            for name in isolated:
                lines.append(f"| {name} | {item_type_map.get(name, '')} |")
            lines.append("")

        # 循环依赖
        if cycles:
            lines.append("### 循环依赖\n")
            lines.append(f"检测到 {len(cycles)} 个循环依赖（注意：部分可能是合法的双向协作关系，需人工核实）：\n")
            for cycle in cycles:
                lines.append(f"- {' → '.join(cycle)}")
            lines.append("")
        else:
            lines.append("### 循环依赖\n")
            lines.append("未检测到循环依赖。\n")

        return "\n".join(lines)

    def _build_relationship_supplement(self, structural: Dict, ai_data: Dict) -> str:
        """构建调用关系类型分布 + 循环依赖（作为 Round 0 的程序化补充）"""
        if not structural:
            return ""

        relationships = ai_data.get("relationships", {})
        rel_type_counts = {
            "skill → agent": sum(len(v) for v in relationships.get("skill_calls_agent", {}).values()),
            "agent → skill": sum(len(v) for v in relationships.get("agent_calls_skill", {}).values()),
            "skill → skill": sum(len(v) for v in relationships.get("skill_calls_skill", {}).values()),
            "agent → agent": sum(len(v) for v in relationships.get("agent_calls_agent", {}).values()),
        }
        cycles = structural.get("cycles", [])

        # Round 0 有 5 个子章节（1.1~1.5），这两个追加为 1.6、1.7
        lines = ["### 1.6 调用关系类型分布\n"]
        lines.append("| 类型 | 数量 |")
        lines.append("|------|------|")
        for rel_type, count in rel_type_counts.items():
            if count > 0:
                lines.append(f"| {rel_type} | {count} |")
        lines.append("")

        lines.append("### 1.7 循环依赖\n")
        if cycles:
            lines.append(f"检测到 **{len(cycles)}** 个循环依赖：\n")
            for cycle in cycles:
                lines.append(f"- {' → '.join(cycle)}")
        else:
            lines.append("未检测到循环依赖。")
        lines.append("")

        return "\n".join(lines)

    def _build_spec_section(self, assembled: Dict, ai_data: Dict, section_num: int = 0) -> str:
        """构建规范文档概要分析章节（直接从 detailed_analyses 读取，不经过 summary 截断）"""
        spec_items = [i for i in ai_data.get("items", []) if i.get("type") in ("spec_doc", "copilot_instructions")]
        if not spec_items:
            return ""

        detailed = assembled.get("detailed_analyses", {})
        prefix = f"{section_num}. " if section_num else ""
        lines = [f"## {prefix}规范文档概要分析\n"]

        for spec in spec_items:
            name = spec["name"]
            path = spec.get("path", "")
            detail = detailed.get(name, "")
            if not detail:
                continue

            # 标注层级（根目录 vs 子目录）
            depth = path.count("/")
            level_label = "项目级规范" if depth == 0 else f"子系统规范（{'/'.join(path.split('/')[:-1])}）"
            lines.append(f"> {level_label}\n")
            # 降级 detail 内容的标题层级，避免与外层 ## 冲突
            lines.append(self._demote_headings(detail.strip()))
            lines.append("")

        return "\n".join(lines) if len(lines) > 2 else ""

    @staticmethod
    def _demote_headings(text: str) -> str:
        """将 ## 降为 ###，### 降为 ####，避免与外层章节标题冲突"""
        result = []
        for line in text.split("\n"):
            if line.startswith("## "):
                result.append("### " + line[3:])
            elif line.startswith("### "):
                result.append("#### " + line[4:])
            else:
                result.append(line)
        return "\n".join(result)
