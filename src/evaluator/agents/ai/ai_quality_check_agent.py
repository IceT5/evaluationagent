"""AI 质量检查 Agent - 检查 item 覆盖率、domain 一致性、batch 输出完整性

类别 A：LLM 输出质量检查（触发重试）
类别 B：项目结构特征（进入 Summary）
"""
from pathlib import Path
from typing import Any, Dict, List

from evaluator.agents.base_agent import BaseAgent, AgentMeta
from evaluator.skills.ai_analyzer.ai_data_extractor import is_excluded_from_callgraph


class AIQualityCheckAgent(BaseAgent):
    """AI 质量检查 Agent

    职责：验证 item 覆盖率、必需章节完整性、证据完整性
    输入：ai_assembled_data, ai_item_summary_cards, ai_data
    输出：ai_quality_check_result, ai_structural_features
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AIQualityCheckAgent",
            description="检查 AI 分析结果质量",
            category="analysis",
            inputs=["ai_assembled_data", "ai_item_summary_cards", "ai_data"],
            outputs=["ai_quality_check_result", "ai_structural_features"],
            dependencies=["AIResultMergingAgent"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        ai_data = state.get("ai_data") or {}
        assembled = state.get("ai_assembled_data") or {}
        cards = state.get("ai_item_summary_cards") or []

        items = ai_data.get("items", [])
        relationships = ai_data.get("relationships", {})

        # Category A: Quality checks (trigger retry)
        coverage = self._check_item_coverage(items, cards)
        sections = self._check_required_sections(cards)
        evidence = self._check_evidence_validity(cards, state.get("project_path", ""))

        needs_retry = (
            not coverage["passed"]
            or not sections["passed"]
            or not evidence["passed"]
        )

        quality_result = {
            "needs_retry": needs_retry,
            "coverage": coverage,
            "sections": sections,
            "evidence": evidence,
        }

        # Category B: Structural features (go to Summary)
        structural = self._extract_structural_features(items, relationships)

        print(f"  [AICheck] 覆盖率: {coverage['coverage']:.0%}, "
              f"完整性: {sections['passed']}, "
              f"证据: {evidence['passed']}, "
              f"需重试: {needs_retry}")

        # P1: 详细统计
        if coverage['missing_items']:
            missing_count = len(coverage['missing_items'])
            missing_preview = ', '.join(coverage['missing_items'][:5])
            if missing_count > 5:
                missing_preview += f" ... (共 {missing_count} 个)"
            print(f"  [AICheck] 缺失 items: {missing_preview}")

        if not evidence["passed"]:
            invalid = evidence["invalid_evidence"]
            print(f"  [AICheck] 证据无效: {len(invalid)} 条 (无效率 {evidence['invalid_ratio']:.0%} > 20%)")
            for item in invalid[:5]:
                print(f"    - [{item['item']}] {item['reason']}: {item['evidence'][:80]}")
            if len(invalid) > 5:
                print(f"    ... 共 {len(invalid)} 条无效证据")

        if not sections["passed"]:
            incomplete = sections["incomplete_items"]
            print(f"  [AICheck] 不完整 items: {len(incomplete)} 个 (不完整率 {sections['incomplete_ratio']:.0%} > 30%)")
            for item in incomplete[:3]:
                print(f"    - [{item['item_name']}] 缺失: {', '.join(item['missing'])}")

        return {
            **state,
            "ai_quality_check_result": quality_result,
            "ai_structural_features": structural,
            "ai_missing_items": coverage.get("missing_items", []),
        }

    def _check_item_coverage(self, items: List[Dict], cards: List[Dict]) -> Dict:
        # 排除 spec_doc 类型（规范文档不强制覆盖）
        expected = {i["name"] for i in items if i.get("type") != "spec_doc"}
        analyzed = {c["name"] for c in cards if c.get("type") != "spec_doc"}
        missing = expected - analyzed
        coverage = len(analyzed) / len(expected) if expected else 1.0
        return {
            "coverage": coverage,
            "missing_items": sorted(missing),
            "passed": coverage >= 1.0,
        }

    # spec_doc 不产出 boundary，只需 responsibility
    REQUIRED_BY_TYPE = {
        "spec_doc": ["responsibility"],
    }
    DEFAULT_REQUIRED = ["responsibility", "boundary"]

    def _check_required_sections(self, cards: List[Dict]) -> Dict:
        incomplete = []
        for card in cards:
            item_type = card.get("type", "agent")
            required = self.REQUIRED_BY_TYPE.get(item_type, self.DEFAULT_REQUIRED)
            missing = [f for f in required if not card.get(f)]
            # spec_doc 不产出"证据"章节，跳过 evidence 空列表检查
            if item_type != "spec_doc":
                ev = card.get("evidence", [])
                if isinstance(ev, list) and len(ev) == 0:
                    missing.append("evidence(empty)")
            if missing:
                incomplete.append({"item_name": card["name"], "missing": missing})
        ratio = len(incomplete) / len(cards) if cards else 0
        return {
            "incomplete_items": incomplete,
            "incomplete_ratio": ratio,
            "passed": ratio <= 0.3,
        }

    def _check_evidence_validity(self, cards: List[Dict], project_path: str) -> Dict:
        root = Path(project_path) if project_path else None
        invalid = []
        total = 0
        for card in cards:
            for ev in card.get("evidence", []):
                total += 1
                ev_str = ev if isinstance(ev, str) else str(ev)
                # Extract file path from evidence
                path_match = __import__("re").match(r"^[`.]?([^`\s:]+)", ev_str)
                if not path_match:
                    invalid.append({"item": card["name"], "reason": "missing_file", "evidence": ev_str})
                    continue
                file_path = path_match.group(1).lstrip("/")
                if root and not (root / file_path).exists():
                    invalid.append({"item": card["name"], "reason": "file_not_found", "evidence": ev_str})
        ratio = len(invalid) / total if total else 0
        return {
            "invalid_evidence": invalid,
            "invalid_ratio": ratio,
            "passed": ratio <= 0.2,
        }

    def _extract_structural_features(self, items: List[Dict], relationships: Dict) -> Dict:
        all_pairs = relationships.get("all_pairs", [])
        # Isolated items（排除 spec_doc / *_rule——它们本就不参与调用关系图）
        connected = set()
        for pair in all_pairs:
            connected.add(pair["from"])
            connected.add(pair["to"])
        all_names = {i["name"] for i in items if not is_excluded_from_callgraph(i)}
        isolated = sorted(all_names - connected)

        # Cycles (simple DFS)
        graph: Dict[str, List[str]] = {}
        for pair in all_pairs:
            graph.setdefault(pair["from"], []).append(pair["to"])
        cycles = self._find_cycles(graph)

        return {
            "isolated_items": isolated,
            "cycles": cycles,
            "total_items": len(items),
            "total_relationships": len(all_pairs),
        }

    def _find_cycles(self, graph: Dict[str, List[str]]) -> List[List[str]]:
        """DFS 检测简单环"""
        cycles = []
        visited = set()
        rec_stack = set()
        path = []

        def dfs(node: str):
            visited.add(node)
            rec_stack.add(node)
            path.append(node)

            for neighbor in graph.get(node, []):
                if neighbor not in visited:
                    dfs(neighbor)
                elif neighbor in rec_stack:
                    # Found cycle
                    idx = path.index(neighbor)
                    cycle = path[idx:] + [neighbor]
                    cycles.append(cycle)

            path.pop()
            rec_stack.discard(node)

        for node in graph:
            if node not in visited:
                dfs(node)

        return cycles
