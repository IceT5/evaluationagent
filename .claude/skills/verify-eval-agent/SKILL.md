---
name: verify-eval-agent
description: >-
  Eval-Agent 改动的外部终态验证。跑四层：L1静态(ruff/format，mypy可选) L2单测(pytest)
  L3契约(safe_run grep/状态契约/禁止事项/双引擎对称audit) L4全量黑盒门(graph.invoke+LLM mock+结构契约)。
  在 feature-pipeline 的验证步骤、或任何需要确认"代码真生效"时使用。
---

# 外部终态验证（四层）

**核心信条**：前 3 层是"内部自洽"，全绿只是回声；**L4 才是"外部终态黑盒门"**（单测绿 ≠ eval-agent 真能跑出对的报告）。

逐层跑，**任意层不过即 FAIL 并列出失败项**。最后给四层 PASS/FAIL 总表。

## L1 静态
```
ruff check src/           # 必跑
ruff format --check src/   # 必跑
mypy src/                  # 可选：仅当 mypy 已安装；未装则跳过，不作硬门（dev 依赖只有 pytest+ruff）
```

## L2 单测
```
pytest tests/ -q
```

## L3 契约（内部自洽 + 对称硬契约）
1. **safe_run 一致性**：
   ```
   grep -rn "\.run(" src/evaluator --include="*.py" | grep -v safe_run | grep -v subprocess.run | grep -v mermaid.run | grep -v "^\s*#"
   ```
   预期：除 `base_agent.py` 的 `self.run(state)`（safe_run 内部合法，全局唯一例外）外无命中。
2. **状态契约**：新增字段在 `state.py` 声明 `Annotated[类型, reducer]`；Agent 返回 state 超集；并行节点只回写自有字段。
3. **禁止事项速查表**：逐条对照 `CLAUDE.md`（无 ThreadPoolExecutor/裸 RunnableParallel/绕过 LangGraph/从 merged_response 提取/并行展开 **state/report_contract 未冻结改章节）。
4. **★ 双引擎对称 audit（硬契约，per-instance）**：
   ```
   git -C "${CLAUDE_PROJECT_DIR}" diff --name-only HEAD   # 取本次改动文件
   ```
   - 改了 `src/evaluator/agents/cicd/X_agent.py` ⟹ 必须也改 `src/evaluator/agents/ai/ai_X_agent.py`（或明确确认本次属该引擎专有能力）。
   - 反之亦然。
   - **缺对称即 FAIL**。注意：对称是"能力对称"非"文件一一对应"（AI 侧多 `ai_batch_input_build_agent`），按能力判断。

## L4 全量黑盒门（外部终态，确定性）
**不驱动交互式 CLI**（`cli/app.py` 是 prompt_toolkit REPL + 真 LLM + 中途 `input()` 人机中断，subprocess 驱动不可靠）。改为 **Python 层调图 + mock LLM**：

1. **fixture**：`tests/fixtures/sample_project/`（最小 `.github/workflows/*.yml` + 一个 AI 配置文件）。若不存在，本次先建。
2. **LLM mock/record-replay**：用 VCR.py 或自建 cassette 录制 LLM 响应，L4 **重放**（确定性，不真调 `OPENAI_API_KEY`）。
3. **调图**（模板来自 `cli/app.py:872`）：
   ```python
   from evaluator.core.graphs import create_main_graph
   graph = create_main_graph(llm_config={...mock...})
   initial_state = {
       "user_input": "<fixture路径>", "intent": "analyze",
       "params": {"project": "<fixture路径>"},
       "orchestrator_decision": {"intent": "analyze", "params": {"project": "<fixture路径>"},
                                  "confidence": 1.0, "needs_clarification": False, "next_step": "input"},
       "llm_config": {...}, "known_projects": [], "context": {},
       "current_step": "", "completed_steps": [], "errors": [], "warnings": [],
       "interactive_mode": False, "run_cicd": True, "run_ai": True,
   }
   final_state = graph.invoke(initial_state, config={})
   ```
4. **结构契约断言**（不判 LLM 值对错——LLM 抖动无 oracle；判**结构**）：
   - `final_state["errors"]` 为空
   - `cicd_assembled_data` / `ai_assembled_data` 的 key 齐全且类型对（**双引擎都产出**）
   - `report_artifacts` 生成（MD/HTML/JSON 章节齐）
   - `report_contract` 字段存在
   - **per-instance 断言**（绝不用 any/best/全局聚合掩盖单个失败）。

## 输出
```
L1 静态:     PASS/FAIL  (详情)
L2 单测:     PASS/FAIL  (详情)
L3 契约:     PASS/FAIL  (含对称 audit 结果)
L4 全量黑盒: PASS/FAIL  (结构契约逐项)
─────────────────────────
总体验证:    PASS  仅当四层全 PASS
```
