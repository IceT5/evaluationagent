"""AI Summary 生成 Agent - Final Summary Round（Tool Use 模式）

使用 Tool Use 替代大 prompt，LLM 通过工具按需查询 item 详情，避免超时。
"""
import json
import re
from typing import Any, Dict, List, Optional

from evaluator.agents.base_agent import BaseAgent, AgentMeta


SUMMARY_SYSTEM_PROMPT = """你是一个 AI 工程化架构评估专家。你的任务是对项目的 AI 工程化质量进行全面评分和分析。

评分和分析要求：
- 评分 rationale 必须引用工具查询到的具体事实，不得凭空编造；**每条 rationale 控制在 2 句话以内，约 80 字以内**
- strengths/weaknesses 中的 evidence 必须指向实际存在的 item 名称或关系
- recommendations 必须针对实际发现的问题，不要提出泛泛建议
- strengths 至少 5 条，weaknesses 至少 5 条，recommendations 至少 5 条（high/medium/low 各至少 1 条）

工作流程：
1. 先用 list_items_summary 了解全量 items 概况（职责、问题数量）
2. 用 get_round_output 读取 round_0（全局概览）和 round_1（域划分分析）
3. 用 get_structural_features 了解孤立 items 和循环依赖
4. 用 get_domain_mapping 了解功能域划分
5. 用 get_spec_analysis 了解规范文档约束
6. 用 get_item_analysis 深入了解以下类别的 items（每类至少 2 个）：
   - issues_count > 0 的 items（按问题数量降序选取）
   - 每个功能域中的核心 item（调用关系多、职责重要的）
   - get_structural_features 返回的孤立 items
   不需要查询所有 items，但每个评分维度的 rationale 必须有具体 item 名称作为 evidence
7. 综合以上信息，输出 JSON 格式的评分与建议"""


SUMMARY_PROMPT_TEMPLATE = """# AI 工程化分析 - Final Summary

## 项目概况
- 项目名称: {project_name}
- Items 总数: {total_items}（{type_stats}）
- 功能域: {domain_count} 个
- 调用关系: {total_relationships} 条
- 孤立 items: {isolated_count} 个
- 循环依赖: {cycles_count} 个

请使用可用工具深入了解项目详情，然后输出 JSON 格式的评分与建议。

## 输出格式（用 ```json 包裹）

```json
{{
  "scores": {{
    "architecture_design": {{"score": 8, "rationale": "...（引用具体 item 名称，2句话以内）"}},
    "modularity": {{"score": 7, "rationale": "...（2句话以内）"}},
    "documentation": {{"score": 6, "rationale": "...（2句话以内）"}},
    "reusability": {{"score": 7, "rationale": "...（2句话以内）"}},
    "maintainability": {{"score": 6, "rationale": "...（2句话以内）"}}
  }},
  "strengths": [
    {{"title": "...", "description": "...", "evidence": "item名称或文件路径"}}
  ],
  "weaknesses": [
    {{"title": "...", "description": "...", "impact": "...", "suggestion": "..."}}
  ],
  "recommendations": [
    {{"priority": "high|medium|low", "content": "...", "expected_benefit": "..."}}
  ],
  "notable_observations": [
    {{"type": "isolated_items", "items": ["item-name"], "note": "..."}}
  ]
}}
```

评分维度：
- architecture_design：Agent/Skill 职责划分是否清晰分层（9-10:清晰合理 7-8:少量模糊 5-6:明显重叠 3-4:混乱 1-2:无划分）
- modularity：高内聚低耦合程度（9-10:优秀 7-8:良好 5-6:明显耦合 3-4:低 1-2:无）
- documentation：规范文档覆盖度和一致性（9-10:完整一致 7-8:基本完整 5-6:不完整 3-4:严重缺失 1-2:无）
- reusability：Skill 复用程度（9-10:高复用 7-8:大部分复用 5-6:明显重复 3-4:大量重复 1-2:无复用）
- maintainability：配置可维护性（9-10:清晰易维护 7-8:少量硬编码 5-6:明显硬编码 3-4:混乱 1-2:不可维护）"""


class AISummaryGenerationAgent(BaseAgent):
    """AI Summary 生成 Agent

    职责：Final Summary Round（Tool Use 模式，LLM 按需查询中间产物）
    输入：ai_item_summary_cards, ai_domain_mapping_data, ai_structural_features,
          ai_assembled_data, ai_rounds_data, ai_data
    输出：ai_analysis_summary
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AISummaryGenerationAgent",
            description="生成 AI 分析评分与建议（Final Summary，Tool Use 模式）",
            category="analysis",
            inputs=["ai_item_summary_cards", "ai_domain_mapping_data", "ai_structural_features"],
            outputs=["ai_analysis_summary"],
            dependencies=["AIStageOrganizationAgent"],
        )

    def __init__(self, llm: Optional[Any] = None):
        super().__init__()
        self.llm = llm

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        cards = state.get("ai_item_summary_cards") or []
        domain_mapping = state.get("ai_domain_mapping_data") or {}
        structural = state.get("ai_structural_features") or {}
        assembled = state.get("ai_assembled_data") or {}
        rounds_data = state.get("ai_rounds_data") or {}
        ai_data = state.get("ai_data") or {}
        llm = self.llm

        print(f"  [AISummary] cards={len(cards)}, llm={'有' if llm else '无'}")

        if not cards:
            print(f"  [AISummary] cards 为空，返回空摘要")
            return {
                **state,
                "ai_analysis_summary": self._empty_summary(),
            }

        if not llm:
            print(f"  [AISummary] llm 为空，使用启发式摘要")
            return {
                **state,
                "ai_analysis_summary": self._heuristic_summary(cards, domain_mapping, structural),
            }

        # 构建统计概要 prompt（轻量，不塞全量数据）
        prompt = self._build_overview_prompt(cards, domain_mapping, structural, ai_data)

        try:
            from evaluator.skills.ai_analyzer.ai_summary_tools import AISummaryToolkit
            toolkit = AISummaryToolkit(
                assembled_data=assembled,
                summary_cards=cards,
                domain_mapping=domain_mapping,
                rounds_data=rounds_data,
                structural_features=structural,
                ai_data=ai_data,
            )
            tools = toolkit.get_tools()

            response, tool_call_history = llm.chat_with_tools_limited(
                initial_prompt=prompt,
                tools=tools,
                system_prompt=SUMMARY_SYSTEM_PROMPT,
                max_iterations=30,
                timeout=300,
            )

            summary = self._parse_summary(response)
            print(f"  [AISummary] 生成完成（工具调用 {len(tool_call_history)} 次）")

        except Exception as e:
            import traceback
            print(f"  [AISummary] LLM 调用失败，使用启发式摘要:")
            traceback.print_exc()
            summary = self._heuristic_summary(cards, domain_mapping, structural)

        return {
            **state,
            "ai_analysis_summary": summary,
        }

    def _build_overview_prompt(
        self,
        cards: List[Dict],
        domain_mapping: Dict,
        structural: Dict,
        ai_data: Dict,
    ) -> str:
        items = ai_data.get("items", [])
        type_counts: Dict[str, int] = {}
        for item in items:
            t = item.get("type", "unknown")
            type_counts[t] = type_counts.get(t, 0) + 1
        type_stats = ", ".join(f"{t}: {c}" for t, c in sorted(type_counts.items()))

        domain_count = len(domain_mapping.get("domains", []))
        total_relationships = structural.get("total_relationships", 0)
        isolated_count = len(structural.get("isolated_items", []))
        cycles_count = len(structural.get("cycles", []))
        project_name = ai_data.get("project_name", "未知项目")

        return SUMMARY_PROMPT_TEMPLATE.format(
            project_name=project_name,
            total_items=len(items),
            type_stats=type_stats,
            domain_count=domain_count,
            total_relationships=total_relationships,
            isolated_count=isolated_count,
            cycles_count=cycles_count,
        )

    def _parse_summary(self, response: str) -> Dict:
        match = re.search(r"```json\s*(.*?)\s*```", response, re.DOTALL)
        if match:
            text = match.group(1).strip()
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                # JSON 语法错误（常见：LLM 字符串值内未转义引号），逐字段兜底提取
                result = self._extract_fields_fallback(text)
                if result:
                    return result

        match = re.search(r"\{[\s\S]*\"scores\"[\s\S]*\}", response)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                result = self._extract_fields_fallback(match.group(0))
                if result:
                    return result

        return {"raw_response": response}

    @staticmethod
    def _extract_fields_fallback(text: str) -> Optional[Dict]:
        """JSON 整体解析失败时，逐字段提取 scores/strengths/weaknesses/recommendations/notable_observations。

        用括号匹配定位每个顶层字段的边界，再尝试解析。
        如果字段内部也有语法错误（如未转义引号），逐行修复后重试。
        """
        result = {}
        for key in ("scores", "strengths", "weaknesses", "recommendations", "notable_observations"):
            m = re.search(rf'"{key}"\s*:\s*([\{{\[])', text)
            if not m:
                continue
            open_ch = m.group(1)
            close_ch = '}' if open_ch == '{' else ']'
            start = m.end(1)
            depth = 1
            pos = start
            in_str = False
            escape = False
            while pos < len(text) and depth > 0:
                ch = text[pos]
                if escape:
                    escape = False
                elif ch == '\\':
                    escape = True
                elif ch == '"':
                    in_str = not in_str
                elif not in_str:
                    if ch == open_ch:
                        depth += 1
                    elif ch == close_ch:
                        depth -= 1
                pos += 1
            if depth != 0:
                continue
            raw = text[m.start(1):pos]
            try:
                result[key] = json.loads(raw)
            except json.JSONDecodeError:
                # 字段内部语法错误：逐行修复字符串值中未转义的双引号
                fixed_lines = []
                for line in raw.split('\n'):
                    fm = re.match(r'^(\s*"[^"]+"\s*:\s*)"(.*)"([,\]]?)$', line)
                    if fm:
                        prefix, val, suffix = fm.group(1), fm.group(2), fm.group(3)
                        val = re.sub(r'(?<!\\)"', r'\\"', val)
                        fixed_lines.append(f'{prefix}"{val}"{suffix}')
                    else:
                        fixed_lines.append(line)
                try:
                    result[key] = json.loads('\n'.join(fixed_lines))
                except json.JSONDecodeError:
                    pass
        return result or None

    def _heuristic_summary(self, cards: List[Dict], domain_mapping: Dict, structural: Dict) -> Dict:
        total_items = len(cards)
        items_with_issues = sum(1 for c in cards if c.get("issues"))
        total_issues = sum(len(c.get("issues", [])) for c in cards)

        return {
            "scores": {
                "architecture_design": {"score": 7, "rationale": "基于启发式评估"},
                "modularity": {"score": 7, "rationale": "基于启发式评估"},
                "documentation": {"score": 5, "rationale": "基于启发式评估"},
                "reusability": {"score": 6, "rationale": "基于启发式评估"},
                "maintainability": {"score": 6, "rationale": "基于启发式评估"},
            },
            "strengths": [],
            "weaknesses": [],
            "recommendations": [],
            "notable_observations": [],
            "structural_features": structural,
            "_heuristic": True,
            "_stats": {
                "total_items": total_items,
                "items_with_issues": items_with_issues,
                "total_issues": total_issues,
            },
        }

    def _empty_summary(self) -> Dict:
        return {
            "scores": {},
            "strengths": [],
            "weaknesses": [],
            "recommendations": [],
            "notable_observations": [],
            "structural_features": {},
        }
