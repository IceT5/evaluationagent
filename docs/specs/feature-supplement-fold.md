# Spec: CICD 报告补证段折叠展示（HTML `<details>`）

- **spec_id**: `feature-supplement-fold`
- **type**: feature（展示形态优化）
- **risk**: low（只改渲染层 `_generate_stage_contents` + CSS；不改数据契约/注入层/真相源/Markdown 报告）
- **日期**: 2026-08-04
- **预览**：`.claude/scripts/render_folded_preview.py` 已渲染 3 代表 workflow 折叠效果，用户确认 OK

---

## 1. 背景

`fix-cicd-tooluse-supplement-missing`（commit `52c5b68`）已让 Phase B 补证全量回挂到 `workflow_details_data.workflow_entries[wf].detail_markdown`（注入层追加 `**补证内容（Tool Use）**` 标记 + 清洗后补证）。但补证内容长（v52 pytorch 实测 120 workflow、平均 5-9K 字符/块），HTML 报告（report.html）卡片全展开后极长，可读性差。用户要求折叠。

## 2. 方案（渲染层处理，注入层不动）

**原则**：折叠是展示形态，在渲染层处理；`detail_markdown`（结构化真相源）保持纯 markdown，不混 HTML；`_md_to_html`（通用转换）不改。

### 2.1 新增渲染辅助方法（reporter_agent.py，ReporterAgent 类内）
在 `_generate_stage_contents` 之前新增：
```python
def _render_detail_with_folded_supplement(self, detail_markdown: str) -> str:
    """渲染 detail_markdown；补证段（**补证内容（Tool Use）** 之后）用 <details> 折叠。

    - 无补证标记：直接 _md_to_html
    - 有补证标记：split 出静态详情与补证，静态正常转，补证单独转后包裹 <details>
    - 补证标记本身被 split 移除（不进 HTML），summary 用固定文案
    """
    if not detail_markdown:
        return '<p>暂无详情</p>'
    SUPP_MARKER = '**补证内容（Tool Use）**'
    if SUPP_MARKER not in detail_markdown:
        return self._md_to_html(detail_markdown)
    parts = detail_markdown.split(SUPP_MARKER, 1)
    static_html = self._md_to_html(parts[0].rstrip())
    supp_html = self._md_to_html(parts[1].strip())
    return (static_html +
            '\n<details class="supplement-details">\n'
            '<summary class="supplement-summary">🔧 补证内容（Tool Use）— 点击展开</summary>\n'
            f'<div class="supplement-body">\n{supp_html}\n</div>\n</details>')
```

### 2.2 卡片渲染调用点（`_generate_stage_contents`，约 line 3636）
当前：
```python
                <div class="workflow-card-body collapsed">
                    {self._md_to_html(detail_markdown) if detail_markdown else '<p>暂无详情</p>'}
                </div>
```
改为：
```python
                <div class="workflow-card-body collapsed">
                    {self._render_detail_with_folded_supplement(detail_markdown)}
                </div>
```
（`_render_detail_with_folded_supplement` 内部已处理空值 fallback）

### 2.3 折叠 CSS（reporter CSS 段，`script-details` CSS 附近，约 line 2487-2495 后追加）
```css
/* 复用 .script-details 同款样式（与全站设计系统一致）；实际落地见 reporter_agent.py:2509-2543 */
.supplement-details { margin: 18px 0; border: 1px solid #e0e0e0; border-radius: 8px; background: #f8f9fa; }
.supplement-summary { padding: 12px 16px; cursor: pointer; font-weight: 500; color: var(--primary); list-style: none; display: flex; align-items: center; gap: 8px; user-select: none; }
.supplement-summary::-webkit-details-marker { display: none; }
.supplement-summary::before { content: "▶"; font-size: 10px; transition: transform 0.2s; }
.supplement-details[open] .supplement-summary::before { transform: rotate(90deg); }
.supplement-body { padding: 12px 16px; border-top: 1px solid #e0e0e0; background: #fff; border-radius: 0 0 8px 8px; }
```

## 3. 关键约束
- **只影响 HTML 报告**（report.html，ReporterAgent）。CI_ARCHITECTURE.md（ReportGenerationAgent，Markdown）不动——Markdown 源文件补证保持全展开（GFM `<details>` 支持不确定，且源文件全展开可接受）。
- **注入层不动**：`_attach_supplements_to_workflow_details`（llm_invocation_agent.py）仍追加 `**补证内容（Tool Use）**` 标记 + 补证。补证标记是渲染层 split 的锚点。
- **`_md_to_html` 不改**：透传裸 HTML 标签的特性已验证（代码块外 `<details>` 不转义）。
- **补证标记一致性（4 处共享契约，改标记须全同步）**：标记字符串 `**补证内容（Tool Use）**`（全角括号）当前被 4 处消费，本 feature 不改标记，但未来若改须全同步：
  1. `llm_invocation_agent.py` `_attach_supplements_to_workflow_details`（注入点，追加到 detail_markdown）
  2. `cicd_summary_generation_agent.py:116`（phase_b_count 统计锚点：`if "**补证内容（Tool Use）**" in detail`）
  3. `skills/ci_analyzer/cicd_summary_tools.py:37`（has_phase_b 检测，**高风险目录**）
  4. 本次新增 `reporter_agent.py` `_render_detail_with_folded_supplement`（split 锚点）
  漏同步任一处 → split/统计/检测静默失效。

## 4. 测试边界
| 层 | 断言 |
|----|------|
| L1 单测 | `_render_detail_with_folded_supplement`：(a) 无补证标记 → 不含 `<details`、正常转 markdown；(b) 有补证标记 → 含 `<details class="supplement-details">` + `<summary` 含"补证内容（Tool Use）"、补证标记本身 `**补证内容（Tool Use）**` 不进 HTML（count==0）、补证正文在 details 内；(c) 空 detail → '<p>暂无详情</p>'；(d) 同一 detail 含**多个**补证标记（多 batch 命中场景）→ `split(...,1)` 只切第一处折叠，第 2+ 个标记作为粗体行留在折叠体内（不递归折叠、不崩）；(e) 补证体内含普通表格 + 代码块 + 列表 → 折叠体内 `<table>`/`<pre>`/`<ul>` 渲染正确；(f) 空补证（标记在但后半空）→ `<details>` 渲染空体，不崩 |
| L4 图级 | 跑 v52 或 fixture，report.html 含 `supplement-details` 折叠结构；无补证的 workflow 卡片不含 details；与上次 fix-cicd-tooluse-supplement-missing 的 L4 黑盒（FakeLLMClient graph.invoke）不冲突 |

## 5. 不在本次范围
- CI_ARCHITECTURE.md（Markdown 报告）补证折叠（GFM details 支持不确定，后续评估）。
- 折叠粒度（补证内部按 H3 子段再折叠）——本次整段折叠。
- 默认展开/折叠状态/折叠记忆——默认折叠（`<details>` 不带 `open`）。
- AI 链路（AI 无 entity 级补证，不涉及）。

## 6. 触发确定性核心段
```
Workflow(scriptPath=".claude/workflows/implement-verify-review.wf.js",
  args={spec_doc:<本文件完整内容>, feature:"feature-supplement-fold",
        type:"feature", spec_id:"feature-supplement-fold"})
```
