"""报告生成 Agent - 将 Markdown 报告转为交互式 HTML"""
import re
import json
from pathlib import Path
from typing import Optional, Dict, List, Any

_AI_SPEC_SECTION_TITLE = "规范文档概要分析"

from storage import StorageManager
from .base_agent import BaseAgent, AgentMeta


class ReporterAgent(BaseAgent):
    """报告生成 Agent"""

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="ReporterAgent",
            description="将 CICD + AI 分析报告转换为交互式 HTML 报告",
            category="output",
            inputs=["project_name", "review_result"],  # ai_*/cicd_* 均为可选，run() 内部已做条件判断
            outputs=["html_report", "report_path"],
            dependencies=["ReviewerAgent"],
        )

    LAYER_COLORS = [
        ("#3498db", "rgba(52, 152, 219, 0.15)"),
        ("#2ecc71", "rgba(46, 204, 113, 0.15)"),
        ("#e67e22", "rgba(230, 126, 34, 0.15)"),
        ("#9b59b6", "rgba(155, 89, 182, 0.15)"),
        ("#1abc9c", "rgba(26, 188, 156, 0.15)"),
        ("#e74c3c", "rgba(231, 76, 60, 0.15)"),
    ]

    def __init__(self, storage_manager: Optional[StorageManager] = None):
        super().__init__()
        self.storage = storage_manager or StorageManager()
    
    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        cicd_analysis = state.get("cicd_analysis") or {}
        project_name = state.get("project_name") or "unknown"
        project_path = state.get("project_path") or ""
        storage_dir = state.get("storage_dir")
        storage_version_id = state.get("storage_version_id")
        errors = state.get("errors", [])
        
        review_result = state.get("review_result")
        review_issues = state.get("review_issues", [])
        review_retry_count = state.get("review_retry_count", 0)
        
        if storage_dir and Path(storage_dir).exists():
            data_dir = Path(storage_dir)
            print(f"  使用持久化存储: {data_dir}")
        else:
            data_dir = Path(project_path)
        
        md_path = cicd_analysis.get("report_path")
        if not md_path:
            cicd_path = data_dir / "cicd" / "CI_ARCHITECTURE.md"
            md_path = str(cicd_path) if cicd_path.exists() else str(data_dir / "CI_ARCHITECTURE.md")

        architecture_json_path = cicd_analysis.get("architecture_json_path")
        if not architecture_json_path:
            cicd_path = data_dir / "cicd" / "architecture.json"
            architecture_json_path = str(cicd_path) if cicd_path.exists() else str(data_dir / "architecture.json")

        ci_data_path = cicd_analysis.get("ci_data_path")
        if not ci_data_path:
            cicd_path = data_dir / "cicd" / "ci_data.json"
            ci_data_path = str(cicd_path) if cicd_path.exists() else str(data_dir / "ci_data.json")

        run_cicd = state.get("run_cicd", True)
        cicd_status = cicd_analysis.get("status")
        no_cicd_report = not run_cicd or cicd_status == "no_cicd"
        if no_cicd_report and not Path(md_path).exists():
            # 无 CICD 报告（run_cicd=False 或项目无工作流），跳过检查，直接用 AI 数据生成 HTML
            md_path = None
        elif not Path(md_path).exists():
            print(f"\n⚠️ 未找到 Markdown 报告: {md_path}")
            return {
                **state,
                "current_step": "reporter",
                "html_report": None,
                "report_path": None,
                "errors": errors + ["未找到 Markdown 报告"],
            }
        
        print(f"\n{'='*50}")
        print("  报告生成")
        print(f"{'='*50}")
        
        corrected_report = state.get("corrected_report")
        section_assignment_result = state.get("section_assignment_result") or {}
        if corrected_report:
            md_content = corrected_report
        elif md_path and Path(md_path).exists():
            md_content = Path(md_path).read_text(encoding="utf-8")
        else:
            md_content = ""  # --ai 模式下无 CICD 报告
        
        if corrected_report:
            print("  ✓ 使用修正后的报告")
        
        print("\n[1/3] 解析数据...")
        
        architecture_data = self._load_architecture_json(architecture_json_path)
        if architecture_data and architecture_data.get("layers"):
            print(f"  读取到 {len(architecture_data['layers'])} 个架构层")
        
        workflow_details = self._extract_workflow_details(md_content)
        if section_assignment_result.get("workflow_assignments"):
            workflow_details = self._workflow_details_from_assignment(section_assignment_result)
        unique_workflows = len([k for k in workflow_details.keys() if k.endswith('.yml')])
        print(f"  提取到 {unique_workflows} 个工作流详情")
        
        overview = self._extract_overview(md_content)
        appendix = self._extract_appendix(md_content)
        findings = self._extract_findings(md_content)
        # 优先从 CI_ARCHITECTURE.md 提取脚本目录索引（包含关键配置）
        scripts_section = self._extract_scripts_section_from_md(md_content)
        if not scripts_section:
            scripts_section = self._generate_scripts_section(ci_data_path)
        statistics = self._generate_statistics(architecture_data, workflow_details, ci_data_path)
        
        review_summary = self._generate_review_summary(
            review_result, review_issues, review_retry_count
        )
        
        if review_summary:
            appendix = review_summary + "\n\n" + appendix
        
        # AI 分析数据
        ai_organized = state.get("ai_organized_domain_details") or {}
        ai_summary = state.get("ai_analysis_summary") or {}
        ai_data = state.get("ai_data") or {}
        ai_structural = state.get("ai_structural_features") or {}
        ai_rounds_data = state.get("ai_rounds_data") or {}
        ai_assembled = state.get("ai_assembled_data") or {}
        has_ai = bool(state.get("ai_report_md"))

        print("\n[2/3] 生成交互式 HTML...")

        html_content = self._generate_html(
            overview=overview,
            architecture_data=architecture_data,
            workflow_details=workflow_details,
            scripts_section=scripts_section,
            findings=findings,
            appendix=appendix,
            project_name=project_name,
            statistics=statistics,
            ci_data_path=ci_data_path,
            organized_stage_details=state.get("organized_stage_details") or {},
            ai_organized=ai_organized,
            ai_summary=ai_summary,
            ai_data=ai_data,
            ai_structural=ai_structural,
            ai_rounds_data=ai_rounds_data,
            ai_assembled=ai_assembled,
            has_ai=has_ai,
        )
        
        print("\n[3/3] 保存报告...")
        
        html_path = data_dir / "report.html"
        html_path.write_text(html_content, encoding="utf-8")
        
        if storage_version_id:
            project_meta = self.storage.get_project_metadata(project_name)
            if project_meta:
                self.storage._create_latest_link(project_name, storage_version_id)
        
        print(f"\n{'='*50}")
        print("  报告生成完成!")
        print(f"{'='*50}")
        print(f"  存储位置: {html_path}")
        print(f"  版本: {storage_version_id or 'N/A'}")
        
        self._open_browser(html_path)
        
        return {
            **state,
            "current_step": "reporter",
            "html_report": str(html_path),
            "report_path": str(html_path),
        }

    def _workflow_details_from_assignment(self, section_assignment_result: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        details: Dict[str, Dict[str, Any]] = {}
        for assignment in section_assignment_result.get("workflow_assignments", []):
            name = assignment.get("workflow_id", "")
            if not name:
                continue
            numbering = assignment.get("numbering", "")
            detail_content = assignment.get("detail_markdown", "")
            desc = ""
            if detail_content:
                lines = [line.strip() for line in detail_content.splitlines() if line.strip()]
                for line in lines:
                    if line.startswith("**目的**") or line.startswith("- "):
                        desc = line.replace("**目的**", "").replace(":", "", 1).strip()
                        break
            anchor = self._to_anchor(name)
            payload = {
                "num": numbering,
                "name": name,
                "desc": desc,
                "content": detail_content,
                "stage_id": assignment.get("stage_id", ""),
                "stage_name": assignment.get("stage_name", ""),
            }
            details[anchor] = payload
            details[name] = payload
            details[name.replace('.yml', '')] = payload
            details[name.replace('.yaml', '')] = payload
        return details
    
    def _load_architecture_json(self, json_path: str) -> dict:
        """加载架构图 JSON"""
        try:
            if Path(json_path).exists():
                with open(json_path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            print(f"  ⚠️ 加载架构图 JSON 失败: {e}")
        return {"layers": [], "connections": []}
    
    def _extract_overview(self, content: str) -> str:
        """提取项目概述"""
        match = re.search(r'^##\s+项目概述\s*$(.*?)(?=^##\s+)', content, re.MULTILINE | re.DOTALL)
        if match:
            return f"## 项目概述{match.group(1)}"
        return ""
    
    def _extract_appendix(self, content: str) -> str:
        """提取附录。

        使用逐行扫描 + fence 状态机，避免正则把 fenced code block 内的
        '## xxx' 误判为章节边界，导致附录内容被提前截断。
        """
        lines = content.splitlines(keepends=True)
        in_appendix = False
        in_fence = False
        result = []

        for line in lines:
            stripped = line.strip()

            # 检测 fence 边界（``` 或 ~~~），仅在行首
            if stripped.startswith("```") or stripped.startswith("~~~"):
                in_fence = not in_fence

            if not in_appendix:
                # 仅在 fence 外识别附录起始行
                if not in_fence and re.match(r'^##\s+附录', line):
                    in_appendix = True
                    result.append(line)
            else:
                # 仅在 fence 外识别章节结束条件
                if not in_fence and (
                    re.match(r'^##\s+', line) or
                    re.match(r'^<!--\s*ARCHITECTURE_JSON', line)
                ):
                    break
                result.append(line)

        return "".join(result) if result else ""
    
    def _extract_findings(self, content: str) -> str:
        """提取关键发现和建议"""
        match = re.search(r'^##\s+[^\n]*发现[^\n]*建议[^\n]*$(.*?)(?=^##\s+|^<!--\s*ARCHITECTURE_JSON|\Z)', content, re.MULTILINE | re.DOTALL)
        if match:
            return f"## 关键发现和建议{match.group(1)}"
        return ""
    
    def _extract_scripts_section_from_md(self, content: str) -> str:
        """从 Markdown 内容中提取脚本目录索引章节（含关键配置详细分析）"""
        scripts_match = re.search(
            r'^##\s+脚本目录索引\s*$(.*?)(?=^##\s+|\Z)',
            content, re.MULTILINE | re.DOTALL
        )
        if not scripts_match:
            return ""
        scripts_body = scripts_match.group(1)
        config_match = re.search(
            r'^##\s+关键配置详细分析\s*$(.*?)(?=^##\s+|\Z)',
            content, re.MULTILINE | re.DOTALL
        )
        if config_match:
            return (
                f"## 脚本目录索引{scripts_body}"
                f"## 关键配置详细分析{config_match.group(1)}"
            )
        return f"## 脚本目录索引{scripts_body}"
    
    def _extract_workflow_details(self, content: str) -> dict:
        """提取工作流详情"""
        details = {}
        pattern = r'####\s+(\d+\.\d+)\s+([\w-]+\.yml)'
        for match in re.finditer(pattern, content):
            num = match.group(1)
            name = match.group(2).strip()
            
            start = match.end()
            next_match = re.search(r'\n####\s+\d+\.\d+', content[start:])
            if next_match:
                end = start + next_match.start()
            else:
                next_match = re.search(r'\n###\s+', content[start:])
                if next_match:
                    end = start + next_match.start()
                else:
                    next_match = re.search(r'\n##\s+', content[start:])
                    if next_match:
                        end = start + next_match.start()
                    else:
                        end = len(content)
            
            detail_content = content[start:end].strip()
            lines = detail_content.split('\n')
            desc = lines[0].strip() if lines else ""
            if desc.startswith('-'):
                desc = desc[1:].strip()
            
            anchor = self._to_anchor(name)
            details[anchor] = {
                "num": num,
                "name": name,
                "desc": desc,
                "content": detail_content,
            }
            details[name] = details[anchor]
            details[name.replace('.yml', '')] = details[anchor]
        
        return details
    
    def _generate_scripts_section(self, ci_data_path: str) -> str:
        """从 ci_data.json 生成脚本目录索引"""
        from collections import defaultdict
        
        try:
            with open(ci_data_path, 'r', encoding="utf-8") as f:
                data = json.load(f)
        except:
            return ""
        
        scripts = data.get('scripts', [])
        if not scripts:
            return ""
        
        scripts_by_dir = defaultdict(list)
        for script in scripts:
            path = script.get('path', '')
            if path:
                dir_name = str(Path(path).parent)
                scripts_by_dir[dir_name].append({
                    'name': script.get('name', ''),
                    'called_by': script.get('called_by', [])
                })
        
        lines = ["## 脚本目录索引\n"]
        lines.append("### CI 相关脚本\n")
        ci_scripts_found = False
        for dir_name in scripts_by_dir.keys():
            if '.github/scripts' in dir_name.replace('\\', '/'):
                ci_scripts_found = True
                dir_scripts = scripts_by_dir[dir_name]
                lines.append(f"**{dir_name}/** ({len(dir_scripts)} 个脚本)\n")
                for s in dir_scripts:
                    called = s.get('called_by', [])
                    called_str = ', '.join(called[:3]) if called else '无'
                    if len(called) > 3:
                        called_str += f' ...(+{len(called)-3})'
                    lines.append(f"- `{s['name']}` - 被调用: {called_str}")
                lines.append("")
        
        if not ci_scripts_found:
            lines.append("未检测到 `.github/scripts/` 目录下的 CI 脚本。\n")
        
        other_dirs = [d for d in scripts_by_dir.keys() if '.github/scripts' not in d.replace('\\', '/')]
        if other_dirs:
            lines.append("### 其他脚本目录\n")
            for dir_name in other_dirs[:5]:
                dir_scripts = scripts_by_dir[dir_name]
                lines.append(f"- **{dir_name}/** ({len(dir_scripts)} 个脚本)")
            if len(other_dirs) > 5:
                lines.append(f"- ... 共 {len(other_dirs)} 个目录")
        
        lines.append(f"\n**总计**: {len(scripts)} 个脚本文件")
        return '\n'.join(lines)
    
    def _generate_statistics(self, architecture_data: dict, workflow_details: dict, ci_data_path: str) -> dict:
        """生成统计数据"""
        stats = {
            "workflow_count": 0,
            "job_count": 0,
            "trigger_distribution": {},
            "layer_distribution": {},
            "action_usage": {},
            "script_count": 0,
        }
        
        layers = architecture_data.get("layers", [])
        
        # 从 ci_data.json 统计所有数据
        ci_data = None
        try:
            with open(ci_data_path, 'r', encoding="utf-8") as f:
                ci_data = json.load(f)
            workflows = ci_data.get('workflows', {})
            
            # 统计工作流总数（从 ci_data.json）
            stats["workflow_count"] = len(workflows)
            
            # 统计 Job 总数
            for wf_name, wf in workflows.items():
                stats["job_count"] += len(wf.get('jobs', {}))
            
            # 统计脚本数量
            stats["script_count"] = len(ci_data.get('scripts', []))
            
            # 从 ci_data.json 提取触发类型分布
            for wf in workflows.values():
                for trigger in wf.get('triggers', []):
                    stats["trigger_distribution"][trigger] = stats["trigger_distribution"].get(trigger, 0) + 1
            
            # 统计 Action 使用
            actions = ci_data.get('actions', [])
            for action in actions:
                action_name = action.get('name', action.get('uses', 'unknown'))
                stats["action_usage"][action_name] = stats["action_usage"].get(action_name, 0) + 1
        except:
            pass
        
        # 从 architecture_data 统计层级分布
        for layer in layers:
            layer_name = layer.get("name", "未知")
            nodes = layer.get("nodes", [])
            
            # "辅助工作流" 层：统计所有节点
            if layer_name == "辅助工作流":
                workflow_nodes = nodes
            else:
                # 其他层：只统计 .yml 结尾的工作流节点
                workflow_nodes = [n for n in nodes if n.get("label", "").endswith(".yml")]
            
            # 只统计有工作流的层
            if workflow_nodes:
                stats["layer_distribution"][layer_name] = len(workflow_nodes)
        
        # 一致性校验
        layer_total = sum(stats["layer_distribution"].values())
        if layer_total != stats["workflow_count"]:
            print(f"  [WARN] 层级分布合计 ({layer_total}) ≠ 工作流总数 ({stats['workflow_count']})")
        
        return stats
    
    def _extract_workflow_jobs(self, ci_data_path: str) -> dict:
        """从 ci_data.json 提取工作流的 Job 列表"""
        workflow_jobs = {}
        try:
            with open(ci_data_path, 'r', encoding="utf-8") as f:
                data = json.load(f)
            workflows = data.get('workflows', {})
            for wf_name, wf in workflows.items():
                jobs = list(wf.get('jobs', {}).keys())
                if jobs:
                    workflow_jobs[wf_name] = jobs
        except:
            pass
        return workflow_jobs
    
    def _to_anchor(self, text: str) -> str:
        anchor = re.sub(r'[^\w\u4e00-\u9fff-]', '-', text)
        anchor = re.sub(r'-+', '-', anchor)
        return anchor.strip('-').lower()
    
    def _generate_html(
        self,
        overview: str,
        architecture_data: dict,
        workflow_details: dict,
        scripts_section: str,
        findings: str,
        appendix: str,
        project_name: str,
        statistics: dict,
        ci_data_path: str,
        organized_stage_details: dict | None = None,
        ai_organized: dict | None = None,
        ai_summary: dict | None = None,
        ai_data: dict | None = None,
        ai_structural: dict | None = None,
        ai_rounds_data: dict | None = None,
        ai_assembled: dict | None = None,
        has_ai: bool = False,
    ) -> str:
        """生成交互式 HTML"""

        nav_items = [
            '<li><a href="#overview" class="nav-link" data-section="overview">项目概述</a></li>',
            '<li><a href="#architecture" class="nav-link" data-section="architecture">CI/CD 整体架构图</a></li>',
        ]
        
        layers = architecture_data.get("layers", [])
        for i, layer in enumerate(layers):
            layer_name = layer.get("name", f"阶段{i+1}")
            anchor = f"stage-{i+1}"
            nav_items.append(f'<li><a href="#{anchor}" class="nav-link" data-section="{anchor}">{layer_name}</a></li>')

        if has_ai:
            pass  # AI 分析有独立页签，不加入 CICD 侧边栏导航

        nav_items.extend([
            '<li><a href="#scripts" class="nav-link" data-section="scripts">脚本目录索引</a></li>',
            '<li><a href="#findings" class="nav-link" data-section="findings">关键发现和建议</a></li>',
            '<li><a href="#appendix" class="nav-link" data-section="appendix">附录</a></li>',
        ])
        
        architecture_svg = self._generate_architecture_svg(architecture_data)
        statistics_html = self._generate_statistics_html(statistics)
        stage_contents = self._generate_stage_contents(
            architecture_data, workflow_details, ci_data_path, organized_stage_details or {}
        )
        workflow_jobs = self._extract_workflow_jobs(ci_data_path)
        
        css = self._generate_css()
        js = self._generate_js(architecture_data, workflow_details, statistics, workflow_jobs, ai_summary=ai_summary, ai_organized=ai_organized, ai_structural=ai_structural)

        # 页签头部（仅 has_ai 时显示）
        tab_header = ''
        tab_cicd_open = ''
        tab_cicd_close = ''
        tab_ai_html = ''
        if has_ai:
            tab_header = f'''
    <div class="tab-header">
        <button class="tab-btn active" data-tab="cicd" onclick="switchTab('cicd')">CI/CD 分析</button>
        <button class="tab-btn" data-tab="ai" onclick="switchTab('ai')">AI 工程化分析</button>
    </div>'''
            tab_cicd_open = '<div id="tab-cicd" class="tab-pane active">'
            tab_cicd_close = '</div><!-- /tab-cicd -->'
            tab_ai_html = self._generate_ai_tab_html(
                project_name, ai_organized or {}, ai_summary or {}, ai_data or {}, ai_structural or {},
                rounds_data=ai_rounds_data,
                assembled_data=ai_assembled,
            )

        html = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{project_name} - CI/CD 架构分析报告</title>
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/styles/github-dark.min.css">
    <script src="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/highlight.min.js"></script>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/languages/yaml.min.js"></script>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/languages/python.min.js"></script>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/languages/bash.min.js"></script>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/html2canvas/1.4.1/html2canvas.min.js"></script>
    <style>
{css}
    </style>
</head>
<body>
    <!-- 搜索面板 -->
    <div id="search-panel" class="search-panel">
        <div class="search-header">
            <input type="text" id="search-input" placeholder="搜索工作流、脚本..." autocomplete="off">
            <button id="search-close" class="search-close">&times;</button>
        </div>
        <div id="search-results" class="search-results"></div>
    </div>

    <!-- 面包屑 -->
    <div id="breadcrumb" class="breadcrumb">
        <span class="breadcrumb-item" data-section="top">首页</span>
    </div>

    <!-- 节点详情面板 -->
    <div id="node-popover" class="node-popover">
        <div class="popover-header">
            <span class="popover-title">选择节点查看详情</span>
        </div>
        <div class="popover-placeholder">
            点击架构图中的节点<br>查看工作流详情
        </div>
        <div class="popover-desc" style="display: none;"></div>
        <div class="popover-jobs" style="display: none;">
            <div class="popover-jobs-title">Jobs:</div>
            <div class="popover-jobs-list"></div>
        </div>
        <div class="popover-action" style="display: none;">
            <span class="popover-link" onclick="jumpToDetail()">点击查看详情 →</span>
        </div>
    </div>
    {tab_header}
    {tab_cicd_open}
    <div class="container">
        <nav class="sidebar">
            <h1>📋 {project_name}</h1>
            <p style="font-size: 12px; color: #a0a0a0; margin-bottom: 15px;">CI/CD 架构分析报告</p>
            <div class="search-trigger" id="search-trigger">
                <span>🔍</span> 搜索
            </div>
            <ul class="nav-list">
                {''.join(nav_items)}
            </ul>
        </nav>
        <main class="main">
            <!-- 项目概述 -->
            <section id="overview" class="section" data-title="项目概述">
                <div class="section-header">
                    <h2>项目概述</h2>
                    <button class="toggle-btn" data-target="overview-content">折叠</button>
                </div>
                <div id="overview-content" class="section-content">
                    {self._md_to_html(overview.replace('## 项目概述', '').strip()) if overview else '<p>暂无概述</p>'}
                </div>
            </section>
            
            <!-- 统计概览 -->
            <section id="statistics" class="section" data-title="统计概览">
                <div class="section-header">
                    <h2>📊 统计概览</h2>
                    <button class="toggle-btn" data-target="statistics-content">折叠</button>
                </div>
                <div id="statistics-content" class="section-content">
                    {statistics_html}
                </div>
            </section>
            
            <!-- CI/CD 整体架构图 -->
            <section id="architecture" class="section" data-title="CI/CD 整体架构图">
                <div class="section-header">
                    <h2>CI/CD 整体架构图</h2>
                    <div class="arch-controls">
                        <button class="arch-btn" id="zoom-in" title="放大">🔍+</button>
                        <button class="arch-btn" id="zoom-out" title="缩小">🔍-</button>
                        <button class="arch-btn" id="zoom-reset" title="重置">⟲</button>
                        <button class="arch-btn" id="arch-fullscreen" title="全屏">⛶</button>
                        <button class="arch-btn" id="export-png" title="导出PNG">📷</button>
                    </div>
                </div>
                <div id="arch-container" class="arch-container">
                    <div id="arch-content" class="arch-content">
                        {architecture_svg}
                    </div>
                </div>
                <p class="arch-hint">💡 点击节点查看详情 | 滚轮缩放 | 拖拽移动</p>
            </section>
            
            <!-- 各阶段详情 -->
            {stage_contents}

            <!-- 脚本目录索引 -->
            <section id="scripts" class="section" data-title="脚本目录索引">
                <div class="section-header">
                    <h2>脚本目录索引</h2>
                    <button class="toggle-btn" data-target="scripts-content">折叠</button>
                </div>
                <div id="scripts-content" class="section-content">
                    {self._generate_scripts_html(scripts_section)}
                </div>
            </section>
            
            <!-- 关键发现和建议 -->
            <section id="findings" class="section" data-title="关键发现和建议">
                <div class="section-header">
                    <h2>关键发现和建议</h2>
                    <button class="toggle-btn" data-target="findings-content">折叠</button>
                </div>
                <div id="findings-content" class="section-content">
                    {self._md_to_html(findings.replace('## 关键发现和建议', '').strip()) if findings else '<p>暂无发现和建议</p>'}
                </div>
            </section>
            
            <!-- 附录 -->
            <section id="appendix" class="section" data-title="附录">
                <div class="section-header">
                    <h2>附录</h2>
                    <button class="toggle-btn" data-target="appendix-content">折叠</button>
                </div>
                <div id="appendix-content" class="section-content">
                    {self._md_to_html(appendix.replace('## 附录', '').strip()) if appendix else '<p>暂无附录</p>'}
                </div>
            </section>
        </main>
    </div>
    {tab_cicd_close}
    {tab_ai_html}

    <!-- 返回顶部 -->
    <button id="back-to-top" class="back-to-top">↑</button>
    
    <script>
{js}
    </script>
</body>
</html>'''
        return html
    
    # ========== AI 分析 HTML 生成 ==========

    def _generate_ai_tab_html(
        self,
        project_name: str,
        ai_organized: dict,
        ai_summary: dict,
        ai_data: dict,
        ai_structural: dict,
        rounds_data: dict = None,
        assembled_data: dict = None,
    ) -> str:
        """生成独立的 AI 工程化分析页签 HTML（有自己的 sidebar + main）"""
        rounds_data = rounds_data or {}
        assembled_data = assembled_data or {}

        # 构建 AI 侧边栏导航（按阶段分组）
        ai_nav_items = ['<li><a href="#ai-overview" class="ai-nav-link" data-section="ai-overview">概览</a></li>']
        phases = ai_organized.get("phases", [])
        if phases:
            # New structure: phases → domains
            for phase in phases:
                phase_name = phase["name"]
                phase_anchor = self._to_anchor(phase_name)
                if phase.get("has_domains"):
                    # Phase with sub-domains: phase link + domain sub-links
                    domain_items = []
                    for domain in phase.get("domains", []):
                        domain_name = domain.get("name", "")
                        if domain_name:
                            d_anchor = self._to_anchor(domain_name)
                            domain_items.append(
                                f'<li><a href="#ai-phase-{phase_anchor}" class="ai-nav-link" data-section="ai-phase-{phase_anchor}">{self._escape_html(domain_name)}</a></li>'
                            )
                    ai_nav_items.append(
                        f'<li class="nav-phase-group">'
                        f'<a href="#ai-phase-{phase_anchor}" class="ai-nav-link nav-phase-title" data-section="ai-phase-{phase_anchor}">{self._escape_html(phase_name)}</a>'
                        f'<ul class="nav-phase-domains">{"".join(domain_items)}</ul>'
                        f'</li>'
                    )
                else:
                    # Phase without sub-domains: direct link
                    ai_nav_items.append(
                        f'<li class="nav-phase-group">'
                        f'<a href="#ai-phase-{phase_anchor}" class="ai-nav-link" data-section="ai-phase-{phase_anchor}">{self._escape_html(phase_name)}</a>'
                        f'</li>'
                    )
        else:
            # Legacy fallback: flat domain list
            for domain in ai_organized.get("domains", []):
                domain_name = domain.get("name", "")
                if domain_name:
                    if '规范文档' in domain_name:
                        continue
                    anchor = self._to_anchor(domain_name)
                    ai_nav_items.append(
                        f'<li><a href="#ai-domain-{anchor}" class="ai-nav-link" data-section="ai-domain-{anchor}">{self._escape_html(domain_name)}</a></li>'
                    )
        ai_nav_items.append(f'<li><a href="#ai-spec" class="ai-nav-link" data-section="ai-spec">{self._escape_html(_AI_SPEC_SECTION_TITLE)}</a></li>')
        ai_nav_items.append('<li><a href="#ai-scores" class="ai-nav-link" data-section="ai-scores">评分与建议</a></li>')

        # 提取 Round 0 文本作为概览内容，过滤掉已被 4 色卡取代的小节
        round0_html = ""
        for r in rounds_data.get("rounds", []):
            if r.get("round_id") == "round_0":
                text = r.get("response", "")
                if text:
                    text = self._filter_round0_sections(text)
                    round0_html = self._md_to_html(text)
                break

        stats_html = self._generate_ai_stats_html(ai_organized, ai_summary, ai_data, ai_structural)
        call_graph_html = self._generate_ai_call_graph_html(ai_organized, ai_data)
        domain_html = self._generate_ai_domain_contents(ai_organized, ai_data)
        spec_html = self._generate_ai_spec_section(assembled_data, ai_data)
        summary_html = self._generate_ai_summary_html(ai_summary, ai_structural)

        return f'''
<div id="tab-ai" class="tab-pane">
    <div class="container">
        <nav class="sidebar">
            <h1>📋 {self._escape_html(project_name)}</h1>
            <p style="font-size: 12px; color: #a0a0a0; margin-bottom: 15px;">AI 工程化分析报告</p>
            <div style="margin-bottom: 12px; position: relative;">
                <input type="text" id="ai-search-input" placeholder="搜索 items..." autocomplete="off"
                    style="width: 100%; padding: 6px 10px; border-radius: 6px; border: 1px solid #2c3e6e;
                           background: #1a2744; color: #e0e0e0; font-size: 13px; box-sizing: border-box;">
                <div id="ai-search-results" style="position: absolute; top: 100%; left: 0; right: 0; z-index: 100;
                    background: #1e2d50; border: 1px solid #2c3e6e; border-radius: 0 0 6px 6px;
                    max-height: 200px; overflow-y: auto;"></div>
            </div>
            <ul class="nav-list">
                {''.join(ai_nav_items)}
            </ul>
        </nav>
        <main class="main">
            <section id="ai-overview" class="section" data-title="AI 工程化概览">
                <div class="section-header">
                    <h2>AI 工程化概览</h2>
                    <button class="toggle-btn" data-target="ai-overview-content">折叠</button>
                </div>
                <div id="ai-overview-content" class="section-content">
                    {round0_html}
                    {stats_html}
                </div>
            </section>
            {call_graph_html}
            {domain_html}
            {spec_html}
            <section id="ai-scores" class="section" data-title="评分与建议">
                <div class="section-header">
                    <h2>评分与建议</h2>
                    <button class="toggle-btn" data-target="ai-scores-content">折叠</button>
                </div>
                <div id="ai-scores-content" class="section-content">
                    {summary_html}
                </div>
            </section>
        </main>
    </div>
    <script src="https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js"></script>
    <script>mermaid.initialize({{startOnLoad:false,theme:'default'}});</script>
</div><!-- /tab-ai -->'''

    # 已被 4 色卡取代、需从 Round 0 文本中过滤掉的标题关键词
    _ROUND0_SKIP_TITLES = {
        "Agent/Skill/Config 数量与分布",
        "总体统计",
        "详细分布",
        "调用关系密度",
        "关键指标",
        "调用关系类型分布",
        "循环依赖",
        "孤立",
        "分布特征",
    }

    def _filter_round0_sections(self, text: str) -> str:
        """从 Round 0 markdown 中删除标题文字匹配的小节，并去掉所有标题前的编号

        过滤逻辑：遇到匹配关键词的标题开始跳过，直到遇到带编号的新标题（如 ### 1.3）
        或遇到非跳过的标题为止。
        """
        import re
        lines = text.split("\n")
        result = []
        skipping = False
        for line in lines:
            if re.match(r"^#{2,4}\s+", line):
                title_text = re.sub(r"^#{2,4}\s+[\d\.]*\s*", "", line).strip()
                if any(kw in title_text for kw in self._ROUND0_SKIP_TITLES):
                    skipping = True
                else:
                    # Check if this is a numbered section (e.g., "### 1.3 ...") — ends skip
                    if re.match(r"^#{2,4}\s+\d+\.\d*\s+", line):
                        skipping = False
                    # Also end skip for any h2 or higher-level heading
                    if re.match(r"^##\s+", line):
                        skipping = False
            if not skipping:
                # 去掉标题前的编号（如 "### 1.3 规范文档" → "### 规范文档"）
                line = re.sub(r"^(#{2,4})\s+[\d\.]+\s+", r"\1 ", line)
                result.append(line)
        return "\n".join(result)

    def _generate_ai_rel_supplement(self, ai_structural: dict, ai_data: dict) -> str:
        """生成调用关系类型分布 + 循环依赖（追加到概览）"""
        if not ai_structural:
            return ""

        relationships = ai_data.get("relationships", {})
        rel_type_counts = {
            "skill → agent": sum(len(v) for v in relationships.get("skill_calls_agent", {}).values()),
            "agent → skill": sum(len(v) for v in relationships.get("agent_calls_skill", {}).values()),
            "skill → skill": sum(len(v) for v in relationships.get("skill_calls_skill", {}).values()),
            "agent → agent": sum(len(v) for v in relationships.get("agent_calls_agent", {}).values()),
        }
        cycles = ai_structural.get("cycles", [])

        rel_rows = "".join(
            f"<tr><td>{t}</td><td>{c}</td></tr>" for t, c in rel_type_counts.items() if c > 0
        )
        rel_table = f'''
        <h3 style="margin-top:20px">调用关系类型分布</h3>
        <table style="width:auto;margin-bottom:16px">
            <tr><th>类型</th><th>数量</th></tr>
            {rel_rows}
        </table>'''

        cycles_html = '<h3 style="margin-top:20px">循环依赖</h3>'
        if cycles:
            cycle_items = "".join(f"<li>{' → '.join(self._escape_html(n) for n in c)}</li>" for c in cycles)
            cycles_html += f'<p>检测到 <strong>{len(cycles)}</strong> 个循环依赖：</p><ul>{cycle_items}</ul>'
        else:
            cycles_html += '<p style="color:#2ecc71">未检测到循环依赖。</p>'

        return rel_table + cycles_html

    def _generate_ai_spec_section(self, assembled_data: dict, ai_data: dict) -> str:
        """生成规范文档概要分析 section"""
        spec_items = [i for i in ai_data.get("items", []) if i.get("type") == "spec_doc"]
        if not spec_items:
            return ""
        detailed = assembled_data.get("detailed_analyses", {})
        parts = []
        for spec in spec_items:
            name = spec["name"]
            path = spec.get("path", "")
            # spec 按 path 取（不同目录的同名规范文档各自独立分析），name 兜底
            detail = detailed.get(path, "") or detailed.get(name, "")
            if not detail:
                continue
            depth = path.count("/")
            level_label = "项目级规范" if depth == 0 else f"子系统规范（{'/'.join(path.split('/')[:-1])}）"
            parts.append(f'<div class="workflow-card" style="margin-bottom:12px">'
                         f'<div class="workflow-card-header"><h4>{self._escape_html(name)}'
                         f' <span style="font-size:12px;color:#a0a0c0">({level_label})</span></h4>'
                         f'<span class="toggle-hint">点击展开详情</span></div>'
                         f'<div class="workflow-card-body collapsed">{self._md_to_html(detail)}</div></div>')
        if not parts:
            return ""
        title = self._escape_html(_AI_SPEC_SECTION_TITLE)
        return f'''
            <section id="ai-spec" class="section" data-title="{title}">
                <div class="section-header">
                    <h2>{title}</h2>
                    <button class="toggle-btn" data-target="ai-spec-content">折叠</button>
                </div>
                <div id="ai-spec-content" class="section-content">
                    {"".join(parts)}
                </div>
            </section>'''

    def _generate_ai_structural_section(self, ai_structural: dict, ai_data: dict) -> str:
        """生成结构特征分析 section"""
        if not ai_structural:
            return ""
        items = ai_data.get("items", [])
        type_counts: dict = {}
        for item in items:
            t = item.get("type", "unknown")
            type_counts[t] = type_counts.get(t, 0) + 1
        relationships = ai_data.get("relationships", {})
        rel_type_counts = {
            "skill → agent": sum(len(v) for v in relationships.get("skill_calls_agent", {}).values()),
            "agent → skill": sum(len(v) for v in relationships.get("agent_calls_skill", {}).values()),
            "skill → skill": sum(len(v) for v in relationships.get("skill_calls_skill", {}).values()),
            "agent → agent": sum(len(v) for v in relationships.get("agent_calls_agent", {}).values()),
        }
        total_items = ai_structural.get("total_items", len(items))
        total_rels = ai_structural.get("total_relationships", 0)
        isolated = ai_structural.get("isolated_items", [])
        cycles = ai_structural.get("cycles", [])

        # 统计表
        type_rows = "".join(f"<tr><td>{t}</td><td>{c}</td></tr>" for t, c in sorted(type_counts.items()))
        rel_rows = "".join(f"<tr><td>{t}</td><td>{c}</td></tr>" for t, c in rel_type_counts.items() if c > 0)
        stats_table = f'''
        <table style="width:auto;margin-bottom:16px">
            <tr><th>指标</th><th>数量</th></tr>
            <tr><td>总 items</td><td>{total_items}</td></tr>
            {type_rows}
            <tr><td>总调用关系</td><td>{total_rels}</td></tr>
            {rel_rows}
            <tr><td>孤立 items</td><td>{len(isolated)}</td></tr>
            <tr><td>循环依赖</td><td>{len(cycles)}</td></tr>
        </table>'''

        # 孤立 items
        item_type_map = {i["name"]: i.get("type", "") for i in items}
        isolated_rows = "".join(
            f"<tr><td>{self._escape_html(n)}</td><td>{self._escape_html(item_type_map.get(n,''))}</td></tr>"
            for n in isolated
        )
        isolated_html = ""
        if isolated:
            isolated_html = f'<h4 style="margin:16px 0 8px">孤立 Items</h4><p style="color:#a0a0c0;font-size:13px;margin-bottom:8px">以下 item 未参与任何调用关系，建议核实是否为预期设计。</p><table><tr><th>Item</th><th>类型</th></tr>{isolated_rows}</table>'

        # 循环依赖
        cycles_html = ""
        if cycles:
            cycle_items = "".join(f"<li>{' → '.join(self._escape_html(n) for n in c)}</li>" for c in cycles)
            cycles_html = f'<h4 style="margin:16px 0 8px">循环依赖</h4><ul>{cycle_items}</ul>'
        else:
            cycles_html = '<h4 style="margin:16px 0 8px">循环依赖</h4><p style="color:#2ecc71">未检测到循环依赖。</p>'

        return f'''
            <section id="ai-structural" class="section" data-title="结构特征分析">
                <div class="section-header">
                    <h2>结构特征分析</h2>
                    <button class="toggle-btn" data-target="ai-structural-content">折叠</button>
                </div>
                <div id="ai-structural-content" class="section-content">
                    {stats_table}
                    {isolated_html}
                    {cycles_html}
                </div>
            </section>'''

    def _generate_ai_section(
        self,
        ai_organized: dict,
        ai_summary: dict,
        ai_data: dict,
        ai_structural: dict,
    ) -> str:
        """生成 AI 分析完整 section HTML"""
        stats_html = self._generate_ai_stats_html(ai_organized, ai_summary, ai_data, ai_structural)
        domain_html = self._generate_ai_domain_contents(ai_organized, ai_data)
        summary_html = self._generate_ai_summary_html(ai_summary, ai_structural)

        return f'''
            <!-- AI 分析 -->
            <section id="ai-analysis" class="section" data-title="AI 分析">
                <div class="section-header">
                    <h2>AI 工程化分析</h2>
                    <button class="toggle-btn" data-target="ai-analysis-content">折叠</button>
                </div>
                <div id="ai-analysis-content" class="section-content">
                    {stats_html}
                    {domain_html}
                    {summary_html}
                </div>
            </section>
        '''

    def _generate_ai_stats_html(
        self, ai_organized: dict, ai_summary: dict, ai_data: dict, ai_structural: dict
    ) -> str:
        """生成 AI 统计卡片（3色卡：工具总览/调用关系/阶段分布）+ 雷达图 + 阶段柱状图"""
        items = ai_data.get("items", [])
        relationships = ai_data.get("relationships", {})
        all_pairs = relationships.get("all_pairs", [])

        item_count = len(items)
        rel_count = len(all_pairs)
        isolated = ai_structural.get("isolated_items", [])

        scores = ai_summary.get("scores", {})
        score_values = [v.get("score", 0) if isinstance(v, dict) else v for v in scores.values()]
        avg_score = f"{sum(score_values) / len(score_values):.1f}" if score_values else "-"

        # ── 卡片1: AI工具总览（蓝色） ──
        # 弹窗: item 全景表（阶段/域/名称/类型） + spec 文档列表
        type_badge_class = {
            "claude_agent": "agent", "codex_agent": "agent",
            "opencode_agent": "agent", "gemini_agent": "agent",
            "generic_agent": "agent", "github_agent": "agent",
            "claude_skill": "skill", "codex_skill": "skill",
            "opencode_skill": "skill", "gemini_skill": "skill",
            "generic_skill": "skill", "github_skill": "skill",
            "claude_tool": "tool", "cursor_rule": "tool",
            "github_tool": "tool", "generic_tool": "tool",
            "spec_doc": "spec", "copilot_instructions": "spec",
        }
        item_type_map = {it["name"]: it.get("type", "") for it in items}

        # Build item panorama table from phases or domains
        phases = ai_organized.get("phases", [])
        panorama_rows = ""
        if phases:
            for phase in phases:
                phase_name = self._escape_html(phase["name"])
                if phase.get("has_domains"):
                    for domain in phase.get("domains", []):
                        domain_name = self._escape_html(domain.get("name", ""))
                        for item in domain.get("items", []):
                            iname = self._escape_html(item.get("name", ""))
                            itype = item_type_map.get(item.get("name", ""), "")
                            badge = type_badge_class.get(itype, "skill")
                            panorama_rows += f'<tr><td>{phase_name}</td><td>{domain_name}</td><td>{iname}</td><td><span class="ai-modal-badge {badge}">{self._escape_html(itype)}</span></td></tr>'
                else:
                    for item in phase.get("items", []):
                        iname = self._escape_html(item.get("name", ""))
                        itype = item_type_map.get(item.get("name", ""), "")
                        badge = type_badge_class.get(itype, "skill")
                        panorama_rows += f'<tr><td>{phase_name}</td><td>—</td><td>{iname}</td><td><span class="ai-modal-badge {badge}">{self._escape_html(itype)}</span></td></tr>'
        else:
            # Legacy fallback
            for domain in ai_organized.get("domains", []):
                dname = self._escape_html(domain.get("name", ""))
                for item in domain.get("items", []):
                    iname = self._escape_html(item.get("name", ""))
                    itype = item_type_map.get(item.get("name", ""), "")
                    badge = type_badge_class.get(itype, "skill")
                    panorama_rows += f'<tr><td>—</td><td>{dname}</td><td>{iname}</td><td><span class="ai-modal-badge {badge}">{self._escape_html(itype)}</span></td></tr>'

        # Spec doc list
        spec_items = [i for i in items if i.get("type") in ("spec_doc", "copilot_instructions")]
        spec_rows = "".join(
            f'<tr><td>{self._escape_html(s.get("name",""))}</td><td>{self._escape_html(s.get("path",""))}</td></tr>'
            for s in spec_items
        )
        spec_section = ""
        if spec_rows:
            spec_section = f'<h4 style="margin-top:12px">规范文档（{len(spec_items)} 个）</h4><table><tr><th>名称</th><th>路径</th></tr>{spec_rows}</table>'

        items_modal_html = f'<div style="max-height:400px;overflow-y:auto"><table><tr><th>阶段</th><th>域</th><th>Item</th><th>类型</th></tr>{panorama_rows}</table>{spec_section}</div>'

        # ── 卡片2: 调用关系（绿色） ──
        # 弹窗: 类型分布 + 孤立 item 列表
        rel_type_counts = {
            "skill → agent": sum(len(v) for v in relationships.get("skill_calls_agent", {}).values()),
            "agent → skill": sum(len(v) for v in relationships.get("agent_calls_skill", {}).values()),
            "skill → skill": sum(len(v) for v in relationships.get("skill_calls_skill", {}).values()),
            "agent → agent": sum(len(v) for v in relationships.get("agent_calls_agent", {}).values()),
        }
        rel_rows = "".join(
            f'<tr><td>{t}</td><td>{c}</td></tr>'
            for t, c in rel_type_counts.items() if c > 0
        )
        isolated_rows = "".join(
            f'<tr><td>{self._escape_html(n)}</td>'
            f'<td><span class="ai-modal-badge {type_badge_class.get(item_type_map.get(n,""), "skill")}">'
            f'{self._escape_html(item_type_map.get(n,""))}</span></td></tr>'
            for n in isolated
        )
        isolated_section = ""
        if isolated:
            isolated_section = f'<h4 style="margin-top:12px">孤立 Items（{len(isolated)} 个）</h4><table><tr><th>Item</th><th>类型</th></tr>{isolated_rows}</table>'
        cycles = ai_structural.get("cycles", [])
        cycles_section = ""
        if cycles:
            cycle_items = "".join(f"<li>{' → '.join(self._escape_html(n) for n in c)}</li>" for c in cycles)
            cycles_section = f'<h4 style="margin-top:12px">循环依赖（{len(cycles)} 个）</h4><ul>{cycle_items}</ul>'
        relations_modal_html = f'<table><tr><th>类型</th><th>数量</th></tr>{rel_rows}</table>{isolated_section}{cycles_section}'

        # ── 卡片3: 阶段分布（橙色） ──
        # 弹窗: 各阶段 item 数量 + 跨域 item 清单
        phase_coverage = 0
        total_phases = 9  # PHASE_DEFINITIONS length
        phase_table_rows = ""
        if phases:
            phase_coverage = len(phases)
            for phase in phases:
                pname = self._escape_html(phase["name"])
                pcount = phase.get("item_count", 0)
                phase_table_rows += f'<tr><td>{pname}</td><td>{pcount}</td></tr>'
        empty_phases = ai_organized.get("empty_phases", [])
        for ep in empty_phases:
            phase_table_rows += f'<tr><td style="color:#999">{self._escape_html(ep.get("name",""))}</td><td style="color:#999">0</td></tr>'

        cross_items = ai_organized.get("cross_domain_items", [])
        cross_rows = "".join(
            f'<tr><td>{self._escape_html(ci.get("name",""))}</td><td>{self._escape_html(ci.get("primary",""))}</td><td>{self._escape_html(ci.get("secondary",""))}</td></tr>'
            for ci in cross_items
        )
        cross_section = ""
        if cross_rows:
            cross_section = f'<h4 style="margin-top:12px">跨域 Item（{len(cross_items)} 个）</h4><table><tr><th>Item</th><th>主归属</th><th>跨域关联</th></tr>{cross_rows}</table>'

        phases_modal_html = f'<table><tr><th>阶段</th><th>Item 数量</th></tr>{phase_table_rows}</table>{cross_section}'

        return f'''
        <div class="stats-grid" style="margin-bottom:20px">
            <div class="stat-card" onclick="showAiModal('items')" style="cursor:pointer">
                <div class="stat-value">{item_count}</div>
                <div class="stat-label">AI 工具总览</div>
                <div class="stat-hint">点击查看全景 →</div>
            </div>
            <div class="stat-card green" onclick="showAiModal('relations')" style="cursor:pointer">
                <div class="stat-value">{rel_count}</div>
                <div class="stat-label">调用关系</div>
                <div class="stat-hint">点击查看详情 →</div>
            </div>
            <div class="stat-card orange" onclick="showAiModal('phases')" style="cursor:pointer">
                <div class="stat-value">{phase_coverage}/{total_phases}</div>
                <div class="stat-label">阶段覆盖</div>
                <div class="stat-hint">点击查看分布 →</div>
            </div>
        </div>

        <div class="ai-charts-row">
            <div class="ai-chart-box">
                <h4>综合评分雷达图</h4>
                <div class="ai-radar-wrapper">
                    <canvas id="chart-ai-scores"></canvas>
                    <div class="ai-overall-score">
                        <div class="ai-score-num">{avg_score}</div>
                        <div class="ai-score-label">综合评分</div>
                    </div>
                </div>
            </div>
            <div class="ai-chart-box">
                <h4>按阶段划分 Item 数量</h4>
                <div class="ai-domain-chart-wrapper">
                    <canvas id="chart-ai-domains"></canvas>
                </div>
            </div>
        </div>

        <!-- AI 弹窗 -->
        <div id="ai-modal" class="ai-modal-overlay" onclick="closeAiModal(event)">
            <div class="ai-modal-box" onclick="event.stopPropagation()">
                <div class="ai-modal-header">
                    <h3 id="ai-modal-title"></h3>
                    <button class="ai-modal-close" onclick="closeAiModal()">&times;</button>
                </div>
                <div class="ai-modal-body" id="ai-modal-body"></div>
            </div>
        </div>

        <script>
        (function() {{
            var aiModalData = {{
                items: {{
                    title: 'AI 工具全景',
                    html: {json.dumps(items_modal_html, ensure_ascii=False)}
                }},
                relations: {{
                    title: '调用关系详情',
                    html: {json.dumps(relations_modal_html, ensure_ascii=False)}
                }},
                phases: {{
                    title: '阶段分布',
                    html: {json.dumps(phases_modal_html, ensure_ascii=False)}
                }}
            }};
            window.showAiModal = function(type) {{
                var d = aiModalData[type];
                document.getElementById('ai-modal-title').textContent = d.title;
                document.getElementById('ai-modal-body').innerHTML = d.html;
                document.getElementById('ai-modal').classList.add('active');
            }};
            window.closeAiModal = function(e) {{
                if (!e || e.target.id === 'ai-modal')
                    document.getElementById('ai-modal').classList.remove('active');
            }};
        }})();
        </script>
        '''

    def _generate_ai_call_graph_html(self, ai_organized: dict, ai_data: dict) -> str:
        """生成调用关系图 HTML section（Mermaid 渲染）"""
        relationships = ai_data.get("relationships", {})
        all_pairs = relationships.get("all_pairs", [])
        phases = ai_organized.get("phases", [])
        if not all_pairs or not phases:
            return ""

        # Normalize name for cross-platform dedup (hyphen ↔ underscore)
        def _normalize(name: str) -> str:
            return name.lower().replace("-", "").replace("_", "").replace(".", "")

        # Build name → (phase, domain) mapping, deduplicate cross-platform variants
        item_phase_map = {}
        item_domain_map = {}
        seen_normalized = {}  # normalized → first seen name

        for phase in phases:
            phase_name = phase["name"]
            if phase.get("has_domains"):
                for domain in phase.get("domains", []):
                    domain_name = domain["name"]
                    for item in domain.get("items", []):
                        name = item["name"]
                        norm = _normalize(name)
                        if norm in seen_normalized:
                            continue  # Skip cross-platform duplicate
                        seen_normalized[norm] = name
                        item_phase_map[name] = phase_name
                        item_domain_map[name] = domain_name
            else:
                for item in phase.get("items", []):
                    name = item["name"]
                    norm = _normalize(name)
                    if norm in seen_normalized:
                        continue
                    seen_normalized[norm] = name
                    item_phase_map[name] = phase_name
                    item_domain_map[name] = ""

        # Build unique name → safe_id mapping
        name_to_id = {}
        for name in item_phase_map:
            safe_id = name.replace("-", "_").replace(" ", "_").replace(".", "_")
            name_to_id[name] = safe_id

        # Group items by phase, then by domain within phase
        phase_domain_items = {}
        for name, phase_name in item_phase_map.items():
            domain_name = item_domain_map.get(name, "")
            if phase_name not in phase_domain_items:
                phase_domain_items[phase_name] = {}
            if domain_name not in phase_domain_items[phase_name]:
                phase_domain_items[phase_name][domain_name] = []
            phase_domain_items[phase_name][domain_name].append(name)

        # Build safe subgraph ID from Chinese name
        def _safe_subgraph_id(label: str, suffix: str = "") -> str:
            sid = label.replace(" ", "_").replace("/", "_").replace(".", "_")
            # Use pinyin-friendly ASCII fallback for non-ASCII chars
            safe = "".join(c if c.isascii() and c.isalnum() else "_" for c in sid)
            safe = safe.strip("_") or "grp"  # "grp" avoids Mermaid reserved word "subgraph"
            return f"{safe}{suffix}"

        # Build Mermaid code with nested subgraphs
        # Mermaid 11: use label directly without explicit ID for nested subgraphs
        mermaid_lines = ["graph TD"]
        for phase_name, domain_map in phase_domain_items.items():
            mermaid_lines.append(f'    subgraph "{phase_name}"')
            for domain_name, item_names in domain_map.items():
                if domain_name:
                    mermaid_lines.append(f'        subgraph "{domain_name}"')
                    for item_name in item_names:
                        safe_id = name_to_id[item_name]
                        mermaid_lines.append(f'            {safe_id}["{item_name}"]')
                    mermaid_lines.append("        end")
                else:
                    for item_name in item_names:
                        safe_id = name_to_id[item_name]
                        mermaid_lines.append(f'        {safe_id}["{item_name}"]')
            mermaid_lines.append("    end")

        # Generate edges (deduplicated, map cross-platform variants to canonical name)
        norm_to_canonical = {}
        for name in item_phase_map:
            norm_to_canonical[_normalize(name)] = name

        seen_edges = set()
        for pair in all_pairs:
            src_name = pair.get("from", "")
            tgt_name = pair.get("to", "")
            if not src_name or not tgt_name:
                continue
            # Map to canonical name if cross-platform variant
            src_canonical = norm_to_canonical.get(_normalize(src_name), src_name)
            tgt_canonical = norm_to_canonical.get(_normalize(tgt_name), tgt_name)
            if src_canonical not in name_to_id or tgt_canonical not in name_to_id:
                continue
            src = name_to_id[src_canonical]
            tgt = name_to_id[tgt_canonical]
            if src == tgt:
                continue  # Skip self-loops from cross-platform variants
            edge_key = (src, tgt)
            if edge_key in seen_edges:
                continue
            seen_edges.add(edge_key)
            src_phase = item_phase_map.get(src_canonical)
            tgt_phase = item_phase_map.get(tgt_canonical)
            if src_phase and tgt_phase and src_phase != tgt_phase:
                mermaid_lines.append(f"    {src} -.->|跨阶段| {tgt}")
            else:
                mermaid_lines.append(f"    {src} --> {tgt}")

        mermaid_code = "\n".join(mermaid_lines)

        return f'''
        <section id="ai-call-graph" class="section" data-title="调用关系图">
            <div class="section-header">
                <h2>调用关系图</h2>
                <div class="mermaid-zoom-controls">
                    <button onclick="mermaidZoom(0.2)" title="放大">🔍+</button>
                    <button onclick="mermaidZoom(-0.2)" title="缩小">🔍−</button>
                    <button onclick="mermaidZoomReset()" title="重置">↺</button>
                </div>
            </div>
            <div class="section-content mermaid-scroll-container">
                <div class="mermaid-zoom-wrapper" id="mermaid-zoom-wrapper">
                    <div class="mermaid">
{mermaid_code}
                    </div>
                </div>
            </div>
        </section>'''

    def _generate_ai_domain_contents(self, ai_organized: dict, ai_data: dict = None) -> str:
        """生成域详情（按阶段分组，每个 item 是可折叠 workflow-card）"""
        phases = ai_organized.get("phases", [])
        if not phases:
            # Legacy fallback
            return self._generate_ai_domain_contents_legacy(ai_organized, ai_data)

        # 构建 name → type 查找表
        type_map = {}
        for it in (ai_data or {}).get("items", []):
            name = it.get("name", "")
            t = it.get("type", "")
            if name and t:
                type_map[name] = t

        sections = []
        for phase in phases:
            phase_name = phase["name"]
            phase_anchor = self._to_anchor(phase_name)

            if phase.get("has_domains"):
                # Phase with sub-domains
                all_cards = []
                for domain in phase.get("domains", []):
                    domain_name = domain.get("name", "")
                    domain_items = domain.get("items", [])
                    if domain_name:
                        all_cards.append(f'<h3 class="ai-domain-title" style="margin:20px 0 10px;color:#8b5cf6">{self._escape_html(domain_name)}</h3>')
                    for item in domain_items:
                        all_cards.append(self._build_item_card(item, type_map))

                sections.append(f'''
                <section id="ai-phase-{phase_anchor}" class="section" data-title="{self._escape_html(phase_name)}">
                    <div class="section-header">
                        <h2>{self._escape_html(phase_name)} <span style="font-size:14px;color:#a0a0c0">({phase.get('item_count', 0)} items)</span></h2>
                        <button class="toggle-btn" data-target="ai-phase-{phase_anchor}-content">折叠</button>
                    </div>
                    <div id="ai-phase-{phase_anchor}-content" class="section-content">
                        {"".join(all_cards)}
                    </div>
                </section>''')
            else:
                # Phase without sub-domains
                item_cards = [self._build_item_card(item, type_map) for item in phase.get("items", [])]

                sections.append(f'''
                <section id="ai-phase-{phase_anchor}" class="section" data-title="{self._escape_html(phase_name)}">
                    <div class="section-header">
                        <h2>{self._escape_html(phase_name)} <span style="font-size:14px;color:#a0a0c0">({phase.get('item_count', 0)} items)</span></h2>
                        <button class="toggle-btn" data-target="ai-phase-{phase_anchor}-content">折叠</button>
                    </div>
                    <div id="ai-phase-{phase_anchor}-content" class="section-content">
                        {"".join(item_cards)}
                    </div>
                </section>''')

        # 跨域关系
        cross_links = ai_organized.get("cross_domain_links", [])
        cross_html = ""
        if cross_links:
            cross_html = '<section id="ai-cross-domain" class="section"><div class="section-header"><h2>跨域关系</h2></div><div class="section-content">'
            for link in cross_links:
                if isinstance(link, dict):
                    src = link.get("source", "")
                    tgt = link.get("target", "")
                    reason = link.get("reason", "")
                    cross_html += f'<div class="ai-cross-domain-link">{self._escape_html(src)} &rarr; {self._escape_html(tgt)}: {self._escape_html(reason)}</div>'
            cross_html += '</div></section>'

        return "\n".join(sections) + cross_html

    def _build_item_card(self, item: dict, type_map: dict) -> str:
        """构建单个 item 的 workflow-card HTML"""
        import re as _re
        item_name = item.get("name", "")
        item_type = type_map.get(item_name, '')
        type_label = ""
        if 'agent' in item_type:
            type_label = ' <span class="ai-type-label agent">[Agent]</span>'
        elif 'skill' in item_type:
            type_label = ' <span class="ai-type-label skill">[Skill]</span>'
        elif any(kw in item_type for kw in ('tool', 'command', 'plugin')):
            type_label = ' <span class="ai-type-label tool">[Tool]</span>'

        responsibility = item.get("responsibility", "")
        boundary = item.get("boundary", "")
        detail_md = item.get("detail_markdown", "")
        call_relations = item.get("call_relations", "")
        issues = item.get("issues", [])
        evidence = item.get("evidence", [])

        # header 摘要
        resp_preview = self._escape_html(responsibility[:80] + ("..." if len(responsibility) > 80 else ""))
        issue_badge = ""
        if issues:
            critical = sum(1 for i in issues if isinstance(i, dict) and i.get("severity") == "critical")
            major = sum(1 for i in issues if isinstance(i, dict) and i.get("severity") == "major")
            minor = sum(1 for i in issues if isinstance(i, dict) and i.get("severity") == "minor")
            if critical:
                issue_badge += f'<span class="ai-issue-badge critical" style="margin-left:6px">C:{critical}</span>'
            if major:
                issue_badge += f'<span class="ai-issue-badge major" style="margin-left:4px">M:{major}</span>'
            if minor:
                issue_badge += f'<span class="ai-issue-badge minor" style="margin-left:4px">m:{minor}</span>'

        body_parts = []
        if responsibility:
            body_parts.append(f'<p><strong>职责：</strong>{self._escape_html(responsibility)}</p>')
        if boundary:
            body_parts.append(f'<p><strong>边界：</strong>{self._escape_html(boundary)}</p>')
        if detail_md:
            body_parts.append(f'<p><strong>详细分析：</strong></p><div class="ai-detail-content">{self._md_to_html(detail_md)}</div>')
        if call_relations:
            body_parts.append(f'<p><strong>调用关系：</strong></p><div class="ai-call-relations">{self._md_to_html(call_relations)}</div>')
        if issues:
            issue_lines = []
            for issue in issues:
                if isinstance(issue, dict):
                    sev = issue.get("severity", "minor").lower()
                    desc = _re.sub(r'`([^`]+)`', r'<code>\1</code>', self._escape_html(issue.get("description", "")))
                    issue_lines.append(f'<div style="margin:4px 0"><span class="ai-issue-badge {sev}">{sev}</span> {desc}</div>')
            body_parts.append('<div class="ai-issues"><strong>问题点：</strong>' + "".join(issue_lines) + '</div>')
        if evidence:
            ev_items = "".join(f'<li>{self._escape_html(ev)}</li>' for ev in evidence if isinstance(ev, str))
            body_parts.append(f'<p><strong>证据：</strong></p><ul class="ai-evidence-list">{ev_items}</ul>')

        item_id = f"ai-item-{self._to_anchor(item_name)}"
        return f'''
        <div class="workflow-card" id="{item_id}">
            <div class="workflow-card-header">
                <h5 style="margin:0;font-size:14px">{self._escape_html(item_name)}{type_label}</h5>
                <div class="meta">
                    <span class="meta-item" style="font-size:12px;color:#a0a0c0">{resp_preview}</span>
                    {issue_badge}
                    <span class="toggle-hint">点击展开详情</span>
                </div>
            </div>
            <div class="workflow-card-body collapsed">
                {"".join(body_parts)}
            </div>
        </div>'''

    def _generate_ai_domain_contents_legacy(self, ai_organized: dict, ai_data: dict = None) -> str:
        """Legacy: 旧 domains 结构的域详情渲染（向后兼容）"""
        domains = ai_organized.get("domains", [])
        if not domains:
            return ""

        type_map = {}
        for it in (ai_data or {}).get("items", []):
            name = it.get("name", "")
            t = it.get("type", "")
            if name and t:
                type_map[name] = t

        sections = []
        for domain in domains:
            domain_name = domain.get("name", "未命名域")
            if '规范文档' in domain_name:
                continue
            items = domain.get("items", [])
            if not items:
                continue

            anchor = self._to_anchor(domain_name)
            item_cards = [self._build_item_card(item, type_map) for item in items]

            sections.append(f'''
            <section id="ai-domain-{anchor}" class="section" data-title="{self._escape_html(domain_name)}">
                <div class="section-header">
                    <h2>{self._escape_html(domain_name)} <span style="font-size:14px;color:#a0a0c0">({len(items)} items)</span></h2>
                    <button class="toggle-btn" data-target="ai-domain-{anchor}-content">折叠</button>
                </div>
                <div id="ai-domain-{anchor}-content" class="section-content">
                    {"".join(item_cards)}
                </div>
            </section>''')

        # 跨域关系
        cross_links = ai_organized.get("cross_domain_links", [])
        cross_html = ""
        if cross_links:
            cross_html = '<section id="ai-cross-domain" class="section"><div class="section-header"><h2>跨域关系</h2></div><div class="section-content">'
            for link in cross_links:
                if isinstance(link, dict):
                    src = link.get("source", "")
                    tgt = link.get("target", "")
                    reason = link.get("reason", "")
                    cross_html += f'<div class="ai-cross-domain-link">{self._escape_html(src)} &rarr; {self._escape_html(tgt)}: {self._escape_html(reason)}</div>'
            cross_html += '</div></section>'

        return "\n".join(sections) + cross_html

    def _generate_ai_summary_html(self, ai_summary: dict, ai_structural: dict) -> str:
        """生成评分、优势、不足、建议、观察"""
        if not ai_summary:
            return ""

        parts = []

        # 评分表格（顶部）
        scores = ai_summary.get("scores", {})
        dim_names = {
            "architecture_design": "架构设计",
            "modularity": "模块化",
            "documentation": "文档覆盖度",
            "reusability": "复用性",
            "maintainability": "可维护性",
        }
        if scores:
            rows = []
            for key, value in scores.items():
                if isinstance(value, dict):
                    score = value.get("score", "-")
                    rationale = value.get("rationale", "")
                    try:
                        s = int(score)
                        color = "#2ecc71" if s >= 8 else ("#f39c12" if s >= 6 else "#e74c3c")
                    except (ValueError, TypeError):
                        color = "#95a5a6"
                    badge = (f'<span style="display:inline-block;width:28px;height:28px;border-radius:50%;'
                             f'background:{color};color:#fff;text-align:center;line-height:28px;'
                             f'font-weight:700;font-size:13px">{score}</span>')
                    rows.append(
                        f"<tr><td>{self._escape_html(dim_names.get(key, key))}</td>"
                        f"<td style='text-align:center'>{badge}</td>"
                        f"<td>{self._escape_html(rationale)}</td></tr>"
                    )
            if rows:
                table = ('<h3>评分</h3>'
                         '<table><tr><th>维度</th><th>分值</th><th>说明</th></tr>'
                         + "".join(rows) + "</table>")
                parts.append(table)

        # 优势
        strengths = ai_summary.get("strengths", [])
        if strengths:
            lines = ["<h3>优势</h3><ul>"]
            for s in strengths:
                if isinstance(s, dict):
                    title = s.get("title", "")
                    desc = s.get("description", "")
                    lines.append(f"<li><strong>{self._escape_html(title)}</strong>: {self._escape_html(desc)}</li>")
                else:
                    lines.append(f"<li>{self._escape_html(str(s))}</li>")
            lines.append("</ul>")
            parts.append("\n".join(lines))

        # 不足
        weaknesses = ai_summary.get("weaknesses", [])
        if weaknesses:
            lines = ["<h3>不足</h3><ul>"]
            for w in weaknesses:
                if isinstance(w, dict):
                    title = w.get("title", "")
                    desc = w.get("description", "")
                    impact = w.get("impact", "")
                    lines.append(f"<li><strong>{self._escape_html(title)}</strong>: {self._escape_html(desc)}" +
                                 (f" (影响: {self._escape_html(impact)})" if impact else "") + "</li>")
                else:
                    lines.append(f"<li>{self._escape_html(str(w))}</li>")
            lines.append("</ul>")
            parts.append("\n".join(lines))

        # 建议
        recommendations = ai_summary.get("recommendations", [])
        if recommendations:
            lines = ["<h3>建议</h3>", '<table><tr><th>优先级</th><th>建议</th><th>预期收益</th></tr>']
            priority_map = {"high": "高", "medium": "中", "low": "低"}
            for r in recommendations:
                if isinstance(r, dict):
                    p = priority_map.get(r.get("priority", ""), r.get("priority", ""))
                    content = r.get("content", "")
                    benefit = r.get("expected_benefit", "")
                    lines.append(f"<tr><td>{p}</td><td>{self._escape_html(content)}</td><td>{self._escape_html(benefit)}</td></tr>")
            lines.append("</table>")
            parts.append("\n".join(lines))

        # 补充观察（只保留 LLM 生成的 notable_observations，孤立 items/循环依赖已在卡片展示）
        observations = ai_summary.get("notable_observations", [])
        obs_items = []
        for obs in observations:
            if isinstance(obs, dict):
                obs_type = obs.get("type", "")
                obs_note = obs.get("note", "")
                obs_items.append(f"<li><strong>{self._escape_html(obs_type)}</strong>: {self._escape_html(obs_note)}</li>")

        if obs_items:
            parts.append("<h3>补充观察</h3><ul>" + "\n".join(obs_items) + "</ul>")

        return "\n".join(parts) if parts else ""

    def _generate_css(self) -> str:
        """生成 CSS 样式"""
        return '''
        :root {
            --primary: #3498db;
            --success: #2ecc71;
            --warning: #f39c12;
            --danger: #e74c3c;
            --purple: #9b59b6;
            --dark: #1a1a2e;
            --darker: #16213e;
            --gray: #95a5a6;
            --light-gray: #ecf0f1;
        }
        
        * { margin: 0; padding: 0; box-sizing: border-box; }
        
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            line-height: 1.6;
            color: #333;
            background: #f5f5f5;
        }
        
        /* 面包屑 */
        .breadcrumb {
            position: fixed;
            top: 0;
            left: 280px;
            right: 0;
            background: rgba(255,255,255,0.95);
            backdrop-filter: blur(10px);
            padding: 8px 20px;
            border-bottom: 1px solid #eee;
            z-index: 99;
            font-size: 13px;
            display: none;
        }
        .breadcrumb.visible { display: flex; }
        .breadcrumb-item {
            color: var(--gray);
            cursor: pointer;
            transition: color 0.2s;
        }
        .breadcrumb-item:hover { color: var(--primary); }
        .breadcrumb-item::after {
            content: " > ";
            color: var(--gray);
        }
        .breadcrumb-item:last-child::after { content: ""; }
        .breadcrumb-item:last-child { color: var(--dark); font-weight: 600; }
        
        /* 容器布局 */
        .container {
            max-width: 1800px;
            margin: 0 auto;
            display: flex;
            min-height: 100vh;
        }
        
        /* 侧边栏 */
        .sidebar {
            width: 280px;
            background: linear-gradient(180deg, var(--dark) 0%, var(--darker) 100%);
            color: #fff;
            padding: 20px;
            position: fixed;
            top: 0;
            left: 0;
            height: 100vh;
            overflow-y: auto;
            z-index: 100;
        }
        .sidebar h1 {
            font-size: 18px;
            margin-bottom: 8px;
            padding-bottom: 15px;
            border-bottom: 1px solid rgba(255,255,255,0.1);
        }
        .nav-list { list-style: none; margin-top: 15px; }
        .nav-list li { margin: 2px 0; }
        .nav-list a {
            color: #a0a0a0;
            text-decoration: none;
            font-size: 14px;
            display: block;
            padding: 10px 12px;
            border-radius: 6px;
            transition: all 0.2s;
        }
        .nav-list a:hover, .nav-list a.active {
            background: rgba(52, 152, 219, 0.2);
            color: var(--primary);
        }
        
        /* 搜索触发按钮 */
        .search-trigger {
            background: rgba(255,255,255,0.1);
            border: 1px solid rgba(255,255,255,0.2);
            border-radius: 8px;
            padding: 12px;
            text-align: center;
            color: #a0a0a0;
            cursor: pointer;
            font-size: 14px;
            transition: all 0.2s;
            margin-bottom: 15px;
        }
        .search-trigger:hover {
            background: rgba(52, 152, 219, 0.2);
            color: var(--primary);
        }
        
        /* 搜索面板 */
        .search-panel {
            position: fixed;
            top: 0;
            left: 280px;
            right: 0;
            bottom: 0;
            background: rgba(0,0,0,0.7);
            z-index: 200;
            display: none;
        }
        .search-panel.active { display: block; }
        .search-header {
            background: #fff;
            padding: 20px;
            display: flex;
            gap: 10px;
            border-bottom: 1px solid #eee;
        }
        .search-header input {
            flex: 1;
            padding: 12px 16px;
            border: 2px solid #eee;
            border-radius: 8px;
            font-size: 16px;
            outline: none;
            transition: border-color 0.2s;
        }
        .search-header input:focus { border-color: var(--primary); }
        .search-close {
            background: #f4f4f4;
            border: none;
            width: 44px;
            height: 44px;
            border-radius: 8px;
            font-size: 24px;
            cursor: pointer;
            color: var(--gray);
        }
        .search-close:hover { background: #e0e0e0; }
        .search-results {
            background: #fff;
            max-height: calc(100vh - 100px);
            overflow-y: auto;
            padding: 10px;
        }
        .search-result-item {
            padding: 15px;
            border-radius: 8px;
            cursor: pointer;
            transition: background 0.2s;
            margin-bottom: 5px;
        }
        .search-result-item:hover { background: var(--light-gray); }
        .search-result-item .result-title {
            font-weight: 600;
            color: var(--dark);
            margin-bottom: 5px;
        }
        .search-result-item .result-path {
            font-size: 12px;
            color: var(--gray);
        }
        .search-result-item mark {
            background: #fffde7;
            padding: 0 2px;
            border-radius: 2px;
        }
        
        /* 主内容区 */
        .main {
            flex: 1;
            margin-left: 280px;
            padding: 20px 30px 60px;
            background: #fff;
            min-height: 100vh;
            overflow-x: hidden;
            max-width: calc(100vw - 280px);
        }
        
        /* 章节样式 */
        .section {
            margin-bottom: 30px;
            background: #fff;
            border-radius: 12px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.05);
            overflow: hidden;
        }
        .section-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 20px 25px;
            background: linear-gradient(135deg, #f8f9fa 0%, #fff 100%);
            border-bottom: 1px solid #eee;
        }
        .section-header h2 {
            color: var(--dark);
            font-size: 22px;
            margin: 0;
            padding: 0;
            border: none;
        }
        .toggle-btn {
            background: #f4f4f4;
            border: none;
            padding: 8px 16px;
            border-radius: 6px;
            cursor: pointer;
            font-size: 13px;
            color: var(--gray);
            transition: all 0.2s;
        }
        .toggle-btn:hover { background: #e0e0e0; color: var(--dark); }
        .section-content {
            padding: 25px;
            overflow-x: auto;
        }
        .section-content.collapsed { display: none; }
        .stage-section .section-content {
            display: none;
        }
        .stage-section .section-content.expanded {
            display: block;
        }
        
        /* 节点详情面板 */
        .node-popover {
            position: fixed;
            display: none;
            width: 350px;
            background: rgba(255,255,255,0.98);
            border-radius: 12px;
            box-shadow: 0 8px 30px rgba(0,0,0,0.3);
            padding: 20px;
            z-index: 1000;
            max-height: 400px;
            overflow-y: auto;
        }
        .node-popover .popover-header {
            margin-bottom: 12px;
        }
        .node-popover .popover-title {
            font-size: 16px;
            font-weight: 600;
            color: var(--dark);
        }
        .node-popover .popover-desc {
            font-size: 13px;
            color: var(--gray);
            margin-bottom: 12px;
        }
        .node-popover .popover-jobs {
            background: #f8f9fa;
            border-radius: 8px;
            padding: 12px;
            margin-bottom: 12px;
        }
        .node-popover .popover-jobs-title {
            font-size: 12px;
            color: var(--gray);
            margin-bottom: 8px;
        }
        .node-popover .popover-job-item {
            font-size: 13px;
            color: var(--dark);
            padding: 4px 0;
        }
        .node-popover .popover-action {
            text-align: center;
            padding-top: 8px;
            border-top: 1px solid #eee;
        }
        .node-popover .popover-link {
            color: var(--primary);
            font-size: 13px;
            cursor: pointer;
        }
        .node-popover .popover-placeholder {
            color: var(--gray);
            font-size: 14px;
            text-align: center;
            padding: 40px 20px;
        }
        
        /* 统计卡片 */
        .stats-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 20px;
            margin-bottom: 30px;
        }
        .stat-card {
            background: linear-gradient(135deg, var(--primary) 0%, #2980b9 100%);
            color: #fff;
            padding: 25px;
            border-radius: 12px;
            text-align: center;
            box-shadow: 0 4px 15px rgba(52, 152, 219, 0.3);
        }
        .stat-card.green { background: linear-gradient(135deg, var(--success) 0%, #27ae60 100%); box-shadow: 0 4px 15px rgba(46, 204, 113, 0.3); }
        .stat-card.orange { background: linear-gradient(135deg, var(--warning) 0%, #d68910 100%); box-shadow: 0 4px 15px rgba(243, 156, 18, 0.3); }
        .stat-card.purple { background: linear-gradient(135deg, var(--purple) 0%, #8e44ad 100%); box-shadow: 0 4px 15px rgba(155, 89, 182, 0.3); }
        .stat-value { font-size: 42px; font-weight: 700; margin-bottom: 5px; }
        .stat-label { font-size: 14px; opacity: 0.9; }
        
        .charts-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(400px, 1fr));
            gap: 30px;
        }
        .chart-container {
            background: #f8f9fa;
            padding: 20px;
            border-radius: 12px;
        }
        .chart-container h4 {
            margin-bottom: 15px;
            color: var(--dark);
            font-size: 16px;
        }
        .chart-wrapper { position: relative; height: 300px; }
        
        /* 架构图容器 */
        .arch-container {
            display: block;
            background: linear-gradient(135deg, var(--dark) 0%, var(--darker) 100%);
            border-radius: 12px;
            overflow: hidden;
            position: relative;
            height: calc(100vh - 200px);
            max-height: 800px;
        }
        .arch-content {
            padding: 30px;
            cursor: grab;
            user-select: none;
            height: 100%;
        }
        .arch-content:active { cursor: grabbing; }
        .arch-controls {
            display: flex;
            gap: 8px;
        }
        .arch-btn {
            background: rgba(255,255,255,0.1);
            border: 1px solid rgba(255,255,255,0.2);
            color: #fff;
            padding: 6px 12px;
            border-radius: 6px;
            cursor: pointer;
            font-size: 12px;
            transition: all 0.2s;
        }
        .arch-btn:hover { background: rgba(255,255,255,0.2); }
        .arch-hint {
            color: rgba(255,255,255,0.6);
            font-size: 13px;
            padding: 15px 25px;
            text-align: center;
        }
        
        /* 架构图 SVG */
        .arch-svg { display: block; margin: 0 auto; }
        .arch-layer-bg {
            rx: 12;
            opacity: 0.9;
        }
        .arch-layer-label {
            font-size: 14px;
            font-weight: 600;
            fill: rgba(255,255,255,0.9);
        }
        .arch-node {
            cursor: pointer;
            transition: all 0.3s;
        }
        .arch-node:hover .arch-node-bg { opacity: 1; }
        .arch-node-bg {
            rx: 8;
            stroke-width: 2;
            opacity: 0.85;
        }
        .arch-node-title {
            font-size: 13px;
            font-weight: 600;
            fill: #fff;
        }
        .arch-node-desc {
            font-size: 10px;
            fill: rgba(255,255,255,0.7);
        }
        .arch-connection {
            stroke-width: 1.5;
            fill: none;
            opacity: 0.15;
            marker-end: url(#arrowhead);
            transition: opacity 0.3s, stroke-width 0.3s;
        }
        .arch-connection.highlight { opacity: 0.9; stroke-width: 2.5; }
        .arch-node { cursor: pointer; transition: opacity 0.3s; }
        .arch-node.dimmed { opacity: 0.3; }
        .arch-node.highlight-node { filter: brightness(1.2); }
        
        /* 工作流卡片 */
        .workflow-card {
            background: #f8f9fa;
            border: 1px solid #e9ecef;
            border-radius: 12px;
            margin: 20px 0;
            overflow: hidden;
        }
        .workflow-card-header {
            background: linear-gradient(135deg, #fff 0%, #f8f9fa 100%);
            padding: 20px;
            border-bottom: 1px solid #e9ecef;
            cursor: pointer;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .workflow-card-header h4 {
            color: var(--dark);
            margin: 0;
            font-size: 18px;
        }
        .workflow-card-header .meta {
            display: flex;
            gap: 15px;
            margin-top: 10px;
        }
        .workflow-card-header .meta-item {
            background: #e9ecef;
            padding: 4px 12px;
            border-radius: 20px;
            font-size: 12px;
            color: var(--gray);
        }
        .workflow-card-body {
            padding: 20px;
        }
        .workflow-card-body.collapsed { display: none; }
        .workflow-card-body strong {
            font-weight: 600;
            color: var(--dark);
        }
        /* 使用 ::before 伪元素在小标题前添加间距，保持小标题和冒号在同一行 */
        .workflow-card-body strong::before {
            content: "";
            display: block;
            height: 20px;
        }
        /* 第一个小标题不需要间距 */
        .workflow-card-body > strong:first-child::before {
            display: none;
        }
        /* 紧跟在 h3/h4 后的小标题使用较小的间距 */
        .workflow-card-body h3 + strong::before,
        .workflow-card-body h4 + strong::before {
            height: 8px;
        }
        .workflow-card pre {
            background: #1e1e1e;
            color: #d4d4d4;
            padding: 15px;
            border-radius: 8px;
            overflow-x: auto;
            font-size: 13px;
            line-height: 1.5;
        }
        .workflow-card code {
            background: #f4f4f4;
            padding: 2px 6px;
            border-radius: 4px;
            font-size: 13px;
            font-family: 'Fira Code', monospace;
        }
        
        /* 表格样式 */
        table {
            width: 100%;
            border-collapse: separate;
            border-spacing: 0;
            margin: 15px 0;
            border-radius: 8px;
            overflow: hidden;
            box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }
        th {
            background: linear-gradient(135deg, var(--primary) 0%, #2980b9 100%);
            color: white;
            font-weight: 600;
            text-transform: uppercase;
            font-size: 12px;
            letter-spacing: 0.5px;
            padding: 12px 15px;
            text-align: left;
        }
        td {
            padding: 12px 15px;
            border-bottom: 1px solid #eee;
            font-size: 14px;
        }
        tr:nth-child(even) { background: #f8f9fa; }
        tr:hover { background: #e3f2fd; transition: background 0.2s; }
        
        /* 代码块样式 */
        pre {
            background: #1e1e1e;
            padding: 15px;
            border-radius: 8px;
            overflow-x: auto;
            font-size: 13px;
            line-height: 1.5;
            margin: 15px 0;
        }
        pre code { background: transparent; padding: 0; }
        
        /* 列表样式 */
        ul, ol { margin: 10px 0 15px 25px; }
        li { margin: 6px 0; line-height: 1.6; }
        
        /* 高亮动画 */
        .highlight {
            background: #fffde7 !important;
            animation: highlight-fade 2s ease;
        }
        @keyframes highlight-fade {
            from { background: #fffde7; }
            to { background: transparent; }
        }
        
        /* 返回顶部按钮 */
        .back-to-top {
            position: fixed;
            bottom: 30px;
            right: 30px;
            width: 50px;
            height: 50px;
            background: var(--primary);
            color: #fff;
            border: none;
            border-radius: 50%;
            font-size: 24px;
            cursor: pointer;
            opacity: 0;
            visibility: hidden;
            transition: all 0.3s;
            box-shadow: 0 4px 15px rgba(52, 152, 219, 0.4);
            z-index: 50;
        }
        .back-to-top.visible { opacity: 1; visibility: visible; }
        .back-to-top:hover { background: #2980b9; transform: translateY(-3px); }

        /* AI 详细分析样式 */
        .ai-detail-content { font-size: 14px; line-height: 1.7; margin-top: 4px; }

        /* AI 图表区域 */
        .ai-charts-row {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 16px;
            margin-bottom: 20px;
        }
        .ai-chart-box {
            background: #f8fafc;
            border-radius: 8px;
            padding: 14px 16px;
            border: 1px solid #d0dce8;
        }
        .ai-chart-box h4 {
            color: #2980b9;
            font-size: 13px;
            margin-bottom: 10px;
        }
        .ai-radar-wrapper {
            position: relative;
            height: 240px;
        }
        .ai-domain-chart-wrapper {
            height: 240px;
        }

        /* Mermaid 缩放控制 */
        .mermaid-zoom-controls {
            display: flex;
            gap: 4px;
            margin-left: auto;
        }
        .mermaid-zoom-controls button {
            width: 32px;
            height: 32px;
            border: 1px solid #d0dce8;
            border-radius: 6px;
            background: #f8fafc;
            cursor: pointer;
            font-size: 14px;
            display: flex;
            align-items: center;
            justify-content: center;
            transition: all 0.2s;
        }
        .mermaid-zoom-controls button:hover {
            background: #e8f0fe;
            border-color: #3498db;
        }
        .mermaid-scroll-container {
            overflow: auto;
            max-height: 600px;
            border: 1px solid #e8eef4;
            border-radius: 8px;
            background: #fafbfc;
        }
        .mermaid-zoom-wrapper {
            transform-origin: top left;
            transition: transform 0.2s ease;
            padding: 20px;
            min-width: fit-content;
        }

        .ai-overall-score {
            position: absolute;
            top: 50%;
            left: 50%;
            transform: translate(-50%, -50%);
            text-align: center;
            pointer-events: none;
        }
        .ai-score-num {
            font-size: 22px;
            font-weight: 700;
            color: #1a2744;
            line-height: 1;
        }
        .ai-score-label {
            font-size: 10px;
            color: #7f8c8d;
            margin-top: 2px;
        }
        .stat-hint { font-size: 11px; color: rgba(255,255,255,0.65); margin-top: 6px; }

        /* AI 弹窗 */
        .ai-modal-overlay {
            display: none;
            position: fixed;
            inset: 0;
            background: rgba(0,0,0,0.5);
            z-index: 2000;
            align-items: center;
            justify-content: center;
        }
        .ai-modal-overlay.active { display: flex; }
        .ai-modal-box {
            background: #fff;
            border-radius: 12px;
            padding: 22px;
            width: 500px;
            max-height: 65vh;
            display: flex;
            flex-direction: column;
            box-shadow: 0 8px 24px rgba(0,0,0,0.2);
        }
        .ai-modal-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 14px;
            flex-shrink: 0;
        }
        .ai-modal-header h3 { color: #1a2744; font-size: 15px; }
        .ai-modal-close {
            background: none; border: none;
            color: #7f8c8d; font-size: 22px; cursor: pointer; line-height: 1;
        }
        .ai-modal-close:hover { color: #2c3e50; }
        .ai-modal-body { overflow-y: auto; flex: 1; }
        .ai-modal-body table { width: 100%; border-collapse: collapse; }
        .ai-modal-body th, .ai-modal-body td {
            padding: 7px 12px; text-align: left;
            border-bottom: 1px solid #eef3f8; font-size: 13px;
        }
        .ai-modal-body th { color: #2980b9; font-weight: 600; background: #f8fafc; }
        .ai-modal-body td { color: #3a4a5c; }
        .ai-modal-body ul { padding-left: 16px; }
        .ai-modal-body li {
            padding: 6px 0; border-bottom: 1px solid #eef3f8;
            font-size: 13px; color: #3a4a5c;
        }
        .ai-modal-body li:last-child { border-bottom: none; }
        .ai-modal-badge {
            display: inline-block; padding: 2px 7px;
            border-radius: 10px; font-size: 11px; font-weight: 600;
        }
        .ai-modal-badge.agent { background: #2980b9; color: #fff; }
        .ai-modal-badge.skill { background: #27ae60; color: #fff; }
        .ai-modal-badge.tool  { background: #e67e22; color: #fff; }
        .ai-modal-badge.spec  { background: #8e44ad; color: #fff; }
        .ai-detail-content strong {
            display: inline;
            font-weight: 600;
        }
        .ai-detail-content h3 { font-size: 14px; font-weight: 600; margin: 14px 0 4px; }
        .ai-detail-content h4 { font-size: 13px; font-weight: 600; margin: 10px 0 4px; }
        .ai-detail-content p { margin: 4px 0 8px; }
        .ai-detail-content ol, .ai-detail-content ul { margin: 4px 0 8px; padding-left: 20px; }
        .ai-call-relations { margin-top: 12px; }
        .ai-call-relations p { margin: 2px 0; }
        .ai-issues { margin-top: 12px; }
        .ai-evidence-list { margin-top: 4px; padding-left: 16px; color: #a0a0c0; }

        /* 多页签 */
        .tab-header {
            position: sticky;
            top: 0;
            z-index: 200;
            display: flex;
            background: var(--darker);
            border-bottom: 2px solid #2c3e6e;
            padding: 0 20px;
        }
        .tab-btn {
            padding: 12px 28px;
            background: none;
            border: none;
            color: #a0a0c0;
            font-size: 14px;
            font-weight: 500;
            cursor: pointer;
            border-bottom: 3px solid transparent;
            margin-bottom: -2px;
            transition: all 0.2s;
        }
        .tab-btn:hover { color: #fff; }
        .tab-btn.active { color: var(--primary); border-bottom-color: var(--primary); }
        .tab-pane { display: none; }
        .tab-pane.active { display: block; }
        
        /* 阶段内容 */
        .stage-section {
            margin-bottom: 20px;
        }
        .stage-title {
            color: var(--dark);
            font-size: 22px;
            margin-bottom: 15px;
            padding-bottom: 10px;
            border-bottom: 2px solid var(--primary);
        }
        
        /* Job 依赖图 */
        .job-dependency-graph {
            background: #1e1e1e;
            border-radius: 8px;
            padding: 20px;
            margin: 15px 0;
            overflow-x: auto;
        }
        .job-node {
            display: inline-block;
            background: var(--primary);
            color: #fff;
            padding: 8px 16px;
            border-radius: 6px;
            margin: 5px;
            font-size: 13px;
        }
        .job-arrow {
            color: var(--primary);
            margin: 0 10px;
            font-size: 18px;
        }
        
        /* 响应式 */
        @media (max-width: 1200px) {
            .sidebar { width: 220px; }
            .main { margin-left: 220px; }
            .breadcrumb { left: 220px; }
            .search-panel { left: 220px; }
            .charts-grid { grid-template-columns: 1fr; }
        }
        @media (max-width: 768px) {
            .sidebar { transform: translateX(-100%); }
            .main { margin-left: 0; }
            .breadcrumb { left: 0; }
            .search-panel { left: 0; }
        }
        
        /* 滚动条美化 */
        ::-webkit-scrollbar { width: 8px; height: 8px; }
        ::-webkit-scrollbar-track { background: #f1f1f1; }
        ::-webkit-scrollbar-thumb { background: #c1c1c1; border-radius: 4px; }
        ::-webkit-scrollbar-thumb:hover { background: #a1a1a1; }
        
        /* 脚本目录折叠样式 */
        .script-details {
            margin: 15px 0;
            border: 1px solid #e0e0e0;
            border-radius: 8px;
            background: #f8f9fa;
        }
        .script-summary {
            padding: 12px 16px;
            cursor: pointer;
            font-weight: 500;
            color: var(--primary);
            list-style: none;
            display: flex;
            align-items: center;
            gap: 8px;
            user-select: none;
        }
        .script-summary::-webkit-details-marker {
            display: none;
        }
        .script-summary::before {
            content: "▶";
            font-size: 10px;
            transition: transform 0.2s;
        }
        .script-details[open] .script-summary::before {
            transform: rotate(90deg);
        }
        .script-content {
            padding: 12px 16px;
            border-top: 1px solid #e0e0e0;
            background: #fff;
            border-radius: 0 0 8px 8px;
        }
        .script-content ul {
            margin: 0;
            padding-left: 20px;
        }

        /* Phase B 补证折叠样式（report.html，复用 script-details 模式）*/
        .supplement-details {
            margin: 18px 0;
            border: 1px solid #e0e0e0;
            border-radius: 8px;
            background: #f8f9fa;
        }
        .supplement-summary {
            padding: 12px 16px;
            cursor: pointer;
            font-weight: 500;
            color: var(--primary);
            list-style: none;
            display: flex;
            align-items: center;
            gap: 8px;
            user-select: none;
        }
        .supplement-summary::-webkit-details-marker {
            display: none;
        }
        .supplement-summary::before {
            content: "▶";
            font-size: 10px;
            transition: transform 0.2s;
        }
        .supplement-details[open] .supplement-summary::before {
            transform: rotate(90deg);
        }
        .supplement-body {
            padding: 12px 16px;
            border-top: 1px solid #e0e0e0;
            background: #fff;
            border-radius: 0 0 8px 8px;
        }

        /* AI 分析专用样式 */
        .ai-item-card {
            background: #fff;
            border: 1px solid #e9ecef;
            border-radius: 8px;
            padding: 15px 20px;
            margin: 12px 0;
        }
        .ai-item-card h5 {
            color: var(--dark);
            font-size: 16px;
            margin: 0 0 10px;
        }
        .ai-issue-badge {
            display: inline-block;
            padding: 2px 8px;
            border-radius: 4px;
            font-size: 11px;
            font-weight: 600;
            text-transform: uppercase;
            margin-right: 6px;
        }
        .ai-issue-badge.critical { background: #fde8e8; color: #e74c3c; }
        .ai-issue-badge.major { background: #fff3e0; color: #e67e22; }
        .ai-issue-badge.minor { background: #e8f5e9; color: #2ecc71; }
        .ai-type-label {
            font-size: 11px;
            font-weight: normal;
            padding: 1px 6px;
            border-radius: 3px;
            margin-left: 6px;
            vertical-align: middle;
        }
        .ai-type-label.agent { background: #e3f2fd; color: #1976d2; }
        .ai-type-label.skill { background: #f3e5f5; color: #7b1fa2; }
        .ai-type-label.tool  { background: #fdf2e9; color: #e67e22; }
        .ai-evidence-list {
            list-style: none;
            padding: 0;
            margin: 8px 0 0;
        }
        .ai-evidence-list li {
            font-size: 13px;
            color: var(--gray);
            padding: 3px 0;
            padding-left: 16px;
            position: relative;
        }
        .ai-evidence-list li::before {
            content: "-";
            position: absolute;
            left: 0;
        }
        .ai-cross-domain-link {
            background: #f8f9fa;
            padding: 8px 12px;
            border-radius: 6px;
            margin: 4px 0;
            font-size: 14px;
        }
'''
    
    def _generate_js(self, architecture_data: dict, workflow_details: dict, statistics: dict, workflow_jobs: dict, ai_summary: dict | None = None, ai_organized: dict | None = None, ai_structural: dict | None = None) -> str:
        """生成 JavaScript 脚本"""
        ai_scores = (ai_summary or {}).get("scores", {})
        # 域/阶段柱状图数据（兼容 phases 和 domains 两种结构）
        _org = ai_organized or {}
        if _org.get("phases"):
            # New structure: phases
            domain_labels = [p.get("name", "") for p in _org["phases"]]
            domain_counts = [p.get("item_count", 0) for p in _org["phases"]]
        else:
            # Legacy: domains
            _domains = _org.get("domains", [])
            domain_labels = [d.get("name", "") for d in _domains]
            domain_counts = [len(d.get("items", [])) for d in _domains]
        return f'''
        const architectureData = {json.dumps(architecture_data, ensure_ascii=False)};
        const workflowDetails = {json.dumps(workflow_details, ensure_ascii=False)};
        const statistics = {json.dumps(statistics, ensure_ascii=False)};
        const workflowJobs = {json.dumps(workflow_jobs, ensure_ascii=False)};
        const aiScores = {json.dumps(ai_scores, ensure_ascii=False)};
        const aiDomainLabels = {json.dumps(domain_labels, ensure_ascii=False)};
        const aiDomainCounts = {json.dumps(domain_counts, ensure_ascii=False)};

        let activeNodeId = null;
        let pendingJumpLabel = null;
        
        // 节点到锚点映射
        const nodeAnchorMap = {{}};
        architectureData.layers && architectureData.layers.forEach((layer, layerIndex) => {{
            layer.nodes && layer.nodes.forEach(node => {{
                let key = node.label.replace(/\\.yml$/, '').replace(/\\.yml/g, '');
                nodeAnchorMap[key] = node.detail_section;
                nodeAnchorMap[node.label] = node.detail_section;
                nodeAnchorMap[node.id] = node.detail_section;
            }});
        }});
        
        // 搜索功能
        const searchPanel = document.getElementById('search-panel');
        const searchInput = document.getElementById('search-input');
        const searchResults = document.getElementById('search-results');
        const searchTrigger = document.getElementById('search-trigger');
        const searchClose = document.getElementById('search-close');
        
        searchTrigger.addEventListener('click', () => {{
            searchPanel.classList.add('active');
            searchInput.focus();
        }});
        
        searchClose.addEventListener('click', () => {{
            searchPanel.classList.remove('active');
            searchInput.value = '';
            searchResults.innerHTML = '';
        }});
        
        searchPanel.addEventListener('click', (e) => {{
            if (e.target === searchPanel) {{
                searchPanel.classList.remove('active');
            }}
        }});
        
        searchInput.addEventListener('input', debounce(() => {{
            const query = searchInput.value.trim();
            if (query.length < 2) {{
                searchResults.innerHTML = '<p style="padding: 20px; color: #999;">请输入至少2个字符</p>';
                return;
            }}
            const results = performSearch(query);
            displaySearchResults(results, query);
        }}, 300));
        
        function performSearch(query) {{
            const results = [];
            const lowerQuery = query.toLowerCase();
            
            // 搜索工作流
            for (const key in workflowDetails) {{
                const wf = workflowDetails[key];
                if (wf.name.toLowerCase().includes(lowerQuery) || 
                    wf.desc.toLowerCase().includes(lowerQuery) ||
                    wf.content.toLowerCase().includes(lowerQuery)) {{
                    results.push({{
                        type: 'workflow',
                        title: wf.name,
                        subtitle: wf.desc,
                        anchor: wf.name,
                        path: '工作流详情'
                    }});
                }}
            }}
            
            // 搜索架构图节点
            architectureData.layers && architectureData.layers.forEach((layer, idx) => {{
                layer.nodes && layer.nodes.forEach(node => {{
                    if (node.label.toLowerCase().includes(lowerQuery) ||
                        node.description.toLowerCase().includes(lowerQuery)) {{
                        results.push({{
                            type: 'node',
                            title: node.label,
                            subtitle: node.description,
                            anchor: node.detail_section,
                            path: layer.name
                        }});
                    }}
                }});
            }});
            
            return results.slice(0, 20);
        }}
        
        function displaySearchResults(results, query) {{
            if (results.length === 0) {{
                searchResults.innerHTML = '<p style="padding: 20px; color: #999;">未找到匹配结果</p>';
                return;
            }}
            
            const html = results.map(r => {{
                const highlightedTitle = r.title.replace(
                    new RegExp(`(${{query}})`, 'gi'),
                    '<mark>$1</mark>'
                );
                return `
                    <div class="search-result-item" data-anchor="${{r.anchor}}">
                        <div class="result-title">${{highlightedTitle}}</div>
                        <div class="result-path">${{r.type === 'workflow' ? '📄' : '🔵'}} ${{r.path}}</div>
                    </div>
                `;
            }}).join('');
            
            searchResults.innerHTML = html;
            
            document.querySelectorAll('.search-result-item').forEach(item => {{
                item.addEventListener('click', () => {{
                    const anchor = item.dataset.anchor;
                    const targetAnchor = toAnchor(anchor);
                    const target = document.getElementById(targetAnchor);
                    if (target) {{
                        searchPanel.classList.remove('active');
                        // 展开父 section（如果折叠）
                        const parentSection = target.closest('.section');
                        if (parentSection) {{
                            const contentId = parentSection.id + '-content';
                            const sectionContent = document.getElementById(contentId);
                            if (sectionContent) {{
                                if (parentSection.classList.contains('stage-section')) {{
                                    sectionContent.classList.add('expanded');
                                }} else {{
                                    sectionContent.classList.remove('collapsed');
                                }}
                                const btn = parentSection.querySelector('.toggle-btn');
                                if (btn) btn.textContent = '折叠';
                            }}
                        }}
                        // 展开 workflow card body（如果折叠）
                        const cardBody = target.querySelector('.workflow-card-body');
                        if (cardBody && cardBody.classList.contains('collapsed')) {{
                            cardBody.classList.remove('collapsed');
                        }}
                        scrollToTarget(target);
                    }}
                }});
            }});
        }}
        
        // 折叠/展开功能
        document.querySelectorAll('.toggle-btn').forEach(btn => {{
            btn.addEventListener('click', () => {{
                const targetId = btn.dataset.target;
                const content = document.getElementById(targetId);
                if (content) {{
                    const isStageSection = content.closest('.stage-section');
                    if (isStageSection) {{
                        // stage-section 使用 expanded 类
                        const isExpanded = content.classList.toggle('expanded');
                        btn.textContent = isExpanded ? '折叠' : '展开';
                    }} else {{
                        // 普通 section 使用 collapsed 类
                        const isCollapsed = content.classList.toggle('collapsed');
                        btn.textContent = isCollapsed ? '展开' : '折叠';
                    }}
                }}
            }});
        }});
        
        // 工作流卡片折叠
        document.querySelectorAll('.workflow-card-header').forEach(header => {{
            header.addEventListener('click', () => {{
                const body = header.nextElementSibling;
                const isCollapsed = body.classList.toggle('collapsed');
                const hint = header.querySelector('.toggle-hint');
                if (hint) {{
                    hint.textContent = isCollapsed ? '点击展开详情' : '点击折叠';
                }}
            }});
        }});
        
        // 面包屑导航
        const breadcrumb = document.getElementById('breadcrumb');
        const sections = document.querySelectorAll('.section[data-title]');
        
        const observer = new IntersectionObserver((entries) => {{
            entries.forEach(entry => {{
                if (entry.isIntersecting) {{
                    updateBreadcrumb(entry.target.id);
                }}
            }});
        }}, {{ threshold: 0.3 }});
        
        sections.forEach(section => observer.observe(section));
        
        function updateBreadcrumb(currentId) {{
            const section = document.getElementById(currentId);
            if (!section) return;
            
            const title = section.dataset.title || currentId;
            const items = breadcrumb.querySelectorAll('.breadcrumb-item');
            
            // 移除所有 active
            items.forEach(item => item.classList.remove('active'));
            
            // 添加新的面包屑
            breadcrumb.innerHTML = `
                <span class="breadcrumb-item" data-section="top">首页</span>
                <span class="breadcrumb-item active">${{title}}</span>
            `;
            
            // 添加点击事件
            breadcrumb.querySelectorAll('.breadcrumb-item').forEach(item => {{
                item.addEventListener('click', () => {{
                    const sectionId = item.dataset.section;
                    if (sectionId === 'top') {{
                        window.scrollTo({{ top: 0, behavior: 'smooth' }});
                    }} else {{
                        const target = document.getElementById(sectionId);
                        if (target) scrollToTarget(target);
                    }}
                }});
            }});
            
            breadcrumb.classList.add('visible');
        }}
        
        // 返回顶部
        const backToTop = document.getElementById('back-to-top');
        window.addEventListener('scroll', () => {{
            if (window.scrollY > 400) {{
                backToTop.classList.add('visible');
            }} else {{
                backToTop.classList.remove('visible');
            }}
        }});
        
        backToTop.addEventListener('click', () => {{
            window.scrollTo({{ top: 0, behavior: 'smooth' }});
        }});
        
        // 架构图缩放/拖拽
        const archContent = document.getElementById('arch-content');
        let scale = 1;
        let translateX = 0;
        let translateY = 0;
        let isDragging = false;
        let startX, startY;
        
        function updateTransform() {{
            archContent.style.transform = `translate(${{translateX}}px, ${{translateY}}px) scale(${{scale}})`;
            archContent.style.transformOrigin = 'center top';
        }}
        
        function initAutoScale() {{
            const container = document.getElementById('arch-container');
            const svg = archContent.querySelector('svg.arch-svg');
            
            if (!svg) return;
            
            const containerWidth = container.clientWidth - 60;
            const containerHeight = container.clientHeight - 60;
            const svgWidth = parseFloat(svg.getAttribute('width'));
            const svgHeight = parseFloat(svg.getAttribute('height'));
            
            if (svgWidth > 0 && svgHeight > 0) {{
                const scaleX = containerWidth / svgWidth;
                const scaleY = containerHeight / svgHeight;
                scale = Math.min(scaleX, scaleY, 1);
                translateX = 0;
                translateY = 0;
                updateTransform();
            }}
        }}
        
        window.addEventListener('load', initAutoScale);
        
        document.getElementById('zoom-in').addEventListener('click', () => {{
            scale = Math.min(2, scale + 0.2);
            updateTransform();
        }});
        
        document.getElementById('zoom-out').addEventListener('click', () => {{
            scale = Math.max(0.5, scale - 0.2);
            updateTransform();
        }});
        
        document.getElementById('zoom-reset').addEventListener('click', () => {{
            scale = 1;
            translateX = 0;
            translateY = 0;
            updateTransform();
        }});
        
        archContent.addEventListener('wheel', (e) => {{
            e.preventDefault();
            const delta = e.deltaY > 0 ? -0.1 : 0.1;
            scale = Math.max(0.5, Math.min(2, scale + delta));
            updateTransform();
        }});
        
        archContent.addEventListener('mousedown', (e) => {{
            if (e.target.closest('.arch-node')) return;
            isDragging = true;
            startX = e.clientX - translateX;
            startY = e.clientY - translateY;
            archContent.style.cursor = 'grabbing';
        }});
        
        document.addEventListener('mousemove', (e) => {{
            if (!isDragging) return;
            translateX = e.clientX - startX;
            translateY = e.clientY - startY;
            updateTransform();
        }});
        
        document.addEventListener('mouseup', () => {{
            isDragging = false;
            archContent.style.cursor = 'grab';
        }});
        
        // 全屏
        document.getElementById('arch-fullscreen').addEventListener('click', () => {{
            const container = document.getElementById('arch-container');
            if (document.fullscreenElement) {{
                document.exitFullscreen();
            }} else {{
                container.requestFullscreen();
            }}
        }});
        
        // 导出PNG
        document.getElementById('export-png').addEventListener('click', async () => {{
            const container = document.getElementById('arch-container');
            try {{
                const canvas = await html2canvas(container, {{
                    backgroundColor: '#1a1a2e',
                    scale: 2,
                }});
                const link = document.createElement('a');
                link.download = 'architecture-diagram.png';
                link.href = canvas.toDataURL('image/png');
                link.click();
            }} catch (err) {{
                alert('导出失败，请重试');
            }}
        }});
        
        // 节点点击：高亮上下游连线 + 显示详情
        function highlightConnections(nodeId, event) {{
            const connections = document.querySelectorAll('.arch-connection');
            const nodes = document.querySelectorAll('.arch-node');

            // toggle：再次点击同一节点则取消高亮
            const clickedNode = document.querySelector('[data-node-id="' + nodeId + '"]');
            if (clickedNode && clickedNode.classList.contains('highlight-node')) {{
                resetHighlight();
                showDetail(nodeId, clickedNode.querySelector('.arch-node-title')?.textContent || nodeId, event);
                return;
            }}

            // 找到与该节点相关的所有连线
            const relatedNodeIds = new Set([nodeId]);
            connections.forEach(conn => {{
                const src = conn.getAttribute('data-source');
                const tgt = conn.getAttribute('data-target');
                if (src === nodeId || tgt === nodeId) {{
                    conn.classList.add('highlight');
                    relatedNodeIds.add(src);
                    relatedNodeIds.add(tgt);
                }} else {{
                    conn.classList.remove('highlight');
                }}
            }});

            // 高亮相关节点，弱化其他节点
            nodes.forEach(node => {{
                const nid = node.getAttribute('data-node-id');
                if (relatedNodeIds.has(nid)) {{
                    node.classList.add('highlight-node');
                    node.classList.remove('dimmed');
                }} else {{
                    node.classList.remove('highlight-node');
                    node.classList.add('dimmed');
                }}
            }});

            // 同时显示详情面板
            const label = clickedNode?.querySelector('.arch-node-title')?.textContent || nodeId;
            showDetail(nodeId, label, event);
        }}

        function resetHighlight() {{
            document.querySelectorAll('.arch-connection').forEach(c => c.classList.remove('highlight'));
            document.querySelectorAll('.arch-node').forEach(n => {{
                n.classList.remove('highlight-node');
                n.classList.remove('dimmed');
            }});
        }}

        // 点击 SVG 空白区域重置高亮
        document.querySelector('.architecture-svg')?.addEventListener('click', function(e) {{
            if (e.target === this || e.target.tagName === 'svg') {{
                resetHighlight();
            }}
        }});

        // 节点点击更新面板
        function showDetail(nodeId, nodeLabel, event) {{
            activeNodeId = nodeId;
            pendingJumpLabel = nodeLabel;
            updatePopoverContent(nodeId, nodeLabel);
            showPopoverAtNode(event);
        }}
        
        function showPopoverAtNode(event) {{
            const popover = document.getElementById('node-popover');
            const nodeEl = event.target.closest('.arch-node');
            
            if (!nodeEl) return;
            
            const rect = nodeEl.getBoundingClientRect();
            const popoverWidth = 350;
            const popoverHeight = 300;
            
            let left = rect.right + 15;
            let top = rect.top;
            
            if (left + popoverWidth > window.innerWidth - 20) {{
                left = rect.left - popoverWidth - 15;
            }}
            
            if (left < 10) {{
                left = Math.max(10, Math.min(rect.left, window.innerWidth - popoverWidth - 20));
                top = rect.bottom + 10;
            }}
            
            if (top + popoverHeight > window.innerHeight - 20) {{
                top = Math.max(10, window.innerHeight - popoverHeight - 20);
            }}
            
            if (top < 10) {{
                top = 10;
            }}
            
            popover.style.left = left + 'px';
            popover.style.top = top + 'px';
            popover.style.display = 'block';
        }}
        
        function updatePopoverContent(nodeId, nodeLabel) {{
            const popover = document.getElementById('node-popover');
            const titleEl = popover.querySelector('.popover-title');
            const descEl = popover.querySelector('.popover-desc');
            const jobsListEl = popover.querySelector('.popover-jobs-list');
            const jobsSection = popover.querySelector('.popover-jobs');
            const actionSection = popover.querySelector('.popover-action');
            const placeholder = popover.querySelector('.popover-placeholder');
            
            if (placeholder) placeholder.style.display = 'none';
            descEl.style.display = 'block';
            if (jobsSection) jobsSection.style.display = 'block';
            if (actionSection) actionSection.style.display = 'block';
            
            titleEl.textContent = nodeLabel;
            
            const node = findNode(nodeId);
            descEl.textContent = node ? node.description : '';
            
            const jobs = workflowJobs[nodeLabel] || [];
            if (jobs.length > 0) {{
                jobsListEl.innerHTML = jobs.map(function(j) {{ return '<div class="popover-job-item">• ' + j + '</div>'; }}).join('');
            }} else {{
                const isTriggerNode = nodeLabel.includes('事件') || 
                                      nodeLabel === 'workflow_dispatch' ||
                                      !nodeLabel.endsWith('.yml');
                if (isTriggerNode) {{
                    jobsListEl.innerHTML = '<div class="popover-job-item">触发事件节点，点击查看详情</div>';
                }} else {{
                    jobsListEl.innerHTML = '<div class="popover-job-item">无 Job 信息</div>';
                }}
            }}
        }}
        
        function jumpToDetail() {{
            if (!activeNodeId || !pendingJumpLabel) return;
            
            const nodeLabel = pendingJumpLabel;
            const nodeId = activeNodeId;
            let target = null;
            
            const isWorkflowFile = nodeLabel.endsWith('.yml');
            
            if (isWorkflowFile) {{
                for (const key in workflowDetails) {{
                    const wf = workflowDetails[key];
                    const cleanLabel = nodeLabel.replace(/\\.yml/g, '');
                    if (key.includes(cleanLabel) || wf.name.includes(cleanLabel)) {{
                        target = document.getElementById(toAnchor(wf.name));
                        break;
                    }}
                }}
            }}
            
            if (!target) {{
                for (let i = 0; i < architectureData.layers.length; i++) {{
                    const layer = architectureData.layers[i];
                    for (const node of (layer.nodes || [])) {{
                        if (node.id === nodeId) {{
                            target = document.getElementById('stage-' + (i + 1));
                            break;
                        }}
                    }}
                    if (target) break;
                }}
            }}
            
            if (target) {{
                const section = target.closest('.section');
                if (section) {{
                    const content = section.querySelector('.section-content');
                    if (content) {{
                        content.classList.add('expanded');
                        const btn = section.querySelector('.toggle-btn');
                        if (btn) btn.textContent = '折叠';
                    }}
                }}
                const cardBody = target.querySelector('.workflow-card-body');
                if (cardBody) {{
                    cardBody.classList.remove('collapsed');
                    const hint = target.querySelector('.toggle-hint');
                    if (hint) {{
                        hint.textContent = '点击折叠';
                    }}
                }}
                scrollToTarget(target);
                const popover = document.getElementById('node-popover');
                popover.style.display = 'none';
            }}
        }}
        
        // 点击外部关闭弹出框
        document.addEventListener('click', function(e) {{
            const popover = document.getElementById('node-popover');
            if (popover.style.display === 'block' && 
                !popover.contains(e.target) && 
                !e.target.closest('.arch-node')) {{
                popover.style.display = 'none';
            }}
        }});
        
        function findNode(nodeId) {{
            for (const layer of (architectureData.layers || [])) {{
                for (const node of (layer.nodes || [])) {{
                    if (node.id === nodeId) return node;
                }}
            }}
            return null;
        }}
        
        function scrollToTarget(target) {{
            target.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
            target.classList.add('highlight');
            setTimeout(() => target.classList.remove('highlight'), 2000);
        }}
        
        function toAnchor(text) {{
            return text.replace(/[^\\w\\u4e00-\\u9fff-]/g, '-').replace(/-+/g, '-').replace(/^-|-$/g, '').toLowerCase();
        }}
        
        function debounce(fn, delay) {{
            let timer;
            return function(...args) {{
                clearTimeout(timer);
                timer = setTimeout(() => fn.apply(this, args), delay);
            }};
        }}
        
        // 导航高亮
        document.querySelectorAll('.nav-link').forEach(link => {{
            link.addEventListener('click', function(e) {{
                e.preventDefault();
                document.querySelectorAll('.nav-link').forEach(l => l.classList.remove('active'));
                this.classList.add('active');
                
                const sectionId = this.getAttribute('href').substring(1);
                const target = document.getElementById(sectionId);
                if (target) {{
                    scrollToTarget(target);
                }}
            }});
        }});
        
        // 初始化统计图表
        let aiChartsInitialized = false;
        document.addEventListener('DOMContentLoaded', () => {{
            initCharts();
            hljs.highlightAll();
        }});

        function initAiCharts() {{
            if (aiChartsInitialized) return;
            aiChartsInitialized = true;

            // AI 评分雷达图（浅色主题）
            const radarCtx = document.getElementById('chart-ai-scores');
            if (radarCtx && aiScores && Object.keys(aiScores).length > 0) {{
                const dimNames = {{
                    "architecture_design": "架构设计",
                    "modularity": "模块化",
                    "documentation": "文档覆盖",
                    "reusability": "复用性",
                    "maintainability": "可维护性"
                }};
                const labels = Object.keys(aiScores).map(k => dimNames[k] || k);
                const data = Object.values(aiScores).map(v => typeof v === 'object' ? (v.score || 0) : v);
                new Chart(radarCtx, {{
                    type: 'radar',
                    data: {{
                        labels: labels,
                        datasets: [{{
                            data: data,
                            backgroundColor: 'rgba(52, 152, 219, 0.15)',
                            borderColor: '#3498db',
                            borderWidth: 2,
                            pointBackgroundColor: '#3498db',
                            pointRadius: 4,
                        }}]
                    }},
                    options: {{
                        responsive: true,
                        maintainAspectRatio: false,
                        scales: {{
                            r: {{
                                min: 0, max: 10,
                                ticks: {{ stepSize: 2, color: '#7f8c8d', font: {{ size: 10 }}, backdropColor: 'transparent' }},
                                grid: {{ color: '#d0dce8' }},
                                angleLines: {{ color: '#d0dce8' }},
                                pointLabels: {{ color: '#3a4a5c', font: {{ size: 11 }} }}
                            }}
                        }},
                        plugins: {{ legend: {{ display: false }} }}
                    }}
                }});
            }}

            // AI 阶段柱状图
            const domainCtx = document.getElementById('chart-ai-domains');
            if (domainCtx && aiDomainLabels.length > 0) {{
                const barColors = ['rgba(52,152,219,0.8)','rgba(46,204,113,0.8)','rgba(155,89,182,0.8)',
                    'rgba(243,156,18,0.8)','rgba(231,76,60,0.8)','rgba(26,188,156,0.8)',
                    'rgba(52,73,94,0.8)','rgba(241,196,15,0.8)'];
                new Chart(domainCtx, {{
                    type: 'bar',
                    data: {{
                        labels: aiDomainLabels,
                        datasets: [{{
                            data: aiDomainCounts,
                            backgroundColor: aiDomainLabels.map((_, i) => barColors[i % barColors.length]),
                            borderRadius: 5,
                        }}]
                    }},
                    options: {{
                        responsive: true,
                        maintainAspectRatio: false,
                        plugins: {{
                            legend: {{ display: false }},
                            tooltip: {{ callbacks: {{ label: ctx => ` ${{ctx.raw}} items` }} }}
                        }},
                        scales: {{
                            x: {{ ticks: {{ color: '#5a6a7a', font: {{ size: 10 }} }}, grid: {{ display: false }} }},
                            y: {{ ticks: {{ color: '#7f8c8d', stepSize: 2 }}, grid: {{ color: '#e8eef4' }}, beginAtZero: true }}
                        }}
                    }}
                }});
            }}
        }}

        function initCharts() {{
            // 触发类型饼图
            const triggerCtx = document.getElementById('chart-triggers');
            if (triggerCtx && statistics.trigger_distribution) {{
                const labels = Object.keys(statistics.trigger_distribution);
                const data = Object.values(statistics.trigger_distribution);
                
                new Chart(triggerCtx, {{
                    type: 'doughnut',
                    data: {{
                        labels: labels.map(l => l.replace('_', ' ')),
                        datasets: [{{
                            data: data,
                            backgroundColor: ['#3498db', '#2ecc71', '#e74c3c', '#f39c12', '#9b59b6', '#1abc9c'],
                        }}]
                    }},
                    options: {{
                        responsive: true,
                        maintainAspectRatio: false,
                        plugins: {{
                            legend: {{ position: 'right' }}
                        }}
                    }}
                }});
            }}
            
            // 阶段分布柱状图
            const layerCtx = document.getElementById('chart-layers');
            if (layerCtx && statistics.layer_distribution) {{
                const labels = Object.keys(statistics.layer_distribution);
                const data = Object.values(statistics.layer_distribution);
                const colors = ['#3498db', '#2ecc71', '#e67e22', '#9b59b6', '#1abc9c', '#e74c3c'];
                
                new Chart(layerCtx, {{
                    type: 'bar',
                    data: {{
                        labels: labels,
                        datasets: [{{
                            label: '工作流数量',
                            data: data,
                            backgroundColor: colors.slice(0, labels.length),
                        }}]
                    }},
                    options: {{
                        responsive: true,
                        maintainAspectRatio: false,
                        indexAxis: 'y',
                        plugins: {{
                            legend: {{ display: false }}
                        }}
                    }}
                }});
            }}
        }}

        // Mermaid 缩放控制
        let _mermaidScale = 1;
        function mermaidZoom(delta) {{
            _mermaidScale = Math.max(0.2, Math.min(3, _mermaidScale + delta));
            const wrapper = document.getElementById('mermaid-zoom-wrapper');
            if (wrapper) wrapper.style.transform = `scale(${{_mermaidScale}})`;
        }}
        function mermaidZoomReset() {{
            _mermaidScale = 1;
            const wrapper = document.getElementById('mermaid-zoom-wrapper');
            if (wrapper) wrapper.style.transform = 'scale(1)';
        }}

        // 多页签切换
        function switchTab(tabName) {{
            document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
            document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
            const pane = document.getElementById('tab-' + tabName);
            if (pane) pane.classList.add('active');
            const btn = document.querySelector('.tab-btn[data-tab="' + tabName + '"]');
            if (btn) btn.classList.add('active');

            // 切换到 AI tab 时触发 Mermaid 渲染
            if (tabName === 'ai' && typeof mermaid !== 'undefined') {{
                setTimeout(() => {{
                    mermaid.run();
                    initAiCharts();
                }}, 100);
            }}
        }}

        // AI tab 导航跳转
        document.querySelectorAll('.ai-nav-link').forEach(link => {{
            link.addEventListener('click', function(e) {{
                e.preventDefault();
                document.querySelectorAll('.ai-nav-link').forEach(l => l.classList.remove('active'));
                this.classList.add('active');
                const sectionId = this.getAttribute('href').substring(1);
                const target = document.getElementById(sectionId);
                if (target) scrollToTarget(target);
            }});
        }});

        // AI tab 搜索
        const aiSearchInput = document.getElementById('ai-search-input');
        if (aiSearchInput) {{
            aiSearchInput.addEventListener('input', function() {{
                const q = this.value.toLowerCase().trim();
                const results = document.getElementById('ai-search-results');
                if (!q) {{ results.innerHTML = ''; return; }}
                const matches = [];
                document.querySelectorAll('.workflow-card[id^="ai-item-"]').forEach(card => {{
                    const text = card.textContent.toLowerCase();
                    if (text.includes(q)) {{
                        const name = card.querySelector('h5')?.textContent || card.id;
                        matches.push(`<div class="ai-search-result" data-target="${{card.id}}" style="padding:6px 10px;cursor:pointer;border-bottom:1px solid #2c3e6e;color:#e0e0e0;font-size:13px">${{name}}</div>`);
                    }}
                }});
                results.innerHTML = matches.slice(0, 10).join('') || '<div style="padding:6px 10px;color:#a0a0c0;font-size:13px">无匹配结果</div>';
            }});
            document.addEventListener('click', function(e) {{
                const result = e.target.closest('.ai-search-result');
                if (result) {{
                    const targetId = result.getAttribute('data-target');
                    const target = document.getElementById(targetId);
                    if (target) {{
                        const body = target.querySelector('.workflow-card-body');
                        if (body) body.classList.remove('collapsed');
                        scrollToTarget(target);
                        document.getElementById('ai-search-results').innerHTML = '';
                        aiSearchInput.value = '';
                    }}
                }}
            }});
        }}
'''
    
    def _generate_architecture_svg(self, architecture_data: dict) -> str:
        """生成 SVG 架构图"""
        layers = architecture_data.get("layers", [])
        connections = architecture_data.get("connections", [])
        
        if not layers:
            return '<p style="color: #a0a0a0; text-align: center; padding: 40px;">📊 架构图数据未生成</p>'
        
        node_width = 180
        node_height = 70
        layer_gap = 40
        node_gap = 15
        padding = 30
        
        layer_heights = []
        layer_y_positions = []
        total_height = padding * 2
        
        for i, layer in enumerate(layers):
            node_count = len(layer.get("nodes", []))
            layer_height = node_count * (node_height + node_gap) - node_gap + padding * 2
            layer_heights.append(layer_height)
            layer_y_positions.append(total_height)
            total_height += layer_height + layer_gap
        
        max_nodes = max(len(l.get("nodes", [])) for l in layers)
        total_width = max_nodes * (node_width + node_gap) - node_gap + padding * 2 + 150
        
        svg = [f'''<svg class="arch-svg" viewBox="0 0 {total_width} {total_height}" width="{total_width}" height="{total_height}">
    <defs>
        <marker id="arrowhead" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">
            <polygon points="0 0, 10 3.5, 0 7" fill="#3498db"/>
        </marker>
    </defs>''']
        
        node_positions = {}
        
        for layer_idx, layer in enumerate(layers):
            layer_name = layer.get("name", f"层{layer_idx+1}")
            nodes = layer.get("nodes", [])
            layer_y = layer_y_positions[layer_idx]
            
            color_idx = layer_idx % len(self.LAYER_COLORS)
            border_color, bg_color = self.LAYER_COLORS[color_idx]
            
            layer_height = layer_heights[layer_idx]
            
            svg.append(f'''
    <rect x="10" y="{layer_y}" width="{total_width - 20}" height="{layer_height}" 
          class="arch-layer-bg" fill="{bg_color}" stroke="{border_color}" stroke-width="1" stroke-dasharray="5,5" opacity="0.5"/>''')
            
            total_nodes_width = len(nodes) * (node_width + node_gap) - node_gap
            start_x = (total_width - total_nodes_width) / 2
            
            for node_idx, node in enumerate(nodes):
                node_id = node.get("id", f"node-{layer_idx}-{node_idx}")
                label = node.get("label", "未命名")
                description = node.get("description", "")[:30]
                
                node_x = start_x + node_idx * (node_width + node_gap)
                node_y = layer_y + layer_height / 2 - node_height / 2
                
                node_positions[node_id] = {
                    "x": node_x + node_width / 2,
                    "y": node_y,
                    "width": node_width,
                    "height": node_height
                }
                
                onclick = f"highlightConnections('{node_id}', event)"

                svg.append(f'''
    <g class="arch-node" data-node-id="{node_id}" onclick="{onclick}">
        <rect x="{node_x}" y="{node_y}" width="{node_width}" height="{node_height}"
              class="arch-node-bg" fill="{bg_color}" stroke="{border_color}"/>
        <text x="{node_x + node_width/2}" y="{node_y + 28}" class="arch-node-title" text-anchor="middle">{label}</text>
        <text x="{node_x + node_width/2}" y="{node_y + 48}" class="arch-node-desc" text-anchor="middle">{description}</text>
    </g>''')

        for conn in connections:
            source = conn.get("source")
            target = conn.get("target")
            conn_type = conn.get("type", "trigger")

            if source in node_positions and target in node_positions:
                src = node_positions[source]
                tgt = node_positions[target]

                start_x = src["x"] + src["width"] / 2
                start_y = src["y"] + src["height"]
                end_x = tgt["x"]
                end_y = tgt["y"]

                mid_y = (start_y + end_y) / 2

                path = f"M {start_x} {start_y} C {start_x} {mid_y}, {end_x} {mid_y}, {end_x} {end_y}"

                # 根据类型设置样式
                if conn_type == "workflow_call":
                    stroke_color = "#4A90D9"
                    stroke_dasharray = "6,3"
                else:
                    stroke_color = "#999"
                    stroke_dasharray = "none"

                svg.append(f'''
    <path class="arch-connection" data-source="{source}" data-target="{target}" data-type="{conn_type}" d="{path}" stroke="{stroke_color}" stroke-dasharray="{stroke_dasharray}"/>''')

        svg.append('</svg>')

        return '\n'.join(svg)
    
    def _generate_statistics_html(self, statistics: dict) -> str:
        """生成统计概览 HTML"""
        workflow_count = statistics.get("workflow_count", 0)
        job_count = statistics.get("job_count", 0)
        script_count = statistics.get("script_count", 0)
        layer_count = len(statistics.get("layer_distribution", {}))
        
        trigger_labels = {
            "pull_request": "PR 触发",
            "workflow_dispatch": "手动触发",
            "schedule": "定时触发",
            "issue_comment": "评论触发",
            "issues": "Issue 触发",
            "push": "Push 触发"
        }
        
        html = '''
        <div class="stats-grid">
            <div class="stat-card">
                <div class="stat-value">''' + str(workflow_count) + '''</div>
                <div class="stat-label">工作流总数</div>
            </div>
            <div class="stat-card green">
                <div class="stat-value">''' + str(job_count) + '''</div>
                <div class="stat-label">Job 总数</div>
            </div>
            <div class="stat-card orange">
                <div class="stat-value">''' + str(script_count) + '''</div>
                <div class="stat-label">脚本文件</div>
            </div>
            <div class="stat-card purple">
                <div class="stat-value">''' + str(layer_count) + '''</div>
                <div class="stat-label">阶段数量</div>
            </div>
        </div>
        
        <div class="charts-grid">
            <div class="chart-container">
                <h4>📊 触发类型分布</h4>
                <div class="chart-wrapper">
                    <canvas id="chart-triggers"></canvas>
                </div>
            </div>
            <div class="chart-container">
                <h4>📈 阶段工作流分布</h4>
                <div class="chart-wrapper">
                    <canvas id="chart-layers"></canvas>
                </div>
            </div>
        </div>
        '''
        return html
    
    def _render_detail_with_folded_supplement(self, detail_markdown: str) -> str:
        """渲染 detail_markdown；补证段（**补证内容（Tool Use）** 之后）用 <details> 折叠。

        - 无补证标记：直接 _md_to_html
        - 有补证标记：split 出静态详情与补证，静态正常转，补证单独转后包裹 <details>
        - 补证标记本身被 split 移除（不进 HTML），summary 用固定文案
        - 多标记场景：split(...,1) 只切第一处，第 2+ 标记作为粗体行留在折叠体内（不递归折叠）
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

    def _generate_stage_contents(
        self,
        architecture_data: dict,
        workflow_details: dict,
        ci_data_path: str | None = None,
        organized_stage_details: dict | None = None,
    ) -> str:
        """根据架构图层生成各阶段内容。

        优先使用 organized_stage_details（真相源）渲染工作流卡片，
        architecture_data 仅用于确定阶段顺序和名称。
        """
        layers = architecture_data.get("layers", [])
        sections = []

        ci_data = None
        if ci_data_path:
            try:
                with open(ci_data_path, 'r', encoding='utf-8') as f:
                    ci_data = json.load(f)
            except:
                pass

        # 从 organized_stage_details 建立 stage_id -> workflows 映射
        stage_workflows_map: dict = {}
        if organized_stage_details and organized_stage_details.get("stages"):
            for stage in organized_stage_details["stages"]:
                stage_id = stage.get("stage_id", "")
                stage_workflows_map[stage_id] = stage.get("workflows", [])

        import re as _re
        for stage_idx, layer in enumerate(layers, start=1):
            layer_name = layer.get("name", f"阶段{stage_idx}")
            layer_id = layer.get("id") or f"stage-{stage_idx}"
            html_layer_id = f"stage-{stage_idx}"

            workflow_cards = []
            external_system_details = ""

            # 优先从 organized_stage_details 取该阶段的工作流列表
            stage_workflows = stage_workflows_map.get(layer_id, [])

            if stage_workflows:
                for wf_idx, wf in enumerate(stage_workflows, start=1):
                    wf_name = wf.get("workflow_id", "")
                    detail_markdown = wf.get("detail_markdown", "")
                    # 重新编号，统一为 stage_idx.wf_idx
                    if detail_markdown:
                        new_md, n = _re.subn(
                            r'^#{3,4}\s+\d+(?:\.\d+)*\.?\s+',
                            f'### {stage_idx}.{wf_idx} ',
                            detail_markdown,
                            count=1,
                            flags=_re.MULTILINE,
                        )
                        if n == 0:
                            new_md = _re.sub(
                                r'^#{3,4}\s+',
                                f'### {stage_idx}.{wf_idx} ',
                                detail_markdown,
                                count=1,
                                flags=_re.MULTILINE,
                            )
                        detail_markdown = new_md
                    card_html = f'''
            <div class="workflow-card" id="{self._to_anchor(wf_name)}">
                <div class="workflow-card-header">
                    <h4>{stage_idx}.{wf_idx} {wf_name}</h4>
                    <div>
                        <div class="meta">
                            <span class="meta-item toggle-hint">点击展开详情</span>
                        </div>
                    </div>
                </div>
                <div class="workflow-card-body collapsed">
                    {self._render_detail_with_folded_supplement(detail_markdown)}
                </div>
            </div>'''
                    workflow_cards.append(card_html)
            else:
                # 回退：直接从 architecture_data nodes 渲染简单卡片（不做 workflow_details 匹配，避免子串误命中）
                nodes = layer.get("nodes", [])
                for node in nodes:
                    node_label = node.get("label", "")
                    node_desc = node.get("description", "")
                    card_html = f'''
            <div class="workflow-card" id="{self._to_anchor(node_label)}">
                <div class="workflow-card-header">
                    <h4>{node_label}</h4>
                </div>
                <div class="workflow-card-body">
                    <p>{node_desc}</p>
                </div>
            </div>'''
                    workflow_cards.append(card_html)

            if ci_data and self._is_external_system_layer(layer_name):
                external_system_details = self._generate_external_system_details(ci_data)

            section_html = f'''
    <section id="{html_layer_id}" class="section stage-section" data-title="{layer_name}">
        <div class="section-header">
            <h2 class="stage-title">{layer_name}</h2>
            <button class="toggle-btn" data-target="{html_layer_id}-content">展开</button>
        </div>
        <div id="{html_layer_id}-content" class="section-content">
            {''.join(workflow_cards) if workflow_cards else '<p>暂无工作流详情</p>'}
            {external_system_details}
        </div>
    </section>'''
            sections.append(section_html)

        return '\n'.join(sections)

    def _is_external_system_layer(self, layer_name: str) -> bool:
        """判断是否为外部系统集成层

        只有明确的外部系统层才触发，避免"持续集成与测试"等包含"集成"的普通层误命中。
        """
        lowered = layer_name.lower()
        # 精确短语匹配，避免"集成"单字误命中"持续集成与测试"
        exact_phrases = ['外部系统', '外部集成', 'external system', 'jenkins', 'blossom', 'ci系统']
        return any(phrase in lowered for phrase in exact_phrases)
    
    def _generate_external_system_details(self, ci_data: dict) -> str:
        """生成外部系统详细信息"""
        from collections import defaultdict
        
        details = []
        
        jenkins_pipelines = ci_data.get('jenkins_pipelines', [])
        if jenkins_pipelines:
            details.append('<div class="external-system-info" style="margin-top: 20px; padding: 15px; background: #f8f9fa; border-radius: 8px;">')
            details.append('<h4 style="margin-bottom: 10px;">Jenkins Pipeline 文件</h4>')
            details.append('<ul style="margin-left: 20px; line-height: 1.8;">')
            for jp in jenkins_pipelines[:15]:
                jp_path = jp.get('path', jp.get('name', str(jp))) if isinstance(jp, dict) else str(jp)
                shared_libs = jp.get('shared_libraries', []) if isinstance(jp, dict) else []
                lib_info = f' <span style="color: #666; font-size: 0.9em;">(共享库: {len(shared_libs)})</span>' if shared_libs else ''
                details.append(f'<li><code>{jp_path}</code>{lib_info}</li>')
            if len(jenkins_pipelines) > 15:
                details.append(f'<li><em>... 共 {len(jenkins_pipelines)} 个文件</em></li>')
            details.append('</ul>')
        
        external_ci_scripts = ci_data.get('external_ci_scripts', [])
        if external_ci_scripts:
            scripts_by_dir = defaultdict(list)
            for script in external_ci_scripts:
                script_path = script.get('path', script.get('name', str(script))) if isinstance(script, dict) else str(script)
                dir_name = str(Path(script_path).parent).replace('\\', '/')
                script_name = Path(script_path).name
                indicator = script.get('indicator', '') if isinstance(script, dict) else ''
                scripts_by_dir[dir_name].append((script_name, indicator))
            
            if not details:
                details.append('<div class="external-system-info" style="margin-top: 20px; padding: 15px; background: #f8f9fa; border-radius: 8px;">')
            
            details.append('<h4 style="margin-bottom: 10px;">外部 CI 脚本</h4>')
            details.append('<ul style="margin-left: 20px; line-height: 1.8;">')
            for dir_name, scripts in list(scripts_by_dir.items())[:10]:
                script_count = len(scripts)
                scripts_preview = ', '.join([s[0] for s in scripts[:3]])
                if script_count > 3:
                    scripts_preview += f'... (+{script_count - 3})'
                details.append(f'<li><strong>{dir_name}/</strong> ({script_count} 个脚本): {scripts_preview}</li>')
            if len(scripts_by_dir) > 10:
                details.append(f'<li><em>... 共 {len(scripts_by_dir)} 个目录</em></li>')
            details.append('</ul>')
        
        if details:
            details.append('</div>')
        
        return '\n'.join(details)
    
    def _generate_scripts_html(self, scripts_section: str) -> str:
        """生成脚本目录索引 HTML（带折叠功能）"""
        if not scripts_section:
            return '<p>暂无脚本信息</p>'
        
        html = self._md_to_html(scripts_section.replace('## 脚本目录索引', '').strip())
        html = self._add_scripts_collapsible(html)
        
        return html
    
    def _add_scripts_collapsible(self, html: str) -> str:
        """为脚本目录添加折叠功能"""
        pattern = r'(<h3>其他脚本目录</h3>\s*<ul>)'
        match = re.search(pattern, html)
        if not match:
            return html
        
        list_start = match.end() - 4
        list_end = html.find('</ul>', list_start)
        if list_end == -1:
            return html
        
        list_content = html[list_start:list_end + 5]
        items = re.findall(r'<li>(.*?)</li>', list_content, re.DOTALL)
        if len(items) <= 10:
            return html
        
        visible_items = items[:10]
        hidden_items = items[10:]
        
        visible_html = ''.join(f'<li>{item}</li>' for item in visible_items)
        hidden_html = ''.join(f'<li>{item}</li>' for item in hidden_items)
        
        collapsible_html = f'''<h3>其他脚本目录</h3>
<ul>{visible_html}</ul>
<details class="script-details">
<summary class="script-summary">📁 显示更多目录 ({len(hidden_items)} 个)</summary>
<div class="script-content">
<ul>{hidden_html}</ul>
</div>
</details>'''
        
        result = html[:match.start()] + collapsible_html + html[list_end + 5:]
        
        return result
    
    def _md_to_html(self, md_content: str) -> str:
        """将 Markdown 内容转为 HTML"""
        if not md_content:
            return ""
        
        html = md_content
        
        html = re.sub(r'```json\s*<!--[\s\S]*?ARCHITECTURE_JSON[\s\S]*?-->\s*```', '', html)
        html = re.sub(r'<!--[\s\S]*?ARCHITECTURE_JSON[\s\S]*?ARCHITECTURE_JSON\s*-->', '', html)
        html = re.sub(r'\*\*检查清单\*\*.*?(?=\n\n|\n##|\Z)', '', html, flags=re.DOTALL)
        html = re.sub(r'<strong>检查清单</strong>[\s\S]*?</ul>\s*', '', html)
        html = re.sub(r'<pre><code[^>]*>\s*</code></pre>', '', html)
        
        code_blocks = []
        code_pattern = r'```([^\n`]*)?\n(.*?)```'
        
        def replace_code(match):
            lang = match.group(1) or 'plaintext'
            code = self._escape_html(match.group(2))
            idx = len(code_blocks)
            code_blocks.append((lang, code))
            return f'__CODE_BLOCK_{idx}__'
        
        html = re.sub(code_pattern, replace_code, html, flags=re.DOTALL)
        html = re.sub(r'`([^`]+)`', lambda m: f'<code>{self._escape_html(m.group(1))}</code>', html)
        
        lines = html.split('\n')
        result_lines = []
        in_table = False
        
        for line in lines:
            if line.startswith('|') and '|' in line[1:]:
                if not in_table:
                    result_lines.append('<table>')
                    in_table = True
                
                if re.match(r'^\|[\s\-:|]+\|$', line):
                    continue
                
                cells = [c.strip() for c in line.split('|')[1:-1]]
                if cells:
                    cell_tag = 'th' if result_lines[-1] == '<table>' else 'td'
                    row = '<tr>' + ''.join(f'<{cell_tag}>{c}</{cell_tag}>' for c in cells) + '</tr>'
                    result_lines.append(row)
            else:
                if in_table:
                    result_lines.append('</table>')
                    in_table = False
                result_lines.append(line)
        
        if in_table:
            result_lines.append('</table>')
        
        html = '\n'.join(result_lines)
        
        html = re.sub(r'^####\s+(.+)$', r'\n<h4>\1</h4>\n', html, flags=re.MULTILINE)
        html = re.sub(r'^###\s+(.+)$', r'\n<h3>\1</h3>\n', html, flags=re.MULTILINE)
        html = re.sub(r'^##\s+(.+)$', r'<h2>\1</h2>', html, flags=re.MULTILINE)
        
        html = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', html)
        html = re.sub(r'\*(.+?)\*', r'<em>\1</em>', html)

        # 在小标题前添加换行（用于间距），但保持冒号和内容在正确位置
        # 1. 先在小标题前添加 <br>（如果前面有内容）
        html = re.sub(
            r'([^\n])\n(<strong>(?:目的|包含的Job|触发条件|执行步骤|依赖关系|关键步骤|输入参数|输出结果)</strong>)',
            r'\1<br>\n<br>\n\2',
            html
        )
        # 2. 只在冒号后是换行时才添加<br>
        html = re.sub(
            r'<strong>(目的|包含的Job|触发条件|执行步骤|依赖关系|关键步骤|输入参数|输出结果)</strong>(\（[^)]*?\）)?:\n',
            r'<strong>\1</strong>\2:<br>\n',
            html
        )
        
        lines = html.split('\n')
        result = []
        list_type = None
        list_buffer = []
        
        def flush_list():
            nonlocal list_type, list_buffer, result
            if list_type and list_buffer:
                tag = '<ol>' if list_type == 'ol' else '<ul>'
                close_tag = '</ol>' if list_type == 'ol' else '</ul>'
                result.append(tag)
                result.extend(list_buffer)
                result.append(close_tag)
                list_buffer = []
                list_type = None
        
        i = 0
        while i < len(lines):
            line = lines[i]
            
            if re.match(r'^\s*[-*]\s+', line):
                if list_type == 'ul':
                    list_buffer.append('<li>' + line.lstrip('-* ').strip() + '</li>')
                else:
                    flush_list()
                    list_type = 'ul'
                    list_buffer.append('<li>' + line.lstrip('-* ').strip() + '</li>')
                i += 1
            elif re.match(r'^\s*\d+\.\s+', line):
                num_match = re.match(r'^\s*(\d+)\.\s+', line)
                num = num_match.group(1) if num_match else '1'
                if list_type == 'ol':
                    list_buffer.append(f'<li value="{num}">' + re.sub(r'^\s*\d+\.\s+', '', line) + '</li>')
                else:
                    flush_list()
                    list_type = 'ol'
                    list_buffer.append(f'<li value="{num}">' + re.sub(r'^\s*\d+\.\s+', '', line) + '</li>')
                i += 1
            elif re.match(r'^\s*$', line):
                if list_type and list_buffer:
                    next_idx = i + 1
                    if next_idx < len(lines):
                        next_line = lines[next_idx]
                        if not (re.match(r'^\s*[-*]\s+', next_line) or re.match(r'^\s*\d+\.\s+', next_line)):
                            flush_list()
                            result.append(line)
                    else:
                        flush_list()
                else:
                    result.append(line)
                i += 1
            else:
                flush_list()
                result.append(line)
                i += 1
        
        flush_list()
        
        html = '\n'.join(result)
        html = re.sub(r'^---$', '<hr>', html, flags=re.MULTILINE)
        html = re.sub(r'\n{3,}', '\n\n', html)
        
        for idx, (lang, code) in enumerate(code_blocks):
            html = html.replace(f'__CODE_BLOCK_{idx}__', f'<pre><code class="language-{lang}">{code}</code></pre>')
        
        html = re.sub(r'<pre><code[^>]*>\s*</code></pre>', '', html)
        
        return html
    
    def _escape_html(self, text: str) -> str:
        """转义 HTML 特殊字符"""
        return (text
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&#39;'))
    
    def _open_browser(self, html_path: Path):
        import webbrowser
        import urllib.parse
        
        try:
            url = f"file:///{urllib.parse.quote(str(html_path.absolute()))}"
            webbrowser.open(url)
            print(f"  已在浏览器中打开报告")
        except Exception as e:
            print(f"  无法自动打开浏览器: {e}")
    
    def _generate_review_summary(
        self, 
        review_result: dict | None, 
        review_issues: list,
        retry_count: int
    ) -> str:
        """生成验证结果摘要，添加到附录开头"""
        
        if not review_result:
            return ""
        
        lines = ["## 报告验证记录\n"]
        
        status = review_result.get("status", "unknown")
        status_text = {
            "passed": "✅ 验证通过",
            "corrected": "✅ 小错误已自动修正",
            "critical": "🔴 存在重大问题",
            "incomplete": "🟡 内容已补充完善",
            "max_retry": "⚠️ 重试次数用尽",
        }
        
        lines.append(f"**验证状态**: {status_text.get(status, status)}")
        lines.append(f"**重试次数**: {retry_count}")
        
        if review_issues:
            lines.append("\n**发现问题**:")
            for i, issue in enumerate(review_issues[:10], 1):
                severity = issue.get("severity", "unknown")
                msg = issue.get("message", "未知问题")
                
                icon = {
                    "minor": "🔹",
                    "critical": "🔴",
                    "incomplete": "🟡",
                }.get(severity, "•")
                
                workflow = issue.get("workflow")
                if workflow:
                    lines.append(f"{i}. {icon} **{workflow}**: {msg}")
                else:
                    lines.append(f"{i}. {icon} {msg}")
            
            if len(review_issues) > 10:
                lines.append(f"\n... 还有 {len(review_issues) - 10} 个问题")
        
        lines.append("\n---\n")
        
        return "\n".join(lines)
