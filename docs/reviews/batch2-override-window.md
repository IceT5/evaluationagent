# Review: 批次2 — 幽灵链删除 + CICD retry_hint + cicd_failure_data bug 修复

- **verdict**: pass
- **blockers**: []（无）
- **type**: refactor(1b) + feature(2-retry_hint, needs_symmetry) + bugfix(6-adjacent)
- **changed_files**: 9 src（ai_llm_invocation_agent / ai_retry_handling_agent / ai_agent / main_graph / routes / state / cicd/retry_handling_agent / cicd/llm_invocation_agent / cicd/multi_round_check_agent）
- **实施方式**：`implement-verify-review` workflow 两次空跑（implementer 未产出 src），人工派独立 Agent（general-purpose，直收 prompt + grep 定位）实施成功。

## 验证（四层全 PASS）
- **L1**: ruff 无新增（28 errors 为既有 baseline，如 route_after_review 死导入）；`_get_max_iterations()` helper 抽取正确（对齐 `_get_tool_use_timeout`，try/except import config）
- **L2**: pytest `143 passed`
- **L3**: safe_run grep 干净（仅 `base_agent.py:272 self.run`）；状态契约 OK（删 `ai_tool_quota_per_item` 无残留消费者，加 `cicd_retry_hint` 声明 keep_last）；双引擎对称（CICD retry_hint 对齐 AI 3 注入点 `[:5]` 截断）；无 ThreadPoolExecutor/RunnableParallel/绕过 LangGraph/merged_response 反提
- **L4**: 黑盒门 `3 passed`（graph.invoke + FakeLLMClient 结构契约：双引擎均产出、report_artifacts/report_contract 存在）

## 逐项确认
- **1b**：`SimpleToolUseMonitor` 全删；`ai_tool_quota_per_item` 全链 5 穿透位 + state/main_graph/routes/ai_agent/ai_retry_handling 全清；`_get_max_iterations` helper 返 `config.batch_tool_use_max_iterations if config else 15`，修 AI env var 不生效隐性 bug
- **2-retry_hint**：`_build_retry_result` 组装 `cicd_retry_hint`（per trigger_source 取 issues，含 attempt）；3 注入点镜像 AI（`_execute_multi_round` rounds[0]、`_parallel_calls`、`_two_stage_batch_call_single` Phase A）；`LLMMultiRoundAgent.run`/`LLMBatchAgent.run` 从 state 读传入
- **6-adjacent**：通过分支补清 `cicd_failure_data={}`，修 MultiRoundCheck 通过后 build_batch_input 失败误判 `retry_mode=graph_guard/rerun_batch`

## 🟡 非阻塞说明（后续批次，不阻塞本批）
- **`_cicd_prep` reviewer 外层路径未对齐**：`main_graph.py:764-779` `_ai_prep` 在 reviewer 外层重试时从 `ai_review_result.issues` 设 `ai_retry_hint`，但 `_cicd_prep:561-566` 无对应逻辑（不从 `cicd_review_result.issues` 刷 `cicd_retry_hint`）。后果：CICD reviewer 触发外层重试时 LLM 拿不到新鲜 reviewer 反馈。2-retry_hint **内层路径已对齐**，外层 reviewer 路径留后续批次（在 `_cicd_prep` 镜像 `_ai_prep:767-779`）。

## 次要样式（非问题）
- `_get_max_iterations` 捕获 `(ImportError, AttributeError)`，`_get_tool_use_timeout` 仅 `ImportError`——更防御，非缺陷
- `cicd_retry_hint` 省略 AI 的 `previous_warnings`（下游不消费，等效）
- CICD `_two_stage_batch_call_single` Phase B 仍内联读 config（未用 helper）——AI 侧 helper，CICD 可后续采纳，非阻塞

## 范围控制
9 src 文件与预期完全匹配；diff 无 `selective_batch`/`_run_sequential`/`missing_items`/分键/`#5` 夹带。

## 历史
本 review 文件曾记录第二次 workflow 空跑的 verdict=fail（implementer 未产出 src）；经人工独立 Agent 介入实施后覆盖为 pass。空跑教训已入 `docs/pitfalls.md`。
