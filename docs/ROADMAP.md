# ROADMAP — 能力演进路线图

> **定位**：中低频更新的稳定锚点，集中呈现项目「**已稳定实现 / 待优化 / 未来演进**」三态。
> 与 [handoff.md](./handoff.md) 互补：handoff 记**当下状态**（高频），ROADMAP 记**能力演进态势**（中低频）。
> 与 [harness-improvement-candidates.md](./harness-improvement-candidates.md) 互补：harness 只覆盖 LLM 编排机制一个维度，ROADMAP 覆盖全项目。
>
> **更新时机**：交付重大特性 / 技术债状态变化 / 方向决策变更时。新 session 起手读它能快速回答「项目现在能做什么、还有什么债、往哪走」。
>
> **事实基线**：2026-08-03，基于全模块代码核查 + session-archive 还原 + 文档现状审查三视图交叉校正。每条尽量带 `file:line` 或 commit 证据。

---

## 一、已稳定实现

双引擎流水线与核心能力（生产可用）：

| 能力 | 说明 | 证据 |
|------|------|------|
| **双引擎 CICD+AI 对称流水线** | `prep→core→finalize` 包装子图，`core` 嵌入各 orchestrator 编译子图（CICD 13 节点、AI 13 节点），LangGraph 唯一编排 | `core/graphs/main_graph.py`；`agents/cicd/orchestrator.py`、`agents/ai/orchestrator.py` |
| **CICD 多轮 + 分批拆分** | 5 轮多轮骨架 + 两阶段 Tool Use（Phase A 静态 + Phase B entity 级补证） | `cicd/llm_invocation_agent.py`（LLMMultiRound / LLMBatch） |
| **真相源单一契约** | `cicd_assembled_data`/`ai_assembled_data` 唯一结构化真相源；`*_retry_result` 唯一重试决策；`section_assignment_result` 单一归属；`report_artifacts` 章节真相源；`report_contract` 冻结 | CLAUDE.md 状态约束 |
| **触发层 ci_data 权威重建** | QualityCheck 丢弃 LLM trigger 边，按 `workflow.triggers` 重建 trigger→workflow、按 `jobs.calls_workflows` 重建 workflow→workflow | `cicd/quality_check_agent.py`（`_supplement_connections`） |
| **HITL 交互式报告修复** | ReportFixPlan + ReportFixApply 双节点 + LangGraph interrupt + checkpointer + CLI resume 循环 | `agents/report_fix_agent.py`；`fix/coordinator.py` |
| **Reviewer 双引擎双检查** | CICD 用 LLM 提取 job + 确定性校验；AI 纯确定性 7 项；merge 为 fix/retry/pass 决策，按引擎独立重试 | `agents/reviewer_agent.py` |
| **对比双引擎** | CICD 3 维度 + AI 5 维度 + 结构健康度 + 配置差异 + 改进建议；both 模式 `_persist=False` 单次 save | `agents/compare_agent.py`；commit `ce895fa`/`57b2aee` |
| **LLM 工程化健壮性** | tiktoken 精确计数 + `LLMRetryableError`/`LLMFatalError` 分类 + 429 retry_after 尊重 + 指数退避 | `llm/client.py`；commit `19ee9da` |
| **LangSmith trace 可观测** | `safe_run` 统一入口 + 21 字段 metadata + contextvars 跨线程 + 默认 hide io 防 zstd OOM | `agents/base_agent.py`；`llm/tracing.py`；commit `af9e4f2` |
| **并行安全** | 统一并发 `parallel_execute`（RunnableParallel 关联 trace）+ `EvaluatorState` 145 字段全 Annotated reducer | `utils/concurrency.py`；`state.py` |
| **版本化存储** | 版本号数值序排序（`v9 < v104`）+ latest 软链（Windows copytree 降级） | `storage/manager.py`；commit `7177c5f` |
| **交互式 REPL CLI** | prompt_toolkit 富交互 + 13 命令统一经 main_graph + Tab 补全 + interrupt/resume + Ctrl+C 取消 | `cli/app.py`；`core/interrupt.py` |
| **特性交付范式** | feature-pipeline + verify 四层黑盒门 + design-reviewer/code-reviewer + 高风险 hook + commit 产出契约门 | `.claude/`；commit `12b117e` |

---

## 二、待优化

按 severity 分级。

### 🔴 High

| 项 | 说明 | effort | 证据 |
|----|------|--------|------|
| **background.py → asyncio/arun** | 后台智能链是「禁止 ThreadPoolExecutor」的唯一在用例外，靠 `parent_run_id` 手动关联 trace，无法真取消、trace 关联脆弱 | 高（异步化大改） | `core/background.py:8,119`；harness #4 |
| **StorageManager.save_project 零调用 + 无 AI 数据槽** | 最核心版本化保存 API 全仓无人调用（reporter 绕过直写盘）；save/load 只覆盖 CICD 产物，AI 报告未进版本化结构，双引擎持久化不对称 | 中 | grep `.save_project(` 0 命中；`reporter_agent.py:167,172` 直写；`storage/manager.py` |

### 🟡 Medium

| 项 | 说明 | effort | 证据 |
|----|------|--------|------|
| **CICD 选择性重试（harness #5）** | `retry_handling` 计算 4 种 `retry_entry_stage`（reassemble / rerun_batch / rerender_report 等）但子图 `_route_after_retry` 总回 `invoke_multi_round`，batch-only 失败也重跑全 5 轮多轮，浪费 token；AI 已有 `selective_batch` | 中（走 feature-pipeline 细化 retry 路由 + state 重入） | `cicd/orchestrator.py:317-324`；`retry_handling_agent.py:128-169`。**注**：multi_round_check 触发已通 validation_result 桥接工作，非本项缺口 |
| **monolithic LLMInvocationAgent.run() 与拆分实现重复** | `cicd_rounds_data`/`batch_outputs` 构建逻辑在基类 `run` 与 `LLMBatch.run` 各维护一份（约 300 行），两套 assembly 路径易漂移；AI 侧同问题 | 中 | `cicd/llm_invocation_agent.py:805-1106 vs 1860-2150` |
| **子图 orchestrator 遇 LLMFatalError 整子图重跑** | `cicd_agent`/`ai_agent` 外层 `max_retries` 导致致命错误仍重跑一次浪费 quota | 中 | `cicd_agent.py:98`；handoff 已知项 |
| **多轮历史不压缩（harness #1）** | `chat_multi_round` 全量 append 历史，轮次多/响应长时上下文线性增长逼近窗口，长项目有截断风险 | 中-高（风险中高，当前能跑故暂缓） | `llm/client.py:262,281` |
| **global_context 超大项目膨胀（harness #11）** | 百级 workflow 项目 global_context 占比高；`max_workflows_single` 常量未在切分逻辑生效 | 中 | `skills/ci_analyzer/ci_diagram_generator.py:929-932` |
| **MultiFileSync._add/_remove_job_node 空壳** | `job_fake` issue 在报告里被删但 `architecture.json` 的 job 节点不同步移除，报告与架构图对 job 删除不一致 | 低-中 | `fix/strategy.py:284-290` |

### 🟢 Low

| 项 | 说明 | effort | 证据 |
|----|------|--------|------|
| **AIOrchestrator._run_fallback 绕 LangGraph** | 与「禁止绕过 LangGraph」抵触；CICDOrchestrator 已删该路径并显式禁止，双引擎不对称 | 低（删 fallback 路径） | `ai/orchestrator.py:168-192` vs `cicd/orchestrator.py:326-336` |
| **reviewer _extract_jobs_by_llm 用 time.sleep** | reviewer 无 interrupt 基础设施，限流退避时 Ctrl+C 无法取消 | 低 | `reviewer_agent.py:605` |
| **死代码清理** | `SummaryGenerationAgent`(cicd)、`_retry_analysis`/`_supplement_analysis`、`fix/method.py`、AI `SimpleToolUseMonitor`、core 孤儿接口（`analyze_project`/`compare_projects`/`runnable`）、`route_after_review` 死导入 | 低（批量删） | 多处 |
| **版本号多源不一致** | banner 硬编码 `v1.0.0` / `CommandHandler.VERSION=0.2.0` / `/version` 动态 / ARCHITECTURE `3.0.0`，四源不一致 | 低 | `cli/app.py:1926,482,1758` |

---

## 三、未来演进

| 方向 | 理由 |
|------|------|
| **LangGraph Studio / checkpointer 父级子图展开边界收口** | 4 月攻坚后判定为架构妥协挂起（Agent Server preview HTTP 400 回退）；需等 LangGraph 可视化层兼容后再做正式子图静态展开。CLAUDE.md 已告诫不扩大 direct `graph.invoke` |
| **AI 报告契约对象（harness #7）** | CICD 有冻结 `report_contract`，AI 无；AI 报告结构稳定前不急，稳定后建对应契约防漂移 |
| **ToolSelectionAgent 启用 / 动态工具选择** | 完整实现但未接入主图（OrchestratorAgent 改用静态 `WORKFLOW_TEMPLATES`）；动态工具是智能编排演进方向 |
| **GitLab CI 结构化解析** | 当前仅 GitHub Actions 深度分析，其他 10+ 平台仅配置提取（session 004 长期 backlog） |
| **CI/CD 安全分析维度** | permissions / secret 泄露 / 硬编码检测（session 004 P1，CICD 评估价值增量） |
| **报告 PDF / CSV 导出** | 当前仅 Markdown/HTML（session 004 P2） |
| **LLM 超时改 asyncio 真取消（harness #4）** | 现 daemon 线程 `join(timeout)` 无法真正中止，超时后底层 HTTP 仍占用连接；收益低于改造成本故缓 |

---

## 四、已搁置 / 否决方向（避免重复提议）

| 方向 | 决策 | 理由 |
|------|------|------|
| LangGraph Studio 子图静态展开 | 架构妥协挂起 | 4 月攻坚后 Agent Server preview 不稳定（session 030/031） |
| AI 契约网关轻量（harness #6） | 不做 | 单补字段无消费，要做得整套对齐 |
| 多轮历史压缩（harness #1） | 暂不做 | 风险中高，当前能跑（已列待优化 medium） |
| daemon 线程超时改 asyncio（harness #4） | 缓 | 收益低（已列未来演进） |
| reviewer-reporter 公共模块提炼 | 待实施（择期） | 约 1610 行迁 `common/`，AI 稳定后再做，见 [reviewer-reporter-refactor-design.md](./reviewer-reporter-refactor-design.md)（2026-08-03 复核仍未落地） |
| CICD retry multi_round_check「盲区」修复 | **前提不成立，待归档** | MultiRoundCheck 失败已由 `validation_result` 桥接触发重试，spec 根因分析错误（见 [docs/specs/fix-cicd-retry-multi-round-blindspot.md](./specs/fix-cicd-retry-multi-round-blindspot.md) 复核注） |

---

## 五、双引擎对称缺口（与「对称镜像」宣称的偏差）

CLAUDE.md 宣称 CICD/AI 对称镜像，但实际存在几处未对齐（修复原则：对齐健壮一方，不另造一套）：

| 缺口 | 现状 | 证据 |
|------|------|------|
| 外层 max_retries | CICD=3 / AI=2 | `cicd_agent.py` vs `ai_agent.py` |
| Reviewer 检查方式 | CICD 用 LLM 提取 job；AI 纯确定性 7 项 | `reviewer_agent.py` |
| BatchInputBuild 导出 | CICD 内联 orchestrator（无独立文件）；AI 有独立 `AIBatchInputBuildAgent` | `cicd/` vs `ai/ai_batch_input_build_agent.py` |
| MultiRoundCheck 顶层导出 | CICD 未顶层导出；AI 已顶层导出 | `agents/__init__.py` |
| fix 模块 / storage 持久化 | 仅 CICD 有（AI 报告未进版本化结构） | `fix/`、`storage/` |
| fallback 绕图 | AI 保留 `_run_fallback`；CICD 已禁止 `run_sequential` | `ai/orchestrator.py:168-192` vs `cicd/orchestrator.py:326-336` |
| summary/organize 顺序 | 两引擎不一致 | `cicd/orchestrator.py` vs `ai/orchestrator.py` |

---

## 六、相关文档

- [CLAUDE.md](../CLAUDE.md) - 开发规范（约束即「不该做什么」的来源）
- [ARCHITECTURE.md](../ARCHITECTURE.md) - 架构设计（已实现能力的结构视图）
- [CHANGELOG.md](../CHANGELOG.md) - 变更日志（按时间）
- [handoff.md](./handoff.md) - 会话交接（当下状态，高频）
- [harness-improvement-candidates.md](./harness-improvement-candidates.md) - LLM 编排改进候选（单维度深挖）
- [pitfalls.md](./pitfalls.md) - 陷阱记录
