# /compare 实测问题修复实施文档

- **spec_id**: `compare-cli-fixes`
- **type**: bugfix（3 个活跃 bug）+ 体验改进（--type 默认值 + 版本号模糊匹配）
- **scope**: Agent（`compare_agent.py`）+ CLI（`cli/app.py`，高风险）+ Storage（`storage/manager.py`，高风险）+ 测试
- **risk**: high（动 2 个高风险模块：`cli/app.py`、`storage/manager.py`）
- **needs_symmetry**: 否（compare 是单一跨引擎能力 + 展示层，非 cicd/ai 镜像对）
- **design-review**: 已过（opus 独立上下文，3 重要 + 4 次要意见已全部并入本文）
- **触发来源**：用户实测 `/compare pytorch TensorRT-LLM --type both` 报错 + AI 维度不显示 + 参数体验差

> 本文档假定 implementer 零上下文。所有行号以编写时为准，实施时以实际代码为准。开工前 `python .claude/hooks/debug_override.py` 开 override（本次动 `cli/app.py` + `storage/manager.py` 两处高风险），改完 `... clear`。

---

## 1. 问题清单（已逐行核实，design-reviewer 全部确认）

### bug#1：`name 'version_a' is not defined` 运行时 NameError
- **现象**：`[WARN] LLM 分析失败: name 'version_a' is not defined，使用规则分析`
- **位置**：`compare_agent.py` `_run_cicd_compare`：`:135-136` 漏取 version，`:199-200` 使用
- **根因**：`_run_cicd_compare` 开头只 `state.get("project_a"/"project_b")`（:135-136），**漏取 `version_a/version_b`**；而 `:199-200` 的 LLM 语义分析分支 `self.storage.get_version_dir(project_a, version_a)` 引用了它们 → NameError，被 `:210 except` 捕获降级
- **后果**：凡配 LLM 的 cicd/both 对比，LLM 语义分析必抛异常降级（耗时白费、`semantic_diff` 永远 None）
- **注意**：非上次 `ai-compare-align-cicd` 引入（`_run_cicd_compare` 是原有逻辑），但是长期活跃 bug，本次顺带修

### bug#2：`--type both` 终端只显示 CICD 维度，AI 维度完全不显示（+ `--type ai` 会崩）
- **位置**：`cli/app.py` `_handle_compare` 展示层 `:1058-1084`
- **根因**：展示层只读 `comparison_result["dimensions"/"summary"/"recommendations"/"semantic_diff"]`（both 模式下这些**全是 CICD 的**），**从不读 `comparison_result["ai_diff"]`**。AI 维度数据已正确算出塞进 `ai_diff.ai_dimensions`（见 `_run_both_compare:402-412`），但终端无渲染分支
- **附带 bug**：`:1064` `dim['score_a']:.0f` —— `--type ai` 时结构维度 `score_a=None`（`_build_ai_dimensions:575` 明确置 None），`None:.0f` → **TypeError 崩溃**；且 AI 0-10 与 CICD 0-100 混排无区分

### bug#3：帮助信息缺版本号说明 + `--type` 必需
- **位置**：`cli/app.py:963-980`
- **根因**：帮助列了 `--version-a/--version-b` 但**示例无一带版本号**，用户不知格式（实际 `v1_20260701_120000`，见 `storage/models.py:23-32`）；`--type` 标"必需"，`/compare A B` 直接报错（`:977-980`）

---

## 2. 详细设计

### 2.1 bug#1 修复（`compare_agent.py`，非高风险）

`_run_cicd_compare` 开头（`:135-136` 之后）补：
```python
project_a = state.get("project_a")
project_b = state.get("project_b")
version_a = state.get("version_a")   # 新增（bug#1：原漏取导致 :199 NameError）
version_b = state.get("version_b")   # 新增
```
仅此两行，`:199-200` 的 `get_version_dir(project_a, version_a)` 即可正常解析。**不改其他逻辑**。

### 2.2 bug#2 修复（`cli/app.py` 展示层，高风险）

`_handle_compare` 的展示段（`:1058-1089`）重构为**按 `analysis_type` 分支**。

**comparison_result 结构备忘**（核实自 compare_agent.py，design-reviewer 逐键确认）：
- cicd 模式：顶层 `dimensions`(CICD) / `summary` / `recommendations` / `semantic_diff`；无 `ai_diff`；无 `analysis_type`（视为 cicd）
- ai 模式（`_run_ai_compare:340-355`）：顶层 `analysis_type="ai"` / `dimensions`(AI: 5 评分+1 结构) / `summary` / `recommendations` / `changed_items` / `added_items` / `removed_items` / `semantic_diff`
- both 模式（`_run_both_compare:399-413`）：顶层是 CICD 的 `dimensions`/`summary`/`recommendations`/`semantic_diff` + `ai_diff{...}` + `analysis_type="both"`
- **`ai_diff` 内键名前缀不一致（关键易错点）**：`changed_items/added_items/removed_items/added_domains/removed_domains` **无 `ai_` 前缀**；`ai_dimensions/ai_summary/ai_recommendations/ai_semantic_diff` **带 `ai_` 前缀**

**展示层新逻辑**（替换 `:1058-1084`）——**采用归一化方案**（design-reviewer 次要#1，消除 prefix 半前缀错位风险）：
```python
analysis_type = comparison_result.get("analysis_type") or "cicd"

# ---- CICD 段（cicd + both 都有 CICD 顶层 dimensions）----
if analysis_type in ("cicd", "both"):
    self._render_cicd_compare_output(comparison_result, project_a, project_b)

# ---- AI 段 ----
if analysis_type == "ai":
    # ai 模式：AI 字段在 comparison_result 顶层，直接渲染
    self._render_ai_compare_output(comparison_result, project_a, project_b)
elif analysis_type == "both":
    ai_diff = comparison_result.get("ai_diff") or {}
    if ai_diff:
        # both 模式：ai_diff 内键名前缀不一致（ai_dimensions 带 ai_、changed_items 不带），
        # 先归一化成与 ai 模式顶层同构的 dict，渲染层永远用无前缀访问
        normalized = {
            "dimensions": ai_diff.get("ai_dimensions", []),
            "recommendations": ai_diff.get("ai_recommendations", []),
            "summary": ai_diff.get("ai_summary", ""),
            "semantic_diff": ai_diff.get("ai_semantic_diff", ""),
            "changed_items": ai_diff.get("changed_items", []),
            "added_items": ai_diff.get("added_items", []),
            "removed_items": ai_diff.get("removed_items", []),
        }
        self._render_ai_compare_output(normalized, project_a, project_b)
```

**抽两个私有方法**（写在 `_handle_compare` 之后）：

`_render_cicd_compare_output(self, cr, project_a, project_b)`：把现有 `:1058-1084` 的 CICD 渲染（维度得分表 + semantic_diff + summary + recommendations）**原样搬入**。**渲染逻辑不变**，仅搬迁，保证 cicd 零回归。注意 `:1064` 的 `dim['score_a']:.0f` **必须保留**（CICD score 是 0-100 浮点、必有值，`:.0f` 安全；不要误加 None 防护，design-reviewer 次要#4）。

`_render_ai_compare_output(self, cr, project_a, project_b)`：新增。**单一入参形态**（cr 永远是归一化后的无前缀 dict，无论 ai 还是 both 模式）：
```python
def _render_ai_compare_output(self, cr, project_a, project_b):
    """渲染 AI 对比到终端。cr 为归一化无前缀 dict。"""
    STRUCTURE_NAME = "结构健康度"   # 与 compare_dimensions.AI_STRUCTURE_DIMENSION["name"] 一致
    dims = cr.get("dimensions", []) or []
    if dims:
        self.output_func("\nAI 评分维度（0-10 制）:")
        for d in dims:
            name = d.get("name", "")
            if name == STRUCTURE_NAME:
                continue   # 结构维度单独渲染（见下）
            sa, sb = d.get("score_a"), d.get("score_b")
            sa_str = f"{sa:.1f}/10" if sa is not None else "N/A"
            sb_str = f"{sb:.1f}/10" if sb is not None else "N/A"
            winner = d.get("winner", "N/A")
            wname = {"A": project_a, "B": project_b, "tie": "平手"}.get(winner, "N/A")
            self.output_func(f"  {name}: {project_a}={sa_str} | {project_b}={sb_str} | 胜出: {wname}")
        # 结构健康度（score=None，渲染 metrics，不走 score）
        struct = next((d for d in dims if d.get("name") == STRUCTURE_NAME), None)
        if struct:
            self.output_func("\n结构健康度:")
            for m in struct.get("metrics", []):
                va, vb = m.get("value_a"), m.get("value_b")
                unit = m.get("unit", "")
                va_str = f"{va}{unit}" if va is not None else "N/A"
                vb_str = f"{vb}{unit}" if vb is not None else "N/A"
                winner = m.get("winner", "N/A")
                wname = {"A": project_a, "B": project_b, "tie": "平手"}.get(winner, "N/A")
                self.output_func(f"  {m.get('name')}: {project_a}={va_str} | {project_b}={vb_str} | 胜出: {wname}")

    # 新增 / 移除 Items（design-reviewer 重要#2：补齐，与 MD/HTML 报告信息量对齐）
    added = cr.get("added_items", []) or []
    removed = cr.get("removed_items", []) or []
    if added:
        self.output_func(f"\n新增 Items ({len(added)}):")
        for item in added[:10]:
            self.output_func(f"  + {item}")
    if removed:
        self.output_func(f"\n移除 Items ({len(removed)}):")
        for item in removed[:10]:
            self.output_func(f"  - {item}")

    # 配置差异（同名 item 字段级变更）
    changed = cr.get("changed_items", []) or []
    if changed:
        self.output_func(f"\n配置差异（共有 Items 变更 {len(changed)} 项）:")
        for c in changed[:5]:
            self.output_func(f"  - {c.get('name')}")

    # AI 建议
    recs = cr.get("recommendations", []) or []
    if recs:
        self.output_func("\nAI 改进建议:")
        for i, r in enumerate(recs[:5], 1):
            self.output_func(f"  {i}. {r}")
```
> **None 防护是本 bug 的核心**：AI 结构维度 `score_a=None`，绝不能用 `:.0f`/`:.1f`；所有 value/score 取出后先判 None。归一化后渲染层不再有任何前缀分支，键名错位风险归零。

### 2.3 bug#3 + --type 默认 both（`cli/app.py`，高风险）

**`--type` 默认 both**（`:977-980`）：
```python
# 原：if not analysis_type: 报错 return False
# 改：
if not analysis_type:
    analysis_type = "both"
    self.output_func("  [提示] 未指定 --type，默认 both（同时对比 CICD + AI）。可用 --type cicd|ai 收窄。")
```
解析正则 `:385` 的 `--type` 已是可选（`(?:...)?`），无需改正则。

**帮助文案改进**（`:963-974`）：`--type` 从"必需"改"可选，默认 both"；`--version-a/b` 补格式说明 + 前缀；`--dim` 补合法值（design-reviewer 次要#3）；示例加带版本号 + 省略 type 的例子：
```
用法: /compare <project_a> <project_b> [--type <cicd|ai|both>] [options]
  project_a, project_b: 项目名称（必需）
  --type: 对比类型 cicd|ai|both（可选，默认 both）
  --version-a: 项目A的版本号（可选，默认最新；支持前缀如 v1 匹配 v1_<时间戳>）
  --version-b: 项目B的版本号（可选，同上）
  --dim: CICD 对比维度，逗号分隔（可选；合法值: complexity,best_practices,maintainability）

版本号格式: v<序号>_<时间戳>，如 v1_20260701_120000。省略则用最新版本；
  可用 /show <project> 查看历史版本，或传前缀（v1）简写。

示例:
  /compare proj1 proj2                         # 默认 both，各项目最新版本
  /compare proj1 proj2 --type cicd
  /compare proj1 proj2 --type ai
  /compare proj1 proj2 --type cicd --version-a v1 --version-b v2
```

### 2.4 版本号前缀模糊匹配（`storage/manager.py`，高风险）

`_get_version_dir`（`:68-78`）改造：`version_id` 非空时，**精确优先，失败则前缀匹配**。向后兼容（精确路径存在时行为不变）。
```python
def _get_version_dir(self, project_name: str, version_id: Optional[str] = None) -> Path:
    project_dir = self._get_project_dir(project_name)
    if version_id is None:
        latest_link = project_dir / "latest"
        if latest_link.is_symlink():
            return latest_link.resolve()
        versions = self._list_versions(project_name)
        if not versions:
            raise ValueError(f"No versions found for project: {project_name}")
        return project_dir / versions[-1]

    # 精确匹配优先（向后兼容）
    exact = project_dir / version_id
    if exact.exists():
        return exact

    # 前缀模糊匹配：v1 → v1_20260701_120000
    # 用 version_id + "_" 做前缀，避免 "v1" 误匹配 "v10_"
    versions = self._list_versions(project_name)
    matches = [v for v in versions if v.startswith(version_id + "_")]
    if len(matches) == 1:
        return project_dir / matches[0]
    if not matches:
        raise ValueError(
            f"Version not found: {version_id} for project {project_name}"
            + (f" (available: {versions[-3:]})" if versions else " (no versions)")
        )
    # 多匹配：序号由 generate_version_id 保证唯一，此分支理论上不可达；
    # 但防人为建目录/并发撞车——报错提示候选，不静默猜测（design-reviewer 重要#3）
    raise ValueError(
        f"Ambiguous version '{version_id}' for project {project_name}, candidates: {matches}"
    )
```
> 不改 `get_version_dir`（`:140-155`，wrapper，catch ValueError 返回 None）与 `load_project`（`:269-288` 复用 `_get_version_dir`），它们自动受益。`_list_versions`（`:157-166`）已 sort，复用。

---

## 3. 改动文件清单

| 文件 | 风险 | 改动 |
|---|---|---|
| `src/evaluator/agents/compare_agent.py` | 低 | `_run_cicd_compare` 补 `version_a/version_b` 取值（2 行） |
| `src/evaluator/cli/app.py` | **高** | 展示层按 analysis_type 分支 + 抽 `_render_cicd_compare_output`/`_render_ai_compare_output`（归一化）；`--type` 默认 both；帮助文案 |
| `src/storage/manager.py` | **高** | `_get_version_dir` 加前缀模糊匹配（精确优先，多匹配报错，向后兼容） |
| `tests/` | - | 见 §5 |

---

## 4. 守约束（不改）

- 不动 `state.py`（`version_a/version_b/analysis_type/comparison_result` 字段已存在）
- 不动 `main_graph.py`、`routes.py`、`base_agent.py`
- 不动解析正则（`:385`，`--type` 已可选）
- 不动 `_handle_compare` 的 state 构造段（`:996-1034`，含图调用入参）
- 不改 CICD 对比业务逻辑（`_run_cicd_compare` 仅补 2 行取值，展示层 CICD 渲染仅搬迁）
- 不改 `compare_dimensions.py`（AI 维度体系上次已交付）
- Agent 返回遵循 `{**state, ...}`；消费结构化真相源（不碰 `merged_response`）

---

## 5. 测试边界（精确用例）

**compare_agent**（复用 `tests/agents/test_compare_agent.py` 现有 fixture）：
- `test_cicd_compare_llm_path_no_nameerror`：配置 llm（mock）跑 cicd 对比，`version_a/version_b` 不再 NameError，`semantic_diff` 非 None（mock 返回）。回归 bug#1。

**storage**（**新建 `tests/storage/`**——design-reviewer 次要#2 确认该目录不存在；用真 `StorageManager` + tmp dir 建 `v1_<ts>`/`v10_<ts>` 目录，**不可复用** `test_compare_agent.py` 的 `FakeStorage`——它精确匹配、不反映模糊匹配行为）：
- `test_get_version_dir_exact`：精确 version_id 命中
- `test_get_version_dir_prefix_match`：`v1` 匹配 `v1_20260701_120000`，返回该目录
- `test_get_version_dir_prefix_no_v10_collision`：仅有 `v10_xxx` 时，`v1` **不**误匹配（`v1_` 前缀 != `v10_`）→ ValueError
- `test_get_version_dir_ambiguous_raises`：建 `v1_a`、`v1_b` 两目录，`v1` 前缀多匹配 → ValueError(Ambiguous)（design-reviewer 重要#3 补）
- `test_get_version_dir_no_match_raises`：不存在的 version_id → ValueError（被 `get_version_dir` catch 为 None）
- `test_get_version_dir_none_latest`：`version_id=None` 仍取 latest（不回归）

**cli 展示层**（mock `output_func` 收集输出字符串）：
- `test_compare_ai_mode_no_crash`：`--type ai`，comparison_result 含结构维度(score=None)，展示层不崩（None 防护）。回归 bug#2 附带。
- `test_compare_both_shows_ai_dims`：`--type both`，终端输出含「AI 评分维度」+「结构健康度」+「配置差异」+「新增/移除 Items」段（从 ai_diff 归一化渲染）。回归 bug#2 + design-reviewer 重要#2。
- `test_compare_cicd_unchanged`：`--type cicd` 输出与改前一致（CICD 维度得分表，`:.0f` 保留，零回归）。
- `test_compare_default_type_both`：省略 `--type` → `analysis_type="both"`，不报错，有默认提示。

**verify 四层**（workflow 内）：
- L3：`safe_run` grep（CompareAgent 调用点不变）、状态契约、禁止事项；展示层改动不碰 state
- L4：黑盒门跑 `--type cicd|ai|both` 三路径 + 接口层，结构契约 + 终端输出含 AI 段

---

## 6. 风险与取舍

- **动 2 个高风险模块**：`cli/app.py`（CLI 总入口）、`storage/manager.py`（跨引擎存储）。前者改动 confined 在 `_handle_compare` 展示段（`:1058-1089`）+ 帮助文案（`:963-980`）+ `--type` 默认（`:977-980`），**不动**图调用/state 构造（`:996-1034`）；后者 confined 在 `_get_version_dir`（精确优先保证向后兼容）。开 override 实施。
- **模糊匹配的 v1 vs v10**：用 `version_id + "_"` 前缀规避（`v1_` != `v10_`）；多匹配报错不猜测——均有专项回归用例。
- **归一化方案**：both 模式渲染前一次性归一化 `ai_diff`，渲染层 `_render_ai_compare_output` 单一入参形态，消除键名错位风险，测试更简单。
- **展示层搬迁零回归**：CICD 渲染逻辑原样搬入 `_render_cicd_compare_output`（保留 `:.0f`），不改计算，有 `test_compare_cicd_unchanged` 守。
- **--type 默认 both 改变行为**：原省略 --type 报错，现默认 both。这是用户确认的产品决策。cicd-only 用户需显式 `--type cicd`。

---

## 7. 验收标准

1. `/compare A B --type cicd`（配 LLM）不再 `version_a is not defined`，`semantic_diff` 有值（bug#1）
2. `/compare A B --type both` 终端显示 CICD 维度 **且** AI 评分维度 + 结构健康度 + 配置差异 + 新增/移除 Items + AI 建议（bug#2）
3. `/compare A B --type ai` 不崩，显示 AI 维度（结构维度 score=None 正确 N/A）（bug#2 附带）
4. `/compare A B`（省略 type）默认 both，不报错（bug#3 + 决策）
5. `/compare A B --version-a v1` 前缀匹配到 `v1_<ts>`，不误匹配 `v10_`；多匹配报错（模糊匹配）
6. 帮助信息含版本号格式 + 带版本号示例 + --dim 合法值（bug#3）
7. cicd 模式输出零回归
8. verify 四层（L1-L4）全过

---

## 补充修复（交付后实测发现）：参数顺序无关解析

**问题**：`CommandParser.COMMANDS["compare"]` 原正则把可选参数顺序写死为 `--version-a --version-b --type --dim`（顺序固定可选组）。用户按帮助示例把 `--type` 放最前（`/compare A B --type ai --version-a v1`）则整条正则不匹配 → 解析失败回退帮助。

**根因**：本次帮助示例改为 `--type` 在前，但正则顺序固定未同步，示例与正则矛盾（本次交付遗漏）。

**修法**（`cli/app.py`）：
- compare 正则放宽为 `^/compare <project_a> <project_b> (?P<options>.*)$`
- `CommandParser.parse` 对 compare 调用新增 `_parse_compare_options(options_str)` token 解析（顺序无关提取 `--version-a/--version-b/--type/--dim`，向后兼容原顺序）
- 帮助文案补「（--type / --version-a / --version-b / --dim 顺序任意）」

**测试**：`tests/cli/test_command_parser.py`（7 用例：`--type` 在前 / 原顺序兼容 / 无 flag / 省 --type / --dim+--type / --dim 在 --type 前不被吃掉 / 非法 --type 忽略）。

---

## 补充修复 2（实测发现）：latest 解析 + 版本号字典序

**问题**：`/compare A B --type ai --version-a <v>` 只指定 A 版本时，B 走默认 latest。报错"B 的 AI 分析数据不存在"但数据实际存在（实测 TensorRT-LLM）。

**根因（双 bug，`storage/manager.py`）**：
1. `_get_version_dir(None)` 只认 `latest.is_symlink()`。Windows 无 symlink 权限时 `_create_latest_link` fallback 到 copytree，latest 成实体目录 → `is_symlink()` False → 忽略 latest，fallback 到 `versions[-1]`。
2. `_list_versions` 字典序排序。version_id `v<num>_<ts>` 字典序 ≠ 数值序：`v9_..` > `v104_..`（'9'>'1'）→ `versions[-1]` = v9（4 月老版本，无 ai 数据），而非真正的最新 v104。

**修法**：
- `_get_version_dir(None)`: `is_symlink()` → `exists()`（symlink 与 copytree 实体目录都识别为 latest）
- `_list_versions`: 数值序排序（按 `v<num>_` 的 num），`versions[-1]` 真正指向最新版本

**验证**：真实数据 TensorRT-LLM 解析到 latest（v104 copytree），`ai_data.json` 存在。
**测试**：`test_get_version_dir_none_copytree_latest` + `test_list_versions_numeric_sort`。
