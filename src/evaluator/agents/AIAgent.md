# AIAgent

## 概述

AI 工程化分析 Agent，与 `CICDAgent` 并列构成双引擎。负责分析项目的 AI Agent / Skill / 工具配置（Cursor Rules、`AGENTS.md`/`CLAUDE.md`、Copilot Instructions 等），生成 AI 工程化分析报告。

## 职责

1. 扫描项目 AI 配置文件，构建 item 目录（`AIDataExtractionAgent`）
2. 多轮 + batch LLM 分析（Tool Use 辅助）
3. 按「阶段→域」两层结构组织（`AIStageOrganizationAgent`）
4. 生成评分与建议（`ai_analysis_summary`）
5. 渲染 `AI_ENGINEERING.md`（`AIReportGenerationAgent`）

## 输入

| 参数 | 类型 | 描述 |
|------|------|------|
| `project_path` | `str` | 项目根目录 |
| `storage_dir` | `str` | 存储目录 |
| `display_name` | `str` | 显示名称 |

## 输出

| 字段 | 描述 |
|------|------|
| `ai_report_md` | AI 工程化分析 Markdown（落盘 `ai/AI_ENGINEERING.md`） |
| `ai_analysis_summary` | 评分与建议 |
| `ai_data` | AI 配置原始数据 |
| `errors` | 错误列表 |

## 内部编排

由 `AIOrchestrator` 编排 13 个 AI 子 Agent。与 CICD 流水线**共用 `prep→core→finalize` 执行骨架、领域逻辑各自不同**（非对称镜像，core 内多处策略双向不对齐，见 [ARCHITECTURE.md](../../../ARCHITECTURE.md) §3.7）。流水线与节点说明详见 [ARCHITECTURE.md](../../../ARCHITECTURE.md) §3.6。

## 真相源

`ai_assembled_data` 是 AI 链路唯一结构化真相源，`ai_retry_result` 是唯一重试决策对象（与 CICD 的 `cicd_assembled_data` / `cicd_retry_result` 对称）。`merged_response` 仅作展示。

## 落盘产物

| 文件 | 描述 |
|------|------|
| `ai/ai_data.json` | AI 配置原始数据（items 目录） |
| `ai/AI_ENGINEERING.md` | AI 工程化分析报告 |
| `ai/domain_mapping.json` | 阶段→域映射数据 |
| `ai/analysis_summary.json` | 分析摘要 |
