"""AI 阶段组织 Agent - 按 domain 组织 item 结构"""
from typing import Any, Dict, List

from evaluator.agents.base_agent import BaseAgent, AgentMeta


class AIStageOrganizationAgent(BaseAgent):
    """AI 阶段组织 Agent

    职责：应用 ai_domain_mapping_data，组织 item → domain 结构
    输入：ai_domain_mapping_data, ai_assembled_data, ai_item_summary_cards
    输出：ai_organized_domain_details
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIStageOrganizationAgent",
            description="按 domain 组织 item 结构",
            category="analysis",
            inputs=["ai_domain_mapping_data", "ai_assembled_data", "ai_item_summary_cards"],
            outputs=["ai_organized_domain_details"],
            dependencies=["AIQualityCheckAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        domain_mapping = state.get("ai_domain_mapping_data") or {}
        assembled = state.get("ai_assembled_data") or {}
        cards = state.get("ai_item_summary_cards") or []

        # Build item lookup
        card_lookup = {c["name"]: c for c in cards}
        # detail_lookup 保留供调试，不再用于报告渲染

        # Organize by domain (domain_mapping is authoritative)
        domains = domain_mapping.get("domains", [])
        organized = []

        for domain in domains:
            domain_items = []
            for item_ref in domain.get("items", []):
                if item_ref.get("type") in ("spec_doc", "copilot_instructions"):
                    continue  # spec_doc/copilot_instructions 由独立章节展示，不放入功能域
                item_name = item_ref.get("name", "")
                card = card_lookup.get(item_name, {})

                domain_items.append({
                    "name": item_name,
                    "type": item_ref.get("type", "unknown"),
                    "description": item_ref.get("description", ""),
                    "responsibility": card.get("responsibility", ""),
                    "boundary": card.get("boundary", ""),
                    "detail_markdown": card.get("detail_markdown", ""),
                    "call_relations": card.get("call_relations", ""),
                    "issues": card.get("issues", []),
                    "evidence": card.get("evidence", []),
                })

            organized.append({
                "id": domain.get("id", ""),
                "name": domain.get("name", ""),
                "items": domain_items,
                "item_count": len(domain.get("items", [])),  # 含 spec_docs 的原始数量
            })

        # Check for unmapped items
        mapped_names = set()
        for domain in domains:
            for item_ref in domain.get("items", []):
                mapped_names.add(item_ref.get("name", ""))

        unmapped_cards = [c for c in cards if c["name"] not in mapped_names]

        cross_domain_links = domain_mapping.get("cross_domain_links", [])

        result = {
            "domains": organized,
            "unmapped_items": [c["name"] for c in unmapped_cards],
            "cross_domain_links": cross_domain_links,
            "total_domains": len(organized),
            "total_items_mapped": sum(d["item_count"] for d in organized),
        }

        print(f"  [AIOrganize] {len(organized)} 个域, {result['total_items_mapped']} items 已组织")

        return {
            **state,
            "ai_organized_domain_details": result,
            "ai_item_summary_cards": cards,    # 显式透传，防止 LangGraph Reducer 覆盖
            "ai_assembled_data": assembled,    # 显式透传
        }
