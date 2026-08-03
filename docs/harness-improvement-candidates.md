# Harness 改进候选

> 来源：2026-07-01 绘制子图 harness 架构图时对 LLM 编排机制的审计。每条附代码证据。
> 对应架构图见 [ARCHITECTURE.md](./ARCHITECTURE.md) §3.5。

## 讨论决策（2026-07-01 逐条过完）

| # | 决策 | 方案 / 说明 |
|---|------|----------|
| #1 多轮历史压缩 | **暂不做** | 风险中高，多轮目前能跑 |
| #2 token 估算 | **做** | 换 tiktoken(cl100k_base) |
| #3 429 处理 | **做** | agent 层识别 429 / 读 Retry-After / 区分错误类型 |
| #4 daemon 线程超时 | **缓** | 异步化大改、收益低 |
| #5 CICD 选择性重试 | **需设计** | 走 feature-pipeline 细化 retry 路由 + state 重入 |
| #6 AI 契约网关 | **不做** | 单补字段无消费，要做得整套对齐 |
| #7 AI 报告契约 | **缓** | AI 报告结构稳定前不急 |
| #8 AI tool 超时 | **做** | 统一为 batch_tool_use_timeout |
| #9 AI 死代码 | **做** | 删 TOOL_DEFINITIONS + _call_llm_with_tools + _execute_tool |
| #10 max_attempts | **做** | AI 改读 config.max_retries，统一为 3 |
| #11 global_context 膨胀 | **缓** | 超大项目才暴露 |

- **确认实施（5 项）**：#2 #3 #8 #9 #10
  - ✅ #8/#9/#10 已提交（`f4af4f1`，轻量路径）
  - ✅ #2/#3 已实施（2026-07-01，完整 feature-pipeline，见 CHANGELOG 2026-07-01）
- **待启动**：#5（需设计）。
- **不做 / 缓**：#1 #4 #6 #7 #11。


## 一、上下文 / LLM 工程

### 1. 多轮对话不压缩历史
- **现象**：`chat_multi_round` 把全部历史全量 append 喂下一轮，无摘要/滑窗。
- **证据**：`src/evaluator/llm/client.py:262,281`
- **影响**：轮次多/响应长时上下文线性增长，CICD 5 轮 / AI 3 轮下来可能逼近窗口，长项目有截断风险。
- **候选方案**：对历史 AIMessage 做滚动摘要（保留最近 1-2 轮原文 + 更早的摘要），或滑窗 + 关键产物（architecture_json 等）始终内联。

### 2. token 估算过粗（chars/4）
- **现象**：统一 `estimate_token_size = len(text) // 4`。
- **证据**：`src/evaluator/utils/prompt_utils.py:11-22`
- **影响**：中文约 1 字 ≈ 1-2 token，chars/4 **严重低估**，导致中文项目的 batch 切分预算不可靠（实际超 token）。
- **候选方案**：引入 tiktoken 精确计数（或中文加权 1.5），至少对 batch 切分路径替换估算。

### 3. 无 429 / 限流专门处理
- **现象**：重试是 catch-all `except Exception` + 固定退避，不读 `Retry-After`、不区分限流/网络错误。
- **证据**：`src/evaluator/agents/cicd/llm_invocation_agent.py:1563-1569`
- **影响**：被限流时盲目重试反而加剧限流；高并发批量调用时不稳定。
- **候选方案**：捕获 429 → 读 `Retry-After` 指数退避；区分可重试（429/5xx/超时）与不可重试（4xx 鉴权）。

### 4. 超时用 daemon 线程，非真正取消
- **现象**：`_invoke_with_timeout` 开 daemon 线程跑 invoke，`thread.join(timeout)`，超时后线程仍在后台跑，靠 `_cancel` 关闭 httpx 连接间接打断。
- **证据**：`src/evaluator/llm/client.py:489-509`
- **影响**：超时后 LLM 调用仍占用连接/配额，非协程级真取消。
- **候选方案**：改用 asyncio + 真正的取消信号，或 httpx 的超时 + abort。

## 二、CICD / AI 对齐债（镜像设计的未对齐项）

> 背景：CICD/AI 曾按"镜像设计"构想，AI 较晚建。但 **2026-08-03 全阶段代码核查证实双引擎非对称镜像**——core 内多处**双向**不对齐（有些 CICD 更好、有些 AI 更好）。**完整的双引擎差异对照见 [ROADMAP §五](./ROADMAP.md) 与 [ARCHITECTURE §3.7](../ARCHITECTURE.md)**；本节仅保留 LLM 编排机制相关的 #5/#6/#7。

### 5. CICD 重试边未真正"选择性"
- **现象**：`cicd_retry_result` 定义了 5 种 retry_mode（rerun_multi_round/reassemble/rerun_batch/rerender_report/...）并记录 `retry_entry_stage`，但子图重试边**总是回到 `invoke_multi_round`**，选择性语义未生效。
- **证据**：`src/evaluator/agents/cicd/orchestrator.py:236-240`（retry 边）vs `retry_handling_agent.py:123-169`（mode 定义）
- **影响**：CICD 任何失败都从头重跑多轮，而 AI 已实现 `selective_batch`（只补缺失 item）。CICD 重试成本高。
- **候选方案**：CICD 对齐 AI 的选择性重试——按 `retry_entry_stage` 跳到对应节点（reassemble 只重组、rerun_batch 只重跑分批）。
- **范围澄清（2026-08-03 复核）**：`retry_handling_agent._build_retry_result` 已计算 `retry_entry_stage`（multi_round / assembly / batch_execute / report_generation）+ `retry_mode`；且 MultiRoundCheck 失败的 retry 触发**已通过 `validation_result.needs_retry` 桥接工作**（`multi_round_check_agent.py:76-89` 写桥接字段 → `retry_handling_agent.py:130-145` 消费），**非本项缺口**（详见 `docs/specs/fix-cicd-retry-multi-round-blindspot.md` 复核注）。本项（#5）**真正缺口**是子图内 `_route_after_retry`（`orchestrator.py:317-324`）只消费 `requested/exhausted`、总回 `invoke_multi_round`，**不消费 `retry_entry_stage`**——故 reassemble / rerun_batch / rerender_report 等粒度路由在子图内不生效，batch-only 失败也会重跑全 5 轮多轮。

### 6. AI 契约网关轻量
- **现象**：AI 的 `AIBatchInputBuildAgent` 只做存在性校验，**没有**强制 `allow_implicit_conversation_state=False`（CICD 有）。
- **证据**：`src/evaluator/agents/ai/ai_batch_input_build_agent.py:42-49` vs `cicd/llm_invocation_agent.py:152-155`
- **影响**：AI 侧多轮→batch 边界弱于 CICD，理论上有隐式会话状态泄漏风险。
- **候选方案**：AI 对齐 CICD 的契约字段与约束。

### 7. AI 无报告契约对象
- **现象**：CICD 有冻结的 `report_contract`（章节/owner/source_type），AI 没有。
- **证据**：`cicd/analysis_planning_agent.py:17-31`（CICD 有）vs AI 侧无
- **影响**：AI 报告章节无强约束，迁移/重构时易漂移。
- **候选方案**：为 AI 建立对应的报告契约。

### 8. AI tool 超时读 600s / CICD 读 300s
- **现象**：AI tool use 读 `config.llm_call_timeout`(600s)，CICD 读 `config.batch_tool_use_timeout`(300s)。已知不对称（commit `55b50db`）。
- **证据**：`src/evaluator/agents/ai/ai_llm_invocation_agent.py:46-52`
- **影响**：AI tool use 超时阈值与 CICD 不一致，行为难预测。
- **候选方案**：统一为 `batch_tool_use_timeout`。

### 9. AI 遗留 TOOL_DEFINITIONS 死代码路径
- **现象**：`ai_llm_invocation_agent.py:97-157` 有并行的旧 `TOOL_DEFINITIONS` dict + `_execute_tool`/`_call_llm_with_tools` 路径，当前激活的是 `AIToolkit` + `chat_with_tools_limited`。
- **证据**：`src/evaluator/agents/ai/ai_llm_invocation_agent.py:97-157`
- **影响**：代码冗余，维护负担，易误用旧路径。
- **候选方案**：删除死代码路径。

### 10. max_attempts 配置不一致
- **现象**：CICD max_attempts=3（`config.max_retries` 可配），AI 硬编码 2。
- **证据**：`src/evaluator/agents/ai/ai_retry_handling_agent.py:35`
- **影响**：AI 重试次数不可配，且与 CICD 不一致。
- **候选方案**：AI 改读 config。

## 三、其他

### 11. CICD global_context 超大项目可能膨胀
- **现象**：`max_workflows_single` 常量实际未在切分逻辑生效（只有 `max_workflows_batch` 起作用）；调用关系/action 统计在超大项目仍有压力。
- **证据**：`src/evaluator/skills/ci_analyzer/ci_diagram_generator.py:929-932`
- **影响**：超大项目（百级 workflow）global_context 占用偏高。
- **候选方案**：启用 `max_workflows_single` 兜底；global_context 进一步分级裁剪。

---

## 讨论优先级建议（供参考，待定）

- **高价值**：#1（历史压缩）、#2（token 估算）—— 直接影响中文/大项目准确性。
- **中价值**：#5（CICD 选择性重试）、#3（429）、#9（死代码清理）。
- **低风险清理**：#6/#7/#8/#10（对齐债，多为小改动）、#4（超时，改动较大）。
