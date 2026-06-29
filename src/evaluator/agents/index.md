# Agents 索引

本目录包含 eval-agent 的核心 Agent。**Agent 全量清单（含 CICD/AI 子 Agent、inputs/outputs）以 [ARCHITECTURE.md](../../../ARCHITECTURE.md) §4.2 为权威**，本索引仅列出有独立说明文档的核心 Agent。

## 核心 Agent 文档

| Agent | 职责 | 文档 |
|-------|------|------|
| IntentParserAgent | 解析自然语言意图 | [IntentParserAgent.md](./IntentParserAgent.md) |
| InputAgent | 解析项目路径/URL | [InputAgent.md](./InputAgent.md) |
| LoaderAgent | 加载/克隆项目 | [LoaderAgent.md](./LoaderAgent.md) |
| CICDAgent | CICD 架构分析（双引擎之一） | [CICDAgent.md](./CICDAgent.md) |
| AIAgent | AI 工程化分析（双引擎之一） | [AIAgent.md](./AIAgent.md) |
| ReviewerAgent | CICD + AI 双检查 | [ReviewerAgent.md](./ReviewerAgent.md) |
| ReporterAgent | 渲染 CICD + AI 为 HTML | [ReporterAgent.md](./ReporterAgent.md) |
| CompareAgent | 项目对比 | [CompareAgent.md](./CompareAgent.md) |
| ReportFixApplyAgent | 幻觉修复（apply 阶段） | [ReportFixApplyAgent.md](./ReportFixApplyAgent.md) |

## 双引擎执行流程

```
IntentParserAgent → OrchestratorAgent
    │
    ▼  analyze
InputAgent → LoaderAgent → [CICDAgent ‖ AIAgent] → finalize
    → ReviewerAgent ──(fix/retry/pass)──► ReportFixApplyAgent / CICDAgent / AIAgent / ReporterAgent
    → ReporterAgent → END
```

- CICD / AI 子 Agent（各十余个）由 `CICDOrchestrator` / `AIOrchestrator` 编排，详见 [ARCHITECTURE.md](../../../ARCHITECTURE.md) §3.5 / §3.6。
- 11 个命令处理 Agent（Handler）在 `handlers/` 下。
- CICD / AI 两个引擎可通过 state 的 `run_cicd` / `run_ai` 标志独立开关。

## Agent 接口规范

所有 Agent 继承 `BaseAgent`，通过 `safe_run()` 调用（自动 trace / 校验 / 错误兜底）。开发规范见 [CLAUDE.md](../../../CLAUDE.md)。

```python
class MyAgent(BaseAgent):
    @classmethod
    def describe(cls) -> AgentMeta: ...
    def run(self, state: dict) -> dict: ...   # 不要直接调用，用 safe_run()
```

## 添加新 Agent

1. 在 `agents/` 创建文件，继承 `BaseAgent`，实现 `describe()` / `run()`
2. `agents/__init__.py` 导出
3. `core/graphs/main_graph.py` 添加节点与路由
4. 更新 `ARCHITECTURE.md` Agent 清单与本索引
