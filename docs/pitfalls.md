# 陷阱记录（Pitfalls）

> 摔过的跤。**新坑加最上面。** 开工前扫一眼相关条目，别重复踩；调试卡住翻一翻可能正中。
> 每条：症状 → 根因 → 修法/教训 → ref。

---

## [模板] 标题
- **症状**：
- **根因**：
- **修法/教训**：
- **ref**：

---

## 从 merged_response 反向提取结构化事实
- **症状**：报告/重试/路由逻辑基于错误事实，难复现，偶发。
- **根因**：从展示用的 `merged_response` 反向提取结构化事实，而非消费真相源 `*_assembled_data`。
- **修法**：主链路（contract check / final validation / retry / route）消费 `cicd_assembled_data` / `ai_assembled_data`；`merged_response` 仅用于展示/调试/导出。
- **ref**：CLAUDE.md 状态管理规范

## 并行节点写同 key 出错 / 字段被意外覆盖
- **症状**：并行节点返回时报错，或某字段被另一个节点的返回静默覆盖。
- **根因**：并行节点展开 `**state` 回写了非自有字段；或新字段没在 `state.py` 声明 reducer。
- **修法**：并行节点（`cicd` / `ai` 节点）**只回写自有字段**（`cicd_*` / `ai_*` + `errors`），不展开 `**state`；新增字段在 `state.py` 用 `Annotated[类型, reducer]` 声明（业务用 `merge_*`，其余 `keep_last`）。
- **ref**：CLAUDE.md 状态约束 / 并发约束

## 改了 base_agent.py 后部分 Agent 丢失 LangSmith trace
- **症状**：改了 `base_agent.py` 的 trace 逻辑后，部分 Agent 在 LangSmith 看不到完整链路。
- **根因**：只改了基类，没检查所有调用点是否仍走 `safe_run()`（有人用了裸 `.run()`）。
- **修法**：改 `base_agent.py` 后必须 `grep -rn "\.run(" src/evaluator --include="*.py" | grep -v safe_run | grep -v subprocess.run | grep -v mermaid.run | grep -v "^\s*#"`，确认除 `base_agent.py` 的 `self.run(state)`（safe_run 内部合法）外无裸 `.run(`。
- **ref**：CLAUDE.md LangSmith Trace 统一要求

## 用了 ThreadPoolExecutor / 裸 RunnableParallel 导致 trace 断链
- **症状**：并发执行的 Agent 在 LangSmith 上 trace 无法关联。
- **根因**：用了 `ThreadPoolExecutor` 或裸 `RunnableParallel`，绕过了统一并发工具。
- **修法**：并发一律用 `from evaluator.utils import parallel_execute`。
- **ref**：CLAUDE.md 并发约束
