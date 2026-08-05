# Review: fix-cicd-prep-retry-hint

- **verdict**: pass
- **blockers**: []（无）
- **changed_files**: `src/evaluator/core/graphs/main_graph.py`（`_cicd_prep` :567-578，+12 行）

## 核查
1. **改动落地 + 逻辑正确**：`_cicd_prep` reviewer 外层重试分支补设 `cicd_retry_hint = {previous_issues: issues[:5], attempt: retry_count+1}`，issue 过滤 `severity != "warning"` + `[:5]` 截断，与 `_ai_prep:779-785` 一致
2. **镜像 `_ai_prep` 对照**：`_ai_prep` 设 `{previous_issues, previous_warnings:[], attempt}`；本修复 `{previous_issues, attempt}`（省 previous_warnings）。下游 `llm_invocation_agent.py:1235/1307/1520` 与 AI 侧全只读 `previous_issues`，无一读 `previous_warnings`/`attempt`——省略安全
3. **计数器时机**：`prepare_cicd_reviewer_retry` 是纯函数（读 state 返回新 dict），返回 `cicd_reviewer_retry_count: N+1` 写 updates 后 state 仍旧值 N；fix `state.get(...)` 读 N，`attempt=N+1`，与 updates 一致，无重复递增
4. **issues 结构**：reviewer_agent 中 `cicd_review_result.issues` 与 `ai_review_result.issues` 同构（severity/message），字段访问安全
5. **禁止事项**：`_cicd_prep` 返回 updates dict（非 `**state`）；不涉 safe_run；无 ThreadPoolExecutor/RunnableParallel；`cicd_retry_hint` 在 state.py:247 已声明 keep_last

## 双引擎对齐
对齐 AI 侧（健壮一方），未另造结构，符合 CLAUDE.md「修复时对齐健壮一方」。

## 非阻塞建议（🟢）
issue 过滤 3 行与 `_ai_prep:781-785` 字面重复，可提 `_extract_non_warning_issues` helper 统一；但领域前缀差异 + 行数极少 + 当前模式已确立，提取收益有限，不阻塞。

## 验证
L1 ruff 无新错 / L2 `143 passed` / L4 `3 passed`。
