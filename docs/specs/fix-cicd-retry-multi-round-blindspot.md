# Fix: CICD retry 盲区——MultiRoundCheck 失败不触发重试

- **类型**: bugfix
- **scope**: `src/evaluator/agents/cicd/retry_handling_agent.py`（非高风险目录）+ `.env.example`
- **风险**: 中（改 retry 决策逻辑，影响 CICD 重试语义；但镜像已验证的 AI 实现，风险可控）
- **日期**: 2026-07-02

---

> ⚠️ **状态（2026-08-03 复核）：未落地且核心前提已被覆盖，待重评或归档。**
>
> 本 spec 的根因分析（§2「`_build_retry_result` 缺 `multi_round_check` 分支 → `requested=False` → 路由 `fail`」）**与现码不符**：
> - `MultiRoundCheckAgent.run` 失败时已写 `validation_result={needs_retry:True, failure_scope:"multi_round"}` + `cicd_failure_data`（`multi_round_check_agent.py:76-89`）；
> - `_build_retry_result` 的 `elif validation_result.needs_retry` 分支（`retry_handling_agent.py:130-145`）据此设 `retry_entry_stage="multi_round"` / `retry_mode="rerun_multi_round"` / `requested=True`；
> - 故 MultiRoundCheck 失败**经 `validation_result` 桥接已正确触发 `rerun_multi_round` 重试**，「盲区」不成立；§3.1「在 if 链最前面加 `multi_round_check` 分支」是基于错误前提的方案（若实施会与既有 `validation_result` 分支语义重复、`trigger_source` 漂移）。
>
> 现状：spec 未提交（`git status` 显示 `??`）、无对应 review（`docs/reviews/` 无该文件）、代码未按 spec 修改。
>
> §1 观察到的「pytorch CICD 失败」现象若仍可复现，真根因另查——最可能与 **harness #5（`retry_entry_stage` 粒度路由子图内不生效）** 或大体量项目 LLM 超时耗尽重试相关，而非本 spec 所述盲区。

---

## 1. 现象

`/analyze F:\code\pytorch`（trace OOM 已修复、进程存活后）CICD 引擎失败：

```
[chat_multi_round] 第 3/5 轮失败（LLMRetryableError）：LLM 调用超时 (900s)
[Parse] Round 2: 0 字符 → protocol_status=invalid
[MultiRoundCheck] 失败: Round 2(architecture_json): protocol_status=invalid
...
[FAIL] CICDAnalysis: check 重试耗尽 (1 次)，退出子图
```

Round 2（architecture_json 生成轮）单次 LLM 超时 → 整个 CICD 无重试机会直接判死 → 无 CICD 报告。

## 2. 根因

**CICD `retry_handling_agent._build_retry_result` 的失败源 if 链只覆盖 5 种，缺 `multi_round_check_result`**：

```python
# retry_handling_agent.py:123-169 当前 if 链
if contract_check_result.get("status") == "failed":       # ① contract
elif validation_result.get("needs_retry"):                # ② validation
elif review_result.get("status") in {...}:                 # ③ review
elif cicd_failure_data:                                    # ④ graph_guard
else: batch_input_context.context_status == "incomplete"  # ⑤ batch_input
# ❌ 缺：multi_round_check_result.status == "failed"
```

`_route_after_multi_round_check`（orchestrator.py:286）失败时正确返回 `"retry"`，但进入 retry_handling 后，`_build_retry_result` 不认 multi_round_check 失败 → `requested=False` → `_route_after_retry`（orchestrator.py:320）返回 `"fail"` → `_fail_finalize`。

**所谓"重试耗尽 1 次"实为误判**：从未真正 rerun 多轮（`cicd_retry_count` 仅被 `attempt_count = current+1 if requested` 误计，但 requested=False 时路由已 fail）。

**AI 链路（健壮方）已正确实现**：`ai_retry_handling_agent.py:54-61` 把 multi_round_check 失败作为**第一优先级**检查。CLAUDE.md 双引擎对称约束：修复对齐健壮方，不另造一套。

## 3. 方案

### 3.1 retry 盲区（对齐 AI，核心）

`_build_retry_result` 在 if 链**最前面**加 multi_round_check 分支（第一优先级，对齐 AI "Check multi-round check result first (happens before batch)"）：

```python
def _build_retry_result(self, state, contract_check_result, validation_result, cicd_failure_data):
    review_result = state.get("review_result") or {}
    requested = False
    trigger_source = ""
    retry_reason = ""
    failure_scope = ""
    retry_entry_stage = ""
    retry_mode = ""
    issues = []  # 新增（AI 对齐：收集 failures 详情）

    # 第一优先级：multi-round check 失败（发生在 batch 之前）—— 对齐 AI
    multi_round_check = state.get("multi_round_check_result") or {}
    if multi_round_check.get("status") == "failed":
        requested = True
        trigger_source = "multi_round_check"
        failures = multi_round_check.get("failures", [])
        for f in failures:
            issues.append(f"Round {f.get('round', '?')} ({f.get('stage', '?')}): {f.get('reason', '?')}")
        retry_reason = "; ".join(issues) or "multi_round_check_failed"
        failure_scope = "multi_round"
        retry_entry_stage = "multi_round"
        retry_mode = "rerun_multi_round"
    elif contract_check_result.get("status") == "failed":
        ...  # 原有 contract 分支不变
    elif ...:  # 其余原分支不变
```

**字段名核对**：CICD state 用 `multi_round_check_result`（`orchestrator.py:288` 确认），AI 用 `ai_multi_round_check_result`。镜像用 CICD 字段名。

**failures 结构核对**：`multi_round_check_agent._validate_rounds` 返回 `[{round, stage, reason}, ...]`（:116-120），与 AI 取的字段一致。

**run 方法无需改**：`run`（:62-67）在 `retry_mode`（state 旧值）为空时直接返回 `{cicd_retry_count, cicd_retry_result}`——MultiRoundCheck 失败时 state.retry_mode 本就为空，故走此分支返回 retry_result，路由 `_route_after_retry` 依 `requested=True, exhausted=False` → `"invoke_multi_round"` 重新跑多轮。✅

**重新跑多轮的幂等性**：invoke_multi_round 每次重新生成 5 轮输出并覆盖；multi_round_check_result 由新一轮 check 覆盖。retry_handling 不需额外清理（与 AI 一致，AI 也未清理）。

### 3.2 timeout 增大（配置层，治标）

Round 2 architecture_json 对 pytorch 级项目（142 workflow）输出巨大，慢中转 LLM（`1.92.196.14` / glm-5-turbo）易超 900s。即便修了 retry，单轮仍可能超时（重试后还超则仍 fail）。故配套调高单轮容忍：

- **`.env.example`**：文档说明 `EVAL_LLM_TIMEOUT` / `EVAL_LLM_REQUEST_TIMEOUT` 对大体量项目建议调高（如 1200s），并注明 architecture_json 生成轮是大输出瓶颈。
- **本地 `.env`**：`EVAL_LLM_TIMEOUT` / `EVAL_LLM_REQUEST_TIMEOUT` 900 → 1200（用户操作，不入 git）。
- **`config.py` 默认值不改**：600 是合理默认（小项目无需放宽），避免全局等待时间膨胀。

## 4. 测试边界

- **单测**（新增 `tests/test_cicd_retry_multi_round.py`，针对 `_build_retry_result`）：
  - `multi_round_check_result.status="failed"` + failures → `requested=True`, `retry_mode="rerun_multi_round"`, `retry_entry_stage="multi_round"`, `trigger_source="multi_round_check"`
  - **优先级**：multi_round_check + contract_check 同时失败 → 命中 multi_round_check（第一优先级，trigger_source 正确）
  - **不破坏原逻辑**：multi_round_check 通过 + contract 失败 → 命中 contract 分支（trigger_source="contract_check"）
  - **exhausted 语义**：cicd_retry_count 已达 max_retries 时 multi_round 失败 → requested=True, exhausted=True（仍 fail，但状态正确）
- **不影响**：AI 链路（已健壮，不动）、contract/validation/review/graph_guard/batch_input 五条原 retry 路径。

## 5. 外部符号核对

均为项目自身代码，无 LangGraph/LangChain/Pydantic 外部 API。已核对：
- ✅ CICD state 字段 `multi_round_check_result`（orchestrator.py:288）
- ✅ AI 镜像源 `ai_retry_handling_agent.py:54-61`
- ✅ failures 结构 `[{round, stage, reason}]`（multi_round_check_agent.py:116-120）
- ✅ 路由 `_route_after_retry` 依 requested/exhausted（orchestrator.py:317-324）

## 6. 不做的事

- 不改 AI 链路（已健壮）
- 不改 `chat_multi_round` 单轮超时重试逻辑（超范围，单轮超时跳过是另一设计议题）
- 不改 `config.py` timeout 默认值（配置层，.env 调）
- 不清理旧 multi_round 状态（与 AI 一致，invoke 覆盖即可）

## 7. 提交信息

`fix(cicd): retry 覆盖 MultiRoundCheck 失败（对齐 AI）+ timeout 文档`
