# Eval-Agent 价值亮点

> 本文档回答「这个项目好在哪」。它不教你怎么用（见 [README.md](../README.md)），也不解释模块怎么实现（见 [ARCHITECTURE.md](../ARCHITECTURE.md)），而是提炼这个项目**沉淀的架构设计思想与工程方法**——它们中的大部分可迁移到任何复杂的 LLM 应用项目。

---

## 一、架构设计思想

### 1. 用「图」而不是「代码」编排 Agent

本项目没有把 Agent 编排写死在 Python 流程里，而是以 **LangGraph 图为唯一执行骨架**：

- 主图定义在 `src/evaluator/core/graphs/main_graph.py`，所有执行必须经过 LangGraph，禁止绕过；
- CICD / AI 双引擎是 **Wrapper Sub-Graph**（`prep → core → finalize` 包装结构），`core` 由各 orchestrator 编译后嵌入主图，LangGraph Studio 可直接展开可视化；
- 条件路由（重试、失败、命令分发）全部收敛到 `core/routes.py`，是「可观测、可回放、可调试」的编排方式。

**价值**：把「流程」与「逻辑」分离——流程是图，逻辑是 Agent。新增能力 = 加节点 + 加路由，而不是改一大段 if/else 流程。

### 2. 双引擎：共用骨架、领域隔离（非对称镜像）

CICD 分析与 AI 工程化分析共用四层骨架，但领域逻辑各自独立：

- 共用：`prep→core→finalize` 包装、13 节点同拓扑、真相源契约对偶（`*_assembled_data` + `*_retry_result`）、Reviewer 双检查；
- 不同：数据源、分析单元、输出结构、评分维度、渲染方式完全不同。

**价值**：这是「复用与隔离的平衡」范本——既不复制粘贴两套流水线，也不强行让两个领域共用同一实现。项目甚至诚实地记录了 core 内多处**双向不对齐**（有些 CICD 更强、有些 AI 更强），并确立了修复原则：**对齐健壮一方，不另造一套**（见 [ROADMAP.md](./ROADMAP.md) §五）。

### 3. 状态契约：一切通过显式 state

- 全量状态定义在 `src/evaluator/state.py`，**145 个 Annotated reducer 字段**，字段命名有统一规范（`{agent}_result` / `{agent}_output` / `{data}_data` / `{data}_json`）；
- 双引擎字段强制前缀隔离（`cicd_*` / `ai_*`）；
- Agent 返回值必须是 state 超集，**不得删除字段**；并行节点只回写自有字段，防止并发写同一 key 触发 `InvalidUpdateError`；
- 显式 state 传递，禁止 batch 继承隐式会话上下文。

**价值**：145 个字段的状态契约是项目能长期多人演进而不失控的根基——每个 Agent 的输入输出都写在明面上，可 grep、可校验、可审计。

### 4. 真相源设计：只信一份结构化数据

每个链路都有唯一的「结构化真相源」与「重试决策对象」：

- `cicd_assembled_data` / `ai_assembled_data`：最终结构化真相源；
- `cicd_retry_result` / `ai_retry_result`：唯一重试决策对象；
- `report_contract`：报告章节契约（冻结后才可渲染）；
- `merged_response`：仅用于展示/调试，**禁止**从它反向提取结构化事实。

**价值**：杜绝「从渲染结果反推事实」「多个对象各说各话」这类 LLM 项目中常见的幻觉扩散问题——LLM 输出被严格限制为「生成物」，结构真相永远来自装配层。

### 5. 报告契约冻结

报告章节在 `report_contract` 冻结前不允许改动，`report_artifacts` 是 Markdown/HTML/JSON 的共同章节真相源。AI 报告结构未稳定前不建契约，稳定后立即补建（见 [ROADMAP.md](./ROADMAP.md) §三）。

**价值**：报告的渲染、校验、修复、对比都围绕同一契约，章节漂移问题被结构性消灭。

### 6. 重试是「有决策的重试」，不是盲目重跑

- 统一重试语义：`retry_mode` / `entry_stage` / `failure_scope` 组合出精确的「重试到哪一步」；
- CICD 计算 5 种重试模式，AI 有 `selective_batch`（只补缺失 item，省 token）；
- 配额递减 + `retry_hint` 注入（把前轮错误摘要注入下一轮 prompt）；
- 双层校验（contract check + final validation）+ Reviewer 双引擎双检查，覆盖率校验统一 100%。

**价值**：重试是有成本预算、有方向、有提示的精准操作，而非「失败就再来一遍」的碰运气。

### 7. 并发与可观测性不妥协

- 统一并发工具 `parallel_execute`，禁止裸 `ThreadPoolExecutor`——因为无法关联 LangSmith trace；
- 所有 Agent 经 `safe_run()` 统一入口，自动携带 21 个基础 metadata 字段（调试模式 25 个），全链路可追踪；
- 唯一的 `ThreadPoolExecutor` 例外（后台智能链）被明确标注并列为待优化项，不偷偷扩散。

**价值**：并发、trace、可观测性是架构的一等公民，不是后补的装饰。

### 8. 错误处理分层 + 可中断

Agent 内部捕获记录 → Core 路由到 `error_handler` → CLI 友好展示；耗时操作前可检查 `interrupt_controller` 实现可中断。

---

## 二、工程方法（怎么做出来的）

### 1. 特性交付范式：先评审、后实施、再验证

任何新功能/修复/重构走固定流水线，**不许直接动手写码**：

```
分流（类型/风险/复用检查）→ 列 3-4 候选方案 → design-reviewer 独立评审
→ 外部符号核对 → 写实施文档 docs/specs/<feature>.md
→ implement-verify-review workflow（实现 → 四层验证 ≤3 次 → code-reviewer 独立 review → doc-sync）
→ 验证不过退回人工
```

**价值**：写码之前先有被独立评审过的方案和落盘的实施文档——「想清楚再动手」被流程固化，而不是靠个人自觉。

### 2. 验证四层：L1 静态 / L2 单测 / L3 契约 / L4 黑盒门

- **L1**：ruff 静态检查；
- **L2**：pytest 单测；
- **L3**：契约审计（`safe_run` 调用点、状态契约、禁止事项、双引擎对称性）；
- **L4**：全量黑盒门——patch 掉 LLM 客户端 + FakeLLMClient + cassette replay，调 `create_main_graph().invoke` 验证报告结构契约，**不依赖真 LLM 与网络**。

**价值**：L4 是本项目最有特色的验证——把「整图跑通且报告结构正确」做成可离线、可重复的自动化门禁，规避了 LLM 应用「没法测」的普遍困境。

### 3. 护栏 hook：高风险模块防蔓延 + 提交契约门

- 高风险清单（state / 主图 / 并发 / 存储 / LLM 等）被 PreToolUse hook 拦截，必须走完评审 + 用户确认 + TTL override 才能改；
- commit 含 `src/` 代码时必须带齐产出（spec + 测试证据 + review），缺则拦。

**价值**：把「高风险模块要谨慎」从口头约定变成系统强制。

### 4. 教训沉淀：pitfalls 教训库 + 活文档 handoff

- `docs/pitfalls.md`：每个踩坑按「症状 / 根因 / 修法 / ref」四段记录，开工前必扫；
- `docs/handoff.md`：活文档，session 起手读、结束时更新，只写「当前状态 / 下一步 / 阻塞项 / 环境关键事实」；
- 文档事实必须逐一核实源码（路径/配置/产物不能靠推测）——这是用血泪换来的纪律（README 曾漏 `cicd/` 子目录、ReporterAgent 曾虚构 `workflow_details.json`）。

### 5. 诚实的债务管理

- `docs/ROADMAP.md`：已实现 / 待优化 / 未来演进三态视图；
- 「已搁置 / 否决方向」独立成节，**避免重复提议**——被证伪的方向（如 CICD retry 盲区、harness #5）连同理由归档保留，防止后人重走弯路；
- harness 改进候选逐条记录决策（做/缓/不做 + 理由）；
- 死代码分批清理（2026-08-05 批次1/2 已清约 1000+ 行），并有对应 spec + review 存档。

### 6. 文档体系分层

```
README.md                使用指导（怎么装、怎么配、怎么用）
ARCHITECTURE.md          技术架构（模块、状态、Agent 清单）
PROJECT-VALUE.md         价值亮点（本文档：为什么值得借鉴）
CLAUDE.md                开发规范（硬规则）
docs/ROADMAP.md          能力演进与债务
docs/pitfalls.md         踩坑教训
docs/handoff.md          会话交接
docs/specs/ + reviews/   每次特性的实施文档与独立评审证据
```

---

## 三、一句话总结

> Eval-Agent 不只是一个评估工具，它演示了**如何用图编排 + 状态契约 + 真相源隔离 + 多层校验**构建一个大规模 LLM 多 Agent 系统，以及**如何用评审流水线 + 四层验证 + 教训库**让这样的系统可长期演进。
>
> 架构思想可迁移，工程方法可复制——这两点正是本项目最大的价值。
