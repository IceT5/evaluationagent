# 批次2：幽灵链删除 + CICD retry_hint + cicd_failure_data bug 修复（合并 override 窗口）

- **type**: refactor（1b）+ feature（2-retry_hint，needs_symmetry）+ bugfix（6-adjacent）
- **scope**: `state.py` / `main_graph.py` / `routes.py`（**高风险**）+ `ai_*` / `cicd/*` agents
- **risk**: medium（触高风险，但改动明确：删字段 / 加字段 / 补清空 / 拼 prompt 文本）
- **触高风险模块**: ✅ `state.py`（删 `ai_tool_quota_per_item` + 加 `cicd_retry_hint`）、`main_graph.py`（删 quota 透传）、`routes.py`（删 quota 计算）→ **需 override**
- **needs_symmetry**: 2-retry_hint 是（CICD 对齐 AI 的 retry_hint）；1b/6-adjacent 否
- **spec_id**: batch2-override-window

## 动机

合并三项触 state.py 的改动，一次 override 窗口（60min）覆盖，省流程开销：
- **1b**：删 SimpleToolUseMonitor 幽灵能力链（零实例化 + 全链传递终点 dead）+ 顺带修 AI `max_iterations` 硬编码（对齐 CICD 读 config，修 `EVAL_BATCH_TOOL_USE_MAX_ITERATIONS` 对 AI 不生效的隐性 bug）
- **2-retry_hint**：CICD 补 retry_hint（多轮重跑带问题提示），对齐 AI；治 memory 记的「CICD multi-round blindspot」（盲重试）
- **6-adjacent**：修 `cicd_failure_data` 陈旧活跃 bug（MultiRoundCheck 通过不清空 → QualityCheck 失败后重试若卡 build_batch_input 误判 trigger_source=graph_guard/rerun_batch）

---

## 1b 删 SimpleToolUseMonitor 幽灵链 + 修 max_iterations

### ai_llm_invocation_agent.py
1. 删 `SimpleToolUseMonitor` 类（43-81）
2. `_run_single_batch_core`（:354）删 `quota_per_item` 参数 + 其在 `:318/:301/:228/:219/:147` 的逐层穿透
3. `AILLMInvocationAgent.run`（:126）+ `AILLMBatchAgent.run`（:778）删 `quota_per_item` 读取
4. **`:387` `max_iterations=15` → `config.batch_tool_use_max_iterations if HAS_CONFIG else 15`**（顺带修隐性 bug，对齐 CICD `cicd/llm_invocation_agent.py:1486-1509`）

### state.py
- `:244` 删 `ai_tool_quota_per_item` 字段

### core/routes.py（prepare_ai_retry :556-580）
- 删 `quotas=[10,7,5]`/`next_quota` 计算（:562-563）+ 返回值 `ai_tool_quota_per_item`（:579）
- **保留** `ai_reviewer_retry_count` 与 `ai_retry_hint`（被消费）

### core/graphs/main_graph.py
- `_ai_prep`（:765-786）删 `quotas`/`next_quota`（:770-771）+ `updates["ai_tool_quota_per_item"]`（:783）
- `_select_ai_output`（:521）、`_ai_finalize`（:860）删该字段行

### ai_agent.py / ai_retry_handling_agent.py
- `ai_agent.py:169` 删字段行
- `ai_retry_handling_agent.py`：删 `ai_tool_quota` 变量（:106/110）+ `:138` 打印 + `:144` 返回值 `ai_tool_quota_per_item`；**保留 `ai_retry_hint`**

---

## 2-retry_hint CICD 补 retry_hint（对齐 AI）

### state.py
- 仿 `:243 ai_retry_hint` 新增 `cicd_retry_hint: Annotated[Optional[Dict[str, Any]], keep_last]`

### cicd/retry_handling_agent.py
- `_build_retry_result` 内仿 `ai_retry_handling_agent.py:112-116`，从 `contract_check_result.issues` / `validation_result.issues` / `retry_reason` 组装 `cicd_retry_hint={previous_issues, attempt}`
- `run()` 返回加 `"cicd_retry_hint"`（requested 且未耗尽时设值，否则 None）

### cicd/llm_invocation_agent.py
- `_execute_multi_round(rounds, system_prompt, retry_hint=None)`（:1188 加参）：若 retry_hint，拼 hint_text 到 `rounds[0]` 末尾（仿 `ai:177-183`），再传 `chat_multi_round`。`LLMMultiRoundAgent.run:1838` 从 state 读 `cicd_retry_hint` 传入
- `_two_stage_batch_call_single(..., retry_hint=None)`（:1434 加参）：`:1470 chat(prompt)` 前若 retry_hint 则 `prompt+=hint_text`（仿 `ai:371-375`）。`_hybrid_batch_call:1314` / `create_task:1387` 透传；`LLMBatchAgent.run:1991` 从 state 读传 `_hybrid_batch_call`
- **hint 文本截断 `[:5]`** 防 token 挤占（对齐 AI）
- 不改 LLM 客户端签名（`chat_multi_round` / `chat` 签名不变）

---

## 6-adjacent cicd_failure_data 陈旧 bug 修复

### cicd/multi_round_check_agent.py
- 通过分支（:52-61）补 `"cicd_failure_data": {}` 清空（仿 `QualityCheck:140` 清空）
- 修 adjacent bug：MultiRoundCheck 通过不清空 `cicd_failure_data` → QualityCheck 失败后重试若卡 build_batch_input，`_build_retry_result` 的 `elif cicd_failure_data`（:153）优先于 `batch_input_incomplete`（:160），误判 `trigger_source=graph_guard`/`retry_mode=rerun_batch` 而非 `rerun_multi_round`

**注意**：本项**不做** validation_result 分键（核查 exists=false，非 bug；且触 state+main_graph 两个高风险，单独做不值）。分键留 skip。

---

## 验证边界

- **L1**：ruff（删字段/参数后确认无未用 import / 无残留引用 `ai_tool_quota_per_item`/`SimpleToolUseMonitor`/`quota_per_item`）
- **L2**：pytest（`test_cicd_agents.py` 不依赖 ai_tool_quota；确认无新失败）
- **L3**：safe_run grep（本批不涉 safe_run）；**双引擎对称 audit**（2-retry_hint 对齐 AI，L3 应通过）；状态契约（state 加/删字段，确认无消费者断链）
- **L4**：graph.invoke + LLM mock 回归（确认 retry_hint 注入不影响 happy path；cicd_failure_data 清空修复 retry 路由）

## 文档同步（doc-sync）

- `CHANGELOG.md`：追加批次2条目
- `ARCHITECTURE.md` §3.7：retry_hint 债标注已对齐 / 移除
- `docs/ROADMAP.md` §五：retry_hint 债移除、6-adjacent bug（若单列）移除；§二 Low 表「死代码清理」移除 SimpleToolUseMonitor
- `docs/handoff.md`：更新当前状态

## 不做的事（排除）

- selective_batch（CICD 补，依赖 #5 路由基座 + 需新覆盖率维度，批次 3+ 后续）
- #5 retry_entry_stage 路由（批次 3）
- validation_result 分键（skip，exists=false）
- intelligence_pipeline._run_sequential（sibling，独立）

## override 窗口

触 `state.py` / `main_graph.py` / `routes.py`，需 `python .claude/hooks/debug_override.py` 开 60min override（评审通过 + 用户确认后）。改完 `... clear`。

---

## 评审意见处理（design-reviewer 2026-08-05，有条件通过 → 已采纳）

> 评审结论：三项方向正确、契约完备、无幽灵消费者、夹带检查 PASS、override 拆分合理。以下为逐条处理（implementer 遵循本段 + 上文，本段优先）。

- **[必改1 已采纳] 1b max_iterations**：不直接写 `if HAS_CONFIG else 15`（ai_llm_invocation_agent.py 无顶层 `HAS_CONFIG`/`config`，会 NameError）。改为**抽 `_get_max_iterations()` helper**（对齐该文件现有 `_get_tool_use_timeout():37` 风格，try/except 局部导入 config）。`line 387` 改用 `self._get_max_iterations()`。
- **[必改2 已采纳] 行号偏移**：本 spec 的 file:line 为**核查时**值；批次1删 714 行后系统性偏移（约 +30）。**implementer 必须靠 grep 定位**（搜函数名/特征字符串如 `_execute_multi_round`/`_two_stage_batch_call_single`/`chat(prompt)`/`ai_tool_quota_per_item`），**勿照搬 spec 行号**。
- **[建议3 部分采纳] `_parallel_calls` 路径**：retry_hint 除注入 `_two_stage_batch_call_single`（tool-use 主路径）外，**也注入 `_parallel_calls`**（非 tool-use 降级路径，对齐 AI 全路径覆盖）。implementer grep `_parallel_calls` 定位其 prompt 构造点补注入。
- **[建议4 采纳·声明边界] Phase B**：CICD 两阶段，retry_hint **仅注入 Phase A 主输出 `chat(prompt)`**；Phase B 是围绕 Phase A 结果的 entity 级补证（`chat_with_tools_limited(initial_prompt=augment_prompt)`），不需 hint。此为设计边界（非缺口）。
- **[建议5 已采纳] doc-sync**：补 `ARCHITECTURE.md §3.3 :199`（AI 回写清单）删 `ai_tool_quota_per_item`。
- **[建议6 已采纳] 孤儿注释**：删 `ai_retry_handling_agent.py` `:104`「prepare hint and quota」+ `:109`「保持配额不变...」两条孤儿注释（连同 quota 删除）。
- **[建议7 已采纳] 6-adjacent 措辞**：触发场景改为「**MultiRoundCheck 通过后 build_batch_input 失败**」（MultiRoundCheck 通过不清 cicd_failure_data → build_batch_input context incomplete → 误判 graph_guard/rerun_batch）；非「QualityCheck 失败」（QualityCheck 自清 cicd_failure_data，不在 stale 链路关键路径）。
