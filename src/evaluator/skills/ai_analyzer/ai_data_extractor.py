"""AI 配置数据提取器

扫描项目中的 AI 工具化配置文件，构建 item 目录和调用关系图。

支持的工具链目录（整目录递归）：

根目录（CLI 工具直接读取）：
- .claude/              Claude Code CLI
- .codex/               OpenAI Codex CLI
- .cursor/              Cursor IDE
- .opencode/            OpenCode
- .gemini/              Gemini CLI
- .agents/              通用格式
- .skills/              通用格式

.github/ 下（GitHub Actions 集成读取）：
- .github/agents/       GitHub Copilot
- .github/instructions/ GitHub Copilot
- .github/prompts/      GitHub Copilot
- .github/skills/       GitHub Copilot
- .github/codex/        OpenAI Codex GitHub Action（平台目录，子目录如 prompts/agents/）
- .github/claude/       Claude Code GitHub Action（平台目录，子目录如 prompts/agents/）

全树匹配文件：AGENTS.md, CLAUDE.md, GEMINI.md, CODEX.md
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ─── item 类型口径（单源）────────────────────────────────────
# spec_doc 是开发总览/规范文档（AGENTS.md/CLAUDE.md），不参与调用关系图；
# *_rule 是规则定义，非可调度执行单元。
# domain 组织、coverage 检查、isolated 统计统一复用本口径，避免下游重复分支。
_EXCLUDED_FROM_CALLGRAPH_TYPES = {"spec_doc"}
_EXCLUDED_FROM_CALLGRAPH_SUFFIXES = ("_rule",)


def is_excluded_from_callgraph(item: Dict) -> bool:
    """判断 item 是否应从调用图相关分析中排除（spec_doc / *_rule）"""
    item_type = item.get("type", "")
    if item_type in _EXCLUDED_FROM_CALLGRAPH_TYPES:
        return True
    if item_type.endswith(_EXCLUDED_FROM_CALLGRAPH_SUFFIXES):
        return True
    return False


# 整目录递归扫描的工具链目录：(相对路径, type前缀)
TOOL_DIRS = [
    # 根目录（CLI 工具直接读取）
    (".claude",              "claude"),
    (".codex",               "codex"),
    (".cursor",              "cursor"),
    (".opencode",            "opencode"),
    (".gemini",              "gemini"),
    (".agents",              "generic"),
    (".skills",              "generic"),
    # .github/ 下（GitHub Actions 集成读取）
    (".github/agents",       "github"),
    (".github/instructions", "github"),
    (".github/prompts",      "github"),
    (".github/skills",       "github"),
    (".github/codex",        "github"),   # 平台目录，子目录如 prompts/agents/
    (".github/claude",       "github"),   # 平台目录，子目录如 prompts/agents/
    (".github/gemini",       "github"),   # 平台目录，子目录如 prompts/agents/
    (".github/cursor",       "github"),   # 平台目录，子目录如 prompts/agents/
    (".github/opencode",     "github"),   # 平台目录，子目录如 prompts/agents/
]

# .github/ 下的平台目录名（末级目录名是平台名而非类型名，需用子目录名推断类型）
# 必须与 TOOL_DIRS 中 .github/ 平台目录条目保持一致
_GITHUB_PLATFORMS = {"codex", "claude", "gemini", "cursor", "opencode"}

# 类型关键字 → type 后缀映射（精确匹配，含单复数形式）
_TYPE_KEYWORDS = {
    "agent":        "_agent",
    "agents":       "_agent",
    "skill":        "_skill",
    "skills":       "_skill",
    "tool":         "_tool",
    "tools":        "_tool",
    "command":      "_tool",
    "commands":     "_tool",
    "plugin":       "_tool",
    "plugins":      "_tool",
    "prompt":       "_tool",
    "prompts":      "_tool",
    "template":     "_tool",
    "templates":    "_tool",
    "mcp":          "_tool",
    "rules":        "_rule",
    "instruction":  "_spec_doc",
    "instructions": "_spec_doc",
}

SPEC_DOC_NAMES = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", "CODEX.md"}

# 精确路径的特殊文件
SPECIAL_FILES = {
    ".github/copilot-instructions.md": "spec_doc",
}

# 排除文件名
EXCLUDED_FILES = {"opencode.json", ".cursorrules"}

# 收录的文本文件后缀
TEXT_SUFFIXES = {".md", ".toml", ".json", ".yaml", ".yml", ".txt", ".mdc", ".py", ".sh", ".ps1", ".bat"}


def scan_ai_files(project_path: str) -> Dict[str, Any]:
    """扫描项目中的 AI 配置文件

    Args:
        project_path: 项目根目录路径

    Returns:
        {
            "items": [
                {
                    "name": "item-name",
                    "type": "claude_agent|claude_skill|opencode_agent|agents_skill|spec_doc|...",
                    "path": ".claude/agents/code-reviewer.md",
                    "description": "...",
                    "tools": ["Read", "Grep"],
                    "content": "...",
                    "support_files": [...],
                }
            ],
            "project_name": "...",
            "scan_stats": {...}
        }
    """
    root = Path(project_path)
    if not root.exists():
        return {"items": [], "project_name": root.name, "scan_stats": {"error": "path not found"}}

    items: List[Dict] = []

    # 1. 工具链目录（整目录递归）
    for rel_dir, prefix in TOOL_DIRS:
        _scan_tool_dir(root, rel_dir, prefix, items)

    # 2. 特殊文件（精确路径）
    _scan_special_files(root, items)

    # 3. 全树匹配规范文档
    _scan_spec_docs(root, items)

    # 去重（路径为 key）
    seen_paths = set()
    unique_items = []
    for item in items:
        norm_path = str(Path(item["path"]).as_posix())
        if norm_path not in seen_paths:
            seen_paths.add(norm_path)
            unique_items.append(item)

    return {
        "items": unique_items,
        "project_name": root.name,
        "scan_stats": {
            "total_items": len(unique_items),
            "by_type": _count_by_type(unique_items),
        },
    }


def build_relationships(items: List[Dict]) -> Dict[str, Any]:
    """精准名称匹配构建调用关系

    使用连字符适配正则 (?<![\\w-]){name}(?![\\w-])，
    只提取代码中的显式引用（正式关系）。

    Args:
        items: scan_ai_files 返回的 items 列表

    Returns:
        {
            "skill_calls_agent": {"skill-A": ["agent-B"]},
            "agent_calls_skill": {"agent-B": ["skill-A"]},
            "skill_calls_skill": {"skill-A": ["skill-C"]},
            "agent_calls_agent": {},
            "all_pairs": [{"from": "A", "to": "B", "type": "skill_calls_agent"}]
        }
    """
    all_agent_names = [a["name"] for a in items if "agent" in a.get("type", "")]
    all_skill_names = [s["name"] for s in items if "skill" in s.get("type", "")]

    relationships = {
        "skill_calls_agent": {},
        "agent_calls_skill": {},
        "skill_calls_skill": {},
        "agent_calls_agent": {},
    }

    def name_pattern(name: str) -> str:
        return rf"(?<![\w-]){re.escape(name)}(?![\w-])"

    def _get_content(item: Dict) -> str:
        path = item.get("path", "")
        try:
            return Path(path).read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return item.get("content", "")

    for item in items:
        item_name = item["name"]
        item_type = item.get("type", "")
        content = _get_content(item)
        if not content:
            continue

        # Skills → Agents
        if "skill" in item_type:
            for agent_name in all_agent_names:
                if re.search(name_pattern(agent_name), content):
                    relationships["skill_calls_agent"].setdefault(item_name, []).append(agent_name)

        # Skills → Skills
        if "skill" in item_type:
            for other_name in all_skill_names:
                if other_name != item_name and re.search(name_pattern(other_name), content):
                    relationships["skill_calls_skill"].setdefault(item_name, []).append(other_name)

        # Agents → Skills
        if "agent" in item_type:
            for skill_name in all_skill_names:
                if re.search(name_pattern(skill_name), content):
                    relationships["agent_calls_skill"].setdefault(item_name, []).append(skill_name)

        # Agents → Agents
        if "agent" in item_type:
            for other_name in all_agent_names:
                if other_name != item_name and re.search(name_pattern(other_name), content):
                    relationships["agent_calls_agent"].setdefault(item_name, []).append(other_name)

    # Build flat pair list
    all_pairs = []
    for rel_type, mapping in relationships.items():
        for src, targets in mapping.items():
            for tgt in targets:
                all_pairs.append({"from": src, "to": tgt, "type": rel_type})

    relationships["all_pairs"] = all_pairs
    return relationships


def build_global_context(
    items: List[Dict],
    relationships: Dict,
    batch_items: Optional[List[Dict]] = None,
    project_name: str = "",
) -> str:
    """构建全局上下文（Layer 0 调用关系 + Layer 1 项目元数据）

    如果提供了 batch_items，只注入当前 batch 相关的调用关系。

    Args:
        items: 全量 items 列表
        relationships: build_relationships 返回值
        batch_items: 当前批次 items（可选）
        project_name: 项目名称

    Returns:
        全局上下文文本
    """
    context = ""

    # Index items by name
    item_index = {item["name"]: item for item in items}

    # Layer 0: 调用关系
    target_items = batch_items or items
    batch_item_names = {item["name"] for item in target_items}

    rel_context = ""
    for item_name in batch_item_names:
        # Outgoing: skill calls agents
        called_agents = relationships.get("skill_calls_agent", {}).get(item_name, [])
        if called_agents:
            rel_context += f"\n### {item_name} 调用的 Agents\n"
            for agent_name in called_agents:
                agent = item_index.get(agent_name)
                if agent:
                    rel_context += f"- **{agent_name}**: {agent.get('description', 'N/A')}\n"
                    if agent.get("tools"):
                        rel_context += f"  - 工具: {', '.join(agent['tools'])}\n"

        # Outgoing: skill calls skills
        called_skills = relationships.get("skill_calls_skill", {}).get(item_name, [])
        if called_skills:
            rel_context += f"\n### {item_name} 调用的 Skills\n"
            for skill_name in called_skills:
                skill = item_index.get(skill_name)
                if skill:
                    rel_context += f"- **{skill_name}**: {skill.get('description', 'N/A')}\n"

        # Outgoing: agent calls skills
        called_by_agent = relationships.get("agent_calls_skill", {}).get(item_name, [])
        if called_by_agent:
            rel_context += f"\n### {item_name} 调用的 Skills\n"
            for skill_name in called_by_agent:
                skill = item_index.get(skill_name)
                if skill:
                    rel_context += f"- **{skill_name}**: {skill.get('description', 'N/A')}\n"

        # Incoming (反向): 谁调用了当前 item
        incoming_callers = []
        for rel_type in ["skill_calls_agent", "skill_calls_skill", "agent_calls_skill", "agent_calls_agent"]:
            for src, targets in relationships.get(rel_type, {}).items():
                if item_name in targets and src not in batch_item_names:
                    src_item = item_index.get(src)
                    if src_item:
                        incoming_callers.append((src, src_item))

        if incoming_callers:
            rel_context += f"\n### {item_name} 的调用方\n"
            for src, src_item in incoming_callers:
                rel_context += f"- **{src}** ({src_item.get('type', 'unknown')}): {src_item.get('description', 'N/A')}\n"

    if rel_context:
        context += "## 当前批次的调用关系\n" + rel_context + "\n"

    # Layer 1: 项目元数据
    agents_count = sum(1 for i in items if "agent" in i.get("type", ""))
    skills_count = sum(1 for i in items if "skill" in i.get("type", ""))
    rules_count = sum(1 for i in items if "rule" in i.get("type", ""))
    tools_count = sum(1 for i in items if "tool" in i.get("type", "") or "command" in i.get("type", ""))
    specs_count = sum(1 for i in items if i.get("type") == "spec_doc")

    context += "## 项目信息\n"
    context += f"- 项目名称: {project_name}\n"
    context += f"- Agents 总数: {agents_count}\n"
    context += f"- Skills 总数: {skills_count}\n"
    if tools_count:
        context += f"- Tools 总数: {tools_count}\n"
    if rules_count:
        context += f"- Rules 总数: {rules_count}\n"
    if specs_count:
        context += f"- 规范文档数: {specs_count}\n"

    # Relationship summary
    all_pairs = relationships.get("all_pairs", [])
    context += f"- 调用关系总数: {len(all_pairs)}\n"

    # Isolated items（排除 spec_doc / *_rule——它们本就不参与调用关系图）
    connected = set()
    for pair in all_pairs:
        connected.add(pair["from"])
        connected.add(pair["to"])
    all_names = {i["name"] for i in items if not is_excluded_from_callgraph(i)}
    isolated = all_names - connected
    if isolated:
        context += f"- 孤立 items: {', '.join(sorted(isolated))}\n"

    return context


# ─── 内部扫描函数 ────────────────────────────────────────────

def _match_type_keyword(prefix: str, name: str) -> Optional[str]:
    """统一的类型关键字匹配（精确匹配），返回 type 字符串或 None"""
    name_lower = name.lower()
    suffix = _TYPE_KEYWORDS.get(name_lower)
    if suffix:
        return "spec_doc" if suffix == "_spec_doc" else f"{prefix}{suffix}"
    return None


def _infer_type(prefix: str, rel_path: Path, rel_dir: str = "") -> Optional[str]:
    """根据工具前缀、目录上下文和相对路径推断 item type，返回 None 表示不收录。

    逻辑：
    1. 平台目录（.github/codex、.github/claude 等）→ 用 rel_path 第一级目录推断
    2. 普通目录 → 用 rel_dir 末级目录名推断
    3. 回退 → rel_path 路径组件逐级匹配
    """
    dir_name = Path(rel_dir).name.lower() if rel_dir else ""

    # 1. 平台目录 → 用 rel_path 的第一级目录推断类型
    if dir_name in _GITHUB_PLATFORMS:
        first_part = rel_path.parts[0] if rel_path.parts else ""
        result = _match_type_keyword(prefix, first_part)
        if result:
            return result
        # 平台目录下无法识别的子目录 → 不收录
        return None

    # 2. 普通目录 → 用 dir_name 推断
    result = _match_type_keyword(prefix, dir_name)
    if result:
        return result

    # 3. 回退：路径组件逐级匹配（兼容子目录结构）
    for part in rel_path.parts[:-1]:
        result = _match_type_keyword(prefix, part)
        if result:
            return result

    # 4. 顶层 config 文件（settings.json、opencode.json 等）→ 不收录
    return None


def _scan_tool_dir(root: Path, rel_dir: str, prefix: str, items: List[Dict]) -> None:
    """递归扫描工具链目录，按子目录名推断 type。"""
    tool_dir = root / Path(rel_dir)
    if not tool_dir.exists() or not tool_dir.is_dir():
        return

    # 预先收集所有含 SKILL.md 的目录，其子文件作为 support_files，不独立收录
    skill_dirs: set = set()
    for skill_md in tool_dir.rglob("SKILL.md"):
        skill_dirs.add(skill_md.parent)

    for f in sorted(tool_dir.rglob("*")):
        if not f.is_file():
            continue
        if f.name in EXCLUDED_FILES:
            continue
        if f.suffix.lower() not in TEXT_SUFFIXES:
            continue

        # 非 SKILL.md 文件：若其父目录（或祖先目录）含 SKILL.md，则已作为 support_file 处理，跳过
        if f.name != "SKILL.md":
            if any(f.is_relative_to(sd) for sd in skill_dirs):
                continue

        rel_to_tool = f.relative_to(tool_dir)
        item_type = _infer_type(prefix, rel_to_tool, rel_dir)
        if item_type is None:
            continue

        content = f.read_text(encoding="utf-8", errors="ignore")
        desc, tools = _parse_frontmatter_lite(content)

        # SKILL.md：name 取父目录名，收集 support_files
        if f.name == "SKILL.md":
            name = f.parent.name
            support_files = []
            for sf in sorted(f.parent.rglob("*")):
                if sf.is_file() and sf != f:
                    sf_info = {
                        "path": str(sf.relative_to(root).as_posix()),
                        "name": sf.name,
                        "type": sf.suffix,
                        "size": sf.stat().st_size,
                    }
                    if sf.suffix in (".py", ".sh", ".ps1", ".bat", ".groovy"):
                        sf_info["functions"] = _extract_functions(sf)
                        sf_info["imports"] = _extract_imports(sf)
                    support_files.append(sf_info)
        else:
            name = f.stem
            support_files = []

        items.append({
            "name": name,
            "type": item_type,
            "path": str(f.relative_to(root).as_posix()),
            "description": desc or name,
            "tools": tools,
            "content": content,
            "support_files": support_files,
        })


def _scan_special_files(root: Path, items: List[Dict]) -> None:
    """扫描精确路径的特殊文件（如 copilot-instructions.md）。"""
    for rel_path, item_type in SPECIAL_FILES.items():
        f = root / Path(rel_path)
        if not f.exists():
            continue
        content = f.read_text(encoding="utf-8", errors="ignore")
        items.append({
            "name": f.stem,
            "type": item_type,
            "path": str(f.relative_to(root).as_posix()),
            "description": content.split("\n")[0][:100] if content else f.stem,
            "tools": [],
            "content": content,
            "support_files": [],
        })


def _scan_spec_docs(root: Path, items: List[Dict]) -> None:
    """全树递归扫描规范文档文件（AGENTS.md, CLAUDE.md 等）。

    扫描规则：
    1. 根目录下的 spec 文件
    2. 整个目录树中所有匹配的 spec 文件
       - 排除位于 SKILL.md 所在目录（含子目录）内的文件（属于 skill 的 support_files）
       - 已被 _scan_tool_dir 收录的同路径文件做去重跳过
    """
    # 收集所有含 SKILL.md 的目录（其子文件属于 skill 的 support_files，不应独立收录为 spec）
    skill_dirs: set = set()
    for skill_md in root.rglob("SKILL.md"):
        skill_dirs.add(skill_md.parent)

    # 去重：已收录的文件路径集合
    existing_paths = {item["path"] for item in items}

    for name in SPEC_DOC_NAMES:
        # Root level
        doc = root / name
        if doc.exists():
            doc_rel = str(doc.relative_to(root).as_posix())
            if doc_rel not in existing_paths:
                _add_spec_doc(root, doc, items)
                existing_paths.add(doc_rel)
        # 全树递归扫描（rglob）
        for doc in root.rglob(name):
            if not doc.is_file():
                continue
            # 跳过根目录（已在上面处理）
            if doc.parent == root:
                continue
            # 跳过位于 SKILL.md 目录内的文件（属于 skill 的 support_files）
            if any(doc.is_relative_to(sd) for sd in skill_dirs):
                continue
            # 去重
            doc_rel = str(doc.relative_to(root).as_posix())
            if doc_rel in existing_paths:
                continue
            _add_spec_doc(root, doc, items)
            existing_paths.add(doc_rel)


def _add_spec_doc(root: Path, doc: Path, items: List[Dict]) -> None:
    content = doc.read_text(encoding="utf-8", errors="ignore")
    # Extract first 3 paragraphs as constraint summary
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip() and not p.strip().startswith("#")]
    constraint_summary = "\n".join(paragraphs[:3]) if paragraphs else ""
    items.append({
        "name": doc.name,
        "type": "spec_doc",
        "path": str(doc.relative_to(root).as_posix()),
        "description": f"规范文档: {doc.name}",
        "tools": [],
        "content": content,
        "support_files": [],
        "constraint_summary": constraint_summary,
    })


# ─── 辅助函数 ──────────────────────────────────────────────

def _parse_frontmatter_lite(content: str) -> Tuple[str, List[str]]:
    """轻量解析 frontmatter，提取 description 和 tools"""
    desc = ""
    tools: List[str] = []

    in_fm = False
    in_tools = False
    in_block_desc = False  # 是否在读取 YAML 块标量 description（> 或 |）
    block_lines: List[str] = []

    for line in content.split("\n"):
        stripped = line.strip()
        if stripped == "---":
            if in_fm:
                break
            in_fm = True
            continue
        if in_fm:
            if in_block_desc:
                # 块标量续行：有缩进则继续收集，否则结束
                if line.startswith(" ") or line.startswith("\t"):
                    block_lines.append(stripped)
                    continue
                else:
                    # 块标量结束，拼接为单行
                    desc = " ".join(block_lines).strip()
                    in_block_desc = False
                    block_lines = []
                    # 继续处理当前行（不 continue）

            if stripped.startswith("description:"):
                raw = stripped[len("description:"):].strip().strip('"').strip("'")
                if raw in (">", "|", ">-", "|-"):
                    # YAML 块标量，后续缩进行是实际内容
                    in_block_desc = True
                    block_lines = []
                    in_tools = False
                else:
                    desc = raw
                    in_tools = False
            elif stripped.startswith("tools:"):
                in_tools = True
            elif in_tools and stripped.startswith("- "):
                tool_name = stripped[2:].strip().strip('"').strip("'")
                if tool_name and not tool_name.startswith("$"):
                    tools.append(tool_name)
            elif stripped and not stripped.startswith("-") and ":" in stripped:
                in_tools = False

    # 如果文件在块标量中结束
    if in_block_desc and block_lines:
        desc = " ".join(block_lines).strip()

    return desc, tools


def _extract_functions(filepath: Path) -> List[str]:
    """从 Python/shell 文件提取函数名"""
    try:
        content = filepath.read_text(encoding="utf-8", errors="ignore")
        if filepath.suffix == ".py":
            return re.findall(r"^\s*def\s+(\w+)", content, re.MULTILINE)[:20]
        elif filepath.suffix in (".sh", ".bat", ".ps1"):
            return re.findall(r"^\s*(?:function\s+|(\w+)\s*\(\))", content, re.MULTILINE)[:20]
    except Exception:
        pass
    return []


def _extract_imports(filepath: Path) -> List[str]:
    """从 Python 文件提取 import"""
    if filepath.suffix != ".py":
        return []
    try:
        content = filepath.read_text(encoding="utf-8", errors="ignore")
        imports = re.findall(r"^\s*(?:import|from)\s+(\S+)", content, re.MULTILINE)
        return imports[:20]
    except Exception:
        return []


def _count_by_type(items: List[Dict]) -> Dict[str, int]:
    """统计各类型数量"""
    counts: Dict[str, int] = {}
    for item in items:
        t = item.get("type", "unknown")
        counts[t] = counts.get(t, 0) + 1
    return counts
