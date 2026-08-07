# -*- coding: utf-8 -*-
"""一次性预览脚本：用 v52 真实数据渲染「Phase B 补证回挂后」的 CICD HTML 报告。

走 reporter 实际抽取方法（与原 report.html 同源）+ 注入补证的 organized_stage_details，
等价于 spec fix-cicd-tooluse-supplement-missing 修复后的渲染产物。零 LLM。
不覆盖原 report.html，输出到 report_preview_with_supplements.html。
"""
import sys, json, re, os
from collections import Counter

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

REPO_SRC = r'F:\code\evaluationagent\src'
sys.path.insert(0, REPO_SRC)

from evaluator.agents.reporter_agent import ReporterAgent
from evaluator.agents.cicd.llm_invocation_agent import _clean_incremental_markdown

DATA = r'F:\eval-agent\data\projects\pytorch\v52_20260803_215105'
ARCH_P = os.path.join(DATA, 'cicd', 'architecture.json')
MD_P = os.path.join(DATA, 'cicd', 'CI_ARCHITECTURE.md')
LLM_P = os.path.join(DATA, 'cicd', 'llm_response.md')
CID_P = os.path.join(DATA, 'cicd', 'ci_data.json')

reporter = ReporterAgent()

# ---- 1. 读数据 ----
md = open(MD_P, encoding='utf-8').read()
llm = open(LLM_P, encoding='utf-8').read()
arch_data = reporter._load_architecture_json(ARCH_P) or {}

# ---- 2. CI_ARCHITECTURE.md 切 142 个 workflow detail (### N.M filename.yml) ----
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
print(f'[detail] {len(detail_by_wf)} workflows from CI_ARCHITECTURE.md')

# ---- 3. 解析补证块 (#### wf.yml divider) + 用项目实际函数清洗 ----
idx = llm.find('## 增量补证（Tool Use）')
chapter = llm[idx:] if idx >= 0 else ''
seg = re.compile(r'(?m)^####\s+(?P<wf>[A-Za-z0-9_./-]+\.yml)[ \t]*$')
divs = list(seg.finditer(chapter))
supp_by_wf = {}
for i, m in enumerate(divs):
    wf = m.group('wf')
    end = divs[i + 1].start() if i + 1 < len(divs) else len(chapter)
    incremental = chapter[m.end():end].strip()
    if not incremental:
        continue
    cleaned = _clean_incremental_markdown(incremental)
    if cleaned:
        supp_by_wf[wf] = cleaned
print(f'[supplement] dividers={len(divs)}, cleaned={len(supp_by_wf)} blocks')

# ---- 4. 注入补证 (spec §3.1 回挂逻辑) ----
hit = miss = chars = 0
unmatched = []
for wf, supp in supp_by_wf.items():
    if wf in detail_by_wf:
        detail_by_wf[wf] = detail_by_wf[wf].rstrip() + '\n\n**补证内容（Tool Use）**\n\n' + supp
        hit += 1
        chars += len(supp)
    else:
        miss += 1
        unmatched.append(wf)
print(f'[inject] hit={hit}, miss={miss}, +{chars:,} chars')
if unmatched:
    print(f'[inject] unmatched samples: {unmatched[:5]}')

# ---- 5. 重建 organized_stage_details (stage_id == layer.id) ----
stages = []
for layer in arch_data.get('layers', []):
    sid = layer.get('id') or f'stage_{len(stages) + 1}'
    sname = layer.get('name', '')
    wfs = []
    for node in layer.get('nodes', []):
        wf = node.get('label', '')
        if not wf.endswith('.yml') or wf not in detail_by_wf:
            continue
        wfs.append({
            'workflow_id': wf,
            'authoritative_stage_id': sid,
            'authoritative_stage_name': sname,
            'observed_stage': '',
            'detail_markdown': detail_by_wf[wf],
            'numbering': '',
        })
    stages.append({'stage_id': sid, 'stage_name': sname, 'description': '', 'workflows': wfs})
organized = {'schema_version': 'v1', 'authoritative_source': 'cicd_stage_mapping_data', 'stages': stages}
wf_total = sum(len(s['workflows']) for s in stages)
print(f'[organized] {len(stages)} stages, {wf_total} workflows')

# ---- 6. 用 reporter 实际抽取方法 (与原 report.html 同源) ----
workflow_details = reporter._extract_workflow_details(md)
overview = reporter._extract_overview(md)
appendix = reporter._extract_appendix(md)
findings = reporter._extract_findings(md)
scripts_section = reporter._extract_scripts_section_from_md(md)
if not scripts_section:
    scripts_section = reporter._generate_scripts_section(CID_P)
statistics = reporter._generate_statistics(arch_data, workflow_details, CID_P)
print(f'[extract] overview={len(overview)}, findings={len(findings)}, '
      f'scripts={len(scripts_section)}, appendix={len(appendix)}, wf_details={len(workflow_details)}')

# ---- 7. 渲染 (调项目实际渲染器) ----
html = reporter._generate_html(
    overview=overview,
    architecture_data=arch_data,
    workflow_details=workflow_details,
    scripts_section=scripts_section,
    findings=findings,
    appendix=appendix,
    project_name='pytorch (v52 预览 · 补证已注入)',
    statistics=statistics,
    ci_data_path=CID_P,
    organized_stage_details=organized,
)
out = os.path.join(DATA, 'report_preview_with_supplements.html')
open(out, 'w', encoding='utf-8').write(html)
orig = os.path.join(DATA, 'report.html')
print(f'[done] wrote {out}')
print(f'[size] preview  = {len(html):,} bytes')
if os.path.exists(orig):
    print(f'[size] original  = {os.path.getsize(orig):,} bytes')
    print(f'[size] delta     = +{len(html) - os.path.getsize(orig):,} bytes')
