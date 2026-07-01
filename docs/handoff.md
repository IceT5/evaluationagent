# 会话交接（Handoff）

> 高频更新的**活文档**。新 session 起手读它；session 结束时更新它。不写长期 history，只写"当前状态/下一步/阻塞项/环境关键事实"。

## 当前状态
- 分支：`develop0515`
- 已落地"特性交付范式"（feature-pipeline + verify-eval-agent + design-reviewer/implementer/code-reviewer + 高风险 hook + pitfalls/handoff），范式产物在 `.claude/`
- **harness 改进候选已逐条讨论完**（见 [docs/harness-improvement-candidates.md](./harness-improvement-candidates.md)），ARCHITECTURE §3.5 已补 harness 全景图
- **轻量组 #8/#9/#10 已实施并提交**（`f4af4f1`）：AI tool 超时统一 `batch_tool_use_timeout`、删死代码（TOOL_DEFINITIONS + _call_llm_with_tools + _execute_tool）、AI `max_retries` 改读 config

## 下一步
- **★ 完整组 #2(tiktoken) #3(429) 待实施**——走完整 `feature-pipeline`（这两项是 bugfix 改行为，需 design-reviewer 评审 + verify L4 黑盒 + code-reviewer review；轻量组不需要这些）：
  - **#2 token 估算换 tiktoken**：`utils/prompt_utils.estimate_token_size` 由 `chars//4` 改 tiktoken(cl100k_base)；**调用点在 `skills/ci_analyzer/ci_diagram_generator` 与 `skills/ai_analyzer/ai_prompt_generator`**（双引擎都要改）。⚠️ 改 `skills/` 会被 guard hook 拦截，**需先开 override**（`python .claude/hooks/debug_override.py`，带 TTL）
  - **#3 429/限流处理（agent 层）**：`cicd/llm_invocation_agent._two_stage_batch_call_single`、`ai/ai_llm_invocation_agent._run_single_batch_with_retry` 识别 429 / openai RateLimitError、读 `Retry-After` 指数退避，区分可重试(429/5xx/超时) vs 不可重试(4xx)
- **#5 CICD 选择性重试**（标记"需设计"）：CICD retry 路由按 `retry_entry_stage` 跳节点，对齐 AI 的 `selective_batch`
- 范式实测：用一个真实特性走一遍 feature-pipeline（建议候选：补 verify-eval-agent 的 L4 fixture `tests/fixtures/sample_project/` + LLM mock cassette——这也是 #2/#3 的 verify L4 前置）

## 阻塞项 / 前置
- **.venv 当前未装 dev 依赖**（ruff/pytest 都 `No module named`）——完整组实施前先 `pip install -e ".[dev]"`，否则 verify 的 L1(ruff)/L2(pytest)/L4 跑不了（轻量组因此只做了 import + L3 grep 验证）
- 上一 session 发现：范式 sub-agent（design-reviewer/implementer/code-reviewer）与 verify-eval-agent skill **需在新 session 才进入工具注册表**（Skill 工具调 feature-pipeline 报 unknown、Agent `subagent_type=implementer` 找不到）。**若新 session 仍调不到，按 SKILL.md 手动走流程**（自己扮演各角色 + general-purpose agent 替代）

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
