# 陷阱记录（Pitfalls）

> 摔过的跤。**新坑加最上面。** 开工前扫一眼相关条目，别重复踩；调试卡住翻一翻可能正中。
> 每条：症状 → 根因 → 修法/教训 → ref。

---

## implement-verify-review workflow 在 implementer 空跑（零 src 改动）时仍 fan-out verify→review→doc-sync
- **症状**：批次2（spec `docs/specs/batch2-override-window.md`，需触 `state.py`/`main_graph.py`/`routes.py` 高风险）触发 `implement-verify-review` workflow，implementer **未产出任何 src 改动**（`git diff HEAD` 全空，源码核查 `SimpleToolUseMonitor`/`ai_tool_quota_per_item`/`max_iterations=15`/`cicd_retry_hint`/`cicd_failure_data` 清空全部原状未改），但 workflow 仍继续走 verify（L1 在空 diff 上 vacuous-PASS）→ code-reviewer（verdict=fail，无物可审）→ doc-sync。**同一 spec 连续发生两次**（commit `6d7e3fd` 自述「implementer 偏离未实施」，重跑仍空），override 窗口（`.claude/.debug-override` TTL token）开了却没被用到。
- **根因**：workflow 编排缺一道**「implementer 输出非空」门**——在 implementer 与 verify/review 之间没有校验 `changed_files` 非空且命中 spec 声明的 scope（本例 spec 明列触 `state.py` 等高风险，结果这些文件一行未动也照常推进）。空 diff 让 L1/L4 退化为 vacuous-PASS，无法拦；reviewer 被迫对一个不存在的实现下 fail，白烧一轮 review + 一个 override 窗口。
- **修法/教训**：① `implement-verify-review.wf.js` 在 implementer 返回后、fan-out 前，断言 `git diff --stat HEAD -- src/` 非空 **且** 命中 spec 声明的 scope 文件（至少一个）；空则**直接 abort 回人工**并报「implementer produced no src changes」，勿进 verify/review。② implementer subagent 角色指令应强制要求返回**非空的 changed_files 列表**且每项对应真实文件编辑（不是计划/声明），空列表即自我失败。③ 触高风险需 override 的 spec，开 override 后验「高风险文件是否真在 diff 里」，没动 = override 未被使用，触发告警。④ review fail 后勿在同一 session 内盲目重跑同一 spec——先人工确认 implementer 是否真执行（或 workflow 是否传错了 spec/feature 入参导致 implementer 跳过 src 编辑）。
- **ref**：spec `docs/specs/batch2-override-window.md`；review `docs/reviews/batch2-override-window.md`（verdict=fail，第二次空跑）；commit `6d7e3fd`（第一次空跑自述）；`.claude/workflows/implement-verify-review.wf.js`

---

## 删/并 Agent 或改落盘路径后，tests/ 的 import 与硬编码路径不会被自动发现（回归静默逃过四层验证）
- **症状**：`pytest tests/` 全绿，但实际有两个测试文件已坏：`tests/test_full_analysis.py` collection 即 `ImportError`（被 pytest 在更外层 try/except 吞了，不显眼）；`tests/agents/cicd/test_cicd_agents.py::test_run_persists_architecture_json` 跑过但断言的 `tmp_path/"architecture.json"` 不存在（实际写在 `tmp_path/"cicd"/"architecture.json"`）。**verify L4 黑盒门不经这些测试路径，bug 全部逃过**。
- **根因**：先前 commit `ad7a926` 把 `ArchitectureValidationAgent` 删并入 `QualityCheckAgent`，并修改了 architecture.json 的落盘路径到 `cicd/` 子目录——但**未同步 grep `tests/` 里的 import 与硬编码路径**。这正撞上 CLAUDE.md memory `feedback_cli_parse_contract` 记的同类缺口：「verify L4 黑盒门不经 <某层>，<该层> bug 会逃过四层验证」——这里被逃过的是 tests/ 集合层。
- **修法/教训**：**删/并/重命名 Agent、模块，或改任何落盘路径后，必须** `grep -rn "<OldClassName>\|<old_path>" tests/`，逐一确认 import、断言路径、fixtures 同步。仅跑 `pytest` 不够——collection 错误若被外层吞掉，单个文件坏掉也不显眼；要观察「收集到的用例数」是否异常下降。**对称扩展**既有教训「改 base 层/状态字段必须 grep 全部调用点」：删 Agent 是它的镜像（src 侧删，tests 侧也要跟删）。CLAUDE.md「添加新 Agent」流程有「更新 ARCHITECTURE.md」，但**删 Agent 没有对称的「更新 tests/」步骤**——这是个流程 gap，靠本条 pitfalls 兜。
- **ref**：commit `ad7a926`（删 ArchitectureValidationAgent）；`tests/test_full_analysis.py`（删 import + Step 6）；`tests/agents/cicd/test_cicd_agents.py:294`（路径修正）；CHANGELOG 2026-08-05「commit 产出契约门 + 测试修复」

---

## LangGraph state 字段从未被写入时读作 0，state.get("k", default) 静默返回 0（CICD retry max_retries 早耗尽根因）【已修复 2026-08-04】
- **症状**：`/analyze` 大体量项目（如 pytorch）时 MultiRoundCheck 失败后 CICD retry **只跑 1 次**就退出（"[FAIL] CICDAnalysis: check 重试耗尽 (1 次)，退出子图"），不生成报告；reviewer 永远强制 pass（不触发 fix/retry）。CICD retry 多版本"从未真正工作过"。**纯静默失效**：无报错、无异常、无 TypeError。
- **根因**：`state.max_retries`（`state.py:186`，`Annotated[int, keep_last]`）是 LangGraph int channel，但 cli `initial_state`（`cli/app.py` ~15 处）**从不写入它**（`grep -rn '"max_retries"\s*:' src/evaluator` 全项目无 dict-literal 写入点，只有声明 + 本地变量赋值）。未赋值的 int channel 在 state dict 中表现为 **0**（机制未核对 LangGraph 源码，标 UNVERIFIED；但行为实测确定——若为 None 则 `1 > None` 抛 TypeError 而崩，实测是 `exhausted=True` 不崩，故值必为数值 0）。`retry_handling_agent.py:172` 与 `reviewer_agent.py:915` 用 `state.get("max_retries", 3)` 读——**`dict.get` 对"键存在、值=0"返回 0，不用默认 3** → retry 首次失败 `1 > 0` 即耗尽；reviewer `0 >= 0` 永远 pass。对照：AI 侧 `ai_retry_handling_agent.py:37`、`orchestrator_agent.py:169/235` 直接读 `config.max_retries`，**无此 bug**。
- **修法/教训**：业务上限/阈值类常量**直接读 `config`**（`config.max_retries if config else 3`），不要依赖"应该在 initial_state 里被写入的 state 字段"——一旦无人写，channel 初值会让 `state.get(k, default)` 的 default 形同虚设且**无报错**。判断某 state 字段是否真有人写：`grep -rn '"<field>"\s*:' src/evaluator --include="*.py"`（找 dict literal 写入）+ 核 cli initial_state；只读 state.py 声明会被骗。修后 `state.max_retries` 变死字段，应在声明处加注释防回退。**机制层教训**：LangGraph channel 的"未赋值"≠ Python dict 的"键缺失"；对数值类型尤其危险（0 是合法值，既不会被 default 兜住，也不会触发异常，纯静默）。
- **修复状态**：【已修复 2026-08-04】`retry_handling_agent.py` + `reviewer_agent.py:915` 改读 `config.max_retries if config and HAS_CONFIG else 3`（不再读 state.max_retries 死字段）；`state.py:186` 加死字段警示注释防回退；回归测试 `tests/test_cicd_retry_max_retries.py`（3 用例含图级 retry 循环）全过；code-review verdict=pass。**已知副作用**：CICD retry 现真实消耗 `config.max_retries`=3 次配额（覆盖率类失败 LLM 成本 ×3），属 config 预期行为。
- **ref**：`state.py:186`；`retry_handling_agent.py:172`；`reviewer_agent.py:915`；`cli/app.py` initial_state；`ai_retry_handling_agent.py:37`（对照：直接读 config 无 bug）；`orchestrator_agent.py:169/235`；spec `docs/specs/fix-cicd-retry-max-retries-zero.md`；review `docs/reviews/fix-cicd-retry-max-retries-zero.md`；实测脚本 `.claude/scripts/verify_retry_no_max.py`

---

## 子类覆盖 run() 时遗漏迁移父类 run() 的业务逻辑（CICD Phase B 补证丢失）
- **症状**：CICD 报告（`CI_ARCHITECTURE.md` / `report.html` / `ci_data.json`）的 workflow 章节**完全没有** Phase B tool use 补证，但 `cicd/llm_response.md` 的「## 增量补证（Tool Use）」章节正常存在（补证被生产了却没进报告）。
- **根因**：拆分 `LLMInvocationAgent → (LLMMultiRoundAgent + LLMBatchAgent)` 时，子类 `LLMBatchAgent` 覆盖了 `run()` 但漏迁父类 `run()` 末尾的 **B4 补证回挂块**（把 `entity_tool_outputs[].incremental_markdown` 写回 `workflow_details_data.workflow_entries[wf].detail_markdown`）。父类 `LLMInvocationAgent.run` 的 B4 逻辑正确，但 `self.invocation` 是 `orchestrator.py` 的孤儿对象、从未 `add_node`，`run()` 永不执行。主图实际走 `LLMBatchAgent.run` → 补证只进了展示用 `merged_response`（`ResultMergingAgent` 独立拼装），没进结构化真相源 `workflow_details_data`，渲染端只读结构化字段 → 报告 0 命中。**静默失效**：无报错、无异常，补证生产日志正常，只是渲染端拿不到。
- **修法/教训**：子类覆盖 `run()` 时，必须 **diff 父类 `run()` 的全部业务步骤**，逐一确认迁移或显式调用；不能只迁「主流程」漏掉「回挂/后处理」这类尾部逻辑。grep 字段名（见下条「改 base 层」）抓不到这类 bug——它是**步骤遗漏**不是字段改名。拆分类后用一个最小端到端跑（断言下游结构化字段含父类原产出）做回归，比单测更能暴露此类静默回归。**判断某 Agent 路径是否活跃**：`grep -rn "add_node" src/evaluator/core` 看节点名是否真挂上图；只看类继承链会被孤儿对象误导。
- **ref**：`llm_invocation_agent.py` `_attach_supplements_to_workflow_details` + `LLMBatchAgent.run` / `LLMInvocationAgent.run`；`orchestrator.py` `self.invocation` 孤儿；spec `docs/specs/fix-cicd-tooluse-supplement-missing.md`；CHANGELOG 2026-08-04

---

## [模板] 标题
- **症状**：
- **根因**：
- **修法/教训**：
- **ref**：

---

## 改 base 层/状态字段必须 grep 全部调用点（ci_data -> ci_data_path 连锁受损）
- **症状**：为规避 LangSmith trace OOM 把 `ci_data` 从 state 移除改 `ci_data_path`（路径），当时判断「不影响功能」，实际 ReviewerAgent 缺 report_md、ReporterAgent 缺 review_result、架构图/触发条件丢失等大面积功能受损。
- **根因**：`ci_data` 是多个 Agent 的输入，改成 `ci_data_path` 后未读路径重新加载的 Agent 拿不到数据。改 base 层/状态字段时只看改点，没 grep 全部消费方。
- **修法/教训**：改 `state.py` 字段 / `base_agent.py` / 任何被多 Agent 消费的契约字段前，必须 `grep -r "<field>" src/evaluator --include="*.py"` 列出全部调用点，逐一确认改造或兼容。状态字段是 Agent 间的隐式契约，改字段名/形态等于破坏契约。
- **ref**：session 1aa386f5（2026-05-01）；CLAUDE.md 状态约束

## Tool use 技术路线：全面替代静态 prompt 会失控，回归「静态为主 + tool 辅助」
- **症状**：04-30 全面用 tool use 替代静态 prompt，05-01 即出现无限循环 + 输出质量恶化，反复修复不生效（tool use 返回 2chars 疑似失败）。
- **根因**：静态 prompt 对结构化内容（CICD YAML）已稳定；tool use 适合弥补 extraction 截断（读 script/外部 ci config），但全面替代后 LLM 行为不可控。两条路线各有适用域，强行二选一导致失控。
- **修法/教训**：技术路线不要非此即彼。CICD 用「静态 prompt 为主 + tool use 辅助（Phase B entity 级补证）」；AI 因内容是异构自然语言文档才主用 tool use（配额 20 次）。选路线要基于内容特性，且改路线后要跑实测验证不回归。
- **ref**：session 44c3ae05（2026-05-02 回调）；CHANGELOG 2026-05；ARCHITECTURE §3.7 Tool Use 架构差异

## CICD retry 多源触发链——MultiRoundCheck 失败经 validation_result 桥接，非独立分支
- **症状**：审 CICD retry 时以为「MultiRoundCheck 失败在 `_build_retry_result` 没有独立 if 分支 = 盲区 = 失败不重试」，据此草拟 spec 要在最前面加 `multi_round_check` 第一优先级分支。
- **根因**：误判。MultiRoundCheck 失败**不是**靠 `multi_round_check_result` 字段直接进 retry 决策，而是 `MultiRoundCheckAgent.run` 失败时**同时写三个字段**：`multi_round_check_result.status=failed` + `validation_result={needs_retry:True, failure_scope:"multi_round"}` + `cicd_failure_data`（`multi_round_check_agent.py:76-89`）。`_build_retry_result` 的 `elif validation_result.needs_retry` 分支（`retry_handling_agent.py:130-145`）消费 `failure_scope=="multi_round"` → 设 `retry_mode=rerun_multi_round`、`requested=True`。故失败 **IS** 触发重试，「盲区」不成立。
- **修法/教训**：写或审 retry 决策时，先 grep 上游 Agent **写了哪些触发字段**，确认 retry_handling 是直接读还是经桥接字段间接读，勿见到「无独立分支」就判盲区。若强加重复分支，会与既有桥接语义重叠、`trigger_source` 漂移。CICD retry 真正缺的不是「触发」而是「`retry_entry_stage` 粒度路由子图内不生效」（harness #5）。
- **ref**：`multi_round_check_agent.py:76-89`；`retry_handling_agent.py:130-145`；原 `docs/specs/fix-cicd-retry-multi-round-blindspot.md`（前提错误的 spec，2026-08-03 复核加注后 2026-08-05 归档删除）

## langsmith env 读取带 lru_cache，环境变量“先查后设”会静默失效
- **症状**：`tracing.py` 的 `_apply_default_hide_io()` 已执行并设了 `LANGSMITH_HIDE_INPUTS=true`，但 `langchain_core` 全局 cached client 的 `_hide_inputs` 仍为 `False`——OOM 防护静默失效，无任何报错。
- **根因**：`langsmith` 的 `ls_utils.get_env_var('HIDE_INPUTS')` 带 `@functools.lru_cache(maxsize=100)`。若该 key 在 `_apply_default_hide_io()` 设值**之前**被任何代码查询过（首次查询读到 None 被缓存），之后再把环境变量设为 `true` 也不会重新读，Client 的 hide 默认值永远是缓存里那份 None/False。
- **修法/教训**：依赖"import 时设 langsmith 环境变量"的防护（如 `LANGSMITH_HIDE_INPUTS/OUTPUTS`）时，不仅要早于 Client 首次创建，更要**早于任何 `get_env_var('HIDE_INPUTS')` 查询**。当前 codebase 导入图无此提前查询（防护正常生效），但属于隐式脆弱性。未来若新增早期 langsmith env 查询（如 conftest、env printer、启动时诊断打印），必须确认其晚于 `evaluator.llm` 导入；或主动调 `langsmith.utils.get_env_var.cache_clear()` 消除对导入顺序的依赖。debug 时直接 assert `get_client()._hide_inputs is True` 验证真生效。
- **ref**：`src/evaluator/llm/tracing.py` `_apply_default_hide_io()`；spec `docs/specs/fix-langsmith-trace-oom.md` §7；review `docs/reviews/fix-langsmith-trace-oom.md`

## both 模式组合时各子路径各自落盘，产生报告孤儿【已修复 2026-07-02】
- **症状**：`/compare A B --type both` 跑完，`comparison_dir` 指向 CICD 的对比目录，但 AI 的 `compare.html/md` 找不到、终端也不链接。
- **根因**：组合型逻辑（`_run_both_compare`）先后调用 `_run_cicd_compare` + `_run_ai_compare`，两者各自 `storage.save_comparison(...)` → 各生成独立 `comparison_id` 与 `comparisons/<id>/` 目录。返回的 `comparison_dir` 继承自 CICD 结果（`**cicd_result`），AI 那份落盘在另一个 id 下，永不展示、不链接。违反单一真相源 / 单一报告产物精神。
- **修法/教训**：组合路径不要让被组合的子路径各自落盘。应合并成一个 `comparison_result` 后**只 `save_comparison` 一次**（或把 save 逻辑抽成内部方法由组合者复用单一 id）。新写组合分支时先问：每个子路径会不会各自写盘？组合返回的 id/dir 是否覆盖了所有产物？
- **当前实现（已修）**：`compare_agent.py` 引入 `_persist` 参数（`:141`/`:318`），`_run_both_compare` 两次子对比均 `_persist=False`（不落盘），合并 md/html 后 `:505` 单次 `save_comparison`，孤儿问题不再存在。commit `57b2aee`。
- **ref**：`compare_agent.py` `_run_both_compare` / `_run_cicd_compare` / `_run_ai_compare`；review `docs/reviews/compare-cli-fixes.md`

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
