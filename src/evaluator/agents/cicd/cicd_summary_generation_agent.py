"""CICD Final Summary 生成 Agent - 独立后置节点（Tool Use 模式）

在 check 之后、organize 之前运行，消费全量 workflow 分析数据（包含 Phase B 补证），
通过 Tool Use 按需查询，生成质量更高的 scores/strengths/weaknesses/recommendations。

同时更新 cicd_assembled_data.artifacts.findings_markdown 供 organize 写入报告。
"""
import copy
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from evaluator.agents.base_agent import BaseAgent, AgentMeta
from evaluator.agents.cicd.result_merging_agent import _build_findings_markdown


CICD_SUMMARY_SYSTEM_PROMPT = """你是一个 CI/CD 架构分析专家。你的任务是基于全量 workflow 分析结果，
对项目的 CI/CD 架构质量进行全面评分和分析。

评分和分析要求：
- 评分 rationale 必须引用工具查询到的具体 workflow 名称或事实，不得凭空编造；**每条 rationale 控制在 2 句话以内，约 80 字以内**
- strengths/weaknesses 中的 evidence 必须指向实际存在的 workflow 名称或配置
- recommendations 必须针对实际发现的问题，不要提出泛泛建议
- strengths 至少 3 条，weaknesses 至少 3 条，recommendations 至少 3 条（high/medium/low 各至少 1 条）

工作流程（必须按序执行）：
1. 先用 list_workflows_summary 了解所有 workflow 概况（总数、哪些有补证）
2. 用 get_round_output("round_0") 读取项目概述
3. 用 get_round_output("round_1") 读取阶段划分分析
4. 对以下类型的 workflow 用 get_workflow_detail 深入分析：
   - has_phase_b 为 true 的（有 Tool Use 补证结果，必查）
   - 其他你认为重要的 workflow（无需查全部，按判断选取）
5. 综合以上信息，输出 JSON 格式的评分与建议"""


CICD_SUMMARY_PROMPT_TEMPLATE = """# CI/CD 架构分析 - Final Summary

## 项目概况
- Workflow 总数: {workflow_count}
- 有补证分析的 Workflow: {phase_b_count} 个

请使用可用工具深入了解项目详情，然后输出 JSON 格式的评分与建议。

## 输出格式（用 ```json 包裹）

```json
{{
  "scores": {{
    "architecture_design": {{"score": 8, "rationale": "...（引用具体 workflow 名称，2句话以内）"}},
    "best_practices": {{"score": 7, "rationale": "...（2句话以内）"}},
    "security": {{"score": 6, "rationale": "...（2句话以内）"}},
    "maintainability": {{"score": 7, "rationale": "...（2句话以内）"}},
    "scalability": {{"score": 6, "rationale": "...（2句话以内）"}}
  }},
  "strengths": [
    {{"title": "...", "description": "...", "evidence": "workflow名称或配置项"}}
  ],
  "weaknesses": [
    {{"title": "...", "description": "...", "impact": "...", "suggestion": "..."}}
  ],
  "recommendations": [
    {{"priority": "high|medium|low", "content": "...", "expected_benefit": "..."}}
  ]
}}
```

评分维度：
- architecture_design：工作流按阶段划分是否清晰，依赖关系是否合理（9-10:清晰合理 7-8:少量模糊 5-6:明显问题 3-4:混乱 1-2:无划分）
- best_practices：是否遵循 CI/CD 最佳实践（缓存、矩阵、复用等）（9-10:优秀 7-8:良好 5-6:一般 3-4:较差 1-2:很差）
- security：密钥管理、安全扫描、权限控制（9-10:安全完善 7-8:基本到位 5-6:有隐患 3-4:多处风险 1-2:严重问题）
- maintainability：脚本复用、配置可维护性、文档完整性（9-10:易维护 7-8:较好 5-6:一般 3-4:难维护 1-2:混乱）
- scalability：是否支持扩展（矩阵构建、环境隔离、并发控制）（9-10:优秀 7-8:良好 5-6:有限 3-4:差 1-2:不支持）"""


class CICDSummaryGenerationAgent(BaseAgent):
    """CICD Final Summary 生成 Agent

    职责：在 check 之后、organize 之前执行 Final Summary（Tool Use 模式）
    输入：workflow_details_data, cicd_rounds_data, cicd_assembled_data
    输出：更新 cicd_assembled_data（填充 findings_markdown 和 summary_input_data），
          写入 analysis_summary.json，设置 analysis_summary 和 cicd_analysis state 字段
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="CICDSummaryGenerationAgent",
            description="生成 CICD 分析评分与建议（Final Summary，Tool Use 模式，在 organize 之前运行）",
            category="analysis",
            inputs=["workflow_details_data", "cicd_rounds_data", "cicd_assembled_data"],
            outputs=["cicd_assembled_data", "analysis_summary", "cicd_analysis"],
            dependencies=["QualityCheckAgent"],
        )

    def __init__(self, llm: Optional[Any] = None):
        super().__init__()
        self.llm = llm

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        workflow_details_data = state.get("workflow_details_data") or {}
        cicd_rounds_data = state.get("cicd_rounds_data") or {}
        assembled_data = state.get("cicd_assembled_data") or {}
        ci_data = state.get("ci_data") or {}
        storage_dir = state.get("storage_dir", "")

        output_dir = Path(storage_dir) if storage_dir else Path(state.get("project_path", "."))
        cicd_dir = output_dir / "cicd"
        cicd_dir.mkdir(parents=True, exist_ok=True)
        summary_path = str(cicd_dir / "analysis_summary.json")

        entries = workflow_details_data.get("workflow_entries", {})
        workflow_count = len(entries)
        phase_b_count = sum(
            1 for e in entries.values()
            if "**补证内容（Tool Use）**" in (e.get("detail_markdown") or "")
        )

        print(f"\n[CICDSummary] Final Summary 开始 (workflows={workflow_count}, phase_b={phase_b_count})")

        summary = self._generate_summary(workflow_details_data, cicd_rounds_data, workflow_count, phase_b_count)

        findings_markdown = _build_findings_markdown(
            summary.get("scores", {}),
            summary.get("strengths", []),
            summary.get("weaknesses", []),
            summary.get("recommendations", []),
        )

        updated_assembled = copy.deepcopy(assembled_data)
        artifacts = updated_assembled.setdefault("artifacts", {})
        artifacts["summary_input_data"] = {
            "scores": summary.get("scores", {}),
            "strengths": summary.get("strengths", []),
            "weaknesses": summary.get("weaknesses", []),
            "recommendations": summary.get("recommendations", []),
        }
        artifacts["findings_markdown"] = findings_markdown.strip()

        summary_data = {
            "scores": summary.get("scores", {}),
            "score_rationale": {},
            "findings": {
                "strengths": summary.get("strengths", []),
                "weaknesses": summary.get("weaknesses", []),
            },
            "recommendations": summary.get("recommendations", []),
        }
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(summary_data, f, ensure_ascii=False, indent=2)
        print(f"  摘要已保存: {summary_path}")

        workflow_count_state = state.get("workflow_count", workflow_count)
        actions_count = len(ci_data.get("actions", []))

        return {
            **state,
            "cicd_assembled_data": updated_assembled,
            "analysis_summary": summary_data,
            "cicd_analysis": {
                "status": "success",
                "workflows_count": workflow_count_state,
                "actions_count": actions_count,
                "ci_data_path": state.get("ci_data_path"),
                "report_path": state.get("cicd_report_md"),
                "architecture_json_path": state.get("architecture_json_path"),
                "analysis_summary_path": summary_path,
            },
        }

    def _generate_summary(
        self,
        workflow_details_data: Dict[str, Any],
        cicd_rounds_data: Dict[str, Any],
        workflow_count: int,
        phase_b_count: int,
    ) -> Dict[str, Any]:
        if not self.llm:
            print("  [CICDSummary] llm 为空，返回空摘要")
            return self._empty_summary()

        try:
            from evaluator.skills.ci_analyzer.cicd_summary_tools import CICDSummaryToolkit
            toolkit = CICDSummaryToolkit(
                workflow_details_data=workflow_details_data,
                cicd_rounds_data=cicd_rounds_data,
            )
            tools = toolkit.get_tools()

            prompt = CICD_SUMMARY_PROMPT_TEMPLATE.format(
                workflow_count=workflow_count,
                phase_b_count=phase_b_count,
            )

            response, tool_call_history = self.llm.chat_with_tools_limited(
                initial_prompt=prompt,
                tools=tools,
                system_prompt=CICD_SUMMARY_SYSTEM_PROMPT,
                max_iterations=20,
                timeout=300,
            )

            summary = self._parse_summary(response)
            print(f"  [CICDSummary] 生成完成（工具调用 {len(tool_call_history)} 次）")
            return summary

        except Exception:
            import traceback
            print("  [CICDSummary] LLM 调用失败，返回空摘要:")
            traceback.print_exc()
            return self._empty_summary()

    def _parse_summary(self, response: str) -> Dict[str, Any]:
        match = re.search(r"```json\s*(.*?)\s*```", response, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1).strip())
            except json.JSONDecodeError:
                pass

        match = re.search(r"\{[\s\S]*\"scores\"[\s\S]*\}", response)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass

        return {"raw_response": response}

    def _empty_summary(self) -> Dict[str, Any]:
        return {
            "scores": {},
            "strengths": [],
            "weaknesses": [],
            "recommendations": [],
        }
