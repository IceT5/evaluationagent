"""修复模块 - 幻觉定向修复工具库

模块组成：
- models: 数据模型（FixPosition, FixInstruction, FixResult）
- strategy: 修复策略（AnchorResolver, FixExecutor, MultiFileSync）
- coordinator: 修复协调器（FixCoordinator）

使用方式：
    from evaluator.fix import FixCoordinator

    coordinator = FixCoordinator(ci_data)
    result = coordinator.fix(report, issues, arch, summary, section_assignment_result)
"""
from .models import FixPosition, FixInstruction, FixResult
from .strategy import AnchorResolver, FixExecutor, MultiFileSync
from .coordinator import FixCoordinator

__all__ = [
    "FixPosition",
    "FixInstruction",
    "FixResult",
    "AnchorResolver",
    "FixExecutor",
    "MultiFileSync",
    "FixCoordinator",
]
