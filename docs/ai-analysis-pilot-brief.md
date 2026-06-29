# AI 工程化分析功能 — 试点分析说明

> 📌 AI 工程化分析功能已落地（双引擎之一）。本文档为试点验证说明，最新架构见 [ARCHITECTURE.md](../ARCHITECTURE.md) §3.6。

本文档用于指导新 session 对试点项目进行 AI 工程化分析，验证分析效果。

---

## 一、分析目标

对目标项目（如 pytorch、TensorRT-LLM、cccl 等）进行 AI 工程化分析，产出以下内容：

1. **项目 AI 工具化概述**：使用了哪些 AI 框架/平台（Claude Code、Cursor、Codex 等）
2. **功能域划分**：将所有 agent/skill/config 按职责分组
3. **逐 item 深度分析**：每个 agent/skill 的职责、边界、调用关系、问题点、证据
4. **结构特征**：孤立 item、循环依赖
5. **评分与建议**：架构设计、模块化、文档、复用性、可维护性五个维度

---

## 二、分析对象（扫描范围）

### 主要扫描目录

| 目录/文件 | 类型 | 说明 |
|----------|------|------|
| `.claude/agents/*.md` | Claude agent | Claude Code agent 定义 |
| `.claude/skills/*/SKILL.md` | Claude skill | Claude Code skill 定义 |
| `.claude/commands/*.md` | Claude command | Claude Code 自定义命令 |
| `.codex/agents/*.toml` | Codex agent | OpenAI Codex agent 定义 |
| `.cursor/rules/*.mdc` | Cursor rule | Cursor 规则文件 |
| `.cursor/mcp.json` | MCP config | MCP 工具配置 |
| `AGENTS.md` / `CLAUDE.md`（含子目录） | 规范文档 | 项目 AI 使用规范 |
| `agents/`、`skills/`、`tools/` 等启发式目录 | Generic item | 其他 AI 相关文件 |

### 调用关系提取

通过正则匹配文件内容中的 agent/skill 名称引用，构建调用关系图：
- 正向：我调用了谁（skill → agent、skill → skill、agent → skill）
- 反向：谁调用了我（运行时反推）
- 正则模式：`(?<![\w-]){name}(?![\w-])`（连字符适配，避免误匹配）

---

## 三、多轮分析流程

### Round 0：全局概览（静态 prompt）

**输入**：
- 项目名称
- AI 工具类型统计（Claude agents/skills 数量、Codex agents 数量、Cursor rules 数量等）
- 关系图摘要（调用对数统计、孤立 item 列表）
- 规范文档列表（仅路径，不注入全文）

**输出**：
- 项目 AI 工程化概述
- 关键约束与初步风险点
- 建议的分析关注面

---

### Round 1：功能域划分（静态 prompt）

**输入**：
- 全量 item 摘要清单（name + type + description + tools）
- 关系图摘要（逐条列出 A→B）
- 规范文档约束摘要（如有）

**输出**：
- 功能域划分表格（| 域名 | 包含 items | 说明 |）
- 每个域的展开说明

---

### Round 2：JSON 域结构（静态 prompt）

**输入**：基于 Round 1 的会话上下文

**输出**：
```json
{
  "domains": [
    {
      "id": "domain-xxx",
      "name": "域名称",
      "items": [
        {"name": "item-name", "type": "agent|skill|config", "description": "..."}
      ]
    }
  ],
  "cross_domain_links": [
    {"source": "domain-a", "target": "domain-b", "reason": "..."}
  ]
}
```

---

### Batch 分析：逐 item 深挖（Tool Use 模式）

**执行时机**：Round 0-2 完成后，batch 内部并发执行

**每个 batch 的 prompt 构成**：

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

## 可用工具

LLM 可以调用以下工具按需获取信息：
- list_items(item_type)：列出所有 AI items
- list_files(dir_path, recursive)：列出目录文件
- read_file(path, start_line, end_line, max_chars)：读取文件原始内容
- search_keyword(keyword, scope, context_lines)：grep 搜索
- get_relationships(item_name)：查询调用关系

## 输出要求

对每个 item 输出：

## {item_name}

### 职责
[一句话，≤50 字]

### 边界
[一句话，≤50 字]

### 详细分析
[多段落深入分析]

### 调用关系
- 调用：...
- 被调用：...

### 问题点
- 问题1：...（如无则写"无明显问题"）

### 证据
- `路径:行号` [说明]
```

**配额**：每个 item 最多 20 次 tool call

---

### Final Summary Round（静态 prompt）

**输入**：
- domain 结构 JSON
- 每个 item 的摘要卡片（职责 + 边界 + 问题点 + 证据数）
- 规范文档约束摘要

**输出**：
```json
{
  "scores": {
    "architecture_design": {"score": 8, "rationale": "..."},
    "modularity": {"score": 7, "rationale": "..."},
    "documentation": {"score": 6, "rationale": "..."},
    "reusability": {"score": 7, "rationale": "..."},
    "maintainability": {"score": 6, "rationale": "..."}
  },
  "strengths": [...],
  "weaknesses": [...],
  "recommendations": [...],
  "notable_observations": [
    {
      "type": "isolated_items",
      "items": ["skill-foo"],
      "note": "以下 item 未被其他 item 引用，建议核实是否为预期设计"
    }
  ],
  "structural_features": {
    "isolated_items": [...],
    "cycles": [...],
    "total_items": N,
    "total_relationships": M
  }
}
```

---

## 四、试点分析的执行方式

由于完整的 AI 子图尚未实现，试点分析建议**手动模拟**以下步骤：

### Step 1：扫描项目

手动或用脚本扫描目标项目，收集：
- 所有 agent/skill/config 的路径和基本信息
- 调用关系（通过 grep 名称引用）
- 规范文档（AGENTS.md / CLAUDE.md）

### Step 2：构建 Round 0-2 的 prompt

按照上面的 prompt 模板，手动构建 Round 0、Round 1、Round 2 的输入，发给 LLM，记录输出。

### Step 3：构建 batch prompt

按照 domain 划分结果，将 items 分批，每批构建 batch prompt，发给 LLM（可以用 tool use 模式）。

### Step 4：构建 Final Summary prompt

将 batch 输出的摘要卡片汇总，构建 Final Summary prompt，发给 LLM。

### Step 5：评估分析效果

重点关注：
1. **域划分是否合理**：LLM 划分的 domain 是否符合项目实际结构？
2. **职责/边界是否准确**：LLM 对每个 item 的描述是否准确？
3. **证据是否可追溯**：LLM 给出的证据路径是否真实存在？
4. **问题点是否有价值**：LLM 发现的问题是否是真实的工程问题？
5. **Tool Use 效果**：LLM 是否合理使用了 tool，有没有过度探索或遗漏？

---

## 五、试点项目推荐

| 项目 | 推荐原因 |
|------|---------|
| `F:/code/evaluationagent`（本项目） | 有完整的 AGENTS.md + CLAUDE.md，有 skills 目录，关系清晰 |
| pytorch | 有 `.claude/skills/` 目录，item 数量适中（~10-15 个） |
| TensorRT-LLM | 有 Cursor rules，可以测试多平台混合场景 |

**建议先用本项目（evaluationagent）做试点**，因为：
- 你对项目结构最熟悉，容易判断分析结果是否准确
- 有完整的规范文档（AGENTS.md + CLAUDE.md）
- 有 skills 目录，可以测试 skill 分析效果

---

## 六、关键验证点

试点分析完成后，请重点验证：

| 验证点 | 期望结果 |
|--------|---------|
| 域划分准确性 | domain 与项目实际模块对应 |
| 职责描述准确性 | 一句话职责与实际功能一致 |
| 证据可追溯性 | 所有 `路径:行号` 都真实存在 |
| 调用关系完整性 | 关系图与实际代码一致 |
| 问题点有效性 | 发现的问题是真实的工程问题 |
| Tool Use 效率 | 平均每 item 使用 tool call 次数合理（5-15 次） |
| 分析深度 | 详细分析段落是否有实质内容 |

---

## 七、注意事项

1. **规范文档不注入 batch**：AGENTS.md / CLAUDE.md 只在 Round 0 作为背景参考，不直接注入 batch prompt
2. **domain 以 Round 2 的 JSON 为准**：batch 分析时 LLM 自报的 domain 字段忽略，以 Round 2 产出为准
3. **孤立 item 不是错误**：可能是 CLI 入口或工具类，需要人工核实
4. **循环依赖需关注**：大多数情况是架构问题，但也有合法场景（如事件系统）
5. **Tool Use 配额**：每个 item 最多 20 次 tool call，重试时逐次收紧（20/16/12）
