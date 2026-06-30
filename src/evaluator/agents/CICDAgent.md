# CICDAgent

> ⚠️ 本文档为早期设计参考。最新双引擎架构、完整字段与子 Agent 编排以 [ARCHITECTURE.md](../../../ARCHITECTURE.md) §3.5 为准。

## 概述

CI/CD 架构分析 Agent，与 `AIAgent` 并列构成双引擎。负责分析项目的 GitHub Actions 工作流架构，生成详细的 Markdown 分析报告。内部由 `CICDOrchestrator` 编排十余个子 Agent（多轮 + batch + 结构化组装 + 质量校验）。

## 职责

1. 提取 CI/CD 数据（工作流、Job、触发条件等）
2. 多轮 + batch LLM 分析（大项目自动分批）
3. 生成架构图 JSON 数据
4. 双层质量校验（contract check + final validation）+ 统一重试决策
5. 渲染 CI/CD Markdown 报告

## 输入

| 参数 | 类型 | 必需 | 描述 |
|------|------|------|------|
| `project_path` | `str` | 是 | 项目根目录路径 |
| `storage_dir` | `str` | 是 | 版本存储目录 |
| `display_name` | `str` | 否 | 显示名称 |

## 输出

| 字段 | 描述 |
|------|------|
| `cicd_analysis` | `{status, workflows_count, actions_count, ci_data_path, report_path, ...}` |
| `cicd_assembled_data` | 唯一结构化真相源 |
| `cicd_retry_result` | 唯一重试决策对象 |
| `errors` | 错误列表 |

## 生成的输出文件（落盘于 `data/projects/{name}/{version}/cicd/`）

| 文件 | 描述 |
|------|------|
| `cicd/ci_data.json` | 提取的 CI/CD 原始数据 |
| `cicd/CI_ARCHITECTURE.md` | LLM 生成的 Markdown 报告 |
| `cicd/architecture.json` | 架构图 JSON 数据 |
| `cicd/analysis_summary.json` | 分析摘要 |
| `cicd/llm_response.md` | LLM 原始响应 |

## 内部编排

由 `CICDOrchestrator` 编排：`extract → plan → [multi_round → multi_round_check] → [batch_input_build → batch] → merge → check → retry? → summary → organize → report`。详见 [ARCHITECTURE.md](../../../ARCHITECTURE.md) §3.5。

## 配置

并发、批次大小、prompt 占比、Tool Use 等配置见 [README.md](../../../README.md) 环境变量说明（`EVAL_LLM_CONCURRENT`、`EVAL_MAX_WORKFLOWS_SINGLE/BATCH`、`EVAL_BATCH_TOOL_USE_*` 等）。

## 依赖

- `ReviewerAgent`：验证报告质量
- `CIAnalyzer`（Skill）：CI/CD 数据提取
- `LLMClient`：LLM 调用

## Trace

通过 `safe_run()` 统一 trace（`run()` 不加 `@traceable()`）。
