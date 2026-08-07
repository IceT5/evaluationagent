# Review: fix-cicd-tooluse-supplement-missing

- **spec_id**: `fix-cicd-tooluse-supplement-missing`
- **verdict**: pass
- **blockers**: []
- **changed_files**:
  - `F:\code\evaluationagent\src\evaluator\agents\cicd\llm_invocation_agent.py`
  - `F:\code\evaluationagent\tests\test_attach_supplements.py`
- **日期**: 2026-08-04

---

## 结论

改动 = 重构 + bug fix：把 `LLMInvocationAgent.run` 内联的 Phase B 补证回挂逻辑抽成模块级共享函数 `_attach_supplements_to_workflow_details`，并接入两个调用点——其中 `LLMBatchAgent.run` 之前【完全没有】该逻辑（Phase B 补证被静默丢弃，这是本次修复的真实 bug）。新增 12 个 L1 单测，全部通过。

## CLAUDE.md 禁止事项速查表逐条对照（全清）

- **safe_run grep**：仅 `base_agent.py:272` 的 `self.run(state)`（safe_run 内合法）+ docstring；新函数是模块级 helper，无 agent 旁路。
- **无 ThreadPoolExecutor / 裸 RunnableParallel**（changed files 内无命中）。
- **未绕过 LangGraph**：纯函数在 agent `run()` 内调用。
- **未从 merged_response 反向提取**：消费 `entity_tool_outputs`（原始）→ 写 `workflow_details_data`（结构化真相源），方向正确。
- **并行节点 `**state` 展开**未变；agent 仍返回 `{**state, ...}` 超集。
- **report_contract** 未动；无新增 Agent（无需三连导出）。
- **代码复用**：正是 CLAUDE.md「代码复用优先」要求的——消除重复 + 顺手修 Batch 路径丢补证的 bug。
- **ruff**：改动前 20 errors / 改后 20 errors，新增 0（全部命中在未改动行）。

## 行为差异（改进，已被测试锁定）

旧内联在 `cleaned` 为空时仍追加「**补证内容（Tool Use）**」空段；新函数 `if not cleaned: continue` 跳过——避免空补证块。`test_cleaned_empty_skipped` 固化此行为。

## 非阻塞建议（🟢，不影响通过）

1. `LLMInvocationAgent` 路径不再打印逐 workflow 的 `[B4]` 回挂日志（函数返回 `{hit,miss,chars}` 但该调用点丢弃）；`LLMBatchAgent` 路径有聚合日志。建议旧路径也打一行聚合以保持可观测性对称。
2. `LLMInvocationAgent`（合并 legacy 路径）疑似仅在拆分前的图里接线；若已为 dead code，可后续清理（超出本次范围）。

## 阻塞问题

无 🔴 / 🟡 问题。
