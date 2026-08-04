# Spec: 修复 CICD retry max_retries=0 早耗尽 bug（retry 机制失灵根因）

- **spec_id**: `fix-cicd-retry-max-retries-zero`
- **type**: bugfix
- **risk**: low（改 2 处读取逻辑 + 1 处 import + 1 处注释）
- **日期**: 2026-08-04
- **依据**: 最小图复现实测（`verify_retry_no_max.py`）+ session a27ff88e 搁置旧账闭环 + design-reviewer 独立复核（GO）

---

## 1. 现象

`/analyze` 大体量项目（如 pytorch）时：
```
[MultiRoundCheck] 失败: workflow 覆盖率 98% (139/142)，缺失: ...
[FAIL] CICDAnalysis: check 重试耗尽 (1 次)，退出子图
⚠️ 未找到 Markdown 报告
```
MultiRoundCheck 失败后 retry **只跑 1 次**就退出（`max_retries` 默认应为 3），不生成报告。**CICD retry 从未真正工作过**（用户原话"retry 一直很混乱"）。

## 2. 根因（实测确认）

**一句话**：`state.max_retries` 是 LangGraph int channel，cli `initial_state` 从未赋值 → channel 表现为 **0**；`retry_handling_agent` 与 `reviewer_agent` 用 `state.get("max_retries", 3)` 读到 **`0`**（`dict.get` 对"键存在、值=0"返回 0，不用默认 3）→ CICD retry 首次失败 `attempt=1 > max_attempts=0` 即耗尽 + reviewer 永远 `cicd_retry_count(0) >= max_retries(0)` 强制 pass。

**断点链路**：
```
state.py:186  max_retries: Annotated[int, keep_last]
cli/app.py:960-982 等~15处 initial_state 不含 max_retries  ← 从未写入（grep 全项目无写入点）
   ↓
state 表现为 max_retries == 0（而非 config.max_retries=3）
   ↓
retry_handling_agent.py:172  max_attempts = state.get("max_retries", 3)  → 读到 0
   → attempt_count=1, exhausted = (1 > 0) = True  → 首次失败立即耗尽
   → _route_after_retry 返回 fail → _fail_finalize "重试耗尽 (1 次)"
reviewer_agent.py:915  max_retries = state.get("max_retries", 3)  → 读到 0
   → cicd_retry_count(0) >= max_retries(0) = True  → 永远强制 pass（不触发 fix/retry）
```

**实测证据**（`.claude/scripts/verify_retry_no_max.py`）：
```
initial 不含 max_retries → [retry 收到的 state] max_retries=0 (type=int)
→ requested=True exhausted=True attempt=1/0 cicd_retry_count=1
→ invoke 执行次数: 1 → "check 重试耗尽 (1 次)，退出子图"
```
与 v53 日志字节级吻合。对照：initial **设** max_retries=3 时，retry 正常跑满 4 次。

> **机制标注 `UNVERIFIED`**：「LangGraph 把未赋值 int channel 初始化为 0」是经验推断（未核对 LangGraph 源码）。但表现确定：若为 None，`state.get("max_retries",3)` 返回 None → `1 > None` 抛 TypeError，而实测是 exhausted=True 不崩溃 → 值必为数值 0。**无论机制如何，"读 config 直接根治"对所有可能初始值（0/None/缺失）都鲁棒**。

**定性**：session a27ff88e（2026-08-03）搁置两年未解的「1 次退出」真根因——session 新发现猜对方向（max_retries state 字段从未被显式写入）但未实测确认 channel 表现为 0。AI 侧 `ai_retry_handling_agent.py:37` 直接读 `config.max_retries`，**无此 bug**。

## 3. 修复方案

**策略**：retry 决策直接读 `config.max_retries`（对齐 AI 侧），消除对"从未正确赋值的 state 字段"的依赖。不改 cli initial_state（避免改 ~15 处）。

### 3.1 retry_handling_agent.py（加 config import + 改读取）
- 顶部加 config import（对齐 `llm_invocation_agent.py:14-19` / `ai_retry_handling_agent.py:35-39`）：
  ```python
  try:
      from evaluator.config import config
      HAS_CONFIG = True
  except ImportError:
      HAS_CONFIG = False
      config = None
  ```
- `_build_retry_result` line 172：
  ```python
  # 旧：max_attempts = state.get("max_retries", 3)
  max_attempts = config.max_retries if config else 3
  ```

### 3.2 reviewer_agent.py:915（已 import config，统一写法）
```python
# 旧：max_retries = (state or {}).get("max_retries", 3)
max_retries = config.max_retries if config else 3
```
> 两处统一用 `if config`（对齐 `orchestrator_agent.py:169,235`）。ImportError 时 config=None 为 falsy → fallback 3，安全。

### 3.3 state.py:186 死字段警示注释（🟡 重要，防回退）
修后 `state.max_retries` 恒为 channel 初始值（无人写），变"死字段"。在 `state.py:186` 加注释，避免未来 dev 再 `state.get("max_retries", N)` 踩坑（reviewer_agent.py:915 就是历史遗留活例）：
```python
# ⚠️ 死字段：业务链路从不写入此字段，恒为 LangGraph channel 初始值（非 config.max_retries）。
# 重试上限请读 config.max_retries（见 retry_handling_agent / reviewer_agent），勿用 state.get("max_retries")。
max_retries: Annotated[int, keep_last]
```

## 4. 评审已采纳项（design-reviewer GO）
- 根因机制标 `UNVERIFIED`（§2）。
- state.py:186 死字段注释（§3.3）——**必须做**，否则半年后回退。
- **reviewer(`>=`) vs retry_handling(`>`) 上限语义差异**（latent，本次不改逻辑）：retry_handling 用 `exhausted = attempt_count(=count+1) > max`（允许 attempt 到 max+1），reviewer 用 `cicd_retry_count >= max`（count 到 max 即收敛）。数值上都收敛到 config.max_retries=3（reviewer 先收敛一次，但流程上 reviewer 在 retry_handling 前，生效的是 reviewer 的 3 次）。**本次不动逻辑**，仅在注释/spec 点明，避免后续 dev 误改一边。
- 两处统一 `if config` 写法（§3.1/3.2）。
- L2/L3 defer 合理（§6）。

## 5. 测试边界
| 层 | 断言 |
|----|------|
| L1 单测 | `RetryHandlingAgent._build_retry_result`：state=`{"cicd_retry_count":0}`（不含 max_retries）→ `max_attempts==config.max_retries`（3），首次失败 `requested=True/exhausted=False`（不早耗尽）；config 缺失 fallback 3 |
| L1 单测 | reviewer 同理：state.max_retries=0 → `max_retries==3`，cicd_retry_count=0 时不强制 pass |
| L4 图级 | 最小 retry 循环图（基于 `verify_retry_no_max.py`），initial **不含** max_retries，retry 跑满 4 次（attempt 1-4），最终"重试耗尽 (4 次)"（而非 1 次）|
| 回归 | initial **含** max_retries=3 的旧行为不变 |

**回归测试转正**：把 `.claude/scripts/verify_retry_no_max.py` 转正为 `tests/test_cicd_retry_max_retries.py`（L1 单测 + L4 图级两层）。耦合 orchestrator 私有方法（`_route_after_multi_round_check`/`_fail_finalize`）可保留。

## 6. 不在本次范围（后续 feature）
- **L2 retry_hint 注入**：覆盖率失败时把缺失 workflow 列表注入重跑 prompt（对齐 AI 侧 retry_hint），让重试有进展而非盲跑。session a27ff88e 列 do（P2）。
- **L3 best-effort 报告生成**：retry 耗尽时用现有 architecture_json（如 98% 覆盖率）生成 CI_ARCHITECTURE.md，而非完全不生成。
- harness #5（retry_entry_stage 选择性路由）/ selective_batch（session 列 defer）。
- 移除 state.max_retries 字段（需扫全图 reducer 依赖，另 scope；本次仅加注释）。

> **⚠️ 已知副作用（CHANGELOG 须点明）**：修后 CICD retry 会**真实消耗 max_retries=3 次配额**（而非此前 1 次即退）。覆盖率类失败（如 v53 缺 3 个 ROCm）会真实重跑 3 次再失败，**LLM 成本 ×3**（3× 5 轮 multi_round）。这是 config 配的预期行为，非 bug，但需让用户知情。

## 7. 触发确定性核心段
```
Workflow(scriptPath=".claude/workflows/implement-verify-review.wf.js",
  args={spec_doc:<本文件>, feature:"fix-cicd-retry-max-retries-zero",
        type:"bugfix", spec_id:"fix-cicd-retry-max-retries-zero"})
```
