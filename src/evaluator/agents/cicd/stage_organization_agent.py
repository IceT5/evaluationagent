"""阶段组织Agent - 根据架构图重新组织报告阶段"""
import json
import re
from pathlib import Path
from typing import Optional, Dict, Any

from evaluator.state import EvaluatorState
from evaluator.agents.base_agent import BaseAgent, AgentMeta


class StageOrganizationAgent(BaseAgent):
    """阶段组织Agent
    
    负责验证和组织报告的阶段结构：
    1. 验证阶段组织是否正确
    2. 根据架构图重新组织阶段内容
    
    输入（EvaluatorState）:
    - merged_response: LLM响应
    - architecture_json: 架构JSON
    - ci_data: 项目数据
    
    输出（EvaluatorState）:
    - merged_response: 组织后的响应
    """
    
    def __init__(self, llm=None):
        super().__init__()
        self.llm = llm

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="StageOrganizationAgent",
            description="根据架构图重新组织报告阶段",
            category="analysis",
            inputs=["merged_response", "architecture_json", "ci_data"],
            outputs=["merged_response"],
            dependencies=["QualityCheckAgent"],
        )
    
    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """执行阶段组织"""
        from evaluator.agents.cicd.llm_invocation_agent import build_stage_mapping_data

        assembled_data = state.get("cicd_assembled_data") or {}
        report_input_data = assembled_data.get("artifacts", {}).get("report_input_data", {})
        merged_response = report_input_data.get("merged_response") or state.get("merged_response", "")
        architecture_json = state.get("architecture_json", {}) or assembled_data.get("artifacts", {}).get("architecture_json", {})
        ci_data = state.get("ci_data") or {}
        workflow_details_data = state.get("workflow_details_data") or {}
        script_analysis_data = state.get("script_analysis_data") or {}

        # 用 QualityCheckAgent 更新后的 architecture_json 重建 stage mapping，
        # 确保补充进去的 workflow 也能被纳入阶段
        stage_mapping = build_stage_mapping_data(
            ci_data=ci_data,
            parsed_main_data=report_input_data,
            architecture_json=architecture_json,
        )
        
        section_assignment_result = self._build_section_assignment_result(
            state=state,
            stage_mapping=stage_mapping,
            workflow_details_data=workflow_details_data,
            script_analysis_data=script_analysis_data,
            ci_data=ci_data,
        )

        organized_stage_details = self._build_organized_stage_details(
            stage_mapping=stage_mapping,
            section_assignment_result=section_assignment_result,
            ci_data=ci_data,
        )
        report_artifacts = self._build_report_artifacts(
            state=state,
            section_assignment_result=section_assignment_result,
            organized_stage_details=organized_stage_details,
            script_analysis_data=script_analysis_data,
        )
        if organized_stage_details.get("stages"):
            return {
                **state,
                "section_assignment_result": section_assignment_result,
                "organized_stage_details": organized_stage_details,
                "report_artifacts": report_artifacts,
            }

        if not merged_response or not architecture_json:
            return state
        
        print("\n[Stage Organization] 验证并组织阶段...")
        
        _ci_data: dict = ci_data if ci_data else {}
        organized = self._organize_stages(merged_response, architecture_json, _ci_data)  # type: ignore[arg-type]
        
        return {
            **state,
            "merged_response": organized,
            "section_assignment_result": section_assignment_result,
            "organized_stage_details": organized_stage_details,
            "report_artifacts": report_artifacts,
        }

    def _build_section_assignment_result(
        self,
        state: Dict[str, Any],
        stage_mapping: Dict[str, Any],
        workflow_details_data: Dict[str, Any],
        script_analysis_data: Dict[str, Any],
        ci_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        assembled_data = state.get("cicd_assembled_data") or {}
        report_input_data = assembled_data.get("artifacts", {}).get("report_input_data", {})
        findings_markdown = assembled_data.get("artifacts", {}).get("findings_markdown", "")
        merged_response = report_input_data.get("merged_response") or state.get("merged_response", "")
        appendix_markdown = self._build_appendix_markdown(report_input_data, merged_response)
        workflow_entries = workflow_details_data.get("workflow_entries", {}) or {}
        workflow_to_stage = stage_mapping.get("workflow_to_stage", {}) or {}

        workflow_assignments = []
        section_blocks = {
            "overview": [{"type": "markdown", "slot": "overview", "value": report_input_data.get("overview", "")}],
            "architecture": [
                {"type": "markdown", "slot": "architecture_diagram", "value": report_input_data.get("architecture_diagram", "")},
                {"type": "json", "slot": "architecture_json", "value": state.get("architecture_json", {}) or assembled_data.get("artifacts", {}).get("architecture_json", {})},
            ],
            "stage_details": [],
            "scripts": [
                {"type": "markdown", "slot": "scripts_section", "value": self._resolve_scripts_section(state, script_analysis_data)},
                {"type": "list", "slot": "key_config_entries", "value": script_analysis_data.get("key_config_entries", [])},
            ],
            "findings": [{"type": "markdown", "slot": "findings", "value": findings_markdown}],
            "appendix": [{"type": "markdown", "slot": "appendix", "value": appendix_markdown}],
        }

        for stage in stage_mapping.get("stages", []) or []:
            stage_id = stage.get("stage_id", "")
            stage_name = stage.get("stage_name", "")
            stage_workflows = []
            for workflow_id in stage.get("workflow_ids", []) or []:
                detail = workflow_entries.get(workflow_id)
                if not detail:
                    # 从 ci_data 生成最小占位内容，避免 workflow 被静默跳过
                    wf_data = ci_data.get("workflows", {}).get(workflow_id, {})
                    if not wf_data:
                        continue
                    triggers = wf_data.get("triggers", [])
                    jobs = wf_data.get("jobs", {}) if isinstance(wf_data.get("jobs"), dict) else {}
                    trigger_str = "\n  ".join(f"{t}:" for t in triggers) if triggers else "workflow_dispatch:"
                    jobs_rows = "\n".join(
                        f"| {i} | {jname} | {(jdata or {}).get('runs_on', '-') if isinstance(jdata, dict) else '-'} | - |"
                        for i, (jname, jdata) in enumerate(jobs.items(), 1)
                    ) if jobs else "| - | - | - | - |"
                    detail = {
                        "workflow_id": workflow_id,
                        "header": f"#### {workflow_id}",
                        "numbering": "",
                        "detail_markdown": (
                            f"#### {workflow_id}\n\n"
                            f"**目的**: 待补充分析\n\n"
                            f"**触发条件**:\n```yaml\non:\n  {trigger_str}\n```\n\n"
                            f"**包含的Job**（共{len(jobs)}个）:\n"
                            f"| 序号 | Job名称 | 运行环境 | 目的 |\n|-----|---------|---------|------|\n"
                            f"{jobs_rows}\n"
                        ),
                        "observed_stage": "",
                    }
                assignment = {
                    "workflow_id": workflow_id,
                    "section_id": "stage_details",
                    "stage_id": stage_id,
                    "stage_name": stage_name,
                    "heading": detail.get("header", ""),
                    "numbering": detail.get("numbering", ""),
                    "detail_markdown": detail.get("detail_markdown", ""),
                    "observed_stage": detail.get("observed_stage", ""),
                    "source_batch_type": "workflow_detail",
                    "workflow_data": ci_data.get("workflows", {}).get(workflow_id, {}),
                }
                workflow_assignments.append(assignment)
                stage_workflows.append(assignment)
            section_blocks["stage_details"].append(
                {
                    "type": "stage_group",
                    "slot": "stage_workflows",
                    "stage_id": stage_id,
                    "stage_name": stage_name,
                    "description": stage.get("description", ""),
                    "workflows": stage_workflows,
                }
            )

        empty_state_sections = []
        if not script_analysis_data.get("scripts_present"):
            empty_state_sections.append({"section_id": "scripts", "reason": "no_scripts_detected"})

        return {
            "schema_version": "v1",
            "workflow_assignments": workflow_assignments,
            "script_assignments": section_blocks["scripts"],
            "section_blocks": section_blocks,
            "empty_state_sections": empty_state_sections,
            "diagnostics": [],
        }

    def _resolve_scripts_section(self, state: Dict[str, Any], script_analysis_data: Dict[str, Any]) -> str:
        """获取脚本目录索引内容，并用 LLM Tool Use 精简关键配置详细分析。

        有 LLM 时：Tool Use 模式，LLM 按需读取条目，智能筛选去重后输出。
        无 LLM 时：回退到原有逻辑，直接拼接。
        """
        scripts_section = script_analysis_data.get("scripts_section_markdown", "")
        key_config_detailed = script_analysis_data.get("key_config_detailed_analysis", "")
        _placeholder = "未检测到独立脚本文件"

        if not scripts_section or _placeholder in scripts_section:
            ci_data_path = state.get("ci_data_path", "")
            if ci_data_path:
                try:
                    from evaluator.agents.cicd.result_merging_agent import ResultMergingAgent as _RM
                    _merger = _RM()
                    key_configs = script_analysis_data.get("key_config_entries", [])
                    key_config_section = _merger._generate_key_config_section(key_configs) if key_configs else ""
                    generated = _merger._generate_scripts_section(ci_data_path, key_config_section)
                    if generated:
                        scripts_section = generated
                except Exception:
                    pass

        consolidated = self._consolidate_scripts_with_llm(state, script_analysis_data)
        print(f"  [StageOrg] 脚本章节输出: scripts_section={len(scripts_section)}字符, consolidated={len(consolidated)}字符")

        if scripts_section and consolidated:
            return scripts_section.rstrip() + "\n\n" + consolidated
        if consolidated:
            return consolidated
        if key_config_detailed and scripts_section:
            return scripts_section.rstrip() + "\n\n" + key_config_detailed
        return scripts_section or ""

    def _consolidate_scripts_with_llm(
        self,
        state: Dict[str, Any],
        script_analysis_data: Dict[str, Any],
    ) -> str:
        """用 LLM Tool Use 精简关键配置详细分析章节。

        无 LLM 时回退：直接拼接关键配置表格 + 脚本调用关系 + 优化建议。
        """
        key_config_detailed = script_analysis_data.get("key_config_detailed_analysis", "")
        call_relation_subsections = script_analysis_data.get("call_relation_subsections", [])
        optimization_subsections = script_analysis_data.get("optimization_subsections", [])
        workflow_details_data = state.get("workflow_details_data") or {}

        # 诊断日志
        cr_total = sum(len(s) for s in call_relation_subsections)
        op_total = sum(len(s) for s in optimization_subsections)
        print(f"  [StageOrg] 脚本章节输入: key_config_detailed={len(key_config_detailed)}字符, "
              f"call_relations={len(call_relation_subsections)}批次/{cr_total}字符, "
              f"optimizations={len(optimization_subsections)}批次/{op_total}字符")

        # 解析关键配置表格为结构化条目列表
        config_entries = self._parse_config_entries(key_config_detailed)

        total_entries = len(config_entries)
        total_batches = max(len(call_relation_subsections), len(optimization_subsections))

        if not self.llm:
            # 无 LLM：直接拼接
            parts = []
            if key_config_detailed:
                parts.append(key_config_detailed)
            if call_relation_subsections:
                parts.append("### 脚本调用关系\n\n" + "\n\n".join(call_relation_subsections))
            if optimization_subsections:
                parts.append("### 配置优化建议\n\n" + "\n\n".join(optimization_subsections))
            return "\n\n".join(parts)

        if not config_entries and not call_relation_subsections and not optimization_subsections:
            return key_config_detailed

        try:
            from evaluator.skills.ci_analyzer.cicd_scripts_tools import CICDScriptsToolkit

            toolkit = CICDScriptsToolkit(
                workflow_details_data=workflow_details_data,
                config_entries=config_entries,
                call_relation_subsections=call_relation_subsections,
                optimization_subsections=optimization_subsections,
            )
            tools = toolkit.get_tools()

            system_prompt = (
                "你是一个 CI/CD 架构报告整理专家。"
                "你的任务是整理[关键配置详细分析]章节，使其简洁、无重复、有价值。\n\n"
                "工作流程（必须按序执行）：\n"
                "1. 调用 get_analyzed_scripts()，了解哪些脚本已在前文深度分析过\n"
                "2. 分批调用 read_key_config_entries()，读取所有配置条目，判断哪些值得保留\n"
                "3. 调用所有批次的 read_call_relations()，合并去重\n"
                "4. 调用所有批次的 read_optimizations()，合并去重\n"
                "5. 输出整理后的内容\n\n"
                "筛选关键配置表格的判断原则：\n"
                "- 删除：已在前文分析过的脚本（get_analyzed_scripts 返回的列表）\n"
                "- 删除：通用工具库（utils.py、__init__.py、conftest.py）\n"
                "- 删除：纯文档文件（README.md）\n"
                "- 保留：核心配置文件（.json、.yaml、.toml、.ini）\n"
                "- 保留：Jenkins/Groovy 流水线脚本\n"
                "- 保留：关键的构建/部署/发布脚本\n"
                "- 自行判断：测试文件——如果展示了独特的测试策略、复杂的配置矩阵、"
                "关键的集成测试入口，则保留；如果只是普通的单元测试，则省略\n"
                "- 最多保留 30 条，按重要性排序\n\n"
                "合并脚本调用关系：去掉重复的调用路径，按层级组织\n"
                "合并配置优化建议：去掉内容相同的建议，重新编号，最多保留 15 条"
            )

            prompt = (
                f"# 关键配置详细分析整理任务\n\n"
                f"## 数据概况\n"
                f"- 关键配置表格：共 {total_entries} 条条目\n"
                f"- 脚本调用关系：共 {len(call_relation_subsections)} 个批次\n"
                f"- 配置优化建议：共 {len(optimization_subsections)} 个批次\n\n"
                "请按工作流程整理，输出一份简洁的[关键配置详细分析]。\n\n"
                "## 输出格式（严格遵守）\n\n"
                "| 配置文件 | 作用 | 规模 |\n"
                "|------|------|------|\n"
                "...（表格内容）\n\n"
                "### 脚本调用关系\n\n"
                "...\n\n"
                "### 配置优化建议\n\n"
                "1. ...\n\n"
                "直接输出 Markdown，不要添加任何解释性文字。"
            )

            response, tool_call_history = self.llm.chat_with_tools_limited(
                initial_prompt=prompt,
                tools=tools,
                system_prompt=system_prompt,
                max_iterations=20,
                timeout=300,
            )
            print(f"  [StageOrg] 脚本章节 LLM 精简完成（工具调用 {len(tool_call_history)} 次，{len(response)} 字符）")
            # 诊断：检查输出是否包含调用关系和优化建议
            has_cr = '调用关系' in response
            has_op = '优化建议' in response
            print(f"  [StageOrg] LLM 输出包含: 调用关系={has_cr}, 优化建议={has_op}")
            result = response.strip()
            if result and '关键配置详细分析' not in result.split('\n', 3)[0]:
                result = "## 关键配置详细分析\n\n" + result
            return result

        except Exception:
            import traceback
            print("  [StageOrg] 脚本章节 LLM 精简失败，回退到直接拼接:")
            traceback.print_exc()
            parts = []
            if key_config_detailed:
                parts.append(key_config_detailed)
            if call_relation_subsections:
                parts.append("### 脚本调用关系\n\n" + "\n\n".join(call_relation_subsections))
            if optimization_subsections:
                parts.append("### 配置优化建议\n\n" + "\n\n".join(optimization_subsections))
            return "\n\n".join(parts)

    def _parse_config_entries(self, key_config_detailed: str) -> list:
        """从关键配置详细分析的 Markdown 表格中解析出结构化条目列表。"""
        entries = []
        if not key_config_detailed:
            return entries
        for line in key_config_detailed.split('\n'):
            if not line.startswith('|'):
                continue
            cols = [c.strip().strip('`') for c in line.split('|') if c.strip()]
            if len(cols) < 2:
                continue
            # 跳过表头行和分隔行
            if cols[0] in ('配置文件', '---', '------') or cols[0].startswith('---'):
                continue
            entry = {"name": cols[0]}
            if len(cols) >= 2:
                entry["description"] = cols[1]
            if len(cols) >= 3:
                entry["scale"] = cols[2]
            entries.append(entry)
        return entries

    def _build_appendix_markdown(self, report_input_data: Dict[str, Any], merged_response: str) -> str:
        call_tree = (report_input_data.get("call_tree") or "").strip()
        if call_tree:
            normalized = call_tree
            if normalized.startswith("## "):
                normalized = normalized.split("\n", 1)[1] if "\n" in normalized else ""
            normalized = normalized.strip()
            if normalized:
                return normalized

        appendix_section = self._extract_section_by_lines(merged_response, "附录")
        if not appendix_section:
            return ""

        appendix_lines = appendix_section.splitlines()
        if appendix_lines and appendix_lines[0].startswith("## "):
            appendix_lines = appendix_lines[1:]
        return "\n".join(appendix_lines).strip()

    def _build_organized_stage_details(
        self,
        stage_mapping: Dict[str, Any],
        section_assignment_result: Dict[str, Any],
        ci_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        workflow_assignments = section_assignment_result.get("workflow_assignments", []) or []
        workflow_to_stage = stage_mapping.get("workflow_to_stage", {}) or {}
        stages = []

        for stage in stage_mapping.get("stages", []) or []:
            stage_id = stage.get("stage_id", "")
            mapped_workflows = [
                {
                    "workflow_id": assignment.get("workflow_id", ""),
                    "authoritative_stage_id": stage_id,
                    "authoritative_stage_name": stage.get("stage_name", ""),
                    "observed_stage": assignment.get("observed_stage", ""),
                    "detail_markdown": assignment.get("detail_markdown", ""),
                    "numbering": assignment.get("numbering", ""),
                }
                for assignment in workflow_assignments
                if assignment.get("stage_id") == stage_id
            ]
            stages.append(
                {
                    "stage_id": stage_id,
                    "stage_name": stage.get("stage_name", ""),
                    "description": stage.get("description", ""),
                    "workflows": mapped_workflows,
                }
            )

        unassigned = []
        for wf_name in ci_data.get("workflows", {}).keys():
            if wf_name not in workflow_to_stage:
                detail = next((assignment for assignment in workflow_assignments if assignment.get("workflow_id") == wf_name), None)
                if not detail:
                    continue
                unassigned.append(
                    {
                        "workflow_id": wf_name,
                        "authoritative_stage_id": "unassigned",
                        "authoritative_stage_name": "其他",
                        "observed_stage": detail.get("observed_stage", ""),
                        "detail_markdown": detail.get("detail_markdown", ""),
                        "numbering": detail.get("numbering", ""),
                    }
                )

        if unassigned:
            stages.append(
                {
                    "stage_id": "unassigned",
                    "stage_name": "其他",
                    "description": "未能从权威阶段映射中匹配的工作流",
                    "workflows": unassigned,
                }
            )

        return {
            "schema_version": "v1",
            "authoritative_source": "cicd_stage_mapping_data",
            "stages": stages,
        }

    def _build_report_artifacts(
        self,
        state: Dict[str, Any],
        section_assignment_result: Dict[str, Any],
        organized_stage_details: Dict[str, Any],
        script_analysis_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        report_contract = state.get("report_contract") or {}
        sections = []
        for section in report_contract.get("sections", []):
            section_id = section.get("section_id")
            content_blocks = section_assignment_result.get("section_blocks", {}).get(section_id, [])
            if section_id == "stage_details":
                content_blocks = [{"type": "structured_stage_details", "slot": "stages", "value": organized_stage_details.get("stages", [])}]

            sections.append(
                {
                    **section,
                    "content_blocks": content_blocks,
                    "completeness_status": "complete" if any(block.get("value") for block in content_blocks) else "missing",
                }
            )

        return {
            "report_version": "v1",
            "sections": sections,
        }
    
    def _organize_stages(
        self,
        llm_response: str,
        architecture_data: dict,
        ci_data: Optional[dict]
    ) -> str:
        """验证并重新组织阶段"""
        try:
            validation = self._validate_stage_organization(llm_response, architecture_data)
            
            if validation["valid"]:
                print("  [OK] 阶段划分检视通过")
                return llm_response
            
            print("  [WARN] 阶段划分检视发现问题:")
            if validation.get("missing_stages"):
                print(f"    - 缺失阶段: {validation['missing_stages']}")
            print(f"    - 工作流覆盖率: {validation.get('workflow_coverage', 0):.1%}")
            
            if validation.get("workflow_coverage", 0) < 0.5:
                print("  [WARN] 工作流覆盖率过低，跳过自动重新组织")
                return llm_response
            
            try:
                reorganized = self._reorganize_by_architecture(llm_response, architecture_data, ci_data or {})
                
                re_validation = self._validate_stage_organization(reorganized, architecture_data)
                if re_validation["valid"] or re_validation.get("workflow_coverage", 0) > validation.get("workflow_coverage", 0):
                    print("  [OK] 阶段重新组织成功")
                    return reorganized
                else:
                    print("  [WARN] 代码重新组织效果不佳，保持原报告")
                    return llm_response
            except Exception as e:
                print(f"  [WARN] 阶段重新组织失败: {e}，保持原报告")
                return llm_response
        except Exception as e:
            print(f"  [WARN] 阶段组织异常: {e}")
            return llm_response
    
    def _validate_stage_organization(
        self,
        llm_response: str,
        architecture_data: dict
    ) -> Dict[str, Any]:
        """验证阶段划分是否与架构图匹配
        
        Args:
            llm_response: LLM 响应内容
            architecture_data: 架构图 JSON 数据
        
        Returns:
            {
                "valid": bool,
                "expected_stages": List[str],
                "found_stages": List[str],
                "missing_stages": List[str],
                "workflow_coverage": float
            }
        """
        layers = architecture_data.get("layers", [])
        expected_stages = [layer.get("name", "") for layer in layers]
        
        found_stages = re.findall(r'^##\s+(.+?)\s*$', llm_response, re.MULTILINE)
        
        missing_stages = []
        for stage in expected_stages:
            if not any(stage in found for found in found_stages):
                missing_stages.append(stage)
        
        expected_workflows = set()
        for layer in layers:
            for node in layer.get("nodes", []):
                label = node.get("label", "")
                if label.endswith(".yml"):
                    expected_workflows.add(label)
        
        found_workflows = set(re.findall(r'####\s+\d+\.\d+\s+([\w-]+\.yml)', llm_response))
        coverage = len(found_workflows & expected_workflows) / len(expected_workflows) if expected_workflows else 0
        
        return {
            "valid": len(missing_stages) == 0 and coverage >= 0.8,
            "expected_stages": expected_stages,
            "found_stages": list(found_stages),
            "missing_stages": missing_stages,
            "workflow_coverage": coverage
        }
    
    def _extract_section_by_lines(self, content: str, title_pattern: str) -> str:
        """使用行解析提取章节，不依赖正则
        
        Args:
            content: Markdown 内容
            title_pattern: 标题模式，如 "项目概述" 或 "架构图"
        
        Returns:
            提取的章节内容（包含标题）
        """
        lines = content.split('\n')
        result = []
        in_section = False
        
        for i, line in enumerate(lines):
            if line.startswith('## ') and title_pattern in line:
                in_section = True
                result.append(line)
                continue
            
            if in_section and line.startswith('## '):
                break
            
            if in_section:
                result.append(line)
        
        return '\n'.join(result)
    
    def _is_workflow_short_name(self, label: str, ci_data: dict) -> bool:
        """判断是否是 workflow 简短名称
        
        如 'two-stage-linux' 是 'workflow-dispatch-two-stage-linux.yml' 的简短名称
        """
        return self._get_full_workflow_name(label, ci_data) is not None
    
    def _get_full_workflow_name(self, short_name: str, ci_data: dict) -> Optional[str]:
        """获取完整 workflow 名称
        
        支持多种简短名称格式：
        1. 直接匹配: 'build-rapids' -> 'build-rapids.yml'
        2. 去掉前缀: 'two-stage-linux' -> 'workflow-dispatch-two-stage-linux.yml'
        3. 带 .yml: 'build-rapids.yml' -> 'build-rapids.yml'
        """
        workflows = ci_data.get("workflows", {})
        
        # 如果已经是完整名称
        if short_name in workflows:
            return short_name
        
        # 尝试添加 .yml
        if short_name.endswith(".yml") or short_name.endswith(".yaml"):
            pass
        else:
            yml_name = f"{short_name}.yml"
            if yml_name in workflows:
                return yml_name
        
        # 尝试去掉常见前缀
        prefixes_to_try = [
            "workflow-dispatch-",
            "ci-workflow-",
            "workflow-",
        ]
        for prefix in prefixes_to_try:
            full_name = f"{prefix}{short_name}.yml"
            if full_name in workflows:
                return full_name
        
        # 尝试从完整名称去掉后缀来匹配
        for wf_name in workflows:
            # 去掉 .yml
            name_without_ext = wf_name.replace(".yml", "").replace(".yaml", "")
            if short_name == name_without_ext:
                return wf_name
            # 去掉前缀
            for prefix in prefixes_to_try:
                if name_without_ext.startswith(prefix):
                    short = name_without_ext[len(prefix):]
                    if short_name == short:
                        return wf_name
        
        return None
    
    def _extract_all_workflow_details(self, llm_response: str) -> Dict[str, str]:
        """提取所有 workflow 详细描述
        
        支持多种格式：
        1. #### 数字.数字 workflow-name.yml
        2. #### workflow-name.yml
        3. ### workflow-name.yml
        """
        workflow_details = {}
        
        patterns = [
            r'(####\s+\d+\.\d+\s+(.+?)\s*\n)([\s\S]*?)(?=\n####\s+\d+\.\d+\s+|<!-- ARCHITECTURE_JSON|\n##\s+)',
            r'(####\s+([\w-]+\.yml)\s*\n)([\s\S]*?)(?=\n####\s+[\w-]+\.yml|<!-- ARCHITECTURE_JSON|\n##\s+)',
            r'(###\s+([\w-]+\.yml)\s*\n)([\s\S]*?)(?=\n###\s+[\w-]+\.yml|<!-- ARCHITECTURE_JSON|\n##\s+)',
        ]
        
        for pattern in patterns:
            for match in re.finditer(pattern, llm_response):
                wf_header = match.group(1)
                wf_title = match.group(2).strip()
                wf_content = match.group(3)
                
                wf_name = wf_title.strip('`"\'()[]{}')
                
                if wf_name.endswith('.yml') or wf_name.endswith('.yaml'):
                    wf_content = re.sub(r'^##\s+阶段[^：:\n]+[：:].*?\n', '', wf_content, flags=re.MULTILINE)
                    wf_content = wf_content.strip()
                    if wf_name not in workflow_details:
                        workflow_details[wf_name] = f"{wf_header}{wf_content}"
        
        return workflow_details
    
    def _clean_batch_markers(self, content: str) -> str:
        """清理批次标记和批次标题"""
        content = re.sub(
            r'#\s*CI/CD\s+架构分析.*?批次.*?\d+/\d+.*?\n---\n?',
            '',
            content,
            flags=re.IGNORECASE | re.DOTALL
        )
        content = re.sub(
            r'本批次涵盖了.*?(?=\n---\n)',
            '',
            content,
            flags=re.DOTALL
        )
        return content
    
    def _reorganize_by_architecture(
        self,
        llm_response: str,
        architecture_data: dict,
        ci_data: dict
    ) -> str:
        """根据架构图重新组织阶段"""
        layers = architecture_data.get("layers", [])
        if not layers:
            return llm_response
        
        # 1. 从 Round 2 表格提取阶段说明（权威来源）
        stage_descriptions = self._extract_stage_descriptions_from_table(llm_response)
        
        # 2. 删除批次生成的阶段说明（可能错误）
        llm_response = self._remove_batch_stage_descriptions(llm_response)
        
        # 3. 清理批次标记
        llm_response = self._clean_batch_markers(llm_response)
        
        organized = []
        
        overview = self._extract_section_by_lines(llm_response, "项目概述")
        if overview:
            organized.append(overview)
        
        arch = self._extract_section_by_lines(llm_response, "架构图")
        if arch:
            organized.append(arch)
        
        stage_division = self._extract_section_by_lines(llm_response, "阶段划分")
        if stage_division:
            organized.append(stage_division)
        
        workflow_details = self._extract_all_workflow_details(llm_response)
        
        used_workflows = set()
        
        for i, layer in enumerate(layers, 1):
            layer_name = layer.get("name", f"阶段{i}")
            layer_sections = []
            layer_has_content = False
            
            trigger_info = []
            wf_in_layer = []
            
            for node in layer.get("nodes", []):
                label = node.get("label", "")
                description = node.get("description", "")
                
                if label.endswith(".yml") and label in workflow_details:
                    if label in used_workflows:
                        continue
                    wf_in_layer.append((label, workflow_details[label]))
                    used_workflows.add(label)
                elif self._is_workflow_short_name(label, ci_data):
                    full_name = self._get_full_workflow_name(label, ci_data)
                    if full_name and full_name in workflow_details:
                        if full_name in used_workflows:
                            continue
                        wf_in_layer.append((full_name, workflow_details[full_name]))
                        used_workflows.add(full_name)
                else:
                    trigger_info.append(f"### {label}\n{description}\n")
            
            if trigger_info:
                layer_sections.append(f"## {layer_name}\n")
                layer_sections.extend(trigger_info)
                layer_has_content = True
            
            if wf_in_layer:
                if not layer_has_content:
                    layer_sections.append(f"## {layer_name}\n")
                    # 在阶段章节开头插入阶段说明
                    matched_desc = self._match_stage_description(layer_name, stage_descriptions)
                    if matched_desc:
                        layer_sections.append(f"\n{matched_desc}\n")
                for j, (wf_name, content) in enumerate(wf_in_layer, 1):
                    new_num = f"{i}.{j}"
                    content = re.sub(r'####\s+\d+\.\d+', f'#### {new_num}', content, count=1)
                    layer_sections.append(f"\n{content}")
                layer_has_content = True
            
            if layer_has_content:
                organized.append("\n".join(layer_sections))
        
        all_workflows = set(ci_data.get("workflows", {}).keys())
        unassigned = all_workflows - used_workflows
        
        if unassigned:
            print(f"  [WARN] 未分配到阶段的工作流: {unassigned}")
            unassigned_section = ["\n## 其他\n"]
            unassigned_count = 0
            for wf_name in unassigned:
                if wf_name in workflow_details:
                    unassigned_count += 1
                    content = workflow_details[wf_name]
                    content = re.sub(r'####\s+\d+\.\d+', f'#### 99.{unassigned_count}', content, count=1)
                    unassigned_section.append("\n" + content)
            if unassigned_count > 0:
                organized.append("\n".join(unassigned_section))
        
        findings = self._extract_section_by_lines(llm_response, "关键发现")
        if findings:
            organized.append(findings)
        
        scripts = self._extract_section_by_lines(llm_response, "脚本目录索引")
        if scripts:
            organized.append(scripts)
        
        appendix = self._extract_section_by_lines(llm_response, "附录")
        if appendix:
            appendix_content = appendix.replace("## 附录\n", "")
            appendix_content = re.sub(r'\n##\s+脚本目录索引.*', '', appendix_content, flags=re.DOTALL)
            appendix_content = re.sub(
                r'<!--\s*ARCHITECTURE_JSON.*?ARCHITECTURE_JSON\s*-->',
                '',
                appendix_content,
                flags=re.DOTALL
            )
            appendix_content = re.sub(
                r'#\s*CI/CD\s+架构分析.*?批次.*?\d+/\d+.*?\n---\n?',
                '',
                appendix_content,
                flags=re.IGNORECASE | re.DOTALL
            )
            if appendix_content.strip():
                organized.append(f"## 附录\n{appendix_content.strip()}")
        
        return "\n\n".join(organized)
    
    def _match_stage_description(self, layer_name: str, stage_descriptions: Dict[str, str]) -> Optional[str]:
        """匹配层名称与阶段说明
        
        Args:
            layer_name: 层名称，如 "触发入口层"
            stage_descriptions: 从阶段表格提取的说明
        
        Returns:
            匹配的阶段说明，或 None
        """
        for stage_name, desc in stage_descriptions.items():
            # 提取阶段简称： "阶段一：触发入口" → "触发入口"
            stage_short = stage_name.split('：')[-1] if '：' in stage_name else stage_name
            # 匹配：层名称包含阶段简称，或阶段简称包含层名称（去掉"层"字）
            layer_short = layer_name.replace('层', '').strip()
            if stage_short in layer_name or layer_short in stage_short:
                return desc
        
        return None
    
    def _extract_stage_descriptions_from_table(self, llm_response: str) -> Dict[str, str]:
        """从阶段划分表格提取每个阶段的说明
        
        Returns:
            Dict[阶段名称, 阶段说明]
            例如: {"阶段一：触发入口": "主入口工作流，响应 push、定时调度等触发事件"}
        """
        descriptions = {}
        
        table_pattern = r'## 阶段划分.*?\n\n\|.*?\n\|.*?\n\|.*?\n((?:\|.*?\n)+)'
        match = re.search(table_pattern, llm_response, re.DOTALL)
        if not match:
            return descriptions
        
        table_content = match.group(1)
        
        for line in table_content.strip().split('\n'):
            if not line.startswith('|'):
                continue
            
            cells = [c.strip() for c in line.split('|')]
            if len(cells) >= 4:
                stage_name = cells[1]
                description = cells[3]
                if stage_name and description:
                    descriptions[stage_name] = description
        
        return descriptions
    
    def _remove_batch_stage_descriptions(self, content: str) -> str:
        """删除批次 prompt 生成的阶段说明
        
        批次 prompt 生成的阶段说明格式：
        ### 阶段说明
        此阶段负责xxx...
        ### 触发条件
        ...
        
        需要删除 "### 阶段说明" 到下一个 "###" 或 "####" 之间的内容
        """
        pattern = r'\n### 阶段说明\n.*?(?=\n###|\n####|\n##|\Z)'
        
        return re.sub(pattern, '', content, flags=re.DOTALL)
