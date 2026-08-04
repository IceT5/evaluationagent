# Spec: 修复 CICD Phase B Tool Use 补证未进入最终报告

- **spec_id**: `fix-cicd-tooluse-supplement-missing`
- **type**: bugfix
- **risk**: medium（改 `LLMBatchAgent.run`，CICD 主链路活跃节点；但改动局部、有死代码 B4 作行为参照）
- **状态**: 实施文档就绪，待用户确认后触发 `implement-verify-review` workflow
- **日期**: 2026-08-04
- **依据**: 四路并行根因追踪（confidence=high）+ design-reviewer 独立复核（go）

---

## 1. 背景与现象

CICD 分析有两条通路：(1) 静态 prompt 传采集信息给 LLM；(2) 信息过多的 workflow 用 **Phase B tool use（entity 级补证）** 由 LLM 自主补查（`config.batch_tool_use_enabled=True` 默认开，`batch_tool_use_script_enabled=False`，补证由 workflow batch 承担）。

**现象**（v52 pytorch 产物 `F:\eval-agent\data\projects\pytorch\v52_20260803_215105`）：
- `cicd/llm_response.md` 含 `## 增量补证（Tool Use）` 章节（line 773 起，~15000 行，125 个 workflow 补证块，"补证"出现 283 次）。
- `cicd/CI_ARCHITECTURE.md`、`report.html`、`ci_data.json`、`architecture.json`、`analysis_summary.json` 中补证标记**全部 0 命中**。

→ 补证被生产，但未进入最终报告。

---

## 2. 根因（断点链路）

```
Phase B 补证生产 ✅  _two_stage_batch_call_single (llm_invocation_agent.py:1525-1555)
   │  产出 entity_tool_outputs[].incremental_markdown
   ▼
LLMBatchAgent.run()  ← 主图实际调用节点 (orchestrator.py:181 add_node, :224 edge→merge)
   ├─ 构建 cicd_batch_outputs_data (line 2001-2016) ❌ 只取 response，丢弃 entity_tool_outputs
   ├─ else 分支提取 workflow_details (line 2079-2081) ❌ 只 update()，无补证回挂
   │     （B4 回挂逻辑 1012-1034 只在 LLMInvocationAgent.run()；
   │      self.invocation 是孤儿对象 orchestrator.py:153，从未 add_node，run() 永不执行）
   └─ _merge_responses → ResultMergingAgent._merge_layered (result_merging_agent.py:380-430)
         ✅ 独立遍历 entity_tool_outputs 拼「## 增量补证（Tool Use）」进 merged_response → 写盘 llm_response.md
            但 merged_response 仅展示/调试用（CLAUDE.md 禁止作渲染真相源）
   ▼
StageOrganizationAgent → organized_stage_details / report_artifacts  ← 只读 workflow_details_data.detail_markdown（无补证）
   ▼
CI_ARCHITECTURE.md (ReportGenerationAgent) / report.html (ReporterAgent)  ❌ 补证 0 命中
```

**一句话根因**：Phase B 补证被生产但被活跃路径 `LLMBatchAgent.run` 丢弃（B4 是死代码，拆分时遗漏迁移），只进了展示用 `merged_response`，没进结构化真相源 `workflow_details_data`，渲染端只读结构化字段故报告无补证。

**定性**：拆分 `LLMInvocationAgent → (LLMMultiRoundAgent + LLMBatchAgent)` 时的**回归 bug**——子类覆盖 `run()` 时遗漏迁移 B4。是 `pitfalls.md:16-20`「改 base 层/状态字段必须 grep 全部调用点」的重现。

**命名一致性已核实**：`_build_workflow_phase_b_entity`（ci_diagram_generator.py:2372）返回 `name=wf_name`（workflow 文件名），与 `_extract_batch_workflow_details` 的 key 正则 `[\w.-]+\.ya?ml`（:333）同源。B4 复活后不会因名称不齐静默跳过。

**AI 侧无需镜像**：`ai_llm_invocation_agent.py` 是 batch 级 tool use（:382-401），无 entity 级补证机制，是能力差异非对称 bug（pitfalls.md:22-26）。

---

## 3. 修复方案

**策略**：在离数据源最近的地方（`LLMBatchAgent.run`，原始 `batch_responses` 产出）把补证回挂进结构化真相源 `workflow_details_data`。符合「数据在源头结构化」原则，不反向提取、不破坏状态契约。

### 3.1 抽共享函数（llm_invocation_agent.py 模块级）

与 `_clean_incremental_markdown`(:225) / `_extract_batch_workflow_details`(:328) 同位，**不放 utils**（语义是 CICD 专属）。复用已有 `_clean_incremental_markdown`，不重复实现。

```python
def _attach_supplements_to_workflow_details(
    workflow_details_data: Dict[str, Any],
    batch_responses: List[Dict[str, Any]],
) -> Dict[str, int]:
    """把 Phase B entity_tool_outputs 补证回挂到 workflow_details_data.workflow_entries[wf].detail_markdown。

    遍历 batch_responses（原始，含 entity_tool_outputs），对每个 entity_type=="workflow"
    的补证，经 _clean_incremental_markdown 清洗后，按 name 匹配 workflow_entries 追加
    "**补证内容（Tool Use）**" 段落。

    Args:
        workflow_details_data: 结构化真相源（workflow_entries 须已组装完毕）
        batch_responses: _hybrid_batch_call 原始返回（每个含 prompt_path + entity_tool_outputs）

    Returns:
        {"hit": 命中 workflow 数, "miss": 未命中数, "chars": 清洗后总字符数}
    """
    entries = workflow_details_data.get("workflow_entries", {})
    hit = miss = chars = 0
    for resp in batch_responses or []:
        # [blocker] 空防御：batch_tool_use_enabled=false 时无 entity_tool_outputs 键
        for eto in (resp.get("entity_tool_outputs") or []):
            if eto.get("entity_type") != "workflow":
                continue
            incremental = (eto.get("incremental_markdown") or "").strip()
            if not incremental:
                continue
            wf_name = eto.get("name") or ""
            if not wf_name:
                eid = eto.get("entity_id") or ""
                wf_name = eid.removeprefix("workflow:") if eid.startswith("workflow:") else eid
            if not wf_name or wf_name not in entries:
                miss += 1
                continue
            cleaned = _clean_incremental_markdown(incremental)
            if not cleaned:
                continue
            existing = entries[wf_name].get("detail_markdown", "")
            entries[wf_name]["detail_markdown"] = existing.rstrip() + "\n\n**补证内容（Tool Use）**\n\n" + cleaned
            hit += 1
            chars += len(cleaned)
    return {"hit": hit, "miss": miss, "chars": chars}
```

### 3.2 LLMBatchAgent.run 调用（活跃路径修复）

**插入位置（blocker）**：在 batch 循环（`for batch in cicd_batch_outputs_data["batches"]:`，line 2042-2081）**结束后**，紧跟 line 2081、在「填充默认值」(line 2083-2087) **之前**。此时 `workflow_details_data.workflow_entries` 已全部 update，`batch_responses`（line 1991-1993）在作用域内且完整保留 entity_tool_outputs。

> **为何不能塞进 :2079 else 分支**：else 分支遍历的是 `cicd_batch_outputs_data["batches"]`（已剥离 entity_tool_outputs），取不到补证数据，修复会静默失效。

```python
        # [fix] 回挂 Phase B 补证到 workflow_details_data（结构化真相源）
        # 必须遍历原始 batch_responses（含 entity_tool_outputs），非 cicd_batch_outputs_data
        supp = _attach_supplements_to_workflow_details(workflow_details_data, batch_responses)
        if supp["hit"] or supp["miss"]:
            print(f"  [Batch] 补证回挂: 命中 {supp['hit']} / 未命中 {supp['miss']} workflow, +{supp['chars']} 字符")
```

### 3.3 LLMInvocationAgent.run B4 替换（消除双路径不一致）

将 line 1012-1034 的 B4 内联逻辑替换为调用共享函数（保留原 prompt_path 反查，回挂细节委托共享函数）。该路径虽是死代码，但替换后保证两路径行为一致 + `tests/test_full_analysis.py:62` 直接调 `run()` 时行为正确。

```python
                # B4: 回挂补证（共享函数，与 LLMBatchAgent 一致）
                orig_response = next((r for r in responses if r.get("prompt_path") == prompt_path), None)
                if orig_response:
                    _attach_supplements_to_workflow_details(workflow_details_data, [orig_response])
```

---

## 4. 评审 blocker（已采纳）

| # | blocker | 采纳方式 |
|---|---------|----------|
| 1 | 共享函数调用位置须在 batch 循环外、遍历 batch_responses | §3.2 显式写明插入位置 + "为何不能塞进 else" |
| 2 | `entity_tool_outputs` 须 `or []` 空防御（覆盖 tool_use=false） | §3.1 共享函数内 `(resp.get("entity_tool_outputs") or [])` |

**评审排除的替代**：① ResultMergingAgent 回挂（跨 Agent 写权扩散，违反单一职责）；② 渲染端读 merged_response（违反「不从 merged_response 反提」pitfalls.md:47-51）；③ AI 侧镜像（无对称 bug）。

---

## 5. 待用户确认的决策点（默认采用，可调整）

> 用户暂离，按 design-reviewer 推荐默认。用户回来后可推翻。

1. **展示策略 = 全量回挂 + 统计日志**（YAGNI）。首版恢复正确性优先，共享函数打印命中/字符数；若实测 `CI_ARCHITECTURE.md > 5MB` 或单 workflow 补证异常大，再在同方案内补精选/折叠。**已知副作用**：超大项目（如 pytorch 142 workflow / 125 补证）报告会显著膨胀。
2. **范围 = 仅核心 B4 修复**。死代码清理（`self.invocation` 孤儿、`LLMInvocationAgent.run` 标 deprecated）另开 issue，避免一个 PR 混两个高风险动作。

---

## 6. 测试边界

| 层 | 断言 | 备注 |
|----|------|------|
| L1 单测 | `_attach_supplements_to_workflow_details` 纯函数：name 匹配命中 / 不匹配跳过不报错 / `entity_type≠workflow` 过滤 / 空 incremental 跳过 / 空 entity_tool_outputs（tool_use=false）不异常 | 直接构造入参，不依赖 LLM |
| L2 集成 | `LLMBatchAgent.run` 处理含 `entity_tool_outputs` 的 batch_responses → `workflow_details_data["workflow_entries"][<wf>]["detail_markdown"]` 含 "**补证内容（Tool Use）**" | 用 cassette/fixture，不走真实 LLM |
| L3 真相源 | 跑小项目端到端 → state 的 `workflow_details_data[...].detail_markdown` 含补证标记 | |
| L4 黑盒 | `CI_ARCHITECTURE.md` 对应 workflow 章节含补证文本（注意 `_render_markdown_from_report_artifacts` 会重编号标题，断言不依赖原始标题号）；`report.html` 对应卡片含补证；`batch_tool_use_enabled=false` 项目无空补证块、无异常 | verify L4 不经 CLI 解析层，本修复不改 CLI，无 CLI 解析风险 |

L4 黑盒门不过退回人工（≤3 次重试），按 `implement-verify-review` workflow 约定。

---

## 7. 不在本次范围

- 死代码清理（`self.invocation` 孤儿 orchestrator.py:153 / `LLMInvocationAgent.run` 标 deprecated）→ 另开 issue（需确认 tests/外部脚本无引用，`test_full_analysis.py:62` 直接调 run）。
- 补证精选/折叠/轻量标注策略 → 实测报告膨胀超阈值再议。
- AI 侧镜像改动 → 无对称 bug。
- `cicd_batch_outputs_data` 扩字段保留结构化补证（非 markdown）→ 未来下游需要再议。

---

## 8. 风险与回滚

| 风险 | 严重度 | 缓解 |
|------|--------|------|
| 全量回挂致报告膨胀 | 🟡 | 共享函数统计日志监控；超阈值在同方案内补精选 |
| 实现者误把调用塞进 else 分支致静默失效 | 🔴（已在 spec 显式防范） | §3.2 明确插入位置 + 理由 |
| `tool_use=false` 空键异常 | 🔴（已防御） | §3.1 `or []` |
| 改动 `LLMInvocationAgent.run` 影响 `test_full_analysis.py` | 🟢 | 只替换 B4 块为函数调用，不改签名/存在性；该测试反成多一条回归路径 |

**回滚**：单点改动（共享函数 + 两个调用点），revert 单 commit 即可。

---

## 9. 触发确定性核心段

用户确认后执行：
```
Workflow(
  scriptPath=".claude/workflows/implement-verify-review.wf.js",
  args={
    spec_doc: <本文件内容>,
    feature: "fix-cicd-tooluse-supplement-missing",
    type: "bugfix",
    spec_id: "fix-cicd-tooluse-supplement-missing"
  }
)
```
