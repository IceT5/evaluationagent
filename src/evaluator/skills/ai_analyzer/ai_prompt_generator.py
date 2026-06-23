"""AI 分析 Prompt 生成器

生成 3 轮 main rounds（概览 + 域划分 + JSON 域结构）+
batch prompts（逐 item 深入分析，支持 Tool Use）。

复用 prompt_utils.split_items_by_tokens 做批次划分。
"""

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from evaluator.skills.ai_analyzer.ai_data_extractor import is_excluded_from_callgraph
from evaluator.utils.prompt_utils import (
    estimate_token_size,
    split_items_by_tokens,
)


AI_SYSTEM_PROMPT = """你是 AI 工程化分析专家，负责分析项目中的 Agent/Skill/工具配置，识别架构关系、功能域划分与工程质量问题。

重要规则：
1. 必须使用中文输出
2. 每轮只输出当前要求的章节，不要输出其他内容
3. 等待用户指令后再输出下一章节
4. 输出格式必须严格按照要求
5. 所有分析必须基于提供的项目数据，不要凭空编造

反虚构规则（必须严格遵守）：
6. 证据中的文件路径必须是项目中实际存在的文件，不得编造或猜测路径
7. 只分析当前批次中明确列出的 item，不得编造不存在的 item
8. 调用关系仅基于提供的关系数据，不得自行推断未列出的调用关系
9. 如果信息不足以做出判断，应明确说明"数据不足"而非猜测填充
10. 问题点必须有对应证据支撑，不得凭空提出无依据的问题
"""

BATCH_TOKEN_BUDGET = 108_000  # 单批次 item 预算 (tokens * 4 ≈ chars)

# 软件工程阶段定义（Level 1 固定枚举）
PHASE_DEFINITIONS = [
    ("需求分析", "需求收集、分析、拆解相关"),
    ("架构设计", "系统架构、模块设计、技术选型相关"),
    ("代码开发与检视", "编码实现、代码审查、重构优化等开发与检视活动"),
    ("编译构建", "编译、构建、打包相关"),
    ("CI测试", "持续集成、自动化测试、质量验证相关"),
    ("文档管理", "文档编写、维护、规范制定相关"),
    ("发布部署", "发布、部署、配置、服务管理相关"),
    ("项目管理", "项目协作、Issue/PR 管理、贡献规范等项目管理活动"),
    ("其他", "无法归入以上阶段的 item，需说明无法归类的原因"),
]


def generate_ai_prompts(ai_data: Dict, output_dir: str) -> Dict[str, Any]:
    """生成 AI 分析所需的全部 prompt

    Args:
        ai_data: scan_ai_files 返回值
        output_dir: prompt 输出目录

    Returns:
        {
            "main_rounds": [round0_prompt, round1_prompt, round2_prompt],
            "main_system_prompt": str,
            "batch_files": [path1, path2, ...],
            "batch_inputs": [{batch_index, items, ...}],
            "prompt_strategy": "multi_round_with_tool_use",
            "global_context": str,
        }
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    items = ai_data.get("items", [])
    project_name = ai_data.get("project_name", "unknown")

    # Build relationships
    from evaluator.skills.ai_analyzer.ai_data_extractor import build_relationships
    relationships = build_relationships(items)

    # Build global context (full, for main rounds)
    from evaluator.skills.ai_analyzer.ai_data_extractor import build_global_context
    global_context = build_global_context(items, relationships, project_name=project_name)

    # Generate 3 main rounds
    main_rounds = [
        _generate_round_0(items, relationships, project_name),
        _generate_round_1(items, relationships, project_name),
        _generate_round_2(),
    ]

    # Generate batch prompts
    _spec_types = ("spec_doc",)
    non_spec_items = [i for i in items if i.get("type") not in _spec_types]
    spec_items = [i for i in items if i.get("type") in _spec_types]

    # Split by token budget
    batch_inputs = _generate_batch_inputs(
        non_spec_items, spec_items, relationships, global_context, project_name
    )

    # Write batch files
    batch_files = []
    for bi in batch_inputs:
        fname = f"batch_{bi['batch_index'] + 1}_of_{bi['total_batches']}.md"
        fpath = out / fname
        fpath.write_text(bi["prompt"], encoding="utf-8")
        batch_files.append(str(fpath))

    return {
        "main_rounds": main_rounds,
        "main_system_prompt": AI_SYSTEM_PROMPT,
        "batch_files": batch_files,
        "batch_inputs": batch_inputs,
        "prompt_strategy": "multi_round_with_tool_use",
        "global_context": global_context,
    }


# ─── Main Round Generators ────────────────────────────────

def _generate_round_0(items: List[Dict], relationships: Dict, project_name: str) -> str:
    """Round 0: 全局概览 + 约束识别"""
    stats = {}
    for item in items:
        t = item.get("type", "unknown")
        stats[t] = stats.get(t, 0) + 1

    spec_docs = [i for i in items if i.get("type") == "spec_doc"]
    spec_list = "\n".join(f"- {i['path']}" for i in spec_docs)

    # Relationship summary
    all_pairs = relationships.get("all_pairs", [])
    pair_count = len(all_pairs)
    isolated = _get_isolated_items(items, relationships)

    # Constraint summary from spec docs
    constraint_parts = []
    for sd in spec_docs:
        cs = sd.get("constraint_summary", "")
        if cs:
            constraint_parts.append(f"### {sd['name']}\n{cs[:500]}")
    constraint_text = "\n\n".join(constraint_parts) if constraint_parts else "无"

    type_stats = "\n".join(f"- {t}: {c}" for t, c in sorted(stats.items()))

    return f"""# AI 工程化分析 - Round 0: 全局概览

## 项目信息
- 项目名称: {project_name}
- AI 工具类型统计:
{type_stats}

## 规范文档列表
{spec_list or "无规范文档"}

## 调用关系摘要
- 调用关系总数: {pair_count}
- 孤立 items: {', '.join(isolated) if isolated else '无'}

## 规范文档约束摘要
{constraint_text}

---

请输出【项目 AI 工程化概述】章节，包含：
1. 项目 AI 工具化整体特点（使用了哪些 AI 框架/平台）
2. Agent/Skill/Config 数量与分布
3. 规范文档覆盖情况
4. 调用关系密度（是否存在孤立 item，列出孤立 item 清单）
5. 关键约束（来自规范文档的强制性要求）

约束：
- 仅使用上方提供的数据，不要编造未列出的 item 或关系
- 如果某项信息在数据中不存在，写"未检测到"而非猜测
"""


def _generate_round_1(items: List[Dict], relationships: Dict, project_name: str) -> str:
    """Round 1: 功能域划分（两层结构：阶段 + 域）"""
    # Filter: exclude spec_doc and rule types
    non_spec = [
        i for i in items
        if i.get("type") != "spec_doc" and not i.get("type", "").endswith("_rule")
    ]

    # Build item summary list
    summaries = []
    for item in non_spec:
        parts = [f"- **{item['name']}** ({item.get('type', 'unknown')}): {item.get('description', 'N/A')}"]
        if item.get("tools"):
            parts.append(f"  工具: {', '.join(item['tools'])}")
        summaries.append("\n".join(parts))

    item_list = "\n".join(summaries)

    # Relationship pairs
    all_pairs = relationships.get("all_pairs", [])
    pair_lines = [f"- {p['from']} → {p['to']} ({p['type']})" for p in all_pairs]
    pair_text = "\n".join(pair_lines) if pair_lines else "无调用关系"

    # Spec constraint summary (still include for context, even though spec is excluded from domain division)
    spec_docs = [i for i in items if i.get("type") == "spec_doc"]
    constraint_parts = []
    for sd in spec_docs:
        cs = sd.get("constraint_summary", "")
        if cs:
            constraint_parts.append(f"### {sd['name']}\n{cs[:500]}")
    constraint_text = "\n\n".join(constraint_parts) if constraint_parts else ""

    constraint_section = ""
    if constraint_text:
        constraint_section = f"""
## 规范文档约束摘要（仅供参考，规范文档不参与域划分）
{constraint_text}
"""

    # Phase definitions table
    phase_table = "| 阶段 | 说明 |\n|------|------|\n"
    phase_table += "\n".join(f"| {name} | {desc} |" for name, desc in PHASE_DEFINITIONS)

    return f"""# AI 工程化分析 - Round 1: 功能域划分（两层结构）

## 全量 Item 摘要清单（{len(non_spec)} 个，含 agent/skill/tool 等类型，不含规范文档）
{item_list}

## 调用关系（逐条）
{pair_text}
{constraint_section}
---

## Level 1: 软件工程阶段（固定枚举）

{phase_table}

---

请根据以上清单和调用关系，将所有 item 进行两层划分（阶段 → 域）。

## 两层划分规则

1. 每个 item 归入一个 (阶段, 域) 组合，item 有且仅属于一个阶段
2. 阶段下 ≥3 个 item 时，按职责划分为多个域
3. 阶段下 <3 个 item 时，跳过域划分，直接列出 items
4. 没有覆盖的阶段显式标注"该项目未涉及此阶段的 AI 工具"
5. 跨域 item 用 † 标注，在跨域列写明关联的阶段/域（格式：↔ 阶段/域）

## 跨域归属判定（B2 原则）

按 item 工作流中**大部分步骤所在场景**确定主归属，其余涉及的阶段/域标记为跨域关联。

## 输出要求

1. 先输出两层划分表格：`| 阶段 | 域名 | 包含 items | 跨域 | 说明 |`
   - 对于跨域 item，在"包含 items"列中 item 名称后标注 †，在"跨域"列填写关联的阶段/域
2. 再输出每个有域的阶段中各域的展开说明
3. 末尾输出校验：
   ```
   阶段覆盖：X/9 个阶段有 item 覆盖
   已划分 N 个 item / 扫描总计 M 个
   ```
   N ≠ M 则必须补全后再继续

## 约束

- 不得遗漏任何 item，即使不同平台的同名 item（如 claude_agent 与 codex_agent）功能相似，也必须全部纳入域划分
- 域划分仅基于上方列出的 item 和调用关系
- 不得编造未列出的 item 或调用关系
- 仅使用上方阶段枚举表中的阶段名称
- 校验行中 N 必须等于 M，否则补全后重新输出
"""


def _generate_round_2() -> str:
    """Round 2: JSON 域结构（纯格式转换）"""
    return """# AI 工程化分析 - Round 2: JSON 域结构

⚠️ 重要：JSON 中的 items 必须与 Round 1 完全一致，不得遗漏任何 item。

请将 Round 1 的功能域划分转换为 JSON 格式。

这是格式转换，不是重新设计。禁止合并域、重命名域、重新分类、改变阶段归属。

【强制要求】必须且只能使用以下 HTML 注释标记包裹 JSON，禁止使用 ```json 代码块：
<!-- AI_DOMAIN_JSON
{ ... }
AI_DOMAIN_JSON -->

JSON 结构：
<!-- AI_DOMAIN_JSON
{
  "domains": [
    {
      "id": "domain-xxx",
      "phase": "阶段名",
      "name": "域名称",
      "items": [
        {"name": "item-name", "type": "agent|skill|tool", "description": "..."}
      ]
    }
  ],
  "ungrouped_phases": [
    {
      "phase": "阶段名",
      "reason": "本阶段 item 较少，未做进一步域划分",
      "items": [
        {"name": "item-name", "type": "agent|skill|tool", "description": "..."}
      ]
    }
  ],
  "empty_phases": [
    {"phase": "阶段名", "reason": "该项目未涉及此阶段的 AI 工具"}
  ],
  "cross_domain_items": [
    {"name": "item-name", "primary": "阶段/域名", "secondary": "阶段/域名", "reason": "判定理由"}
  ],
  "cross_domain_links": [
    {"source": "domain-a", "target": "domain-b", "reason": "..."}
  ]
}
AI_DOMAIN_JSON -->

规则：
1. domains：Round 1 中有子域的阶段，每个域必须保留 phase 字段
2. ungrouped_phases：Round 1 中未划分子域的阶段，直接放 items
3. empty_phases：Round 1 中标注为空的所有阶段
4. cross_domain_items：Round 1 中标注 † 的跨域 item，primary 是主归属，secondary 是跨域关联
5. cross_domain_links：域间调用关系
6. 跨域 item 在 domains 的 items 中仍需出现（归属主域），同时在 cross_domain_items 中重复记录
7. **item 完整性**：JSON 中所有 domains[*].items 和 ungrouped_phases[*].items 的 item 总数必须与 Round 1 列出的 item 总数完全一致，不得遗漏

注意：只输出上述标记包裹的 JSON，不要输出任何其他内容。
"""


# ─── Batch Prompt Generators ──────────────────────────────

def _generate_batch_inputs(
    non_spec_items: List[Dict],
    spec_items: List[Dict],
    relationships: Dict,
    global_context: str,
    project_name: str,
) -> List[Dict[str, Any]]:
    """生成分批输入

    Args:
        non_spec_items: 非规范文档 items
        spec_items: 规范文档 items
        relationships: 调用关系
        global_context: 全局上下文
        project_name: 项目名

    Returns:
        批次输入列表
    """
    batches = []

    # Split non-spec items by token budget
    def get_item_size(item: Dict) -> int:
        size = 1000  # template overhead
        size += len(item.get("content", ""))
        for sf in item.get("support_files", []):
            if sf.get("type") in (".py", ".sh"):
                size += 500  # summary mode
            elif sf.get("size", 0) < 50 * 1024:
                size += sf.get("size", 0)
            else:
                size += 10000
        return size

    fixed_overhead = estimate_token_size(global_context) * 4 + 5000  # template + tool use guide

    non_spec_batches = split_items_by_tokens(
        items=non_spec_items,
        get_size_fn=get_item_size,
        budget=BATCH_TOKEN_BUDGET * 4,  # chars
        fixed_overhead=fixed_overhead,
        max_items=1,  # 每个 item 独立 batch，避免 LLM 偷懒跳过后续 items
    )

    # Each spec_doc as its own batch to prevent LLM laziness in large monorepos
    for spec_item in spec_items:
        non_spec_batches.append([spec_item])

    total_batches = len(non_spec_batches)

    all_items = non_spec_items + spec_items

    for idx, batch in enumerate(non_spec_batches):
        is_spec_batch = all(i.get("type") == "spec_doc" for i in batch)
        prompt = _build_batch_prompt(batch, relationships, global_context, all_items, project_name, idx, total_batches, is_spec_batch)
        batches.append({
            "batch_index": idx,
            "total_batches": total_batches,
            "items": batch,
            "prompt": prompt,
            "is_spec_batch": is_spec_batch,
        })

    return batches


def _build_batch_prompt(
    batch_items: List[Dict],
    relationships: Dict,
    global_context: str,
    all_items: List[Dict],
    project_name: str,
    batch_idx: int,
    total_batches: int,
    is_spec_batch: bool,
) -> str:
    """构建单个 batch prompt"""
    from evaluator.skills.ai_analyzer.ai_data_extractor import build_global_context

    # Build batch-specific global context (需要全量 items 构建 item_index 查找关系中的对方)
    batch_context = build_global_context(
        all_items,
        relationships,
        batch_items,
        project_name,
    )

    # Build item capsules
    capsules = []
    for item in batch_items:
        capsule = _build_item_capsule(item)
        capsules.append(capsule)

    items_text = "\n\n".join(capsules)

    if is_spec_batch:
        output_format = _spec_doc_output_format()
    else:
        output_format = _normal_item_output_format()

    # Tool list for tool use
    tool_guide = _tool_use_guide()

    return f"""# AI 工程化分析 - Batch {batch_idx + 1}/{total_batches}

项目：{project_name}

## 全局上下文

{batch_context}

## 当前批次对象

{items_text}

## 输出要求

{output_format}

## 可用工具与使用策略

{tool_guide}
"""


def _build_item_capsule(item: Dict) -> str:
    """构建单个 item 的分析 capsule"""
    parts = [
        f"### {item['name']}",
        f"- 类型: {item.get('type', 'unknown')}",
        f"- 路径: {item.get('path', 'N/A')}",
        f"- 描述: {item.get('description', 'N/A')}",
    ]

    if item.get("tools"):
        parts.append(f"- Tools: {', '.join(item['tools'])}")

    support_files = item.get("support_files", [])
    if support_files:
        parts.append(f"- 支撑文件({len(support_files)}): {', '.join(sf['name'] for sf in support_files)}")

    parts.append("- 内容:")
    content = item.get("content", "")
    if content:
        parts.append(f"```\n{content}\n```")

    # Support file details (summary mode for code, full for small configs)
    if support_files:
        sf_parts = []
        for sf in support_files:
            if sf.get("type") in (".py", ".sh", ".ps1", ".bat", ".groovy"):
                # Summary: functions + imports + preview
                funcs = sf.get("functions", [])
                imports = sf.get("imports", [])
                sf_text = f"**{sf['name']}** ({sf.get('size', 0)} bytes)"
                if funcs:
                    sf_text += f"\n  函数: {', '.join(funcs[:20])}"
                if imports:
                    sf_text += f"\n  Imports: {', '.join(imports[:20])}"
                sf_parts.append(sf_text)
            elif sf.get("size", 0) < 50 * 1024:
                # Small config: full content
                try:
                    sf_content = Path(sf["path"]).read_text(encoding="utf-8", errors="ignore")
                    sf_parts.append(f"**{sf['name']}** ({sf.get('size', 0)} bytes):\n```\n{sf_content}\n```")
                except Exception:
                    sf_parts.append(f"**{sf['name']}** ({sf.get('size', 0)} bytes): [读取失败]")
            else:
                # Large config: preview
                try:
                    sf_content = Path(sf["path"]).read_text(encoding="utf-8", errors="ignore")[:10000]
                    sf_parts.append(f"**{sf['name']}** ({sf.get('size', 0)} bytes, 截断):\n```\n{sf_content}\n...```")
                except Exception:
                    sf_parts.append(f"**{sf['name']}** ({sf.get('size', 0)} bytes): [读取失败]")

        if sf_parts:
            parts.append("- 支撑文件内容:")
            parts.extend(sf_parts)

    return "\n".join(parts)


def _normal_item_output_format() -> str:
    """普通 item 的输出格式"""
    return """### 对于普通 item（agent/skill/config），输出以下结构：

## {item_name}

### 职责
[一句话描述该 item 的核心职责，不超过 50 字]

### 边界
[一句话描述该 item 不负责什么，不超过 50 字]

### 详细分析
[多段落深入分析，可包含：
- 实现机制与设计意图
- 配置解读
- 与其他 item 的交互细节
- 工程质量观察
- 潜在风险或改进空间
不限篇幅，按实际分析深度输出
禁止：不要逐步复述工作流步骤或列举所有配置参数，应提炼核心洞察]

### 调用关系
- **调用**：[列出该 item 调用的其他 item，如无则写"无"]
- **被调用**：[列出调用该 item 的其他 item，如无则写"无"]

### 问题点（强制分级）
[如无问题，写"无明显问题"；如有问题，逐条列出并标注严重性]
- **[Critical]** 问题1：[影响功能正确性或安全性的问题]
- **[Major]** 问题2：[影响可维护性或一致性的问题]
- **[Minor]** 问题3：[影响可读性或规范性的问题]

严重性分级标准（只能使用以下三个级别，禁止使用其他级别）：
- Critical：影响功能正确性或安全性（如供应链风险、悬空引用）
- Major：影响可维护性或一致性（如重复定义、文档过时）
- Minor：影响可读性或规范性（如命名不一致、注释缺失）

### 证据
- `.claude/skills/pr-review/SKILL.md:42` [关键片段或说明]

证据格式要求：
- 文件路径必须是相对于项目根目录的相对路径
- 行号不强制（可以给出，但不强制要求）

---

重要：
1. 每个 item 必须包含对应的所有章节
2. "职责"和"边界"必须是一句话，不要展开
3. "详细分析"不限篇幅，按实际深度输出
4. "问题点"如果没有，明确写"无明显问题"
5. "证据"必须包含具体路径
6. 不分析未出现在当前批次的对象
7. 证据路径必须是项目中实际存在的文件，优先使用 read_file 工具验证路径存在性
8. 调用关系仅使用"全局上下文"中列出的关系数据，不要自行推断"""


def _spec_doc_output_format() -> str:
    """规范文档的输出格式"""
    return """### 对于规范文档（spec_doc 类型），输出以下结构：

## {spec_doc_name}（规范文档）

### 职责与适用范围
[这份文档的目标受众和适用范围]

### 架构设计约束
[描述的系统架构和设计原则]

### 特性设计
[描述的功能特性和设计决策]

### 工作流约束
[描述的开发流程和操作规范]

### 质量门禁
[描述的质量标准和检查点]

重要：
1. 每个 item 必须包含对应的所有章节
2. 直接从文档内容中提取，不做跨 item 的一致性比对
3. 证据必须包含具体路径"""


def _tool_use_guide() -> str:
    """Tool Use 使用指南"""
    return """你可以调用以下工具获取信息，但请遵循"按需查询、避免冗余"原则。

### 可用工具（5 个）

1. **list_items(item_type)** - 列出所有 AI items（skill/agent/rule/command）
2. **list_files(dir_path, recursive)** - 列出目录下文件的元信息
3. **read_file(path, start_line, end_line, max_chars)** - 读取文件原始文本
4. **search_keyword(keyword, scope, context_lines)** - 搜索关键词
5. **get_relationships(item_name)** - 获取预提取的调用关系

### 推荐的分析流程

对每个 item：
1. 先调用 `read_file` 和 `get_relationships` 获取基本信息
2. 如果基本信息足够，直接输出分析
3. 如果需要更多信息，按需调用其他 tools

### Tool Call 约束

1. **每个 item 最多 20 次 tool call**
2. **优先使用批量查询**
3. **避免重复查询**
4. **目标驱动，不要无目的探索"""


def _get_isolated_items(items: List[Dict], relationships: Dict) -> List[str]:
    """获取孤立 items（无任何调用关系，排除 spec_doc / *_rule）"""
    connected = set()
    for pair in relationships.get("all_pairs", []):
        connected.add(pair["from"])
        connected.add(pair["to"])
    all_names = {i["name"] for i in items if not is_excluded_from_callgraph(i)}
    return sorted(all_names - connected)
