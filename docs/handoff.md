# 会话交接（Handoff）

> 高频更新的**活文档**。新 session 起手读它；session 结束时更新它。不写长期 history，只写"当前状态/下一步/阻塞项/环境关键事实"。

## 当前状态
- 分支：`develop0515`
- **文档审计完成（2026-08-03）**：基于 session-archive 还原 + 全模块代码核查 + 文档现状审查三视图交叉（10 路采集 workflow + 综合校正），校正了一批文档与代码不符：
  - `CHANGELOG` 补 4 月段（4-19~29，16 commits）+ 6-30 范式接入段 + 7 月遗漏（`7177c5f` storage 数值序、`f4af4f1` AI harness #8/#9/#10）；compare both 孤儿「待修 blocker」改标「已修」
  - `ARCHITECTURE` 修 CICD 子 Agent 数量/构成（13 类/11 节点）、`LLMInvocationAgent` 非活动节点（基类）、选择性重试子图内不生效、`RetryHandlingAgent` outputs、字段数 145、文件清单补 `fix/`/`llm/`/`utils/`
  - `CLAUDE.md` 修 metadata 19→21 字段、字段数 145、补 ThreadPoolExecutor 已知例外（background.py）
  - `pitfalls` both 条目加【已修复】+ 新增「CICD retry 多源触发链」条目
  - `docs/specs/fix-cicd-retry-multi-round-blindspot.md` 加复核注（前提错误，待重评）
  - 新增 `docs/ROADMAP.md`（已实现 / 待优化 / 未来演进 三态视图，用户诉求落地）
- **5-6月session透彻分析（2026-08-03，HISTORY-FULL.md 172 session）**：用 4 段并行提取 + 综合 workflow 透彻分析 5-6 月双引擎设计期 session。**验证 12 条结论**（共用骨架起源 4-19 b9d640e6、双向不对齐、route_after_cicd 自环、健壮方因维度而异、fix 仅 CICD、selective_batch AI-only、report_contract CICD-only、summary/organize 顺序相反、真相源 04-17 起源等）。**修正 5 处**：fix 是 deferred shared intent（非「设计差异」，移入债表）、selective_batch 语义演进为「缺失 batch 重试」（非「只补缺失 item」）、summary 时序已 5-20~21 对齐（非不对称）、5-15 finalize 争议与 route_after_cicd 自环不冲突（不同层面）、CHANGELOG 06-29 条目 + ai-compare spec 漏改的「对称」残留。**补遗漏**：CHANGELOG 补 5 月整段 + 6 月初段（双引擎 AI 从设计到实现）、pitfalls 补 ci_data 连锁受损 + Tool use 路线反复教训、CLAUDE 补覆盖率 100% 决策、ARCHITECTURE §3.7 补演进注、ROADMAP 补 deepagent 评估
- **双引擎描述重新核查修正（2026-08-03，应设计者反馈「描述不准」）**：原"对称镜像"叙事失真——亲自对比双引擎各阶段代码后发现 core 内多处**双向不对齐**。已改为「共用骨架、领域不同」：新增 ARCHITECTURE §3.7 双引擎差异对照、重写 ROADMAP §五、清理 CLAUDE/README 等残留「对称」表述。核心发现：(1) selective_batch / retry_hint / JSON 健壮性 / 启发式兜底 / check 分键 = **AI 独有**，应回填 CICD；(2) report_contract 契约 / rounds_data 结构化 = **CICD 独有**，应回填 AI；(3) fix 路径**仅 CICD**，AI 走 inline 自愈 + 降 warning；(4) AI batch 键名错位 / SimpleToolUseMonitor 幽灵链 / CICD stage_organization 死代码等被「对称」叙事掩盖的 bug
- **CICD retry multi_round_check「盲区」经核实不成立**：MultiRoundCheck 失败已由 `validation_result.needs_retry` 桥接触发 `rerun_multi_round`（`multi_round_check_agent.py:76-89` → `retry_handling_agent.py:130-145`）；该 spec 未落地且前提与现码冲突，已加复核注待重评/归档
- 已落地"特性交付范式"（feature-pipeline + verify-eval-agent + design-reviewer/implementer/code-reviewer + 高风险 hook + pitfalls/handoff），范式产物在 `.claude/`
- harness 改进候选：#2(tiktoken)/#3(429)/#8(AI tool 超时)/#9(删死代码)/#10(max_attempts 配置化) 已实施；#1/#4/#6/#7/#11 缓或不做；#5（CICD 选择性重试）需设计
- compare 双引擎对齐 + both 单一 save 已落地（commit `ce895fa`/`57b2aee`）；LangSmith trace OOM 已修（`af9e4f2`，默认 hide io）

## 下一步
- **#5 CICD 选择性重试（需设计）**：真正缺口是子图内 `_route_after_retry`（`orchestrator.py:317-324`）只看 `requested/exhausted` 总回 `invoke_multi_round`，**不消费 `retry_entry_stage`**——reassemble/rerun_batch/rerender_report 粒度路由不生效，batch-only 失败也重跑全 5 轮多轮。**注意：multi_round_check 触发已通 validation_result 桥接工作，非本项缺口，勿混淆**
- **完整图 L4 cassette（范式实测候选）**：`tests/fixtures/sample_project/` + `test_l4_blackbox.py` 已就位（最小版）；完整图全量黑盒（cassette replay，调 `create_main_graph().invoke` 验证报告结构契约）仍待录制
- **已知技术债**（详见 [docs/ROADMAP.md](./ROADMAP.md) 待优化）：
  - `StorageManager.save_project` 全仓零调用 + save/load 无 AI 数据槽位（reporter 绕过直写盘，双引擎持久化不对称）—— high
  - `background.py` ThreadPoolExecutor → asyncio/arun（harness #4）—— high
  - `AIOrchestrator._run_fallback` 顺序降级绕 LangGraph（CICDOrchestrator 已禁止 run_sequential，双引擎不对称）—— low
  - `reviewer_agent._extract_jobs_by_llm` 用 `time.sleep` 不可中断（reviewer 无 interrupt 基础设施）—— low
  - 子图 orchestrator（`ai_agent`/`cicd_agent`）遇 `LLMFatalError` 整子图重跑一次才暴露 —— medium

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
- 双引擎**共用骨架、领域不同**（非对称镜像）：`agents/cicd/` ↔ `agents/ai/` 同拓扑，但 core 内多处**双向不对齐**（selective_batch / retry_hint / 健壮性兜底 AI 独有、report_contract / rounds_data CICD 独有、fix 仅 CICD 等，见 ROADMAP §五 与 ARCHITECTURE §3.7）
- 交互式 CLI 是 prompt_toolkit REPL + 真 LLM + 中途 `input()`，**不要用 subprocess 驱动它做自动化测试**（L4 改为 graph.invoke + LLM mock，见 verify-eval-agent SKILL.md）
- 高风险清单**以 `.claude/hooks/guard_high_risk.py` 的 `HIGH_RISK_FILES`/`HIGH_RISK_DIRS` 为权威**（CLAUDE.md 已对齐）

## 最近踩坑
- 见 `docs/pitfalls.md`
- 上一 session：写文档事实（路径/配置/产物）必须逐一核实源码，不能靠推测或二手报告（README 曾漏 `cicd/` 子目录、ReporterAgent 曾虚构 `workflow_details.json`）
