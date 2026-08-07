# Review: fix-cicd-retry-max-retries-zero（CICD retry max_retries=0 早耗尽修复）

- **日期**: 2026-08-04
- **verdict**: pass
- **reviewer**: code-reviewer（独立，全新上下文）
- **spec**: `docs/specs/fix-cicd-retry-max-retries-zero.md`

> 注：本文件曾因 workflow args 传递问题导致 implementer 阻塞、changed_files=[] 而 verdict=fail。主 agent 自己实施后重过 review，本版为通过结论。

## changed_files
- `src/evaluator/agents/cicd/retry_handling_agent.py`：顶部加 `try/except` config import（HAS_CONFIG）；`_build_retry_result` 改 `max_attempts = config.max_retries if config and HAS_CONFIG else 3`（原 `state.get("max_retries", 3)`）。
- `src/evaluator/agents/reviewer_agent.py:915`：改 `max_retries = config.max_retries if config and HAS_CONFIG else 3`（原 `(state or {}).get("max_retries", 3)`）。
- `src/evaluator/state.py:186-189`：max_retries 字段加 3 行死字段警示注释。
- `tests/test_cicd_retry_max_retries.py`（新建）：3 用例（L1 单测 ×2 + L4 图级 ×1），全过。

## 结论
核心 src 修复（3 处）精确落地，符合 spec §3。config import 防御写法对齐文件内现有模式（`reviewer_agent.py:43-54` 的 `config and HAS_CONFIG`）。grep 全 src 确认读 `state.max_retries` 的点均已改（仅 retry_handling + reviewer 两处，其余本就读 config）。测试充分（L1 单测覆盖旧 bug 失效模式 + 上限语义；L4 图级正确区分修复后 max+1 次循环 vs 旧 bug 1 次）。代码复用对齐 `ai_retry_handling_agent.py:37` / `orchestrator_agent.py:169,235`。红线检查表全清（无裸 .run / ThreadPoolExecutor / 绕 LangGraph / 反提 merged_response / 并行 **state / report_contract 改动）。

## 备注
- `config and HAS_CONFIG` 与 spec 文本写的 `if config` 等价（HAS_CONFIG 与 config is None 双向绑定），且文件内一致，无需改。
- spec §5 的"回归：initial 含 max_retries=3 旧行为不变"分支未单测——修复后代码完全忽略 state.max_retries，设它无影响，该分支逻辑上无意义。

## 已知副作用（spec §6，CHANGELOG 已点明）
CICD retry 现真实消耗 `config.max_retries`=3 次配额（覆盖率类失败 LLM 成本 ×3）。
