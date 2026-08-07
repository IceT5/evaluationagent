# Eval-Agent 价值亮点

> 本文档回答「这个项目好在哪」。它不教你怎么用（见 [README.md](../README.md)），也不解释模块怎么实现（见 [ARCHITECTURE.md](../ARCHITECTURE.md)），而是提炼这个项目**沉淀的架构设计思想与工程方法**——它们中的大部分可迁移到任何复杂的 LLM 应用项目。
>
> 建议配合本文的图向他人讲述：先讲全景图（项目长什么样），再讲双引擎（最巧妙的复用与隔离），最后讲工程方法（怎么保证可长期演进）。

---

## 〇、全景图：这个项目长什么样

```mermaid
flowchart TD
    USER([用户输入 / CLI 交互]) --> IP["intent_parser<br/>自然语言意图解析"]
    IP --> ORC["orchestrator<br/>意图→动作规划"]
    ORC -->|route_intent| VAL["validate"]
    VAL --> IN["input<br/>解析项目路径/URL"]
    IN --> LOAD["loader<br/>克隆/加载项目"]

    LOAD -->|route_after_loader 并行分发| CICD["CICD 子图<br/>CI/CD 架构分析"]
    LOAD -->|route_after_loader| AI["AI 子图<br/>AI 工程化分析"]

    CICD --> FIN["finalize<br/>双引擎结果汇聚"]
    AI --> FIN
    FIN --> REV["reviewer<br/>双引擎双检查"]
    REV -->|pass| REP["reporter<br/>Markdown + HTML 报告"]
    REV -->|fix| FIX["report_fix_apply<br/>幻觉修复"]
    REV -->|retry| CICD
    REV -->|retry| AI
    FIX --> REV
    REP --> ENDE([结束])

    ORC -->|compare| CP["compare 对比子流程"]
    CP --> ENDE
    ORC -->|命令| H["11 个命令 Handler<br/>list/info/delete/help/..."]
    H --> ENDE
```

**读图要点**：

- 一切输入都先过 `intent_parser → orchestrator`，由路由函数决定走分析、对比还是命令——**CLI、API、Studio 三种入口共用同一张图**；
- `route_after_loader` 可按 `run_cicd` / `run_ai` 开关**并行触发** CICD 与 AI 两个子图（见 §2 的并行安全设计）；
- `reviewer` 是唯一的质检关口，产出 `fix / retry / pass` 三态决策，**失败可以精确回流到对应引擎**（见 §6 重试设计）；
- 报告路径（analysis）与命令路径（handler）在图上分叉，互不干扰。

---

## 一、架构设计思想

### 1. 用「图」而不是「代码」编排 Agent

本项目没有把 Agent 编排写死在 Python 流程里，而是以 **LangGraph 图为唯一执行骨架**：

- 主图定义在 `src/evaluator/core/graphs/main_graph.py`（24 个节点：`intent_parser` / `orchestrator` / `validate` / `input` / `loader` / `cicd` / `ai` / `finalize` / `reviewer` / `report_fix_apply` / `reporter` / `compare` / `error_handler` + 11 个命令 Handler），**所有执行必须经过 LangGraph，禁止绕过**；
- CICD / AI 双引擎是 **Wrapper Sub-Graph**（`prep → core → finalize` 包装结构），`core` 由各 orchestrator 编译后嵌入主图，LangGraph Studio 可直接展开可视化；
- 条件路由（重试、失败、命令分发）全部收敛到 `core/routes.py`（`route_intent` / `route_after_loader` / `route_after_cicd` / `route_after_reviewer` / `route_error` 等十几个带 `@traceable` 的路由函数）。

**为什么这是对的**：

| 维度 | 图编排 | 代码 if/else 编排 |
|------|--------|-------------------|
| 可观测 | 每一步运行都被 LangGraph/LangSmith 记录，可回放 | 只有日志，无法重建执行轨迹 |
| 可恢复 | checkpointer + interrupt/resume 原生支持（HITL 修复依赖它） | 需要自己实现状态持久化 |
| 可扩展 | 新增能力 = 加节点 + 加路由 | 需要改一大段流程逻辑，牵一发动全身 |
| 可验证 | 图本身可编译、可 invoke、可做黑盒测试 | 流程隐藏在函数调用栈里 |

**价值**：把「流程」与「逻辑」分离——流程是图，逻辑是 Agent。这个项目用 24 个节点 + 十几个路由函数承载了 20+ Agent 的复杂编排，如果没有图，这个复杂度会变成无法维护的调用迷宫。

### 2. 双引擎：共用骨架、领域隔离（非对称镜像）

这是本项目**最核心的架构决策**。CICD 分析与 AI 工程化分析共用同一张 13 节点流水线，但领域逻辑完全独立：

```mermaid
flowchart LR
    subgraph PREP["prep（包装层）"]
        P["引擎开关检查<br/>project_path 前置<br/>计数器重置"]
    end
    subgraph CORE["core（13 节点，领域各自实现）"]
        E["extract<br/>数据提取"] --> PL["plan<br/>策略规划"]
        PL --> MR["multi_round<br/>多轮骨架"]
        MR --> MC["multi_round_check<br/>分批前 fast-fail"]
        MC -->|通过| BI["batch_input_build<br/>显式输入契约"]
        BI --> BA["batch<br/>分批明细 + Tool Use"]
        BA --> MG["merge<br/>组装真相源"]
        MG --> QC["check<br/>双层校验"]
        QC -->|失败| RT["retry<br/>重试决策"]
        QC -->|通过| OR["organize<br/>阶段组织"]
        RT -->|重试| MR
        OR --> SM["summary<br/>评分建议"]
        SM --> RP["report<br/>渲染"]
    end
    subgraph FIN["finalize（包装层）"]
        F["选择性字段回写<br/>（并行安全）"]
    end
    PREP --> CORE --> FIN
```

| 阶段 | 共用部分 | 领域差异 |
|------|---------|---------|
| **prep** | `_cicd_prep` / `_ai_prep` 成对实现 | 引擎开关、前置检查相同，但检查的具体字段不同 |
| **core** | 13 节点同拓扑（CICD 与 AI 各 13 类） | **数据源、分析单元、输出结构、评分维度、渲染方式完全不同**；节点顺序也相反：CICD 是 `cicd_summary → organize → report`（先评分后重组），AI 是 `organize → summary → report`（先重组后评分）——上图画的是 AI 顺序 |
| **finalize** | `_cicd_finalize` / `_ai_finalize` 成对实现 | 只回写各自引擎拥有的字段（见 §3 并行安全） |

**关键洞察——「非对称镜像」叙事**：这个项目最初按「镜像对称」设计双引擎（AI 是 CICD 的镜像复制），2026-08-03 全模块代码核查后**推翻了这一叙事**：core 内存在多处**双向**的策略不对齐——有些能力 AI 更强（selective_batch 选择性重试、retry_hint 注入、健壮性兜底、check 分键），有些 CICD 更强（report_contract 契约、rounds_data 结构化、fix 修复路径）。

**价值**：
1. **复用与隔离的平衡**——不复制粘贴两套流水线，也不强行让两个领域共用同一实现；
2. **诚实的工程文化**——不为了「对称好看」而掩盖差异，而是建立「对齐健壮一方，不另造一套」的修复原则（见 [ROADMAP.md](./ROADMAP.md) §五 的完整差异对照表）。这对任何多域系统都有借鉴意义：**同构 ≠ 对称**。

### 3. 状态契约：一切通过显式 state

`src/evaluator/state.py` 定义 **145 个 Annotated reducer 字段**（已核实），这是整个系统最底层的「宪法」：

```mermaid
flowchart LR
    subgraph STATE["EvaluatorState（145 个 Annotated 字段）"]
        CICDF["cicd_* 字段组<br/>cicd_assembled_data / cicd_retry_result / cicd_analysis ..."]
        AIF["ai_* 字段组<br/>ai_assembled_data / ai_retry_result / ai_analysis_summary ..."]
        SHARED["共享字段组<br/>project_path / errors / intent / merged_response ..."]
    end
    A1["CICD Agent"] -->|"{**state, cicd_x: v}"| CICDF
    A2["AI Agent"] -->|"{**state, ai_x: v}"| AIF
    A3["任意 Agent"] -->|"{**state, errors: [...]}"| SHARED
```

设计规则：

- **字段命名规范**：`{agent}_result`（执行结果）、`{agent}_output`（输出数据）、`{data}_data`（原始数据）、`{data}_json`（JSON 数据）——从名字就能推断字段用途；
- **前缀隔离**：`cicd_*` / `ai_*` 强制隔离，双引擎字段不可能互相污染；
- **Reducer 语义**：每个字段显式声明合并策略——`errors` 用 `merge_errors`（追加+去重），流程字段用 `merge_steps`，其余用 `keep_last`（新值覆盖）。**没有隐式行为，全部显式声明**；
- **超集返回**：Agent 返回值必须是 state 超集，**不得删除字段**、不得修改其他 Agent 的输出；
- **显式传递**：batch 阶段不继承隐式 LLM 会话上下文，一切通过 `batch_input_context` 等显式字段交接。

**价值**：145 个字段的契约是项目能长期多人演进而不失控的根基——每个 Agent 的输入输出写在明面上，可 grep、可校验、可审计。**对 LLM 项目尤其重要**：LLM 的输出是不可信的，显式契约让你能在不信任模型的前提下信任系统结构。

### 4. 真相源设计：只信一份结构化数据

LLM 项目最大的危险是「数据多源、各说各话」。本项目用一套「真相源」机制根除它：

```mermaid
flowchart TD
    LLM["LLM 输出（不可信、不可预测）"]
    LLM --> MERGE["ResultMerging<br/>结构化装配"]
    MERGE --> TRUTH["cicd_assembled_data / ai_assembled_data<br/>唯一结构化真相源"]
    TRUTH --> QC["QualityCheck<br/>双层校验"]
    TRUTH --> REV["Reviewer<br/>基于真相源校验报告"]
    TRUTH --> EXPORT["报告 / 对比 / 导出"]
    TRUTH -. 反例 .-> MERGED["merged_response<br/>仅用于展示/调试"]
```

核心规则：

- `cicd_assembled_data` / `ai_assembled_data`：**唯一最终结构化真相源**，报告、对比、导出全部消费它；
- `cicd_retry_result` / `ai_retry_result`：**唯一重试决策对象**，包含 `requested` / `retry_mode` / `retry_reason` / `failure_scope` / `exhausted` 等；
- `report_contract`：报告章节契约（冻结后才可渲染）；`report_artifacts`：Markdown/HTML/JSON 的共同章节真相源；
- `section_assignment_result`：章节归属的单一真相源；
- **禁止**：从 `merged_response` 反向提取结构化事实、从 Markdown 重算归属、让 reviewer 从报告反推数据。

**价值**：杜绝「从渲染结果反推事实」「多个对象各说各话」这类 LLM 项目中常见的幻觉扩散问题——LLM 输出被严格限制为「生成物」，结构真相永远来自装配层。**一句话：让 LLM 只负责生成，让代码负责真相。**

### 5. 报告契约冻结

- 报告章节在 `report_contract` 冻结前不允许改动，`report_artifacts` 是 Markdown/HTML/JSON 的共同章节真相源；
- 双层校验分离：**Contract Check**（分批前，判输入合法性）与 **Final Validation**（assembly 后，判产物完整性）是两个独立环节；
- 冻结章节：`项目概述` / `CI/CD 整体架构图` / `各阶段详情` / `脚本目录索引` / `关键发现和建议` / `附录`，empty-script 必须建模为合法空态；
- AI 报告结构未稳定前**故意不建契约**，稳定后立即补建（见 [ROADMAP.md](./ROADMAP.md) §三）——契约是「稳定后才冻结」的纪律，不是「先建了再说」。

**价值**：报告的渲染、校验、修复、对比都围绕同一契约，章节漂移问题被结构性消灭。且「契约冻结时机」本身也被治理——避免了在结构未稳定时过早冻结。

### 6. 重试是「有决策的重试」，不是盲目重跑

LLM 应用的重试难点：**失败可能发生在任何阶段，盲目重跑浪费 token 且可能无效**。本项目的重试是一个完整的决策体系：

```mermaid
flowchart TD
    FAIL["失败/校验不通过"] --> CLASSIFY{"失败类型"}
    CLASSIFY -->|LLM 可重试错误| RETRYABLE["LLMRetryableError<br/>429 / 5xx / 超时 / 连接"]
    CLASSIFY -->|LLM 致命错误| FATAL["LLMFatalError<br/>401 / 400 / 配置错"]
    CLASSIFY -->|质量校验失败| QC["QualityCheck / Reviewer 决策"]
    QC -->|contract 问题| MODE1["rerun_multi_round<br/>回 multi_round 阶段"]
    QC -->|assembly 问题| MODE2["reassemble<br/>回 merge 阶段"]
    QC -->|batch 问题| MODE3["rerun_batch<br/>回 batch 阶段"]
    QC -->|渲染问题| MODE4["rerender_report<br/>回 report 阶段"]
    QC -->|缺失 item| MODE5["selective_batch（AI）<br/>只补缺失 item，省 token"]
    RETRYABLE --> BACKOFF["指数退避 + 尊重 retry_after"]
    FATAL --> ABORT["终止，不浪费配额"]
```

机制细节：

- **5 种重试模式**：`retry_mode`（rerun_multi_round / reassemble / rerun_batch / rerender_report / selective_batch）× `entry_stage`（multi_round / assembly / batch_execute / report_generation）组合出「精确重试到哪一步」；
- **配额递减**：重试次数有上限（业务 `max_retries=3`、LLM `llm_max_retries=5`），`*_retry_result.exhausted` 标记终止，防止无限烧钱；
- **retry_hint 注入**：把前轮错误的摘要注入下一轮 prompt（`previous_issues[:5]`），让 LLM 带着「上次哪里错了」的信息重试，而非空手重跑；
- **AI selective_batch**：批处理失败时只重跑缺失的 item，而不是整组重跑——token 节省是量级的；
- **双引擎独立重试**：reviewer 决策 `retry` 时，CICD 与 AI 各自独立判断 `needs_retry`，可一引擎重试、另一引擎直接通过；
- **失败粒度分级**：LLM 错误分为可重试（429/5xx/超时）与致命（401/400），致命错误**直接终止**不浪费配额。

**价值**：重试是有成本预算、有方向、有提示的精准操作，而非「失败就再来一遍」的碰运气。这套机制把一个 5-20 轮 LLM 调用的分析流程的成本失控风险，从「必然」变成了「不可能」。

### 7. LLM 工程化健壮性：把「模型不稳定」当基础设施问题对待

```mermaid
flowchart LR
    subgraph TOKEN["Token 预算"]
        T1["tiktoken 精确计数<br/>非字符数估算"]
        T2["max_single_prompt_ratio=0.7<br/>单次调用占输出预算比"]
        T3["max_batch_prompt_ratio=0.5<br/>批次调用占预算比"]
    end
    subgraph ERR["错误分类"]
        E1["LLMRetryableError<br/>429(尊重 retry_after) / 5xx / 超时 / 连接"]
        E2["LLMFatalError<br/>401 / 400 / 协议错"]
    end
    subgraph BATCH["分批策略"]
        B1["max_workflows_single=20<br/>单次 prompt 最大工作流数"]
        B2["max_workflows_batch=10<br/>每批工作流数"]
        B3["超 20 → 自动分批<br/>每批独立 LLM 调用"]
    end
    TOKEN --> CALL["LLM 调用"]
    ERR --> CALL
    BATCH --> CALL
```

- **tiktoken 精确计数**：用 token 而非字符数做预算，多轮/分批的切分基于真实 token 消耗；
- **错误分类 + 指数退避**：`classify_llm_error` 把底层异常分类为可重试/致命，重试延迟 = base × attempt，429 响应尊重服务端 `retry_after`；
- **prompt 占比控制**：`max_single_prompt_ratio` / `max_batch_prompt_ratio` 防止 prompt 挤占输出空间——这是大量 LLM 项目「输出被截断」的隐蔽根因，本项目把它做成配置项；
- **超时控制**：LLM 调用超时（600s）、HTTP 请求超时（300s）、git 克隆超时（300s）分层配置。

**价值**：LLM 项目 90% 的「跑不通」问题来自 token 超限、限流、超时、截断。本项目把这四个问题全部基础设施化——不是遇到了才修，而是从架构层面防住。

### 8. 质量校验与幻觉防御：两层质检 + 权威重建

```mermaid
flowchart TD
    LLM["LLM 报告"] --> CONTRACT["Contract Check<br/>分批前：输入合法性<br/>（格式/范围/覆盖率 100%）"]
    CONTRACT --> BATCH["Batch 执行"]
    BATCH --> ASSEMBLY["组装真相源"]
    ASSEMBLY --> FINAL["Final Validation<br/>assembly 后：产物完整性"]
    FINAL -->|通过| REVIEWER["Reviewer 独立复核"]
    FINAL -->|失败| RETRY["精确重试"]
    REVIEWER -->|发现幻觉| FIX["修复"]
    REVIEWER -->|通过| DONE["出报告"]
```

- **双层校验分离**：contract check 与 final validation 是两个独立环节，分别在「分批前」与「组装后」——分批前的失败快速止损（fast-fail），组装后的失败兜住完整性；
- **覆盖率统一 100%**：item / workflow 覆盖率检查统一 100% 门槛（含 reviewer 校验），不允许 30%/70%/80% 之类的分歧阈值——要么全覆盖，要么重来；
- **ci_data 权威重建**：QualityCheck **丢弃 LLM 生成的 trigger 边**（LLM 最易幻觉的地方），按 `workflow.triggers` 重建 trigger→workflow、按 `jobs.calls_workflows` 重建 workflow→workflow——**幻觉边被结构性删除，而非提醒后保留**；
- **Reviewer 双引擎双检查**：CICD 用 LLM 提取 job + 确定性校验（以 `ci_data` 为 ground truth 逐一比对报告声称的 workflow/job/step），AI 用纯确定性 7 项校验（不做 LLM 复核，防同源误差）；产出 `fix / retry / pass` 三态决策；
- **HITL 交互式修复**：`fix` 决策触发 `report_fix_apply`（plan → apply 两阶段），经 LangGraph `interrupt` + checkpointer 挂起，用户确认修复方案后 resume——**LLM 幻觉的终局是人工裁决，不是自动覆盖**。

**价值**：这是把「LLM 会幻觉」当作必然前提做的设计——不指望模型诚实，而是**让系统有能力发现幻觉、精确重试、必要时请人工裁决**。

### 9. 并发与可观测性不妥协

```mermaid
flowchart LR
    subgraph PAR["并发（统一入口 parallel_execute）"]
        P1["RunnableParallel 分批<br/>max_concurrent 控制"]
        P2["保持结果顺序"]
        P3["自动关联 LangSmith trace"]
    end
    subgraph SAFE["并行安全（两条铁律）"]
        S1["选择性字段回写<br/>不展开 **state"]
        S2["全字段 keep_last reducer<br/>并发写同 key 不报错"]
    end
    subgraph TRACE["可观测（safe_run 统一入口）"]
        T1["21 个基础 metadata 字段<br/>（调试模式 25 个）"]
        T2["@traceable 动态包装"]
        T3["默认 hide io 防 zstd OOM"]
    end
    PAR --> SAFE --> TRACE
```

- **统一并发工具 `parallel_execute`**：内部用 `RunnableParallel` 分批执行（`max_concurrent` 控制），**保持结果顺序**、自动关联 trace——禁止裸 `ThreadPoolExecutor`（无法关联 LangSmith trace）与裸 `RunnableParallel`（应通过本工具包装）；
- **并行安全的两条铁律**（CICD 与 AI 同时运行的根基）：
  1. 并行节点只回写自有字段（`cicd_*` / `ai_*`），**不得展开 `**state`**——否则并行同时写同一 key 触发 `InvalidUpdateError`；
  2. 全字段显式 reducer（`keep_last` 等），声明后并行写同 key 不再报错；
- **唯一例外被显式标注**：`core/background.py` 的后台智能链仍用 `ThreadPoolExecutor`，是「禁止」条目的唯一在用例外，经 `parent_run_id` 手动关联 trace 缓解，并列为待优化项（最终迁 `asyncio`）——**例外不偷偷扩散**；
- **统一 trace 入口 `safe_run()`**：所有 Agent 经它执行，自动携带 21 个基础 metadata 字段（agent 名/类别、项目信息、执行上下文、CI/CD 信息、重试、错误/警告、存储信息等，`EVAL_TRACE_DEBUG=true` 时 25 个含 inputs/outputs/dependencies/state_keys），`run()` 本身不加 `@traceable` 避免双重 trace。

**价值**：并发、trace、可观测性是架构的一等公民，不是后补的装饰。「并行时数据不打架 + 打架了能查 trace 定位」——这两个问题在 LLM 多 Agent 项目里是最常见的翻车点。

### 10. 错误处理分层 + 可中断 + 版本化存储

**错误处理三层结构**：

```
Agent 内部 → 捕获并记录（errors 字段，merge_errors 追加去重）
   ↓
Core 层   → 路由到 error_handler（route_error：retry / recover / end）
   ↓
CLI 层    → 显示友好信息（不暴露堆栈）
```

**可中断**：`core/interrupt.py` 提供 `InterruptController`（interrupt / check / reset / register_callback），耗时操作前调用 `check()` 即可被 Ctrl+C 优雅中断——LLM 调用动辄几分钟，不可中断的 CLI 是不可用的 CLI。

**版本化存储**：`storage/manager.py` 实现项目版本管理——版本号**数值序排序**（`v9 < v104`，字符串排序会错）、`latest` 软链（Windows 无权建链接时降级为 copytree）、项目索引持久化。分析多次 = 版本递进，可回滚可对比。

---

## 二、工程方法（怎么做出来的）

### 1. 特性交付范式：先评审、后实施、再验证

任何新功能/修复/重构走固定流水线，**不许直接动手写码**：

```mermaid
flowchart TD
    REQ["特性诉求"] --> SPLIT["① 分流<br/>类型/风险/复用检查<br/>high-risk 给用户确认"]
    SPLIT --> REUSE["② 复用检查<br/>扫 agents/skills/fix + 设计文档"]
    REUSE --> PLAN["③ 列 3-4 候选方案<br/>代价 + 推荐"]
    PLAN --> DR["④ design-reviewer 独立评审<br/>逐条处理意见"]
    DR --> VERIFY["⑤ 外部符号核对<br/>LLM/LangGraph API 真环境核对"]
    VERIFY --> SPEC["⑥ 写实施文档并落盘<br/>docs/specs/&lt;feature&gt;.md"]
    SPEC --> WF["⑦ implement-verify-review workflow<br/>确定性编排"]
    WF --> IMP["implementer 实现"]
    IMP --> V["四层验证（≤3 次）"]
    V -->|不过| IMP
    V -->|过| CR["code-reviewer 独立 review"]
    CR --> DOC["⑧ doc-sync<br/>review 落盘 docs/reviews/"]
    DOC --> COMMIT["提交（产出契约门）"]
```

**价值**：写码之前先有被独立评审过的方案和落盘的实施文档——「想清楚再动手」被流程固化，而不是靠个人自觉。**这套范式本身就是项目价值的一部分**：它把「AI 辅助开发」从「帮我写代码」升级为「有评审、有验证、有文档的工程流水线」。

### 2. 验证四层：L1 静态 / L2 单测 / L3 契约 / L4 黑盒门

```mermaid
flowchart TB
    L1["L1 静态<br/>ruff check / format"]
    L2["L2 单测<br/>pytest 全量 143 个"]
    L3["L3 契约审计<br/>safe_run 调用点 grep<br/>状态契约 / 禁止事项<br/>双引擎对称 audit"]
    L4["L4 全量黑盒门<br/>patch LLM 客户端 + FakeLLMClient<br/>+ cassette replay<br/>create_main_graph().invoke<br/>验证报告结构契约"]
    L1 --> L2 --> L3 --> L4
```

- **L1**：ruff 静态检查（0 新增 lint 即过）；
- **L2**：pytest 单测（当前 143 个全绿）；
- **L3**：契约审计——grep 全部 `safe_run()` 调用点（禁止裸 `.run()`）、核对状态契约与禁止事项速查表、双引擎对称性 audit；
- **L4**：**最有特色的一层**——patch 掉 `get_default_client` + `FakeLLMClient` + cassette replay，直接调 `create_main_graph().invoke` 跑**完整主图**，验证报告结构契约，**不依赖真 LLM 与网络**。

**价值**：L4 把「整图跑通且报告结构正确」做成可离线、可重复的自动化门禁，规避了 LLM 应用「没法测」的普遍困境。**LLM 项目也可以有确定性验证**——秘诀是把「模型输出」替换为「录制的响应」，测试的是图、状态、契约这些确定性部分。

### 3. 护栏 hook：高风险模块防蔓延 + 提交契约门

- **高风险清单**（`state.py` / `main_graph.py` / `base_agent.py` / `routes.py` / `concurrency.py` / `config.py` / `cli/app.py` / `storage/` / `llm/` / `core/interrupt.py` / `skills/` 等，以 `.claude/hooks/guard_high_risk.py` 为权威）被 PreToolUse hook 拦截——要改必须先走完评审 + 用户确认 + TTL override；
- **commit 产出契约门**：提交含 `src/` 代码时必须带齐产出（spec + 测试证据 + review），缺则拦。

**价值**：把「高风险模块要谨慎」「提交要完整」从口头约定变成系统强制。改动会被自动化工具拦截并引导走正确流程——这正是「流程固化」的最终形态。

### 4. 教训沉淀：pitfalls 教训库 + 活文档 handoff

- `docs/pitfalls.md`：每个踩坑按「症状 / 根因 / 修法 / ref」四段记录，开工前必扫（如：`ci_data` 改路径导致的连锁受损、langsmith env `lru_cache` 静默失效、test 路径硬编码等）；
- `docs/handoff.md`：活文档，session 起手读、结束时更新，只写「当前状态 / 下一步 / 阻塞项 / 环境关键事实」；
- 文档事实必须逐一核实源码（路径/配置/产物不能靠推测）——这是用血泪换来的纪律（README 曾漏 `cicd/` 子目录、ReporterAgent 曾虚构 `workflow_details.json`）。

**价值**：项目踩过的坑以结构化形式沉淀，**同一个坑不会踩第二次**——这是团队项目最有价值的资产之一，比代码复用更稀缺。

### 5. 诚实的债务管理

- `docs/ROADMAP.md`：已实现 / 待优化 / 未来演进三态视图；
- 「已搁置 / 否决方向」独立成节，**避免重复提议**——被证伪的方向（如 CICD retry 盲区、harness #5）连同理由归档保留，防止后人重走弯路；
- harness 改进候选逐条记录决策（做/缓/不做 + 理由）；
- 死代码分批清理（2026-08-05 批次1/2 已清约 1000+ 行），并有对应 spec + review 存档；
- **已知例外显式标注**（如 background.py 的 ThreadPoolExecutor），债务不隐身。

**价值**：债务管理的关键不是「零债务」，而是「**每个债务都有记录、有理由、有去向**」——审代码的人能区分「刻意为之」与「历史包袱」。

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

**价值**：每个文档解决一个问题、面向一类读者，不重叠、不缺失——新成员从「用什么」到「为什么」到「怎么改」都有对应文档。

---

## 三、给他人讲述的建议（快速导航）

| 听众 | 讲哪节 | 用什么图 |
|------|--------|---------|
| 技术评审 / 架构师 | §1 图编排、§2 双引擎、§3 状态契约、§4 真相源 | 全景图 + 双引擎图 |
| LLM 应用开发者 | §6 重试、§7 工程化健壮性、§8 幻觉防御 | 重试决策图 + 校验图 |
| 团队负责人 | 二、工程方法（范式 / 四层验证 / hook / 债务） | 范式 workflow 图 |
| 新人 | 〇 全景图 + §5 报告契约 + §10 存储 | 全景图 |

---

## 四、一句话总结

> Eval-Agent 不只是一个评估工具，它演示了**如何用图编排 + 状态契约 + 真相源隔离 + 多层校验**构建一个大规模 LLM 多 Agent 系统，以及**如何用评审流水线 + 四层验证 + 教训库**让这样的系统可长期演进。
>
> 架构思想可迁移，工程方法可复制——这两点正是本项目最大的价值。
