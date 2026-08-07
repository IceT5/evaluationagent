---
name: verify-eval-agent
description: >-
  Eval-Agent 改动的外部终态验证。跑四层：L1静态(ruff/format，mypy可选) L2单测(pytest)
  L3契约(safe_run grep/状态契约/禁止事项/双引擎对称audit) L4全量黑盒门(patch get_default_client+FakeLLMClient+cassette+结构契约)。
  在 feature-pipeline 的验证步骤、或任何需要确认"代码真生效"时使用。
---

# 外部终态验证（四层）

**核心信条**：前 3 层是"内部自洽"，全绿只是回声；**L4 才是"外部终态黑盒门"**（单测绿 ≠ eval-agent 真能跑出对的报告）。

逐层跑，**任意层不过即 FAIL 并列出失败项**。最后给四层 PASS/FAIL 总表。

## L1 静态

**只校本次改动的 `src/**/*.py`**（含未跟踪新文件）。`src/` 有大量历史 baseline 噪音，全量扫会把与本次无关的存量问题算成回归——L1 的本意是"本次改动没引入静态问题"，不是"清理全仓历史"。
```bash
# 取本次改动的 src/ 下 .py 文件（tracked 改动 + untracked 新增），与 L3 对称 audit 同口径
changed=$( { git -C "${CLAUDE_PROJECT_DIR}" diff --name-only HEAD; \
             git -C "${CLAUDE_PROJECT_DIR}" ls-files --others --exclude-standard; } \
           | grep '^src/.*\.py$' | sort -u )
```
- `changed` 为空 ⟹ **L1 vacuous-PASS**（本次未动 `src/`，没有静态回归可言）。
- 非空 ⟹
  ```
  ruff check $changed           # 必跑
  ruff format --check $changed  # 必跑
  mypy $changed                 # 可选：仅当 mypy 已安装；未装则跳过，不作硬门（dev 依赖只有 pytest+ruff）
  ```
历史 baseline 清理是独立议题，不在本门校验范围内。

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

**不驱动交互式 CLI**（`cli/app.py` 是 prompt_toolkit REPL + 真 LLM + 中途 `input()` 人机中断，subprocess 驱动不可靠）。改为 **Python 层调图 + mock LLM**。

### 关键事实（已核对源码，勿臆断）
- 图里的 LLM 实例来自 `get_default_client()`（`core/graphs/main_graph.py:160`），**`llm_config` 参数不用于建 LLM**。
- `get_default_client()`（`llm/client.py`）从 `DEFAULT_MODEL`/`LLM_PROVIDER`/`OPENAI_API_KEY` 等环境变量建 `LLMClient`，**初始化即连真 API**（缺 key 会 raise）。
- `LLMClient` 核心方法：`.chat(prompt, system_prompt)->str`、`.chat_multi_round(rounds, system_prompt, timeout)->(responses, durations)`、`.chat_with_tools_limited(...)`。
- 所有 agent 经 `XxxAgent(llm=llm)` 注入同一个 client。所以 **patch 掉 `get_default_client` 就能截获全部 LLM 调用**。

### mock 方案：patch get_default_client + FakeLLMClient + cassette
1. **mock 点**（pytest monkeypatch，patch main_graph 里导入的名字）：
   ```python
   monkeypatch.setattr("evaluator.core.graphs.main_graph.get_default_client",
                       lambda: FakeLLMClient("tests/fixtures/llm_cassette.json"))
   ```
   ⚠️ patch 的是 `evaluator.core.graphs.main_graph.get_default_client`（模块级导入名），**不是**源头 `evaluator.llm.get_default_client`。
2. **FakeLLMClient**：duck-type `LLMClient`——`__init__` **不读 key、不建 ChatOpenAI**；实现 `.chat()`/`.chat_multi_round()`/`.chat_with_tools_limited()`，从 cassette 依次返回固定响应。
3. **cassette 格式**（明确，JSON，按调用顺序）`tests/fixtures/llm_cassette.json`：
   ```json
   {"single": ["第1次chat响应", "第2次chat响应"],
    "multi_round": [["round1resp","round2resp"], ["round1resp"]]}
   ```
   （`single` = `.chat()` 依次出队；`multi_round` = 每次 `.chat_multi_round()` 出一个列表。）
4. **录制**：写一个 record 模式包装（或脚本）——首次设真 `OPENAI_API_KEY` 跑一次，把每次 LLM 响应按序写进 cassette；之后 **cassette 提交 git，replay 模式跑**（无 key、无网、确定性）。

### fixture（样例）
`tests/fixtures/sample_project/`：
- `.github/workflows/ci.yml`（最小 workflow）：
  ```yaml
  name: CI
  on: [push]
  jobs:
    test:
      runs-on: ubuntu-latest
      steps:
        - uses: actions/checkout@v4
        - run: npm install
        - run: npm test
  ```
- 一个 AI 配置文件：**先核对 `skills/ai_analyzer` 实际扫描哪些文件类型**（核对前标 UNVERIFIED），放一个最小样本（常见候选：`.github/copilot-instructions.md` / `CLAUDE.md` / `.cursor/rules`）。

### 调图
```python
from evaluator.core.graphs import create_main_graph
graph = create_main_graph()   # get_default_client 已被 patch 成 FakeLLMClient
initial_state = {
    "user_input": str(fixture_path), "intent": "analyze",
    "params": {"project": str(fixture_path)},
    "orchestrator_decision": {"intent": "analyze", "params": {"project": str(fixture_path)},
                              "confidence": 1.0, "needs_clarification": False, "next_step": "input"},
    "llm_config": {}, "known_projects": [], "context": {},
    "current_step": "", "completed_steps": [], "errors": [], "warnings": [],
    "interactive_mode": False, "run_cicd": True, "run_ai": True,
}
final_state = graph.invoke(initial_state, config={})
```
（initial_state 模板来自 `cli/app.py:872`；`run_cicd`/`run_ai`/`interactive_mode` 等字段在 `state.py` 已声明。）

### 断言（结构契约 + snapshot，不判 LLM 值对错——LLM 抖动无 oracle）
**基本存在性（硬门）**：
- `final_state["errors"]` 为空
- `cicd_assembled_data` 与 `ai_assembled_data` 都是非空 dict（**双引擎都产出**）
- `report_artifacts` 存在、`report_contract` 存在
**snapshot（防回归）**：首次跑通后 dump `final_state` 关键结构（各 `*_assembled_data` 的 key 集合、`report_artifacts` 章节集）为 `tests/fixtures/l4_expected.json`，之后比对 key 集合一致（**不比对 LLM 文本值**）。
**per-instance 断言**（绝不用 any/best/全局聚合掩盖单个失败）。

## 输出
```
L1 静态:     PASS/FAIL  (详情)
L2 单测:     PASS/FAIL  (详情)
L3 契约:     PASS/FAIL  (含对称 audit 结果)
L4 全量黑盒: PASS/FAIL  (结构契约逐项)
─────────────────────────
总体验证:    PASS  仅当四层全 PASS
```
