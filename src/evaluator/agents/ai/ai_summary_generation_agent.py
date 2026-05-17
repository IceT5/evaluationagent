"""AI Summary 生成 Agent - Final Summary Round（独立 LLM 单轮调用）

消费 domain 结构 + 摘要卡片 + 约束摘要，产出评分与建议。
不依赖 ai_report_md。
"""
import json
import re
from typing import Any, Dict, List, Optional

from evaluator.agents.base_agent import BaseAgent, AgentMeta


SUMMARY_PROMPT_TEMPLATE = """# AI 工程化分析 - Final Summary

请基于以下信息，输出 JSON 格式的评分与建议。

重要约束：
- 评分 rationale 必须引用上方提供的数据中的具体事实，不得凭空编造
- strengths/weaknesses 中的 evidence 必须指向实际存在的 item 或关系
- recommendations 必须针对上方数据中发现的实际问题，不要提出与项目无关的泛泛建议
- notable_observations 中的 items 必须是上方 Domain 结构中实际存在的 item 名称
- strengths 至少 5 条，weaknesses 至少 5 条，recommendations 至少 5 条（按 high/medium/low 优先级各至少 1 条）

## 全局概览（Round 0 分析结论）
{round0_overview}

## 功能域划分分析（Round 1 分析结论）
{round1_domains}

## Domain 结构（JSON）
{domain_json}

## Items 摘要卡片（按 domain 分组）
{summary_cards}

## 结构特征
{structural_features}

## 规范文档分析结果
{spec_analysis}

---

请输出 JSON 格式的评分与建议，用 ```json 包裹。

{{
  "scores": {{
    "architecture_design": {{"score": 8, "rationale": "..."}},
    "modularity": {{"score": 7, "rationale": "..."}},
    "documentation": {{"score": 6, "rationale": "..."}},
    "reusability": {{"score": 7, "rationale": "..."}},
    "maintainability": {{"score": 6, "rationale": "..."}}
  }},
  "strengths": [
    {{"title": "...", "description": "...", "evidence": "..."}}
  ],
  "weaknesses": [
    {{"title": "...", "description": "...", "impact": "...", "suggestion": "..."}}
  ],
  "recommendations": [
    {{"priority": "high|medium|low", "content": "...", "expected_benefit": "..."}}
  ],
  "notable_observations": [
    {{
      "type": "isolated_items",
      "items": ["item-name"],
      "note": "以下 item 未被其他 item 引用，建议核实是否为预期设计"
    }}
  ]
}}

评分维度说明：

architecture_design（Agent/Skill 职责划分）：
  9-10: 职责清晰，分层合理，无循环依赖
  7-8:  大部分职责清晰，有少量边界模糊
  5-6:  职责划分存在明显重叠或遗漏
  3-4:  职责混乱，需要系统性重构
  1-2:  无明确职责划分

modularity（模块化程度）：
  9-10: 高内聚低耦合，skill 可独立复用
  7-8:  大部分模块化良好，有少量耦合
  5-6:  存在明显耦合，复用困难
  3-4:  模块化程度低，改动影响面大
  1-2:  无模块化设计

documentation（规范文档覆盖度）：
  9-10: 规范文档完整，与实现高度一致
  7-8:  规范文档基本完整，有少量偏差
  5-6:  规范文档不完整或与实现有明显偏差
  3-4:  规范文档严重缺失或过时
  1-2:  无规范文档

reusability（Skill 复用程度）：
  9-10: Skill 被多个 agent 复用，无重复实现
  7-8:  大部分 skill 有复用，少量重复
  5-6:  存在明显重复实现
  3-4:  大量重复，复用率低
  1-2:  无复用设计

maintainability（配置可维护性）：
  9-10: 配置清晰，易于修改和扩展
  7-8:  大部分配置可维护，有少量硬编码
  5-6:  存在明显的硬编码或配置分散
  3-4:  配置混乱，修改风险高
  1-2:  配置不可维护
"""


class AISummaryGenerationAgent(BaseAgent):
    """AI Summary 生成 Agent

    职责：Final Summary Round（独立 LLM 单轮调用）
    输入：ai_item_summary_cards, ai_domain_mapping_data, ai_structural_features
    输出：ai_analysis_summary
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AISummaryGenerationAgent",
            description="生成 AI 分析评分与建议（Final Summary）",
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
        llm = state.get("llm") or self.llm
        if llm is None:
            try:
                from evaluator.llm import get_default_client
                llm = get_default_client()
                self.llm = llm
            except Exception:
                pass

        print(f"  [AISummary] cards={len(cards)}, llm={'有' if llm else '无'}")

        if not cards:
            print(f"  [AISummary] cards 为空，返回空摘要")
            return {
                **state,
                "ai_analysis_summary": self._empty_summary(),
            }

        # 提取规范文档分析结果
        assembled = state.get("ai_assembled_data") or {}
        ai_data = state.get("ai_data") or {}
        spec_items = [i for i in ai_data.get("items", []) if i.get("type") == "spec_doc"]
        spec_parts = []
        for spec in spec_items:
            detail = assembled.get("detailed_analyses", {}).get(spec["name"], "")
            if detail:
                spec_parts.append(f"### {spec['name']}\n{detail[:5000]}")
        spec_analysis = "\n\n".join(spec_parts) if spec_parts else "（未检测到规范文档分析结果）"

        # 提取 Round 0/1 输出文本
        rounds_data = state.get("ai_rounds_data") or {}
        round_texts: Dict[str, str] = {}
        for r in rounds_data.get("rounds", []):
            round_texts[r.get("round_id", "")] = r.get("response", "")
        round0_text = round_texts.get("round_0", "")[:3000]
        round1_text = round_texts.get("round_1", "")[:3000]

        if not llm:
            print(f"  [AISummary] llm 为空，使用启发式摘要")
            return {
                **state,
                "ai_analysis_summary": self._heuristic_summary(cards, domain_mapping, structural),
            }

        # Build prompt
        prompt = self._build_prompt(cards, domain_mapping, structural, spec_analysis, round0_text, round1_text)

        try:
            response = self._call_llm(llm, prompt)
            summary = self._parse_summary(response)
        except Exception as e:
            import traceback
            print(f"  [AISummary] LLM 调用失败，使用启发式摘要:")
            traceback.print_exc()
            summary = self._heuristic_summary(cards, domain_mapping, structural)

        print(f"  [AISummary] 生成完成")

        return {
            **state,
            "ai_analysis_summary": summary,
        }

    def _build_prompt(
        self, cards: List[Dict], domain_mapping: Dict, structural: Dict,
        spec_analysis: str = "（未检测到规范文档分析结果）",
        round0_text: str = "",
        round1_text: str = "",
    ) -> str:
        # Domain JSON (compact)
        domain_json = json.dumps(
            domain_mapping, ensure_ascii=False, indent=2
        ) if domain_mapping else "{}"

        # Summary cards grouped by domain
        cards_text = ""
        if domain_mapping.get("domains"):
            for domain in domain_mapping["domains"]:
                domain_name = domain.get("name", "")
                cards_text += f"\n### {domain_name}\n"
                for item_ref in domain.get("items", []):
                    card = next((c for c in cards if c["name"] == item_ref["name"]), None)
                    if card:
                        issues = card.get("issues", [])
                        issue_lines = ""
                        if issues:
                            issue_lines = "; ".join(
                                f"[{i.get('severity','?').upper()}] {i.get('description','')}"
                                for i in issues[:5]
                            )
                        else:
                            issue_lines = "无明显问题"
                        boundary = card.get("boundary", "")
                        cards_text += (
                            f"- **{card['name']}** ({item_ref.get('type', '')}): "
                            f"{card.get('responsibility', 'N/A')}"
                        )
                        if boundary:
                            cards_text += f" | 边界: {boundary}"
                        cards_text += f" | 问题: {issue_lines}\n"
        else:
            for card in cards:
                issues = card.get("issues", [])
                issue_lines = "; ".join(
                    f"[{i.get('severity','?').upper()}] {i.get('description','')}"
                    for i in issues[:5]
                ) if issues else "无明显问题"
                cards_text += f"- **{card['name']}**: {card.get('responsibility', 'N/A')} | 问题: {issue_lines}\n"

        # Structural features
        structural_text = json.dumps(
            structural, ensure_ascii=False, indent=2
        ) if structural else "{}"

        # Spec analysis from batch output (if available)
        # spec_analysis passed as parameter

        return SUMMARY_PROMPT_TEMPLATE.format(
            round0_overview=round0_text or "（未提供）",
            round1_domains=round1_text or "（未提供）",
            domain_json=domain_json[:5000],
            summary_cards=cards_text[:10000],
            structural_features=structural_text[:2000],
            spec_analysis=spec_analysis,
        )

    def _call_llm(self, llm: Any, prompt: str) -> str:
        if hasattr(llm, "chat"):
            return llm.chat(prompt)
        elif hasattr(llm, "invoke"):
            response = llm.invoke([{"role": "user", "content": prompt}])
            return response.content if hasattr(response, "content") else str(response)
        raise RuntimeError("不支持的 LLM 接口")

    def _parse_summary(self, response: str) -> Dict:
        """从 LLM 响应中提取 JSON"""
        # Try ```json block
        match = re.search(r"```json\s*(.*?)\s*```", response, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1).strip())
            except json.JSONDecodeError:
                pass

        # Try raw JSON
        match = re.search(r"\{[\s\S]*\"scores\"[\s\S]*\}", response)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass

        return {"raw_response": response}

    def _heuristic_summary(self, cards: List[Dict], domain_mapping: Dict, structural: Dict) -> Dict:
        """启发式摘要（无 LLM 时的 fallback）"""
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
