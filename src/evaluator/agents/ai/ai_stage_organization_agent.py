"""AI 阶段组织 Agent - 按阶段→域两层组织 item 结构"""
from typing import Any, Dict, List

from evaluator.agents.base_agent import BaseAgent, AgentMeta
from evaluator.skills.ai_analyzer.ai_prompt_generator import PHASE_DEFINITIONS

# 需要从域划分中排除的类型（spec + rule）
_EXCLUDED_TYPES = {"spec_doc"}
_EXCLUDED_SUFFIXES = ("_rule",)


def _is_excluded_type(item_ref: Dict) -> bool:
    """判断 item 是否应从域划分中排除"""
    item_type = item_ref.get("type", "")
    if item_type in _EXCLUDED_TYPES:
        return True
    if item_type.endswith(_EXCLUDED_SUFFIXES):
        return True
    return False


def _build_item_dict(item_ref: Dict, card: Dict) -> Dict:
    """从 item_ref + summary card 构建统一的 item dict"""
    return {
        "name": item_ref.get("name", ""),
        "type": item_ref.get("type", "unknown"),
        "description": item_ref.get("description", ""),
        "responsibility": card.get("responsibility", ""),
        "boundary": card.get("boundary", ""),
        "detail_markdown": card.get("detail_markdown", ""),
        "call_relations": card.get("call_relations", ""),
        "issues": card.get("issues", []),
        "evidence": card.get("evidence", []),
    }


class AIStageOrganizationAgent(BaseAgent):
    """AI 阶段组织 Agent

    职责：应用 ai_domain_mapping_data，按 阶段→域 两层组织 item 结构
    输入：ai_domain_mapping_data, ai_assembled_data, ai_item_summary_cards
    输出：ai_organized_domain_details
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIStageOrganizationAgent",
            description="按阶段→域两层组织 item 结构",
            category="analysis",
            inputs=["ai_domain_mapping_data", "ai_assembled_data", "ai_item_summary_cards"],
            outputs=["ai_organized_domain_details"],
            dependencies=["AIQualityCheckAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        domain_mapping = state.get("ai_domain_mapping_data") or {}
        assembled = state.get("ai_assembled_data") or {}
        cards = state.get("ai_item_summary_cards") or []

        # Build item lookup (normalize names: treat hyphens and underscores as equivalent)
        card_lookup = {c["name"]: c for c in cards}
        # Also add normalized keys for cross-platform matching
        # e.g., if LLM outputs "ad-debug-agent" but card has "ad_debug_agent"
        normalized_card_lookup = {}
        for c in cards:
            normalized_card_lookup[c["name"].replace("-", "_")] = c

        # Phase order from PHASE_DEFINITIONS
        phase_order = [name for name, _ in PHASE_DEFINITIONS]

        # Collect: phase_name → {domains: [...], ungrouped_items: [...]}
        phase_map: Dict[str, Dict] = {}

        # 1. Process domains (phases with sub-domains)
        for domain in domain_mapping.get("domains", []):
            phase_name = domain.get("phase", "其他")
            if phase_name not in phase_map:
                phase_map[phase_name] = {"domains": [], "ungrouped_items": []}

            domain_items = []
            for item_ref in domain.get("items", []):
                if _is_excluded_type(item_ref):
                    continue
                name = item_ref.get("name", "")
                card = card_lookup.get(name) or normalized_card_lookup.get(name.replace("-", "_")) or {}
                domain_items.append(_build_item_dict(item_ref, card))

            phase_map[phase_name]["domains"].append({
                "id": domain.get("id", ""),
                "name": domain.get("name", ""),
                "items": domain_items,
                "item_count": len(domain_items),
            })

        # 2. Process ungrouped_phases (phases without sub-domains)
        for phase in domain_mapping.get("ungrouped_phases", []):
            phase_name = phase.get("phase", "其他")
            if phase_name not in phase_map:
                phase_map[phase_name] = {"domains": [], "ungrouped_items": []}

            for item_ref in phase.get("items", []):
                if _is_excluded_type(item_ref):
                    continue
                name = item_ref.get("name", "")
                card = card_lookup.get(name) or normalized_card_lookup.get(name.replace("-", "_")) or {}
                phase_map[phase_name]["ungrouped_items"].append(
                    _build_item_dict(item_ref, card)
                )

        # 3. Assemble phases list in PHASE_DEFINITIONS order
        phases = []
        all_mapped_names = set()

        for phase_name in phase_order:
            data = phase_map.get(phase_name)
            if not data:
                continue

            all_items = (
                [i for d in data["domains"] for i in d["items"]]
                + data["ungrouped_items"]
            )
            if not all_items:
                continue

            for i in all_items:
                all_mapped_names.add(i["name"])

            phases.append({
                "name": phase_name,
                "has_domains": bool(data["domains"]),
                "domains": data["domains"],
                "items": data["ungrouped_items"],  # only populated for phases without sub-domains
                "item_count": len(all_items),
            })

        # 4. Empty phases
        covered = {p["name"] for p in phases}
        empty_phases = [
            {"name": name, "reason": "该项目未涉及此阶段的 AI 工具"}
            for name, _ in PHASE_DEFINITIONS
            if name not in covered and name != "其他"
        ]

        # 5. Unmapped items (fallback)
        all_card_names = {c["name"] for c in cards}
        unmapped = sorted(all_card_names - all_mapped_names)

        # 6. Pass through cross-domain data
        cross_domain_items = domain_mapping.get("cross_domain_items", [])
        cross_domain_links = domain_mapping.get("cross_domain_links", [])

        result = {
            "phases": phases,
            "empty_phases": empty_phases,
            "cross_domain_items": cross_domain_items,
            "cross_domain_links": cross_domain_links,
            "unmapped_items": unmapped,
            "total_phases": len(phases) + len(empty_phases),
            "total_items_mapped": sum(p["item_count"] for p in phases),
        }

        print(
            f"  [AIOrganize] {len(phases)} 个阶段, "
            f"{len(empty_phases)} 个空阶段, "
            f"{result['total_items_mapped']} items 已组织"
        )

        return {
            **state,
            "ai_organized_domain_details": result,
            "ai_item_summary_cards": cards,    # 显式透传，防止 LangGraph Reducer 覆盖
            "ai_assembled_data": assembled,    # 显式透传
        }
