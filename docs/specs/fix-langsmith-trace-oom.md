# Fix: LangSmith Trace 大体积上传导致 zstd OOM 进程崩溃

- **类型**: bugfix
- **scope**: `src/evaluator/llm/tracing.py`（高风险 `llm/` 目录）+ `.env.example`
- **风险**: 中（触及高风险目录，但改动为新增环境变量预设，不改主链路逻辑）
- **日期**: 2026-07-02

---

## 1. 现象

`/analyze F:\code\pytorch` 执行到 CICD `[TwoStage-1/53]` 处理 `b200-symm-mem.yml`、最后一次 `get_call_graph() → 74876 chars` 后，**无 Python traceback** 直接退回 PowerShell——典型 OS 级 OOM / C 扩展崩溃。

## 2. 根因（错误链，按日志时序）

```
① 上传写超时   Failed to send compressed multipart ingest ... TimeoutError('The write operation timed out')
               Content-Length: 2644568   ← 单次 trace body ~2.6MB
       │  trace 发不出去
       ▼
② 内存堆积     LangSmith SDK 后台 batch buffer 持续累积（无法 flush）
       │  堆积到 2.6MB+ 交后台 zstd 压缩
       ▼
③ 压缩 OOM     zstd compress error: Allocation error : not enough memory
       │  压缩器进入故障态
       ▼
④ 连锁报错     ValueError: stream is closed（重复数十次）
       │  内存压力累积
       ▼
⑤ 进程崩溃     无 traceback 直接退出（OOM）
```

**根因**：LangSmith tracing 开启 + 大体量项目（pytorch：142 工作流 / 12217 entities / 4 路并发 `EVAL_LLM_CONCURRENT=4`）+ 大 tool 返回值（`read_script_raw` 96KB、`get_call_graph` 74KB、`get_workflow_detail` 78KB）全被序列化进 run 的 inputs/outputs → 单批 trace body 达 2.6MB → `eu.api.smith.langchain.com` 上传写超时 → SDK 内存 buffer 堆积 → 后台 zstd 压缩大 buffer OOM → 进程崩溃。

**关键佐证**：
- 日志第一批错误即 eu 节点 write timeout（网络上传层），早于 zstd OOM——上传阻塞在前，堆积在后。
- 连通性测试：eu/api 两节点 TCP 均可达（HTTP 404 是根路径无路由），证明问题非 endpoint 选错，而是**上传数据量 × 网络稳定性 × 并发**。
- `.env` 中 `LANGSMITH_BATCH_INGEST_SIZE_LIMIT=100` 是**条数**（默认即 100，`_background_thread.py:556`），设了等于没设；且无法限制单 run 体积。

## 3. 方案

**核心杠杆**：让 LangChain tracer 的全局 cached client 默认 `hide_inputs=True / hide_outputs=True`，run 不再记录 inputs/outputs，trace 体积从"含 96KB tool output"缩到"仅结构 + metadata"，根治 buffer 堆积 OOM。

### 3.1 实现位置

`src/evaluator/llm/tracing.py` **模块顶层**（import 时立即执行），新增 `_apply_default_hide_io()`：

```python
def _apply_default_hide_io():
    """默认隐藏 run inputs/outputs 以控制 trace 体积（大体量项目 OOM 防护）。

    - 默认：设 LANGSMITH_HIDE_INPUTS/HIDE_OUTPUTS=true，trace 不含 run io
    - EVAL_TRACE_DEBUG=true：不设（保留 io 供调试），与 base_agent 的
      EVAL_TRACE_DEBUG（控制 metadata 详细度）统一为"详细 trace 总开关"
    - 用户已在环境显式设过：尊重，不覆盖
    """
    if os.getenv("EVAL_TRACE_DEBUG", "").lower() == "true":
        return
    for key in ("LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS"):
        if not os.getenv(key):
            os.environ[key] = "true"


_apply_default_hide_io()  # 模块 import 时执行，早于 cached client 创建
```

### 3.2 为什么是环境变量而非构造参数

- `setup_tracing`/`auto_setup` 在 src 中**从未被调用**（grep 确认），`tracing.py` 的 `_setup()` 构造的 `self._client` 是死代码，不影响实际 tracing。
- LangChain 全局 tracer（`LANGSMITH_TRACING=true` 自动激活）用的是 `langchain_core.tracers.langchain.get_client()` → `langsmith.run_trees.get_cached_client()` 的**全局缓存 client**，构造时从环境变量读 `HIDE_INPUTS/HIDE_OUTPUTS` 默认值（`client.py:1077-1086`，namespaces `("LANGSMITH","LANGCHAIN")`）。
- 唯一能影响该 cached client 的方式是**在它创建前设好环境变量**。模块顶层 import 正好满足时序（见 §5）。

### 3.3 开关复用（代码复用优先）

复用现有 `EVAL_TRACE_DEBUG`（`base_agent.py:233`，当前控制 run **metadata** 详细度），扩展其语义为"详细 trace 总开关"：
- 关（默认）：metadata 精简 + langsmith run io hidden → 体积最小、最稳
- 开：metadata 详细 + langsmith run io 可见 → 完整调试

不引入新开关。两者维度独立（metadata vs io），不冲突。

### 3.4 `.env.example` 同步

LangSmith 段补充：
- `LANGSMITH_HIDE_INPUTS` / `LANGSMITH_HIDE_OUTPUTS` 说明（默认由 tracing.py 自动设，无需手动配）
- `EVAL_TRACE_DEBUG` 与 trace 体积的关系——注释须写明该开关**同时**影响 base_agent metadata 详细度与 LangSmith run io 可见性（语义已扩，非仅 metadata）
- 大体量项目（工作流 >50 / entities >5000）不开 hide 会 OOM 的风险提示

## 4. 外部符号核对（真环境，已实证）

| 核对项 | 结论 |
|---|---|
| langsmith `Client` 支持 `hide_inputs/hide_outputs` | ✅ `client.py:751-752`，类型 `Optional[Union[Callable,bool]]` |
| hide 默认值来源 | ✅ `client.py:1077-1086`：`get_env_var("HIDE_INPUTS")=="true"` |
| 环境变量前缀 | ✅ `utils.py:405`：namespaces `("LANGSMITH","LANGCHAIN")` → `LANGSMITH_HIDE_INPUTS` 生效 |
| LangChain tracer 用的 client | ✅ `langchain.py:149` `self.client = client or get_client()` → `get_cached_client()`（全局缓存），**非** tracing.py 的 `_client` |
| **实证：设环境变量后 cached client hide 生效** | ✅ 实测 `get_client()._hide_inputs == True`、`_hide_outputs == True` |
| `BATCH_INGEST_SIZE_LIMIT` 语义 | ✅ `_background_thread.py:535-547`，条数，默认 100（与 .env 设值相同 = 无效） |

## 5. 时序保证

import 链时序（已核对 `app.py`）：
```
load_dotenv()                         # app.py:20/22，加载 .env
  → from evaluator.core import ...    # app.py:24，触发 evaluator 包 import
    → evaluator.llm.__init__ → tracing.py import
      → _apply_default_hide_io()      # 设 LANGSMITH_HIDE_INPUTS/OUTPUTS
        ...（后续业务）
          → 首次 LLM 调用 → LangChainTracer → get_cached_client()
            → Client(hide_inputs=env默认=true)   # 此时环境变量已就绪 ✅
```

`tracing.py` 的 import 必然早于首次 LLM 调用（import 阶段 << 业务调用阶段）。

## 6. 测试边界

- **单测**（新增 `tests/` 下，针对 `_apply_default_hide_io`）：
  - 默认（无 EVAL_TRACE_DEBUG、无显式 hide）：执行后 `LANGSMITH_HIDE_INPUTS/OUTPUTS == "true"`
  - `EVAL_TRACE_DEBUG=true`：不设 hide（保留既有值）
  - 用户已显式设 `LANGSMITH_HIDE_INPUTS=false`：不被覆盖
  - 幂等：重复调用不改变已设值
- **集成断言**：设环境变量后 `from langchain_core.tracers.langchain import get_client; assert get_client()._hide_inputs is True`
- **不影响**：base_agent metadata（19 字段）、主链路 state/retry/route、报告契约

## 7. 权衡、验收触发与回退

- **保留 metadata**：默认只 hide inputs/outputs，**不** hide metadata（保留 base_agent 19 字段可观测性）。
- **N1 验收触发条件**（采纳 design-reviewer 建议）：上线后对 pytorch 量级项目观测首批 trace 实际 body 体积；若 hide io 后单批仍 >1MB 或仍现 zstd OOM，则启用 `LANGSMITH_HIDE_METADATA`（牺牲 metadata 可观测性）作为二次加固。此为可执行的观测触发线，非现在就做。
- **不换 endpoint**：eu 节点 TCP 可达，hide io 后 body 大幅缩小，写超时概率大降，无需换 api 节点。
- **N3 路径覆盖声明**（采纳 design-reviewer 建议）：
  - `ui/tracer.py` 的 `RunTree` 直接构造路径，`end()` → `run.post()` 同样走 cached client 的 hide，且本就只记 `prompt_length`/`response_length` 摘要、非 OOM 贡献者，不受影响。
  - **本修复仅覆盖 eval-agent 自身进程**。LangGraph Studio 是外部进程、自带 env 启动、不 import 本 `tracing.py`，故 `_apply_default_hide_io()` 对 Studio 无效；Studio 若有 OOM 另议。
- **回退**：删掉 `_apply_default_hide_io()` 调用即可；或临时 `EVAL_TRACE_DEBUG=true` 恢复完整 io。

## 8. 不做的事

- 不改并发数（`EVAL_LLM_CONCURRENT=4` 是设计值）
- 不改 tool 返回值大小（read_script_raw 等大返回值是业务需要）
- 不改 eu endpoint
- 不动 `setup_tracing`/`auto_setup` 死代码（超范围，另议）
