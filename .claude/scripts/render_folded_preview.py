# -*- coding: utf-8 -*-
"""折叠预览：3 个代表 workflow 卡片，补证段用 <details> 折叠。
验证折叠方案效果（不改源码，用 reporter._md_to_html + 手工 details 包裹）。"""
import sys, re
sys.path.insert(0, r'F:\code\evaluationagent\src')
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from evaluator.agents.reporter_agent import ReporterAgent
from evaluator.agents.cicd.llm_invocation_agent import _clean_incremental_markdown

DATA = r'F:\eval-agent\data\projects\pytorch\v52_20260803_215105'
md = open(f'{DATA}/cicd/CI_ARCHITECTURE.md', encoding='utf-8').read()
llm = open(f'{DATA}/cicd/llm_response.md', encoding='utf-8').read()

# 取 detail
H3 = re.compile(r'(?m)^###\s+(\d+\.\d+)\s+(.+?)\s*$')
marks = [m for m in H3.finditer(md) if m.group(2).strip().endswith('.yml')]
detail_by_wf = {}
for i, m in enumerate(marks):
    wf = m.group(2).strip()
    body = md[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(md)]
    h2 = re.search(r'(?m)^##\s+(?=[^#])', body)
    if h2:
        body = body[:h2.start()]
    detail_by_wf[wf] = f'### {wf}\n\n{body.strip()}'

# 解析补证 + 清洗
idx = llm.find('## 增量补证（Tool Use）')
chapter = llm[idx:]
seg = re.compile(r'(?m)^####\s+(?P<wf>[A-Za-z0-9_./-]+\.yml)[ \t]*$')
divs = list(seg.finditer(chapter))
supp_by_wf = {}
for i, m in enumerate(divs):
    wf = m.group('wf')
    end = divs[i + 1].start() if i + 1 < len(divs) else len(chapter)
    cleaned = _clean_incremental_markdown(chapter[m.end():end].strip())
    if cleaned:
        supp_by_wf[wf] = cleaned

reporter = ReporterAgent()
TARGETS = ['check_mergeability_ghstack.yml', 'attention_op_microbenchmark.yml', 'build-vllm-wheel.yml']
SUPP_MARKER = '**补证内容（Tool Use）**'

cards = []
for wf in TARGETS:
    detail = detail_by_wf.get(wf, f'### {wf}\n\n（无静态详情）')
    supp = supp_by_wf.get(wf)
    supp_chars = len(supp) if supp else 0
    if supp:
        detail = detail.rstrip() + '\n\n' + SUPP_MARKER + '\n\n' + supp
    # 折叠渲染：split 补证段，前半正常转，后半包裹 <details>
    if SUPP_MARKER in detail:
        parts = detail.split(SUPP_MARKER, 1)
        static_html = reporter._md_to_html(parts[0].rstrip())
        supp_html = reporter._md_to_html(parts[1].strip())
        body = (static_html +
                f'\n<details class="supplement-details">\n'
                f'<summary class="supplement-summary">🔧 补证内容（Tool Use）— 点击展开</summary>\n'
                f'<div class="supplement-body">\n{supp_html}\n</div>\n</details>')
    else:
        body = reporter._md_to_html(detail)
    cards.append(f'<div class="workflow-card"><div class="workflow-card-header"><h4>{wf}</h4></div>'
                 f'<div class="workflow-card-body">{body}</div></div>')

css = '''
<style>
body { font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; max-width: 1100px; margin: 0 auto; padding: 24px; color: #1f2328; }
.workflow-card { border: 1px solid #d0d7de; border-radius: 8px; margin: 20px 0; overflow: hidden; }
.workflow-card-header { background: #f6f8fa; padding: 12px 16px; border-bottom: 1px solid #d0d7de; display: flex; justify-content: space-between; align-items: center; }
.workflow-card-header h4 { margin: 0; font-size: 1.05em; }
.badge { background: #ddf4ff; color: #0969da; padding: 2px 10px; border-radius: 12px; font-size: 0.85em; }
.workflow-card-body { padding: 14px 18px; }
.supplement-details { margin-top: 18px; border: 1px solid #d0d7de; border-radius: 6px; background: #fff; }
.supplement-summary { cursor: pointer; padding: 10px 14px; font-weight: 600; color: #0969da; list-style: none; user-select: none; }
.supplement-summary::-webkit-details-marker { display: none; }
.supplement-summary::before { content: '▶'; margin-right: 8px; transition: transform 0.2s; display: inline-block; font-size: 0.8em; }
.supplement-details[open] .supplement-summary::before { transform: rotate(90deg); }
.supplement-body { padding: 12px 16px; border-top: 1px solid #d0d7de; background: #fafbfc; }
.supplement-body table { border-collapse: collapse; margin: 8px 0; }
.supplement-body th, .supplement-body td { border: 1px solid #d0d7de; padding: 6px 10px; }
.supplement-body th { background: #f6f8fa; }
.supplement-body pre { background: #f6f8fa; padding: 10px; border-radius: 4px; overflow-x: auto; }
.supplement-body code { background: #eff1f3; padding: 1px 5px; border-radius: 3px; font-size: 0.9em; }
.supplement-body pre code { background: none; padding: 0; }
</style>
'''

html = f'''<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">{css}</head><body>
<h2>CICD 报告补证折叠预览</h2>
<p>补证段默认<strong>折叠</strong>（下方 ▶ 补证内容），点击 summary 展开。对比：修复前补证全展开导致卡片极长。</p>
{''.join(cards)}
</body></html>'''

out = f'{DATA}/report_supplement_folded_preview.html'
open(out, 'w', encoding='utf-8').write(html)
print(f'wrote {out}')
print(f'size: {len(html):,} bytes')
for wf in TARGETS:
    s = supp_by_wf.get(wf, '')
    print(f'  {wf}: 补证 {len(s)} 字符')
