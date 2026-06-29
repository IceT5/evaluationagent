# ReportFixApplyAgent

## 概述

幻觉修复 Agent（apply 阶段），负责自动执行报告修复。`ReportFixAgent` 是其别名（同一类，无独立 `describe()`）。

## 职责

消费 Reviewer 发现的幻觉问题，对报告 / 架构数据进行定位与修复（删除捏造的触发条件、补齐缺失节点、清理无效连接等），输出修正后的报告与 `architecture_json`。

## 输入

| 参数 | 描述 |
|------|------|
| `review_issues` | Review 发现的问题 |
| `cicd_report_md` | 当前报告 |
| `ci_data` | CI 原始数据 |
| `architecture_json` | 架构 JSON |

## 输出

| 字段 | 描述 |
|------|------|
| `corrected_report` | 修正后的报告 |
| `architecture_json` | 更新后的架构 JSON |
| `fix_result` | 修复结果（success / partial / needs_retry） |
| `fix_attempt_count` | 修复尝试次数（上限 2） |

## 定位策略

fix 仅走 `section_assignment_result` 单一路径定位（不多策略兜底），遗漏超阈值直接 retry。触发层连线以 `ci_data` 权威重建。

## 调用关系

`ReviewerAgent`（decision=`fix`）→ `ReportFixApplyAgent` → 成功回 `ReviewerAgent` 复检；`needs_retry` 或尝试耗尽回 `CICDAgent` 重试。详见 [ARCHITECTURE.md](../../../ARCHITECTURE.md) §3.4。
