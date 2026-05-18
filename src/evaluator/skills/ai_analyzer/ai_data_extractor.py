"""AI 配置数据提取器

扫描项目中的 AI 工具化配置文件，构建 item 目录和调用关系图。

支持的文件类型：
- Claude agents: .claude/agents/*.md
- Claude skills: .claude/skills/*/SKILL.md
- Codex agents: .codex/agents/*.toml
- Cursor rules: .cursor/rules/*.mdc, .cursor/mcp.json
- 规范文档: AGENTS.md, CLAUDE.md, **/AGENTS.md, **/CLAUDE.md
- 启发式目录: agents/, skills/, tools/ 等
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# 扫描路径配置
SCAN_PATTERNS = {
    "claude_agents": (".claude/agents", "*.md"),
    "claude_skills": (".claude/skills", "*/SKILL.md"),
    "codex_agents": (".codex/agents", "*.toml"),
    "cursor_rules": (".cursor/rules", "*.mdc"),
    "cursor_mcp": (".cursor", "mcp.json"),
    "copilot_instructions": (".github", "copilot-instructions.md"),
}

SPEC_DOC_NAMES = {"AGENTS.md", "CLAUDE.md", "ARCHITECTURE.md"}

HEURISTIC_DIRS = [
    ("agents", "Generic agents directory"),
    ("skills", "Generic skills directory"),
    ("tools", "Generic tools directory"),
    ("bots", "Generic bots directory"),
]


def scan_ai_files(project_path: str) -> Dict[str, Any]:
    """扫描项目中的 AI 配置文件

    Args:
        project_path: 项目根目录路径

    Returns:
        {
            "items": [
                {
                    "name": "item-name",
                    "type": "claude_agent|claude_skill|codex_agent|cursor_rule|cursor_mcp|spec_doc|generic_agent|generic_skill|...",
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

    # 1. Claude agents
    _scan_claude_agents(root, items)
    # 2. Claude skills
    _scan_claude_skills(root, items)
    # 3. Codex agents
    _scan_codex_agents(root, items)
    # 4. Cursor rules
    _scan_cursor_rules(root, items)
    # 5. Cursor MCP
    _scan_cursor_mcp(root, items)
    # 6. Copilot instructions
    _scan_copilot_instructions(root, items)
    # 7. Spec docs
    _scan_spec_docs(root, items)
    # 8. Heuristic directories
    _scan_heuristic_dirs(root, items)

    # Deduplicate by path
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
    specs_count = sum(1 for i in items if i.get("type") == "spec_doc")

    context += "## 项目信息\n"
    context += f"- 项目名称: {project_name}\n"
    context += f"- Agents 总数: {agents_count}\n"
    context += f"- Skills 总数: {skills_count}\n"
    if rules_count:
        context += f"- Rules 总数: {rules_count}\n"
    if specs_count:
        context += f"- 规范文档数: {specs_count}\n"

    # Relationship summary
    all_pairs = relationships.get("all_pairs", [])
    context += f"- 调用关系总数: {len(all_pairs)}\n"

    # Isolated items
    connected = set()
    for pair in all_pairs:
        connected.add(pair["from"])
        connected.add(pair["to"])
    all_names = {i["name"] for i in items}
    isolated = all_names - connected
    if isolated:
        context += f"- 孤立 items: {', '.join(sorted(isolated))}\n"

    return context


# ─── 内部扫描函数 ────────────────────────────────────────────

def _scan_claude_agents(root: Path, items: List[Dict]) -> None:
    agents_dir = root / ".claude" / "agents"
    if not agents_dir.exists():
        return
    for f in sorted(agents_dir.glob("*.md")):
        content = f.read_text(encoding="utf-8", errors="ignore")
        name = f.stem
        desc, tools = _parse_frontmatter_lite(content)
        items.append({
            "name": name,
            "type": "claude_agent",
            "path": str(f.relative_to(root).as_posix()),
            "description": desc or name,
            "tools": tools,
            "content": content,
            "support_files": [],
        })


def _scan_claude_skills(root: Path, items: List[Dict]) -> None:
    skills_dir = root / ".claude" / "skills"
    if not skills_dir.exists():
        return
    for skill_dir in sorted(skills_dir.iterdir()):
        if not skill_dir.is_dir():
            continue
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            continue
        content = skill_md.read_text(encoding="utf-8", errors="ignore")
        name = skill_dir.name
        desc, tools = _parse_frontmatter_lite(content)
        # Scan support files
        support_files = []
        for sf in sorted(skill_dir.rglob("*")):
            if sf.is_file() and sf.name != "SKILL.md":
                rel = str(sf.relative_to(root).as_posix())
                sf_info = {
                    "path": rel,
                    "name": sf.name,
                    "type": sf.suffix,
                    "size": sf.stat().st_size,
                }
                # For code files, extract function names and imports
                if sf.suffix in (".py", ".sh", ".ps1", ".bat", ".groovy"):
                    sf_info["functions"] = _extract_functions(sf)
                    sf_info["imports"] = _extract_imports(sf)
                support_files.append(sf_info)
        items.append({
            "name": name,
            "type": "claude_skill",
            "path": str(skill_md.relative_to(root).as_posix()),
            "description": desc or name,
            "tools": tools,
            "content": content,
            "support_files": support_files,
        })


def _scan_codex_agents(root: Path, items: List[Dict]) -> None:
    codex_dir = root / ".codex" / "agents"
    if not codex_dir.exists():
        return
    for f in sorted(codex_dir.glob("*.toml")):
        content = f.read_text(encoding="utf-8", errors="ignore")
        name = f.stem
        desc = _extract_toml_field(content, "description") or name
        items.append({
            "name": name,
            "type": "codex_agent",
            "path": str(f.relative_to(root).as_posix()),
            "description": desc,
            "tools": [],
            "content": content,
            "support_files": [],
        })


def _scan_cursor_rules(root: Path, items: List[Dict]) -> None:
    rules_dir = root / ".cursor" / "rules"
    if not rules_dir.exists():
        return
    for f in sorted(rules_dir.glob("*.mdc")):
        content = f.read_text(encoding="utf-8", errors="ignore")
        name = f.stem
        desc = content.split("\n")[0][:100] if content else name
        items.append({
            "name": name,
            "type": "cursor_rule",
            "path": str(f.relative_to(root).as_posix()),
            "description": desc,
            "tools": [],
            "content": content,
            "support_files": [],
        })


def _scan_cursor_mcp(root: Path, items: List[Dict]) -> None:
    mcp_file = root / ".cursor" / "mcp.json"
    if not mcp_file.exists():
        return
    content = mcp_file.read_text(encoding="utf-8", errors="ignore")
    items.append({
        "name": "cursor-mcp-config",
        "type": "cursor_mcp",
        "path": str(mcp_file.relative_to(root).as_posix()),
        "description": "Cursor MCP server configuration",
        "tools": [],
        "content": content,
        "support_files": [],
    })


def _scan_copilot_instructions(root: Path, items: List[Dict]) -> None:
    copilot_file = root / ".github" / "copilot-instructions.md"
    if not copilot_file.exists():
        return
    content = copilot_file.read_text(encoding="utf-8", errors="ignore")
    items.append({
        "name": "copilot-instructions",
        "type": "copilot_instructions",
        "path": str(copilot_file.relative_to(root).as_posix()),
        "description": content.split("\n")[0][:100] if content else "GitHub Copilot instructions",
        "tools": [],
        "content": content,
        "support_files": [],
    })


def _scan_spec_docs(root: Path, items: List[Dict]) -> None:
    for name in SPEC_DOC_NAMES:
        # Root level
        doc = root / name
        if doc.exists():
            _add_spec_doc(root, doc, items)
        # One level deep
        for sub in root.iterdir():
            if sub.is_dir() and not sub.name.startswith("."):
                doc = sub / name
                if doc.exists():
                    _add_spec_doc(root, doc, items)


def _add_spec_doc(root: Path, doc: Path, items: List[Dict]) -> None:
    content = doc.read_text(encoding="utf-8", errors="ignore")
    # Extract first 3 paragraphs as constraint summary
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip() and not p.strip().startswith("#")]
    constraint_summary = "\n".join(paragraphs[:3]) if paragraphs else ""
    items.append({
        "name": doc.stem,
        "type": "spec_doc",
        "path": str(doc.relative_to(root).as_posix()),
        "description": f"规范文档: {doc.name}",
        "tools": [],
        "content": content,
        "support_files": [],
        "constraint_summary": constraint_summary,
    })


def _scan_heuristic_dirs(root: Path, items: List[Dict]) -> None:
    for dir_name, desc in HEURISTIC_DIRS:
        hdir = root / dir_name
        if not hdir.exists() or not hdir.is_dir():
            continue
        existing_names = {i["name"] for i in items}
        for f in sorted(hdir.glob("*")):
            if not f.is_file():
                continue
            if f.suffix not in (".md", ".yaml", ".yml", ".json", ".toml", ".py"):
                continue
            rel = str(f.relative_to(root).as_posix())
            # Skip if already found by dedicated scanners
            if any(i["path"] == rel for i in items):
                continue
            content = f.read_text(encoding="utf-8", errors="ignore")
            item_type = f"generic_{dir_name.rstrip('s')}"
            items.append({
                "name": f.stem,
                "type": item_type,
                "path": rel,
                "description": content.split("\n")[0][:100] if content else f.stem,
                "tools": [],
                "content": content,
                "support_files": [],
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


def _extract_toml_field(content: str, field: str) -> Optional[str]:
    """从 TOML 内容提取字段值"""
    match = re.search(rf'^{field}\s*=\s*"(.+?)"', content, re.MULTILINE)
    if match:
        return match.group(1)
    match = re.search(rf"^{field}\s*=\s*'(.+?)'", content, re.MULTILINE)
    if match:
        return match.group(1)
    return None


def _count_by_type(items: List[Dict]) -> Dict[str, int]:
    """统计各类型数量"""
    counts: Dict[str, int] = {}
    for item in items:
        t = item.get("type", "unknown")
        counts[t] = counts.get(t, 0) + 1
    return counts
