# AI 工程能力对比对齐 CICD 实施文档

- **spec_id**: `ai-compare-align-cicd`
- **type**: feature（主）+ bugfix（附带 ×3）
- **scope**: Agent（`compare_agent.py`）+ 维度定义（`compare_dimensions.py`）+ Core（`core/compare.py`）+ Core 类型（`core/types.py`）+ 测试
- **risk**: medium（改动文件均不在 HIGH_RISK 清单）
- **needs_symmetry**: 否（CICD/AI 共用骨架但领域不同、非对称镜像；compare 只需能力对称非机制对称）
- **design-review**: 已过（opus 独立上下文，3 处阻塞/重要已并入本文）

> 本文档假定 implementer 零上下文。所有行号以编写时为准，实施时以实际代码为准。

---

## 1. 背景与目标

CICD 与 AI 是**共用骨架、领域不同**的两条分析流水线（非对称镜像）。`/compare projA projB --type cicd|ai|both` 对比两个已分析项目。CICD 对比已成熟（完整维度体系）；**AI 对比是半成品**。

**目标**：让 AI 工程能力对比在能力上对齐 CICD（维度体系 + 结构化对比 + 配置差异 + 改进建议 + 定制 HTML），并修 3 个 bug。注意：对齐是**能力对称**（都有 score_a/score_b/winner/维度表/HTML），**非机制对称**——AI 评分维度直接消费现成 0-10 分，不经 LLM 判分（CICD 因原始指标异构才需 LLM 归一到 0-100）。

---

## 2. 数据源（已逐行核实落盘位置）

AI 分析链路在 report 阶段（`ai_report_generation_agent.py:94-131`）落盘到 `<version_dir>/ai/`：

| 数据 | 文件 | 关键字段 |
|---|---|---|
| 5 维评分 + 优劣势 + 建议 + 结构特征 | `analysis_summary.json` | `scores.{architecture_design,modularity,documentation,reusability,maintainability}.{score:0-10,rationale}`；`strengths[]`；`weaknesses[]`；`recommendations[]`；`notable_observations[]`；`structural_features.{total_relationships,isolated_items[],cycles[]}` |
| 配置项清单 + 调用关系 | `ai_data.json` | `items[].{name,type,path,description,tools[],content,support_files[]}`；`relationships.{skill_calls_agent,agent_calls_skill,skill_calls_skill,agent_calls_agent,all_pairs[]}`；`project_name`；`scan_stats` |
| 功能域划分 | `domain_mapping.json` | `domains[]` |

**注意**：`ai_data.json` **不含** `domains` 字段。`analysis_summary.json` 落盘时过滤了 `_` 前缀 key（`ai_report_generation_agent.py:116`），故 `_heuristic` 标志**不落盘**，无法检测是否启发式（评分表统一脚注"评分源自 AI 分析摘要"即可，不强行检测）。

---

## 3. 现状问题清单

`_run_ai_compare`（`compare_agent.py:268`）：
1. 只做 items 的 name 集合增删 diff（`:299-301`），**不检测同名 item 的配置差异**
2. domains 从 `ai_data.get("domains")` 读（`:304`），但 ai_data.json 无此字段 → **domains diff 一直空操作**（bug#3）
3. 无维度体系、无 score_a/score_b + winner 结构化对比表、无改进建议
4. `_analyze_ai_semantic_diff`（`:424`）把 analysis_summary 文本一股脑喂 LLM 自由发挥，**未把现成 0-10 分 5 维评分结构化对比**

3 个 bug：
- **bug#1**：`core/compare.py` 的 `compare_projects()` 无 `analysis_type` 参数、initial_state 不透传（`:69-114`）→ 编程式入口恒走 cicd
- **bug#2**：`compare_dimensions.py:77-83` `DimensionResult.winner` 死代码，`score_a==score_b` 时隐式返回 `None`（非"tie"），波及 CICD HTML 渲染（`:1005,1028`）
- **bug#3**：domains 数据源错误（见上）

---

## 4. 详细设计

### 4.1 维度体系（`compare_dimensions.py`）

新增 `AI_COMPARE_DIMENSIONS`，与 `COMPARE_DIMENSIONS` 平行。含两类：

**评分维度（消费 `analysis_summary.scores`，0-10，higher_is_better=True）**——每个维度一个指标，value 即该维 score：
```python
AI_SCORE_DIMENSIONS = {
    "architecture_design": {"name": "架构设计"},
    "modularity":          {"name": "模块化"},
    "documentation":       {"name": "文档覆盖度"},
    "reusability":         {"name": "复用性"},
    "maintainability":     {"name": "可维护性"},
}
```

**结构指标维度（1 维"结构健康度"，含 3 指标）**：
```python
AI_STRUCTURE_DIMENSION = {
    "name": "结构健康度",
    "metrics": {
        "reuse_ratio":          {"name": "Skill 复用度",  "unit": "%",    "higher_is_better": True},
        "relationship_density": {"name": "调用关系密度", "unit": "条/项", "higher_is_better": True},
        "cycle_count":          {"name": "循环依赖数",   "unit": "个",    "higher_is_better": False},
    },
}
```
> 不放 `item_count`（数量多少不代表好坏，作中性概览放报告头部，不进判分）。不放孤立率（与复用度语义冗余，design-reviewer #7）。循环依赖消费现成 `structural_features.cycles`，不自算环检测。

**新增** `DimensionCalculator.calculate_ai_metrics(ai_data, structural_features) -> dict`：
```python
def calculate_ai_metrics(self, ai_data: dict, structural_features: dict) -> dict:
    items = ai_data.get("items", [])
    item_count = len(items)
    all_pairs = ai_data.get("relationships", {}).get("all_pairs", [])
    called_names = {p.get("to") for p in all_pairs if p.get("to")}  # 被调用 item
    reuse_ratio = (len(called_names) / item_count * 100) if item_count > 0 else 0  # 除零防护
    total_rel = structural_features.get("total_relationships", len(all_pairs))
    relationship_density = round(total_rel / item_count, 2) if item_count > 0 else 0
    cycle_count = len(structural_features.get("cycles", []))
    return {"reuse_ratio": round(reuse_ratio, 1), "relationship_density": relationship_density, "cycle_count": cycle_count}
```

### 4.2 结构化对比（复用 `MetricResult`/`DimensionResult`，不新建）

- **评分维度**：`MetricResult.value_a/value_b` 直接取 `summary_a.scores[dim].score`（0-10）；`DimensionResult.score_a/score_b` = 该维 score。**不经 LLM**。
- **结构指标维度**：`MetricResult.value_a/value_b` 由 `calculate_ai_metrics` 算出，`winner` 复用 `MetricResult.winner`。
- **winner**：0-10 分制，各维度内部一致即可，**不强求与 CICD 0-100 同制**。

### 4.3 配置差异检测（`_diff_items`，新增）

对 common items（两边同 name）字段级 diff：
```python
def _diff_items(self, items_a: dict, items_b: dict) -> list:
    """items_a/b 为 {name: item_dict}。返回 [{name, changes:[{field,...}]}]。"""
    changed = []
    for name in sorted(set(items_a) & set(items_b)):
        a, b = items_a[name], items_b[name]
        changes = []
        if a.get("type") != b.get("type"):
            changes.append({"field": "type", "a": a.get("type"), "b": b.get("type")})
        ta, tb = set(a.get("tools", []) or []), set(b.get("tools", []) or [])
        if ta != tb:
            changes.append({"field": "tools", "added": sorted(tb - ta), "removed": sorted(ta - tb)})
        if a.get("description") != b.get("description"):
            changes.append({"field": "description", "changed": True,
                            "len_a": len(a.get("description") or ""), "len_b": len(b.get("description") or "")})
        ca, cb = a.get("content") or "", b.get("content") or ""
        if ca != cb:
            changes.append({"field": "content", "changed": True, "len_a": len(ca), "len_b": len(cb)})  # hash 级，不逐行
        sa, sb = a.get("support_files") or [], b.get("support_files") or []
        if len(sa) != len(sb):
            changes.append({"field": "support_files", "count_a": len(sa), "count_b": len(sb)})
        if changes:
            changed.append({"name": name, "changes": changes})
    return changed
```
> content/description 只做"是否变化 + length 提示"，不逐字 diff（design-reviewer #6：纯 hash 信息量低，加 length）。

### 4.4 改进建议

- **主源**：消费两边 `analysis_summary.recommendations`（各自建议，标注来源项目）
- **规则补充**：结构指标差距大时（`reuse_ratio`/`relationship_density` 落后 ≥30%，或 `cycle_count` 显著多）生成对标建议（类比 CICD `_generate_recommendations :849`）
- **LLM 综合（可选）**：有 LLM 时基于评分差异 + 配置差异生成总结（类比 `_generate_summary_with_llm :645`）；无 LLM 走规则

### 4.5 报告（MD + HTML）

- **MD**：扩展 `_generate_ai_compare_md`（`:493`）——加「评分维度对比表」（5 维 score_a/score_b/winner）+「结构健康度表」+「配置差异」段（changed_items）。脚注统一标注"评分源自 AI 分析摘要（analysis_summary.json）"。
- **HTML**：新增 `_generate_ai_compare_html`，**复用 `_generate_compare_html`（`:972`）的 CSS 与卡片结构**，但作为独立方法（**不改 CICD 的 `_generate_compare_html`，零回归**）。差异点：
  - 标题"AI 工程化对比报告"
  - 评分维度 score_bar 渲染时 `score * 10`（0-10 → 0-100 宽度，design-reviewer #10：原 `width:{score}%` 硬假设 0-100，AI 0-10 会窄到不可见）
  - 标注"AI 评分 0-10 制"
  - 加配置差异 section
  - CSS 可抽 `_compare_css()` 公共静态方法供 CICD/AI 共用（可选，若抽则 CICD 侧仅改为调公共方法，须 CICD 回归）

### 4.6 `_run_both_compare` 改造（design-reviewer 阻塞#1，必须）

当前 `_run_both_compare:378-390` 只硬编码提取 4 个旧 key。改造为**整体透传结构化字段**：
```python
ai_cr = ai_result.get("comparison_result", {})
if ai_cr:
    comparison_result["ai_diff"] = {
        "added_items":        ai_cr.get("added_items", []),
        "removed_items":      ai_cr.get("removed_items", []),
        "changed_items":      ai_cr.get("changed_items", []),   # 新
        "added_domains":      ai_cr.get("added_domains", []),
        "removed_domains":    ai_cr.get("removed_domains", []),
        "ai_dimensions":      ai_cr.get("dimensions", []),       # 新（评分+结构维度）
        "ai_summary":         ai_cr.get("summary", ""),          # 新
        "ai_recommendations": ai_cr.get("recommendations", []),  # 新
        "ai_semantic_diff":   ai_cr.get("semantic_diff", ""),
    }
    comparison_result["analysis_type"] = "both"
```
> both 模式 AI 侧 score **不与 CICD score 相加/求均**（design-reviewer #5：跨引擎不可比），各自独立展示。

### 4.7 三 bug 修复

**bug#1（`core/compare.py`）**：`compare_projects()` 加参数 `analysis_type: Optional[str] = None`，initial_state 加 `"analysis_type": analysis_type`。返回适配：AI/both 时**不强转 AI 结果进 `ComparisonResult.dimensions`**（design-reviewer #3）——`ComparisonResult`（`core/types.py`）是 CICD 语义。需给 `ComparisonResult` 加可选字段承载 AI 结果（见 §5）。

**bug#2（`compare_dimensions.py:77-83`）**：修为：
```python
@property
def winner(self) -> str:
    if self.score_a is None or self.score_b is None:
        return "N/A"
    if self.score_a == self.score_b:
        return "tie"
    return "A" if self.score_a > self.score_b else "B"
```
> 同时让 `score_a`/`score_b` 支持 None（缺数据时）。

**bug#3（`compare_agent.py`）**：新增 `_load_domain_mapping(project, version)` 读 `<version_dir>/ai/domain_mapping.json`；`_run_ai_compare` 的 domains 从 `domain_mapping.get("domains", [])` 取（非 `ai_data.get("domains")`）。

---

## 5. 改动文件清单

| 文件 | 改动 |
|---|---|
| `compare_dimensions.py` | + `AI_SCORE_DIMENSIONS`/`AI_STRUCTURE_DIMENSION`；+ `calculate_ai_metrics`；修 `DimensionResult.winner`（tie + None）；`score_a/score_b: Optional[float]` |
| `compare_agent.py` | 重构 `_run_ai_compare`（消费 summary+ai_data+domain_mapping，算 AI 维度，配置差异，summary/recommendations，MD/HTML）；+ `_load_domain_mapping`；+ `_diff_items`；+ `_generate_ai_compare_html`；扩展 `_generate_ai_compare_md`；改造 `_run_both_compare`（透传结构化字段）；修 domains 数据源 |
| `core/compare.py` | `compare_projects()` 加 `analysis_type` 参数 + initial_state 透传 + AI/both 返回适配 |
| `core/types.py` | `ComparisonResult` 加可选字段（如 `ai_dimensions`/`ai_diff`/`changed_items`），AI 时填充，CICD 时 None |
| `tests/` | 新增 AI 对比单测 + bug#2 回归 + CICD 报告渲染回归（见 §7） |

---

## 6. 守约束（不改）

- **不动** `state.py`（`analysis_type`/`comparison_result`/`comparison_dir` 字段已存在）
- **不动** `cli/app.py`（`--type cicd|ai|both` 解析已存在 `:385`，`_handle_compare` 已透传 `:1029`）
- **不动** `main_graph.py`（CompareAgent 节点已在图里）
- **不改** CICD 的 `_run_cicd_compare`/`_generate_compare_html` 业务逻辑（仅 winner 修 bug#2，其余零改动，需回归）
- Agent 返回遵循现有 `{**state, ...}` 模式（CompareAgent 非并行节点）
- 不从 `merged_response` 反向提取；消费结构化真相源（`analysis_summary.json`/`ai_data.json`/`domain_mapping.json`）

---

## 7. 测试边界（精确用例）

**AI 对比单测**（造 fixture：`ai_data.json`/`analysis_summary.json`/`domain_mapping.json` 样本，两个项目）：
- `test_calculate_ai_metrics`：`reuse_ratio`/`relationship_density`/`cycle_count` 计算正确
- `test_calculate_ai_metrics_zero_items`：`item_count=0` → 指标=0，不除零
- `test_diff_items`：同名 item 的 type/tools/description/content/support_files 变更被检出；无变更不进列表
- `test_ai_score_dimension_winner`：score A>B→"A"、B>A→"B"、相等→"tie"、某边 None→"N/A"
- `test_ai_compare_empty_scores`：`analysis_summary.scores={}` → 评分维度全 N/A，不崩、HTML score_bar None 防护
- `test_ai_compare_domains_source`：domains 来自 `domain_mapping.json`（bug#3 回归）
- `test_run_ai_compare_full`：端到端产出 `comparison_result` 含 `dimensions`/`changed_items`/`recommendations`/`compare_html`
- `test_run_both_compare_passthrough`：both 模式 `ai_diff` 含 `changed_items`/`ai_dimensions`/`ai_recommendations`（阻塞#1 回归）

**bug 回归**：
- `test_dimension_result_winner_tie`：`score_a==score_b` → `"tie"`（bug#2）
- `test_dimension_result_winner_none`：score None → `"N/A"`
- `test_compare_projects_ai_type`：`compare_projects(p_a, p_b, analysis_type="ai")` 走 AI 路径（bug#1）
- `test_cicd_compare_html_winner_tie`：CICD 维度打平时 HTML winner-badge 显示"平手"、score_bar 不崩（bug#2 对 CICD 报告的影响回归）

**verify 四层**（implement-verify-review workflow 内）：
- L3 契约：`safe_run` grep（CompareAgent 调用点）、双引擎能力对称 audit（AI 维度/对比表与 CICD 能力对齐）、禁止事项
- L4 黑盒门：`--type ai` 端到端跑通，结构契约（comparison_result 字段齐全）

---

## 8. 风险与取舍

- **`_run_ai_compare` 重构幅度较大**：保留现有 items 集合 diff 语义，增量加维度/配置差异；domains 改源。重构须保证 `--type ai` 端到端可跑。
- **bug#2 波及 CICD 报告**：winner 修复后会改变 CICD 维度打平的渲染（None→"tie"），属用户可感知的行为修正，须 CICD 回归。
- **score 制不统一**：AI 0-10、CICD 0-100，both 模式各自独立展示不相加，HTML 标注制式。
- **结构指标精简**：仅 3 指标（复用度/密度/循环依赖），避免与 5 评分维度叠加过载。
- **heuristic 不可检测**：`_heuristic` 落盘被过滤，统一脚注提示评分来源，不强行检测。

---

## 9. 验收标准

1. `/compare A B --type ai` 产出含「5 评分维度对比表 + 结构健康度表 + 配置差异 + 改进建议」的 MD/HTML，评分维度 score 来自 `analysis_summary.scores`（非 LLM 判）
2. `/compare A B --type both` 的 `ai_diff` 含完整结构化字段（changed_items/ai_dimensions/ai_recommendations）
3. 同名 item 配置差异可被检出
4. bug#1/2/3 修复且各自回归用例通过
5. CICD 对比行为不回归（bug#2 winner 修正除外）
6. verify 四层（L1-L4）全过
