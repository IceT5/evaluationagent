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
| **双引擎 CICD+AI（共用骨架、领域不同）** | 两引擎共用 `prep→core→finalize` 骨架 + 13 同拓扑节点 + 真相源契约对偶 + Reviewer 双检查；但**领域逻辑各自不同**（数据源/分析单元/输出/评分/渲染）+ 多处策略层**双向不对齐**（**非对称镜像**，见 §五 与 [ARCHITECTURE §3.7](../ARCHITECTURE.md)） | `core/graphs/main_graph.py`；`agents/cicd/orchestrator.py`、`agents/ai/orchestrator.py` |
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
| **deepagent 框架迁移评估** | 05-21（session 9ae97eb6）评估 LangGraph -> deepagent（纯技术角度），当前不迁移；保留评估结论供未来参考 |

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

## 五、双引擎差异（共用骨架、领域不同、双向不对齐）

> 双引擎**不是对称镜像**：共用四层骨架（Wrapper 三段包装 / 13 同拓扑节点 / 真相源契约对偶 / Reviewer 双检查），但领域逻辑不同 + 多处策略**双向**不对齐（有些 CICD 更好、有些 AI 更好）。全量差异对照见 [ARCHITECTURE.md §3.7](../ARCHITECTURE.md)。本节聚焦「待优化的债」与「被掩盖的 bug」。

### 未对齐债（对齐健壮一方）

| 债 | 现状 | 健壮方 | effort |
|----|------|--------|--------|
| selective_batch 选择性重试 | AI 有（**缺失 batch 重试**省 token，06-03 从「只补缺失 item」演进）/ CICD 无（整组重跑） | AI | 中 |
| retry_hint 注入 | AI 有（多轮重跑带问题提示）/ CICD 无（盲重试，即 memory 记的 CICD multi-round blindspot） | AI | 中 |
| report_contract 契约 | CICD 有（冻结章节）/ AI 无（靠拼接顺序） | CICD | 中 |
| rounds_data 结构化 | CICD 有（protocol_status/duration）/ AI 无（可观测性弱） | CICD | 中 |
| 健壮性兜底 | AI summary 有启发式评分 + 字段级 JSON 解析 + 截断修复 / CICD 无（失败即空摘要） | AI | 低-中 |
| check 结果分键 | AI 按 stage 分键 / CICD 共享 `validation_result`（last-writer-wins 风险） | AI | 中 |
| storage 持久化 | 仅 CICD 产物进版本化 / AI 报告未进 storage 结构（reporter 绕过直写盘） | — | 中 |
| 外层重试入口 | CICD 三重（`route_after_cicd` 自环 + 子图内 + reviewer）/ AI 两重 | 偏 CICD 过度工程，应简化 | 中 |
| fix 路径 | 仅 CICD（plan/apply 两阶段）/ AI 走 inline 自愈 + 降级 warning | CICD | 中（deferred shared intent：6b7516ea 定位公共模块，有意 defer 等 AI 稳定后再做） |

### 被"对称"叙事掩盖的实现 bug

| bug | 位置 | 影响 |
|-----|------|------|
| AI batch 键名错位 | `ai_llm_invocation_agent.py`：`_execute_batches` 产 `batches`，`AILLMBatchAgent` 读 `batch_results` | summary_cards 提取死代码（真 card 由 AIResultMerging 重建才没暴露） |
| AI SimpleToolUseMonitor 幽灵能力链 | `ai_tool_quota_per_item`（state→routes→retry→invocation 全链传递，终点不消费） | 声明了能力却完全不生效；要么接入要么删整条链 |
| CICD stage_organization 死代码 | `cicd/stage_organization_agent.py` ~400 行正则重组（主路径早返回后不再走到） | 维护负担 |
| CICD report 死类 | `report_generation_agent.py:236-386` `SummaryGenerationAgent`（实际用 `CICDSummaryGenerationAgent`） | 维护负担 |
| cicd_report_md 语义歧义 | live 运行=路径、storage 加载=内容；与 `ai_report_md`（始终内容）不同 | compare/导出消费者易踩坑 |
| CICD DataExtraction 清空 errors | `data_extraction_agent.py:79` 成功路径写死 `errors:[]` | 抹掉并行/上游累积错误 |

> **注**：以下**不是债**（合理领域差异，见 ARCHITECTURE §3.7）：数据源、多轮轮数（5↔3）、评分维度、合并产物、Tool Use 架构（CICD 两阶段静态+补证 / AI 单阶段主用 tool use，5-02 有意决策）、quality check 修复 vs 校验、报告渲染范式、调用关系图、summary/organize 顺序（都有道理，design_decision）、BatchInputBuild 内联 vs 独立（薄包装可接受）、外层 max_retries（CICD `range(3)` 与 AI `range(2+1)` 都是 3 次尝试，行为等价）。

> **演进注**（session 证据，2026-08-03 透彻分析）：
> - **summary 时序**已对齐：CICD summary 曾在 batch 前（不全面）、AI 在 batch 后；5-20~21 方案A 引入 `CICDSummaryGenerationAgent` 后置 batch 用 tool use 读全量，当前两引擎 summary 都在 batch 后，仅剩 summary/organize 相对顺序差异（design_decision）。
> - **batch 分批策略**已收敛：CICD 数量分批 vs AI token 分批 -> CICD 07-01 引入 tiktoken 向 AI 的 token 方案对齐。
> - **6-24『对齐健壮一方』**原则的健壮方因维度而异：retry 维度 CICD 健壮（06-03 AI 向 cicd 对齐外层重试）、check 维度 AI 健壮（06-24 cicd 向 AI 对齐）、trace 维度 CICD 健壮（05-23 AI 向 cicd 对齐 trace）。非固定某一引擎。
> - **共用骨架起源**：4-19（b9d640e6）用户要求 AI「跟cicd流程类似」即起点决策；骨架先在 CICD（04-14~18）确立真相源契约/多轮+分批/报告契约/review-fix 四层，再共享给 AI。

---

## 六、相关文档

- [CLAUDE.md](../CLAUDE.md) - 开发规范（约束即「不该做什么」的来源）
- [ARCHITECTURE.md](../ARCHITECTURE.md) - 架构设计（已实现能力的结构视图）
- [CHANGELOG.md](../CHANGELOG.md) - 变更日志（按时间）
- [handoff.md](./handoff.md) - 会话交接（当下状态，高频）
- [harness-improvement-candidates.md](./harness-improvement-candidates.md) - LLM 编排改进候选（单维度深挖）
- [pitfalls.md](./pitfalls.md) - 陷阱记录
