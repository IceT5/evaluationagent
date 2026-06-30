# ReporterAgent

> ⚠️ 本文档为早期设计参考。Reporter 现同时渲染 CICD + AI 双引擎报告，最新结构以 [ARCHITECTURE.md](../../../ARCHITECTURE.md) 与代码为准。

## 概述

报告生成 Agent，负责将 CICD + AI 两份分析报告渲染为交互式 HTML 报告（**CICD + AI 双页签**）。

## 职责

1. 解析 CICD / AI 的 Markdown 报告与结构化产物
2. 生成交互式 HTML 页面（架构图、统计图表、可搜索详情）
3. 保存 `report.html` 到版本目录

## 输入

| 参数 | 类型 | 必需 | 描述 |
|------|------|------|------|
| `project_name` | `str` | 是 | 项目名称 |
| `storage_dir` | `str` | 是 | 版本存储目录（report.html 落盘于此） |
| `review_result` | `dict` | 否 | 验证结果 |
| `cicd_report_md` / `ai_*` | - | 否 | CICD / AI 分析产物（按 `run_cicd`/`run_ai` 开关） |

## 输出

| 字段 | 描述 |
|------|------|
| `html_report` | HTML 报告内容 |
| `report_path` | `report.html` 路径（版本目录下） |
| `errors` | 错误列表 |

## 生成的输出文件

| 文件 | 描述 |
|------|------|
| `report.html` | 交互式 HTML 报告（CICD + AI 双页签），落盘于 `data/projects/{name}/{version}/report.html` |

> Reporter 只生成 `report.html`；CICD / AI 的各项明细产物（`cicd/*.md`、`ai/*.md` 等）由各自子图落盘，Reporter 仅消费它们渲染 HTML。

## HTML 报告功能

侧边导航、Mermaid/SVG 架构图（支持缩放）、统计图表（触发类型/阶段分布）、全文搜索、工作流详情、代码高亮、响应式布局。

## 依赖

- `StorageManager`：存储管理（创建 latest 链接）

## Trace

通过 `safe_run()` 统一 trace（`run()` 不加 `@traceable()`）。详见 [CLAUDE.md](../../../CLAUDE.md)。
