# Eval-Agent 开发规范（Claude Code 自动加载）

> 本文件是 Claude Code 每次会话自动加载的**唯一开发规范**。详细架构见 [ARCHITECTURE.md](./ARCHITECTURE.md)，使用说明见 [README.md](./README.md)。
>
> 历史的 `AGENTS.md` 已并入本文件（规范）与 `ARCHITECTURE.md`（Agent 清单）。

## 项目简介

基于 LangGraph + LangChain 的多 Agent **CICD + AI 工程化分析双引擎**评估工具。用户通过交互式 CLI 分析开源项目的 CI/CD 配置与 AI Agent/Skill/工具配置，生成 Markdown + HTML 报告。

**技术栈**：Python 3.10+、LangGraph、LangChain、OpenAI 兼容 API、Pydantic v2、Rich

**入口**：`eval-agent` 命令 → `src/evaluator/cli/app.py` → LangGraph (`src/evaluator/core/graphs/main_graph.py`)

---

## 特性交付范式（硬规则）

任何特性诉求（新 Agent / 新功能 / 改现有代码 / 修 bug / 重构）→ 必须走范式，不许直接动手写码。纯文案/配置/typo 走轻量路径（改 → 验证 L1+L2+L3 → 提交）。

**载体原则（重要）**：本项目环境里 `.claude/skills/` 与 `.claude/agents/` **不被自动发现**（CC 限制，已实测），故范式**不依赖它们被注册**。skill/agent 文件作为**文档**被读取后贴给**派生型 subagent**（`Agent(subagent_type="general-purpose")` + Read 角色文件）；流程编排靠 **workflow 脚本**（`Workflow(scriptPath=...)`）；确定性兜底靠 **hook**。

### session 段（你在环）
1. **分流**：type(feature/bugfix/refactor) + scope + risk + needs_symmetry。high-risk 或不明 → 给用户确认。
2. **复用检查**：扫 `agents/`/`skills/`/`fix/` + `docs/reviewer-reporter-refactor-design.md`。
3. **列方案**：3-4 候选 + 代价 + 推荐。
4. **独立评审**：派 design-reviewer——`Agent(subagent_type="general-purpose", prompt="Read .claude/agents/design-reviewer.md 作为角色指令；评审：<方案>")`。逐条处理评审意见（采纳改/不采纳给理由）。
5. **外部符号核对**：涉及 LangGraph/LangChain/Pydantic API → 真环境核对，核对前标 UNVERIFIED。
6. **写实施文档**并落盘 `docs/specs/<feature>.md`（精确到 Agent/state/节点/测试边界）。

### 触发确定性核心段
实施文档就绪后，执行 `Workflow(scriptPath=".claude/workflows/implement-verify-review.wf.js", args={spec_doc:"<实施文档内容>", feature:"<特性>", type:"<类型>", spec_id:"<id>"})`。该 workflow 确定性编排：implementer 实现 → 验证四层（while 循环直到黑盒门过，≤3 次）→ code-reviewer 独立 review → doc-sync（review 报告落盘 `docs/reviews/<id>.md`）。验证不过退回人工。

### 护栏（hook 确定性兜底）
- **高风险防蔓延**：改动高风险模块（清单以 `.claude/hooks/guard_high_risk.py` 的 `HIGH_RISK_FILES`/`HIGH_RISK_DIRS` 为权威：`state.py` / `main_graph.py` / `base_agent.py` / `routes.py` / `concurrency.py` / `config.py` / `cli/app.py` / `storage/` / `llm/` / `core/interrupt.py` / `skills/ci_analyzer` / `skills/ai_analyzer`）会被 PreToolUse 拦截。需改动时：走完评审 + 用户确认后 `python .claude/hooks/debug_override.py`（带 TTL），改完 `... clear`。
- **commit 产出契约门**：提交含 `src/` 代码的 commit 时，PreToolUse hook 检查产出齐全（`docs/specs/` + 测试证据 + `docs/reviews/`），缺则拦——给流程遵循兜底。

开工前扫 `docs/pitfalls.md`。

---

## 核心约束（必须遵守）

### 架构约束

- 所有执行必须通过 LangGraph，禁止绕过
- 所有 Agent 必须继承 `BaseAgent`，通过 `safe_run()` 调用，禁止直接调用 `run()`
- CLI 层不处理业务逻辑，只负责输入/输出
- 主图定义在 `src/evaluator/core/graphs/main_graph.py`；CICD/AI 子图是 `prep→core→finalize` 包装结构，`core` 由各 orchestrator（`agents/cicd/`、`agents/ai/`）的 `.graph` 属性提供并在主图内嵌入——**这是当前唯一的图组织方式**，不要再新增独立的图定义文件
- CICD 与 AI **共用 `prep→core→finalize` 执行骨架与状态契约**，但**领域逻辑各自不同**（数据源 / 分析单元 / 输出结构 / 评分维度 / 渲染方式）；core 内部策略层多处**双向未对齐**（有些 CICD 更好、有些 AI 更好，见 [docs/ROADMAP.md](./docs/ROADMAP.md) §双引擎差异）。修复时**对齐健壮一方**，不另造一套——但勿误以为两 core 应逐节对称

### 并发约束

```python
# ✅ 必须用统一工具
from evaluator.utils import parallel_execute
results = parallel_execute([lambda: task1(), lambda: task2()], max_concurrent=4)

# ❌ 禁止
ThreadPoolExecutor(...)      # 无法关联 LangSmith trace
RunnableParallel(...)        # 应通过 parallel_execute 包装
```

> **已知例外**：`core/background.py` 后台智能链（Storage / Recommendation / Reflection）仍用 `ThreadPoolExecutor`，是本条「禁止 ThreadPoolExecutor」的**唯一在用例外**，经 `parent_run_id` 手动关联 LangSmith trace 缓解。列为待优化项，最终迁 `asyncio` / `arun`（见 [docs/ROADMAP.md](./docs/ROADMAP.md) 待优化）。新增并发代码不得再引入 ThreadPoolExecutor。

### 状态约束

- 所有字段在 `src/evaluator/state.py` 中定义，新增字段必须同步更新 `EvaluatorState`（全字段声明 reducer）
- Agent 返回必须是 state 超集：`return {**state, "new_field": value}`，不能删除字段
- **CICD 链路**：`cicd_assembled_data` 是唯一结构化真相源，`cicd_retry_result` 是唯一重试决策对象，`merged_response` 仅用于展示/调试
- **AI 链路**：`ai_assembled_data` 是唯一结构化真相源，`ai_retry_result` 是唯一重试决策对象（与 CICD 对应；双引擎共用骨架但 core 不对称，见下）
- **覆盖率校验**：item / workflow 覆盖率检查统一 100%（含 reviewer 校验），不允许 30%/70%/80% 等分歧阈值（session 3ae0bfbf line3940 决策）
- **并行节点输出约定**：`cicd` / `ai` 节点只回写自有字段（`cicd_*` / `ai_*`）+ `errors`，**不得展开 `**state`**，否则并行同时写同一 key 触发 `InvalidUpdateError`

### 禁止事项速查

| 禁止 | 原因 |
|------|------|
| `agent.run(state)` | 必须用 `agent.safe_run(state)` |
| `ThreadPoolExecutor` / 裸 `RunnableParallel` | 无法关联 LangSmith trace |
| 绕过 LangGraph 调用 Agent | 破坏单一入口原则 |
| 从 `merged_response` 反向提取结构化事实 | 应消费 `*_assembled_data` |
| 在 `report_contract` 未冻结时改动报告章节 | 破坏报告契约 |
| 让 batch 继承隐式 LLM 会话上下文 | 必须通过显式 state 字段传递 |
| 并行节点展开 `**state` | 触发 `InvalidUpdateError` |

---

## 代码复用优先

修改前必须检查：是否已有可复用代码？是否可扩展现有功能？是否有相似实现可参考？禁止直接新增代码而不分析复用可能性，禁止重复实现或创建相似但不一致的实现。

---

## 关键文件速查

| 文件 | 作用 |
|------|------|
| `src/evaluator/state.py` | 统一状态定义（EvaluatorState，145 个 Annotated reducer 字段） |
| `src/evaluator/config.py` | 全局配置（从环境变量读取） |
| `src/evaluator/agents/base_agent.py` | Agent 基类，定义 `safe_run()` |
| `src/evaluator/core/graphs/main_graph.py` | 主工作流图 + CICD/AI Wrapper Sub-Graph |
| `src/evaluator/core/routes.py` | 条件路由函数 |
| `src/evaluator/utils/concurrency.py` | 统一并发工具 `parallel_execute` |
| `src/evaluator/agents/cicd/` | CICD 子 Agent + `CICDOrchestrator` |
| `src/evaluator/agents/ai/` | AI 子 Agent + `AIOrchestrator`（与 cicd 同拓扑、前缀隔离，实现层不对齐） |
| `src/evaluator/skills/ci_analyzer/` | CI/CD 数据提取技能 |
| `src/evaluator/skills/ai_analyzer/` | AI 配置提取技能 |
| `src/storage/manager.py` | 存储管理器 |

> Agent 全量清单（含 inputs/outputs）见 [ARCHITECTURE.md §4.2](./ARCHITECTURE.md)。

---

## Agent 开发规范

必须继承 `BaseAgent`，实现 `describe()` 和 `run()`：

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
        # 并行节点只回写自有字段，不展开 **state
        return {**state, "output_field": result}
```

- 单一职责：每个 Agent 只做一件事
- 状态驱动：输入输出都通过 state
- 返回 state 超集，不删除字段，不修改其他 Agent 输出（除非明确需要）

新增 Agent 后：`agents/__init__.py` 导出 → `core/graphs/main_graph.py` 添加节点 → 更新 `ARCHITECTURE.md` Agent 清单。

---

## 状态管理规范

**字段命名**：`{agent}_result`（执行结果）、`{agent}_output`（输出数据）、`{data}_data`（原始数据）、`{data}_json`（JSON 数据）。双引擎字段强制前缀隔离：`cicd_*` / `ai_*`。

**CI/CD 链路契约**（AI 链路对应）：

- `cicd_assembled_data` 是最终结构化真相源；`ai_assembled_data` 同理
- `batch_input_context` 是多轮到分批之间的显式输入契约
- `cicd_retry_result` / `ai_retry_result` 是唯一重试决策对象
- `report_contract` 是当前报告章节契约；`report_artifacts` 是 Markdown/HTML/JSON 的共同章节真相源
- `section_assignment_result` 是 section/workflow 归属的单一真相源（主路径，regex 仅兼容降级）
- `merged_response` 仅用于展示/调试/导出，不得作为 contract check / final validation / retry / route 的主输入

**禁止**：

- 从 `merged_response` 反向提取结构化事实作为主链路
- 仅凭 prompt 文件名作为批次判断依据
- 让 reporter / reviewer 各自从 Markdown 重算归属
- 在 `report_contract` 未冻结时改动章节顺序/标题
- 让 batch 继承未声明的 previous messages / conversation history
- 在 LangGraph 之外实现 CI/CD 或 AI 正式业务编排
- 用 `cicd_analysis.status=failed` 代替统一 retry 语义

**补充**：`architecture_diagram` 是 Markdown 架构图章节的展示真相源，`architecture_json` 是 HTML/结构化消费真相源。当前 `safe_run` / Studio 子图展开的父级边界问题属待收口专项，不应继续扩大 direct `graph.invoke` 使用范围。

---

## LangSmith Trace 统一要求

- 所有 Agent 通过 `safe_run()` 统一 trace 入口
- `run()` 方法**不**添加 `@traceable()` 装饰器（避免双重 trace）
- 所有 Agent 自动包含扩展版 metadata（21 个基础字段：agent 名/类别、project 信息、执行上下文、CI-CD 信息、重试、错误/警告、存储等，见 `base_agent._collect_metadata`）；`EVAL_TRACE_DEBUG=true` 时额外含 inputs/outputs/dependencies/state_keys（共 25 字段）
- 禁止直接调用 `run()`、禁止 `ThreadPoolExecutor`

**验证清单**（开发新 Agent 时）：[ ] 继承 BaseAgent  [ ] `run()` 无 `@traceable()`  [ ] 通过 `safe_run()` 调用  [ ] LangSmith 能看到完整 trace 链路

**常见教训**：Trace 增强后若只改了 `base_agent.py` 而没检查所有调用点，会导致部分 Agent 丢失 trace。修改 base_agent 后必须 `grep -r "\.run(" src/evaluator --include="*.py"` 确认全部走 `safe_run()`。

---

## 错误处理

层次：Agent 内部捕获并记录 → Core 层路由到 `error_handler` → CLI 显示友好信息。

```python
errors = state.get("errors", [])  # reducer 字段，自动合并去重
errors.append(f"MyAgent: ErrorType: 描述")
return {**state, "errors": errors}
```

中断支持：

```python
from evaluator.core.interrupt import interrupt_controller, InterruptException
interrupt_controller.check()  # 在耗时操作前调用
```

---

## 配置管理

优先级：系统环境变量 > `.env` 文件 > 默认值。命名：`EVAL_*`（业务）、`OPENAI_*`（LLM）、`LANGCHAIN_*`（LangChain/LangSmith）。

```python
from evaluator.config import config
value = config.some_field  # 如 config.llm_call_timeout
```

完整配置项见 [README.md](./README.md) 环境变量说明。

---

## 开发流程

**添加新 Agent**：检查可复用 → 在 `agents/` 创建文件继承 BaseAgent → 实现 `describe()`/`run()` → `__init__.py` 导出 → `main_graph.py` 加节点与路由 → 更新 ARCHITECTURE.md。

**添加新功能**：确认无法扩展现有功能 → 定位层次（协调→Core、业务→Agent、工具→Skills、存储→Storage）→ 遵从架构原则 → 更新文档。

**修改现有代码**：分析影响范围 → 检查是否破坏约束 → 确保向后兼容 → 同步更新测试与文档。

---

## 开发工具

```bash
ruff check src/        # 代码检查
ruff format src/       # 格式化
pytest tests/          # 测试
mypy src/              # 类型检查
```

---

## 提交规范

每次代码修改完成后，必须执行本地 git 提交，不得遗漏。

---

## 参考文档

- [ARCHITECTURE.md](./ARCHITECTURE.md) - 架构设计 + Agent 全量清单 + 状态字段
- [README.md](./README.md) - 使用说明 + 配置项
- [CHANGELOG.md](./CHANGELOG.md) - 更新日志
- [docs/PROJECT-VALUE.md](./docs/PROJECT-VALUE.md) - 价值亮点（架构设计思想与工程方法）
- [docs/ROADMAP.md](./docs/ROADMAP.md) - 能力演进路线图（已实现 / 待优化 / 未来演进）
- [docs/handoff.md](./docs/handoff.md) - 会话交接（活文档，session 起手读）
