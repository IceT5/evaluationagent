# AI 分析子图实现计划

> 📌 历史实现计划文档。所述 AI 分析子图（`agents/ai/`、`ai_*` state 字段、AI 子图节点）已全部落地。最新架构以 [ARCHITECTURE.md](../ARCHITECTURE.md) §3.6 为准。

## Context

基于对 F:/code 下多个项目（pytorch、TensorRT-LLM、cccl、glmtrace）的深入分析，发现当前设计文档中的"规范文档作为全局上下文注入"策略存在问题：规范文档与 skill/agent 分析关联性弱，真正有用的上下文是 agents/skills 清单、调用关系、项目元数据。

目标：实现 `docs/ai-analysis-feature-design.md` 中的 AI 分析子图，采用 Layer 0/1/2 注入、Layer 3 独立处理的分层策略，完全镜像 CICD 子图的集成模式。

**当前状态**（已确认）：
- `state.py` 无任何 `ai_*` 字段
- `main_graph.py` / `routes.py` 无 `ai` 节点与 `route_after_ai`
- token/split 工具散落在 `ci_diagram_generator.py`，未提取为共享模块
- `src/evaluator/agents/ai/` 目录不存在

---

## 全局上下文分层设计（调整后）

```
Layer 0 - 调用关系（精准名称匹配 + 连字符适配，~1,500 tokens）
  精准匹配所有 agent/skill 名称，构建 relationships 图
  正则模式：(?<![\\w-]){name}(?![\\w-])，确保 'pr-review' 不被 'my-pr-review-tool' 误匹配
  批次分析时按需注入当前 batch items 的正向 + 反向调用关系：
    正向（我调用了谁）：
    - skill 调用的 agents（含 description + tools）
    - skill 调用的其他 skills（含 description）
    - agent 调用的 skills（含 description）
    反向（谁调用了我）：
    - agent 被哪些 skills 调用
    - skill 被哪些 agents 调用
    - skill 被哪些其他 skills 调用
  反向索引由程序从正向关系运行时反推，不额外落盘

Layer 1 - 项目元数据（轻量摘要，~500 tokens）
  项目名称、工具类型、agents/skills 总量
  从 AGENTS.md 前 3 段提取技术关键词

Layer 2 - 规范文档（不注入 skill/agent 分析 batch）
  作为独立分析对象，在 spec 分析阶段处理
  引用关系通过 Layer 0 的 doc_to_skill 关系图传递
```

**关键调整**：
- 去掉原 Layer 0 的同级清单全量注入（用户反馈：Layer 1 已经会注入涉及到的关系，无需重复）
- Layer 1 改为 Layer 0，使用连字符适配正则（`(?<![\\w-]){name}(?![\\w-])`）
- 全局上下文固定开销降至 ~2,000 tokens（Layer 0 + Layer 1）
- 单批次 item 预算提升至 ~108,000 tokens

**Token 预算**：llm_max_tokens=131,072，输出预留 20,000，输入预算 111,072，全局上下文固定开销 ~2,000，单批次 item 预算 ~108,000。pytorch labels.json（36KB，~9,000 tokens）在此预算下不需要截断。

---

## 实施方案（6 个 Phase，串行）

### Phase 0：提取共享 token 工具

**新建** `src/evaluator/utils/prompt_utils.py`
- `estimate_token_size(text: str) -> int`：`len(text) // 4`，从 `ci_diagram_generator.py` 提取
- `split_items_by_tokens(items, get_text_fn, budget) -> List[List]`：通用分批，镜像 `_split_workflows_by_tokens`
- `markdown_to_html(content: str) -> str`：从现有报告生成逻辑提取

**修改** `src/evaluator/skills/ci_analyzer/ci_diagram_generator.py`
- `_split_workflows_by_tokens` 内部改为调用 `prompt_utils.split_items_by_tokens`（保持签名不变）

---

### Phase 1：新增 State 字段

**修改** `src/evaluator/state.py`，在 `EvaluatorState` 末尾添加：

```python
# ========== AI 分析 ==========
ai_data: Optional[Dict]
ai_data_path: Optional[str]
ai_item_count: int
ai_strategy: Optional[str]
ai_global_context: Optional[str]
ai_main_rounds: List[str]
ai_main_system_prompt: str
ai_batch_files: List[str]
ai_prompt_strategy: str
ai_llm_responses: List[Dict[str, Any]]
ai_rounds_data: Optional[Dict[str, Any]]
ai_batch_outputs_data: Optional[Dict[str, Any]]
ai_batch_input_context: Optional[Dict[str, Any]]
ai_assembled_data: Optional[Dict[str, Any]]
ai_item_summary_cards: Optional[List[Dict[str, Any]]]
ai_domain_mapping_data: Optional[Dict[str, Any]]
ai_organized_domain_details: Optional[Dict[str, Any]]
ai_validation_result: Optional[Dict[str, Any]]
ai_contract_check_result: Optional[Dict[str, Any]]
ai_retry_result: Optional[Dict[str, Any]]
ai_failure_data: Optional[Dict[str, Any]]
ai_report_contract: Optional[Dict[str, Any]]
ai_analysis_summary: Optional[Dict]
ai_report_md: Optional[str]
ai_report_html: Optional[str]
ai_retry_count: int
```

**字段设计原则**：
- 不设置 `ai_analysis` 汇总字段（避免 CICD 的冗余元数据包袱）
- 各节点直接从 state 读取所需字段（`ai_report_md`、`ai_domain_mapping_data` 等）
- `ai_analysis_summary` 是 summary 节点的直接产出，包含 scores/strengths/weaknesses/recommendations
- 去掉 `ai_merged_response`（不需要 CICD 风格的 merged_response，batch 输出直接存入 `ai_assembled_data`）
- 去掉 `ai_report_artifacts`（report 直接从 `ai_assembled_data` + `ai_analysis_summary` 构建）

---

### Phase 2：新建 AI Skill 层

**新建** `src/evaluator/skills/ai_analyzer/ai_data_extractor.py`

核心函数：
- `scan_ai_files(project_path: str) -> Dict`：扫描 Layer 0-2 文件，构建 item 目录
  - Claude agents：`.claude/agents/*.md`（frontmatter 提取）
  - Claude skills：`.claude/skills/*/SKILL.md`（frontmatter + 支撑文件扫描）
  - Codex agents：`.codex/agents/*.toml`
  - Cursor rules：`.cursor/rules/*.mdc`、`.cursor/mcp.json`
  - 启发式目录：`agents/`、`skills/`、`tools/` 等
  - **规范文档（作为特殊 item 类型 `spec_doc`）**：`AGENTS.md`、`CLAUDE.md`、`**/AGENTS.md`、`**/CLAUDE.md`
- `build_relationships(items: Dict) -> Dict`：精准名称匹配，正则 `(?<![\\w-]){name}(?![\\w-])`，构建 `skill_calls_agent`、`agent_calls_skill`、`skill_calls_skill` 关系图
  - **只提取代码中的显式引用（正式关系）**
  - batch 分析时 LLM 可以补充语义关联（软关系），但不强制
- `build_global_context(items: Dict, relationships: Dict, batch_items: List) -> str`：生成 Layer 0+1 注入文本（~2,000 tokens）

**证据格式要求（优化1）**：
- 文件路径必须是相对于项目根目录的相对路径（如 `.claude/skills/pr-review/SKILL.md`）
- 行号不强制（LLM 可以给出，但不强制要求）
- 示例：`.claude/skills/pr-review/SKILL.md:42` 或 `.claude/agents/code-reviewer.md`

**全局上下文构建逻辑**（只注入当前 batch 相关的调用关系）：

```python
def build_global_context(items, relationships, batch_items, project_name):
    """构建全局上下文（Layer 0 调用关系 + Layer 1 项目元数据）"""
    context = ""
    batch_item_names = [item["name"] for item in batch_items]
    
    # Layer 0: 当前 batch 的调用关系（按需注入）
    rel_context = ""
    for item_name in batch_item_names:
        # skill 调用的 agents
        called_agents = relationships["skill_calls_agent"].get(item_name, [])
        if called_agents:
            rel_context += f"\n### {item_name} 调用的 Agents\n"
            for agent_name in called_agents:
                agent = find_item_by_name(items["agents"], agent_name)
                if agent:
                    rel_context += f"- **{agent_name}**: {agent['description']}\n"
                    if agent.get("tools"):
                        rel_context += f"  - 工具: {', '.join(agent['tools'])}\n"
        
        # skill 调用的其他 skills
        called_skills = relationships["skill_calls_skill"].get(item_name, [])
        if called_skills:
            rel_context += f"\n### {item_name} 调用的 Skills\n"
            for skill_name in called_skills:
                skill = find_item_by_name(items["skills"], skill_name)
                if skill:
                    rel_context += f"- **{skill_name}**: {skill['description']}\n"
        
        # agent 调用的 skills
        called_skills = relationships["agent_calls_skill"].get(item_name, [])
        if called_skills:
            rel_context += f"\n### {item_name} 调用的 Skills\n"
            for skill_name in called_skills:
                skill = find_item_by_name(items["skills"], skill_name)
                if skill:
                    rel_context += f"- **{skill_name}**: {skill['description']}\n"
    
    if rel_context:
        context += "## 当前批次的调用关系\n" + rel_context + "\n"
    
    # Layer 1: 项目元数据
    context += "## 项目信息\n"
    context += f"- 项目名称: {project_name}\n"
    context += f"- Agents 总数: {len(items.get('agents', []))}\n"
    context += f"- Skills 总数: {len(items.get('skills', []))}\n"
    
    return context
```

**调用关系提取**（精准名称匹配 + 连字符适配）：

```python
import re

def build_relationships(items):
    """精准名称匹配，支持含连字符的名称"""
    all_agent_names = [a["name"] for a in items.get("agents", [])]
    all_skill_names = [s["name"] for s in items.get("skills", [])]
    
    relationships = {
        "skill_calls_agent": {},
        "agent_calls_skill": {},
        "skill_calls_skill": {},
    }
    
    def name_pattern(name):
        # 连字符适配：(?<![\\w-]){name}(?![\\w-])
        return rf'(?<![\w-]){re.escape(name)}(?![\w-])'
    
    for skill in items.get("skills", []):
        content = Path(skill["path"]).read_text(encoding="utf-8", errors="ignore")
        
        for agent_name in all_agent_names:
            if re.search(name_pattern(agent_name), content):
                relationships["skill_calls_agent"].setdefault(skill["name"], []).append(agent_name)
        
        for other_skill_name in all_skill_names:
            if other_skill_name != skill["name"]:
                if re.search(name_pattern(other_skill_name), content):
                    relationships["skill_calls_skill"].setdefault(skill["name"], []).append(other_skill_name)
    
    for agent in items.get("agents", []):
        content = Path(agent["path"]).read_text(encoding="utf-8", errors="ignore")
        
        for skill_name in all_skill_names:
            if re.search(name_pattern(skill_name), content):
                relationships["agent_calls_skill"].setdefault(agent["name"], []).append(skill_name)
    
    return relationships
```

**新建** `src/evaluator/skills/ai_analyzer/ai_prompt_generator.py`
- `generate_ai_prompts(ai_data: Dict, output_dir: str) -> Dict`：生成 3 轮 main rounds（概览 + 域划分 + JSON 域结构）+ item batch prompts
- 复用 `prompt_utils.split_items_by_tokens` 做批次划分（budget = 108,000 tokens）
- 每个 batch prompt 预注入 Layer 0+1 全局上下文（~2,000 tokens）
- 按 Item Capsule 提取策略构建每个 item 的完整输入（主定义文件 + support artifacts）

---

## AI 多轮分析设计（3 主轮 + Batch + Final Summary）

**核心差异**：AI 分析不像 CICD 有天然的"阶段→架构图→调用树"刚需链路，更适合精简主流程。

**执行顺序**：3 轮 main → batch（并发）→ Final Summary（独立单轮）

**设计原则**：
- main 负责全局认知（概览、域划分、JSON 契约）
- batch 负责逐 item 深入分析（结构化输出）
- Final Summary 消费 batch 摘要卡片，产出评分与建议

### System Prompt

```
你是 AI 工程化分析专家，负责分析项目中的 Agent/Skill/工具配置，识别架构关系、功能域划分与工程质量问题。

重要规则：
1. 必须使用中文输出
2. 每轮只输出当前要求的章节，不要输出其他内容
3. 等待用户指令后再输出下一章节
4. 输出格式必须严格按照要求
5. 所有分析必须基于提供的项目数据，不要凭空编造
```

---

### Round 0：全局概览 + 约束识别

**Prompt 输入**：
- 项目名称
- AI 工具类型统计（Claude agents/skills、Codex agents、Cursor rules 等）
- 各类 item 数量
- 规范文档列表（仅路径，不注入全文）
- 关系图摘要（调用对数统计 + 孤立 item 列表）
- 规范文档约束摘要（从 spec_docs 提取前 3 段关键约束，如有）

**Prompt 要求**：
```
请输出【项目 AI 工程化概述】章节，包含：
1. 项目 AI 工具化整体特点（使用了哪些 AI 框架/平台）
2. Agent/Skill/Config 数量与分布
3. 规范文档覆盖情况
4. 调用关系密度（是否存在孤立 item）
5. 关键约束与初步风险点
```

**预期输出**：`## AI 工程化概述` 章节（纯文本）

**解析**：原样存入 `ai_overview`

**Token 估算**：~3,000-5,000

---

### Round 1：功能域划分

**Prompt 输入**：
- 全量 item 摘要清单（name + type + description + tools）
- 关系图摘要（逐条列出 A→B）
- 规范文档约束摘要（如有，从 spec_docs 提取前 3 段关键约束）

**Prompt 要求**：
```
请根据以上清单和调用关系，将所有 item 划分为功能域。

输出要求：
1. 先输出功能域划分表格（| 域名 | 包含 items | 说明 |）
2. 再输出每个域的展开说明

约束：
- 每个 item 只能属于一个域
- 不得遗漏任何 item
- 域数量 2-8 个
```

**预期输出**：`## 功能域划分` 章节（表格 + 逐域说明）

**解析**：原样存入 `ai_domain_division`

**Token 估算**：~3,000-5,000

---

### Round 2：JSON 域结构

**Prompt 输入**：无新数据，基于 Round 1 的会话上下文

**Prompt 要求**：
```
请将 Round 1 的功能域划分转换为 JSON 格式。

这是格式转换，不是重新设计。禁止合并域、重命名域、重新分类。

必须使用以下标记包裹：
<!-- AI_DOMAIN_JSON
{ ... }
AI_DOMAIN_JSON -->

JSON 结构：
{
  “domains”: [
    {
      “id”: “domain-xxx”,
      “name”: “域名称”,
      “items”: [
        {“name”: “item-name”, “type”: “agent|skill|config”, “description”: “...”}
      ]
    }
  ],
  “cross_domain_links”: [
    {“source”: “domain-a”, “target”: “domain-b”, “reason”: “...”}
  ]
}
```

**预期输出**：`<!-- AI_DOMAIN_JSON ... AI_DOMAIN_JSON -->` 包裹的 JSON

**解析**：提取 JSON 存入 `ai_domain_mapping_data`（类比 CICD 的 `architecture_json`）

**Token 估算**：~2,000-4,000

---

### Batch N：逐批深入分析（3 轮 main 完成后执行）

**执行时机**：3 轮 main 全部完成后，batch 内部并发执行

**特殊处理（优化4）**：规范文档（`spec_doc` 类型）单独成一个 batch（或放在最后一个 batch），使用独立的输出格式

**Prompt 构成**：
```
# AI 工程化分析 - Batch {i}/{total}

项目：{project_name}

## 全局上下文（Layer 0 + Layer 1）

### 当前批次的调用关系（Layer 0）
#### {item_name} 调用的 Skills/Agents
- ...
#### {item_name} 被以下 Skills/Agents 调用
- ...

### 项目信息（Layer 1）
- 项目名称: ...
- Agents 总数: ...
- Skills 总数: ...

## 当前批次对象

### 1. {name}
- 类型: {type}
- 路径: {path}
- 描述: {description}
- Tools: {tools}（如有）
- 支撑文件({count}): {file1}, {file2}, ...（如有）
- 内容:
（主定义文件全文）
- 支撑文件内容:
（按提取策略分级展示，详见”Item Capsule 提取策略”）

## 输出要求

### 对于普通 item（agent/skill/config），输出以下结构：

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
不限篇幅，按实际分析深度输出]

### 调用关系
- **调用**：[列出该 item 调用的其他 item，如无则写”无”]
- **被调用**：[列出调用该 item 的其他 item，如无则写”无”]

### 问题点（优化3：强制分级）
[如无问题，写”无明显问题”；如有问题，逐条列出并标注严重性]
- **[Critical]** 问题1：[影响功能正确性或安全性的问题]
- **[Major]** 问题2：[影响可维护性或一致性的问题]
- **[Minor]** 问题3：[影响可读性或规范性的问题]

严重性分级标准：
- Critical：影响功能正确性或安全性（如供应链风险、悬空引用）
- Major：影响可维护性或一致性（如重复定义、文档过时）
- Minor：影响可读性或规范性（如命名不一致、注释缺失）

### 证据（优化1：相对路径）
- `.claude/skills/pr-review/SKILL.md:42` [关键片段或说明]
- `.claude/agents/code-reviewer.md` [关键片段或说明]

证据格式要求：
- 文件路径必须是相对于项目根目录的相对路径
- 行号不强制（可以给出，但不强制要求）

---

### 对于规范文档（spec_doc 类型），输出以下结构（优化4）：

## {spec_doc_name}（规范文档）

### 职责与适用范围
[这份文档的目标受众和适用范围]

### 架构设计约束
[描述的系统架构和设计原则]

### 工作流约束
[描述的开发流程和操作规范]

### 质量门禁
[描述的质量标准和检查点]

### 与实际 items 的一致性
[规范文档的要求与实际 agent/skill 实现是否一致？有哪些偏差？]

重要：
1. 每个 item 必须包含对应的所有章节
2. “职责”和”边界”必须是一句话，不要展开
3. “详细分析”不限篇幅，按实际深度输出
4. 规范文档的”与实际 items 的一致性”是最有价值的部分
4. “问题点”如果没有，明确写”无明显问题”
5. “证据”必须包含具体路径
6. 不分析未出现在当前批次的对象
```

**预期输出**：逐 item 的固定结构化 markdown

**Token 估算**：~50,000-108,000（单批次预算）

---

### Batch 输出的双重消费

Batch 输出的所有字段同时服务两个消费方：

1. **最终报告**：消费全部字段（职责 + 边界 + 详细分析 + 调用关系 + 问题点 + 证据），按 domain 分组，完整呈现为章节内容
2. **Final Summary Round**：只消费精炼字段（职责、边界、问题点数量、证据数），生成全局评分和建议

数据源是同一份，不存在”报告走一套、summary 走另一套”的割裂。

**Merge 阶段提取摘要卡片**：
```python
# 从 batch 输出中提取每个 item 的摘要卡片
card = {
    “name”: item_name,
    “responsibility”: _extract_section(content, “职责”),
    “boundary”: _extract_section(content, “边界”),
    “issues”: _extract_issues(content),        # 问题点列表
    “evidence_count”: _count_evidence(content), # 证据数
    “detail_markdown”: _extract_section(content, “详细分析”),  # 报告用
}
```

---

### Final Summary Round：汇总发现与建议（独立 LLM 单轮调用）

**执行时机**：merge 完成后，独立发起一次 LLM 调用

**Prompt 输入构建**：
- domain 结构 JSON（~2,000 tokens）
- 每个 item 的摘要卡片，按 domain 分组展示：
  - name + type + domain + 职责一句话 + 问题点（如有，最多展示 2 个）+ 证据数
  - 50 个 item 约 ~10,000-15,000 tokens
- **规范文档分析结果（优化4）**：从 batch 中规范文档的分析结果提取
- 全局统计（item 总数、有问题 item 数、孤立 item 数）

**大项目压缩策略**：
- 不传 batch 原始输出，只传摘要卡片
- 每个 item ~100-200 tokens，50 个 item 约 ~10,000 tokens
- 总输入控制在 ~15,000-20,000 tokens

**Prompt 要求**：
```
请输出 JSON 格式的评分与建议，用 ```json 包裹。

{
  “scores”: {
    “architecture_design”: {“score”: 8, “rationale”: “...”},
    “modularity”: {“score”: 7, “rationale”: “...”},
    “documentation”: {“score”: 6, “rationale”: “...”},
    “reusability”: {“score”: 7, “rationale”: “...”},
    “maintainability”: {“score”: 6, “rationale”: “...”}
  },
  “strengths”: [
    {“title”: “...”, “description”: “...”, “evidence”: “...”}
  ],
  “weaknesses”: [
    {“title”: “...”, “description”: “...”, “impact”: “...”, “suggestion”: “...”}
  ],
  “recommendations”: [
    {“priority”: “high|medium|low”, “content”: “...”, “expected_benefit”: “...”}
  ],
  “spec_analysis”: {
    “consistency”: “规范文档与实际实现的一致性评估”,
    “gaps”: [“规范文档中缺失的内容”],
    “deviations”: [“实际实现与规范文档的偏差”]
  },
  “notable_observations”: [
    {
      “type”: “isolated_items”,
      “items”: [“skill-foo”],
      “note”: “以下 item 未被其他 item 引用，建议核实是否为预期设计”
    }
  ],
  “structural_features”: {
    “isolated_items”: [...],
    “cycles”: [...],
    “total_items”: N,
    “total_relationships”: M
  }
}

评分维度（优化5：轻量级锚点）：

architecture_design（Agent/Skill 职责划分）：
  9-10: 职责清晰，分层合理，无循环依赖
  7-8:  大部分职责清晰，有少量边界模糊
  5-6:  职责划分存在明显重叠或遗漏
  3-4:  职责混乱，需要系统性重构
  1-2:  无明确职责划分

modularity（模块化程度）：
  9-10: 高内聚低耦合，skill 可独立复用
  7-8:  大部分模块化良好，有少量耦合
  5-6:  存在明显耦合，复用困难
  3-4:  模块化程度低，改动影响面大
  1-2:  无模块化设计

documentation（规范文档覆盖度）：
  9-10: 规范文档完整，与实现高度一致
  7-8:  规范文档基本完整，有少量偏差
  5-6:  规范文档不完整或与实现有明显偏差
  3-4:  规范文档严重缺失或过时
  1-2:  无规范文档

reusability（Skill 复用程度）：
  9-10: Skill 被多个 agent 复用，无重复实现
  7-8:  大部分 skill 有复用，少量重复
  5-6:  存在明显重复实现
  3-4:  大量重复，复用率低
  1-2:  无复用设计

maintainability（配置可维护性）：
  9-10: 配置清晰，易于修改和扩展
  7-8:  大部分配置可维护，有少量硬编码
  5-6:  存在明显的硬编码或配置分散
  3-4:  配置混乱，修改风险高
  1-2:  配置不可维护
```

**预期输出**：```json 包裹的 JSON

**解析**：提取 scores/strengths/weaknesses/recommendations/spec_analysis/notable_observations/structural_features

**Token 估算**：输入 ~15,000-20,000，输出 ~3,000-5,000

---

### 完整数据流与拓扑顺序

```
[Round 0-2: main 3 轮连续会话]
  ↓ 产出：ai_overview, ai_domain_division, ai_domain_mapping_data (JSON)
  ↓
[build_batch_input_context]
  ↓ 校验：domain_mapping_data 是否完整、item 是否全覆盖
  ↓
[Batch 1..N: 并发执行]
  ↓ 每个 batch 注入 Layer 0+1 全局上下文
  ↓ 产出：逐 item 结构化输出（职责/边界/详细分析/调用关系/问题点/证据）
  ↓
[merge: 提取摘要卡片 + 保留详细分析]
  ↓ 产出：ai_item_summary_cards + ai_assembled_data
  ↓
[check: 验证 item 覆盖率、domain 一致性]
  ↓
[organize: 按 domain 组织结构]
  ↓ 产出：ai_organized_domain_details
  ↓
[summary: Final Summary Round - 独立 LLM 单轮调用]
  ↓ 输入：domain 结构 + 摘要卡片 + 约束摘要
  ↓ 产出：ai_analysis_summary (scores/strengths/weaknesses/recommendations)
  ↓
[report: 生成完整报告]
  ↓ 输入：摘要卡片 + 详细分析 + summary 评分 + domain 结构
  ↓ 产出：ai_report_md (AI_ENGINEERING.md)
  ↓
[END]
```

**拓扑顺序**：`extract → plan → invoke → build_batch_input → merge → check → organize → summary → report → END`

**关键设计决策**：
- **summary 在 report 之前**：summary 产出评分和建议，report 消费这些评分生成完整报告
- **不设置冗余汇总字段**：不引入类似 CICD 的 `ai_analysis` 字段，各节点直接从 state 读取所需字段
- **域关系图和依赖树**：由程序从 relationships 直接生成，不占用 LLM 轮次
- **main 负责全局认知**：概览、域划分、JSON 契约
- **batch 负责逐 item 深入**：结构化输出，同时服务报告和 summary
- **summary 独立产出评分**：不依赖 report_md，基于 batch 摘要卡片
- **report 是最终产物**：包含概览 + 域划分 + 详细分析 + 评分建议

---

### Item Capsule 提取策略（参考 CICD 分级策略）

每个 item 进入 batch 前，统一构建 analysis capsule：

| Item 类型 | 主定义文件 | Support Artifacts |
|-----------|-----------|-------------------|
| Claude skill | `SKILL.md` 全文 | support_files：被引用的 `.py/.sh` → 函数名+imports+前500字符预览；配置文件 <50KB 全文 |
| Claude agent | `.claude/agents/*.md` 全文 | 同 skill 策略（agent 目录下或被引用的文件） |
| Codex agent | `.toml` 全文 | 关联 instruction 文件（如有） |
| Cursor rule | `.mdc` 全文 | 无（规则文件本身即完整定义） |
| Config | `.json/.yaml` <50KB 全文，≥50KB 前 10000 字符 | 无 |
| Generic item | 主文件全文或前 10000 字符 | 同目录下被引用的文件，按 CICD 策略分级 |

**分级原则**（镜像 CICD）：
- 主定义文件：尽量全文
- 被引用的可执行脚本（`.py/.sh`）：函数名(≤20) + imports(≤20) + 前 500 字符预览
- 被引用的配置文件：<50KB 全文，≥50KB 前 10000 字符
- 未被引用的文件：只传元信息（路径、类型、大小），不传内容

---

### Phase 3：新建 AI Agent 层

目录：`src/evaluator/agents/ai/`，共 11 个文件：

| 文件 | 镜像 CICD 对应 | 关键差异 |
|------|--------------|---------|
| `ai_data_extraction_agent.py` | `data_extraction_agent.py` | 调用 `ai_data_extractor.scan_ai_files`，输出 `ai_data`、`ai_item_count` |
| `ai_analysis_planning_agent.py` | `analysis_planning_agent.py` | 调用 `ai_prompt_generator.generate_ai_prompts`，输出 `ai_main_rounds`、`ai_batch_files`、`ai_global_context` |
| `ai_llm_invocation_agent.py` | `llm_invocation_agent.py` | 3 轮 main 多轮对话 + batch 并行；Round 2 提取 `ai_domain_mapping_data`；复用 `parallel_execute` |
| `ai_batch_input_build_agent.py` | `BatchInputBuildAgent`（orchestrator.py 内） | 契约验证，检查 `ai_batch_input_context.context_status == "ready"` |
| `ai_result_merging_agent.py` | `result_merging_agent.py` | 合并 batch 输出，提取摘要卡片（职责/边界/问题点/证据数）+ 保留详细分析，写入 `ai_assembled_data` |
| `ai_quality_check_agent.py` | `quality_check_agent.py` | 检查 item 覆盖率、domain 一致性、batch 输出结构完整性 |
| `ai_retry_handling_agent.py` | `retry_handling_agent.py` | 重试决策，写 `ai_retry_result` |
| `ai_stage_organization_agent.py` | `stage_organization_agent.py` | 应用 `ai_domain_mapping_data`，组织 item → domain 结构 |
| `ai_report_generation_agent.py` | `report_generation_agent.py` | 生成 `AI_ENGINEERING.md`；消费摘要卡片 + 详细分析 + Final Summary 评分；双向验证（虚构/遗漏检查） |
| `ai_summary_generation_agent.py` | `SummaryGenerationAgent` | 执行 Final Summary Round（独立 LLM 单轮调用），输入 `ai_item_summary_cards` + `ai_domain_mapping_data`，输出 `ai_analysis_summary`（scores/strengths/weaknesses/recommendations），**不依赖 `ai_report_md`，不设置冗余汇总字段** |
| `orchestrator.py` | `cicd/orchestrator.py` | `AIOrchestrator`，子图拓扑：extract→plan→invoke→build_batch_input→merge→check→organize→**summary→report**→END（summary 在 report 之前） |

`ai_item_count == 0` 时：`ai_strategy = "skip"`，`AIOrchestrator` 直接路由到 END。

---

### Phase 4：新建 AIAgent 门面

**新建** `src/evaluator/agents/ai_agent.py`，完全镜像 `cicd_agent.py`：
- `_get_orchestrator()` 延迟初始化 `AIOrchestrator`
- `run()` 调用 `orchestrator.graph.invoke(state)`
- 不设置冗余的 `ai_analysis` 汇总字段（各消费方直接从 state 读取 `ai_report_md`、`ai_analysis_summary` 等字段）
- 处理 `InterruptException`

---

### Phase 5：接入主图

**修改** `src/evaluator/core/routes.py`，新增：

```python
@traceable(name="route_after_ai", run_type="chain", tags=['router', 'ai'])
def route_after_ai(state: EvaluatorState) -> Literal["orchestrator", "error_handler"]:
    # 直接检查 ai_report_md 是否生成，不依赖冗余汇总字段
    errors = state.get("errors", [])
    ai_errors = [e for e in errors if "AI" in e or "ai_" in e]
    if ai_errors:
        return "error_handler"
    return "orchestrator"
```

**修改** `src/evaluator/core/graphs/main_graph.py`：

**核心设计原则**：
- CICD 和 AI 是并列的独立子图，从 loader 后并行触发
- 两个子图都产出各自的 Markdown 报告（`cicd_report_md`, `ai_report_md`）
- 主图的 reviewer 和 reporter 作为统一后处理层，同时处理两类报告
- 不设置冗余汇总字段，各节点直接从 state 读取原子字段

**主图拓扑**：
```
START → loader → [cicd 子图] ↘
              → [ai 子图]   → finalize → reviewer → reporter → END
```

**关键改动**：
1. 导入 `AIAgent` 和 `route_after_ai`
2. 在 `agents` 字典中添加 `"ai": AIAgent(llm=llm)`
3. 从 loader 同时添加边到 cicd 和 ai（并行触发）
4. 添加 `finalize` 汇聚节点（轻量透传，等待 cicd 和 ai 都完成）
5. cicd 和 ai 都连接到 finalize
6. finalize → reviewer → reporter → END

**Reviewer/Reporter 改造方向**（详见下方"遗留问题"）：
- 保持公共入口与统一状态契约
- 内部按 `analysis_type` 分派到 cicd 或 ai 的专用逻辑
- 默认同时处理两类报告（如果都存在）
- 采用"共享 core + 分域插件"架构

**触发控制**：
- 在 state 中设置 `run_cicd` 和 `run_ai` 标志（默认都为 True）
- cicd 和 ai 子图内部在 extract 阶段检查标志，如果为 False 则快速 skip
- 即使 skip，也会走到 finalize（只是没有产出）

---

## Tool Use 设计（激进方案）

### 核心思路

**不在 prompt 里塞完整 item 内容，而是给 LLM 一套"查询 API"，让它按需获取信息。**

**理由**：
1. **避免截断风险**：静态 prompt 传完整内容，如果 support_files 多会被截断
2. **提高结构化程度**：tool 返回 JSON，而不是非结构化文本
3. **证据链完整**：每次 tool call 都是可追溯的证据
4. **支持动态探索**：LLM 可以根据分析需要，按需获取信息

### Batch 分析的新流程

**输入（极简，~5K tokens）**：
```
当前批次 items 基本信息：
- skill-A: type=skill, path=.claude/skills/pr-review/SKILL.md
- agent-B: type=agent, path=.claude/agents/code-reviewer.md
- config-C: type=config, path=.cursor/mcp.json

全局上下文（Layer 0+1）：
- 项目信息（名称、agents/skills 总数）
- 预提取的调用关系图（仅名称对，不含内容）
```

**可用 Tools（7 个核心 API）**：

#### 1. read_item_definition
```python
def read_item_definition(item_name: str, sections: List[str] = None) -> Dict:
    """
    读取 item 的定义文件（SKILL.md / agent.md / .toml / .mdc）
    
    Args:
        item_name: item 名称
        sections: 可选，指定只读取哪些章节（如 ["description", "tools", "examples"]）
                 如果为 None，返回所有章节
    
    Returns:
        {
            "name": "pr-review",
            "type": "skill",
            "description": "...",
            "tools": ["Read", "Grep", "Bash"],
            "sections": {
                "usage": "...",
                "examples": "..."
            },
            "frontmatter": {...}
        }
    """
```

#### 2. list_support_files
```python
def list_support_files(item_name: str) -> List[Dict]:
    """
    列出 item 的所有支撑文件（不返回内容，只返回元信息）
    
    Returns:
        [
            {
                "name": "main.py",
                "path": ".claude/skills/pr-review/main.py",
                "type": "python",
                "size": 1024,
                "functions": ["process_pr", "validate_labels"],
                "imports": ["github", "requests"]
            },
            {
                "name": "config.yaml",
                "path": ".claude/skills/pr-review/config.yaml",
                "type": "yaml",
                "size": 256
            }
        ]
    """
```

#### 3. read_support_file
```python
def read_support_file(
    item_name: str, 
    file_name: str, 
    mode: str = "summary"
) -> Union[str, Dict]:
    """
    读取 support file 的内容
    
    Args:
        item_name: item 名称
        file_name: 文件名（从 list_support_files 获取）
        mode: "summary"（函数签名+imports，~500 字符）
              "full"（完整内容，<10KB）
              "snippet"（包含关键字的代码片段，需额外参数 keyword）
    
    Returns:
        mode="summary": {"functions": [...], "imports": [...], "preview": "..."}
        mode="full": 完整文本内容
        mode="snippet": 包含关键字的代码片段（上下文 ±10 行）
    """
```

#### 4. search_calls
```python
def search_calls(item_name: str, direction: str = "both") -> Dict:
    """
    搜索 item 的调用关系（基于预提取的 relationships + 实时文本搜索）
    
    Args:
        direction: "outgoing"（我调用谁）| "incoming"（谁调用我）| "both"
    
    Returns:
        {
            "outgoing": [
                {
                    "target": "agent-B",
                    "type": "agent",
                    "evidence": [".claude/skills/pr-review/main.py:42"]
                }
            ],
            "incoming": [
                {
                    "source": "skill-C",
                    "type": "skill",
                    "evidence": [".claude/skills/ci-trigger/SKILL.md:15"]
                }
            ]
        }
    """
```

#### 5. find_similar_items
```python
def find_similar_items(item_name: str, top_k: int = 3) -> List[Dict]:
    """
    查找相似的 item（基于预计算的 embedding 索引）
    
    Returns:
        [
            {
                "name": "skill-B",
                "type": "skill",
                "similarity": 0.85,
                "shared_tools": ["Read", "Grep"],
                "shared_keywords": ["review", "validation"]
            }
        ]
    """
```

#### 6. verify_claim
```python
def verify_claim(
    item_name: str, 
    claim: str, 
    evidence_type: str
) -> Dict:
    """
    验证 item 的某个声明是否有证据支撑
    
    Args:
        claim: 要验证的声明（如"负责代码审查"）
        evidence_type: "implementation"（代码实现）
                      "documentation"（文档说明）
                      "usage"（被其他 item 调用）
    
    Returns:
        {
            "verified": true,
            "confidence": 0.9,
            "evidence": [
                {
                    "type": "implementation",
                    "location": "main.py:42-58",
                    "snippet": "def review_code(pr_id): ..."
                }
            ]
        }
    """
```

#### 7. get_domain_context
```python
def get_domain_context(domain_id: str) -> Dict:
    """
    获取 domain 的上下文信息（该 domain 的其他 items、典型特征）
    
    Returns:
        {
            "domain_id": "code-quality",
            "domain_name": "代码质量",
            "items": ["pr-review", "lint-check", "test-runner"],
            "common_tools": ["Read", "Bash", "Grep"],
            "typical_patterns": ["调用外部 linter", "生成报告"]
        }
    """
```

### LLM 的分析流程示例

```
分析 skill-A：

1. 调用 read_item_definition("skill-A", ["description", "tools"])
   → 获取：description="PR 审查工具", tools=["Read", "Bash"]

2. 发现 description 提到"调用 agent-B 做代码审查"
   → 调用 search_calls("skill-A", "outgoing")
   → 确认：确实调用了 agent-B，证据在 main.py:42

3. 想了解 agent-B 的能力
   → 调用 read_item_definition("agent-B", ["description", "tools"])
   → 获取：agent-B 的职责和工具列表

4. 想看 skill-A 的实现细节
   → 调用 list_support_files("skill-A")
   → 获取：[main.py, config.yaml]
   → 调用 read_support_file("skill-A", "main.py", "summary")
   → 获取：函数列表 + imports

5. 怀疑 skill-A 的职责与文档不符
   → 调用 verify_claim("skill-A", "负责 PR 审查", "implementation")
   → 获取：verified=true, 证据在 main.py:42-58

6. 输出结构化分析：
   职责：PR 审查工具，调用 agent-B 做深度代码分析
   边界：不负责合并操作，只提供审查建议
   详细分析：...（引用 tool call 结果）
   调用关系：调用 agent-B（证据：main.py:42）
   问题点：无明显问题
   证据：read_item_definition → main.py:42 → verify_claim
```

### 性能优化策略

#### 1. 预计算索引（在 extract 阶段）
```python
# AIDataExtractionAgent 构建
indexes = {
    "item_definitions": {},      # item_name → 解析后的定义
    "support_files_index": {},   # item_name → support files 元信息
    "call_graph": {},            # 调用关系图（正向+反向）
    "embedding_index": {},       # item 相似度索引
    "evidence_index": {},        # 声明 → 证据位置
    "inverted_index": {},        # 关键词 → item 列表
}

state["ai_tool_indexes"] = indexes
```

所有 tool 都是查询索引，O(1) 或 O(log n)，不需要实时解析文件。

#### 2. 并行 tool call
- Anthropic API 支持一次返回多个 tool calls
- 例如：LLM 同时请求 `read_item_definition("skill-A")` 和 `search_calls("skill-A")`
- 并行执行，延迟 = max(单个 tool 延迟)

#### 3. Tool 结果缓存
```python
# 同一个 batch 内，相同的 tool call 只执行一次
tool_cache = {}  # (tool_name, args_json) → result
```

#### 4. 限制 tool call 次数
- 每个 item 最多 10 次 tool call
- 通过并行执行，实际延迟 = 10 / 5 = 2 轮（每轮并行 5 个）
- 每轮 ~2 秒，总延迟 ~4 秒/item

### 与静态 prompt 的对比

| 维度 | 静态 Prompt | Tool Use（激进） |
|------|------------|-----------------|
| 输入大小 | ~50K tokens/item | ~5K tokens/item |
| 截断风险 | 高 | 无 |
| 结构化 | 低（大段文本） | 高（JSON） |
| 证据链 | 弱 | 强（每次 tool call 都是证据） |
| 灵活性 | 低 | 高（LLM 自主决策） |
| 速度 | 快（1 次请求） | 中（2-3 轮，并行优化） |
| 稳定性 | 高 | 中（需约束 tool call） |

### 最终 Tool 清单（9 个）

#### 核心 Tools（7 个）
1. **read_item_definition** - 读取 item 定义
2. **list_support_files** - 列出支撑文件
3. **read_support_file** - 读取支撑文件内容
4. **search_calls** - 搜索调用关系
5. **find_similar_items** - 查找相似 item
6. **verify_claim** - 验证声明
7. **get_domain_context** - 获取 domain 上下文

#### 辅助 Tools（2 个）
8. **search_keyword_in_items** - 跨 item 关键词搜索
9. **compare_items** - 对比两个 item

**不实现**：get_item_history（git 历史）、analyze_item_complexity（复杂度分析）- 意义不大

---

### Batch 分析的 Prompt 设计（约束 Tool Use 行为）

**核心挑战**：如何让 LLM 自主使用 tools，但又不陷入无限循环或低效探索？

**设计原则**：
1. **明确分析目标**：告诉 LLM"要输出什么"，而不是"怎么做"
2. **分阶段引导**：将分析拆成多个小目标，每个目标对应特定 tools
3. **显式约束**：明确 tool call 次数限制和终止条件
4. **提供示例**：给出"好的 tool use 流程"和"坏的 tool use 流程"

---

#### Prompt 结构（三段式）

**第一段：任务目标与输出格式**
```
你是 AI 工程化分析专家。当前任务：分析以下 {N} 个 items，输出结构化分析报告。

## 输出要求（严格遵守）

对每个 item 输出以下章节：

### {item_name}

#### 职责
[一句话，≤50 字]

#### 边界
[一句话，≤50 字]

#### 详细分析
[多段落，包含：实现机制、配置解读、交互细节、工程质量、潜在风险]

#### 调用关系
- **调用**：[列表]
- **被调用**：[列表]

#### 问题点
- **问题1**：...
（如无问题，写"无明显问题"）

#### 证据
- `路径:行号` [说明]

## 重要约束
1. 每个 item 必须包含以上所有章节
2. 职责和边界必须是一句话
3. 证据必须包含具体路径
4. 不分析未出现在当前批次的 item
```

**第二段：Tool Use 指南（关键）**
```
## 可用工具与使用策略

你可以调用以下工具获取信息，但请遵循"按需查询、避免冗余"原则。

### 推荐的分析流程

**阶段 1：基础信息收集**（每个 item 必做）
1. 调用 `read_item_definition(item_name, ["description", "tools"])` 获取基本信息
2. 调用 `search_calls(item_name, "both")` 获取调用关系

**阶段 2：深入探索**（按需，仅当发现疑问时）
- 如果 description 与预期不符 → 调用 `list_support_files` + `read_support_file`
- 如果怀疑职责重叠 → 调用 `find_similar_items` 或 `compare_items`
- 如果调用关系不清晰 → 调用 `verify_claim` 或 `search_keyword_in_items`
- 如果需要 domain 上下文 → 调用 `get_domain_context`

**阶段 3：输出分析**
基于收集的信息，输出结构化分析报告。

### Tool Call 约束（严格遵守）

1. **每个 item 最多 10 次 tool call**
   - 超过 10 次后，必须基于已有信息输出分析
   - 如果信息不足，在"问题点"中标注"需要人工审查"

2. **优先使用批量查询**
   - 例如：一次调用 `search_calls` 获取所有关系，而不是多次调用
   - 例如：一次调用 `list_support_files` 获取所有文件列表

3. **避免重复查询**
   - 如果已经调用过 `read_item_definition("skill-A")`，不要再次调用
   - 如果已经知道 skill-A 调用 agent-B，不需要再验证

4. **终止条件**
   - 当你已经能够回答"职责、边界、问题点"时，停止 tool call
   - 不要为了"完美"而无限探索

### 反例：不好的 Tool Use 模式

❌ **过度探索**
```
read_item_definition("skill-A")
→ list_support_files("skill-A")
→ read_support_file("skill-A", "file1.py", "full")
→ read_support_file("skill-A", "file2.py", "full")
→ read_support_file("skill-A", "file3.py", "full")
→ ... (无限读取所有文件)
```

❌ **重复查询**
```
search_calls("skill-A", "outgoing")
→ search_calls("skill-A", "incoming")
→ search_calls("skill-A", "both")  # 前两次已经覆盖了
```

❌ **无目的探索**
```
find_similar_items("skill-A")
→ find_similar_items("skill-B")
→ find_similar_items("skill-C")
→ ... (没有明确目的，只是在"看看")
```

### 正例：高效的 Tool Use 模式

✅ **目标驱动**
```
read_item_definition("skill-A", ["description", "tools"])
→ 发现 description 提到"调用 agent-B"
→ search_calls("skill-A", "outgoing") 验证
→ 确认调用关系，输出分析
```

✅ **批量查询**
```
read_item_definition("skill-A")
→ list_support_files("skill-A")  # 一次获取所有文件列表
→ 发现有 main.py 和 config.yaml
→ read_support_file("skill-A", "main.py", "summary")  # 只读关键文件的摘要
→ 输出分析
```

✅ **按需深入**
```
read_item_definition("skill-A")
→ 职责清晰，无需深入
→ 直接输出分析

read_item_definition("skill-B")
→ 职责模糊，需要查看实现
→ list_support_files("skill-B")
→ read_support_file("skill-B", "main.py", "summary")
→ 输出分析
```
```

**第三段：当前批次信息**
```
## 当前批次 Items

### 基本信息
- skill-A: type=skill, path=.claude/skills/pr-review/SKILL.md
- agent-B: type=agent, path=.claude/agents/code-reviewer.md
- config-C: type=config, path=.cursor/mcp.json

### 全局上下文
（Layer 0+1 信息）

## 开始分析

请按照上述流程，逐个分析当前批次的 items。记住：
1. 每个 item 最多 10 次 tool call
2. 优先使用批量查询
3. 避免重复查询
4. 目标驱动，不要无目的探索
```

---

### Prompt 设计的关键点

#### 1. 明确"什么时候该停止"
- 不是"尽可能多地收集信息"
- 而是"收集到足够回答问题的信息就停止"
- 通过"终止条件"明确告诉 LLM

#### 2. 提供正反例
- 反例：让 LLM 知道"什么是过度探索"
- 正例：让 LLM 知道"什么是高效分析"
- 这比单纯的规则约束更有效

#### 3. 分阶段引导
- 阶段 1：基础信息（必做）
- 阶段 2：深入探索（按需）
- 阶段 3：输出分析
- 让 LLM 有清晰的"检查点"

#### 4. 显式约束
- "每个 item 最多 10 次 tool call"
- "超过 10 次后，必须输出分析"
- 硬性约束 + 软性引导

---

### 运行时监控与干预

除了 prompt 约束，还需要在代码层面做监控：

```python
class ToolUseMonitor:
    def __init__(self, max_calls_per_item: int = 10):
        self.max_calls = max_calls_per_item
        self.call_count = {}  # item_name → count
        self.call_history = {}  # item_name → [tool_calls]
    
    def check_before_call(self, item_name: str, tool_name: str, args: Dict) -> bool:
        """在执行 tool call 前检查是否允许"""
        count = self.call_count.get(item_name, 0)
        
        # 检查 1：是否超过次数限制
        if count >= self.max_calls:
            logger.warning(f"{item_name} 已达到 tool call 上限 ({self.max_calls})")
            return False
        
        # 检查 2：是否重复查询（相同 tool + 相同 args）
        history = self.call_history.get(item_name, [])
        call_signature = (tool_name, json.dumps(args, sort_keys=True))
        if call_signature in [h["signature"] for h in history]:
            logger.warning(f"{item_name} 重复调用 {tool_name}({args})")
            return False
        
        return True
    
    def record_call(self, item_name: str, tool_name: str, args: Dict, result: Any):
        """记录 tool call"""
        self.call_count[item_name] = self.call_count.get(item_name, 0) + 1
        self.call_history.setdefault(item_name, []).append({
            "tool": tool_name,
            "args": args,
            "signature": (tool_name, json.dumps(args, sort_keys=True)),
            "result_size": len(str(result))
        })
    
    def get_stats(self) -> Dict:
        """获取统计信息"""
        return {
            "total_calls": sum(self.call_count.values()),
            "items_analyzed": len(self.call_count),
            "avg_calls_per_item": sum(self.call_count.values()) / len(self.call_count) if self.call_count else 0,
            "max_calls_item": max(self.call_count.items(), key=lambda x: x[1]) if self.call_count else None
        }
```

**好处**：
- 硬性阻止超过 10 次 tool call
- 自动检测重复查询
- 记录统计信息，便于后续优化

---

### 针对"LLM 失控"的防护设计

#### 担心 1：LLM 在阶段 1 就用完 10 次 tool call

**问题场景**：
- LLM 在"基础信息收集"阶段，对每个 item 都调用所有 tools
- 例如：`read_item_definition` → `list_support_files` → `read_support_file(file1)` → `read_support_file(file2)` → ...
- 还没进入"深入探索"，就已经用完配额

**解决方案：分阶段配额**

```python
class StagedToolUseMonitor:
    def __init__(self):
        self.quotas = {
            "phase1_basic": 3,      # 阶段 1：基础信息（每个 item 最多 3 次）
            "phase2_deep": 7,       # 阶段 2：深入探索（每个 item 最多 7 次）
        }
        self.current_phase = "phase1_basic"
        self.phase_call_count = {}  # (item_name, phase) → count
    
    def check_before_call(self, item_name: str, tool_name: str) -> Tuple[bool, str]:
        """检查是否允许调用"""
        key = (item_name, self.current_phase)
        count = self.phase_call_count.get(key, 0)
        quota = self.quotas[self.current_phase]
        
        if count >= quota:
            return False, f"阶段 {self.current_phase} 配额已用完 ({quota} 次)"
        
        return True, ""
    
    def switch_phase(self, new_phase: str):
        """切换阶段"""
        self.current_phase = new_phase
        logger.info(f"切换到 {new_phase}")
```

**Prompt 中的阶段切换指令**：
```
## 分析流程（严格遵守）

### 阶段 1：基础信息收集（每个 item 最多 3 次 tool call）

对每个 item，按顺序执行：
1. 调用 `read_item_definition(item_name, ["description", "tools"])`
2. 调用 `search_calls(item_name, "both")`
3. 如果 description 不清晰，调用 `list_support_files(item_name)`

完成所有 item 的基础信息收集后，输出：
```
[PHASE1_COMPLETE]
已完成基础信息收集，发现以下需要深入探索的 items：
- skill-A: description 与实现可能不符
- agent-B: 调用关系不清晰
```

### 阶段 2：深入探索（每个需要探索的 item 最多 7 次 tool call）

仅对阶段 1 标记的 items 进行深入探索：
- 如果需要查看实现 → `read_support_file`
- 如果需要验证声明 → `verify_claim`
- 如果需要对比 → `compare_items`
- ...

完成深入探索后，输出：
```
[PHASE2_COMPLETE]
已完成深入探索
```

### 阶段 3：输出分析

基于阶段 1 和阶段 2 的信息，输出结构化分析报告。
```

**好处**：
- 强制 LLM 先完成所有 item 的基础信息收集
- 避免在单个 item 上过度探索
- 阶段切换有明确的"检查点"（`[PHASE1_COMPLETE]`）

---

#### 担心 2：LLM 忽略 prompt 的约束

**问题场景**：
- LLM 看到 prompt 说"最多 10 次 tool call"，但仍然调用了 15 次
- LLM 看到反例说"不要重复查询"，但仍然重复调用相同 tool

**解决方案：System-level 强制约束**

##### 2.1 硬性阻断（代码层）
```python
def execute_tool_call(item_name: str, tool_name: str, args: Dict) -> Dict:
    """执行 tool call，带强制约束"""
    
    # 检查 1：阶段配额
    allowed, reason = monitor.check_before_call(item_name, tool_name)
    if not allowed:
        # 不执行 tool，直接返回错误信息给 LLM
        return {
            "error": "QUOTA_EXCEEDED",
            "message": reason,
            "suggestion": "请基于已有信息输出分析，或标记为'需要人工审查'"
        }
    
    # 检查 2：重复查询
    if monitor.is_duplicate_call(item_name, tool_name, args):
        return {
            "error": "DUPLICATE_CALL",
            "message": f"已经调用过 {tool_name}({args})",
            "cached_result": monitor.get_cached_result(item_name, tool_name, args)
        }
    
    # 执行 tool
    result = actual_tool_execution(tool_name, args)
    monitor.record_call(item_name, tool_name, args, result)
    
    return result
```

**关键**：当 LLM 违规时，不是"静默失败"，而是**返回明确的错误信息**，让 LLM 知道"为什么被拒绝"。

##### 2.2 在 Tool Definition 中嵌入约束
```python
tools = [
    {
        "name": "read_item_definition",
        "description": """
读取 item 的定义文件。

【使用约束】
- 阶段 1 必用工具（每个 item 调用 1 次）
- 不要重复调用同一个 item
- 如果只需要部分信息，使用 sections 参数过滤
        """,
        "input_schema": {...}
    },
    {
        "name": "read_support_file",
        "description": """
读取 support file 的内容。

【使用约束】
- 阶段 2 工具（仅当阶段 1 发现疑问时使用）
- 优先使用 mode="summary"，避免读取完整文件
- 不要遍历所有 support files，只读关键文件
        """,
        "input_schema": {...}
    }
]
```

**好处**：
- 约束直接嵌入 tool definition，LLM 每次看到 tool 时都会看到约束
- 比在 prompt 开头写一大段规则更有效（LLM 容易忘记开头的规则）

##### 2.3 执行时反馈（简化版）

**不做预检查，直接在执行时检查并返回错误信息。**

```python
def execute_tool_call(item_name: str, tool_name: str, args: Dict) -> Dict:
    """执行 tool call，带强制约束"""
    
    # 检查 1：阶段配额
    allowed, reason = monitor.check_before_call(item_name, tool_name)
    if not allowed:
        return {
            "error": "QUOTA_EXCEEDED",
            "message": reason,
            "suggestion": "请基于已有信息输出分析，或标记为'需要人工审查'"
        }
    
    # 检查 2：重复查询
    if monitor.is_duplicate_call(item_name, tool_name, args):
        return {
            "error": "DUPLICATE_CALL",
            "message": f"已经调用过 {tool_name}({args})",
            "cached_result": monitor.get_cached_result(item_name, tool_name, args)
        }
    
    # 执行 tool
    result = actual_tool_execution(tool_name, args)
    monitor.record_call(item_name, tool_name, args, result)
    
    return result
```

**好处**：
- 简单直接，不需要预检查逻辑
- LLM 看到实际执行结果（包括错误信息），可以自我修正
- 减少维护成本

---

#### 简化的降级策略

**原则**：不做复杂的降级，效果不好就直接重试。

```python
def analyze_batch_with_tools(batch_items: List[Dict], max_retries: int = 2) -> Dict:
    """使用 tool use 分析 batch"""
    
    for attempt in range(max_retries + 1):
        try:
            # 执行分析
            result = _do_analysis_with_tools(batch_items)
            
            # 检查结果质量
            quality = check_result_quality(result)
            
            if quality["is_acceptable"]:
                return result
            else:
                logger.warning(f"分析质量不佳（尝试 {attempt + 1}/{max_retries + 1}）：{quality['issues']}")
                if attempt < max_retries:
                    # 重试，使用更严格的约束
                    adjust_constraints(stricter=True)
                    continue
                else:
                    # 最后一次尝试也失败，返回结果但标记质量问题
                    result["quality_warning"] = quality["issues"]
                    return result
        
        except ToolUseException as e:
            logger.error(f"Tool use 失败（尝试 {attempt + 1}/{max_retries + 1}）：{e}")
            if attempt < max_retries:
                continue
            else:
                raise

def check_result_quality(result: Dict) -> Dict:
    """检查分析结果质量"""
    issues = []
    
    # 检查 1：是否所有 item 都有分析
    if len(result["items"]) < expected_count:
        issues.append(f"缺少 {expected_count - len(result['items'])} 个 item 的分析")
    
    # 检查 2：是否所有必需章节都存在
    for item in result["items"]:
        if not item.get("responsibility"):
            issues.append(f"{item['name']} 缺少职责章节")
        if not item.get("evidence"):
            issues.append(f"{item['name']} 缺少证据章节")
    
    # 检查 3：tool call 使用是否合理
    stats = monitor.get_stats()
    if stats["avg_calls_per_item"] < 2:
        issues.append(f"平均每个 item 只调用了 {stats['avg_calls_per_item']:.1f} 次 tool，可能信息不足")
    
    return {
        "is_acceptable": len(issues) == 0,
        "issues": issues
    }
```

**降级策略只有一个**：重试时使用更严格的约束
- 第 1 次：正常约束（阶段 1 最多 3 次，阶段 2 最多 7 次）
- 第 2 次：严格约束（阶段 1 最多 2 次，阶段 2 最多 5 次）
- 第 3 次：极严格约束（阶段 1 最多 2 次，阶段 2 最多 3 次）

如果 3 次都失败，就接受结果但标记质量问题。

---

### 总结：三层防护

| 层级 | 机制 | 目的 |
|------|------|------|
| **Prompt 层** | 分阶段引导 + 正反例 + 显式约束 | 引导 LLM 正确使用 tools |
| **代码层** | 分阶段配额 + 硬性阻断 + 实时反馈 | 强制约束 LLM 行为 |
| **重试层** | 质量检查 + 重试（更严格约束） | 兜底保证结果质量 |

**不做**：复杂的降级策略（如混合模式、分批次 tool use）  
**原因**：效果不好就重试，简单直接

---

## 待讨论问题清单

### 问题 1：阶段切换机制 ✅ 已解决

**原问题**：如何让 LLM 知道"阶段 1 已完成，可以进入阶段 2"？

**最终方案**：不分阶段，完全交给 LLM 决策，只设置硬性约束。

**理由**：
- 分阶段增加了不必要的状态控制复杂度
- LLM 可以自主决定每个 item 需要多少信息
- 通过配额限制即可避免过度探索和死循环

**具体设计**：

#### 1. 简化的 Monitor
```python
class SimpleToolUseMonitor:
    def __init__(self, total_items: int):
        self.max_calls_per_item = 10              # 每个 item 最多 10 次
        self.max_total_calls = total_items * 15   # 整个 batch 最多 N*15 次
        self.item_call_count = {}                 # item_name → count
        self.total_calls = 0
        self.call_history = []                    # 记录所有 tool calls
    
    def check_before_call(self, item_name: str, tool_name: str, args: Dict) -> Tuple[bool, str]:
        """检查是否允许调用"""
        # 检查 1：单个 item 配额
        count = self.item_call_count.get(item_name, 0)
        if count >= self.max_calls_per_item:
            return False, f"{item_name} 已达到配额上限 ({self.max_calls_per_item} 次)，请基于已有信息输出分析"
        
        # 检查 2：总配额（防止死循环）
        if self.total_calls >= self.max_total_calls:
            return False, f"整个 batch 已达到配额上限 ({self.max_total_calls} 次)"
        
        # 检查 3：重复查询
        call_signature = (item_name, tool_name, json.dumps(args, sort_keys=True))
        if call_signature in [h["signature"] for h in self.call_history]:
            cached = next(h for h in self.call_history if h["signature"] == call_signature)
            return False, f"重复查询，返回缓存结果", cached["result"]
        
        return True, ""
    
    def record_call(self, item_name: str, tool_name: str, args: Dict, result: Any):
        """记录 tool call"""
        self.item_call_count[item_name] = self.item_call_count.get(item_name, 0) + 1
        self.total_calls += 1
        self.call_history.append({
            "item": item_name,
            "tool": tool_name,
            "args": args,
            "signature": (item_name, tool_name, json.dumps(args, sort_keys=True)),
            "result": result
        })
```

#### 2. 简化的 Prompt
```
## 可用工具与使用策略

你可以调用以下工具获取信息，但请遵循"按需查询、避免冗余"原则。

### 推荐的分析流程

**对每个 item**：
1. 先调用 `read_item_definition` 和 `search_calls` 获取基本信息
2. 如果基本信息足够，直接输出分析
3. 如果需要更多信息，按需调用其他 tools

### Tool Call 约束

1. **每个 item 最多 10 次 tool call**
2. **整个 batch 最多 {N*15} 次 tool call**（N = items 数量）
3. **优先使用批量查询**
4. **避免重复查询**

### 高效的 Tool Use 模式

✅ 目标驱动：先获取基本信息，如果足够就停止
✅ 按需深入：只在需要时查看详细信息
❌ 过度探索：无目的地读取所有文件
```

#### 3. 配额设置建议
- **单个 item 配额**：10 次（足够完成基本信息 + 深入探索）
- **总配额**：N * 15（N = items 数量，留 50% 余量）
- **重试时收紧**：
  - 第 1 次：10 次/item
  - 第 2 次：7 次/item
  - 第 3 次：5 次/item

**优势**：
- 简单：无需状态切换，无需专用 tool
- 灵活：LLM 自主决定每个 item 需要多少信息
- 可靠：硬性配额防止死循环
- 易调试：只需看 call_history

---

### 问题 2：重试策略细节 ✅ 已解决

**最终方案**：Quality Check 和 Reviewer 分层负责，明确重试触发条件。

#### Quality Check（AI 子图内部）
**职责**：验证结构化产物的完整性（确定性检查）

**检查内容**：
1. Contract Check：batch_input_context 是否符合预期
2. Assembly Validation：
   - item 覆盖率 ≥ 80%
   - 必需章节完整性（职责、边界、证据字段是否存在）
   - summary 数据是否为空

**重试触发**：
- item 覆盖率 < 80%
- >30% items 缺少必需章节
- summary 数据为空

#### Reviewer（主图中）
**职责**：验证报告内容的准确性和质量

**检查内容**：
1. **虚构检查**（确定性）：报告中提到的 item 是否在 ai_data 中存在
2. **遗漏检查**（确定性）：ai_data 中的 item 是否都在报告中
3. **证据有效性**（确定性）：证据中的路径是否真实存在
4. **调用关系一致性**（确定性）：报告中的调用关系是否与 relationships 一致
5. **内容质量**（启发式）：
   - tool call 使用率（平均 < 2 次/item → major warning）
   - 分析深度（>70% items 无问题点 → major warning）
   - 证据充分性（>50% items 证据 < 2 条 → minor warning）

**重试触发**：
- 虚构率 > 10%
- 遗漏率 > 20%
- 证据无效率 > 30%
- 调用关系不一致 > 30%
- 2+ major warnings

#### 重试机制
- **最大重试次数**：2 次（总共 3 次尝试）
- **配额调整**：逐次收紧（10 → 8 → 6 per item）
- **Prompt 调整**：逐次加强（正常 → 提醒 → 严格要求）
- **缓存策略**：跨重试保留，避免重复查询
- **失败兜底**：返回低质量结果 + 标记问题

---

### 高优先级（影响核心流程）

#### 问题 3：Reviewer/Reporter 改造方案 ✅ 已解决

**最终方案**：统一 Reviewer/Reporter + 分子目录存储 + 统一 HTML

---

### 一、存储目录设计（方案 B1：version 内部拆分）

**最终采用方案 B1**：在 version 层面内部拆分 CICD 和 AI 子目录，不在 `projects` 顶层拆分。

**目录结构**：
```
{EVAL_DATA_DIR}/
├── projects/
│   └── {project_name}/
│       └── {version_id}/
│           ├── metadata.json              # 版本元数据（包含 CICD + AI 状态）
│           ├── report.html                # 统一的 HTML 报告（包含 CICD + AI 两个 tab）
│           ├── cicd/
│           │   ├── ci_data.json
│           │   ├── architecture.json
│           │   ├── CI_ARCHITECTURE.md
│           │   ├── analysis_summary.json
│           │   ├── llm_response.md
│           │   └── prompts/
│           └── ai/
│               ├── ai_data.json
│               ├── ai_domain_mapping.json
│               ├── AI_ENGINEERING.md
│               ├── analysis_summary.json
│               └── prompts/
└── comparisons/
```

**选择 B1 的理由**：
1. **一次分析 = 一个版本**：用户执行一次 `analyze`，产出一个版本号，版本包含所有分析结果
2. **metadata 统一**：一个 `metadata.json` 记录这次分析的状态（CICD 成功、AI 失败等）
3. **版本对齐**：CICD 和 AI 共享同一个 version_id，不会出现"CICD 有 v5 但 AI 只有 v2"的对齐问题
4. **report.html 统一**：一个 HTML 包含所有内容，便于用户查看和分享
5. **不需要改 StorageManager**：现有 `projects/{name}/{version}/` 结构不变，只是内部多了子目录
6. **向后兼容**：旧版本（平铺）可以与新版本（分子目录）共存

**存储根目录**：
- 通过环境变量 `EVAL_DATA_DIR` 配置（当前：`F:\eval-agent\data`）
- 由 `StorageManager` 统一管理（`src/storage/manager.py`）

---

### ⚠️ Compare 功能设计要点（后续实现时必须注意）

**关键约束**：由于采用 B1 结构（CICD 和 AI 共享 version_id、分放在子目录），Compare 功能**必须**增加 `analysis_type` 参数，明确对比的是 CICD 还是 AI。

**Compare 接口设计**：
```python
def compare(
    source_a: Tuple[str, str],      # (project_name, version_id)
    source_b: Tuple[str, str],      # (project_name, version_id)
    analysis_type: str              # "cicd" | "ai" | "both"  ← 新增参数（必需）
) -> Dict:
    """对比两个分析结果。
    
    支持的场景：
    1. 同项目同类型跨版本对比：
       compare(("pytorch", "v1"), ("pytorch", "v2"), "cicd")
    
    2. 不同项目同类型对比（用户的核心诉求）：
       compare(("projectA", "versionA"), ("projectB", "versionB"), "ai")
    
    3. 同项目两种分析对比（新增能力）：
       compare(("pytorch", "v1"), ("pytorch", "v1"), "both")
    
    Args:
        analysis_type:
            - "cicd": 只对比 CICD 分析（读 cicd/ 子目录）
            - "ai":   只对比 AI 分析（读 ai/ 子目录）
            - "both": 同时对比 CICD 和 AI，产出两份 diff
    """
```

**数据源加载**（根据 `analysis_type` 定位子目录）：
```python
def load_version_data(
    project_name: str,
    version_id: str,
    analysis_type: str  # "cicd" | "ai"
) -> Dict:
    eval_data_dir = Path(os.getenv("EVAL_DATA_DIR"))
    version_dir = eval_data_dir / "projects" / project_name / version_id
    
    if analysis_type == "cicd":
        subdir = version_dir / "cicd"
        return {
            "raw_data": json.loads((subdir / "ci_data.json").read_text()),
            "architecture": json.loads((subdir / "architecture.json").read_text()),
            "report_md": (subdir / "CI_ARCHITECTURE.md").read_text(),
            "summary": json.loads((subdir / "analysis_summary.json").read_text()),
        }
    elif analysis_type == "ai":
        subdir = version_dir / "ai"
        return {
            "raw_data": json.loads((subdir / "ai_data.json").read_text()),
            "domain_mapping": json.loads((subdir / "ai_domain_mapping.json").read_text()),
            "report_md": (subdir / "AI_ENGINEERING.md").read_text(),
            "summary": json.loads((subdir / "analysis_summary.json").read_text()),
        }
```

**Compare CLI 设计**：
```bash
# 对比 CICD
eval-agent compare projectA:v1 projectB:v1 --type cicd

# 对比 AI
eval-agent compare projectA:v1 projectB:v1 --type ai

# 同时对比两种
eval-agent compare projectA:v1 projectB:v1 --type both
```

**Compare 输出目录**：
```
{EVAL_DATA_DIR}/comparisons/{comparison_id}/
├── metadata.json           # 对比元数据（source_a, source_b, analysis_type）
├── cicd_diff.json          # 仅当 type=cicd 或 both
├── ai_diff.json            # 仅当 type=ai 或 both
└── comparison_report.html  # 统一的对比报告 HTML
```

**实现 Compare 功能时的检查清单**：
- [ ] 新增 `analysis_type` 参数（必需，无默认值避免误用）
- [ ] 参数校验：检查对应子目录是否存在（如果用户请求 `ai` 但该版本只有 `cicd/`，必须明确报错）
- [ ] 加载数据时使用正确的子目录路径
- [ ] 元数据中记录 `analysis_type`
- [ ] HTML 报告中明确标注对比类型
- [ ] 支持 `--type both` 时分别生成 `cicd_diff.json` 和 `ai_diff.json`
- [ ] 兼容旧版本（平铺目录）：读取时先尝试 `cicd/ci_data.json`，不存在则 fallback 到根目录 `ci_data.json`

---

### 二、Reviewer 设计

**核心思路**：一个 Reviewer，内部分派到 CICD 和 AI 的专用逻辑

```python
class UnifiedReviewerAgent(BaseAgent):
    """统一的 Reviewer Agent，支持 CICD + AI"""
    
    def __init__(self, llm=None):
        super().__init__()
        self.llm = llm
        self.cicd_reviewer = CICDReviewerLogic()
        self.ai_reviewer = AIReviewerLogic()
    
    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """执行报告验证"""
        # 检查哪些子图运行了
        has_cicd = bool(state.get("cicd_report_md"))
        has_ai = bool(state.get("ai_report_md"))
        
        if not has_cicd and not has_ai:
            return {
                **state,
                "review_result": {
                    "status": "skipped",
                    "reason": "no_reports_to_review"
                }
            }
        
        # 并行检查（如果都存在）
        cicd_review = None
        ai_review = None
        
        if has_cicd:
            cicd_review = self.cicd_reviewer.review(state)
        
        if has_ai:
            ai_review = self.ai_reviewer.review(state)
        
        # 汇总结果
        review_result = self._merge_review_results(cicd_review, ai_review)
        
        return {
            **state,
            "cicd_review_result": cicd_review,
            "ai_review_result": ai_review,
            "review_result": review_result,
        }
```

**CICD Reviewer 逻辑**（参考现有实现）：
- 虚构检查：报告中的 workflows 是否在 ci_data.json 中存在
- 遗漏检查：ci_data.json 中的 workflows 是否都在报告中
- 证据有效性：证据路径是否存在

**AI Reviewer 逻辑**（新增）：
- 虚构检查：报告中的 items 是否在 ai_data.json 中存在
- 遗漏检查：ai_data.json 中的 items 是否都在报告中
- 证据有效性：证据路径是否存在
- 调用关系一致性：报告中的调用关系是否与 relationships 一致
- 内容质量：tool call 使用率、分析深度、证据充分性

---

### 三、Reporter 设计

**核心思路**：一个 Reporter，生成统一的 HTML（带 tab 切换）

```python
class UnifiedReporterAgent(BaseAgent):
    """统一的 Reporter Agent，支持 CICD + AI"""
    
    def __init__(self, llm=None):
        super().__init__()
        self.llm = llm
        self.cicd_renderer = CICDReportRenderer()
        self.ai_renderer = AIReportRenderer()
        self.html_builder = UnifiedHTMLBuilder()
    
    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """生成统一的 HTML 报告"""
        # 检查哪些子图运行了
        has_cicd = bool(state.get("cicd_report_md"))
        has_ai = bool(state.get("ai_report_md"))
        
        if not has_cicd and not has_ai:
            return {**state, "html_report": None, "report_path": None}
        
        # 渲染各自的内容
        cicd_html = None
        ai_html = None
        
        if has_cicd:
            cicd_html = self.cicd_renderer.render(state)
        
        if has_ai:
            ai_html = self.ai_renderer.render(state)
        
        # 构建统一的 HTML
        unified_html = self.html_builder.build(
            cicd_html=cicd_html,
            ai_html=ai_html,
            project_name=state.get("project_name"),
            review_result=state.get("review_result"),
        )
        
        # 写入文件（在 version_dir 根目录）
        version_dir = Path(state.get("storage_dir"))
        html_path = version_dir / "report.html"
        html_path.write_text(unified_html, encoding="utf-8")
        
        return {
            **state,
            "html_report": str(html_path),
            "report_path": str(html_path),
        }
```

**统一 HTML 结构**：
```html
<!DOCTYPE html>
<html>
<head>
    <title>{project_name} - 分析报告</title>
    <style>/* 统一样式 */</style>
</head>
<body>
    <header>
        <h1>{project_name} 分析报告</h1>
        <div class="summary">
            <span class="badge cicd">CICD: {cicd_status}</span>
            <span class="badge ai">AI: {ai_status}</span>
        </div>
    </header>
    
    <div class="tab-container">
        <div class="tab-buttons">
            <button class="tab-button active" data-tab="overview">总览</button>
            <button class="tab-button" data-tab="cicd">CI/CD 分析</button>
            <button class="tab-button" data-tab="ai">AI 工程化分析</button>
        </div>
        
        <div class="tab-content active" id="overview">
            <!-- 总览：汇总 CICD + AI 的关键发现 -->
        </div>
        
        <div class="tab-content" id="cicd">
            {cicd_html_content}
        </div>
        
        <div class="tab-content" id="ai">
            {ai_html_content}
        </div>
    </div>
    
    <script>
        // Tab 切换逻辑
        // 动态隐藏不存在的 tab
    </script>
</body>
</html>
```

---

### 四、路径解析调整

**需要修改的地方**：

#### 1. CICD 产物路径
```python
# 旧路径（当前）
version_dir / "ci_data.json"
version_dir / "architecture.json"
version_dir / "CI_ARCHITECTURE.md"

# 新路径（分子目录）
version_dir / "cicd" / "ci_data.json"
version_dir / "cicd" / "architecture.json"
version_dir / "cicd" / "CI_ARCHITECTURE.md"
```

**影响的文件**：
- `src/evaluator/agents/cicd/data_extraction_agent.py`
- `src/evaluator/agents/cicd/quality_check_agent.py`
- `src/evaluator/agents/cicd/report_generation_agent.py`
- `src/evaluator/agents/reporter_agent.py`

#### 2. AI 产物路径
```python
# AI 路径（新增）
version_dir / "ai" / "ai_data.json"
version_dir / "ai" / "ai_domain_mapping.json"
version_dir / "ai" / "AI_ENGINEERING.md"
version_dir / "ai" / "analysis_summary.json"
```

#### 3. 统一 HTML 路径
```python
# 保持在根目录
version_dir / "report.html"
```

---

### 五、Compare 功能的数据源

```python
def load_version_data(project_name: str, version_id: str, analysis_type: str) -> Dict:
    """加载指定版本的分析数据"""
    eval_data_dir = os.getenv("EVAL_DATA_DIR", "~/.evaluator")
    version_dir = Path(eval_data_dir) / "projects" / project_name / version_id
    
    if analysis_type == "cicd":
        cicd_dir = version_dir / "cicd"
        return {
            "raw_data": json.loads((cicd_dir / "ci_data.json").read_text()),
            "architecture": json.loads((cicd_dir / "architecture.json").read_text()),
            "report_md": (cicd_dir / "CI_ARCHITECTURE.md").read_text(),
            "summary": json.loads((cicd_dir / "analysis_summary.json").read_text()),
        }
    elif analysis_type == "ai":
        ai_dir = version_dir / "ai"
        return {
            "raw_data": json.loads((ai_dir / "ai_data.json").read_text()),
            "domain_mapping": json.loads((ai_dir / "ai_domain_mapping.json").read_text()),
            "report_md": (ai_dir / "AI_ENGINEERING.md").read_text(),
            "summary": json.loads((ai_dir / "analysis_summary.json").read_text()),
        }

def compare_versions(
    project_name: str,
    version_a: str,
    version_b: str,
    analysis_type: str
) -> Dict:
    """对比两个版本"""
    data_a = load_version_data(project_name, version_a, analysis_type)
    data_b = load_version_data(project_name, version_b, analysis_type)
    
    if analysis_type == "cicd":
        # 对比 workflows、triggers、actions
        diff = {
            "added_workflows": set(data_b["raw_data"]["workflows"]) - set(data_a["raw_data"]["workflows"]),
            "removed_workflows": set(data_a["raw_data"]["workflows"]) - set(data_b["raw_data"]["workflows"]),
            # ...
        }
    elif analysis_type == "ai":
        # 对比 items、domains、relationships
        diff = {
            "added_items": set(item["name"] for item in data_b["raw_data"]["items"]) - 
                          set(item["name"] for item in data_a["raw_data"]["items"]),
            "removed_items": set(item["name"] for item in data_a["raw_data"]["items"]) - 
                            set(item["name"] for item in data_b["raw_data"]["items"]),
            # ...
        }
    
    return diff
```

---

### 六、共用模块设计

**新建** `src/evaluator/agents/review_core.py`：
```python
"""Reviewer 共用核心模块"""

class ArtifactLoader:
    """报告加载与路径解析"""
    
    @staticmethod
    def resolve_paths(state: Dict, analysis_type: str) -> Dict[str, Path]:
        """解析报告路径（支持分子目录）"""
        version_dir = Path(state.get("storage_dir"))
        
        if analysis_type == "cicd":
            subdir = version_dir / "cicd"
            return {
                "data_json": subdir / "ci_data.json",
                "architecture_json": subdir / "architecture.json",
                "report_md": subdir / "CI_ARCHITECTURE.md",
                "summary_json": subdir / "analysis_summary.json",
            }
        elif analysis_type == "ai":
            subdir = version_dir / "ai"
            return {
                "data_json": subdir / "ai_data.json",
                "domain_mapping_json": subdir / "ai_domain_mapping.json",
                "report_md": subdir / "AI_ENGINEERING.md",
                "summary_json": subdir / "analysis_summary.json",
            }
        else:
            raise ValueError(f"Unknown analysis_type: {analysis_type}")
```

**新建** `src/evaluator/agents/report_core.py`：
```python
"""Reporter 共用核心模块"""

class OutputWriter:
    """输出目录与产物写回"""
    
    @staticmethod
    def resolve_output_dir(state: Dict, analysis_type: str) -> Path:
        """解析输出目录（支持分子目录）"""
        version_dir = Path(state.get("storage_dir"))
        
        if analysis_type == "cicd":
            output_dir = version_dir / "cicd"
        elif analysis_type == "ai":
            output_dir = version_dir / "ai"
        else:
            raise ValueError(f"Unknown analysis_type: {analysis_type}")
        
        output_dir.mkdir(parents=True, exist_ok=True)
        return output_dir
    
    @staticmethod
    def write_unified_html(html: str, version_dir: Path) -> Path:
        """写入统一 HTML（在根目录）"""
        html_path = version_dir / "report.html"
        html_path.write_text(html, encoding="utf-8")
        return html_path
```

---

### 七、实施要点

#### Phase 5 需要额外处理的事项：
1. **修改 CICD 产物路径**：
   - 所有写入 `ci_data.json` 的地方改为 `cicd/ci_data.json`
   - 所有读取 `ci_data.json` 的地方改为 `cicd/ci_data.json`
   
2. **创建子目录**：
   - 在 DataExtractionAgent 中创建 `cicd/` 子目录
   - 在 AIDataExtractionAgent 中创建 `ai/` 子目录

3. **向后兼容**（可选）：
   - 如果需要兼容旧版本（平铺目录），可以在读取时做 fallback
   - 例如：先尝试 `cicd/ci_data.json`，如果不存在则尝试 `ci_data.json`

---

### 八、Reviewer / Reporter / 重试链路补充设计

#### A. Reviewer 的 LLM 调用
**结论**：AI Reviewer 不引入 LLM 修正，只做确定性检查。

理由：
- AI 分析涉及职责、边界、证据、调用关系等多维度信息，LLM 就地修正容易产生新的不一致
- AI 分析本身用 tool use，重试时 LLM 可以重新查询信息，比 CICD 更适合走重试路径
- 简化架构：少一个 LLM 节点，减少复杂度
- 重试机制已在问题 2 中设计完整，可直接复用

AI Reviewer 仅做以下确定性检查：
- 虚构/遗漏检查（对比 `ai_data.json`）
- 证据有效性（文件路径 + 行号存在性校验）
- 调用关系一致性（对比 `relationships`）
- 内容质量（启发式：tool call 使用率、分析深度、证据充分性）

发现严重问题 → 返回 `needs_retry=True` → 触发 AI 子图从 `invoke` 节点重跑，不尝试就地修正。

---

#### B. Review 结果在 Report 中的展示
**结论**：Review 结果**不在最终报告中展示**。

实际验证：
- 检查 `F:/eval-agent/data/projects/cccl/latest/CI_ARCHITECTURE.md` —— 无 review 相关内容
- 检查 `F:/eval-agent/data/projects/cccl/latest/report.html` —— 无审查展示块
- CICD 当前设计就是"Reviewer 只作内部质量控制，不暴露给最终用户"

AI 保持同样模式：
- Review 结果只是**内部流转数据**（state 字段）
- 最终 `report.html` 不展示 review 内容
- Reviewer 的输出只需要：`status` / `needs_retry` / `issues`（内部诊断用）
- 不需要 `location` / `anchor` 等展示字段

**兜底提示的特殊场景**：如果 2 次重试后仍然失败，是否在报告头部加"本次分析质量可能不佳"的 banner？该问题合并到**问题 7：3 次重试都失败后的处理**讨论。

---

#### C. Reviewer 触发重试的链路设计

**主图结构**：
```
intent_parser → orchestrator → loader → cicd → ai → reviewer
                                                      ↓
                                     cicd_retry  (cicd needs_retry, count < 2)
                                     ai_retry    (ai   needs_retry, count < 2)
                                     reporter    (pass 或重试达上限)
```

**路由函数** `route_after_reviewer`：
```python
def route_after_reviewer(state) -> str:
    cicd_needs_retry = state.get("cicd_review_result", {}).get("needs_retry", False)
    ai_needs_retry   = state.get("ai_review_result", {}).get("needs_retry", False)
    
    cicd_retry_count = state.get("cicd_retry_count", 0)
    ai_retry_count   = state.get("ai_retry_count", 0)
    MAX_RETRIES = 2
    
    # 优先处理 CICD 重试（与现有 CICD 机制一致）
    if cicd_needs_retry and cicd_retry_count < MAX_RETRIES:
        return "cicd_retry"
    
    # 其次处理 AI 重试
    if ai_needs_retry and ai_retry_count < MAX_RETRIES:
        return "ai_retry"
    
    # 都不需要重试（或已达上限）
    return "reporter"
```

**重试的起点**：
- **CICD 重试**：回到 `cicd` 子图入口（复用现有 `prepare_cicd_retry`）
- **AI 重试**：回到 `ai` 子图的 **`invoke`** 节点

**AI 从 `invoke` 重试的理由**：
- `extract` 产出的项目原始信息（items、relationships）不会变
- `plan` 产出的 domain_mapping 和 batch 分组也不需要重新规划
- 问题通常出在 `invoke`（LLM 分析阶段），从 invoke 重试最合理
- 重试时传入 `ai_retry_hint`（上次失败的 issues），让 LLM 针对性改进

**AI 重试准备节点** `prepare_ai_retry`（新增）：
```python
def prepare_ai_retry(state: EvaluatorState) -> Dict:
    """准备 AI 重试参数"""
    review_result = state.get("ai_review_result", {})
    retry_count = state.get("ai_retry_count", 0)
    
    # 逐次收紧配额：10 → 8 → 6
    quotas = [10, 8, 6]
    next_quota = quotas[min(retry_count + 1, len(quotas) - 1)]
    
    return {
        "ai_retry_count": retry_count + 1,
        "ai_retry_hint": {
            "previous_issues": review_result.get("issues", []),
            "previous_warnings": review_result.get("warnings", []),
        },
        "ai_tool_quota_per_item": next_quota,
    }
```

**子图层面的处理**：
- AI 子图的 `invoke` 节点读取 `ai_retry_hint`
- 如果存在 hint，在 prompt 中加入"上次分析存在以下问题，请特别注意..."
- `invoke` 后续节点（merge/check/summary/report）正常执行
- 完成后回到主图 `reviewer` 重新验证

**路由注册**：
```python
workflow.add_conditional_edges(
    "reviewer",
    route_after_reviewer,
    {
        "cicd_retry": "cicd_retry",
        "ai_retry": "ai_retry",
        "reporter": "reporter",
    }
)

workflow.add_edge("cicd_retry", "cicd")  # 回到 cicd 子图
workflow.add_edge("ai_retry", "ai")      # 回到 ai 子图
```

---

### 九、问题 3 结论汇总

| 议题 | 最终方案 |
|------|---------|
| 存储目录 | 方案 B1：`projects/{name}/{version}/cicd/` 和 `/ai/` 分子目录 |
| Compare 接口 | 必须新增 `analysis_type` 参数（`"cicd"` / `"ai"` / `"both"`） |
| Reviewer 处理方式 | 统一入口 + 内部分派 + 并行检查 |
| Reporter 输出方式 | 一个统一 `report.html`，tab 切换（总览/CICD/AI） |
| 只运行一个子图 | 优雅降级，隐藏不存在的 tab |
| Reviewer LLM 调用 | 不引入 LLM 修正，只做确定性检查 |
| Review 结果展示 | 不在最终报告中展示，仅作内部质量控制 |
| 重试链路 | `reviewer` → `cicd_retry`/`ai_retry` → 对应子图；最多 2 次 |
| AI 重试起点 | 从 `invoke` 节点重试（带 `ai_retry_hint`） |
| 公共函数提炼 | 详见**问题 13** |
| 总览 tab 内容 | 详见**问题 14** |

---

### 八、Reviewer/Reporter 细化决策

#### A. Reviewer 的 LLM 调用
**决策**：AI Reviewer **不引入 LLM 修正**，只做确定性检查。

**理由**：
1. AI 分析复杂度高，LLM 就地修正容易产生新的不一致
2. AI 原本就用 tool use，重试时 LLM 可以重新查询信息，比 CICD 的就地修正更有优势
3. 简化架构：少一个 LLM 调用节点
4. 重试机制已覆盖（问题 2 已设计）

**AI Reviewer 只做确定性检查**：
- 虚构/遗漏检查（对比 ai_data）
- 证据有效性（文件/行号存在性）
- 调用关系一致性（对比 relationships）
- 内容质量（启发式：tool call 使用率、分析深度、证据充分性）

**发现严重问题 → 返回 `needs_retry=True` → 触发 AI 子图重跑**（从 invoke 节点开始）

---

#### B. Review 结果不在最终报告中展示
**决策**：Review 结果**只是内部流转数据**，不暴露给最终用户。

**背景确认**（对照 CICD 现状）：
- 检查了 `F:/eval-agent/data/projects/cccl/latest/`，确认 `CI_ARCHITECTURE.md` 和 `report.html` 中**都没有** review 结果
- CICD Reviewer 的定位就是"内部质量控制环节"
- 发现问题 → 触发 `report_fix` 修正或重试
- 修正通过后进入 Reporter → 生成用户最终看到的报告

**AI Reviewer 遵循同样模式**：
- Review 结果作为 state 字段（`ai_review_result`）仅用于流程控制
- Reviewer 只输出 `status` / `needs_retry` / `issues`（内部诊断用）
- 不需要 `location` / `anchor` 之类的展示字段
- 最终 `report.html` 不包含审查摘要、问题列表等内容

**唯一可能的例外**（合并到问题 7 讨论）：
- 重试 2 次后仍然失败时，是否在报告头部加"本次分析质量可能不佳"的小提示 banner
- 详见问题 7

---

#### C. Reviewer 触发重试的链路
**决策**：新增 `ai_retry` 准备节点；AI 重试从子图的 `invoke` 节点开始；最多 2 次重试。

**主图结构**：
```
orchestrator → cicd → ai → reviewer
                            ↓
                          判断 needs_retry
                            ↓
              ┌─────────────┼─────────────┐
              ↓             ↓             ↓
         cicd_retry     ai_retry       reporter
          (重跑 cicd)   (重跑 ai)     (通过或达上限)
```

**路由函数**（`route_after_reviewer`，扩展现有版本）：
```python
def route_after_reviewer(state) -> str:
    cicd_needs_retry = state.get("cicd_review_result", {}).get("needs_retry", False)
    ai_needs_retry = state.get("ai_review_result", {}).get("needs_retry", False)
    
    cicd_retry_count = state.get("cicd_retry_count", 0)
    ai_retry_count = state.get("ai_retry_count", 0)
    MAX_RETRIES = 2
    
    # 优先处理 CICD 重试
    if cicd_needs_retry and cicd_retry_count < MAX_RETRIES:
        return "cicd_retry"
    
    # 其次处理 AI 重试
    if ai_needs_retry and ai_retry_count < MAX_RETRIES:
        return "ai_retry"
    
    # 都不需要或已达上限
    return "reporter"
```

**AI 重试的起点选择**：
- **不从 `extract` 重试**：原始项目信息（items、relationships）不会变
- **不从 `plan` 重试**：domain_mapping 和 batch 分组稳定
- **从 `invoke` 重试**：问题通常出在 LLM 分析阶段；重试时传入 `ai_retry_hint`，LLM 可以针对性改进

**AI 重试准备节点**（`prepare_ai_retry`，类比 `prepare_cicd_retry`）：
```python
def prepare_ai_retry(state: EvaluatorState) -> Dict:
    """准备 AI 重试参数"""
    review_result = state.get("ai_review_result", {})
    retry_count = state.get("ai_retry_count", 0)
    
    return {
        "ai_retry_count": retry_count + 1,
        "ai_retry_hint": {
            "previous_issues": review_result.get("issues", []),
            "previous_warnings": review_result.get("warnings", []),
        },
        # 逐次收紧配额（问题 2 已定）
        "ai_tool_quota_per_item": [10, 8, 6][retry_count + 1],
    }
```

**AI 子图的 invoke 节点处理**：
- 读取 `ai_retry_hint`，如果存在则在 prompt 中加入"上次分析存在以下问题，请特别注意..."
- 后续 merge/check/summary/report 节点正常执行
- 完成后回到主图 `reviewer` 重新校验

**关键路由表**：
```
主图:
intent_parser → orchestrator → loader → cicd → ai → reviewer
                                                      ↓
                                         cicd_retry (needs_retry, count < 2)
                                         ai_retry   (needs_retry, count < 2)
                                         reporter   (pass 或达到重试上限)

子图重试路径:
cicd_retry → cicd_subgraph → (extract → ... → report) → reviewer
ai_retry   → ai_subgraph   → (invoke → ... → report)   → reviewer
```

---

### 九、问题 3 讨论汇总

| 维度 | 结论 |
|------|------|
| Reviewer 处理方式 | 统一入口 + 内部分派 + 并行检查 |
| Reporter 输出方式 | 一个统一 HTML + tab 切换（总览/CICD/AI） |
| 只运行一个子图 | 优雅降级，隐藏不存在的 tab |
| 共用模块 | 粗粒度方向已列出，细节合并到问题 13 专项讨论 |
| 存储目录 | 方案 B1：version 内部拆 `cicd/` 和 `ai/` 子目录 |
| Compare 参数 | 必须新增 `analysis_type`（cicd/ai/both） |
| Reviewer 的 LLM 调用 | 不引入 LLM 修正，只做确定性检查 |
| Review 结果展示 | 不在最终报告中展示，只作为内部流转 |
| 触发重试链路 | 新增 `ai_retry` 节点；AI 从 invoke 重试；最多 2 次 |

---

#### 问题 4：Quality Check 的具体规则 ✅ 已解决

**最终方案**：Quality Check 只检查 LLM 输出质量（类别 A），项目结构特征（类别 B）作为 Summary 输入，domain 一致性检查移除。

##### 一、规则分类

**类别 A：LLM 输出质量检查（触发重试）**

| 规则 | 阈值 | 不通过动作 |
|------|------|----------|
| item 覆盖率 | `coverage >= 0.8` | 触发重试 |
| 必需章节完整性 | `incomplete_ratio <= 0.3` | 触发重试 |
| 证据完整性 | `invalid_ratio <= 0.2` | 触发重试 |

**阈值说明**：阈值作为初始值，在实际运行中根据效果迭代调整，不作为硬性规范。

**类别 B：项目结构特征（进入 Summary）**

| 特征 | 最终归属 | 性质 |
|------|---------|------|
| 循环依赖 | `weaknesses` + `recommendations` | 明确的架构问题，由 LLM 在 Summary 时融入建议 |
| 孤立 item | `notable_observations`（新增字段） | 事实性提示，不下判断（可能是合法设计） |
| 原始数据 | `structural_features` | 元数据保留，供 compare / 下游消费 |

**类别 C：直接移除**
- **domain 一致性检查**：移除
  - 参照 CICD 阶段划分逻辑：plan 阶段已确定 domain 归属
  - organize 节点强制按 `ai_domain_mapping_data` 分组
  - batch 输出中 item 自报的 domain 字段直接丢弃（以 plan 为准）

##### 二、具体算法

**规则 1：item 覆盖率**
```python
def check_item_coverage(state) -> Dict:
    expected = {item["name"] for item in state["ai_extracted_data"]["items"]}
    analyzed = {card["item_name"] for card in state["ai_item_summary_cards"]}
    missing = expected - analyzed
    coverage = len(analyzed) / len(expected) if expected else 1.0
    return {
        "coverage": coverage,
        "missing_items": list(missing),
        "passed": coverage >= 0.8,
    }
```

**规则 2：必需章节完整性**
```python
def check_required_sections(state) -> Dict:
    REQUIRED = ["responsibility", "boundary", "evidence"]
    cards = state["ai_item_summary_cards"]
    incomplete = []
    for card in cards:
        missing = [f for f in REQUIRED if not card.get(f)]
        if card.get("evidence") is not None and len(card["evidence"]) == 0:
            missing.append("evidence(empty)")
        if missing:
            incomplete.append({"item_name": card["item_name"], "missing": missing})
    ratio = len(incomplete) / len(cards) if cards else 0
    return {
        "incomplete_items": incomplete,
        "incomplete_ratio": ratio,
        "passed": ratio <= 0.3,
    }
```

**规则 3：证据完整性**
```python
def check_evidence_validity(state) -> Dict:
    project_root = Path(state["project_path"])
    cards = state["ai_item_summary_cards"]
    invalid = []
    total = 0
    for card in cards:
        for ev in card.get("evidence", []):
            total += 1
            file_path = ev.get("file")
            line_no = ev.get("line")
            if not file_path:
                invalid.append({"item": card["item_name"], "reason": "missing_file"})
                continue
            full = project_root / file_path
            if not full.exists():
                invalid.append({"item": card["item_name"], "reason": f"file_not_found: {file_path}"})
                continue
            if line_no:
                line_count = sum(1 for _ in full.open(encoding="utf-8", errors="ignore"))
                if line_no > line_count:
                    invalid.append({"item": card["item_name"], "reason": f"line_out_of_range: {file_path}:{line_no}"})
    ratio = len(invalid) / total if total else 0
    return {
        "invalid_evidence": invalid,
        "invalid_ratio": ratio,
        "passed": ratio <= 0.2,
    }
```

**规则 4：提取孤立 item（Warning，不触发重试）**
```python
def detect_isolated_items(state) -> List[str]:
    items = state["ai_extracted_data"]["items"]
    relationships = state["ai_extracted_data"]["relationships"]
    degree = {item["name"]: 0 for item in items}
    for rel in relationships:
        degree[rel["from"]] = degree.get(rel["from"], 0) + 1
        degree[rel["to"]] = degree.get(rel["to"], 0) + 1
    return [name for name, d in degree.items() if d == 0]
```

**规则 5：检测循环依赖（Warning，不触发重试）**
```python
def detect_cycles(state) -> List[List[str]]:
    relationships = state["ai_extracted_data"]["relationships"]
    graph = defaultdict(list)
    for rel in relationships:
        graph[rel["from"]].append(rel["to"])
    # 使用 Tarjan SCC 或 DFS 查找有向环
    return find_cycles(graph)
```

##### 三、数据流

```
merge → check [quality_check + extract_structural_features]
           ↓
      needs_retry=True → 回到 invoke（重试，带 ai_retry_hint）
           ↓
      needs_retry=False → organize → summary（消费 structural_features）→ report
```

**check 节点产出**：
```python
{
    "ai_quality_check_result": {
        "needs_retry": bool,
        "coverage": {...},
        "sections": {...},
        "evidence": {...},
    },
    "ai_structural_features": {
        "isolated_items": [...],
        "cycles": [...],
        "total_items": N,
        "total_relationships": M,
    }
}
```

##### 四、Summary Prompt 对结构特征的处理指引

```
输入中包含 structural_features 字段：
- isolated_items: 孤立 item 列表
- cycles: 循环依赖列表

请按以下方式处理：

1. 循环依赖（cycles）：
   - 如果 cycles 非空，请将其归入 weaknesses 和 recommendations
   - weaknesses 中描述具体的循环链条及其影响
   - recommendations 中给出解耦建议（如引入事件总线、接口抽象）

2. 孤立 item（isolated_items）：
   - 不要直接归入 weaknesses（可能是合法设计）
   - 请放入 notable_observations 字段
   - 以事实性语气描述，不下判断（如"以下 item 未被其他 item 引用..."）

3. 不要在 strengths/weaknesses 中重复 structural_features 的内容
```

##### 五、analysis_summary.json 最终结构

```json
{
  "scores": {...},
  "strengths": [...],
  "weaknesses": [...],
  "recommendations": [...],
  "notable_observations": [
    {
      "type": "isolated_items",
      "items": ["skill-foo", "skill-bar"],
      "note": "..."
    }
  ],
  "structural_features": {
    "isolated_items": ["skill-foo", "skill-bar"],
    "cycles": [["agent-A", "agent-B", "agent-A"]],
    "total_items": 28,
    "total_relationships": 45
  }
}
```

**两层设计**：
- `notable_observations` / `weaknesses` / `recommendations`：展示层（供 HTML / MD 渲染）
- `structural_features`：原始数据层（供 compare 功能或其他下游消费）

##### 六、LLM 深入分析

**不引入 LLM 分析节点**。
- 确定性检查已覆盖核心场景
- 发现问题直接触发重试（配合 `ai_retry_hint` 让 LLM 针对性改进）
- Quality Check 保持纯 Python，职责清晰

##### 七、新增/调整的 State 字段

```python
# 类别 A：LLM 输出质量检查结果
ai_quality_check_result: Optional[Dict]

# 类别 B：项目结构特征（进入 Summary）
ai_structural_features: Optional[Dict]
```

---

#### 问题 4（原待决策，已归档）
**问题描述**：
- 当前设计：确定性检查（Python 算法）+ LLM 深入分析
- 疑问：每个检查规则的具体逻辑是什么？

**待决策**（已全部解决）：
- [x] item 覆盖率检查：具体逻辑
- [x] 孤立 item 检查：具体逻辑（改为 warning，纳入 structural_features）
- [x] 循环依赖检查：具体逻辑（改为 warning，进入 weaknesses+recommendations）
- [x] domain 一致性检查：**移除**（以 plan 为准）
- [x] 证据完整性检查：具体逻辑
- [x] LLM 深入分析是否用 tool use？**不引入**

---

#### 问题 5：Tool 实现细节 ✅ 已解决

**最终方案**：回归"基础能力 + 深度分析交给 LLM"的思路，精简为 5 个基础 tool，不做业务判断。

##### 一、设计原则

1. **Tool 只提供基础信息获取能力**，不做业务判断
2. **所有"判断"、"验证"、"比较"逻辑交给 LLM**
3. **不预构建复杂索引**（embedding、inverted_index 等），按需加载
4. **返回原始/半结构化数据**，让 LLM 自己解读（如 frontmatter 不预解析）

##### 二、最终 Tool 清单（5 个）

**1. `list_items`**
```python
def list_items(item_type: str = None) -> List[Dict]:
    """
    列出项目中所有 AI 相关 items（skill/agent/rule/command 等）
    
    Args:
        item_type: 可选过滤 "skill" / "agent" / "rule" / "command" / None（全部）
    
    Returns:
        [
            {"name": "pr-review", "type": "skill", "path": ".claude/skills/pr-review/"},
            {"name": "code-reviewer", "type": "agent", "path": ".claude/agents/code-reviewer.md"},
        ]
    """
```

**2. `list_files`**
```python
def list_files(dir_path: str, recursive: bool = False) -> List[Dict]:
    """
    列出目录下的文件元信息（不读内容）
    
    Returns:
        [
            {
                "path": ".claude/skills/pr-review/main.py",
                "size": 1024,
                "line_count": 42,         # ← 增加，帮助 LLM 判断是否读取
                "type": "python"
            }
        ]
    """
```

**3. `read_file`**（增强版，支持分段读取）
```python
def read_file(
    path: str,
    start_line: int = 1,
    end_line: int = None,
    max_chars: int = 10000
) -> Dict:
    """
    读取文件原始文本（不预解析 frontmatter/sections，保持原始）
    
    Args:
        path: 相对于项目根目录的路径
        start_line: 起始行（1-indexed）
        end_line: 结束行（含），默认读到 max_chars 或文件尾
        max_chars: 最大返回字符数
    
    Returns:
        {
            "content": "文件原始内容",
            "start_line": 1,
            "end_line": 42,
            "total_lines": 42,
            "truncated": False
        }
    """
```

**4. `search_keyword`**
```python
def search_keyword(
    keyword: str,
    scope: str = "all",
    context_lines: int = 3
) -> List[Dict]:
    """
    在项目中搜索关键词（grep 封装）
    
    Args:
        scope:
            "all"          - 整个项目
            "ai_items"     - 只搜 .claude/ 等 AI 定义目录
            "item:{name}"  - 只搜某个 item 的所有文件
        context_lines: 匹配行上下文行数
    
    Returns:
        [
            {
                "file": ".claude/skills/pr-review/main.py",
                "line": 42,
                "match": "call agent-B for review",
                "context": "...前 3 行...\n    call agent-B for review\n...后 3 行..."
            }
        ]
    """
```

**5. `get_relationships`**
```python
def get_relationships(item_name: str = None) -> Dict:
    """
    获取预提取的调用关系（由 extract 阶段静态分析得出）
    
    保留原因：调用关系是结构化信息，不是"判断"，属于基础能力。
    extract 阶段已经提取，直接查询比让 LLM 用 grep 拼凑更高效。
    
    Returns:
        {
            "outgoing": [{"from": "skill-A", "to": "agent-B", "evidence_file": "..."}],
            "incoming": [{"from": "skill-C", "to": "skill-A", "evidence_file": "..."}]
        }
    """
```

##### 三、删除的 Tool（原方案过度设计）

| 原 Tool | 删除原因 |
|---------|---------|
| ~~`read_item_definition`~~ | 有 `read_file` 足够；LLM 看原始文本即可，不需要预解析 frontmatter/sections |
| ~~`list_support_files`~~ | 合并到 `list_files`（通用目录列表） |
| ~~`read_support_file`~~ | 合并到 `read_file`（通过 start_line/end_line/max_chars 控制范围） |
| ~~`find_similar_items`~~ | 不需要 embedding；LLM 看完 `list_items` 和 `read_file` 后自己判断哪些相似 |
| ~~`verify_claim`~~ | LLM 用 `search_keyword` + `read_file` 自己找证据并判断 |
| ~~`get_domain_context`~~ | domain 信息由 plan 阶段产出，直接作为 prompt 输入 |

##### 四、依赖简化

| 原方案 | 新方案 |
|--------|--------|
| python-frontmatter | ❌ 不需要 |
| sklearn / sentence-transformers | ❌ 不需要 |
| pyyaml / tomli | ❌ 不需要（LLM 看原始文本） |
| 仅需标准库 + `ripgrep`（可选，加速 search_keyword） | ✅ |

`search_keyword` 不装 ripgrep 时，可用 Python 标准库遍历实现。

##### 五、配额调整

**每 item 最多 20 次 tool call**（原 10 次，上调一倍）。

**重试配额同步调整**：

| 重试次数 | 配额 |
|---------|------|
| 首次分析 | 20 |
| 第 1 次重试 | 16 |
| 第 2 次重试 | 12 |

逐次收紧逻辑保留，让 LLM 在重试时聚焦核心问题。

`prepare_ai_retry` 中的配额表相应更新：
```python
quotas = [20, 16, 12]
next_quota = quotas[min(retry_count + 1, len(quotas) - 1)]
```

##### 六、覆盖度验证

| LLM 分析需求 | 使用的 Tool |
|-------------|------------|
| 知道项目有哪些 items | `list_items` |
| 读某个 item 的定义文件 | `read_file` |
| 看某个 item 的所有 support files | `list_files` |
| 读某个 support file | `read_file` |
| 查调用关系 | `get_relationships` |
| 找关键词/函数名 | `search_keyword` |
| 验证声明 | `search_keyword` + `read_file` 组合，LLM 判断 |
| 找相似 item | `list_items` + `read_file` + LLM 判断 |
| 查看 domain 其他 items | 不需要 tool（domain_mapping 作为 prompt 输入） |
| 读规范文档（CLAUDE.md） | `read_file` |

所有分析场景都能覆盖。

##### 七、LLM 分析流程示例

```
分析 skill-A：

1. read_file(".claude/skills/pr-review/SKILL.md")
   → 拿到原始 markdown，LLM 自己解析 frontmatter 和章节

2. 看到 description 提到"调用 agent-B"
   → get_relationships("skill-A")
   → 确认：有 outgoing 到 agent-B

3. 想看 agent-B 的职责
   → read_file(".claude/agents/agent-B.md")

4. 想看 skill-A 的实现细节
   → list_files(".claude/skills/pr-review/")
   → 看到 main.py（42 行）
   → read_file(".claude/skills/pr-review/main.py")

5. 怀疑 skill-A 的某个声明
   → search_keyword("review", scope="item:pr-review")
   → 拿到所有相关行，LLM 自己判断证据强度

6. 输出结构化分析（职责、边界、证据、调用关系等）
```

##### 八、问题 5 决策汇总

| 维度 | 结论 |
|------|------|
| Tool 总数 | 5 个基础 tool（list_items / list_files / read_file / search_keyword / get_relationships） |
| frontmatter 解析 | 不预解析，返回原始文本，LLM 自己处理 |
| embedding 模型 | 不引入（`find_similar_items` 已删除） |
| `verify_claim` | 删除，LLM 用 search_keyword + read_file 自己判断 |
| read_file | 增强支持 start_line/end_line，方便分段读取 |
| list_files | 返回值增加 line_count 字段 |
| 每 item 配额 | 20 次（重试时 20/16/12） |
| 外部依赖 | 仅标准库 + 可选 ripgrep |

---

#### 问题 5（原待决策，已归档）
**问题描述**：
- 当前状态：tool 接口已定义，实现细节未明确
- 疑问：具体使用什么技术栈？

**待决策**（已全部解决）：
- [x] ~~`read_item_definition` 如何解析 frontmatter？~~ → 删除该 tool，改用 `read_file` 返回原始文本
- [x] ~~`embedding_index` 使用什么模型？~~ → 删除 `find_similar_items`，由 LLM 自行判断
- [x] ~~`verify_claim` 如何组合多种证据源？~~ → 删除该 tool，LLM 用 `search_keyword` + `read_file` 自行判断

---

#### 问题 6：finalize 节点的具体实现 ✅ 已解决

**最终方案**：轻量汇总 + 主图路由层面控制子图触发。

##### 一、子图内部的失败路径（梳理）

CICD 子图内部重试耗尽路径（AI 子图镜像相同）：
```
invoke → build_batch_input → merge → check
                                       ↓ needs_retry
                                     retry
                                       ↓ exhausted=True
                                   fail_finalize → END（子图退出）
```

`fail_finalize` 写入失败标记后子图正常退出（不抛异常）。主图拿到的是"带失败标记的 state"，通过**关键产物是否存在**来感知失败。

##### 二、finalize 节点职责（轻量汇总）

```python
def finalize_node(state: EvaluatorState) -> Dict:
    """
    汇聚 CICD 和 AI 子图的执行状态
    职责：轻量汇总，不做 LLM 调用或复杂计算
    """
    cicd_completed = state.get("cicd_report_md") is not None
    ai_completed = state.get("ai_report_md") is not None
    
    return {
        "overall_status": {
            "cicd": {
                "run": state.get("run_cicd", True),
                "completed": cicd_completed,
                "retry_count": state.get("cicd_retry_count", 0),
            },
            "ai": {
                "run": state.get("run_ai", True),
                "completed": ai_completed,
                "retry_count": state.get("ai_retry_count", 0),
            },
            "any_completed": cicd_completed or ai_completed,
            "both_completed": cicd_completed and ai_completed,
        }
    }
```

**失败判据**：关键产物缺失（`cicd_report_md is None` 即视为 CICD 失败）。无论是子图内部重试耗尽、异常、还是用户主动 skip，统一通过产物缺失感知。

##### 三、route_after_finalize

```python
def route_after_finalize(state) -> str:
    overall = state["overall_status"]
    
    if not overall["any_completed"]:
        return "error_handler"   # 两个都没产出
    
    return "reviewer"            # 至少一个有产出，继续
```

**单边失败允许继续**：只要 `any_completed=True`，就进 reviewer。reviewer 根据 `overall_status` 决定检查哪些字段，reporter 根据 `overall_status` 决定生成哪些 tab。

##### 四、run_cicd=False 时的处理（主图路由层面控制）

**不进子图再 skip**，而是在主图路由层面直接决定：

```python
def route_after_loader(state) -> List[str]:
    """loader 之后，决定触发哪些子图（支持并行）"""
    targets = []
    if state.get("run_cicd", True):
        targets.append("cicd")
    if state.get("run_ai", True):
        targets.append("ai")
    
    if not targets:
        return ["finalize"]  # 都不跑，直接到 finalize
    
    return targets  # LangGraph 支持返回多个目标（并行触发）
```

| 场景 | 路由结果 |
|------|---------|
| 默认（CICD + AI） | `["cicd", "ai"]`（并行） |
| `--cicd-only` | `["cicd"]` |
| `--ai-only` | `["ai"]` |
| 都不跑 | `["finalize"]` |

##### 五、完整主图路由

```
loader → route_after_loader
              ↓
    ┌─────────┼─────────┐
    ↓         ↓         ↓
  cicd       ai      finalize（都不跑时直接到）
    ↓         ↓
    └────┬────┘
         ↓
      finalize
         ↓
  route_after_finalize
         ↓
    ┌────┴────┐
    ↓         ↓
reviewer  error_handler
    ↓
route_after_reviewer
    ↓
  ┌─┴──────────┐
  ↓            ↓
cicd_retry   ai_retry   reporter
  ↓            ↓           ↓
 cicd         ai          END
  ↓            ↓
  └────┬────┘
       ↓
    reviewer（重新校验）
```

##### 六、新增 State 字段

```python
overall_status: Optional[Dict[str, Any]]  # finalize 节点产出
```

##### 七、问题 6 决策汇总

| 决策点 | 结论 |
|--------|------|
| finalize 职责 | 轻量汇总：写 `overall_status`，不做复杂计算 |
| 单边失败 | 允许继续，`any_completed=True` 就进 reviewer |
| 失败判据 | 关键产物缺失（`cicd_report_md is None`） |
| 两边都失败 | 进 `error_handler` |
| 子图重试耗尽 | 子图内部 `fail_finalize → END`，主图通过产物缺失感知 |
| `run_cicd=False` | 主图路由层面直接不进入 cicd 子图 |

---

#### 问题 7：3 次重试都失败后的处理 ✅ 已解决

**最终方案**：AI 重试耗尽后的处理与 CICD 完全一致，复用问题 6 的框架，不引入额外机制。

##### 一、与问题 6 的关系

问题 7 在问题 6 的框架下已自然解决，不需要额外设计。

**问题 6 已明确**：
- 子图重试耗尽 → `fail_finalize → END`（子图退出）
- 主图 finalize 通过产物缺失（`ai_report_md is None`）感知失败
- 单边失败允许继续（`any_completed=True` 就进 reviewer）
- 两边都失败才进 error_handler

##### 二、AI 重试耗尽的完整路径

```
AI 子图内部：
invoke → merge → check → retry
                           ↓ exhausted=True
                       fail_finalize
                           ↓ 写入 ai_report_md = None
                          END（子图退出）

主图层面：
finalize 检测到 ai_report_md is None
    ↓
判定 AI 失败
    ↓
检查 overall_status.any_completed
    ↓
┌───────────────┴───────────────┐
↓                               ↓
CICD 成功                      CICD 也失败
any_completed=True             any_completed=False
    ↓                               ↓
reviewer → reporter            error_handler
（只生成 CICD tab）           （生成诊断报告）
```

##### 三、不同场景的最终输出

| 场景 | AI 子图产出 | 主图行为 | 最终输出 |
|------|------------|---------|---------|
| AI 重试耗尽，CICD 成功 | `ai_report_md = None` | reviewer → reporter | 只有 CICD tab 的 HTML |
| AI 重试耗尽，CICD 也失败 | `ai_report_md = None` | error_handler | 诊断报告（非分析报告） |
| AI 成功，CICD 重试耗尽 | `ai_report_md` 存在 | reviewer → reporter | 只有 AI tab 的 HTML |

##### 四、不引入的机制（避免过度设计）

- ❌ `ai_analysis_quality` 字段（"partial" / "failed"）
- ❌ `ai_quality_warning` 字段
- ❌ 部分报告 + banner 机制
- ❌ 复杂的质量标签

**理由**：
- CICD 没有这些机制，AI 保持一致
- 问题 6 的框架已足够处理所有场景
- 简单 = 可维护

##### 五、AI 子图的 fail_finalize 实现

```python
def ai_fail_finalize(state) -> Dict:
    """AI 子图失败终止节点（镜像 CICD）"""
    return {
        **state,
        "ai_report_md": None,  # 关键：产物缺失
        "ai_analysis": {
            "status": "failed",
            "item_count": len(state.get("ai_extracted_data", {}).get("items", [])),
            "retry_count": state.get("ai_retry_count", 0),
        },
    }
```

##### 六、问题 7 决策汇总

| 维度 | 结论 |
|------|------|
| 重试耗尽后产物 | `ai_report_md = None` |
| 主图感知方式 | 通过产物缺失判断失败 |
| 单边失败处理 | 继续生成另一边的报告 |
| 两边都失败 | error_handler 生成诊断报告 |
| 额外机制 | 不引入（与 CICD 保持一致） |
| 与问题 6 关系 | 在问题 6 框架下自然解决 |

---

#### 问题 7（原待决策，已归档）
**原问题描述**：
- 当前设计：3 次重试都失败，接受结果但标记质量问题
- 疑问：最终输出什么？

**待决策**（已全部解决）：
- [x] 输出空报告？ → **产物为 None，reporter 不生成对应 tab**
- [x] 输出标记"分析失败"的报告？ → **不需要，直接隐藏 tab**
- [x] 输出部分结果 + 失败标记？ → **不引入，保持简单**
- [x] 如何在 UI 中展示失败信息？ → **隐藏失败的 tab，只展示成功的**

---

#### 问题 13：CICD 和 AI 的公共函数提炼 ✅ 已讨论

**最终方案**：MVP 阶段暂不提炼，等功能稳定后再考虑。

**讨论结论**：
- 当前优先级是"功能完整性"，不是"代码优雅性"
- AI 和 CICD 的差异可能比预期大，过早提炼可能导致接口频繁变动
- 估计 ~750 行重复代码在可接受范围内（整个项目 ~10,000 行，重复率 7.5%）
- 提炼成本不低（5.5-8.5 天），不如先投入到功能开发

**如果后续需要提炼，建议分阶段**：

**Phase 1（MVP 阶段）**：不提炼，允许代码重复

**Phase 2（优化阶段）**：AI 功能稳定后，只提炼纯工具函数（低风险、高收益）
- 文件 I/O 工具（`src/evaluator/utils/file_utils.py`）
  - `read_json` / `write_json` / `read_markdown` / `write_markdown` / `ensure_dir`
- 路径解析工具（`src/evaluator/utils/path_utils.py`）
  - `resolve_storage_dir` / `resolve_version_dir` / `resolve_subdir`
- 证据格式校验（`src/evaluator/utils/evidence_utils.py`）
  - `parse_evidence_ref` / `validate_evidence_ref`

**不提炼的部分**（业务逻辑差异大）：
- Reviewer 的虚构/遗漏检查（CICD 对比 workflows，AI 对比 items，逻辑不同）
- Reporter 的 HTML 渲染（CICD 有架构图，AI 有 domain 结构，差异大）
- Quality Check 的具体规则（完全不同）

---

### 低优先级（可以后续优化）

#### 问题 8：State 字段补充 ✅ 已解决

**最终方案**：不需要新增字段，Phase 1 定义的 24 个 `ai_*` 字段已经足够。

| 字段 | 结论 | 理由 |
|------|------|------|
| `ai_tool_indexes` | **不需要** | 问题 5 已简化设计，基础数据在 `ai_extracted_data` 中足够；tool 实现时可在内存中临时构建轻量索引 |
| `ai_tool_call_history` | **不需要** | 调试信息应该用日志系统，不应污染 State；State 只包含业务数据 |

---

#### 问题 9：Tool 结果缓存的生命周期 ✅ 已解决

**最终方案**：整个 AI 子图内缓存（跨 batch），重试时保留。

##### 一、缓存内容的本质

缓存的是 **tool call 的返回值**（客观事实），不包含 LLM 的分析结论：

| Tool | 缓存内容 | 性质 |
|------|---------|------|
| `read_file(path)` | 文件原始内容 | 客观事实 ✅ |
| `list_files(dir)` | 文件列表 | 客观事实 ✅ |
| `search_keyword(kw)` | grep 结果 | 客观事实 ✅ |
| `get_relationships(item)` | 预提取的调用关系 | 客观事实 ✅ |
| `list_items()` | items 列表 | 客观事实 ✅ |

**不在缓存中**（LLM 输出，重试时清空重新生成）：
- `ai_item_summary_cards`（item 的职责/边界/分析）
- `ai_assembled_data`（merge 后的结构化数据）
- `ai_analysis_summary`（评分建议）

##### 二、重试时的行为

```
重试时：
- tool cache 保留（文件内容没变，没必要重新读）
- ai_item_summary_cards 清空（LLM 重新分析）
- ai_assembled_data 清空（重新 merge）
- ai_domain_mapping_data 保留（plan 阶段产出，不重跑）
```

LLM 重试时拿到：相同的文件内容（来自缓存）+ `ai_retry_hint`（上次失败提示）
LLM 重新产出：新的 item 分析（不受上次错误分析影响）

##### 三、实现方式

缓存存在 `AILLMInvocationAgent` 的实例变量中，不进 State：

```python
class AILLMInvocationAgent(BaseAgent):
    def __init__(self):
        super().__init__()
        self._tool_cache: Dict[str, Any] = {}  # (tool_name, args_json) → result
    
    def run(self, state):
        # 首次分析时清空缓存
        if state.get("ai_retry_count", 0) == 0:
            self._tool_cache = {}
        # 重试时保留缓存（文件内容没变）
        ...
```

##### 四、内存估算

- 每个 tool call 结果平均 ~5KB
- 50 个 items × 20 次 tool call × 50% 命中率 = 500 条缓存
- 500 × 5KB = 2.5MB，完全可接受

##### 五、问题 9 决策汇总

| 维度 | 结论 |
|------|------|
| 缓存范围 | 整个 AI 子图内（跨 batch） |
| 缓存内容 | 仅 tool call 返回值（客观事实） |
| 重试时 | 保留 tool cache，清空 LLM 输出 |
| 存储位置 | Agent 实例变量，不进 State |
| 持久化 | 不持久化（跨运行不复用） |

---

#### 问题 10：并行 tool call 的约束 ✅ 已解决

**最终方案**：所有 tool 都可以并行，不需要额外约束机制。

**理由**：5 个基础 tool（`list_items` / `list_files` / `read_file` / `search_keyword` / `get_relationships`）全部是只读操作，无副作用，无状态修改，天然支持并行执行。

**实现**：直接使用 Anthropic API 的并行 tool call 能力，LLM 一次返回多个 tool calls，并行执行后统一返回结果。

---

#### 问题 11：索引构建的时间成本 ✅ 已解决

**最终方案**：问题 5 的简化设计已经解决了这个问题，不需要额外的索引构建。

**原问题背景**：担心在 extract 阶段构建复杂索引（embedding_index、inverted_index 等）会拖慢执行。

**问题 5 简化后的现状**：

| 原计划的索引 | 现状 |
|------------|------|
| ~~embedding_index~~ | 已删除（不需要 find_similar_items） |
| ~~inverted_index~~ | 已删除（search_keyword 直接 grep） |
| ~~evidence_index~~ | 已删除（verify_claim 已删除） |
| items 列表 | extract 阶段扫描目录，已有 |
| relationships | extract 阶段静态分析，已有 |

**5 个基础 tool 的实现方式**：

| Tool | 实现 | 是否需要预构建索引 |
|------|------|-----------------|
| `list_items()` | 查询 extract 阶段已扫描的 items 列表 | ❌ 不需要 |
| `list_files(dir)` | 实时 `os.listdir()` | ❌ 不需要 |
| `read_file(path)` | 实时读取文件 | ❌ 不需要 |
| `search_keyword(kw)` | 实时 grep（ripgrep 或 Python 遍历） | ❌ 不需要 |
| `get_relationships(item)` | 查询 extract 阶段已提取的 relationships | ❌ 不需要 |

**结论**：extract 阶段只需要做原本就要做的事（扫描 items、提取 relationships），不需要额外的索引构建步骤，时间成本问题不存在。

---
#### 问题 11：索引构建的时间成本 ✅ 已解决（由问题 5 简化设计解决）

**原问题背景**：担心 extract 阶段构建复杂索引（embedding_index 等）会拖慢执行。

**现状**：问题 5 已删除所有复杂索引，5 个基础 tool 均不需要预构建索引，时间成本问题不存在。

---

#### 问题 12：Round 0-2 和 Final Summary 是否用 tool use ✅ 已解决

**最终方案**：Round 0-2 和 Final Summary 全部保持静态 prompt，不引入 tool use。

##### 分阶段判断

| 阶段 | 任务性质 | 是否需要文件细节 | 结论 |
|------|---------|----------------|------|
| Round 0（全局概览） | 高层概述 | ❌ 不需要 | 静态 prompt |
| Round 1（域划分） | 高层分组（基于 name/description/relationships） | ❌ 不需要 | 静态 prompt |
| Round 2（JSON 域结构） | 格式转换 | ❌ 不需要 | 静态 prompt |
| Final Summary | 基于摘要卡片产出评分建议 | ❌ 不需要 | 静态 prompt |
| Batch 分析 | 逐 item 深挖 | ✅ 需要 | Tool Use 主战场 |

##### 核心逻辑

Tool use 的价值在于"按需获取文件细节"，而 Round 0-2 和 Final Summary 都是高层次结构化任务：
- Round 0：全局概述，不需要读具体文件
- Round 1：域划分基于 item 摘要（name + type + description + tools）和 relationships 足够
- Round 2：纯格式转换（文本 → JSON）
- Final Summary：输入是 batch 已产出的摘要卡片，信息已经足够

##### 复杂度与性能考虑

- 在这些阶段引入 tool use 会增加延迟，但收益不明显
- 如果 item 数量 >50 导致 Round 1 输入过大，解决方案应是"分批域划分"，而不是引入 tool use

##### 问题 12 决策汇总

| 维度 | 结论 |
|------|------|
| Round 0 | 静态 prompt |
| Round 1 | 静态 prompt |
| Round 2 | 静态 prompt |
| Final Summary | 静态 prompt |
| Tool Use 使用范围 | 仅 batch 分析阶段 |

---

#### 问题 14：统一 HTML 总览 Tab 的具体内容 ✅ 已解决

**最终方案**：采用"轻量看板"（推荐方案）。

##### 一、总览 Tab 的定位

总览 Tab 只回答三件事：
1. 这次运行成功了什么（CICD / AI）
2. 两类分析的关键结论是什么（评分、问题数量）
3. 下一步先看哪里（跳转链接）

不重复展示详细分析正文。

##### 二、总览 Tab 结构（轻量看板）

**A. 顶部：运行状态卡片**
- CICD：成功/失败/跳过
- AI：成功/失败/跳过
- 重试次数（各自）
- 数据来源版本（project + version）

**B. 中部：核心指标卡片**
- CICD：整体评分（若有）、关键问题数、推荐数
- AI：整体评分（若有）、weaknesses 数、recommendations 数、notable_observations 数

**C. 下部：关键发现摘要**
- CICD Top 3 发现（从 summary 提取）
- AI Top 3 发现（从 summary 提取）

**D. 快速跳转**
- 跳到 CICD Tab 的关键问题章节
- 跳到 AI Tab 的关键问题章节
- 跳到 recommendations 章节

##### 三、单子图运行时的展示策略

- 只跑 CICD：AI 卡片显示"未运行"，AI 发现区隐藏
- 只跑 AI：CICD 卡片显示"未运行"，CICD 发现区隐藏
- 两边都失败：总览页显示失败原因摘要（来自 error_handler）

##### 四、明确不做的内容

- 不在总览放架构图/关系图（避免页面过重）
- 不重复渲染长文本报告
- 不展示 review 内部细节（review 仅用于内部流程控制）

##### 五、数据来源（实现落点）

- `overall_status`（问题 6 产出）
- `cicd/.../analysis_summary.json`
- `ai/.../analysis_summary.json`

实现方式为字段提取和轻量聚合，不引入额外 LLM 调用。

##### 六、问题 14 决策汇总

| 维度 | 结论 |
|------|------|
| 信息密度 | 轻量看板 |
| 展示内容 | 状态卡 + 指标卡 + Top 发现 + 跳转链接 |
| 单子图场景 | 未运行侧显示"未运行"并隐藏详情 |
| review 结果 | 不展示 |
| 复杂可视化 | 不引入 |
| 额外 LLM | 不引入 |

---

## 遗留问题

### 问题 1：Reviewer/Reporter 模块共用 ✅ 已解决

**最终方案**：最小化改动，按 `analysis_type` 分派，CICD 逻辑完全不动。

公共模块提炼的详细设计已单独存档：`docs/reviewer-reporter-refactor-design.md`
等 AI 分析功能完成并稳定后再实施提炼。

#### ReviewerAgent 改造（最小化）

在 `run()` 中按 `analysis_type` 分派，现有 CICD 逻辑完全不动：

```python
def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
    analysis_type = state.get("analysis_type", "cicd")  # 默认 cicd，向后兼容

    if analysis_type == "ai":
        return self._run_ai_review(state)
    return self._run_cicd_review(state)  # 现有逻辑封装为此方法，不改动

def _run_cicd_review(self, state):
    # 现有 run() 逻辑完全搬入，一行不改
    ...

def _run_ai_review(self, state):
    # AI 分析的验证逻辑（新增）
    # 检查：item 覆盖率、证据有效性（相对路径可达）、调用关系一致性
    ai_report_md = state.get("ai_report_md")
    ai_assembled_data = state.get("ai_assembled_data")
    ai_data = state.get("ai_data", )
    ...
```

**AI Reviewer 检查项**（对应问题 2 中的 Reviewer 设计）：
1. 虚构检查：报告中提到的 item 是否在 ai_data 中存在
2. 遗漏检查：ai_data 中的 item 是否都在报告中
3. 证据有效性：证据文件路径是否存在（相对路径）
4. 调用关系一致性：报告中的调用关系是否与 relationships 一致
5. 内容质量（启发式）：tool call 使用率、分析深度

#### ReporterAgent 改造（最小化）

同样按 `analysis_type` 分派：

```python
def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
    analysis_type = state.get("analysis_type", "cicd")

    if analysis_type == "ai":
        return self._run_ai_report(state)
    elif analysis_type == "both":
        return self._run_combined_report(state)
    return self._run_cicd_report(state)  # 现有逻辑封装为此方法，不改动

def _run_cicd_report(self, state):
    # 现有 run() 逻辑完全搬入，一行不改
    ...

def _run_ai_report(self, state):
    # AI 分析的 HTML 生成（新增）
    # 输入：ai_report_md + ai_analysis_summary + ai_domain_mapping_data
    # 输出：统一 HTML（含总览/AI tab）
    ...

def _run_combined_report(self, state):
    # CICD + AI 都有时，生成带 tab 切换的统一 HTML
    ...
```

#### 主图改造

`finalize` 节点根据产出设置 `analysis_type`：

```python
def finalize_node(state) -> Dict:
    cicd_done = state.get("cicd_report_md") is not None
    ai_done = state.get("ai_report_md") is not None

    if cicd_done and ai_done:
        analysis_type = "both"
    elif ai_done:
        analysis_type = "ai"
    else:
        analysis_type = "cicd"

    return {
        "analysis_type": analysis_type,
        "overall_status": { ... }
    }
```

#### report_fix_apply 改造

AI 分析的 fix 逻辑复用 `FixCoordinator`，只需扩展 anchor 类型：

```python
def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
    analysis_type = state.get("analysis_type", "cicd")

    if analysis_type == "ai":
        return self._run_ai_fix(state)
    return self._run_cicd_fix(state)  # 现有逻辑不动

def _run_ai_fix(self, state):
    # 复用 FixCoordinator，注册 item_section anchor 类型
    # 只删除虚构的 item 分析段落，不补充遗漏
    ...
```

#### 新增 State 字段

```python
analysis_type: Optional[str]  # "cicd" | "ai" | "both"，由 finalize 节点设置
```

---

### Phase 6：更新导出

**修改** `src/evaluator/agents/__init__.py`：添加 `AIAgent` 及所有 AI 子 Agent 导出

**修改** `src/evaluator/utils/__init__.py`：添加 `estimate_token_size`、`split_items_by_tokens` 导出

---

## 关键文件清单

| 操作 | 文件路径 | Phase |
|------|---------|-------|
| 新建 | `src/evaluator/utils/prompt_utils.py` | 0 |
| 修改 | `src/evaluator/skills/ci_analyzer/ci_diagram_generator.py` | 0 |
| 修改 | `src/evaluator/state.py` | 1 |
| 新建 | `src/evaluator/skills/ai_analyzer/__init__.py` | 2 |
| 新建 | `src/evaluator/skills/ai_analyzer/ai_data_extractor.py` | 2 |
| 新建 | `src/evaluator/skills/ai_analyzer/ai_prompt_generator.py` | 2 |
| 新建 | `src/evaluator/agents/ai/__init__.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_data_extraction_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_analysis_planning_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_llm_invocation_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_batch_input_build_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_result_merging_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_quality_check_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_retry_handling_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_stage_organization_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_report_generation_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/ai_summary_generation_agent.py` | 3 |
| 新建 | `src/evaluator/agents/ai/orchestrator.py` | 3 |
| 新建 | `src/evaluator/agents/ai_agent.py` | 4 |
| 修改 | `src/evaluator/core/routes.py` | 5 |
| 修改 | `src/evaluator/core/graphs/main_graph.py` | 5 |
| 修改 | `src/evaluator/agents/__init__.py` | 6 |
| 修改 | `src/evaluator/utils/__init__.py` | 6 |

共 **23 个文件**（14 新建，9 修改）。

---

## 复用指引

| 新代码 | 复用目标 | 方式 |
|--------|---------|------|
| `ai_data_extraction_agent.py` | `DataExtractionAgent.run()` 的 `output_dir.mkdir` + 路径写法 | 照抄结构，替换 `CIAnalyzer` 为 `AIAnalyzer` |
| `ai_llm_invocation_agent.py` | `LLMInvocationAgent` 的 `parallel_execute`、`InterruptException` 处理 | 直接 import 复用 |
| `ai_quality_check_agent.py` | `QualityCheckAgent` 的 `contract_check_result` 结构 | 照抄结构，替换检查规则（设计文档 8.2 节） |
| `orchestrator.py (ai)` | `CICDOrchestrator._create_graph()` 的完整拓扑 | 照抄拓扑，替换 Agent 实例 |
| `ai_agent.py` | `cicd_agent.py` 的重试循环、`InterruptException` 处理 | 照抄，字段名前缀 `cicd_` → `ai_` |
| `prompt_utils.split_items_by_tokens` | `_split_workflows_by_tokens`（ci_diagram_generator.py） | 提取为通用函数，`get_text_fn` 参数化 |

---

## 风险与回归点

1. **State 字段冲突**：所有新字段统一 `ai_` 前缀，已确认无冲突。回归：`python -c "from evaluator.state import EvaluatorState; print('OK')"`
2. **主图路由链断裂**：`route_after_ai` 的 `"orchestrator"` 目标与 `route_after_cicd` 一致，`reviewer` 不依赖 `ai_*` 字段。回归：现有 CICD 端到端测试必须在 Phase 5 后仍然通过
3. **skip 路径**：`ai_item_count == 0` 时快速 skip，不进入 LLM 调用。回归：用无 AI 文件仓库测试，确认 `ai_analysis.status == "no_ai"`
4. **token 预算偏差**：`len(text) // 4` 对中文偏差可接受，单批次 budget 设为 108,000 tokens；Final Summary 输入压缩到 ~15,000-20,000 tokens
5. **历史冗余字段回流风险**：避免引入类似 `cicd_analysis` 的冗余汇总字段（如 `ai_analysis`），统一直接消费 state 原子字段（`ai_report_md`、`ai_analysis_summary`、`ai_domain_mapping_data`）

---

## 验证计划

```bash
# Phase 0 完成后
python -c "from evaluator.utils.prompt_utils import estimate_token_size; print(estimate_token_size('hello'))"

# Phase 1 完成后
python -c "from evaluator.state import EvaluatorState; print('ai_data' in EvaluatorState.__annotations__)"

# Phase 3 完成后
python -c "from evaluator.agents.ai import AIOrchestrator; print('OK')"

# Phase 5 完成后（回归验证）
python -c "
from evaluator.core.graphs.main_graph import create_main_graph
g = create_main_graph()
nodes = list(g.get_graph().nodes.keys())
assert 'ai' in nodes and 'cicd' in nodes
print('nodes OK:', nodes)
"
```

**打样验证**（功能验证）：
- pytorch（12 skills，无 agents）：12 个 skills 全部出现在报告中，无 LLM context exceeded 错误；`skill_calls_agent` 为空（无 agents），`skill_calls_skill` 应命中 pr-review 引用 scrub-issue 等关系
- TensorRT-LLM（3 agents + 2 skills）：`AI_ENGINEERING.md` 生成，包含概览/Agents/Skills/功能域/发现与建议章节；`skill_calls_agent` 应命中 ad-model-onboard → ad-run-agent、ad-onboard-reviewer
- cccl（cursor 规则）：`.cursor/rules/*.mdc` 被正确提取，无 AGENTS.md 时 Layer 2 规范文档为空不影响流程
