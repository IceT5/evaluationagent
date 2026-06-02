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

        # Domain division table (with phase column + cross-domain items + empty phases)
        domain_section = self._build_domain_section(organized, next_num, ai_data)
        if domain_section:
            sections.append(domain_section)
            next_num += 1

        # Call relationship visualization (Mermaid graph)
        call_graph_section = self._build_call_graph_section(organized, ai_data, next_num)
        if call_graph_section:
            sections.append(call_graph_section)
            next_num += 1

        # Detailed analysis by phase → domain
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
            next_num += 1

        # Cross-domain patterns & isolated items analysis
        cross_analysis = self._build_cross_domain_analysis(
            organized, state.get("ai_structural_features") or {}, next_num
        )
        if cross_analysis:
            sections.append(cross_analysis)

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
        """构建域划分章节（含阶段列、跨阶段/域 Item 清单、空阶段）"""
        phases = organized.get("phases", [])
        if not phases:
            # Fallback: try legacy domains structure for backward compatibility
            domains = organized.get("domains", [])
            if not domains:
                return ""
            return self._build_domain_section_legacy(organized, section_num, ai_data)

        # 构建 name → type 查找表
        type_map = self._build_type_map(ai_data)

        lines = [f"## {section_num}. 功能域划分\n"]
        lines.append("| 阶段 | 域名 | Item 数量 | 说明 |")
        lines.append("|------|------|----------|------|")

        for phase in phases:
            phase_name = phase["name"]

            if phase["has_domains"]:
                first = True
                for domain in phase["domains"]:
                    domain_name = domain["name"]
                    count = domain["item_count"]
                    items_desc = self._build_items_desc(domain["items"], type_map)
                    stage_cell = phase_name if first else ""
                    lines.append(f"| {stage_cell} | {domain_name} | {count} | {items_desc} |")
                    first = False
            else:
                count = phase["item_count"]
                items_desc = self._build_items_desc(phase.get("items", []), type_map)
                lines.append(f"| {phase_name} | （未划分子域） | {count} | {items_desc} |")

        lines.append("")

        # Cross-domain items
        cross_items = organized.get("cross_domain_items", [])
        if cross_items:
            lines.append(f"### {section_num}.1 跨阶段/域 Item 清单\n")
            lines.append("| Item | 主归属 | 跨阶段/域关联 | 判定理由 |")
            lines.append("|------|--------|---------|---------|")
            for ci in cross_items:
                lines.append(f"| {ci.get('name', '')} | {ci.get('primary', '')} | {ci.get('secondary', '')} | {ci.get('reason', '')} |")
            lines.append("")

        # Empty phases
        empty = organized.get("empty_phases", [])
        if empty:
            lines.append(f"### {section_num}.2 未覆盖阶段\n")
            for ep in empty:
                lines.append(f"- {ep['name']}：{ep['reason']}")
            lines.append("")

        # Cross-domain links
        links = organized.get("cross_domain_links", [])
        if links:
            lines.append(f"### {section_num}.3 域间调用关系\n")
            for link in links:
                lines.append(f"- {link.get('source', '')} → {link.get('target', '')}: {link.get('reason', '')}")
            lines.append("")

        return "\n".join(lines)

    def _build_detail_sections(self, organized: Dict, start_num: int = 7, ai_data: Dict = None):
        """构建各阶段/域详细分析（按 phase → domain → item 层级）

        标题层级：## 阶段 → **域**(粗体分隔) → ### item → #### 子节(职责/边界/...)
        """
        type_map = self._build_type_map(ai_data)
        phases = organized.get("phases", [])

        # Fallback: legacy domains structure
        if not phases:
            domains = organized.get("domains", [])
            if not domains:
                return [], start_num
            return self._build_detail_sections_legacy(organized, start_num, ai_data)

        sections = []
        section_num = start_num

        for phase in phases:
            phase_name = phase["name"]
            lines = [f"## {section_num}. {phase_name}\n"]

            if phase["has_domains"]:
                # Domain as bold separator, item at ###, sub-sections at ####
                domain_num = 1
                for domain in phase["domains"]:
                    lines.append(f"**{section_num}.{domain_num} {domain['name']}**\n---\n")
                    item_num = 1
                    for item in domain["items"]:
                        label = self._get_type_label(item["name"], type_map)
                        lines.append(f"### {section_num}.{domain_num}.{item_num} {item['name']}{label}\n")
                        lines.extend(self._render_item_body(item))
                        item_num += 1
                    domain_num += 1
            else:
                # No sub-domains: item directly at ### level
                item_num = 1
                for item in phase.get("items", []):
                    label = self._get_type_label(item["name"], type_map)
                    lines.append(f"### {section_num}.{item_num} {item['name']}{label}\n")
                    lines.extend(self._render_item_body(item))
                    item_num += 1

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

    def _build_call_graph_section(self, organized: Dict, ai_data: Dict, section_num: int) -> str:
        """构建 Mermaid 调用关系图章节"""
        relationships = ai_data.get("relationships", {})
        all_pairs = relationships.get("all_pairs", [])
        if not all_pairs:
            return ""

        phases = organized.get("phases", [])
        if not phases:
            return ""

        # Normalize name for cross-platform dedup (hyphen ↔ underscore)
        def _normalize(name: str) -> str:
            return name.lower().replace("-", "").replace("_", "").replace(".", "")

        # Build name → (phase, domain) mapping, deduplicate cross-platform variants
        item_phase_map: Dict[str, str] = {}
        item_domain_map: Dict[str, str] = {}
        seen_normalized: Dict[str, str] = {}  # normalized → first seen name

        for phase in phases:
            phase_name = phase["name"]
            if phase["has_domains"]:
                for domain in phase["domains"]:
                    domain_name = domain["name"]
                    for item in domain["items"]:
                        name = item["name"]
                        norm = _normalize(name)
                        if norm in seen_normalized:
                            # Skip cross-platform duplicate
                            continue
                        seen_normalized[norm] = name
                        item_phase_map[name] = phase_name
                        item_domain_map[name] = domain_name
            else:
                for item in phase.get("items", []):
                    name = item["name"]
                    norm = _normalize(name)
                    if norm in seen_normalized:
                        continue
                    seen_normalized[norm] = name
                    item_phase_map[name] = phase_name
                    item_domain_map[name] = ""

        # Build unique name → safe_id mapping
        name_to_id: Dict[str, str] = {}
        for name in item_phase_map:
            safe_id = name.replace("-", "_").replace(" ", "_").replace(".", "_")
            name_to_id[name] = safe_id

        # Group items by phase, then by domain within phase
        phase_domain_items: Dict[str, Dict[str, List[str]]] = {}
        for name, phase_name in item_phase_map.items():
            domain_name = item_domain_map.get(name, "")
            if phase_name not in phase_domain_items:
                phase_domain_items[phase_name] = {}
            if domain_name not in phase_domain_items[phase_name]:
                phase_domain_items[phase_name][domain_name] = []
            phase_domain_items[phase_name][domain_name].append(name)

        lines = [f"## {section_num}. 调用关系图\n"]
        lines.append("```mermaid")
        lines.append("graph TD")

        # Build safe subgraph ID from Chinese name
        def _safe_subgraph_id(label: str, suffix: str = "") -> str:
            sid = label.replace(" ", "_").replace("/", "_").replace(".", "_")
            safe = "".join(c if c.isascii() and c.isalnum() else "_" for c in sid)
            safe = safe.strip("_") or "grp"  # "grp" avoids Mermaid reserved word "subgraph"
            return f"{safe}{suffix}"

        # Generate nested subgraphs: phase → domain
        phase_idx = 0
        for phase_name, domain_map in phase_domain_items.items():
            phase_id = _safe_subgraph_id(phase_name, f"_{phase_idx}")
            lines.append(f'    subgraph {phase_id}["{phase_name}"]')
            domain_idx = 0
            for domain_name, item_names in domain_map.items():
                if domain_name:
                    domain_id = _safe_subgraph_id(domain_name, f"_{phase_idx}_{domain_idx}")
                    lines.append(f'        subgraph {domain_id}["{domain_name}"]')
                    for item_name in item_names:
                        safe_id = name_to_id[item_name]
                        lines.append(f'            {safe_id}["{item_name}"]')
                    lines.append("        end")
                    domain_idx += 1
                else:
                    # No domain, items directly under phase
                    for item_name in item_names:
                        safe_id = name_to_id[item_name]
                        lines.append(f'        {safe_id}["{item_name}"]')
            lines.append("    end")
            phase_idx += 1

        # Generate edges (deduplicated, map cross-platform variants to canonical name)
        norm_to_canonical = {norm: name for name in item_phase_map for norm in [_normalize(name)]}
        seen_edges = set()
        for pair in all_pairs:
            src_name = pair.get("from", "")
            tgt_name = pair.get("to", "")
            if not src_name or not tgt_name:
                continue

            # Map to canonical name if cross-platform variant
            src_canonical = norm_to_canonical.get(_normalize(src_name), src_name)
            tgt_canonical = norm_to_canonical.get(_normalize(tgt_name), tgt_name)

            if src_canonical not in name_to_id or tgt_canonical not in name_to_id:
                continue
            src = name_to_id[src_canonical]
            tgt = name_to_id[tgt_canonical]
            if src == tgt:
                continue  # Skip self-loops from cross-platform variants
            edge_key = (src, tgt)
            if edge_key in seen_edges:
                continue
            seen_edges.add(edge_key)

            src_phase = item_phase_map.get(src_canonical)
            tgt_phase = item_phase_map.get(tgt_canonical)
            if src_phase and tgt_phase and src_phase != tgt_phase:
                lines.append(f"    {src} -.->|跨阶段| {tgt}")
            else:
                lines.append(f"    {src} --> {tgt}")

        lines.append("```")
        return "\n".join(lines)

    def _build_cross_domain_analysis(self, organized: Dict, structural: Dict, section_num: int) -> str:
        """构建跨阶段/域模式与孤立 Item 分析章节"""
        cross_items = organized.get("cross_domain_items", [])
        isolated = structural.get("isolated_items", [])

        if not cross_items and not isolated:
            return ""

        prefix = f"{section_num}. " if section_num else ""
        lines = [f"## {prefix}跨阶段/域模式与孤立 Item 分析\n"]

        # Cross-phase/domain items
        if cross_items:
            lines.append(f"### {section_num}.1 跨阶段/域 Item\n")
            lines.append("| Item | 主归属 | 跨阶段/域关联 |")
            lines.append("|------|--------|---------|")
            for ci in cross_items:
                lines.append(f"| {ci.get('name', '')} | {ci.get('primary', '')} | {ci.get('secondary', '')} |")
            lines.append("")

        # Isolated items
        if isolated:
            lines.append(f"### {section_num}.2 孤立 Item 分析\n")
            lines.append("| Item | 是否预期 | 说明 |")
            lines.append("|------|---------|------|")
            for name in isolated:
                expected = self._judge_isolated_expected(name)
                status = "✅ 预期" if expected else "⚠️ 需核实"
                desc = "独立入口或工具类" if expected else "建议核实是否有调用方遗漏"
                lines.append(f"| {name} | {status} | {desc} |")
            lines.append("")

        return "\n".join(lines)

    # ─── Helper Methods ──────────────────────────────────

    @staticmethod
    def _build_type_map(ai_data: Dict = None) -> Dict[str, str]:
        """构建 name → type 查找表"""
        type_map = {}
        for it in (ai_data or {}).get("items", []):
            name = it.get("name", "")
            t = it.get("type", "")
            if name and t:
                type_map[name] = t
        return type_map

    @staticmethod
    def _get_type_label(name: str, type_map: Dict[str, str]) -> str:
        """根据 type 返回标签，如 [Agent]、[Skill] 等"""
        item_type = type_map.get(name, "")
        if "agent" in item_type:
            return " [Agent]"
        elif "skill" in item_type:
            return " [Skill]"
        elif any(kw in item_type for kw in ("tool", "command", "plugin", "template")):
            return " [Tool]"
        elif "rule" in item_type:
            return " [Rule]"
        elif item_type == "spec_doc":
            return " [规范文档]"
        return ""

    def _build_items_desc(self, items: List[Dict], type_map: Dict[str, str], limit: int = 5) -> str:
        """构建 item 描述列表（用于域划分表格的说明列）"""
        parts = []
        for i in items[:limit]:
            label = self._get_type_label(i.get("name", ""), type_map).strip()
            parts.append(f"{i.get('name', '')} {label}")
        desc = ", ".join(parts)
        if len(items) > limit:
            desc += f" ...等{len(items)}个"
        return desc

    @staticmethod
    def _render_item_body(item: Dict) -> List[str]:
        """渲染单个 item 的详情（职责/边界/详细分析/调用关系/问题点/证据）"""
        lines = []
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

        return lines

    @staticmethod
    def _judge_isolated_expected(name: str) -> bool:
        """判断孤立 item 是否为预期设计（规则化判断）"""
        name_lower = name.lower()
        # Common entry points and utility patterns
        expected_patterns = [
            "exec-", "run-", "cli-", "main-", "entry-",
            "util-", "helper-", "common-", "shared-",
        ]
        return any(name_lower.startswith(p) for p in expected_patterns)

    # ─── Legacy Fallback Methods ──────────────────────────

    def _build_domain_section_legacy(self, organized: Dict, section_num: int, ai_data: Dict = None) -> str:
        """Legacy: 旧 domains 结构的域划分表格（向后兼容）"""
        domains = organized.get("domains", [])
        if not domains:
            return ""
        type_map = self._build_type_map(ai_data)

        lines = [f"## {section_num}. 功能域划分\n"]
        lines.append("| 域名 | Item 数量 | 说明 |")
        lines.append("|------|----------|------|")

        for domain in domains:
            name = domain.get("name", "")
            if '规范文档' in name:
                continue
            count = domain.get("item_count", 0)
            items_desc = self._build_items_desc(domain.get("items", []), type_map)
            lines.append(f"| {name} | {count} | {items_desc} |")
        lines.append("")

        links = organized.get("cross_domain_links", [])
        if links:
            lines.append(f"### {section_num}.1 跨域关系\n")
            for link in links:
                lines.append(f"- {link.get('source', '')} → {link.get('target', '')}: {link.get('reason', '')}")
            lines.append("")
        return "\n".join(lines)

    def _build_detail_sections_legacy(self, organized: Dict, start_num: int, ai_data: Dict = None):
        """Legacy: 旧 domains 结构的详情渲染（向后兼容）"""
        type_map = self._build_type_map(ai_data)
        sections = []
        section_num = start_num
        for domain in organized.get("domains", []):
            if '规范文档' in domain.get('name', ''):
                continue
            lines = [f"## {section_num}. {domain.get('name', '未命名域')}\n"]
            item_num = 1
            for item in domain.get("items", []):
                label = self._get_type_label(item['name'], type_map)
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
        spec_items = [i for i in ai_data.get("items", []) if i.get("type") == "spec_doc"]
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
    def _demote_headings(text: str, depth: int = 2) -> str:
        """将 Markdown 标题降级 depth 级（如 depth=2: ## → ####, ### → #####）

        depth=2 适用于 spec 章节内容（spec 嵌入 ## 章节内，内部标题从 #### 开始）
        """
        import re
        result = []
        for line in text.split("\n"):
            m = re.match(r'^(#{2,5})\s+', line)
            if m:
                hashes = m.group(1)
                new_hashes = '#' * min(len(hashes) + depth, 6)
                result.append(new_hashes + line[len(hashes):])
            else:
                result.append(line)
        return "\n".join(result)
