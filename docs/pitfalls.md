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

## langsmith env 读取带 lru_cache，环境变量"先查后设"会静默失效
- **症状**：`tracing.py` 的 `_apply_default_hide_io()` 已执行并设了 `LANGSMITH_HIDE_INPUTS=true`，但 `langchain_core` 全局 cached client 的 `_hide_inputs` 仍为 `False`——OOM 防护静默失效，无任何报错。
- **根因**：`langsmith` 的 `ls_utils.get_env_var('HIDE_INPUTS')` 带 `@functools.lru_cache(maxsize=100)`。若该 key 在 `_apply_default_hide_io()` 设值**之前**被任何代码查询过（首次查询读到 None 被缓存），之后再把环境变量设为 `true` 也不会重新读，Client 的 hide 默认值永远是缓存里那份 None/False。
- **修法/教训**：依赖"import 时设 langsmith 环境变量"的防护（如 `LANGSMITH_HIDE_INPUTS/OUTPUTS`）时，不仅要早于 Client 首次创建，更要**早于任何 `get_env_var('HIDE_INPUTS')` 查询**。当前 codebase 导入图无此提前查询（防护正常生效），但属于隐式脆弱性。未来若新增早期 langsmith env 查询（如 conftest、env printer、启动时诊断打印），必须确认其晚于 `evaluator.llm` 导入；或主动调 `langsmith.utils.get_env_var.cache_clear()` 消除对导入顺序的依赖。debug 时直接 assert `get_client()._hide_inputs is True` 验证真生效。
- **ref**：`src/evaluator/llm/tracing.py` `_apply_default_hide_io()`；spec `docs/specs/fix-langsmith-trace-oom.md` §7；review `docs/reviews/fix-langsmith-trace-oom.md`

## both 模式组合时各子路径各自落盘，产生报告孤儿
- **症状**：`/compare A B --type both` 跑完，`comparison_dir` 指向 CICD 的对比目录，但 AI 的 `compare.html/md` 找不到、终端也不链接。
- **根因**：组合型逻辑（`_run_both_compare`）先后调用 `_run_cicd_compare` + `_run_ai_compare`，两者各自 `storage.save_comparison(...)` → 各生成独立 `comparison_id` 与 `comparisons/<id>/` 目录。返回的 `comparison_dir` 继承自 CICD 结果（`**cicd_result`），AI 那份落盘在另一个 id 下，永不展示、不链接。违反单一真相源 / 单一报告产物精神。
- **修法/教训**：组合路径不要让被组合的子路径各自落盘。应合并成一个 `comparison_result` 后**只 `save_comparison` 一次**（或把 save 逻辑抽成内部方法由组合者复用单一 id）。新写组合分支时先问：每个子路径会不会各自写盘？组合返回的 id/dir 是否覆盖了所有产物？
- **ref**：`compare_agent.py` `_run_both_compare` / `_run_cicd_compare`(`:268`) / `_run_ai_compare`(`:406`)；review `docs/reviews/compare-cli-fixes.md` blocker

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
