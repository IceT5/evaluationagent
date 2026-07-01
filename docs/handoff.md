# 会话交接（Handoff）

> 高频更新的**活文档**。新 session 起手读它；session 结束时更新它。不写长期 history，只写"当前状态/下一步/阻塞项/环境关键事实"。

## 当前状态
- 分支：`develop0515`
- 已落地"特性交付范式"（feature-pipeline + verify-eval-agent + design-reviewer/implementer/code-reviewer + 高风险 hook + pitfalls/handoff），范式产物在 `.claude/`
- **harness 改进候选已逐条讨论完**（见 [docs/harness-improvement-candidates.md](./harness-improvement-candidates.md)），ARCHITECTURE §3.5 已补 harness 全景图
- **轻量组 #8/#9/#10 已实施并提交**（`f4af4f1`）：AI tool 超时统一 `batch_tool_use_timeout`、删死代码（TOOL_DEFINITIONS + _call_llm_with_tools + _execute_tool）、AI `max_retries` 改读 config
- **完整组 #2(tiktoken) #3(429) 已实施**（2026-07-01，走完整 feature-pipeline：design-reviewer 评审 + verify 四层 + code-reviewer review）：
  - #2 `utils/prompt_utils.count_tokens`（tiktoken cl100k_base + fallback）；AI 去 `*4`（budget 432000 字符→108000 token）、CICD `fixed_overhead` 用 count_tokens；逐项 size 保留字符近似
  - #3 `llm/client.py` 引入 `LLMRetryableError`/`LLMFatalError`/`classify_llm_error`，5 处 except 在包装前分类；4 处退避（cicd/ai/reviewer）改类型分类（指数 + retry_after 封顶 60s，429 无 retry_after floor 5s），收口 `_get_retry_delay`/`_get_llm_max_retries` 到 client.py
  - 新增 `tests/test_l4_blackbox.py`（13 用例）+ `tests/fixtures/sample_project/`

## 下一步
- **#5 CICD 选择性重试**（标记"需设计"）：CICD retry 路由按 `retry_entry_stage` 跳节点，对齐 AI 的 `selective_batch`
- **完整图 L4 cassette（范式实测候选）**：`tests/fixtures/sample_project/` + `test_l4_blackbox.py` 已就位（最小版，验证 #2/#3 在 client/agent 层端到端生效）；但**完整图全量黑盒**（SKILL.md 的 cassette replay，调 `create_main_graph().invoke` 验证报告结构契约）仍待录制——需为图中每个 agent 录制精确 LLM 响应序列（首次真 API 跑一次写 cassette，之后 replay）
- code-reviewer 标注的已知项（本次未做，不阻塞）：① `reviewer_agent._extract_jobs_by_llm` 用 `time.sleep` 不可中断（reviewer 无 interrupt 基础设施）；② 子图 orchestrator（`ai_agent`/`cicd_agent`）遇 `LLMFatalError` 会整子图重跑一次才暴露（后续专项收口）

## 阻塞项 / 前置
- **dev 依赖已就位**（全局 Python313，非 .venv）：pytest 9.0.2 / ruff 0.15.20 / tiktoken 0.12.0 / openai 2.28.0 / langchain_openai 1.1.11 均装好。注：当前 `python` 指向全局 `C:\Users\86131\AppData\Local\Programs\Python\Python313`，ruff 二进制在其 `Scripts/`（`"$(python -c "import sysconfig;print(sysconfig.get_path('scripts'))")/ruff.exe"`）
- **范式 sub-agent（design-reviewer/implementer/code-reviewer）仍不在 Agent 工具注册表**（`.claude/agents/*.md` 存在，但 Agent 工具 `subagent_type` 枚举无它们）→ 用 **general-purpose(opus) 替代扮演**，已验证可行（本次 design-reviewer/code-reviewer 都这么走）
- **L1 ruff 全量本就不 clean**：baseline 38 errors（既有 F401/F541/F841/F821，在 `__main__` 块/未用 import）；项目无 `[tool.ruff.lint]` 配置、从未跑 `ruff format` → 本次改动 0 新增 lint 即视为 L1 通过
- **L2 既有 1 个失败**：`test_cicd_agents.py::TestQualityCheckAgent::test_run_persists_repaired_trigger_layer_to_architecture_json`（FileNotFoundError architecture.json），baseline 就失败；`tests/test_full_analysis.py` collect 失败（import 已删的 `architecture_validation_agent`）→ pytest 需 `--ignore=tests/test_full_analysis.py`

## 环境关键事实
- 入口：`eval-agent` → `src/evaluator/cli/app.py:run_cli` → `create_main_graph`（`src/evaluator/core/graphs/main_graph.py`）
- **dev 依赖只有 pytest+ruff（无 mypy）** → verify L1 里 mypy 可选，未装则跳过（且当前 .venv 连 pytest/ruff 都没装，见阻塞项）
- 图调用模板：`cli/app.py:872` 的 `initial_state` + `_invoke_graph`（先试 LangGraph server，fallback 本地 `graph.invoke`）
- 结构化真相源：`cicd_assembled_data` / `ai_assembled_data` / `report_contract` / `report_artifacts` / `cicd_retry_result` / `ai_retry_result`
- 双引擎对称：`agents/cicd/` ↔ `agents/ai/`（AI 侧多 `ai_batch_input_build_agent`，是**能力对称**非文件一一对应）
- 交互式 CLI 是 prompt_toolkit REPL + 真 LLM + 中途 `input()`，**不要用 subprocess 驱动它做自动化测试**（L4 改为 graph.invoke + LLM mock，见 verify-eval-agent SKILL.md）
- 高风险清单**以 `.claude/hooks/guard_high_risk.py` 的 `HIGH_RISK_FILES`/`HIGH_RISK_DIRS` 为权威**（CLAUDE.md 已对齐）

## 最近踩坑
- 见 `docs/pitfalls.md`
- 上一 session：写文档事实（路径/配置/产物）必须逐一核实源码，不能靠推测或二手报告（README 曾漏 `cicd/` 子目录、ReporterAgent 曾虚构 `workflow_details.json`）
