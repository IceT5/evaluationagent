#!/usr/bin/env python3
"""PreToolUse hook：防止无意识改动高风险模块导致整个项目瘫痪。

设计目标（对治"改个小问题结果连累高风险模块"）：
- 改动文件不在高风险清单 → 放行（不烦人）
- 在高风险清单 → 默认 ⛔ block，提示走 feature-pipeline
- 例外：存在未过期的 .claude/.debug-override 标记（范式评审通过 / 临时调试时开启，带 TTL）

无状态：不维护"批准清单"（避免残留导致永久 block / 并发竞态 / 静默退化为放行）。
override 是带 TTL 的临时开关，自动过期。

高风险清单 = "瘫痪半径大"的基石文件（动一下全图/全链路受影响）。
注意：report_contract / *_assembled_data 是 state key 不是磁盘文件，
  本 hook 拦不到（Edit/Write 针对文件），它们的守护放在 verify-eval-agent 的 L3 契约层。
"""
import json
import os
import sys
from datetime import datetime


PROJECT = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()

# 高风险文件（按"瘫痪半径"派生，非随意罗列）
HIGH_RISK_FILES = [
    "src/evaluator/state.py",                       # 状态契约，100+ 字段，全图依赖
    "src/evaluator/core/graphs/main_graph.py",      # 图结构，单一入口
    "src/evaluator/agents/base_agent.py",           # trace/safe_run 全局
    "src/evaluator/core/routes.py",                 # 条件路由
    "src/evaluator/utils/concurrency.py",           # parallel_execute 全局
    "src/evaluator/config.py",                      # 全局配置
    "src/evaluator/cli/app.py",                     # CLI 总入口 + 图调用
    "src/storage/manager.py",                       # 存储层，跨引擎共享
    "src/storage/models.py",                        # 存储模型
    "src/evaluator/llm/client.py",                  # LLM 调用唯一出口
    "src/evaluator/llm/tracing.py",                 # LangSmith trace 全链路
    "src/evaluator/core/interrupt.py",              # 中断控制器
]

# 高风险目录（双引擎对称的技能侧提取器）
HIGH_RISK_DIRS = [
    "src/evaluator/skills/ci_analyzer/",
    "src/evaluator/skills/ai_analyzer/",
]


def _relpath(fp: str) -> str:
    try:
        rel = os.path.relpath(fp, PROJECT)
    except ValueError:
        rel = fp
    return rel.replace("\\", "/")


def _is_high_risk(rel: str) -> bool:
    if any(rel == h or rel.startswith(h) for h in HIGH_RISK_FILES):
        return True
    return any(rel.startswith(d) for d in HIGH_RISK_DIRS)


def _override_active() -> tuple[bool, str]:
    """检查带 TTL 的 override 标记。返回 (是否生效, 提示)。"""
    path = os.path.join(PROJECT, ".claude", ".debug-override")
    if not os.path.exists(path):
        return False, ""
    try:
        expire = datetime.fromisoformat(open(path, encoding="utf-8").read().strip())
    except Exception:
        # 标记损坏 → 视为无 override（保守 block），并提示清理
        return False, "（.debug-override 损坏，已忽略，请清除它）"
    if datetime.now() < expire:
        return True, f"override 窗口到期 {expire.strftime('%Y-%m-%d %H:%M')}"
    return False, ""


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)  # hook 协议异常不阻塞工作流

    fp = (data.get("tool_input") or {}).get("file_path", "")
    if not fp:
        sys.exit(0)

    rel = _relpath(fp)
    if not _is_high_risk(rel):
        sys.exit(0)  # 低风险，放行

    active, info = _override_active()
    if active:
        print(
            f"⚠️  [override 生效] {rel} 是高风险模块，当前在 override 窗口内（{info}）。\n"
            f"   改完请执行  python .claude/hooks/debug_override.py clear  清除标记。",
            file=sys.stderr,
        )
        sys.exit(0)

    print(
        f"⛔ BLOCKED: {rel} 是高风险模块（state/图/base_agent/CLI/存储/LLM/中断/技能提取器）。\n"
        f"   无意识改动可能让整个项目瘫痪。\n"
        f"   - 若是特性/重构诉求：先走 /feature-pipeline，评审通过后开 override 再改。\n"
        f"   - 若是临时调试：执行  python .claude/hooks/debug_override.py  开 60 分钟 override。\n"
        f"   {info}",
        file=sys.stderr,
    )
    sys.exit(2)  # exit 2 = 阻止本次工具调用


if __name__ == "__main__":
    main()
