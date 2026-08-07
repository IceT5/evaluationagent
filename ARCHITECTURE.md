# Eval-Agent 架构设计文档

> 版本: 3.0.0  
> 最后更新: 2026-08-05  
> 状态: 双引擎架构（CICD + AI 工程化分析）

本次版本相对 2.4.0 的核心变化：从单一 CI/CD 分析演化为 **CICD + AI 工程化分析双引擎**；CICD/AI 采用 Wrapper Sub-Graph 架构（**包装层 `prep→core→finalize` 成对、core 内 13 节点同拓扑**，但领域逻辑与多项策略不同——非"对称镜像"，见 §3.7），支持并行触发与独立重试；Reviewer 升级为双引擎双检查；状态字段从约 30 个扩展到 145 个 Annotated reducer 字段。

---

## 一、设计原则

### 1.1 核心原则

| 原则 | 说明 |
|------|------|
| **单一入口** | 所有执行必须通过 LangGraph，无例外 |
| **统一编排** | LangGraph 是唯一的编排引擎，禁止直接调用 Agent |
| **意图先行** | IntentParserAgent 是所有工作流的第一个节点（CLI 命令除外） |
| **智能路由** | OrchestratorAgent 负责工作流规划和动态决策 |
| **状态驱动** | 所有数据通过 EvaluatorState 传递，禁止全局变量 |
| **并行安全** | 双引擎字段前缀隔离（`cicd_*` / `ai_*`），并行节点只回写自有字段 |
| **真相源单一** | 结构化事实走 `*_assembled_data`，文本（`merged_response`）仅用于展示 |
| **Agent基类** | 所有 Agent 必须继承 BaseAgent，通过 `safe_run()` 调用 |

### 1.2 禁止事项

| 禁止 | 原因 |
|------|------|
| ❌ 直接调用 Agent（`agent.run()`） | 必须用 `agent.safe_run()`，否则丢失 trace/校验/错误兜底 |
| ❌ 绕过 LangGraph | 破坏单一入口原则 |
| ❌ 在 CLI 层处理业务逻辑 | CLI 只负责输入/输出 |
| ❌ 使用全局状态 | 状态难以追踪和调试 |
| ❌ 使用 `ThreadPoolExecutor` | 无法关联 LangSmith trace，必须用统一并发工具 |
| ❌ 直接使用 `RunnableParallel` | 应通过 `parallel_execute` 工具类 |
| ❌ Agent 不继承 BaseAgent | 破坏架构一致性 |
| ❌ 从 `merged_response` 反向提取结构化事实 | 应消费 `cicd_assembled_data` / `ai_assembled_data` |

### 1.3 统一并发工具

所有并发执行必须使用统一工具类（`src/evaluator/utils/concurrency.py`）：

```python
from evaluator.utils import parallel_execute

tasks = [lambda: task1(), lambda: task2(), lambda: task3()]
results = parallel_execute(tasks, max_concurrent=4)
```

- ✅ 自动使用 `RunnableParallel` 关联 LangSmith trace
- ✅ 自动分批执行限制并发数
- ✅ 统一维护，避免重复实现

### 1.4 Agent 分类

| 类别 | 说明 | 示例 |
|------|------|------|
| **入口 Agent** | 解析用户意图 | IntentParserAgent, InputAgent, LoaderAgent |
| **编排 Agent** | 规划工作流、动态决策 | OrchestratorAgent, IntelligencePipeline |
| **分析 Agent（双引擎）** | CICD / AI 架构分析主入口 | CICDAgent, AIAgent |
| **审查 Agent** | 报告验证、幻觉修复 | ReviewerAgent, ReportFixApplyAgent |
| **输出 Agent** | 报告生成、对比 | ReporterAgent, CompareAgent |
| **智能 Agent** | 异步增强（相似检索/建议/反思） | StorageAgent, RecommendationAgent, ReflectionAgent |
| **处理 Agent** | 处理简单命令 | 11 个 HandlerAgent |
| **验证 Agent** | 错误处理、状态验证 | ErrorHandlerAgent, StateValidationAgent |
| **CICD 子 Agent** | CI/CD 分析子任务（13 个 Agent 类 + 编排器，编译为 11 个图功能节点 + retry/fail_finalize） | DataExtractionAgent / LLMMultiRoundAgent / LLMBatchAgent / QualityCheckAgent 等 |
| **AI 子 Agent** | AI 分析子任务（13 个 Agent 类 + 编排器） | AIDataExtractionAgent / AILLMBatchAgent / AIQualityCheckAgent 等 |

---

## 二、架构层次

```
┌──────────────────────────────────────────────────────────────────┐
│ Layer 0: 用户层                                                   │
│   CLI / Python API / LangGraph Studio                            │
│   职责: 接收用户输入，调用 Layer 1，展示结果                        │
│   禁止: 业务逻辑处理、直接调用 Agent                                │
└──────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────┐
│ Layer 1: 编排层                                                   │
│   LangGraph（唯一编排引擎）                                        │
│   └── core/graphs/main_graph.py   # 主入口图                      │
│       └── Wrapper Sub-Graph: CICD / AI（prep→core→finalize）     │
│   职责: 编排 Agent 执行顺序，管理状态流转                           │
│   禁止: 业务逻辑实现                                               │
└──────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────┐
│ Layer 2: Agent 层                                                 │
│   IntentParser → Orchestrator → 双引擎分析 → Review → Report      │
│   职责: 实现具体业务逻辑                                           │
│   约束: 必须继承 BaseAgent，通过 safe_run() 调用                    │
└──────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────┐
│ Layer 3: 基础设施层                                                │
│   StorageManager / LLMClient / Skills / BackgroundTasks          │
│   职责: 提供基础能力                                               │
└──────────────────────────────────────────────────────────────────┘
```

---

## 三、双引擎工作流

**子图 Harness 流水线全景**（CICD / AI 共用骨架，差异已标注；各阶段细节见 3.1–3.6）：

```mermaid
flowchart TD
    START([进入子图<br/>project_path + storage_dir]) --> S1

    subgraph S1["① 提取 &amp; 上下文压缩"]
        DE["DataExtraction<br/>结构化 ci_data / ai_data + 调用关系图"]
        PLAN["AnalysisPlanning<br/>构建 global_context · 按文件类型压缩<br/>token 预算 → 多轮/batch 切分"]
        DE --> PLAN
    end

    subgraph S2["② 多轮 · 全局骨架"]
        MR["LLMMultiRound<br/>CICD 5轮 / AI 3轮 · 连续对话累积"]
        MRC{{"MultiRoundCheck<br/>轮次内容 + 覆盖率<br/>⚡ batch 前 fast-fail 省token"}}
        MR --> MRC
    end

    BIB["③ BatchInputBuild 契约网关<br/>显式交接 · 禁止隐式会话状态泄漏"]

    subgraph S4["④ Batch 明细 + Tool Use 补证"]
        BA["Batch 并发 parallel_execute×4<br/>CICD 按 workflow / AI 每 item 一批"]
        TU["Tool Use 循环 ≤15迭代 + 超时<br/>CICD 两阶段 A/B · 10 tools(含 repo live-read)<br/>AI 单通道 · 5 tools · 配额去重"]
        BA --> TU
    end

    subgraph S5["⑤ 组装真相源 + 多层校验"]
        MG["ResultMerging → cicd/ai_assembled_data"]
        QC{{"QualityCheck<br/>contract + final validation<br/>ci_data 权威重建 · 丢弃 LLM 幻觉边"}}
        MG --> QC
    end

    RT["⑥ RetryHandling · 重试决策<br/>CICD 计算 5 种 retry_mode/entry_stage（子图内总回 multi_round）<br/>AI selective_batch(只补缺失item) 已生效<br/>配额递减 + hint 注入"]
    OUT(["StageOrganization → Summary → Report"])

    S1 --> S2
    MRC -- 失败 --> RT
    MRC -- 通过 --> BIB --> S4
    TU --> MG
    QC -- 失败 --> RT
    QC -- 通过 --> OUT
    RT -. "按 failure_scope 精准回灌" .-> S2
```

### 3.1 主工作流

```
用户输入
    │
    ▼
intent_parser ──► orchestrator ──(route_intent)──┐
                                                  │
   ┌─────────────────────────────────────────────┴──────────────────────┐
   │  analyze        compare    list/info/delete/help/insights/...      │
   ▼                                                                     ▼
 input → loader ──(route_after_loader)──► [cicd ‖ ai] ──► finalize   对应 Handler
                              │                                  │
                              │ run_cicd/run_ai 控制引擎开关       ▼
                              │                            reviewer ──(fix/retry/pass)──► report_fix_apply / cicd / ai / reporter
                              │                                                        │
                              ▼                                                        ▼
                          (错误→error_handler)                                       reporter → END
```

- **并行触发**：`route_after_loader` 按 `run_cicd` / `run_ai` 返回 `["cicd","ai"]`，两个子图同时运行（见 3.3）。
- **汇聚**：CICD 与 AI 子图完成后都流向 `finalize`，由 `finalize_node` 汇总双引擎状态，再路由到 `reviewer` 或 `error_handler`。
- **双检查**：`reviewer` 对 CICD + AI 两份报告分别校验，按 policy 决定修复/重试/通过（见 3.4）。

### 3.2 Wrapper Sub-Graph 模式

CICD 与 AI 子图**共用 `prep → core → finalize` 三段包装骨架**（包装层成对实现：`_cicd_prep`/`_ai_prep`、`_cicd_finalize`/`_ai_finalize`）；但 **core 内部多处不对齐**（summary/organize 顺序相反、check 路由双层 vs 单层、fix 路径仅 CICD 等，详见 §3.7）：

| 阶段 | CICD | AI | 职责 |
|------|------|-----|------|
| **prep** | `_cicd_prep` | `_ai_prep` | 引擎开关（`run_cicd`/`run_ai`）检查、`project_path` 前置检查、Reviewer 外层重试预处理、计数器重置 |
| **core** | `cicd_core`（嵌入 `CICDOrchestrator.graph`） | `ai_core`（嵌入 `AIOrchestrator.graph`） | 编排好的子图，LangGraph Studio 可展开查看内部子 Agent |
| **finalize** | `_cicd_finalize` | `_ai_finalize` | 选择性字段提取（只回写本引擎拥有的字段，保证并行安全） |

- `prep` 阶段若判定跳过（开关关闭或路径缺失），直接走 `finalize`，不进入 `core`。
- `core` 是各 orchestrator 编译后的子图，作为单一节点嵌入主图。
- 该包装同时服务于「CLI 可运行」与「Studio 节点可展开高亮」。

### 3.3 并行安全机制

`cicd` 与 `ai` 可在同一 step 并行执行，靠两条规则避免 LangGraph 的 `InvalidUpdateError`：

1. **选择性字段提取**：`_select_cicd_output` / `_select_ai_output`（及对应的 `_*_finalize`）只回写**本引擎拥有的字段**，不展开 `**state`。
   - CICD 回写：`cicd_analysis`、`ci_data`、`cicd_assembled_data`、`cicd_rounds_data`、`cicd_report_md`、`architecture_json`、`analysis_summary`、`section_assignment_result`、`report_artifacts`、`contract_check_result`、`validation_result`、`errors` 等。
   - AI 回写：`ai_data`、`ai_assembled_data`、`ai_rounds_data`、`ai_report_md`、`ai_analysis_summary`、`ai_quality_check_result`、`errors` 等。
2. **全字段 `keep_last` reducer**：`EvaluatorState` 所有字段显式声明 reducer（业务字段用 `merge_errors`/`merge_steps`/`merge_warnings`，其余用 `keep_last`）。显式声明后，并行节点同时写同一 key 不会报错。

> 新增并行分析器时，必须遵守同样的「字段前缀隔离 + 不展开 `**state`」约定（见 `main_graph.py:272-275` 注释）。

### 3.4 双检查回流（Reviewer）

`route_after_reviewer` 按 `review_result.decision` 分流：

| decision | 路由 | 含义 |
|----------|------|------|
| `fix` | `report_fix_apply` | 报告存在幻觉，进入修复（**仅 CICD 触发**；AI 见下注） |
| `retry` | `cicd` 或 `ai`（独立判断） | 分析质量不达标，按引擎各自重试 |
| `pass` | `reporter` | 校验通过，生成报告 |

`retry` 时根据 `cicd_review_result.needs_retry` / `ai_review_result.needs_retry` 与各自的 `*_reviewer_retry_count < 3` **独立**决定重做哪一个引擎——即 CICD 可重试而 AI 直接通过，反之亦然。`report_fix_apply` 成功后回 `reviewer` 复检，重试耗尽则回对应引擎或放行 `reporter`。

> **fix 路径的双引擎差异（重要）**：`fix` 决策与 `report_fix_apply` 节点**仅 CICD 走**（reviewer `_review_cicd_report` 可产 `decision=fix`）。AI 侧 `_review_ai_report` **不返回 decision**，而是 **inline 自愈**（`_fix_ai_evidence_paths` 直接删除虚构证据路径）并把 `evidence_fabricated` **降级为 warning**——既不触发 fix 也不触发 retry。`_merge_review_results`（`reviewer_agent.py:1326`）仅认 CICD 侧的 `decision=="fix"`。即：CICD 报告幻觉走 plan/apply 两阶段修复，AI 报告幻觉走静默删除 + 降级。

### 3.5 CICD 子图内部流水线

`CICDOrchestrator` 编排（`agents/cicd/`）：

```
extract → plan → [multi_round → multi_round_check] → [batch_input_build → batch]
        → merge → check → retry? → summary → organize → report
```

- `extract`：DataExtractionAgent 提取 CI/CD 配置（GitHub Actions 深度分析 + 10+ 平台配置提取）。
- `plan`：AnalysisPlanningAgent 决定多轮/分批策略，产出全局上下文。
- `multi_round` / `batch`：LLMMultiRoundAgent 产出全局骨架，LLMBatchAgent 产出 workflow/script 明细。
- `merge`：ResultMergingAgent 组装出唯一结构化真相源 `cicd_assembled_data`。
- `check`：QualityCheckAgent 双层校验（contract check + final validation）。
- `summary`：CICDSummaryGenerationAgent 生成评分与建议（Tool Use 模式）。
- `organize`：StageOrganizationAgent 按 `section_assignment_result` 重组阶段。
- `report`：ReportGenerationAgent 基于 `report_artifacts` 渲染 Markdown。

> 内部还有 `MultiRoundCheckAgent`（多轮质量校验，在 `cicd/__init__.py` 已导出，顶层 `agents/__init__.py` 未导出）。CICD 的「多轮→分批输入契约」构建逻辑**内联在 orchestrator**（无独立 `BatchInputBuildAgent` 文件）；AI 侧有独立的 `AIBatchInputBuildAgent`——**此处双引擎不完全对称**。

#### 结构化真相源与契约（CICD）

- `cicd_assembled_data`：**唯一最终结构化真相源**；`merged_response` 仅作展示/调试。
- `cicd_retry_result`：**唯一重试决策对象**（含 `requested`/`retry_mode`/`retry_reason`/`failure_scope`/`exhausted` 等）。
- `report_contract`：冻结的报告章节契约；`report_artifacts`：Markdown/HTML/JSON 的共同输入。
- `section_assignment_result`：section/workflow 归属的单一真相源（主路径），regex 仅作兼容降级。
- `batch_input_context`：多轮→分批的显式输入契约；多轮对分批的影响必须通过显式 state 字段传递，禁止隐式 LLM 会话上下文。
- 双层校验：Contract Check（分批前，判输入合法性）与 Final Validation（assembly 后，判产物完整性）必须分离。
- 报告冻结章节：`项目概述` / `CI/CD 整体架构图` / `各阶段详情` / `脚本目录索引` / `关键发现和建议` / `附录`。empty-script 必须建模为合法空态。

### 3.6 AI 子图内部流水线（与 CICD 共用骨架，顺序与校验不同）

`AIOrchestrator` 编排（`agents/ai/`）：

```
extract → plan → [multi_round → multi_round_check] → [batch_input_build → batch]
        → merge → check → retry? → organize → summary → report
```

- `extract`：AIDataExtractionAgent 扫描项目 AI 配置文件（`.cursor/rules`、`AGENTS.md`、`CLAUDE.md`、`.github/copilot-instructions.md` 等），构建 item 目录。
- `plan`：AIAnalysisPlanningAgent 生成多轮 prompt 与 batch 切分。
- `multi_round` / `batch`：AILLMMultiRoundAgent + AILLMBatchAgent，AI 侧多一个 `AIMultiRoundCheckAgent`（多轮质量校验，独立成 Agent）。
- `merge`：AIResultMergingAgent 产出 `ai_assembled_data` + 摘要卡片。
- `check`：AIQualityCheckAgent 校验质量，产出 `ai_structural_features`。
- `organize`：AIStageOrganizationAgent 按 **阶段→域两层结构** 组织 item。
- `summary`：AISummaryGenerationAgent 生成评分与建议（`ai_analysis_summary`）。
- `report`：AIReportGenerationAgent 渲染 AI 工程化分析 Markdown。

AI 侧的核心结构化真相源为 `ai_assembled_data`，对应 CICD 的 `cicd_assembled_data`；`ai_retry_result` 对应 `cicd_retry_result`。AI 子图支持 Tool Use（由 `EVAL_BATCH_TOOL_USE_*` 配置控制，配额随重试递减）。

### 3.7 双引擎差异对照（共用骨架，core 不对称）

> 反复强调：双引擎**不是"对称镜像"**。共用的是四层骨架（Wrapper 三段包装 / 13 同拓扑节点 / 真相源契约对偶 `*_assembled_data`+`*_retry_result` / Reviewer 双检查 + 按引擎独立重试）；不同的既包括必然的**领域逻辑**，也包括多处**双向**的策略不对齐。修复原则：**对齐健壮一方**，但勿误以为两 core 应逐节对称。

**合理领域差异**（acceptable，非债）：数据源（`ci_data`↔`ai_data`）、多轮轮数（5↔3）、评分维度（security/best_practices↔modularity/documentation）、合并产物（CICD 有 `merged_response`、AI 无）、Tool Use 架构（两阶段补证↔单阶段主链）、quality check（主动修复↔纯校验）、报告渲染（契约式↔直渲染）、调用关系图（CICD 架构图另有产物↔AI 报告内 Mermaid）。

**未对齐债**（应对齐健壮一方）：

| 维度 | 现状 | 健壮方 |
|------|------|--------|
| selective_batch 选择性重试 | AI 有（只补缺失 item 省 token）/ CICD 无（整组重跑） | AI |
| retry_hint 注入 | **已对齐**（2026-08-05 批次2 CICD 补 `cicd_retry_hint`，对齐 AI） | — |
| report_contract 契约 | CICD 有（冻结章节）/ AI 无（靠拼接顺序） | CICD |
| rounds_data 结构化 | CICD 有（protocol_status/duration）/ AI 无（可观测性弱） | CICD |
| 健壮性兜底 | AI summary 有启发式评分 + 字段级 JSON 解析 + 截断修复 / CICD 无 | AI |
| check 结果分键 | AI 按 stage 分键（ai_multi_round_check_result/ai_quality_check）/ CICD 共享 validation_result（last-writer-wins 风险） | AI |
| summary/organize 顺序 | CICD `summary→organize` / AI `organize→summary`（都有道理，AI 依赖声明更准） | — |
| fix 路径 | 仅 CICD（plan/apply 两阶段）/ AI inline 自愈 + 降级 warning | 见 §3.4 注 |
| 外层重试入口 | CICD 三重（`route_after_cicd` 自环 + 子图内 + reviewer）/ AI 两重 | 偏 CICD 历史遗留过度工程 |

**被"对称"叙事掩盖的实现 bug**（独立于对齐，详见 [docs/ROADMAP.md](./docs/ROADMAP.md) §五）：（2026-08-05 批次2 已清 AI `SimpleToolUseMonitor`+`ai_tool_quota_per_item` 幽灵能力链）、`cicd_report_md` 路径/内容语义歧义。（2026-08-05 批次1 已清理：AI batch 键名错位 `batch_results` vs `batches` 致 summary_cards 死代码、CICD `stage_organization_agent.py` ~400 行正则重组死代码、`report_generation_agent.py` 尾部 `SummaryGenerationAgent` 死类、`AIOrchestrator._run_fallback` 绕 LangGraph 顺序降级——见 CHANGELOG 2026-08-05。）

---

**演进注**（2026-08-03 据 session 历史核实）：(1) summary 时序曾不对称（CICD 在 batch 前、AI 在 batch 后），5-20~21 方案A 已对齐（`CICDSummaryGenerationAgent` 后置 batch 用 tool use 读全量），当前两引擎 summary 都在 batch 后。(2) batch 分批策略已收敛（CICD 07-01 引入 tiktoken 向 AI 的 token 方案对齐）。(3) 6-24『对齐健壮一方』的健壮方因维度而异（retry 维度 CICD 健壮、check 维度 AI 健壮、trace 维度 CICD 健壮），非固定某一引擎。(4) 共用骨架起源 4-19（b9d640e6）：AI 设计为 CICD 同构流水线，但 4-19 即有意差异化（stage 功能域 / token 分批 / 异构数据源）。(5) mermaid 调用图点击跳转交互 AI 有、CICD 架构图无（未来 CICD 架构图交互增强方向）。详见 [docs/ROADMAP.md](./docs/ROADMAP.md) §五。

## 四、Agent 设计规范

### 4.1 BaseAgent 模板

```python
from evaluator.agents.base_agent import BaseAgent, AgentMeta

class MyAgent(BaseAgent):
    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="MyAgent",
            description="职责描述",
            category="analysis",
            inputs=["input_field"],
            outputs=["output_field"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        value = state["input_field"]
        result = self._process(value)
        # 并行节点须只回写自有字段，不要展开 **state
        return {**state, "output_field": result}
```

约束：单一职责；输入输出都走 state；返回 state 超集；不删除字段；通过 `safe_run()` 调用。

### 4.2 Agent 全量清单

> inputs/outputs 取自各 `describe()`。CICD 与 AI 子 Agent **同拓扑、字段前缀隔离**（`cicd_*` / `ai_*`），但**实现层多处不对齐**（非逐节对称，见 §3.7）。

#### 核心 Agent（18 个）

| Agent | category | 职责 | inputs | outputs |
|-------|----------|------|--------|---------|
| IntentParserAgent | entry | 解析自然语言意图 | user_input | intent, params, orchestrator_decision, needs_clarification |
| InputAgent | entry | 解析项目路径/URL | user_input, params | project_name, project_path, project_url, should_download |
| LoaderAgent | entry | 下载/克隆项目 | project_name, project_url, project_path, should_download | project_path, clone_status, storage_version_id, storage_dir |
| OrchestratorAgent | orchestration | 规划工作流、动态决策 | intent, current_step, completed_steps, errors | orchestrator_decision, current_step |
| ToolSelectionAgent | orchestration | 工具选择（**未启用**，保留） | task_description, context | selected_tools, tool_params |
| CICDAgent | analysis | CI/CD 架构分析主入口 | project_path, storage_dir, display_name | cicd_analysis, ci_data, errors |
| AIAgent | analysis | AI 工程化分析主入口 | project_path, storage_dir, display_name | ai_report_md, ai_analysis_summary, ai_data, errors |
| ReviewerAgent | analysis | CICD + AI 双重检查 | project_path（cicd_*/ai_* 可选） | review_result, review_issues, corrected_report, cicd_review_result, ai_review_result |
| ReportFixAgent | analysis | 幻觉修复（= ReportFixApplyAgent 别名） | review_issues, cicd_report_md, ci_data, architecture_json | corrected_report, architecture_json, fix_result, fix_attempt_count |
| ReportFixApplyAgent | analysis | 自动执行幻觉修复（apply 阶段） | 同上 | 同上 |
| CompareAgent | analysis | 对比两个项目（CICD / AI / both 三模式，AI 侧对齐 CICD：评分维度 + 结构健康度 + 配置差异 + 改进建议 + HTML） | project_a, project_b, version_a/b, dimensions, analysis_type(cicd\|ai\|both) | comparison_result（含 dimensions/changed_items/added_domains/removed_domains/semantic_diff/recommendations/analysis_type/ai_diff），comparison_dir |
| ReporterAgent | output | 渲染 CICD + AI 为 HTML | project_name, review_result（cicd_*/ai_* 可选） | html_report, report_path |
| StorageAgent | intelligence | 相似项目检索、趋势 | project_name, ci_data, storage_dir | similar_projects, comparison_suggestions, project_trends |
| RecommendationAgent | intelligence | 改进建议 | cicd_analysis, architecture_json | recommendations, quick_wins |
| ReflectionAgent | intelligence | 执行历史反思 | intent, cicd_analysis, errors, current_step | reflection_result |
| IntelligencePipeline | orchestration | 智能分析流水线编排 | project_name, storage_dir, cicd_analysis | similar_projects, recommendations, reflection_result |
| ErrorHandlerAgent | output | 统一错误处理 | errors | error_report, error_recoverable |
| StateValidationAgent | validation | 状态完整性验证 | current_step, completed_steps | validation_result |

#### CICD 子 Agent（13 个 Agent 类 + 编排器，编译为 11 个图功能节点 + retry/fail_finalize）

| Agent | 职责 | outputs |
|-------|------|---------|
| DataExtractionAgent | 提取 CI/CD 配置 | ci_data, ci_data_path, workflow_count, strategy |
| AnalysisPlanningAgent | 决定多轮/分批策略 | strategy, prompts, prompt_strategy |
| LLMInvocationAgent | LLM 调用**基类**（非活动图节点，被 LLMMultiRound/LLMBatch 继承；子图节点是 `invoke_multi_round` + `invoke_batch`） | llm_responses |
| LLMMultiRoundAgent | 多轮分析（骨架） | cicd_rounds_data, _parsed_main_data, _round_responses, key_configs |
| LLMBatchAgent | 分批分析（明细） | cicd_batch_outputs_data, workflow_details_data, script_analysis_data, llm_responses |
| BatchInputBuildAgent（内部） | 构建分批输入契约 | batch_input_context, cicd_stage_mapping_data |
| MultiRoundCheckAgent（内部） | 多轮质量校验 | validation_result |
| ResultMergingAgent | 组装结构化真相源 | merged_response |
| QualityCheckAgent | 双层校验 | validation_result, architecture_json_path |
| RetryHandlingAgent | 生成重试决策对象 `cicd_retry_result` | cicd_retry_result, cicd_retry_count |
| StageOrganizationAgent | 阶段重组 | merged_response |
| CICDSummaryGenerationAgent | 评分与建议 | cicd_assembled_data, analysis_summary, cicd_analysis |
| ReportGenerationAgent | Markdown 报告 | cicd_report_md |
| CICDOrchestrator | 编排器 | cicd_analysis, cicd_report_md, architecture_json |

#### AI 子 Agent（13 个 Agent 类 + 编排器）

| Agent | 职责 | outputs |
|-------|------|---------|
| AIDataExtractionAgent | 扫描 AI 配置，构建 item 目录 | ai_data, ai_item_count, ai_strategy |
| AIAnalysisPlanningAgent | 生成多轮 prompt + batch 切分 | ai_main_rounds, ai_batch_files, ai_global_context |
| AILLMInvocationAgent | AI LLM 调用入口 | ai_llm_responses, ai_domain_mapping_data |
| AILLMMultiRoundAgent | AI 多轮分析 | ai_rounds_data, ai_domain_mapping_data, ai_llm_responses |
| AIMultiRoundCheckAgent | AI 多轮质量校验 | ai_multi_round_check_result, validation_result |
| AILLMBatchAgent | AI 分批分析 | ai_batch_outputs_data, ai_llm_responses |
| AIBatchInputBuildAgent | 构建 AI 分批输入契约 | ai_batch_input_context |
| AIResultMergingAgent | 合并 batch，提取摘要卡片 | ai_assembled_data, ai_item_summary_cards |
| AIQualityCheckAgent | AI 质量检查 | ai_quality_check_result, ai_structural_features |
| AIRetryHandlingAgent | AI 子图内部重试决策 | ai_retry_result |
| AIStageOrganizationAgent | 阶段→域两层组织 | ai_organized_domain_details |
| AISummaryGenerationAgent | AI 评分与建议 | ai_analysis_summary |
| AIReportGenerationAgent | AI Markdown 报告 | ai_report_md |
| AIOrchestrator | 编排器 | ai_report_md, ai_analysis_summary, ai_domain_mapping_data |

#### 处理 Agent（11 个，均注册为主图节点）

ListHandlerAgent、InfoHandlerAgent、DeleteHandlerAgent、HelpHandlerAgent、InsightsHandlerAgent、RecommendHandlerAgent、SimilarHandlerAgent、AnalyzersHandlerAgent、VersionHandlerAgent、ClearHandlerAgent、QuitHandlerAgent。

> 注意：`agents/__init__.py` 只 re-export 了前 4 个 Handler，其余 7 个在 `handlers/__init__.py` 导出、`main_graph.py` 直接导入并注册为节点。

### 4.3 主流程调用关系

```
IntentParserAgent → OrchestratorAgent ──(route_intent)──┐
                                                         │
  analyze: input → loader → [cicd ‖ ai] → finalize → reviewer →(fix/retry/pass)→ report_fix_apply / cicd / ai / reporter → END
  compare: CompareAgent → END
  list/info/delete/help/insights/...: 对应 HandlerAgent → END
```

异步：`reporter` 完成后由 BackgroundTasks 触发 IntelligencePipeline（Storage → Recommendation → Reflection），结果写入 `insights.json`，通过 `/insights`、`/recommend`、`/similar` 查看。

---

## 五、路由设计

主图节点（24 个）：`intent_parser` `orchestrator` `validate` `input` `loader` `cicd` `ai` `finalize` `reviewer` `report_fix_apply` `reporter` `compare` `error_handler` + 11 个 handler。

| 路由函数 | 关键分支 |
|---------|---------|
| `route_intent` | 按 intent/`orchestrator_decision.next_step` 分流到各功能节点 |
| `route_after_input` | errors→error_handler；should_download→orchestrator；否则 skip→validate |
| `route_after_loader` | errors→error_handler；无 path→skip；非 analyze→orchestrator；否则按 run_cicd/run_ai 返回 `["cicd","ai"]`/`["cicd"]`/`["ai"]`/`finalize` |
| `route_after_cicd` | retry 耗尽→error_handler；retry_mode 命中→orchestrator；failed 且重试<3→cicd；no_cicd→skip；success→finalize |
| `route_after_reviewer` | fix→report_fix_apply；retry 按 cicd/ai 独立判断；pass→reporter |
| `route_after_report_fix` | fix 成功→reviewer；needs_retry/耗尽→cicd；否则→reporter |
| `route_after_finalize` | 双引擎都完成→reviewer；否则→error_handler |
| `route_after_validate` | 不合法→input；致命→end；否则→orchestrator |
| `route_error` | 致命→end；可恢复→retry(orchestrator) |
| `route_after_handler` | 有错误→error_handler；否则→end |

辅助：`finalize_node`（汇聚双引擎状态）、`prepare_cicd_reviewer_retry`、`prepare_ai_retry`（外层重试参数与配额递减）。

---

## 六、状态设计

`EvaluatorState`（`state.py`，145 个 Annotated reducer 字段）。字段按分组：

| 分组 | 主要字段 |
|------|---------|
| UI / 用户输入 | ui_manager, user_input, intent, params |
| 上下文 / 项目 / 存储 / 加载 | known_projects, context, project_name/path/url, display_name, storage_version_id, storage_dir, clone_status/error |
| CI/CD 数据 | ci_data, ci_data_path, workflow_count, actions_count |
| 分析策略 | strategy, prompts, llm_responses, merged_response, batch_files, batch_inputs, prompt_strategy, main_rounds, main_system_prompt, cicd_global_context |
| CICD 结果 | cicd_analysis, validation_result, contract_check_result, multi_round_check_result, cicd_report_md, report_html, architecture_json[_path], analysis_summary, cicd_rounds_data, cicd_batch_outputs_data, _parsed_main_data, _round_responses, batch_input_context, **cicd_assembled_data（唯一真相源）**, **cicd_retry_result（唯一重试决策）**, cicd_failure_data, report_contract, cicd_stage_mapping_data, workflow_details_data, script_analysis_data, section_assignment_result, report_artifacts, organized_stage_details, key_configs |
| AI 结果 | ai_data, ai_data_path, ai_item_count, ai_strategy, ai_global_context, ai_main_rounds, ai_main_system_prompt, ai_batch_files, ai_batch_inputs, ai_prompts, ai_prompt_strategy, ai_llm_responses, ai_rounds_data, ai_batch_outputs_data, ai_batch_input_context, ai_multi_round_check_result, ai_validation_result, ai_failure_data, **ai_assembled_data（唯一真相源）**, ai_item_summary_cards, ai_domain_mapping_data, ai_organized_domain_details, ai_retry_result, ai_missing_items, ai_analysis_summary, ai_report_md, ai_retry_count, ai_retry_hint, ai_quality_check_result, ai_structural_features |
| Review | review_result, review_issues, review_metrics, prev_review_issue_signature, corrected_report, cicd_review_result, ai_review_result, fix_result, fix_attempt_count, interactive_mode |
| 智能 Agent 输出 | similar_projects, comparison_suggestions, project_trends, recommendations, quick_wins, reflection_result, best_practices |
| 处理器输出 | list_result / info_result / delete_result / help_result / insights_result / recommend_result / similar_result / analyzers_result / version_result / clear_result / quit_result |
| 控制流 / 触发 | should_download, current_step, orchestrator_decision, run_cicd, run_ai, analysis_type, overall_status |
| 重试 | retry_count, retry_mode, retry_issues, max_retries, cicd_retry_mode/issues/count, cicd_existing_report, cicd_reviewer_retry_count, ai_retry_count, ai_reviewer_retry_count, review_retry_count |
| 对比 | project_a/b, version_a/b, dimensions, comparison_result（CICD dimensions / AI 评分维度+结构健康度 / changed_items / added_domains / removed_domains / recommendations / semantic_diff / analysis_type / ai_diff 嵌套字段，对应 `ComparisonResult` dataclass），comparison_dir |
| LLM | llm, llm_config |
| 控制流 reducer | **errors(merge_errors)**, **warnings(merge_warnings)**, **completed_steps(merge_steps)** |

Reducer：业务语义用 `merge_errors`（追加去重）/`merge_steps`（去重保序）/`merge_warnings`（追加）；其余字段统一用 `keep_last`（新值覆盖，显式声明以支持并行写入）。

---

## 七、后台任务机制

智能 Agent 通过 BackgroundTasks 异步执行（`reporter` 完成后触发），结果存入 `storage_dir/insights.json`。当前用 ThreadPoolExecutor + `parent_run_id` 关联 trace；优化方向为异步 Agent（`arun`）+ asyncio 事件循环，最终移除 ThreadPoolExecutor。

---

## 八、中断机制

支持执行中 Ctrl+C 中断（`core/interrupt.py` 的 InterruptController 单例）。Agent 在 `safe_run()` 开头检查中断；LLM 层通过关闭 httpx 连接停止等待；后台任务可 `cancel_all()`。中断后显示已运行时间、当前节点、已完成节点。

```python
from evaluator.core.interrupt import interrupt_controller, InterruptException
interrupt_controller.check()  # 在耗时操作前调用
```

---

## 九、CLI 命令

| 命令 | 说明 |
|------|------|
| `/analyze [type] <path>` | 分析项目（CICD + AI 双引擎，可按 `run_cicd`/`run_ai` 开关） |
| `/compare <a> <b>` | 对比两个项目 |
| `/list` `/show` `/delete` | 项目管理 |
| `/insights` `/recommend` `/similar` | 查看智能分析（异步生成） |
| `/analyzers` | 列出可用分析器 |
| `/help` `/version` `/clear` `/quit` | 辅助命令 |

命令补全采用声明式配置（`CommandRegistry` + `ParameterMeta` + `CompletionType`），支持项目名/版本号/维度/文件路径自动补全；新增命令只需注册元数据，补全器自动处理。

---

## 十、文件结构规范

```
src/evaluator/
├── core/
│   ├── graphs/main_graph.py     # 主图 + CICD/AI Wrapper Sub-Graph
│   ├── routes.py                # 路由函数
│   ├── interrupt.py             # 中断控制
│   └── background.py            # 后台任务（智能链，仍用 ThreadPoolExecutor，待迁 asyncio）
├── agents/
│   ├── base_agent.py            # Agent 基类（safe_run + 21 字段 metadata）
│   ├── ai_agent.py / cicd_agent.py / reviewer_agent.py / reporter_agent.py / compare_agent.py ...
│   ├── cicd/                    # CICD 子 Agent（13 类）+ CICDOrchestrator
│   ├── ai/                      # AI 子 Agent（13 类）+ AIOrchestrator
│   └── handlers/                # 11 个 Handler
├── fix/                         # 报告幻觉修复（coordinator/strategy/models，FixCoordinator 经 report_fix_apply 接入）
├── llm/                         # LLM 客户端（client.py）+ LangSmith trace（tracing.py）
├── skills/
│   ├── ci_analyzer/             # CI/CD 数据提取技能
│   └── ai_analyzer/             # AI 配置提取技能
├── utils/                       # 并发工具 parallel_execute（concurrency.py）/ prompt 工具（prompt_utils.py）
├── state.py / config.py         # 统一状态（145 字段）/ 全局配置
└── cli/app.py                   # CLI 入口
src/storage/manager.py           # StorageManager
```

---

## 十一、计划功能

- **Checkpointer**：LangGraph 状态持久化，支持断点恢复/时间旅行（本地 MemorySaver，生产可换 DB）。
- **动态工具选择**：ToolSelectionAgent 当前未启用，编排走静态 `WORKFLOW_TEMPLATES`；未来用于自定义流程/插件系统。

---

## 十二、变更记录

| 版本 | 日期 | 变更内容 |
|------|------|---------|
| 3.0.0 | 2026-06-29 | 双引擎架构（CICD + AI）；CICD/AI Wrapper Sub-Graph（**包装层对称、core 同拓扑但领域逻辑不同**，非对称镜像）；并行安全（选择性字段提取 + keep_last）；Reviewer 双检查与独立重试；状态字段扩展至 145 个 Annotated reducer 字段；Agent 清单迁入本文档 |
| 2.4.0 | 2026-04-19 | 补充 11 个 handler agents、build_batch_input 节点，更新路由表 |
| 2.3.x | 2026-04 | 触发条件修复、无效连接清理、Agent 详细说明 |
| 2.1.0 | 2026-03-21 | CLI 统一 LangGraph 工作流 |
| 2.0.0 | 2026-03-21 | 架构重构：统一 LangGraph 编排 |

---

## 十三、附录

### A. 术语表

| 术语 | 定义 |
|------|------|
| 双引擎 | CICD 架构分析 + AI 工程化分析两条**共用骨架、领域不同**的分析流水线（非对称镜像，见 §3.7） |
| Wrapper Sub-Graph | `prep→core→finalize` 三段包装的子图结构，CICD/AI 共用 |
| CICDOrchestrator / AIOrchestrator | 子图内部编排器，提供 `.graph` 供主图嵌入 |
| `*_assembled_data` | 各引擎唯一结构化真相源（`cicd_assembled_data` / `ai_assembled_data`） |
| `*_retry_result` | 各引擎唯一重试决策对象 |
| keep_last reducer | 显式声明的「新值覆盖」reducer，保证并行节点安全写入 |

### B. 相关文档

- [CLAUDE.md](./CLAUDE.md) - 开发规范（Claude Code 自动加载）
- [README.md](./README.md) - 使用说明
- [CHANGELOG.md](./CHANGELOG.md) - 更新日志
- [docs/PROJECT-VALUE.md](./docs/PROJECT-VALUE.md) - 价值亮点（架构设计思想与工程方法）
- [docs/ROADMAP.md](./docs/ROADMAP.md) - 能力演进路线图（已实现 / 待优化 / 未来演进）
- [docs/handoff.md](./docs/handoff.md) - 会话交接（活文档）
