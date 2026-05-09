"""修复策略 - 锚点定位、执行修复、多文件同步"""
import re
from typing import List, Tuple, Dict, Any, Optional
from .models import FixPosition, FixInstruction


class AnchorResolver:
    """锚点解析器 - 将锚点转换为具体位置"""

    def resolve(self, anchor: Dict, content: str, section_assignment_result: Optional[Dict[str, Any]] = None) -> FixPosition:
        """解析锚点，优先使用 section_assignment_result 单一路径"""
        anchor_type = anchor.get("kind") or anchor.get("type", "")

        method_map = {
            "workflow_section": self._resolve_workflow_section,
            "job_row": self._resolve_job_row,
            "trigger_entry": self._resolve_trigger_entry,
            "trigger_yaml": self._resolve_trigger_entry,
        }

        resolver = method_map.get(anchor_type)
        if not resolver:
            return FixPosition.not_found()

        return resolver(anchor, content, section_assignment_result)

    def _resolve_assignment_section(
        self,
        anchor: Dict,
        content: str,
        section_assignment_result: Optional[Dict[str, Any]] = None,
    ) -> Optional[Tuple[int, int]]:
        if not section_assignment_result:
            return None

        assignments = section_assignment_result.get("workflow_assignments", []) or []
        workflow_id = anchor.get("workflow_id") or anchor.get("workflow")
        section_hint = anchor.get("section_hint")

        target_assignment = None
        if isinstance(section_hint, int) and 0 <= section_hint < len(assignments):
            candidate = assignments[section_hint]
            if candidate.get("workflow_id") == workflow_id:
                target_assignment = candidate

        if target_assignment is None and workflow_id:
            for assignment in assignments:
                if assignment.get("workflow_id") == workflow_id:
                    target_assignment = assignment
                    break

        if not target_assignment:
            return None

        detail_markdown = target_assignment.get("detail_markdown", "")
        if not detail_markdown:
            return None

        start = content.find(detail_markdown)
        if start < 0:
            return None

        return start, start + len(detail_markdown)

    def _resolve_workflow_section(self, anchor: Dict, content: str, section_assignment_result: Optional[Dict[str, Any]] = None) -> FixPosition:
        section_range = self._resolve_assignment_section(anchor, content, section_assignment_result)
        if not section_range:
            return FixPosition.not_found()
        start, end = section_range
        return FixPosition(start=start, end=end, file="report")

    def _resolve_job_row(self, anchor: Dict, content: str, section_assignment_result: Optional[Dict[str, Any]] = None) -> FixPosition:
        section_range = self._resolve_assignment_section(anchor, content, section_assignment_result)
        if not section_range:
            return FixPosition.not_found()

        section_start, section_end = section_range
        section = content[section_start:section_end]
        job_name = anchor.get("target") or anchor.get("job") or anchor.get("entity", "")
        if not job_name:
            return FixPosition.not_found()

        pattern = rf'^\|\s*\d+\s*\|\s*{re.escape(job_name)}\s*\|.*$'
        match = re.search(pattern, section, re.MULTILINE)
        if not match:
            return FixPosition.not_found()

        return FixPosition(
            start=section_start + match.start(),
            end=section_start + match.end(),
            file="report",
        )

    def _resolve_trigger_entry(self, anchor: Dict, content: str, section_assignment_result: Optional[Dict[str, Any]] = None) -> FixPosition:
        section_range = self._resolve_assignment_section(anchor, content, section_assignment_result)
        if not section_range:
            return FixPosition.not_found()

        section_start, section_end = section_range
        section = content[section_start:section_end]
        trigger_name = anchor.get("target") or anchor.get("entity", "")
        if not trigger_name:
            return FixPosition.not_found()

        yaml_pattern = r'```yaml\s*\n(.*?)```'
        yaml_match = re.search(yaml_pattern, section, re.DOTALL)
        if not yaml_match:
            return FixPosition.not_found()

        yaml_block = yaml_match.group(1)
        trigger_pattern = rf'^\s*{re.escape(trigger_name)}\s*:.*(?:\n(?:\s{{2,}}.*))*'
        trigger_match = re.search(trigger_pattern, yaml_block, re.MULTILINE)
        if not trigger_match:
            return FixPosition.not_found()

        trigger_start = section_start + yaml_match.start(1) + trigger_match.start()
        trigger_end = section_start + yaml_match.start(1) + trigger_match.end()
        return FixPosition(start=trigger_start, end=trigger_end, file="report")

class FixExecutor:
    """修复执行器 - 执行修复操作"""
    
    def __init__(self):
        self.anchor_resolver = AnchorResolver()
    
    def execute(self, content: str, instruction: FixInstruction, position: FixPosition) -> str:
        """执行单个修复"""
        if instruction.action == "insert":
            return content[:position.start] + instruction.content + content[position.start:]
        elif instruction.action == "delete":
            return content[:position.start] + content[position.end:]
        elif instruction.action == "replace":
            return content[:position.start] + instruction.content + content[position.end:]
        return content
    
    def execute_batch(
        self,
        content: str,
        instructions: List[FixInstruction],
        section_assignment_result: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, List[FixInstruction]]:
        """批量执行修复（从后向前）"""
        if not instructions:
            return content, []

        # 解析每条指令的锚点，保留原始索引
        indexed_positions = []
        for idx, inst in enumerate(instructions):
            pos = self.anchor_resolver.resolve(inst.anchor, content, section_assignment_result)
            if pos.is_valid:
                indexed_positions.append((pos, idx))

        # 按位置降序排列（从后向前修改，避免偏移量变化）
        indexed_positions.sort(key=lambda x: x[0].start, reverse=True)

        result = content
        executed = []

        for pos, idx in indexed_positions:
            inst = instructions[idx]
            result = self.execute(result, inst, pos)
            executed.append(inst)

        return result, executed


class MultiFileSync:
    """多文件同步器 - 同步更新 architecture.json 和 summary.json"""
    
    def sync(self, fix_type: str, sync_data: Dict, 
             arch: Dict, summary: Dict) -> Tuple[Dict, Dict]:
        """同步更新"""
        arch = arch.copy() if arch else {}
        summary = summary.copy() if summary else {}
        
        if fix_type == "trigger_missing":
            arch = self._add_trigger_node(arch, sync_data)
        elif fix_type == "trigger_fabricated":
            arch = self._remove_trigger_connection(arch, sync_data)
        elif fix_type == "job_missing":
            arch = self._add_job_node(arch, sync_data)
        elif fix_type == "job_fake":
            arch = self._remove_job_node(arch, sync_data)
        elif fix_type == "workflow_missing":
            arch = self._add_workflow_node(arch, sync_data)
        elif fix_type == "workflow_fake":
            arch = self._remove_workflow_node(arch, sync_data)
        
        summary = self._update_summary(arch, summary)
        return arch, summary
    
    def _add_trigger_node(self, arch: Dict, sync_data: Dict) -> Dict:
        """添加触发节点和连线
        
        场景：trigger_missing - 工作流的触发条件未在报告中提及
        修复：
        1. 添加触发节点到触发层（如果不存在）
        2. 添加连线：trigger-{trigger} -> wf-{workflow}
        """
        trigger = sync_data.get("entity", "")
        workflow = sync_data.get("workflow", "")
        
        if not trigger:
            return arch
        
        layers = arch.get("layers", [])
        trigger_layer = None
        
        # 1. 找到触发层
        for layer in layers:
            if "触发" in layer.get("name", "") or "入口" in layer.get("name", ""):
                trigger_layer = layer
                break
        
        # 2. 添加触发节点（如果不存在）
        if trigger_layer:
            existing = {n.get("label", "").split(" ")[0] for n in trigger_layer.get("nodes", [])}
            if trigger not in existing:
                trigger_layer.setdefault("nodes", []).append({
                    "id": f"trigger-{trigger}",
                    "label": trigger,
                    "description": f"{trigger} 事件触发",
                })
        
        # 3. 添加连线
        if workflow:
            trigger_id = f"trigger-{trigger}"
            wf_id = self._find_workflow_node_id(arch, workflow)
            
            if wf_id:
                connections = arch.setdefault("connections", [])
                existing_conn = {(c.get("source"), c.get("target")) for c in connections}
                if (trigger_id, wf_id) not in existing_conn:
                    connections.append({
                        "source": trigger_id,
                        "target": wf_id,
                    })
        
        return arch
    
    def _remove_trigger_connection(self, arch: Dict, sync_data: Dict) -> Dict:
        """删除工作流到触发节点的连线（trigger_fabricated）
        
        场景：工作流虚构了触发条件，应该删除连线，保留触发节点
        原因：触发节点可能被其他工作流使用
        """
        trigger = sync_data.get("entity", "")
        workflow = sync_data.get("workflow", "")
        
        if not trigger or not workflow:
            return arch
        
        trigger_id = self._find_trigger_node_id(arch, trigger)
        wf_id = self._find_workflow_node_id(arch, workflow)
        
        if trigger_id and wf_id:
            connections = arch.get("connections", [])
            arch["connections"] = [
                c for c in connections 
                if not (c.get("source") == trigger_id and c.get("target") == wf_id)
            ]
        
        return arch
    
    def _find_trigger_node_id(self, arch: Dict, trigger: str) -> str:
        """查找触发节点ID"""
        for layer in arch.get("layers", []):
            if "触发" in layer.get("name", "") or "入口" in layer.get("name", ""):
                for node in layer.get("nodes", []):
                    label = node.get("label", "")
                    if label == trigger or label.startswith(trigger):
                        return node.get("id", "")
        return ""
    
    def _find_workflow_node_id(self, arch: Dict, workflow: str) -> str:
        """查找工作流节点ID"""
        for layer in arch.get("layers", []):
            for node in layer.get("nodes", []):
                label = node.get("label", "")
                if label == workflow or label.endswith(workflow):
                    return node.get("id", "")
        return ""
    
    def _add_job_node(self, arch: Dict, sync_data: Dict) -> Dict:
        """添加 Job 节点"""
        return arch
    
    def _remove_job_node(self, arch: Dict, sync_data: Dict) -> Dict:
        """移除 Job 节点"""
        return arch
    
    def _add_workflow_node(self, arch: Dict, sync_data: Dict) -> Dict:
        """添加工作流节点"""
        wf_name = sync_data.get("entity", "")
        if not wf_name:
            return arch
        
        layers = arch.get("layers", [])
        if layers:
            last_layer = layers[-1]
            existing = {n.get("label", "") for n in last_layer.get("nodes", [])}
            if wf_name not in existing:
                last_layer.setdefault("nodes", []).append({
                    "id": f"node-{wf_name}",
                    "label": wf_name,
                    "description": f"工作流 {wf_name}",
                })
        
        return arch
    
    def _remove_workflow_node(self, arch: Dict, sync_data: Dict) -> Dict:
        """移除工作流节点"""
        wf_name = sync_data.get("entity", "")
        if not wf_name:
            return arch
        
        for layer in arch.get("layers", []):
            nodes = layer.get("nodes", [])
            layer["nodes"] = [n for n in nodes if n.get("label", "") != wf_name]
        
        return arch
    
    def _update_summary(self, arch: Dict, summary: Dict) -> Dict:
        """更新统计摘要"""
        layers = arch.get("layers", [])
        workflow_count = 0
        
        for layer in layers:
            for node in layer.get("nodes", []):
                label = node.get("label", "")
                if label.endswith(".yml"):
                    workflow_count += 1
        
        if workflow_count > 0:
            summary["workflow_count"] = workflow_count
        
        return summary