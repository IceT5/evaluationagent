# -*- coding: utf-8 -*-
"""回归：CICD 报告补证段折叠展示（feature-supplement-fold）。

渲染层 _render_detail_with_folded_supplement 把 detail_markdown 里的
**补证内容（Tool Use）** 标记后的补证段用 <details> 折叠（report.html）。
注入层 / _md_to_html / Markdown 报告均不动。
"""
from evaluator.agents.reporter_agent import ReporterAgent

SUPP_MARKER = '**补证内容（Tool Use）**'


def _reporter():
    return ReporterAgent()


def test_no_supplement_marker_no_details():
    """(a) 无补证标记 → 不含 <details，正常转 markdown"""
    r = _reporter()
    html = r._render_detail_with_folded_supplement("### a.yml\n\n**目的**: 测试\n")
    assert "<details" not in html
    assert "<strong>目的</strong>" in html


def test_with_supplement_marker_folded():
    """(b) 有补证标记 → 含 details + summary，标记本身不进 HTML，补证正文在 details 内"""
    r = _reporter()
    detail = f"### a.yml\n\n**目的**: x\n\n{SUPP_MARKER}\n\n补证正文关键句\n"
    html = r._render_detail_with_folded_supplement(detail)
    assert '<details class="supplement-details">' in html
    assert "<summary" in html and "补证内容（Tool Use）" in html
    # 标记本身被 split 移除（不进 HTML）
    assert SUPP_MARKER not in html
    # 静态详情 + 补证正文都在
    assert "<strong>目的</strong>" in html
    assert "补证正文关键句" in html
    # 补证正文在 summary 之后（即 details 体内）
    summary_pos = html.find("<summary")
    body_pos = html.find("补证正文关键句")
    assert body_pos > summary_pos > 0


def test_empty_detail_returns_placeholder():
    """(c) 空 detail → 暂无详情"""
    r = _reporter()
    assert r._render_detail_with_folded_supplement("") == '<p>暂无详情</p>'


def test_multiple_markers_only_first_split():
    """(d) 多标记 → split(1) 只切第一处，第 2+ 标记留折叠体内（粗体，不递归折叠）"""
    r = _reporter()
    detail = (f"### a.yml\n\n**目的**: x\n\n{SUPP_MARKER}\n\n第一批补证\n\n"
              f"{SUPP_MARKER}\n\n第二批补证\n")
    html = r._render_detail_with_folded_supplement(detail)
    # 只有一个 <details>（不递归折叠）
    assert html.count('<details class="supplement-details">') == 1
    # 第二批补证在折叠体内
    assert "第二批补证" in html
    # 第二个标记被 _md_to_html 转成 <strong> 粗体行留在体内
    assert "<strong>补证内容（Tool Use）</strong>" in html


def test_supplement_with_table_codeblock_list():
    """(e) 补证含表格 + 代码块 + 列表 → 折叠体内渲染正确"""
    r = _reporter()
    supp = (
        "补证分析：\n\n"
        "| 模块 | 职责 |\n|------|------|\n| A | x |\n\n"
        "```python\nprint(1)\n```\n\n"
        "- 项目一\n- 项目二\n"
    )
    detail = f"### a.yml\n\n**目的**: x\n\n{SUPP_MARKER}\n\n{supp}"
    html = r._render_detail_with_folded_supplement(detail)
    assert "<table>" in html and "<th>" in html
    assert "<pre>" in html and "print" in html
    assert "<ul>" in html or "<ol>" in html


def test_empty_supplement_after_marker():
    """(f) 标记在但后半空 → details 渲染空体，不崩"""
    r = _reporter()
    detail = f"### a.yml\n\n**目的**: x\n\n{SUPP_MARKER}\n\n"
    html = r._render_detail_with_folded_supplement(detail)
    assert '<details class="supplement-details">' in html
    assert "</details>" in html  # 结构完整不崩
