# Fix: _cicd_prep reviewer 外层路径补 cicd_retry_hint（批次2 遗留）

- **type**: bugfix（补全 2-retry_hint 双引擎对齐）
- **scope**: `src/evaluator/core/graphs/main_graph.py`（**高风险**）
- **risk**: low（单处补充，镜像 `_ai_prep` 已验证模式）
- **spec_id**: fix-cicd-prep-retry-hint

## 动机
批次2 的 2-retry_hint CICD 内层路径（retry_handling → llm_invocation 注入）已对齐 AI，但 reviewer 外层重试路径 `_cicd_prep` 没像 `_ai_prep:775-779` 从 `cicd_review_result.issues` 刷 `cicd_retry_hint`。后果：CICD reviewer 触发外层重试时 LLM 拿不到新鲜 reviewer 反馈（盲重试）。

## 改动
`main_graph.py` `_cicd_prep` 的 `if cicd_review.get("needs_retry"):` 分支，`updates.update(retry_updates)` 后补设：
```python
retry_count = state.get("cicd_reviewer_retry_count", 0)
issues = [i.get("message", str(i)) for i in cicd_review.get("issues", []) if i.get("severity") != "warning"]
updates["cicd_retry_hint"] = {"previous_issues": issues[:5], "attempt": retry_count + 1}
```
镜像 `_ai_prep:775-779`（省略 `previous_warnings`，下游不消费）。

## 验证
- L1: ruff 无新错（1 既有 baseline route_after_review 死导入）
- L2: pytest `143 passed`
- L4: 黑盒门 `3 passed`
- code-reviewer: verdict=pass，0 blockers（镜像正确、`cicd_reviewer_retry_count` 读取时机对、issues 结构一致、无禁止事项）
