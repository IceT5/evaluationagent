"""报告验证 Agent - 检视 CI/CD 报告的准确性和完整性（通用化实现）"""
import re
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Dict, List, Set, Any, Tuple
from evaluator.utils import parallel_execute
from evaluator.llm import LLMClient
from evaluator.llm.client import (
    LLMRetryableError,
    LLMFatalError,
    get_max_retries,
    get_retry_base_delay,
)
from .base_agent import BaseAgent, AgentMeta


@dataclass
class GroundTruth:
    """从 ci_data.json 提取的真实数据"""
    workflows: Set[str] = field(default_factory=set)
    jobs: Dict[str, Set[str]] = field(default_factory=dict)
    triggers: Dict[str, Set[str]] = field(default_factory=dict)
    scripts: Set[str] = field(default_factory=set)
    actions: Set[str] = field(default_factory=set)
    total_steps: int = 0
    valid_triggers: Set[str] = field(default_factory=set)  # 项目实际使用的所有触发类型
    jobs_with_steps_count: int = 0  # 有 inline 步骤的 Job 数（排除纯 reusable workflow 调用）


@dataclass
class ClaimedEntities:
    """从报告中提取的声称数据"""
    workflows: Set[str] = field(default_factory=set)
    jobs: Dict[str, Set[str]] = field(default_factory=dict)
    triggers: Dict[str, Set[str]] = field(default_factory=dict)
    scripts: Set[str] = field(default_factory=set)
    actions: Set[str] = field(default_factory=set)


# 配置常量

try:
    from evaluator.config import config
    HAS_CONFIG = True
except ImportError:
    HAS_CONFIG = False
    config = None

def _get_llm_workers() -> int:
    return config.max_llm_workers if config and HAS_CONFIG else 4

def _get_llm_timeout() -> int:
    return config.llm_call_timeout if config and HAS_CONFIG else 60

class ReviewerAgent(BaseAgent):
    """报告验证 Agent - 确保报告准确且完整"""

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="ReviewerAgent",
            description="验证报告的准确性和完整性，支持 CICD + AI 双重检查",
            category="analysis",
            inputs=["project_path"],  # cicd_analysis/cicd_report_md/ai_* 均为可选，run() 内部已做条件判断
            outputs=["review_result", "review_issues", "corrected_report",
                     "cicd_review_result", "ai_review_result"],
            dependencies=["CICDAgent", "AIAgent"],
        )

    def __init__(self, llm: Optional[LLMClient] = None):
        super().__init__()
        self.llm = llm
    
    # 常见非 Job 关键词（用于过滤）
    NON_JOB_KEYWORDS = {
        'the', 'and', 'for', 'use', 'using', 'with', 'this', 'that', 'from', 'into',
        'run', 'runs', 'running', 'start', 'starts', 'started', 'starting',
        'end', 'ends', 'ending', 'finished', 'finish', 'completes', 'complete', 'completed',
        'check', 'checks', 'checking', 'create', 'creates', 'created', 'creating',
        'build', 'builds', 'building', 'built', 'install', 'installs', 'installed',
        'setup', 'setups', 'configured', 'configure', 'configures',
        'clone', 'clones', 'cloned', 'checkout', 'checkouts', 'fetches', 'fetch',
        'upload', 'uploads', 'uploaded', 'download', 'downloads', 'downloaded',
        'generate', 'generates', 'generated', 'output', 'outputs', 'input', 'inputs',
        'error', 'errors', 'warning', 'warnings', 'success', 'failure', 'fail', 'failed',
        'info', 'information', 'debug', 'verbose', 'trace', 'silent',
        'action', 'actions', 'workflow', 'workflows', 'job', 'jobs', 'step', 'steps',
        'trigger', 'triggers', 'triggered', 'dispatch', 'dispatched',
        'schedule', 'scheduled', 'cron', 'manual', 'manually',
        'github', 'secrets', 'token', 'tokens', 'credentials',
        'name', 'type', 'types', 'path', 'file', 'files', 'directory', 'directories',
        'folder', 'folders', 'dir', 'dirs', 'root', 'base',
        'config', 'configuration', 'settings', 'options', 'option', 'arguments', 'args',
        'version', 'versions', 'tag', 'tags', 'branch', 'branches',
        'yes', 'no', 'true', 'false', 'null', 'none', 'default', 'custom', 'customize',
        'test', 'tests', 'testing', 'suite', 'suites', 'unit', 'integration', 'e2e',
        'main', 'master', 'develop', 'developing', 'feature', 'features',
        'release', 'releases', 'published', 'publish', 'deploy', 'deployment',
        'python', 'node', 'npm', 'pip', 'conda', 'apt', 'yum', 'brew',
        'linux', 'macos', 'windows', 'ubuntu', 'centos',
        'gh', 'cli', 'command', 'commands', 'script', 'scripts',
    }
    
    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        cicd_analysis = state.get("cicd_analysis") or {}
        project_path = state.get("project_path") or ""
        errors = state.get("errors", [])
        section_assignment_result = state.get("section_assignment_result") or {}

        has_cicd = bool(state.get("cicd_report_md"))
        has_ai = bool(state.get("ai_report_md"))

        print(f"\n{'='*50}")
        print("  报告验证")
        print(f"{'='*50}")
        print(f"  检查范围: CICD={'是' if has_cicd else '否'}, AI={'是' if has_ai else '否'}")

        # ========== CICD 审查（现有逻辑） ==========
        cicd_result = {}
        if has_cicd:
            cicd_result = self._run_cicd_review(state, cicd_analysis, project_path, errors, section_assignment_result)
        else:
            cicd_result = {
                "review_result": {"status": "skipped", "decision": "pass"},
                "review_issues": [],
                "review_metrics": {},
                "prev_review_issue_signature": "",
                "review_retry_count": state.get("review_retry_count", 0),
            }

        cicd_review_result = self._extract_cicd_review_result(cicd_result, state)

        # ========== AI 审查（新增） ==========
        ai_review_result = None
        if has_ai:
            print("\n--- AI 报告审查 ---")
            ai_review_result = self._review_ai_report(state)

        # ========== 合并结果 ==========
        merged_review_result = self._merge_review_results(
            cicd_result.get("review_result"), cicd_review_result, ai_review_result
        )

        ai_issues = ai_review_result.get("issues", []) if ai_review_result else []
        all_issues = cicd_result.get("review_issues", []) + ai_issues

        fixed_ai_report = ai_review_result.get("fixed_ai_report_md") if ai_review_result else None

        print(f"\n{'='*50}")
        print(f"  验证结果: {merged_review_result.get('status', 'unknown')}")
        if ai_review_result:
            print(f"  AI 审查: {ai_review_result.get('status', 'unknown')}, needs_retry={ai_review_result.get('needs_retry')}")
        print(f"{'='*50}")

        result = {
            **cicd_result,
            "review_result": merged_review_result,
            "review_issues": all_issues,
            "cicd_review_result": cicd_review_result,
            "ai_review_result": ai_review_result,
        }
        if fixed_ai_report:
            result["ai_report_md"] = fixed_ai_report

        return {**state, **result}

    def _run_cicd_review(
        self,
        state: Dict[str, Any],
        cicd_analysis: dict,
        project_path: str,
        errors: list,
        section_assignment_result: dict,
    ) -> dict:
        """CICD 报告审查（原 run() 的核心逻辑，不改动）"""
        storage_dir = state.get("storage_dir") or ""

        ci_data_path = cicd_analysis.get("ci_data_path")
        if not ci_data_path:
            base = Path(storage_dir) if storage_dir else Path(project_path)
            cicd_path = base / "cicd" / "ci_data.json"
            ci_data_path = str(cicd_path) if cicd_path.exists() else str(base / "ci_data.json")

        # 优先从 state 取 cicd_report_md（由 ReportGenerationAgent 设置，路径最可靠）
        report_path = state.get("cicd_report_md") or cicd_analysis.get("report_path")
        if not report_path:
            base = Path(storage_dir) if storage_dir else Path(project_path)
            cicd_path = base / "cicd" / "CI_ARCHITECTURE.md"
            report_path = str(cicd_path) if cicd_path.exists() else str(base / "CI_ARCHITECTURE.md")

        arch_json_path = cicd_analysis.get("architecture_json_path")
        if not arch_json_path:
            base = Path(storage_dir) if storage_dir else Path(project_path)
            cicd_path = base / "cicd" / "architecture.json"
            arch_json_path = str(cicd_path) if cicd_path.exists() else str(base / "architecture.json")

        if not Path(report_path).exists():
            print(f"  ⚠️ 未找到报告文件: {report_path}")
            return {
                "review_result": {"status": "error", "message": "报告文件不存在"},
                "review_issues": [],
                "errors": errors + ["报告文件不存在"],
            }

        try:
            print("\n[CICD 1/6] 加载数据...")
            ci_data = self._load_ci_data(ci_data_path)
            report = self._load_report(report_path)

            if not ci_data:
                return {
                    "review_result": {"status": "error", "message": "无法加载 CI 数据"},
                    "review_issues": [],
                    "errors": errors + ["CI 数据加载失败"],
                }

            print(f"  工作流数: {len(ci_data.get('workflows', {}))}")
            print(f"  脚本数: {len(ci_data.get('scripts', []))}")

            print("\n[CICD 2/6] 构建真实数据集合...")
            ground_truth = self._build_ground_truth(ci_data)
            print(f"  真实工作流: {len(ground_truth.workflows)}")
            print(f"  真实 Job: {sum(len(j) for j in ground_truth.jobs.values())}")

            valid_triggers = self._extract_valid_triggers(ci_data)
            print(f"  触发类型: {', '.join(sorted(valid_triggers))}")

            print("\n[CICD 3/6] 提取报告中的实体...")
            claimed = self._extract_claimed(report, ground_truth, ci_data, section_assignment_result)
            print(f"  声称工作流: {len(claimed.workflows)}")
            print(f"  声称 Job: {sum(len(j) for j in claimed.jobs.values())}")

            print("\n[CICD 4/7] 双向验证...")
            workflow_index_map = self._build_assignment_workflow_index_map(section_assignment_result or {})
            accuracy_issues = self._bidirectional_validate(ground_truth, claimed, report, workflow_index_map)
            print(f"  发现 {len(accuracy_issues)} 个准确性问题")

            print("\n[CICD 5/7] 完整性检查...")
            completeness_issues = self._validate_completeness(report, ground_truth, claimed, section_assignment_result)
            print(f"  发现 {len(completeness_issues)} 个完整性问题")

            print("\n[CICD 6/7] 验证 Markdown 结构...")
            markdown_issues = self._validate_markdown_structure(report, ground_truth, section_assignment_result)
            print(f"  发现 {len(markdown_issues)} 个结构问题")

            print("\n[CICD 7/7] 策略决策...")
            all_issues = accuracy_issues + completeness_issues + markdown_issues

            result = self._classify_and_process(
                all_issues, ground_truth, claimed, state.get("review_retry_count", 0), state
            )
            return result

        except Exception as e:
            print(f"  ❌ CICD 验证过程出错: {e}")
            import traceback
            traceback.print_exc()
            return {
                "review_result": {"status": "error", "message": str(e)},
                "review_issues": [],
                "errors": errors + [f"验证过程出错: {str(e)}"],
            }
    
    def _load_ci_data(self, path: str) -> dict:
        """加载 CI 数据"""
        try:
            if Path(path).exists():
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            print(f"  ⚠️ 加载 CI 数据失败: {e}")
        return {}
    
    def _load_report(self, path: str) -> str:
        """加载报告内容"""
        try:
            return Path(path).read_text(encoding="utf-8")
        except Exception as e:
            print(f"  ⚠️ 加载报告失败: {e}")
        return ""
    
    def _load_architecture(self, path: str) -> dict:
        """加载架构图数据"""
        try:
            if Path(path).exists():
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            print(f"  ⚠️ 加载架构图失败: {e}")
        return {}
    
    def _build_ground_truth(self, ci_data: dict) -> GroundTruth:
        """从 ci_data.json 构建真实实体集合"""
        
        workflows = set(ci_data.get("workflows", {}).keys())
        
        jobs = {}
        triggers = {}
        for wf_name, wf_data in ci_data.get("workflows", {}).items():
            jobs[wf_name] = set(wf_data.get("jobs", {}).keys())
            triggers[wf_name] = set(wf_data.get("triggers", []))
        
        scripts = set()
        for script in ci_data.get("scripts", []):
            path = script.get("path", "")
            if path:
                scripts.add(path)
        
        actions = set()
        total_steps = 0
        jobs_with_steps_count = 0
        for wf_data in ci_data.get("workflows", {}).values():
            for job_data in wf_data.get("jobs", {}).values():
                steps = job_data.get("steps", [])
                total_steps += len(steps)
                if steps:
                    jobs_with_steps_count += 1
                for step in steps:
                    uses = step.get("uses", "")
                    if uses and "@" in uses:
                        action = uses.split("@")[0]
                        actions.add(action)
        
        # 收集项目所有触发类型（用于过滤误提取）
        all_trigger_types: Set[str] = set()
        for wf_data in ci_data.get("workflows", {}).values():
            for t in wf_data.get("triggers", []):
                all_trigger_types.add(t.lower())

        return GroundTruth(
            workflows=workflows,
            jobs=jobs,
            triggers=triggers,
            scripts=scripts,
            actions=actions,
            total_steps=total_steps,
            valid_triggers=all_trigger_types,
            jobs_with_steps_count=jobs_with_steps_count,
        )
    
    def _extract_valid_triggers(self, ci_data: Dict) -> Set[str]:
        """从 ci_data 中提取项目实际使用的触发类型"""
        triggers = set()
        for wf_data in ci_data.get("workflows", {}).values():
            triggers.update(wf_data.get("triggers", []))
        return triggers
    
    def _count_workflows_by_regex(self, report: str) -> int:
        """用正则统计工作流详细描述数量"""
        pattern = r'####\s+\d+\.\d+\s+[\w-]+\.yml'
        return len(re.findall(pattern, report))
    
    def _count_job_rows_by_regex(self, report: str) -> int:
        """用正则统计报告中 Job 表格的数据行数（即实际列出的 Job 总数）"""
        pattern = r'^\| *\d+ *\|'
        return len(re.findall(pattern, report, re.MULTILINE))
    
    def _count_step_details_by_regex(self, report: str) -> int:
        """用正则统计步骤详情数量"""
        pattern = r'步骤\d+:'
        return len(re.findall(pattern, report))


    def _extract_workflow_names_by_regex(self, report: str) -> Set[str]:
        """用正则提取工作流名称列表"""
        pattern = r'####\s+\d+\.\d+\s+([\w.-]+\.ya?ml)'
        return set(re.findall(pattern, report))
    
    def _extract_claimed(self, report: str, ground_truth: GroundTruth, ci_data: Dict, section_assignment_result: Optional[Dict[str, Any]] = None) -> ClaimedEntities:
        """从报告中提取声称的实体（使用正则统计，不依赖 LLM）"""
        
        # 动态获取项目实际使用的触发类型
        valid_triggers = self._extract_valid_triggers(ci_data)
        
        claimed_workflows = self._extract_workflow_names_by_regex(report)
        assignment_sections = self._build_assignment_workflow_sections(section_assignment_result or {})
        if assignment_sections:
            claimed_workflows = set(assignment_sections.keys())
        
        if not claimed_workflows:
            for wf in ground_truth.workflows:
                if wf in report:
                    claimed_workflows.add(wf)
        
        claimed_triggers = {}
        workflow_data_map = self._build_assignment_workflow_data_map(section_assignment_result or {})
        for wf in claimed_workflows:
            wf_triggers = set()
            if wf in workflow_data_map:
                wf_triggers.update(workflow_data_map[wf].get("triggers", []))
            
            yaml_blocks = self._extract_yaml_blocks_for_workflow(report, wf)
            for yaml_content in yaml_blocks:
                for trigger in valid_triggers:
                    pattern = rf'^\s*{re.escape(trigger)}\s*:'
                    if re.search(pattern, yaml_content, re.MULTILINE):
                        wf_triggers.add(trigger)
            
            wf_section = assignment_sections.get(wf) or self._extract_workflow_section(report, wf)
            for trigger in valid_triggers:
                pattern = rf'^###\s+{re.escape(trigger)}(\s*\(|\s*$)'
                if re.search(pattern, wf_section, re.MULTILINE):
                    wf_triggers.add(trigger)
            
            claimed_triggers[wf] = wf_triggers
        
        claimed_jobs = {}
        for wf in claimed_workflows:
            section = assignment_sections.get(wf) or self._extract_workflow_section(report, wf)
            known_jobs = ground_truth.jobs.get(wf, set())
            claimed_jobs[wf] = self._extract_jobs_by_code(section, known_jobs)
        
        claimed_scripts = set()
        script_patterns = [
            r'[\w./\\-]+\.py\b',
            r'[\w./\\-]+\.sh\b',
            r'[\w./\\-]+\.bash\b',
        ]
        for pattern in script_patterns:
            claimed_scripts.update(re.findall(pattern, report))
        
        claimed_actions = set()
        potential_actions = re.findall(r'\b[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+\b', report)
        for a in potential_actions:
            if not any(x in a.lower() for x in ['http', 'https', 'www', 'file:', 'path:', 'url:']):
                claimed_actions.add(a)
        
        return ClaimedEntities(
            workflows=claimed_workflows,
            jobs=claimed_jobs,
            triggers=claimed_triggers,
            scripts=claimed_scripts,
            actions=claimed_actions
        )

    def _build_assignment_workflow_sections(self, section_assignment_result: Dict[str, Any]) -> Dict[str, str]:
        sections: Dict[str, str] = {}
        for assignment in section_assignment_result.get("workflow_assignments", []) or []:
            workflow_id = assignment.get("workflow_id", "")
            detail_markdown = assignment.get("detail_markdown", "")
            if workflow_id and detail_markdown:
                sections[workflow_id] = detail_markdown
        return sections

    def _build_assignment_workflow_data_map(self, section_assignment_result: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        workflow_map: Dict[str, Dict[str, Any]] = {}
        for assignment in section_assignment_result.get("workflow_assignments", []) or []:
            workflow_id = assignment.get("workflow_id", "")
            if workflow_id:
                workflow_map[workflow_id] = assignment.get("workflow_data", {}) or {}
        return workflow_map

    def _build_assignment_workflow_index_map(self, section_assignment_result: Dict[str, Any]) -> Dict[str, int]:
        workflow_index_map: Dict[str, int] = {}
        for index, assignment in enumerate(section_assignment_result.get("workflow_assignments", []) or []):
            workflow_id = assignment.get("workflow_id", "")
            if workflow_id:
                workflow_index_map[workflow_id] = index
        return workflow_index_map
    
    def _extract_jobs_smart(
        self, 
        report: str, 
        claimed_workflows: Set[str],
        ground_truth: GroundTruth
    ) -> Dict[str, Set[str]]:
        """智能提取 Job 名称（LLM 辅助 + 代码兜底）"""
        
        claimed_jobs = {}
        
        # 按工作流切分报告
        workflow_sections = {}
        for wf in claimed_workflows:
            section = self._extract_workflow_section(report, wf)
            if section:
                workflow_sections[wf] = section
        
        if not workflow_sections:
            return claimed_jobs
        
        # 如果没有 LLM，使用代码提取兜底
        if not self.llm:
            print("  ⚠️ 未配置 LLM，使用代码提取 Job")
            for wf, section in workflow_sections.items():
                known_jobs = ground_truth.jobs.get(wf, set())
                claimed_jobs[wf] = self._extract_jobs_by_code(section, known_jobs, ground_truth.valid_triggers)
            return claimed_jobs
        
        # 并发 LLM 提取（使用统一并发工具）
        max_workers = _get_llm_workers()
        print(f"  使用 LLM 提取 Job（并发数: {max_workers}）...")
        
        # 创建任务列表（保留重试和降级逻辑）
        def create_extract_task(wf_name: str):
            def task():
                try:
                    section = workflow_sections.get(wf_name, "")
                    known_jobs = ground_truth.jobs.get(wf_name, set())
                    # 调用_extract_jobs_with_llm（内部有重试机制）
                    jobs = self._extract_jobs_with_llm(section, wf_name, known_jobs)
                    return (wf_name, jobs, None)
                except Exception as e:
                    # 重试全部失败后，降级到代码提取
                    section = workflow_sections.get(wf_name, "")
                    known_jobs = ground_truth.jobs.get(wf_name, set())
                    jobs = self._extract_jobs_by_code(section, known_jobs, ground_truth.valid_triggers)
                    return (wf_name, jobs, str(e))
            return task
        
        tasks = [create_extract_task(wf) for wf in workflow_sections.keys()]
        
        try:
            # 使用统一并发工具执行（自动关联LangSmith trace）
            results = parallel_execute(tasks, max_concurrent=max_workers)
            
            # 处理结果
            for wf_name, jobs, error in results:
                claimed_jobs[wf_name] = jobs
                if error:
                    print(f"    ✗ {wf_name}: {error}（已降级）")
                else:
                    print(f"    ✓ {wf_name}: {len(jobs)} jobs")
        except Exception as e:
            print(f"  ⚠️ 并发提取失败: {e}，使用代码提取")
            for wf, section in workflow_sections.items():
                known_jobs = ground_truth.jobs.get(wf, set())
                claimed_jobs[wf] = self._extract_jobs_by_code(section, known_jobs, ground_truth.valid_triggers)
        
        return claimed_jobs
    
    def _extract_workflow_section(
        self, 
        report: str, 
        wf_name: str, 
        max_length: Optional[int] = None
    ) -> str:
        """提取单个工作流的上下文（限制长度）"""
        if max_length is None:
            max_length = config.max_section_length if config and HAS_CONFIG else 3000
        
        # 找到工作流名称的所有位置
        pattern = re.escape(wf_name)
        matches = list(re.finditer(pattern, report))
        
        if not matches:
            return ""
        
        # 策略1：找到 "#### X.X wf_name" 或 "### wf_name" 格式的标题位置
        title_pattern = rf'(?:####\s+\d+\.\d+\s+|###\s+){re.escape(wf_name)}'
        title_match = re.search(title_pattern, report)
        
        if title_match:
            start = title_match.start()
            # 找到下一个同级或更高级标题
            next_title = re.search(r'\n(?:####\s+\d+\.\d+|###|##\s+)', report[start+10:])
            if next_title:
                end = start + 10 + next_title.start()
            else:
                end = len(report)
            
            section = report[start:end]
        else:
            # 策略2：取最长匹配位置附近的内容
            best_match = max(matches, key=lambda m: m.end() - m.start())
            start = max(0, best_match.start() - 200)
            end = min(len(report), best_match.end() + max_length)
            section = report[start:end]
        
        # 限制长度
        if len(section) > max_length:
            section = section[:max_length]
        
        return section
    
    def _get_wf_context(self, report: str, wf_name: str) -> str:
        """获取工作流的上下文（短版本，用于触发条件提取）"""
        return self._extract_workflow_section(report, wf_name, max_length=1500)
    
    def _extract_yaml_blocks_for_workflow(self, report: str, wf_name: str) -> List[str]:
        """提取工作流相关的 YAML 代码块"""
        blocks = []
        
        # 找到工作流标题位置
        title_pattern = rf'(?:####\s+\d+\.\d+\s+|###\s+){re.escape(wf_name)}'
        title_match = re.search(title_pattern, report)
        
        if not title_match:
            return blocks
        
        # 获取工作流段落（从标题到下一个标题）
        start = title_match.start()
        next_title = re.search(r'\n(?:####\s+\d+\.\d+|###|##\s+)', report[start+10:])
        end = start + 10 + next_title.start() if next_title else len(report)
        section = report[start:end]
        
        # 在段落中提取所有 YAML 代码块
        yaml_pattern = r'```yaml\s*\n(.*?)```'
        for match in re.finditer(yaml_pattern, section, re.DOTALL):
            yaml_content = match.group(1)
            blocks.append(yaml_content)
        
        return blocks
    
    def _extract_jobs_with_llm(
        self, 
        section: str, 
        wf_name: str, 
        known_jobs: Set[str]
    ) -> Set[str]:
        """使用 LLM 从单个工作流段落中提取 Job 名称（带重试）"""
        
        if not section:
            return known_jobs
        
        if self.llm is None:
            return known_jobs
        
        prompt = f"""从以下关于工作流 '{wf_name}' 的描述中，提取所有提及的 Job 名称。

该工作流的实际 Job 名称（供参考）：{list(known_jobs) if known_jobs else '未知'}

内容：
{section}

要求：
1. 提取所有在内容中明确提及的 Job 名称
2. Job 名称通常是英文单词，可能包含下划线或连字符
3. 只输出 Job 名称，每行一个，不要其他内容
4. 如果没有找到任何 Job，输出 "无"

输出："""
        
        max_retries = get_max_retries()
        retry_delay = get_retry_base_delay()
        
        for attempt in range(max_retries):
            try:
                response = self.llm.chat(prompt)
                
                # 解析响应
                jobs = set()
                for line in response.strip().split('\n'):
                    line = line.strip()
                    if line and line != "无":
                        # 清理格式
                        job = re.sub(r'^[-\d.*]\s*', '', line)
                        job = job.strip('`\'"')
                        if job and len(job) > 1:
                            jobs.add(job)
                
                return jobs
            except LLMFatalError as e:
                print(f"    ⚠️ LLM 提取失败（不可重试 {e.status_code}）: {e}")
                raise
            except LLMRetryableError as e:
                if attempt < max_retries - 1:
                    if e.retry_after:
                        delay = min(e.retry_after, 60)
                    else:
                        base = retry_delay * (2 ** attempt)
                        delay = min(max(base, 5) if e.is_rate_limit else base, 60)
                    print(f"    ⚠️ LLM 提取失败（{type(e).__name__} {e.status_code}）: {e}，{delay}s 后重试 ({attempt + 2}/{max_retries})")
                    import time
                    time.sleep(delay)
                else:
                    print(f"    ⚠️ LLM 提取失败: {e}")
                    raise
            except Exception as e:
                if attempt < max_retries - 1:
                    delay = retry_delay * (2 ** attempt)
                    print(f"    ⚠️ LLM 提取失败: {e}，{delay}s 后重试 ({attempt + 2}/{max_retries})")
                    import time
                    time.sleep(delay)
                else:
                    print(f"    ⚠️ LLM 提取失败: {e}")
                    raise
        
        return set()
    
    def _extract_jobs_by_code(self, section: str, known_jobs: Set[str],
                              valid_triggers: Optional[Set[str]] = None) -> Set[str]:
        """代码提取 Job（降级方案）- 保守策略"""

        found = set()

        # 方法1：搜索已知 Job 名称（最可靠）
        for job in known_jobs:
            if job in section:
                found.add(job)

        # 方法2：搜索包含在表格或列表中的 Job 名称
        # 通常 Job 名称出现在表格的第2列
        # 表格格式: | 序号 | Job名称 | 运行环境 | 目的 |
        # 需要匹配第2列：| 序号 | job_name | 运行环境 |
        table_jobs = re.findall(r'\|\s*\d+\s*\|\s*([a-z][a-z0-9_-]{2,30})\s*\|', section)
        for job in table_jobs:
            # 过滤明显不是 Job 的词
            if job.lower() not in self.NON_JOB_KEYWORDS:
                # 过滤触发类型名（如 pull_request、push、issue_comment 等）
                if valid_triggers and job.lower() in valid_triggers:
                    continue
                found.add(job)

        # 方法3：搜索 Markdown 列表格式中的 Job (- job_name 或 * job_name)
        list_jobs = re.findall(r'^[-\*]\s+([a-z][a-z0-9_-]{2,30})\s*$', section, re.MULTILINE)
        for job in list_jobs:
            if job.lower() not in self.NON_JOB_KEYWORDS:
                if valid_triggers and job.lower() in valid_triggers:
                    continue
                found.add(job)

        return found
    
    def _bidirectional_validate(
        self,
        ground_truth: GroundTruth,
        claimed: ClaimedEntities,
        report: str = "",
        workflow_index_map: Optional[Dict[str, int]] = None,
    ) -> List[dict]:
        """双向验证
        
        在发现问题时，同时记录锚点信息，避免修复时重新搜索
        """
        issues = []
        
        workflow_index_map = workflow_index_map or {}

        # === 正向验证：检查遗漏（真实存在但报告中未提及）===
        
        # 工作流遗漏
        missing_workflows = ground_truth.workflows - claimed.workflows
        for wf in missing_workflows:
            issues.append({
                "severity": "incomplete",
                "type": "workflow_missing",
                "entity": wf,
                "message": f"工作流 '{wf}' 未在报告中提及",
                "anchor": {"type": "stage_section", "workflow": wf},
            })
        
        # Job 遗漏
        for wf, real_jobs in ground_truth.jobs.items():
            claimed_jobs = claimed.jobs.get(wf, set())
            missing_jobs = real_jobs - claimed_jobs
            for job in missing_jobs:
                issues.append({
                    "severity": "incomplete",
                    "type": "job_missing",
                    "workflow": wf,
                    "entity": job,
                    "message": f"工作流 '{wf}' 的 Job '{job}' 未在报告中提及",
                    "anchor": {"type": "job_table", "workflow": wf},
                })
        
        # 触发条件遗漏
        for wf, real_triggers in ground_truth.triggers.items():
            claimed_triggers = claimed.triggers.get(wf, set())
            missing_triggers = real_triggers - claimed_triggers
            for trigger in missing_triggers:
                issues.append({
                    "severity": "incomplete",
                    "type": "trigger_missing",
                    "workflow": wf,
                    "entity": trigger,
                    "message": f"工作流 '{wf}' 的触发条件 '{trigger}' 未在报告中提及",
                    "anchor": {"type": "trigger_yaml", "workflow": wf},
                })
        
        # === 反向验证：检查虚构（报告中提及但真实不存在）===
        
        # 工作流虚构
        fake_workflows = claimed.workflows - ground_truth.workflows
        for wf in fake_workflows:
            issues.append({
                "severity": "critical",
                "type": "workflow_fake",
                "entity": wf,
                "message": f"工作流 '{wf}' 不存在于项目中（虚构）",
                "anchor": {
                    "kind": "workflow_section",
                    "workflow_id": wf,
                    "target": wf,
                    "section_hint": workflow_index_map.get(wf),
                    "type": "workflow_section",
                    "workflow": wf,
                }
            })
        
        # Job 虚构（只检查有对应工作流的情况）
        for wf, claimed_jobs in claimed.jobs.items():
            if wf in ground_truth.jobs:
                real_jobs = ground_truth.jobs[wf]
                fake_jobs = claimed_jobs - real_jobs
                for job in fake_jobs:
                    issues.append({
                        "severity": "critical",
                        "type": "job_fake",
                        "workflow": wf,
                        "entity": job,
                        "message": f"工作流 '{wf}' 的 Job '{job}' 不存在（虚构）",
                        "anchor": {
                            "kind": "job_row",
                            "workflow_id": wf,
                            "target": job,
                            "section_hint": workflow_index_map.get(wf),
                            "type": "job_row",
                            "workflow": wf,
                            "job": job,
                        }
                    })
        
        # 触发条件虚构
        for wf, claimed_triggers in claimed.triggers.items():
            if wf in ground_truth.triggers:
                real_triggers = ground_truth.triggers[wf]
                fake_triggers = claimed_triggers - real_triggers
                for trigger in fake_triggers:
                    issues.append({
                        "severity": "critical",
                        "type": "trigger_fabricated",
                        "workflow": wf,
                        "entity": trigger,
                        "message": f"工作流 '{wf}' 不存在触发条件 '{trigger}'（虚构）",
                        "anchor": {
                            "kind": "trigger_entry",
                            "workflow_id": wf,
                            "target": trigger,
                            "section_hint": workflow_index_map.get(wf),
                            "type": "trigger_yaml",
                            "workflow": wf,
                        }
                    })
        
        return issues
    
    def _validate_completeness(
        self, 
        report: str, 
        ground_truth: GroundTruth,
        claimed: ClaimedEntities,
        section_assignment_result: Optional[Dict[str, Any]] = None,
    ) -> List[dict]:
        """完整性检查（使用正则统计 + 规则对比，不依赖 LLM）"""
        issues = []
        
        reported_wf_count = self._count_workflows_by_regex(report)
        if section_assignment_result and section_assignment_result.get("workflow_assignments"):
            reported_wf_count = len({a.get("workflow_id") for a in section_assignment_result.get("workflow_assignments", []) if a.get("workflow_id")})
        actual_wf_count = len(ground_truth.workflows)
        
        reported_job_count = self._count_job_rows_by_regex(report)
        actual_job_count = sum(len(jobs) for jobs in ground_truth.jobs.values())

        print(f"  工作流: 报告={reported_wf_count}, 实际={actual_wf_count}")
        print(f"  Job数量: 报告={reported_job_count}, 实际={actual_job_count}")

        if reported_wf_count < actual_wf_count:
            missing_count = actual_wf_count - reported_wf_count
            issues.append({
                "severity": "incomplete",
                "type": "missing_workflow_detail",
                "message": f"报告声称已分析 {actual_wf_count} 个工作流，但仅详细展示了 {reported_wf_count} 个工作流的分析内容，缺少剩余 {missing_count} 个工作流的分析。"
            })

        if actual_job_count > 0 and reported_job_count < actual_job_count:
            missing_count = actual_job_count - reported_job_count
            issues.append({
                "severity": "incomplete",
                "type": "missing_job_detail",
                "message": f"实际共 {actual_job_count} 个 Job，报告中仅列出 {reported_job_count} 个，缺少 {missing_count} 个 Job 的详细分析。"
            })

        return issues
    
    def _classify_and_process(
        self,
        all_issues: List[dict],
        ground_truth: GroundTruth,
        claimed: ClaimedEntities,
        retry_count: int,
        state: Optional[Dict[str, Any]] = None
    ) -> dict:
        """基于 policy 决策 pass/fix/retry"""
        metrics = self._compute_review_metrics(all_issues, ground_truth, claimed)

        if not all_issues:
            print("  ✅ 所有验证通过")
            return {
                "review_result": {"status": "passed", "decision": "pass"},
                "review_issues": [],
                "review_metrics": metrics,
                "prev_review_issue_signature": "",
                "review_retry_count": retry_count,
            }

        critical_issues = [i for i in all_issues if i.get("severity") == "critical"]
        incomplete_issues = [i for i in all_issues if i.get("severity") == "incomplete"]
        structure_types = {"md_structure_issue", "report_missing"}
        structure_issues = [i for i in all_issues if i.get("type") in structure_types]
        hallucination_types = {"workflow_fake", "job_fake", "trigger_fabricated"}
        hallucination_issues = [i for i in all_issues if i.get("type") in hallucination_types]

        print(f"  问题分类: critical={len(critical_issues)}, incomplete={len(incomplete_issues)}, hallucination={len(hallucination_issues)}")
        print(
            "  指标: "
            f"workflow_omission={metrics['workflow_omission_ratio']:.2%}, "
            f"job_omission={metrics['job_omission_ratio']:.2%}, "
            f"hallucination={metrics['hallucination_count']}"
        )

        self._print_issues_detail(all_issues)

        max_retries = config.max_retries if config and HAS_CONFIG else 3
        cicd_retry_count = (state or {}).get("cicd_retry_count", 0)

        if cicd_retry_count >= max_retries:
            decision = "pass"
            status = "passed"
            retry_reason = "cicd retry 达到上限，强制收敛输出"
        elif structure_issues:
            decision = "retry"
            status = "retry"
            retry_reason = "报告结构不完整，需重试"
        elif (
            metrics["workflow_omission_ratio"] > 0.3
            or metrics["job_omission_ratio"] > 0.3
            or metrics["trigger_omission_ratio"] > 0.3
        ):
            decision = "retry"
            status = "retry"
            retry_reason = "遗漏比例超过 30% 阈值"
        elif hallucination_issues:
            decision = "fix"
            status = "fixable"
            retry_reason = None
        else:
            decision = "pass"
            status = "passed"
            retry_reason = None

        signature = self._build_issue_signature(hallucination_issues)

        return {
            "review_result": {
                "status": status,
                "decision": decision,
                "issues_count": len(all_issues),
                "retry_reason": retry_reason,
            },
            "review_issues": all_issues,
            "review_metrics": metrics,
            "prev_review_issue_signature": signature,
            "review_retry_count": retry_count,
        }

    def _compute_review_metrics(self, all_issues: List[dict], ground_truth: GroundTruth, claimed: ClaimedEntities) -> Dict[str, Any]:
        workflow_truth_count = len(ground_truth.workflows)
        workflow_claimed_count = len(claimed.workflows)
        workflow_omission_count = len(ground_truth.workflows - claimed.workflows)

        job_truth_count = sum(len(jobs) for jobs in ground_truth.jobs.values())
        job_claimed_count = sum(len(jobs) for jobs in claimed.jobs.values())
        job_omission_count = sum(
            len(ground_truth.jobs.get(wf, set()) - claimed.jobs.get(wf, set()))
            for wf in ground_truth.jobs.keys()
        )

        trigger_truth_count = sum(len(triggers) for triggers in ground_truth.triggers.values())
        trigger_omission_count = sum(
            len(ground_truth.triggers.get(wf, set()) - claimed.triggers.get(wf, set()))
            for wf in ground_truth.triggers.keys()
        )

        hallucination_types = {"workflow_fake", "job_fake", "trigger_fabricated"}
        hallucination_count = sum(1 for issue in all_issues if issue.get("type") in hallucination_types)

        return {
            "workflow_truth_count": workflow_truth_count,
            "workflow_claimed_count": workflow_claimed_count,
            "workflow_omission_count": workflow_omission_count,
            "workflow_omission_ratio": (workflow_omission_count / workflow_truth_count) if workflow_truth_count else 0.0,
            "job_truth_count": job_truth_count,
            "job_claimed_count": job_claimed_count,
            "job_omission_count": job_omission_count,
            "job_omission_ratio": (job_omission_count / job_truth_count) if job_truth_count else 0.0,
            "trigger_truth_count": trigger_truth_count,
            "trigger_omission_count": trigger_omission_count,
            "trigger_omission_ratio": (trigger_omission_count / trigger_truth_count) if trigger_truth_count else 0.0,
            "hallucination_count": hallucination_count,
        }

    def _build_issue_signature(self, issues: List[dict]) -> str:
        if not issues:
            return ""
        tuples = sorted(
            (
                issue.get("type", ""),
                issue.get("workflow", ""),
                issue.get("entity", ""),
            )
            for issue in issues
        )
        return "|".join(f"{t[0]}::{t[1]}::{t[2]}" for t in tuples)

    def _validate_markdown_structure(
        self,
        report: str,
        ground_truth: GroundTruth,
        section_assignment_result: Optional[Dict[str, Any]] = None,
    ) -> List[dict]:
        issues: List[dict] = []

        required_sections = ["项目概述", "架构图", "关键发现和建议", "附录"]
        for section in required_sections:
            if not re.search(rf'^##\s+.*{re.escape(section)}', report, re.MULTILINE):
                issues.append({
                    "severity": "incomplete",
                    "type": "md_structure_issue",
                    "message": f"缺失章节: {section}",
                })

        if section_assignment_result and section_assignment_result.get("workflow_assignments"):
            found_workflows = {
                a.get("workflow_id")
                for a in section_assignment_result.get("workflow_assignments", [])
                if a.get("workflow_id")
            }
        else:
            found_workflows = self._extract_workflow_names_by_regex(report)

        missing_workflows = ground_truth.workflows - found_workflows
        if missing_workflows:
            issues.append({
                "severity": "incomplete",
                "type": "md_structure_issue",
                "message": f"缺失工作流章节: {sorted(list(missing_workflows))[:5]}",
            })

        return issues

    def _print_issues_detail(self, issues: List[dict]) -> None:
        """详细输出问题列表，按严重级别分组"""
        if not issues:
            return
        
        critical_issues = [i for i in issues if i.get("severity") == "critical"]
        incomplete_issues = [i for i in issues if i.get("severity") == "incomplete"]
        minor_issues = [i for i in issues if i.get("severity") == "minor"]
        
        print("\n=== 问题详情 ===\n")
        
        if critical_issues:
            print(f"【Critical 问题】({len(critical_issues)} 个)")
            for i, issue in enumerate(critical_issues, 1):
                msg = issue.get("message", str(issue))
                print(f"  [{i}] {issue.get('type', 'unknown')}: {msg}")
            print()
        
        if incomplete_issues:
            print(f"【Incomplete 问题】({len(incomplete_issues)} 个)")
            for i, issue in enumerate(incomplete_issues, 1):
                msg = issue.get("message", str(issue))
                print(f"  [{i}] {issue.get('type', 'unknown')}: {msg}")
            print()
        
        if minor_issues:
            print(f"【Minor 问题】({len(minor_issues)} 个)")
            for i, issue in enumerate(minor_issues, 1):
                msg = issue.get("message", str(issue))
                print(f"  [{i}] {issue.get('type', 'unknown')}: {msg}")
            print()

    # ========== AI 审查方法 ==========

    def _review_ai_report(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """AI 报告确定性检查（no LLM）

        检查项：
        1. 证据路径虚构（critical）→ fix
        2. Item 覆盖率（incomplete）
        3. 核心字段缺失率（incomplete）
        4. 域映射遗漏（incomplete）
        """
        issues = []
        report_md = state.get("ai_report_md", "")
        ai_data = state.get("ai_data") or {}
        project_path = state.get("project_path") or ""
        storage_dir = state.get("storage_dir") or ""

        base_dir = project_path  # 证据路径始终相对于被分析的项目根目录，不是 storage_dir

        # 1. 证据路径虚构检查
        fixed_report = self._fix_ai_evidence_paths(state, base_dir, issues)

        # 辅助函数：生成 item 唯一标识符（spec_doc 用 path，其他用 name）
        def get_item_id(item):
            if item.get("type") == "spec_doc":
                return item.get("path", item.get("name", ""))
            return item.get("name", "")

        # 2. Item 覆盖率（排除 spec_doc 类型）
        ai_items = ai_data.get("items", [])
        # spec 用 path，其他用 name，且排除 spec_doc 类型
        item_ids = {get_item_id(item) for item in ai_items
                    if get_item_id(item) and item.get("type") != "spec_doc"}
        if item_ids and report_md:
            covered = {item_id for item_id in item_ids if item_id in report_md}
            coverage = len(covered) / len(item_ids)
            print(f"  Item 覆盖率: {coverage:.0%} ({len(covered)}/{len(item_ids)})")
            if coverage < 0.5:
                missing = item_ids - covered
                issues.append({
                    "severity": "incomplete",
                    "type": "ai_item_coverage_low",
                    "message": f"AI 报告 Item 覆盖率仅 {coverage:.0%}，缺少: {sorted(list(missing))[:5]}",
                })
        else:
            coverage = 1.0

        # 3. 核心字段缺失率（responsibility 为空，排除 spec_doc 类型）
        assembled = state.get("ai_assembled_data") or {}
        summary_cards = assembled.get("summary_cards", [])

        # Debug: 检查 cards 的 type 分布
        from collections import Counter
        card_types = Counter(c.get("type", "unknown") for c in summary_cards)
        print(f"  [Debug] Cards type distribution: {dict(card_types)}")

        non_spec_cards = [c for c in summary_cards if c.get("type") != "spec_doc"]
        if non_spec_cards:
            empty_resp = [c for c in non_spec_cards if not c.get("responsibility")]
            empty_rate = len(empty_resp) / len(non_spec_cards)
            print(f"  核心字段缺失率: {empty_rate:.0%} ({len(empty_resp)}/{len(non_spec_cards)})")
            if empty_rate > 0.3:
                issues.append({
                    "severity": "incomplete",
                    "type": "ai_analysis_incomplete",
                    "message": f"{len(empty_resp)}/{len(non_spec_cards)} 个 Item 缺少职责描述",
                })

        # 4. 域映射遗漏（排除 spec_doc 类型）
        organized = state.get("ai_organized_domain_details") or {}
        unmapped = organized.get("unmapped_items", [])
        # 排除 spec_doc 类型，与 Stage Organization Agent 保持一致
        non_spec_item_ids = {get_item_id(item) for item in ai_items
                             if get_item_id(item) and item.get("type") != "spec_doc"}
        total_items = len(non_spec_item_ids) if non_spec_item_ids else len(summary_cards)
        if unmapped and total_items > 0:
            unmapped_rate = len(unmapped) / total_items
            print(f"  域映射遗漏率: {unmapped_rate:.0%} ({len(unmapped)}/{total_items})")
            if unmapped_rate > 0:
                issues.append({
                    "severity": "incomplete",
                    "type": "ai_domain_mapping_incomplete",
                    "message": f"未映射 Item 占比 {unmapped_rate:.0%}: {unmapped[:5]}",
                })

        # 5. 虚构检查：报告中出现了 ai_data 中不存在的 item
        # 使用全部 item IDs（包括 spec），避免 spec_doc 被误判为虚构
        all_item_ids = {get_item_id(item) for item in ai_items if get_item_id(item)}
        if all_item_ids and summary_cards:
            reported_ids = {get_item_id(c) for c in summary_cards if get_item_id(c)}
            fabricated = reported_ids - all_item_ids
            if fabricated:
                print(f"  [CRITICAL] 虚构 item ({len(fabricated)} 个): {sorted(fabricated)[:5]}")
                issues.append({
                    "severity": "critical",
                    "type": "ai_item_fabricated",
                    "message": f"报告中出现了 ai_data 中不存在的 item: {sorted(fabricated)[:5]}",
                })

        # 6. 内容质量：分析深度
        if summary_cards:
            no_issues_count = sum(1 for c in summary_cards if not c.get("issues"))
            no_issues_rate = no_issues_count / len(summary_cards)
            if no_issues_rate > 0.7:
                issues.append({
                    "severity": "warning",
                    "type": "ai_shallow_analysis",
                    "message": f"{no_issues_rate:.0%} 的 item 无问题点，分析深度可能不足",
                })

        # 7. 内容质量：tool call 使用率
        batch_outputs = state.get("ai_batch_outputs_data") or {}
        tool_stats_list = [b.get("tool_stats", {}) for b in batch_outputs.get("batches", []) if b.get("tool_stats")]
        if tool_stats_list:
            avg_calls = sum(s.get("avg_calls_per_item", 0) for s in tool_stats_list) / len(tool_stats_list)
            if avg_calls < 2:
                issues.append({
                    "severity": "warning",
                    "type": "ai_low_tool_usage",
                    "message": f"平均每 item 仅调用 {avg_calls:.1f} 次工具，分析可能信息不足",
                })

        # 决策
        critical_count = sum(1 for i in issues if i.get("severity") == "critical")
        incomplete_count = sum(1 for i in issues if i.get("severity") == "incomplete")
        needs_retry = critical_count > 0 or incomplete_count >= 2

        if not issues:
            status = "passed"
            print("  AI 报告审查通过")
        elif critical_count > 0:
            status = "critical"
            print(f"  [CRITICAL] AI 审查发现 {critical_count} 个 critical 问题")
        else:
            status = "incomplete"
            print(f"  [INCOMPLETE] AI 审查发现 {incomplete_count} 个 incomplete 问题")

        retry_reason = None
        if needs_retry:
            reasons = [i.get("message", "") for i in issues]
            retry_reason = "; ".join(reasons[:2])

        return {
            "status": status,
            "needs_retry": needs_retry,
            "issues": issues,
            "retry_reason": retry_reason,
            "fixed_ai_report_md": fixed_report,
        }

    def _fix_ai_evidence_paths(self, state: Dict[str, Any], base_dir: str, issues: list) -> Optional[str]:
        """检查并删除虚构的证据路径，返回修改后的报告（或 None）"""
        organized = state.get("ai_organized_domain_details") or {}
        report_md = state.get("ai_report_md", "")
        if not organized or not report_md:
            return None

        fabricated_paths = []

        # Collect all items from both phases (new) and domains (legacy) structures
        all_items = []
        phases = organized.get("phases", [])
        if phases:
            for phase in phases:
                if phase.get("has_domains"):
                    for domain in phase.get("domains", []):
                        all_items.extend(domain.get("items", []))
                else:
                    all_items.extend(phase.get("items", []))
        else:
            for domain in organized.get("domains", []):
                all_items.extend(domain.get("items", []))

        for item in all_items:
            evidence = item.get("evidence", [])
            if not isinstance(evidence, list):
                continue
            valid_evidence = []
            for ev in evidence:
                if not isinstance(ev, str):
                    valid_evidence.append(ev)
                    continue
                # 提取路径部分：去掉反引号、说明文字，处理 "path:行号" 格式
                # 证据格式示例：
                #   `.claude/agents/foo.md` — 说明
                #   .claude/agents/foo.md:42
                #   `.claude/agents/foo.md:42-50` — 说明
                ev_clean = ev.strip().lstrip("`").split("`")[0]  # 去掉反引号包裹
                ev_path = ev_clean.split(":")[0].strip().split(" ")[0].strip()  # 取路径部分
                ev_path = ev_path.lstrip("/")  # 去掉开头斜杠
                if not ev_path or ev_path.startswith("—") or ev_path.startswith("-"):
                    valid_evidence.append(ev)
                    continue
                # 只对看起来像文件路径的 evidence 做存在性检查
                # 判断依据：包含路径分隔符或有文件扩展名
                # 纯描述性文字（如"项目中不存在 X"）直接保留，不做路径检查
                has_separator = "/" in ev_path or "\\" in ev_path
                has_extension = "." in ev_path.split("/")[-1] if "/" in ev_path else "." in ev_path
                if not has_separator and not has_extension:
                    valid_evidence.append(ev)
                    continue
                # 检查路径是否存在
                full_path = Path(base_dir) / ev_path
                if full_path.exists():
                    valid_evidence.append(ev)
                else:
                    fabricated_paths.append(ev)
            if len(valid_evidence) < len(evidence):
                item["evidence"] = valid_evidence

        if fabricated_paths:
            issues.append({
                "severity": "warning",  # fix 已删除虚构路径，降级不触发重试
                "type": "ai_evidence_fabricated",
                "message": f"发现并修复 {len(fabricated_paths)} 条虚构文件路径证据: {fabricated_paths[:3]}",
            })
            print(f"  [FIXED] 虚构文件路径证据 ({len(fabricated_paths)} 条已删除): {fabricated_paths[:3]}")

            # 从报告中删除虚构路径
            fixed = report_md
            for fp in fabricated_paths:
                # 删除 "- path" 格式的证据行
                fixed = re.sub(rf'^- {re.escape(fp)}$\n?', '', fixed, flags=re.MULTILINE)
            return fixed

        return None

    def _extract_cicd_review_result(self, cicd_result: dict, state: dict) -> dict:
        """从 CICD 审查结果中提取 cicd_review_result 子结果"""
        review_result = cicd_result.get("review_result", {})
        decision = review_result.get("decision", "pass")
        return {
            "status": review_result.get("status", "unknown"),
            "needs_retry": decision == "retry",
            "issues_count": review_result.get("issues_count", 0),
            "retry_reason": review_result.get("retry_reason"),
        }

    def _merge_review_results(
        self,
        cicd_review_result_dict: Optional[dict],
        cicd_sub: Optional[dict],
        ai_sub: Optional[dict],
    ) -> dict:
        """合并 CICD 和 AI 审查结果为统一的 review_result.decision

        优先级：fix > retry > pass
        """
        base = cicd_review_result_dict or {"status": "skipped", "decision": "pass"}

        # CICD fix 保持
        if base.get("decision") == "fix":
            return base

        # 检查是否需要重试
        cicd_needs = cicd_sub.get("needs_retry", False) if cicd_sub else False
        ai_needs = ai_sub.get("needs_retry", False) if ai_sub else False

        if cicd_needs or ai_needs:
            retry_reasons = []
            if cicd_needs:
                retry_reasons.append(f"CICD: {cicd_sub.get('retry_reason', '需重试')}")
            if ai_needs:
                retry_reasons.append(f"AI: {ai_sub.get('retry_reason', '需重试')}")
            return {**base, "decision": "retry", "status": "retry", "retry_reason": "; ".join(retry_reasons)}

        return base
    
    def _extract_section_by_lines(self, content: str, title_pattern: str) -> str:
        """使用行解析提取章节，不依赖正则"""
        lines = content.split('\n')
        result = []
        in_section = False
        
        for line in lines:
            if line.startswith('## ') and title_pattern in line:
                in_section = True
                result.append(line)
                continue
            
            if in_section and line.startswith('## '):
                break
            
            if in_section:
                result.append(line)
        
        return '\n'.join(result)
    
    def _check_section_empty(self, report: str, section_title: str) -> bool:
        """检查指定章节是否为空或缺失"""
        section = self._extract_section_by_lines(report, section_title)
        if not section:
            return True
        
        lines = section.split('\n')
        content_lines = [l for l in lines[1:] if l.strip()]
        return len(content_lines) == 0
    
    def validate_llm_response(
        self,
        llm_response: str,
        ci_data: dict,
    ) -> Dict[str, Any]:
        """检视 LLM 响应是否满足关键要求
        
        Args:
            llm_response: LLM 的响应内容
            ci_data: CI 数据（用于对比验证）
        
        Returns:
            {
                "valid": bool,
                "missing_workflows": List[str],
                "missing_jobs": Dict[str, List[str]],
                "missing_sections": List[str],
                "missing_json": List[str],
                "suggestions": List[str]
            }
        """
        result = {
            "valid": True,
            "missing_workflows": [],
            "missing_jobs": {},
            "missing_sections": [],
            "missing_json": [],
            "suggestions": []
        }
        
        # 1. 检查工作流完整性
        expected_workflows = set(ci_data.get("workflows", {}).keys())
        found_workflows = set(re.findall(r'####\s+\d+\.\d+\s+([\w-]+\.yml)', llm_response))
        result["missing_workflows"] = list(expected_workflows - found_workflows)
        
        if result["missing_workflows"]:
            result["valid"] = False
            result["suggestions"].append(f"缺失工作流: {result['missing_workflows']}")
        
        # 2. 检查 Job 完整性（抽样检查）
        sample_workflows = list(expected_workflows)[:5]
        for wf_name in sample_workflows:
            wf = ci_data.get("workflows", {}).get(wf_name, {})
            expected_jobs = set(wf.get("jobs", {}).keys())
            if not expected_jobs:
                continue
            
            # 在响应中查找该工作流的 Job
            wf_section_match = re.search(
                rf'####\s+\d+\.\d+\s+{re.escape(wf_name)}\s*\n(.*?)(?=####\s+\d+\.\d+|##\s+|$)',
                llm_response, re.DOTALL
            )
            if wf_section_match:
                wf_section = wf_section_match.group(1)
                found_jobs = set(re.findall(r'\|\s*\d+\s*\|\s*([\w-]+)\s*\|', wf_section))
                missing = expected_jobs - found_jobs
                if missing:
                    result["missing_jobs"][wf_name] = list(missing)
                    result["valid"] = False
        
        # 3. 检查必要章节
        required_sections = ["项目概述", "架构图", "附录", "发现", "建议"]
        for section in required_sections:
            if not re.search(rf'^##\s+.*{section}', llm_response, re.MULTILINE):
                result["missing_sections"].append(section)
        
        if result["missing_sections"]:
            result["valid"] = False
            result["suggestions"].append(f"缺失章节: {result['missing_sections']}")
        
        # 4. 检查 JSON 标记
        if not re.search(r'<!--\s*ARCHITECTURE_JSON\s+.*?\s*ARCHITECTURE_JSON\s*-->', llm_response, re.DOTALL):
            result["missing_json"].append("ARCHITECTURE_JSON")
        
        if not re.search(r'<!--\s*ANALYSIS_SUMMARY\s+.*?\s*ANALYSIS_SUMMARY\s*-->', llm_response, re.DOTALL):
            result["missing_json"].append("ANALYSIS_SUMMARY")
        
        if result["missing_json"]:
            result["valid"] = False
            result["suggestions"].append(f"缺失 JSON: {result['missing_json']}")
        
        return result
    
    def validate_stage_organization(
        self,
        llm_response: str,
        architecture_data: dict
    ) -> Dict[str, Any]:
        """检视阶段划分是否与架构图匹配
        
        Args:
            llm_response: LLM 响应内容
            architecture_data: 架构图 JSON 数据
        
        Returns:
            {
                "valid": bool,
                "expected_stages": List[str],
                "found_stages": List[str],
                "missing_stages": List[str],
                "workflow_coverage": float
            }
        """
        layers = architecture_data.get("layers", [])
        expected_stages = [layer.get("name", "") for layer in layers]
        
        found_stages = re.findall(r'^##\s+(.+?)\s*$', llm_response, re.MULTILINE)
        
        missing_stages = []
        for stage in expected_stages:
            if not any(stage in found for found in found_stages):
                missing_stages.append(stage)
        
        expected_workflows = set()
        for layer in layers:
            for node in layer.get("nodes", []):
                label = node.get("label", "")
                if label.endswith(".yml"):
                    expected_workflows.add(label)
        
        found_workflows = set(re.findall(r'####\s+\d+\.\d+\s+([\w-]+\.yml)', llm_response))
        coverage = len(found_workflows & expected_workflows) / len(expected_workflows) if expected_workflows else 0
        
        return {
            "valid": len(missing_stages) == 0 and coverage >= 0.8,
            "expected_stages": expected_stages,
            "found_stages": list(found_stages),
            "missing_stages": missing_stages,
            "workflow_coverage": coverage
        }
    
    def validate_architecture_completeness(
        self,
        ci_data: dict,
        architecture: dict
    ) -> dict:
        """
        验证架构完整性
        
        检查 architecture.json 是否包含 ci_data.json 中的所有工作流，
        以及触发入口层是否包含所有触发类型。
        
        Args:
            ci_data: ci_data.json 内容
            architecture: architecture.json 内容
        
        Returns:
            {
                "is_complete": bool,
                "missing_workflows": list[str],
                "trigger_types_in_ci": set[str],
                "trigger_types_in_arch": set[str],
                "missing_trigger_types": set[str],
                "layer_workflow_count": int,
                "ci_workflow_count": int,
            }
        """
        result = {
            "is_complete": True,
            "missing_workflows": [],
            "trigger_types_in_ci": set(),
            "trigger_types_in_arch": set(),
            "missing_trigger_types": set(),
            "layer_workflow_count": 0,
            "ci_workflow_count": 0,
        }
        
        # 1. 统计 ci_data 中的工作流和触发类型
        workflows = ci_data.get("workflows", {})
        result["ci_workflow_count"] = len(workflows)
        ci_workflow_names = set(workflows.keys())
        
        for wf in workflows.values():
            for trigger in wf.get("triggers", []):
                result["trigger_types_in_ci"].add(trigger)
        
        # 2. 统计 architecture 中的工作流和触发类型
        layers = architecture.get("layers", [])
        
        for layer in layers:
            nodes = layer.get("nodes", [])
            layer_name = layer.get("name", "")
            
            # 统计工作流节点
            if "触发" in layer_name:
                # 触发入口层：统计触发类型
                for node in nodes:
                    label = node.get("label", "")
                    if "事件" in label or "dispatch" in label:
                        trigger_name = label.replace(" 事件", "").replace("dispatch", "workflow_dispatch")
                        result["trigger_types_in_arch"].add(trigger_name)
            else:
                # 其他层：统计工作流节点
                for node in nodes:
                    label = node.get("label", "")
                    if label.endswith(".yml"):
                        result["layer_workflow_count"] += 1
        
        # 3. 找出遗漏的工作流
        arch_workflow_labels = set()
        for layer in layers:
            for node in layer.get("nodes", []):
                label = node.get("label", "")
                if label.endswith(".yml"):
                    arch_workflow_labels.add(label)
        
        result["missing_workflows"] = sorted(list(ci_workflow_names - arch_workflow_labels))
        
        # 4. 找出遗漏的触发类型
        result["missing_trigger_types"] = result["trigger_types_in_ci"] - result["trigger_types_in_arch"]
        
        # 5. 判断是否完整
        result["is_complete"] = (
            len(result["missing_workflows"]) == 0 and
            len(result["missing_trigger_types"]) == 0
        )
        
        return result

    def validate_statistics_consistency(
        self,
        ci_data: dict,
        statistics: dict,
        architecture: dict
    ) -> dict:
        """
        验证统计数据一致性
        
        检查 statistics 中的各项数据是否与 ci_data 和 architecture 一致。
        
        Args:
            ci_data: ci_data.json 内容
            statistics: _generate_statistics() 生成的统计数据
            architecture: architecture.json 内容
        
        Returns:
            {
                "workflow_count_match": bool,
                "trigger_distribution_match": bool,
                "layer_distribution_complete": bool,
                "issues": list[str],
            }
        """
        result = {
            "workflow_count_match": True,
            "trigger_distribution_match": True,
            "layer_distribution_complete": True,
            "issues": [],
        }
        
        # 1. 检查工作流总数
        actual_count = len(ci_data.get("workflows", {}))
        stats_count = statistics.get("workflow_count", 0)
        
        if actual_count != stats_count:
            result["workflow_count_match"] = False
            result["issues"].append(f"工作流数量不一致: 统计={stats_count}, 实际={actual_count}")
        
        # 2. 检查触发类型分布
        stats_triggers = statistics.get("trigger_distribution", {})
        
        # 从 ci_data 重新计算触发类型分布
        actual_triggers = {}
        for wf in ci_data.get("workflows", {}).values():
            for trigger in wf.get("triggers", []):
                actual_triggers[trigger] = actual_triggers.get(trigger, 0) + 1
        
        if stats_triggers != actual_triggers:
            result["trigger_distribution_match"] = False
            result["issues"].append("触发类型分布不一致")
        
        # 3. 检查层级分布是否完整
        layer_dist = statistics.get("layer_distribution", {})
        layer_total = sum(layer_dist.values())
        
        if layer_total != actual_count:
            result["layer_distribution_complete"] = False
            result["issues"].append(f"层级分布合计 ({layer_total}) ≠ 工作流总数 ({actual_count})")
        
        return result

    def validate_overview_accuracy(
        self,
        overview: str,
        ci_data: dict
    ) -> dict:
        """
        验证项目概述中的数量准确性
        
        检查概述中的工作流数量、Job 数量等是否与实际一致。
        
        Args:
            overview: 项目概述文本
            ci_data: ci_data.json 内容
        
        Returns:
            {
                "is_accurate": bool,
                "workflow_count_in_overview": int,
                "actual_workflow_count": int,
                "job_count_in_overview": int,
                "actual_job_count": int,
                "corrected_overview": str,
            }
        """
        result = {
            "is_accurate": True,
            "workflow_count_in_overview": None,
            "actual_workflow_count": 0,
            "job_count_in_overview": None,
            "actual_job_count": 0,
            "corrected_overview": overview,
        }
        
        # 实际数量
        workflows = ci_data.get("workflows", {})
        result["actual_workflow_count"] = len(workflows)
        
        job_count = 0
        for wf in workflows.values():
            job_count += len(wf.get("jobs", {}))
        result["actual_job_count"] = job_count
        
        if not overview:
            return result
        
        # 提取概述中的工作流数量
        workflow_match = re.search(r'工作流总数[：:]\s*(\d+)\s*个', overview)
        if workflow_match:
            result["workflow_count_in_overview"] = int(workflow_match.group(1))
            
            if result["workflow_count_in_overview"] != result["actual_workflow_count"]:
                result["is_accurate"] = False
                result["corrected_overview"] = re.sub(
                    r'工作流总数[：:]\s*\d+\s*个',
                    f'工作流总数：{result["actual_workflow_count"]} 个',
                    overview
                )
        
        # 提取概述中的 Job 数量
        job_match = re.search(r'Job[续總]数[：:]\s*(\d+)', overview)
        if job_match:
            result["job_count_in_overview"] = int(job_match.group(1))
            
            if result["job_count_in_overview"] != result["actual_job_count"]:
                result["is_accurate"] = False
                result["corrected_overview"] = re.sub(
                    r'Job[續總]数[：:]\s*\d+',
                    f'Job总数：{result["actual_job_count"]}',
                    result["corrected_overview"]
                )
        
        return result
