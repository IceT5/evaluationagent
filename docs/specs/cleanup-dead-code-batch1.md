# 批次1：死代码清理（1a + 1c + 3）

- **type**: refactor
- **scope**: Agent（`ai_llm_invocation_agent.py` / `cicd/stage_organization_agent.py` / `cicd/report_generation_agent.py` / `ai/orchestrator.py`）+ test + docstring
- **risk**: low（全部为不可达/未引用代码，已逐行核实调用点）
- **是否触高风险模块**: 否（无 state.py / main_graph.py / base_agent.py / routes.py / storage / llm / cli / interrupt / skills）
- **needs_symmetry**: 否（删 AI 侧死代码对齐 CICD 健壮方，但 CICD 本就无此问题，非双引擎对称改动）
- **spec_id**: cleanup-dead-code-batch1

## 动机

3 处独立死代码清理，消除：维护误导、`describe()` 契约失真、「绕过 LangGraph」硬约束违反。**无功能改动**（全为不可达/未引用代码），无用户可见影响。

---

## 改动清单

### 1a AI batch 键名错位死代码

**文件**: `src/evaluator/agents/ai/ai_llm_invocation_agent.py`

**背景**: `AILLMBatchAgent.run` 读 `batch_outputs.get("batch_results", [])`，但 `_execute_batches` 产 `batches` 键 → 提取循环恒空 → `item_summary_cards` 恒 `[]`。真 card 由 `AIResultMergingAgent`（`ai_result_merging_agent.py:221`，正确读 `batches`）重建；图序 `orchestrator.py:149 invoke_batch->merge` 保证 merge 覆写。happy path 无影响，仅契约失真 + 死代码。

**改动**:
1. `AILLMBatchAgent.describe()`（约 :755）`outputs` 列表移除 `"ai_item_summary_cards"`
2. `run()` skip 早退分支（约 :762-766）：移除 `"ai_item_summary_cards": []`
3. `run()` 无 LLM 早退分支（约 :770-775）：移除 `"ai_item_summary_cards": []`
4. 删除约 :816-837 整段（`batch_outputs.get("batch_results")` 提取循环 + selective_batch card 合并）；移除 `item_summary_cards` 变量
5. `run()` return（约 :839-844）：移除 `"ai_item_summary_cards": item_summary_cards`

**保留**（勿删）: `_execute_batches` 本身、`ai_batch_outputs_data` 写入（AIResultMerging 的输入源）

---

### 1c CICD 死代码

**文件1**: `src/evaluator/agents/cicd/stage_organization_agent.py`（913 行）

**背景**: `run()` :81 `if organized_stage_details.get("stages"):` 早返回，`stages` 来自 `build_stage_mapping_data`（每 layer 无条件 append），真实场景恒非空 → :89-103 死分支永不执行；其下 10 个私有方法仅经死分支互调。

**改动**:
1. `run()` 约 :89-103 死分支替换为 `return state`（退化无数据场景；原 `_organize_stages` 在无 layers 时返回原文 no-op，等价）
2. 删除 10 个私有方法（grep 确认仅经死分支互调、无外部调用）：
   `_organize_stages`(500-538) / `_validate_stage_organization`(540-586) / `_is_workflow_short_name`(616-621) / `_get_full_workflow_name`(623-669) / `_extract_all_workflow_details`(671-701) / `_clean_batch_markers`(703-717) / `_reorganize_by_architecture`(719-848) / `_match_stage_description`(850-868) / `_extract_stage_descriptions_from_table`(870-897) / `_remove_batch_stage_descriptions`(899-912)
3. 删后 `ruff check` 确认无未用 import

**保留**（勿删）:
- `_extract_section_by_lines`(588-614) — 被 `_build_appendix_markdown`:397 活调用
- `__init__` / `self.llm` — 被 `_consolidate_scripts_with_llm`:269 活用
- `import re/json/Path/Optional` — `_build_*` 与 `_consolidate_*` 仍用

**文件2**: `src/evaluator/agents/cicd/report_generation_agent.py`
- 删除 `SummaryGenerationAgent` 类（236-387），保留 `ReportGenerationAgent`(9-233)

**文件3**: `tests/test_report_generation.py`
- 整文件删除（无 `test_*` 函数、pytest 不收集、仅测上述死方法、硬编码绝对路径）

**文件4**: `src/evaluator/agents/cicd_agent.py:13`
- docstring `9. SummaryGenerationAgent: 摘要生成` → `9. CICDSummaryGenerationAgent: 评分与建议`

---

### 3 删 AIOrchestrator._run_fallback

**文件**: `src/evaluator/agents/ai/orchestrator.py`

**背景**: `_run_fallback`(176-192) 是 LangGraph 不可用时的顺序降级。6 步可达性核实为不可达死代码（`create_main_graph` 在 `not HAS_LANGGRAPH` 时 `main_graph.py:125` 已返回 None，主图无法构建）。违反 CLAUDE.md「所有执行必须通过 LangGraph，禁止绕过」硬约束。CICDOrchestrator 已显式禁止 `run_sequential`（`cicd/orchestrator.py:326-336`），双引擎不对称。

**改动**:
1. 删除 `_run_fallback` 方法（176-192）
2. `run()`（168-174）改写为对齐 CICDOrchestrator 的「禁止回退」模式：
   ```python
   def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
       if not self.graph:
           errors = list(state.get("errors") or [])
           errors.append("AIOrchestrator: LangGraph 不可用，禁止回退到 run_sequential")
           return {
               **state,
               "ai_analysis_summary": {"status": "failed", "item_count": state.get("ai_item_count", 0)},
               "errors": errors,
           }
       return self.graph.invoke(state)
   ```
   （`ai_analysis_summary.status=failed` 对齐 `_fail_finalize`:239-253，避免 `_ai_finalize` 误判）

**保留**: `HAS_LANGGRAPH` import guard（`__init__`:81 / `_create_graph`:104 仍用，仅移除 `run()` 的 fallback 分支与方法体）

---

## 验证边界

- **L1**: `ruff check` + `ruff format --check`（删后确认无未用 import / 无残留引用）
- **L2**: 现有 pytest 不依赖被删代码（`tests/agents/cicd/test_cicd_agents.py` 不引用；`test_report_generation.py` 整删；grep `_organize_stages`/`_reorganize_by_architecture`/`SummaryGenerationAgent`/`_run_fallback`/`ai_item_summary_cards` 在 src/ 确认零残留）
- **L3**: safe_run grep（被删代码不涉及 safe_run 改动）；双引擎对称 audit（本项是删 AI 死代码对齐 CICD 健壮方，非对称改动，review 说明）
- **L4**: 全量黑盒门（graph.invoke + LLM mock）确认 CICD+AI 报告正常生成、AI 子图 LangGraph 不可用路径返回 failed 语义

## 文档同步（doc-sync 阶段做）

- `ARCHITECTURE.md` §3.7「被掩盖的实现 bug」段：移除已清理的 AI batch 键名错位 / CICD stage_organization 死代码 / report 死类 / cicd_report_md（后者不在本批次，保留）
- `docs/ROADMAP.md` §五 bug 表：移除已清理项
- `CHANGELOG.md`：追加一条（= commit message）

## 不做的事（明确排除，防夹带）

- selective_batch 重试 card 丢失（AIResultMerging 层，独立项，不混入）
- `intelligence_pipeline._run_sequential`（同模式 sibling，独立项）
- CICD report_contract 死字段清理（属 #7 评估范围）
- #1b SimpleToolUseMonitor 幽灵链（批次 2，触高风险，单独走）
