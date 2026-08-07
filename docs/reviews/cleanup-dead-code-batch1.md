# Review: cleanup-dead-code-batch1

- verdict: pass
- blockers: []
- summary: 独立 review cleanup-dead-code-batch1（1a+1c+3）。逐条对照 CLAUDE.md 禁止事项速查表全过：无裸 .run()（仅 base_agent.safe_run 内 self.run 合法调用）、无 ThreadPoolExecutor/裸 RunnableParallel、未绕过 LangGraph（第3项反而修复了一处违反：删 _run_fallback 顺序降级）、未从 merged_response 反提、report_contract 未动、无新增 Agent。

spec 全部核心声明逐一核实为真：
- 1a：_execute_batches 产 batches 键（ai_llm_invocation_agent.py:224,281），被删循环读 batch_results→恒空；真 card 由 AIResultMergingAgent:221 重建，5 个下游消费者仍正常取值。describe() outputs 同步更新。
- 1c：SummaryGenerationAgent src/ 零引用（真类是 CICDSummaryGenerationAgent）；StageOrganizationAgent 10 个私有方法无外部调用者（quality_check_agent.py:525 的 _organize_stages 是另一类）；_extract_section_by_lines 正确保留。
- 3：self.graph 在 not HAS_LANGGRAPH 时设 None（orchestrator.py:81-84），新 run() 用 if not self.graph 等价且更稳；error 路径返 ai_analysis_summary.status=failed 对齐 _fail_finalize:234，与 cicd/orchestrator.py:335 对称。

safe_run grep 净，AST 5 文件全过，被删 test 文件仅 def main():（无 test_*，pytest 不收集）。import re/Optional 删除正确（re. 全文零残留）。ruff：HEAD 15 错→现 11 错，diff 只减不增，无新错。

3 项 🟢 建议（均不阻塞）：(1) json/Path/EvaluatorState 在 stage_organization_agent.py、EvaluatorState 在 report_generation_agent.py 为预存 F401 孤儿导入（HEAD 即有，本批未引入，spec 第50行「_build_* 仍用 re/json/Path/Optional」说法不准，implementer 正确删除了 re/Optional）；(2) stage_organization.run() 在 layers+workflows 双空的退化场景不再写 section_assignment_result/organized_stage_details/report_artifacts（原死分支会写），风险极低但 spec 仅用 merged_response 论证等价；(3) AILLMBatchAgent.run() 早返 dict 仍用错键 batch_results（应为 batches），是 1a 同根因在早返路径的遗留，spec 已显式排除。

verdict: pass。死代码清理正确、范围克制、可达路径无功能回归、无 CLAUDE.md 违反。
- changed_files: []
