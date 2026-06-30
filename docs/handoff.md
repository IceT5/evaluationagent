# 会话交接（Handoff）

> 高频更新的**活文档**。新 session 起手读它；session 结束时更新它。不写长期 history，只写"当前状态/下一步/阻塞项/环境关键事实"。

## 当前状态
- 分支：`develop0515`
- 进行中：刚落地"特性交付范式"（feature-pipeline + verify-eval-agent + 3 subagent + 高风险 hook + pitfalls/handoff）
- 范式产物位置：`.claude/`（agents / skills / hooks / settings.json）

## 下一步
- 用一个真实特性走一遍 `feature-pipeline`，实测范式是否自动跑通（建议候选：补 `verify-eval-agent` 的 L4 fixture `tests/fixtures/sample_project/` + LLM mock cassette）。
- 跑通后按需微调高风险清单 / 分流判据。

## 阻塞项
- （无）

## 环境关键事实
- 入口：`eval-agent` → `src/evaluator/cli/app.py:run_cli` → `create_main_graph`（`src/evaluator/core/graphs/main_graph.py`）
- **dev 依赖只有 `pytest + ruff`（无 mypy）** → verify 的 L1 里 mypy 是可选，未装则跳过
- 图调用模板：`cli/app.py:872` 的 `initial_state` + `_invoke_graph`（先试 LangGraph server，fallback 本地 `graph.invoke`）
- 结构化真相源：`cicd_assembled_data` / `ai_assembled_data` / `report_contract` / `report_artifacts` / `cicd_retry_result` / `ai_retry_result`
- 双引擎对称：`agents/cicd/` ↔ `agents/ai/`（AI 侧多 `ai_batch_input_build_agent`，是**能力对称**非文件一一对应）
- 交互式 CLI 是 prompt_toolkit REPL + 真 LLM + 中途 `input()`，**不要用 subprocess 驱动它做自动化测试**（L4 改为 graph.invoke + LLM mock）

## 最近踩坑
- 见 `docs/pitfalls.md`
