# Changelog - 更新日志

## 2026-08-05 — _cicd_prep reviewer 外层路径补 cicd_retry_hint（批次2 遗留修复）

> bugfix，scope: `main_graph.py`（**高风险**）。补全 2-retry_hint 双引擎对齐：reviewer 外层重试时从 `cicd_review_result.issues` 刷 `cicd_retry_hint`（镜像 `_ai_prep:775-779`）。spec `docs/specs/fix-cicd-prep-retry-hint.md`，review `docs/reviews/fix-cicd-prep-retry-hint.md`。

### 🎯 改动
- `main_graph.py` `_cicd_prep`：reviewer 外层重试分支补设 `cicd_retry_hint={previous_issues[:5], attempt}`，对齐 `_ai_prep`。修 CICD reviewer 触发外层重试时 LLM 拿不到新鲜 reviewer 反馈（盲重试）

### 🧪 验证（四层全 PASS + review pass）
- L1: ruff 无新错（1 既有 baseline）；L2: `143 passed`；L4: 黑盒门 `3 passed`
- code-reviewer: verdict=pass，0 blockers（镜像正确、计数器时机对、issues 结构一致）

## 2026-08-05 — 批次2 src 实施（独立 Agent 人工介入，1b+2-retry_hint+6-adjacent）

> refactor(1b) + feature(2-retry_hint, needs_symmetry) + bugfix(6-adjacent)，scope: `state.py`/`main_graph.py`/`routes.py`（**高风险**）+ ai/cicd agents。`implement-verify-review` workflow 两次空跑（implementer 未产出 src），**人工派独立 Agent（general-purpose，直收 prompt + grep 定位）实施成功**。spec `docs/specs/batch2-override-window.md`，review `docs/reviews/batch2-override-window.md`（verdict=pass）。

### 🎯 改动（9 src 文件，三项合并 override 窗口）
- **1b 删 SimpleToolUseMonitor 幽灵链 + 修 max_iterations**：删零实例化 `SimpleToolUseMonitor` 类 + `ai_tool_quota_per_item` 全链（~10 处）；抽 `_get_max_iterations()` helper（对齐 `_get_tool_use_timeout`），修 AI `max_iterations` 硬编码 15（现读 `config.batch_tool_use_max_iterations`，env var 对 AI 生效）
- **2-retry_hint CICD 补 retry_hint**（对齐 AI）：`state` 加 `cicd_retry_hint`；`cicd/retry_handling_agent` 组装 `{previous_issues, attempt}`；`cicd/llm_invocation` 注入（`_execute_multi_round` rounds[0] + `_parallel_calls` + `_two_stage_batch_call_single` Phase A，`[:5]` 截断）。治 CICD multi-round blindspot（盲重试）
- **6-adjacent cicd_failure_data 陈旧 bug 修复**：`multi_round_check` 通过分支补清 `cicd_failure_data={}`，修 MultiRoundCheck 通过后 build_batch_input 失败误判 `retry_mode=graph_guard/rerun_batch`

### 🧪 验证（四层全 PASS + review pass）
- L1: ruff 无新增（28 errors 既有 baseline）；`_get_max_iterations` helper 正确
- L2: pytest `143 passed`
- L3: `safe_run` grep 干净（仅 `base_agent.py:272 self.run`）；状态契约 OK；双引擎对称（CICD retry_hint 对齐 AI 3 注入点）
- L4: 黑盒门 `3 passed`（graph.invoke + FakeLLMClient 结构契约）
- code-reviewer: verdict=pass，0 blockers

### 🟡 非阻塞（后续批次）
- `_cicd_prep` 未从 `cicd_review_result.issues` 刷 `cicd_retry_hint`（reviewer 外层重试路径，对齐 `_ai_prep` 不完整）——内层路径已对齐，外层留后续

### 📌 附带（workflow 空跑教训）
- pitfalls 新增：`implement-verify-review` workflow 在 implementer 空跑时仍 fan-out verify→review→doc-sync（本次人工介入绕过；workflow 应在 implementer 返回后断言 src diff 非空，空则 abort 回人工）

## 2026-08-05 — commit 产出契约门（hook 基建）+ 测试修复 + L1 收窄

> 治理/基建，scope: `.claude/hooks/guard_contract.py`（新）+ `.claude/settings.json` + `.claude/skills/verify-eval-agent/SKILL.md` + `tests/`。**不触 `src/`**。独立 review `docs/reviews/test-fixes-contract-guard.md` verdict=pass。**本次无 Agent / 状态字段变更**——ARCHITECTURE.md / README 无需同步（CLAUDE.md「护栏」段已前瞻性描述本契约门）。

### 🛡️ 改动
- **commit 产出契约门（新 PreToolUse hook）**：`.claude/hooks/guard_contract.py`——`git commit` 命令含 `src/` 改动时强制检查 staged 中齐 `docs/specs/` + 测试证据 + `docs/reviews/`，缺则 `exit 2` 拦截；非 `git commit` / 不含 `src/` 即放行（开销极小）。在 `.claude/settings.json` 注册 matcher=Bash。给「特性交付范式」的产出落盘可追溯要求兜底，弥补 verify L4 黑盒门不经 CLI/git 层、解析与流程遵循 bug 会逃过四层验证的缺口。
- **verify-eval-agent L1 收窄**：`SKILL.md` L1 由全量 `ruff check src/` 改为「只校本次改动的 `src/**/*.py`（tracked 改动 + untracked 新增）」，与 L3 对称 audit 同口径；`changed` 为空走 vacuous-PASS。原因：`src/` 存量 baseline 噪音大，全量扫会把无关存量问题算成回归——L1 本意是「本次没引入静态问题」，不是「清理全仓历史」。
- **测试修复**（实为修先前的回归，非本批新功能）：
  - `tests/test_full_analysis.py`：删 `ArchitectureValidationAgent` import + Step 6（该 Agent 在 commit `ad7a926` 已删并入 `QualityCheckAgent`，原 import 让本文件 collection 即 `ImportError`）。`ArchitectureValidationAgent` 在 ARCHITECTURE.md / README / CLAUDE.md 已无残留引用，无需文档同步。
  - `tests/agents/cicd/test_cicd_agents.py:294`：`tmp_path/"architecture.json"` → `tmp_path/"cicd"/"architecture.json"`，对齐 `quality_check_agent.py` HEAD 实际写入路径（`cicd_dir / "architecture.json"`）。
- **顺带落盘既有基建**（先前 untracked，被 docs 引用为实证脚本/workflow 编排）：
  - `.claude/scripts/`：`export_history.py` / `export_transcripts.py` / `render_folded_preview.py` / `render_tooluse_preview.py` / `verify_retry_*.py`（4 个）。被 `docs/pitfalls.md`、`docs/specs/fix-cicd-retry-max-retries-zero.md`、`docs/specs/feature-supplement-fold.md` 引用。
  - `.claude/workflows/implement-verify-review.wf.js`：CLAUDE.md「触发确定性核心段」已引用的 workflow 编排脚本。

### 🧪 验证
- L1：本次未动 `src/`，按收窄后口径 vacuous-PASS
- L2：`pytest tests/agents/cicd/test_cicd_agents.py::TestQualityCheckAgent::test_run_persists_architecture_json` PASSED；`python -c "import tests.test_full_analysis"` OK（无 ImportError）
- L3：`safe_run` grep 干净（仅 `base_agent.py:272 self.run(state)` safe_run 内部合法 + main_graph.py docstring 文字）；状态契约 OK；本批不触双引擎对称
- L4：本批无 `src/` 改动，黑盒门 N/A
- 独立 review：`docs/reviews/test-fixes-contract-guard.md` verdict=pass，0 blockers

### 📌 落盘但未实施（防误判为已完成）
- `docs/specs/batch2-override-window.md`：**批次2 规划 spec**（1b 删 `SimpleToolUseMonitor` 幽灵链 + 2-retry_hint CICD 对齐 AI + 6-adjacent `cicd_failure_data` 陈旧 bug），合并三项触 `state.py`/`main_graph.py`/`routes.py` 改动到一个 override 窗口。**本批仅落盘 spec + 评审意见处理，未实施任何 src/ 改动**——实施是下一独立 commit（需 `python .claude/hooks/debug_override.py` 开 60min override 窗口）。

### 🟢 review 非阻塞建议（不在本批处理，留作后续）
- `.claude/.debug-override`（debug_override.py 的 TTL 令牌）未在 `.gitignore`，有误提交风险——建议加入。
- `guard_contract.py:47` `"test" in f.lower()` 过宽（会匹配 `protest.md` / `latest.md` 等）——建议收紧为 `f.startswith("tests/")` 或 `test_*.py`/`*_test.py` 正则。
- `guard_contract.py` 仅识别命令字面子串 `"git commit"`，`gh` / 别名 / 其他工具提交会绕过——作护栏可接受，记一笔。

## 2026-08-05 — 批次1 死代码清理（1a + 1c + 3）

> refactor，scope: Agent（`ai_llm_invocation_agent` / `cicd/stage_organization_agent` / `cicd/report_generation_agent` / `ai/orchestrator`）+ test。**不触高风险模块**。走 feature-pipeline refactor 链（`implement-verify-review` workflow：verify 四层全 PASS + code-reviewer pass）。spec `docs/specs/cleanup-dead-code-batch1.md`，review `docs/reviews/cleanup-dead-code-batch1.md`。

### 🧹 改动（-714 行，全为不可达/未引用代码）
- **1a AI batch 键名错位死代码**：`AILLMBatchAgent` 读 `batch_results` 但 `_execute_batches` 产 `batches` → 提取循环恒空、`ai_item_summary_cards` 恒 `[]`。删死代码提取循环 + selective_batch card 合并；`describe()` outputs 移除 `ai_item_summary_cards`（真 card 由 `AIResultMergingAgent` 重建）。
- **1c CICD 死代码**：删 `stage_organization_agent.py` 10 个死方法（~400 行正则重组，主路径早返回后不可达）+ `report_generation_agent.py` `SummaryGenerationAgent` 死类（~150 行）+ `tests/test_report_generation.py`（无 test_* 函数）；`cicd_agent.py:13` docstring 改 `CICDSummaryGenerationAgent`。
- **3 删 `AIOrchestrator._run_fallback`**：6 步核实不可达死代码，违反「禁止绕过 LangGraph」硬约束。`run()` 对齐 `CICDOrchestrator`「禁止回退」模式（LangGraph 不可用时返回 failed error state）。

### 🧪 验证（四层全 PASS）
- L1：ruff 净减少 lint（删死方法后 `re`/`Optional` 正确移除）；format fail 为仓内既有漂移
- L2：142 passed（1 pre-existing 失败 `test_run_persists_repaired_trigger_layer`，HEAD 即失败，与本次无关）
- L3：`safe_run` grep 干净；状态契约 OK；删 `_run_fallback` 消除一处「绕过 LangGraph」违例
- L4：`graph.invoke` 与 HEAD 字节级一致（零回归）
- 独立 review：verdict=pass，0 blockers

### 📌 不做的事（排除，防夹带）
selective_batch 重试 card 丢失（`AIResultMerging` 层，独立项）/ `intelligence_pipeline._run_sequential`（sibling）/ CICD `report_contract` 死字段（#7 范围）/ `SimpleToolUseMonitor` 幽灵链（批次 2）。

## 2026-08-04 — CICD 报告补证段折叠展示（report.html `<details>`）

> spec `docs/specs/feature-supplement-fold.md`，feature，scope `src/evaluator/agents/reporter_agent.py`。独立 review verdict=pass。

### 🎯 改动
- **背景**：fix `52c5b68` 已让 Phase B 补证全量回挂到 `detail_markdown`，但补证长（v52 pytorch 120 workflow、5-9K 字符/块）导致 HTML 报告卡片极长。
- **修复**：reporter 新增 `_render_detail_with_folded_supplement`，渲染卡片时识别 `**补证内容（Tool Use）**` 标记 split，补证段用 `<details>` 折叠（默认收起、点击展开）；复用现有 `.script-details` 同款 CSS。
- **范围**：纯渲染层（注入层 `_attach_supplements` / `_md_to_html` / Markdown 报告均不动）。回归测试 `tests/test_supplement_fold.py` 6 用例（含多标记/补证含表格代码块列表/空补证边界）。
- **效果**：v52 完整渲染 120 个补证 workflow 全折叠，卡片默认只显示静态详情 + 一行折叠 summary。

## 2026-08-04 — CICD retry max_retries=0 早耗尽修复（retry 机制失灵根因）

> spec `docs/specs/fix-cicd-retry-max-retries-zero.md`，bugfix，scope `retry_handling_agent.py` / `reviewer_agent.py` / `state.py`。独立 review verdict=pass。

### 🎯 改动
- **根因**：`state.max_retries`（`Annotated[int, keep_last]`）从未被 cli initial_state 写入 → LangGraph int channel 表现为 0；`retry_handling_agent.py` 与 `reviewer_agent.py:915` 用 `state.get("max_retries", 3)` 读到 0（dict.get 对"键存在、值=0"返回 0 不用 default）→ CICD retry 首次失败 `attempt=1 > 0` 即耗尽（"重试耗尽 (1 次)"）+ reviewer 永远 `0>=0` 强制 pass。**CICD retry 从未真正工作过**（session a27ff88e 搁置两年未解，本 session 用最小图复现闭环）。
- **修复**：两处改读 `config.max_retries if config and HAS_CONFIG else 3`（对齐 AI 侧 `ai_retry_handling_agent.py:37`）；`state.py:186` max_retries 字段加死字段警示注释防回退。
- **回归测试**：`tests/test_cicd_retry_max_retries.py`（L1 单测 + L4 图级 retry 循环），3 用例全过。

### ⚠️ 行为变化
- CICD retry 现真实消耗 `config.max_retries`=3 次配额（**覆盖率类失败 LLM 成本 ×3**），而非此前 1 次即退。属 config 预期行为，非 bug。

## 2026-08-04 — CICD Phase B Tool Use 补证未进入最终报告修复（LLMBatchAgent 丢补证）

> spec `docs/specs/fix-cicd-tooluse-supplement-missing.md`，bugfix，scope `src/evaluator/agents/cicd/llm_invocation_agent.py`。独立 review verdict=pass。

### 🎯 改动
- **根因**：CICD 拆分 `LLMInvocationAgent → (LLMMultiRoundAgent + LLMBatchAgent)` 时，子类 `LLMBatchAgent.run()`（主图实际调用节点）覆盖了父类 `run()` 但**遗漏迁移 B4 补证回挂逻辑**——Phase B tool use 产出的 `entity_tool_outputs[].incremental_markdown` 被生产却只在展示用 `merged_response` 中拼装，从未进入结构化真相源 `workflow_details_data.workflow_entries[wf].detail_markdown`，渲染端（CI_ARCHITECTURE.md / report.html）只读结构化字段，故补证在最终报告 0 命中。父类 `LLMInvocationAgent.run` 的 B4 内联逻辑虽正确，但该对象（`self.invocation`）是 `orchestrator.py:153` 的孤儿、从未 `add_node`，`run()` 永不执行——属拆分时的回归 bug。
- **修复**：抽出模块级共享函数 `_attach_supplements_to_workflow_details(wdd, batch_responses)`（与 `_clean_incremental_markdown` / `_extract_batch_workflow_details` 同位，CICD 专属，不放 utils，复用既有清洗函数），遍历**原始** `batch_responses`（含 `entity_tool_outputs`，非已剥离的 `cicd_batch_outputs_data`），按 `name` 匹配 `workflow_entries` 追加「**补证内容（Tool Use）**」段落；接入两个调用点：
  - `LLMBatchAgent.run`（活跃路径，本次修复的核心）：batch 循环外、填充默认值前调用，补统计日志（命中/未命中/字符数）。
  - `LLMInvocationAgent.run`（死代码路径）：内联 B4 块替换为函数调用，消除双路径行为分歧，并保留 `test_full_analysis.py:62` 直接调 `run()` 的正确性。
- **空防御**：`batch_tool_use_enabled=false` 时 response 无 `entity_tool_outputs` 键 → `(resp.get(...) or [])` 与 `batch_responses or []` 双重兜底，不异常。
- **行为收口**：旧内联在 `cleaned` 为空时仍追加空补证块；新函数 `if not cleaned: continue` 跳过，避免空补证段（`test_cleaned_empty_skipped` 固化）。

### 🧪 验证
- L1 单测：`tests/test_attach_supplements.py` 12 例全过（name 命中 / 未匹配计 miss / entity_type≠workflow 过滤 / 空 incremental 跳过 / 无 entity_tool_outputs 键不异常 / entity_id 回退命中与 miss / cleaned 空跳过 / chars 统计 / 多 response 聚合 / None/空入参 / 不删 entry 其他字段）
- L1 静态：ruff 改动前后 errors 数不变（新增 0）
- 独立 review：`docs/reviews/fix-cicd-tooluse-supplement-missing.md` verdict=pass

### ⚠️ 行为变化
- 大体量项目（如 pytorch 142 workflow / 125 补证，~15000 行补证）的 `CI_ARCHITECTURE.md` / `report.html` workflow 章节将**显著膨胀**（此前为 0 命中）。首版恢复正确性优先；若实测报告异常大，后续在同方案内补精选/折叠。

### 🔴 不在本次范围
- 死代码清理（`self.invocation` 孤儿 / `LLMInvocationAgent.run` 标 deprecated）→ 另开 issue。
- AI 侧无对称 bug（`ai_llm_invocation_agent.py` 是 batch 级 tool use，无 entity 级补证机制）。

## 2026-07-02 — LangSmith trace 大体积上传导致 zstd OOM 进程崩溃修复

> spec `docs/specs/fix-langsmith-trace-oom.md`，bugfix，scope `src/evaluator/llm/tracing.py`（高风险 `llm/`）+ `.env.example`。独立 review verdict=issues（非阻塞，仅记录 lru_cache 导入顺序脆弱性与 docstring 论述精度建议）。

### 🎯 改动
- **根因**：大体量项目（pytorch：142 工作流 / 12217 entities / 4 路并发）+ 大 tool 返回值（`read_script_raw` 96KB 等）全序列化进 LangSmith run 的 inputs/outputs → 单批 trace body 达 2.6MB → eu 节点上传写超时 → SDK 后台 buffer 堆积 → zstd 压缩大 buffer OOM → 无 traceback 进程崩溃。
- **修复**：`src/evaluator/llm/tracing.py` 新增 `_apply_default_hide_io()`，模块 import 时（早于全局 cached client 首次创建）设 `LANGSMITH_HIDE_INPUTS/HIDE_OUTPUTS=true`，让 LangChain tracer 的全局 cached client 默认 hide io，trace 仅保留结构 + metadata，根治 buffer 堆积 OOM。
- **开关复用（代码复用优先）**：复用既有 `EVAL_TRACE_DEBUG`（原控制 base_agent run metadata 详细度），语义扩展为"详细 trace 总开关"——关：metadata 精简 + io hidden；开：metadata 详细 + io 可见。不引入新开关。
- **尊重用户显式配置**：用户已在环境显式设 `LANGSMITH_HIDE_INPUTS/OUTPUTS` 时不覆盖。
- `.env.example`：LangSmith 段补 hide 说明 + `EVAL_TRACE_DEBUG` 与 trace 体积关系 + 大体量项目 OOM 风险提示。

### 🧪 验证
- L2 单测：`tests/test_tracing_hide_io.py` 4 passed（默认设值 / EVAL_TRACE_DEBUG 跳过 / 尊重显式值 / 幂等）
- L1 静态：ruff 全过
- 端到端实证（真环境 langsmith 0.7.17）：开 tracing + dummy key，import 后触发全局 tracer client 构建，实测 `_hide_inputs=True` / `_hide_outputs=True`，修复在真实运行路径生效
- 独立 review：`docs/reviews/fix-langsmith-trace-oom.md` verdict=issues（非阻塞）

### ⚠️ 不影响
- base_agent metadata（19 字段可观测性保留，默认只 hide io 不 hide metadata）
- 主链路 state/retry/route、报告契约、CICD/AI 双引擎

### 🟡 lru_cache 顺序脆弱性（review 指出，已加固）
- langsmith `get_env_var` 带 `@lru_cache`：若 `HIDE_INPUTS` 在 `tracing.py` import 前被任何代码查询（缓存为 None），之后设 env 会静默失效。
- **已采纳 review 建议加固**：`_apply_default_hide_io()` 设值后调 `langsmith.utils.get_env_var.cache_clear()`（try/except 保护），使生效条件不依赖导入顺序，消除未来新增早期 env 查询静默破坏 OOM 防护的风险；docstring 同步精化。

## 2026-07-02 — /compare CLI 实测问题修复（3 bug + 默认 both + 版本前缀匹配）

> spec `docs/specs/compare-cli-fixes.md`。修 3 个活跃 bug + 体验改进。独立 review verdict=issues（1 项重要 blocker 待修：both 模式双重 `save_comparison` 导致 AI 报告孤儿，见末节）。

### 🎯 改动
- **bug#1 NameError**：`CompareAgent._run_cicd_compare` 漏取 `version_a/version_b`，配 LLM 时 `:199 get_version_dir` 抛 `name 'version_a' is not defined` 被 except 静默降级（`semantic_diff` 永远 None）。补 2 行取值修复。
- **bug#2 展示层**：`cli/app.py _handle_compare` 原展示层只渲染 CICD 顶层字段，`--type both` 终端不显示 AI 维度、`--type ai` 因 `None:.0f` 崩溃。重构为按 `analysis_type` 分支渲染，抽 `_render_cicd_compare_output` / `_render_ai_compare_output`（both 模式先将 `ai_diff` 归一化为无前缀 dict，渲染层单一入参形态，全 None 防护）。AI 渲染补齐新增/移除 Items + 配置差异段。
- **bug#3 帮助文案**：`--version-a/b` 补格式说明（`v<序号>_<时间戳>`）+ 示例；`--dim` 补合法值。
- **--type 默认 both**：省略 `--type` 由报错改为默认 `both`（带提示）。产品决策。
- **版本前缀模糊匹配**：`storage/manager.py _get_version_dir` 加前缀匹配（`v1` → `v1_<时间戳>`），精确优先保证向后兼容；用 `version_id + "_"` 前缀规避 `v1` 误撞 `v10_`；多匹配报 `Ambiguous` ValueError，不静默猜测。

### 🧪 验证
- L2 单测：22/22 通过（`test_compare_agent.py` + 新建 `tests/storage/test_version_dir_prefix.py` 6 例 + `tests/cli/test_compare_render.py` 4 例）
- L1 静态：ruff 本次未新增错误（既有 F541/F841 行号位移）
- 独立 review：`docs/reviews/compare-cli-fixes.md` verdict=issues

### ⚠️ 行为变化
- `/compare A B`（省略 `--type`）默认 `both`，不再报错；cicd-only 用户需显式 `--type cicd`
- `--version-a v1` 支持前缀简写（原仅精确匹配）

### ✅ both 模式报告孤儿（同窗口已修）
- review 指出的 both 模式双重 `save_comparison` 导致 AI 报告孤儿问题，**已在同窗口 commit `57b2aee` 修复**：`compare_agent.py` 引入 `_persist` 参数，`_run_both_compare` 两次子对比均 `_persist=False` 不落盘，合并后单次 `save_comparison`（`:505`）。详见 `docs/pitfalls.md` both 条目（已标【已修复】）。

## 2026-07-02 — AI 工程化对比对齐 CICD（/compare --type ai/both 补全）

> spec `docs/specs/ai-compare-align-cicd.md`，走完整 feature-pipeline（design-reviewer 评审 + verify 四层 + code-reviewer review pass）。

### 🎯 改动
- `CompareAgent._run_ai_compare` 由"仅集合 diff"升级为对齐 CICD 的完整对比：
  - **评分维度**（`AI_SCORE_DIMENSIONS`，5 维）：消费 `analysis_summary.scores`（0-10 制，不经 LLM 重判），生成 `DimensionResult` + 胜出判定
  - **结构健康度维度**（`AI_STRUCTURE_DIMENSION`，3 指标）：新增 `DimensionCalculator.calculate_ai_metrics`（复用度 / 关系密度 / 循环依赖数，有除零防护，循环数消费现成 `structural_features.cycles`）
  - **配置差异** `_diff_items`：同名 item 字段级 diff（type / tools / description / content / support_files）
  - **改进建议**：消费两边 `analysis_summary.recommendations` + 结构指标差距规则补充
  - **总结**：评分维度胜负统计，规则生成（不依赖 LLM）
  - **HTML**：新增独立 `_generate_ai_compare_html`（复用 CICD CSS/卡片结构，0-10 分制做 `score*10` 宽度换算），不动 CICD 的 `_generate_compare_html`（零回归）
- **bug 修复**：domains 数据源由 `ai_data.domains`（不存在）修正为 `ai/domain_mapping.json`；`_run_both_compare` 透传 AI 全套结构化字段（changed_items / dimensions / ai_summary / ai_recommendations / ai_semantic_diff）进 `comparison_result.ai_diff`
- `core/compare.py`：AI/both 模式不强转 AI 结果进 CICD 语义的 `dimensions`；评分维度走 `ai_dimensions`，配置差异走 `changed_items` / `ai_diff`
- `core/types.py` `ComparisonResult`：新增 `analysis_type` / `ai_dimensions` / `ai_diff` / `changed_items` 字段（含 `to_dict`），CICD 模式下为 None

### 🧪 验证
- L2 单测：`tests/agents/test_compare_agent.py` 11/11 通过（CICD / AI / both 三模式 + 配置差异 + 维度 + HTML）
- L1 静态：本次 diff 未新增 lint（ruff 告警均为 HEAD 已存在）
- 独立 review：`docs/reviews/ai-compare-align-cicd.md` verdict pass

### ⚠️ 行为变化
- `/compare --type ai` 输出由纯文本摘要变为完整 MD + HTML 报告（评分维度表 + 结构健康度表 + 配置差异 + 改进建议）
- `ComparisonResult` 新增 4 个可选字段，向后兼容（CICD 模式为 None / 默认值）

## 2026-07-02 — 版本目录数值序排序 + latest 解析认 copytree 实体目录（`7177c5f`）

### 🎯 改动
- **版本号字典序 bug**：`v9` > `v104`（字典序 `'9' > '1'`）导致最新版本解析错误。`storage/manager.py` 版本排序改为**数值序**（按 `v` 后的数值比较），`v9 < v104`。
- **latest 解析认 copytree 实体目录**：Windows 无原生 symlink，latest 用 `copytree` 降级复制；解析 latest 时识别 copytree 实体目录（而非只认 symlink），避免 Windows 下 latest 失效。

### 🧪 验证
- L2 单测：`tests/storage/test_version_dir_prefix.py`（前缀匹配 + 数值序）

## 2026-07-01 — LLM 工程化健壮性（tiktoken 精确计数 + 429 限流处理）

> harness 改进候选完整组 #2/#3（见 `docs/harness-improvement-candidates.md`），走完整 feature-pipeline（design-reviewer 评审 + verify 四层 + code-reviewer review）。

### 🔢 #2 token 估算换 tiktoken（修正中文项目 batch 超窗口）
- `utils/prompt_utils.py` 新增 `count_tokens(text)`：tiktoken `cl100k_base` + encoding 单例缓存 + ImportError/离线降级 `len//4`
- 实测偏差：中文 `chars//4` 低估约 58%、YAML 低估 25%、英文高估 82% → tiktoken 对中文/混合内容显著更准
- **AI 侧** `ai_prompt_generator`：`budget` 由 `BATCH_TOKEN_BUDGET*4=432000 字符`（对中文≈25 万 token，远超 13 万窗口）改为 `108000 token`；`fixed_overhead` 用 `count_tokens`（去 `*4` 抵消）
- **CICD 侧** `ci_diagram_generator._split_workflows_by_tokens`：`fixed_overhead` 用 `count_tokens(global_context)` 对齐 token 单位
- 模型：budget/overhead=token、逐项 size 保留字符近似（宁滥勿缺，不超窗口）；不动 `_estimate_prompt_tokens`/`decide_prompt_strategy`（比例计算单位误差抵消）

### 🚦 #3 429/限流处理（agent 层结构化错误分类）
- `llm/client.py` 新增 `LLMRetryableError`(status_code/retry_after/is_rate_limit) / `LLMFatalError` / `classify_llm_error(e)`
  - 429→Retryable（读 `response.headers['retry-after']`）；5xx/超时/连接→Retryable；400/401/403/404/422→Fatal（不重试）
  - 改造 `chat`/`_invoke_with_timeout`/`_invoke_with_timeout_tools`/`chat_with_tools_limited`/`chat_multi_round` 的异常处理，**在包装前分类**（原 catch-all `RuntimeError` 吞掉 openai 原始异常，agent 层拿不到 429/status_code）
  - `chat_multi_round` 维持 swallow-and-continue（仅 Fatal 中断多轮）
- 4 处退避（`cicd/_two_stage_batch_call_single`、`ai/_run_single_batch_with_retry`、`reviewer/_extract_jobs_by_llm`）改类型分类：Retryable 优先用 `retry_after`（封顶 60s），无 `retry_after` 时 429 floor 5s 防加剧限流、其他指数退避；Fatal 直接失败
- 收口 `_get_retry_delay`/`_get_llm_max_retries`（ai/cicd/reviewer 三处重复）到 `llm/client.py` 的 `get_retry_base_delay`/`get_max_retries`

### 🧪 L4 黑盒门基建（最小版）
- 新增 `tests/test_l4_blackbox.py`（13 用例）：classify 全分支 + `client.chat` 429→`LLMRetryableError` 端到端转换 + count_tokens 中文精确/fallback/split 配 token budget
- 新增 `tests/fixtures/sample_project/`（最小 workflow + CLAUDE.md，双引擎可扫描）——完整图 cassette replay 留作后续范式实测候选

### ⚠️ 行为变化
- AI batch budget 单位由字符改为 token → 中文项目不再超窗口，batch 数可能变化
- 退避由线性 `base*10*(attempt+1)` 改指数 `base*2^attempt` + 尊重 `retry_after`
- **reviewer `_extract_jobs_by_llm` 重试次数由 `config.max_retries`(3) 迁到 `config.llm_max_retries`(5)**
- 4xx(400/401/403/404/422) 不再重试，直接失败（避免对鉴权/参数错误浪费 quota）

### 🧹 #8/#9/#10 AI harness 对齐（`f4af4f1`，轻量路径）
- **#8 AI tool 超时统一**：AI tool use 超时由 `config.llm_call_timeout`(600s) 改读 `config.batch_tool_use_timeout`(300s)，与 CICD 对齐。
- **#9 删死代码**：移除 AI 遗留的 `TOOL_DEFINITIONS` dict + `_call_llm_with_tools` + `_execute_tool` 旧路径（当前激活的是 `AIToolkit` + `chat_with_tools_limited`）。
- **#10 max_attempts 配置化**：AI `max_attempts` 硬编码 2 改读 `config.max_retries`（默认 3），与 CICD 一致。

## 2026-06-30 — 开发范式接入 + 文档/工程基建

> 范式接入是项目流程基线的里程碑（feature-pipeline + 评审/实施/审查 + 高风险 hook + 活文档）。

### 🎯 改动
- **接入特性交付范式**（`12b117e`）：`feature-pipeline` skill（分流→复用→方案→评审→外部符号核对→实施文档）+ `verify-eval-agent` 四层黑盒门 + `design-reviewer`/`implementer`/`code-reviewer` 角色 + 高风险守护 hook（`guard_high_risk.py`）+ commit 产出契约门（`guard_contract.py`）
- **会话交接活文档**（`a144db0`）：新增 `docs/handoff.md`（高频更新：session 起手读 / 结束更新，只记当下状态不写长期 history）
- **文档与代码不符修正**（`c4e74a2`）：修正 README 漏 `cicd/` 子目录、ReporterAgent 虚构 `workflow_details.json` 等事实性错误
- **根目录梳理**（`5f2bbb3`）：移除临时产物、归类测试与脚本；删除 3 个已落地的历史设计文档（`a3b62cd`，一次性过程文档清理偏好）
- **Studio 指南迁移**（`80f304c`）：LangGraph Studio 指南迁 `docs/langgraph-studio-guideline.md`
- 修复 `start-langgraph.ps1` 移动到 `scripts/` 后路径失效（`d298fad`）

### 📌 定位
本日起，所有特性诉求走范式（CLAUDE.md 已沉淀为硬规则）；纯文案/配置/typo 走轻量路径。

## 2026-06-29 — CICD + AI 双引擎架构里程碑

> 本次更新跨度较大（约 3 个月、百余次提交），按功能主题归类记录关键里程碑。详细架构见 [ARCHITECTURE.md v3.0.0](./ARCHITECTURE.md)。

### 🔧 架构统一：CICD/AI 双引擎 Wrapper Sub-Graph
- 从单一 CI/CD 分析演化为 **CICD + AI 工程化分析双引擎**
- CICD 与 AI 统一为**共用骨架的**（非对称镜像） `prep → core → finalize` 包装子图，`core` 嵌入各 orchestrator 编译子图，LangGraph Studio 可展开
- 新增 `finalize` 汇聚节点，统一汇总双引擎执行状态

### 🔀 并行安全机制
- `route_after_loader` 按 `run_cicd`/`run_ai` 返回 `["cicd","ai"]` 并行触发两引擎
- 通过选择性字段提取（`_select_cicd_output`/`_select_ai_output`）+ `EvaluatorState` 全字段 `keep_last` reducer 解决并行 `InvalidUpdateError`
- 双引擎字段强制前缀隔离（`cicd_*` / `ai_*`）

### 🤖 AI 工程化分析子图（新增 13 子 Agent）
- 完整 AI 分析链路：AIDataExtraction → Planning → MultiRound(+Check) → BatchInputBuild → Batch → Merging → QualityCheck → Retry → StageOrganization → Summary → Report
- 引入 Tool Use 架构（`EVAL_BATCH_TOOL_USE_*` 配置控制），配额随重试递减
- 「阶段→域」两层结构组织，与 CICD 流水线**共用骨架**（领域逻辑不同）

### ✅ Reviewer 双检查与独立重试
- ReviewerAgent 升级为 CICD + AI 双重检查，按 policy `fix/retry/pass` 分流
- `retry` 时依据 `cicd_review_result`/`ai_review_result` 各自 `*_reviewer_retry_count<3` 独立决定重试哪个引擎
- `report_fix_apply` 两阶段契约（plan/apply）

### 📊 报告升级
- HTML 报告重构为多页签（概览 / CICD / AI / 调用关系）
- Mermaid 架构图重构（修复嵌套子图、跨平台重复节点、trigger 连线以 `ci_data` 权威重建）
- AI 报告渲染（三色卡片、雷达图/柱状图）

### 🛡️ 鲁棒性提升
- 覆盖率校验标准从 80% 提升至 100%
- `merge_errors` reducer 去重，避免错误列表重复累积
- LLM 超时配置化（`EVAL_LLM_TIMEOUT`），Tool Use 超时对齐 CICD 读取 config
- 选择性重试 + 外层保护；多轮 `len>idx` 逐轮校验，空/部分轮次不再误判通过

### 📚 文档体系重组
- `AGENTS.md` 删除，开发规范并入 `CLAUDE.md`（Claude Code 自动加载），Agent 清单迁入 `ARCHITECTURE.md`
- `ARCHITECTURE.md` 重构重写为 v3.0.0 双引擎架构
- `README.md` 同步双引擎功能、配置、输出产物

## 2026-06-01 ~ 06-25 - AI 报告优化 + CICD 对齐 AI（CHANGELOG 补录）

### 🎨 AI 报告优化（06-01~04）
- 06-01：AI 报告四色卡片重设计（spec+item / 调用关系+孤立item / 各阶段item数量 / 跨域item）；mermaid 调用关系图点击节点跳转 item
- 06-03：AI invoke 拆分（多轮 vs batch 分开）；覆盖率检查统一 100%（item/workflow）；重试只做外层保护对齐 cicd；selective_batch 语义从「只补缺失 item」演进为「缺失 batch 重试」
- 06-04：item 跨平台同名不去重（避免 batch 前误判）；reviewer 严格 100% 覆盖

### 🔀 CICD 对齐 AI（06-22~25）
- 06-22~23：item_id 重新设计（解决跨平台同名去重与计数）；孤立 item 排除 spec
- 06-24：CICD 子图对齐 AI 子图（4 问题修复）--确立「对齐健壮一方」原则（健壮方因维度而异，非固定某一引擎）
- 06-25：CICD 架构图幻觉触发器清理--丢弃 LLM 生成 trigger 边，按 ci_data 权威重建 trigger->workflow（memory `project_trigger_layer`）

## 2026-05 - AI 工程化分析从设计到实现（CHANGELOG 补录）

> 5 月是双引擎 AI 分析从设计到实现的关键期，CHANGELOG 此前整段空白。本段据 session 提问历史还原。双引擎起点见 4-19（b9d640e6）：用户要求 AI「跟cicd流程类似」，/analyze 不指定则默认并行触发。

### 🔧 Tool Use 技术路线（05-01~03）
- 05-01：tool use 模式无限循环 bug 暴露；为规避 LangSmith trace OOM 把 ci_data 从 state 移除改 ci_data_path，引发 Reviewer/Reporter 连锁功能受损（教训入 pitfalls：改 base 层/状态字段必须 grep 全部调用点）
- 05-02：技术路线回调--以 develop0429 静态 prompt 为基线，确定「静态 prompt 为主 + tool use 辅助」中间态；tool use 价值是弥补 extraction 截断，专注 batch 阶段复杂 workflow/script
- 05-03：Phase B 触发从 batch 级细化到 entity（workflow/script）级；AI 引入 tool use（弱化静态 prompt、主用 tool use、20 次配额）

### 🤖 AI 分析功能实现（05-10~16）
- 05-13：AI 分析设计文档落盘 docs/specs；reviewer/reporter 重构为 plugin 方式（公共模块提炼 defer，等 AI 稳定后再做）
- 05-14：AI 分析功能代码实现；--cicd/--ai CLI 参数；cicd_*/ai_* 命名强制前缀隔离
- 05-15：AI reviewer 补齐（初始实现遗漏）；消费对象纠正为 AI report 非 CI_ARCHITECTURE
- 05-16：四层重试逻辑统一（LLM client / 子图 check / 外层 / reviewer 各自职责与计数隔离）；统一 langchain client；AI item 独立成 batch + spec_doc 单独成批不进功能域；并行节点回写约定确立（只回写 cicd_*/ai_* + errors，不展开 **state）

### 📊 报告与 summary 对齐（05-17~21）
- 05-17：AISummary 修复；summary json 产出供 compare 消费；AI 证据路径虚构删除 + prompt 限制
- 05-18：domain_mapping.json description 改从 ai_data 获取而非 LLM 生成（解决大量空 >）；spec_doc 从功能域去除走独立章节
- 05-18~20：AI html 报告多页签对齐 cicd（概览四色统计卡 + 评分雷达图 + 按域柱状图 + mermaid 调用关系图）
- 05-20~21：CICD final summary 对齐 AI 架构（方案A）--引入 CICDSummaryGenerationAgent 后置 batch 用 tool use 读全量，省去重新设计 ai_item_summary_cards 两层结构
- 05-21：deepagent 框架迁移技术评估（LangGraph -> deepagent，纯技术角度，当前不迁移）

### 🔧 报告优化与目录扩展（05-22~30）
- 05-22：two stage 改造后恢复分批重试路径；--ai/--skip-cicd 下 CICD 路径缺失兜底系统性修复；script batch 内容 LLM 智能精简
- 05-23：LangSmith trace + LangGraph Studio 子图对齐--AI 子图所有新节点可 trace、Studio 可展开
- 05-26：cicd/ai 处理模式一致性修复（只跑单引擎也生成报告）；ai_strategy 职责拆清
- 05-28：CICD script batch 提取改用标题字样匹配替代编号匹配
- 05-29~30：.github 下 coding agent 目录（codex/cursor/claude/gemini/copilot/opencode 等）提取范围扩展

## 2026-04 — CI/CD 报告质量与可观测性攻坚（CHANGELOG 补录）

> CHANGELOG 此前从 2026-03-23 直接跳到 2026-06-29，4 月整段空白。本段据 git log（4-19 ~ 4-29 共 16 个提交）补录。4-07 ~ 4-17 为少 git 提交的**设计探索期**（详见 session-archive），核心价值在真相源契约 / HITL 拆分 / Studio 边界等决策由来，已沉淀进 2026-06-29 双引擎里程碑条目与 CLAUDE.md 约束，不逐条补提交。

### 🔧 触发层与调用关系
- `28f4770`(04-29) 修复 connections 清空 + 补全 workflow→workflow 依赖 + HTML 交互优化
- `47b1977`(04-21) 触发层连接清理 / workflow 依赖补全（详见 session 024/029）

### 📊 报告质量
- `c79d54e`(04-28) 修复报告生成中关键架构信息丢失和格式简化问题
- `0aa227b`(04-28) 修复附录提取时 fenced code block 内 `##` 被误判为章节边界
- `c6b740f`(04-28) 将 Round 5 findings 数据纳入 QualityCheck 校验范围
- `2db8c01`(04-29) 取消 weak_analysis 校验 + 强化步骤格式规范
- `db7cba8`(04-27) 修复 weak_analysis 误报，优化步骤覆盖率日志

### ⚙️ 配置与可观测性
- `524ce4e`(04-28) 增加可配置的 opencode User-Agent 注入
- `5708e97`(04-27) 增加 SSL 证书验证配置项（`EVAL_LLM_SSL_VERIFY`）
- `9f5dfd4`(04-27) 移除 LLM 配置硬编码默认值并增加 SSL 证书验证支持
- `13f2f5e`(04-27) 补充 `LLM_PROVIDER` 必填配置项到 env.example

### 🐛 稳定性
- `3e6e657`(04-27) 修复 Ctrl+C 后续命令崩溃问题（中断机制）

### 📚 流程
- `bb17a92`(04-27) 在 CLAUDE.md 增加「代码修改后必须本地提交」规范——**当前 commit 契约硬规则的由来**
- `7a23b67` / `b90dd4b`(04-19) 文档修正（ARCHITECTURE 版本表记 2.4.0 = 2026-04-19，补 11 handler / build_batch_input 节点）

## 2026-03-23

### 功能新增: 全局中断机制

#### 功能描述

支持用户在任务执行过程中通过 Ctrl+C 中断任务，包括：
- Agent 级中断：在 Agent 执行前检查并中断
- LLM 级中断：关闭 HTTP 连接，取消正在进行的 LLM 请求
- 后台任务中断：取消所有后台智能分析任务

#### 使用方式

在任务执行过程中按下 Ctrl+C 即可中断。

#### 中断后显示

- 中断原因
- 已运行时间
- 当前执行节点
- 已完成节点列表

#### 技术实现

1. **InterruptController**: 全局中断控制器（单例模式）
   - `interrupt()`: 触发中断
   - `check()`: 检查中断状态
   - `register_callback()`: 注册清理回调

2. **LLM HTTP 连接关闭**: 使用 httpx 客户端，中断时关闭连接

3. **信号处理**: 捕获 SIGINT 信号，触发中断

#### 文件改动

- 新增 `src/evaluator/core/interrupt.py`
- 修改 `src/evaluator/agents/base_agent.py`
- 修改 `src/evaluator/llm/client.py`
- 修改 `src/evaluator/cli/app.py`
- 修改 `src/evaluator/core/background.py`

### Bug 修复: ReviewerAgent 重试字段名不一致

#### 问题描述

ReviewerAgent 设置 `cicd_retry_mode`、`cicd_retry_issues`，但 CICDOrchestrator 和 RetryHandlingAgent 读取 `retry_mode`、`retry_issues`，导致重试逻辑被跳过，报告不完整时整体重新运行。

#### 修复方案

**routes.py - prepare_cicd_retry**:
- 添加 `retry_mode`、`retry_issues`、`cicd_existing_report` 字段
- 统一字段名供下游 Agent 使用

### Bug 修复: IntentParser 自然语言解析问题

#### 问题描述

1. LLM 解析失败：`'\n  "intent"'` - JSON 正则表达式无法正确匹配包含嵌套对象的 JSON
2. `_extract_project_name` 无法匹配带空格的项目名：如 "分析 cccl 项目"（中间有空格）
3. `InputAgent` 未设置 `project_url`，导致 `LoaderAgent` 验证失败

#### 修复方案

1. **intent_parser_agent.py - _parse_llm_response**:
   - 改进 JSON 提取逻辑，支持多种格式
   - 方法1: 提取 ```json ... ``` 代码块
   - 方法2: 找第一个 { 到最后一个 }

2. **intent_parser_agent.py - INTENT_PARSER_PROMPT**:
   - 简化 Prompt，要求 LLM 返回单行 JSON
   - 移除冗余说明，聚焦格式要求

3. **intent_parser_agent.py - _extract_project_name**:
   - 改进正则表达式 `r'([^\s]+)\s*项目'` 支持空格
   - 新增逻辑：查找 "项目" 前的词汇

4. **input_agent.py - _handle_local_path**:
   - 添加 `project_url: None` 字段，修复 LoaderAgent 验证失败

### Bug 修复: 统一入口点状态管理

#### 问题描述

CLI 解析意图后调用 LangGraph，但 `_handle_list`、`_handle_show`、`_handle_delete` 等方法创建的初始状态缺少必要字段，导致 IntentParserAgent 验证失败。

错误日志：
```
IntentParserAgent: 缺失输入字段 ['known_projects', 'context']
```

#### 修复方案

采用**统一入口点方案 D**：意图解析只做一次，在 LangGraph 入口处。

1. **state.py**: 添加 `known_projects` 和 `context` 字段定义
2. **intent_parser_agent.py**: 
   - 更新 `describe()` 移除 `known_projects` 和 `context` 的硬性要求
   - 更新 `run()` 检测已解析意图并跳过重复解析
3. **app.py**: 
   - `_handle_list` 添加 `known_projects`、`context`、`user_input` 字段
   - `_handle_show` 添加 `known_projects`、`context`、`user_input` 字段
   - `_handle_delete` 添加 `known_projects`、`context`、`user_input` 字段
   - `_handle_compare` (已有完整字段)
   - `_handle_analyze` (已有完整字段)

#### 执行流程

```
CLI 解析意图
    │
    ▼
_handle_*() 创建初始状态
    │
    ▼
graph.invoke(initial_state)  ← 进入 LangGraph，不是直接调用 agent
    │
    ▼
intent_parser 节点 (检测已解析则跳过)
    │
    ▼
orchestrator 节点 (统一编排)
    │
    ▼
handler 节点 (执行具体操作)
```

### 功能增强: LangSmith 可观测性改进

#### 后台任务关联 trace

- ✅ background.py 新增 `parent_run_id` 参数
- ✅ `_run_intelligence` 方法支持 trace context 传递
- ✅ main_graph.py 在提交后台任务时获取并传递 `parent_run_id`

#### 并发 LLM 调用追踪

- ✅ llm_invocation_agent.py 新增 `_parallel_calls_with_runnable` 方法
- ✅ 使用 `RunnableParallel` 替代部分 `ThreadPoolExecutor` 调用
- ✅ 保留 `_parallel_calls_with_threadpool` 作为回退方案
- 自动关联 trace，无需手动传递 `parent_run_id`

### 功能增强: 配置统一管理

#### 配置模块重构

- ✅ 重写 `src/evaluator/config.py`，新增 13 个配置项
- ✅ 更新 `.env` 文件，添加所有配置项及注释说明
- ✅ 更新 `.env.example` 文件，作为配置模板

#### 配置项列表

| 分类 | 配置项 | 环境变量 | 默认值 |
|------|--------|----------|--------|
| 重试 | `max_retries` | EVAL_MAX_RETRIES | 3 |
| | `llm_max_retries` | EVAL_LLM_MAX_RETRIES | 5 |
| | `llm_retry_base_delay` | EVAL_LLM_RETRY_DELAY | 1.0 |
| 并发 | `max_background_workers` | EVAL_MAX_WORKERS | 1 |
| | `max_llm_workers` | EVAL_LLM_WORKERS | 4 |
| | `max_concurrent_llm_calls` | EVAL_LLM_CONCURRENT | 4 |
| 超时 | `git_clone_timeout` | EVAL_GIT_TIMEOUT | 300 |
| | `llm_request_timeout` | EVAL_LLM_REQUEST_TIMEOUT | 300 |
| | `llm_call_timeout` | EVAL_LLM_TIMEOUT | 600 |
| LLM | `llm_max_tokens` | EVAL_LLM_MAX_TOKENS | 131072 |
| 报告 | `max_section_length` | EVAL_MAX_SECTION_LENGTH | 3000 |
| | `max_workflows_single` | EVAL_MAX_WORKFLOWS_SINGLE | 10 |
| | `max_workflows_batch` | EVAL_MAX_WORKFLOWS_BATCH | 10 |

#### 配置使用更新

- ✅ llm/client.py 使用 config.llm_request_timeout 和 config.llm_max_tokens
- ✅ reviewer_agent.py 使用 config.max_section_length, config.llm_call_timeout, config.max_retries, config.llm_retry_base_delay
- ✅ llm_invocation_agent.py 使用 config.llm_max_retries, config.llm_retry_base_delay
- ✅ analysis_planning_agent.py 使用 config.max_workflows_single, config.max_workflows_batch
- ✅ orchestrator_agent.py, background.py, git_ops.py 已有配置继续使用

### 问题修复: LangGraph 边定义冲突

#### 修复内容

- ✅ main_graph.py 条件边添加 `orchestrator` 作为正常完成目标
- ✅ routes.py 路由函数修改：`route_after_input`、`route_after_loader`、`route_after_cicd`、`route_after_review` 返回 `orchestrator` 而非直接跳转到下一节点
- ✅ 移除固定边定义（input → orchestrator、loader → orchestrator、cicd → orchestrator、reviewer → orchestrator）
- 业务流变化：所有 Agent 正常完成后返回 `orchestrator` 决定下一步，而非直接跳转

### 问题修复: 硬编码配置统一

#### 配置模块

- ✅ 新建 `src/evaluator/config.py` 配置模块
- ✅ 支持环境变量覆盖默认值（EVAL_MAX_RETRIES、EVAL_MAX_WORKERS 等）

#### 配置使用

- ✅ orchestrator_agent.py 使用 `config.max_retries`
- ✅ background.py 使用 `config.max_background_workers`
- ✅ git_ops.py 使用 `config.git_clone_timeout`
- ✅ llm_invocation_agent.py 使用 `config.max_concurrent_llm_calls` 和 `config.llm_call_timeout`
- ✅ reviewer_agent.py 使用 `config.max_llm_workers`

### Phase 2: 错误处理统一

#### 主图集成

- ✅ main_graph.py 添加 `error_handler` 节点
- ✅ main_graph.py 添加 `validate` 节点（StateValidationAgent）
- ✅ 为 input、loader、cicd、reviewer 节点添加错误处理条件边
- ✅ 添加 `route_error` 路由函数（retry/recover/end）
- ✅ 添加 `route_after_validate` 路由函数

#### ErrorHandlerAgent 增强

- ✅ 支持错误分类（致命错误 vs 可恢复错误）
- ✅ 新增 `_is_fatal()` 和 `_is_recoverable()` 方法
- ✅ 新增 `error_recoverable` 输出字段
- 打印错误处理日志（错误数量、策略）

#### Agent 异常捕获

- ✅ `_create_node()` 使用 `safe_run()` 替代 `run()`
- ✅ `safe_run()` 增加异常捕获逻辑
- 异常信息追加到 `errors` 字段，避免流程崩溃

### Phase 3: 状态管理优化

#### 状态转换简化

- ✅ cicd/state.py 新增 `CICD_STATE_FIELDS` 字段分组定义
- ✅ `to_cicd_state()` 使用字段分组自动映射
- ✅ `from_cicd_state()` 只复制输出字段，避免覆盖

#### 状态验证装饰器

- ✅ base_agent.py 新增 `validate_state()` 装饰器
- 在 Agent run 方法执行前验证必需字段

### Phase 1: 可观测性增强

#### Agent 追踪

- ✅ BaseAgent 添加 `@traceable()` 装饰器（`run` 和 `safe_run` 方法）
- ✅ routes.py 添加 `@traceable()` 装饰器（12 个路由函数）
- 支持 LangSmith 追踪（需设置 `LANGCHAIN_TRACING_V2=true` 环境变量）

#### LLM 回调

- ✅ LLMClient 新增 `LLMCallbackHandler` 类（继承 `BaseCallbackHandler`）
- 记录 LLM 调用开始、结束、错误事件
- 记录调用耗时和 token 使用情况

## 2026-03-22

### Phase 16.1: 响应变量语义统一

#### 语义定义

| 变量 | 语义 | 用途 |
|------|------|------|
| `llm_responses` | 原始响应列表 | 保留（每次调用的原始结果） |
| `merged_response` | 合并后最终响应 | 保留（唯一最终响应） |
| `llm_response` | ~~单次原始响应~~ | **已移除** |

#### 代码修改

- ✅ RetryHandlingAgent：输出从 `llm_response` 改为 `merged_response`
- ✅ StageOrganizationAgent：输入/输出从 `llm_response` 改为 `merged_response`
- ✅ ReportGenerationAgent：移除兼容代码，只使用 `merged_response`
- ✅ SummaryGenerationAgent：移除兼容代码，只使用 `merged_response`
- ✅ state.py：CICDState 移除 `llm_response` 字段，新增 `batch_files`、`main_rounds`、`main_system_prompt` 字段

### Phase 16: 多轮对话模式优化

#### 功能优化

- ✅ LLMClient 新增 `chat_multi_round()` 方法（支持多轮对话）
- ✅ LLMClient 新增 `_invoke_with_timeout()` 方法（带超时的 LLM 调用）
- ✅ ci_diagram_generator.py 新增 `generate_multi_round_prompts()` 函数
- ✅ ci_diagram_generator.py 新增 10 个 `_generate_round_*()` 函数（Round 0-9）
- ✅ CIAnalyzer 新增 `use_multi_round` 参数（默认启用多轮对话）
- ✅ LLMInvocationAgent 新增 `_multi_round_call()` 方法
- ✅ LLMInvocationAgent 新增 `_execute_multi_round()` 方法
- ✅ LLMInvocationAgent 新增 `_merge_multi_round_responses()` 方法
- ✅ AnalysisPlanningAgent 适配新的 prompt 策略

#### 问题解决

- 解决 prompt_main.txt 输出要求过于复杂导致 LLM 卡住的问题
- 多轮对话模式将 main 分析拆分为 10 个 rounds，每轮只输出 1 个章节
- 降低单轮输出量，从 ~15000 字符降至 ~2000 字符/轮

## 2026-03-21

### Phase 12.1: Review修复 (ses_2ef7)

#### P0 Bug 修复

- ✅ ToolSelectionAgent 删除重复 `__init__` 方法（行91-92覆盖行35-37）
- ✅ ReportGenerationAgent 添加 `super().__init__()`（修复继承问题）

### Phase 13: 工作流执行修复

#### Bug 修复

- ✅ IntentParserAgent 跳过已解析状态（CLI 命令直接设置 intent 时不再重复解析）
- ✅ validate_agent_dependencies 修复依赖匹配逻辑（支持 intent_parser ↔ IntentParserAgent）

### Phase 15: CI/CD 报告生成修复

#### Bug 修复

- ✅ QualityCheckAgent 移除 `_organize_stages` 调用（避免卡死，后续由 StageOrganizationAgent 处理）
- ✅ StageOrganizationAgent 修复字段名（使用 `merged_response` 替代 `llm_response`）
- ✅ ReportGenerationAgent 修复字段名（使用 `merged_response` 替代 `llm_response`）
- ✅ _simple_parse 调整检测顺序（意图优先于项目匹配）
- ✅ 扩展意图关键词（帮助、分析、对比、详情、删除）
- ✅ 新增 _extract_project_name 方法（从自然语言提取项目名称）
- ✅ 新增 _extract_two_projects 方法（从自然语言提取两个项目）

### Phase 12: Review P0/P1修复

#### P0 关键修复

- ✅ ToolSelectionAgent 添加 `run()` 方法（支持 LangGraph 节点）
- ✅ main.py 修复导入路径 (`evaluator.core.graphs.create_main_graph`)
- ✅ ArchitectureValidationAgent 修复状态直接修改（使用 `{**state, ...}` 模式）

#### P1 修复

- ✅ ToolSelectionAgent 添加 `super().__init__()` + 移除孤立 docstring
- ✅ IntentParserAgent 添加 `super().__init__()`
- ✅ DataExtractionAgent 添加 `super().__init__()`
- ✅ AnalysisPlanningAgent 添加 `super().__init__()`
- ✅ RetryHandlingAgent 添加 `super().__init__()`
- ✅ StageOrganizationAgent 添加 `super().__init__()`
- ✅ ReportGenerationAgent 添加 `super().__init__()`
- ✅ SummaryGenerationAgent 添加 `super().__init__()`

### Phase 11: Bug修复

#### Bug 修复

- ✅ ReviewerAgent 添加 `super().__init__()`
- ✅ ReporterAgent 添加 `super().__init__()`
- ✅ LoaderAgent 添加 `super().__init__()`
- ✅ QualityCheckAgent 添加 `super().__init__()`
- ✅ ReflectionAgent 修复变量未定义（添加 `total = len(self.history)`）
- ✅ test_agents.py 移除不存在的 `CICDAgentFacade`
- ✅ StorageManager 添加公共方法 `get_version_dir()`
- ✅ CompareAgent 使用公共方法替代私有方法

### Phase 10: Review架构修复

#### Review 问题修复

- ✅ 修复 LLMInvocationAgent 未正确继承 BaseAgent（添加 `super().__init__()`）
- ✅ CLI 移除无用导入（InputAgent/LoaderAgent）

### Phase 9: Review深度修复

#### Review 问题修复

- ✅ 修复 CICD 子Agent 循环依赖（LLMInvocationAgent 移除对 ResultMergingAgent 的直接调用）
- ✅ 修复 CompareAgent 签名错误（改为 `run(state) -> Dict`，使用 `{**state, ...}`）
- ✅ 修复 CLI 简单命令绕过 LangGraph（_handle_list/show/delete 使用 LangGraph）
- ✅ IntelligencePipeline 使用 LangGraph 编排（支持并行）
- ✅ 更新 AGENTS.md 和 ARCHITECTURE.md

### Phase 8: Review修复

#### Review问题修复

- ✅ CICDOrchestrator 继承 BaseAgent
- ✅ 新增状态转换函数 `to_cicd_state()` / `from_cicd_state()`
- ✅ CICDAgent 使用状态转换函数
- ✅ InputAgent 无状态构造
- ✅ 移除 CLI 回退机制（langgraph 是强制依赖）
- ✅ 新增 IntelligencePipeline Agent
- ✅ BackgroundTasks 使用 IntelligencePipeline
- ✅ 动态生成条件边目标
- ✅ 简化节点包装函数，使用通用 `_create_node()`
- ✅ 新增 ErrorHandlerAgent
- ✅ 新增 StateValidationAgent
- ✅ 新增 `validate_agent_dependencies()` 依赖验证
- ✅ 更新 AGENTS.md 和 ARCHITECTURE.md

### Phase 7: Agent规范化

#### 所有Agent继承BaseAgent

- ✅ DataExtractionAgent 继承 BaseAgent
- ✅ AnalysisPlanningAgent 继承 BaseAgent
- ✅ LLMInvocationAgent 继承 BaseAgent
- ✅ ResultMergingAgent 继承 BaseAgent + **修复签名** (P0)
- ✅ QualityCheckAgent 继承 BaseAgent
- ✅ RetryHandlingAgent 继承 BaseAgent + **修复状态不可变** (P0)
- ✅ ArchitectureValidationAgent 继承 BaseAgent
- ✅ StageOrganizationAgent 继承 BaseAgent + **修复状态不可变** (P0)
- ✅ ReportGenerationAgent 继承 BaseAgent
- ✅ SummaryGenerationAgent 继承 BaseAgent
- ✅ ListHandlerAgent 继承 BaseAgent
- ✅ InfoHandlerAgent 继承 BaseAgent
- ✅ DeleteHandlerAgent 继承 BaseAgent
- ✅ HelpHandlerAgent 继承 BaseAgent
- ✅ ToolSelectionAgent 继承 BaseAgent
- ✅ RecommendationAgent **移除重复__init__**
- ✅ CICDState 添加 `llm_response` 和 `cicd_analysis` 字段
- ✅ 更新 ARCHITECTURE.md (v4.2.0)

### Phase 6: CLI统一LangGraph

#### CLI使用LangGraph统一工作流

- ✅ `_handle_analyze` 使用 LangGraph 执行分析
- ✅ `_handle_compare` 使用 LangGraph 执行对比
- ✅ 保留直接调用模式作为回退
- ✅ InputAgent 继承 BaseAgent
- ✅ LoaderAgent 继承 BaseAgent
- ✅ IntentParserAgent 继承 BaseAgent
- ✅ CICDAgent 继承 BaseAgent
- ✅ ReviewerAgent 继承 BaseAgent，使用 `{**state, ...}` 模式
- ✅ ReporterAgent 继承 BaseAgent，使用 `{**state, ...}` 模式
- ✅ CompareAgent 继承 BaseAgent
- ✅ 更新 ARCHITECTURE.md (v4.1.0)

### Phase 5: CICDAgent重构

#### CICDAgent子Agent架构完成

- ✅ 新增 RetryHandlingAgent (重试处理)
- ✅ 新增 ArchitectureValidationAgent (架构验证)
- ✅ 新增 StageOrganizationAgent (阶段组织)
- ✅ 新增 ReportGenerationAgent (报告生成)
- ✅ 新增 SummaryGenerationAgent (摘要生成)
- ✅ 更新 CICDOrchestrator 编排逻辑
- ✅ 删除原有CICDAgent实现(1200+行)
- ✅ CICDAgent继承BaseAgent
- ✅ 更新ARCHITECTURE.md和AGENTS.md

### Phase 4: 智能Agent集成

- ✅ 新增 BaseAgent 基类定义 (`base_agent.py`)
- ✅ 新增 BackgroundTasks 后台任务管理器 (`core/background.py`)
- ✅ StorageAgent 继承 BaseAgent，添加 `run()` 方法
- ✅ ReflectionAgent 继承 BaseAgent，添加 `run()` 方法
- ✅ RecommendationAgent 继承 BaseAgent，添加 `run()` 方法
- ✅ OrchestratorAgent 委托工具选择给 ToolSelectionAgent
- ✅ 新增 CLI 命令：/insights, /recommend, /similar
- ✅ ReporterAgent 完成后自动触发异步智能Agent

### Phase 1-3: 初始架构

- ✅ 拆分 CICDAgent 为 6 个子 Agent
- ✅ 新增 CICDOrchestrator 编排器
- ✅ 新增 LangGraph 工作流
- ✅ 新增 StorageAgent, ReflectionAgent, RecommendationAgent
