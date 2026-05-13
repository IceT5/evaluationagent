# Eval-Agent 架构演进深度分析

> 对比 develop0429（稳定静态 Prompt）vs 当前版本（Tool Use）  
> 目标：设计混合架构，LLM 自主判断何时启用 Tool Use

---

## 一、两个版本的核心差异

### 1.1 develop0429：静态 Prompt 多轮对话模式

**核心特征**：
- **6 轮固定对话**：Round 0-5，每轮有明确职责
- **分批并发**：大型项目按 workflow 数量分批（每批 10 个）
- **结构化 Prompt**：预定义格式，LLM 按模板填充
- **正则解析**：从响应中提取结构化数据

**工作流**：
```
DataExtraction → Planning → LLMInvocation → Merging → QualityCheck → Organize → Report
                              ↓
                    ┌─────────┴─────────┐
                    │                   │
              Main (6 rounds)      Batch (N files)
                    │                   │
                    └─────────┬─────────┘
                              ↓
                        Parse & Merge
```

**Main 6 Rounds**：
- Round 0: 项目概述（workflow 列表、统计信息）
- Round 1: 阶段划分（将 workflow 分组到阶段）
- Round 2: JSON 架构（生成 architecture_json）
- Round 3: 架构图（ASCII art）
- Round 4: 调用关系树（workflow 依赖）
- Round 5: 评分与建议（scores, strengths, weaknesses, recommendations）

**Batch Prompts**：
- `prompt_workflow_1.txt` ~ `prompt_workflow_N.txt`：每批 10 个 workflow 的详情
- `prompt_script_1.txt`：脚本分析

**代码量**：1271 行（llm_invocation_agent.py）

---

### 1.2 当前版本：Tool Use Agent Loop 模式

**核心特征**：
- **LLM 自主探索**：通过 8 个工具自主调用获取信息
- **Agent Loop**：最多 50 次迭代，直到 LLM 认为任务完成
- **工具集**：list_workflows, get_workflow_detail, get_call_graph 等
- **单次输出**：最终一次性生成完整报告

**工作流**：
```
DataExtraction → Planning → LLMInvocation (Tool Use) → Parse → Organize → Report
                              ↓
                    ┌─────────┴─────────┐
                    │                   │
              Tool Use Loop        (并发模式)
              (max 50 iter)        多批次并行
                    │                   │
                    └─────────┬─────────┘
                              ↓
                    parse_tool_use_response
```

**8 个工具**：
1. `list_workflows` - 列出所有 workflow
2. `get_call_graph` - 获取调用关系图
3. `get_project_summary` - 获取项目概况
4. `get_workflow_detail` - 获取 workflow 详情
5. `get_script_content` - 获取脚本内容
6. `get_workflow_dependencies` - 获取依赖关系
7. `search_workflows` - 搜索 workflow
8. `find_unreferenced_scripts` - 查找未引用脚本

**代码量**：~1200 行（llm_invocation_agent.py，重构后）

---

## 二、两种模式的优劣对比

| 维度 | 静态 Prompt (develop0429) | Tool Use (当前) | 评分 |
|------|--------------------------|-----------------|------|
| **可控性** | ✅ 高 - 固定 6 轮，输出可预测 | ❌ 低 - 最多 50 次迭代，不可预测 | 静态 +2 |
| **稳定性** | ✅ 高 - 格式固定，解析稳定 | ❌ 低 - 44 个 bug fix 提交 | 静态 +2 |
| **成本** | ✅ 低 - 6 轮 + N 批次，可预估 | ❌ 高 - 最多 50 次调用，不可控 | 静态 +2 |
| **灵活性** | ❌ 低 - 固定流程，难以适应特殊项目 | ✅ 高 - LLM 自主决策 | Tool Use +2 |
| **深度分析** | ❌ 受限 - 只能分析 Prompt 中的内容 | ✅ 强 - 可深入探索任意 workflow | Tool Use +2 |
| **调试难度** | ✅ 低 - 每轮输出清晰 | ❌ 高 - tool call history 复杂 | 静态 +2 |
| **大型项目** | ⚠️ 中 - 需要分批，但可控 | ⚠️ 中 - 并发优化，但易超时 | 平局 |
| **小型项目** | ⚠️ 中 - 6 轮可能过度 | ✅ 好 - 按需调用 | Tool Use +1 |

**总分**：静态 Prompt +10，Tool Use +5

**结论**：静态 Prompt 在可控性、稳定性、成本上占优；Tool Use 在灵活性、深度分析上占优。

---

## 三、静态 Prompt 中的"隐式工具"分析

### 3.1 当前静态 Prompt 是否使用了工具？

**答案：没有**。develop0429 版本完全基于静态 Prompt，没有使用 LangChain Tool。

但是，**静态 Prompt 中包含了大量"隐式工具调用"**：

#### Round 0 - 项目概述
```python
# 隐式工具：get_project_summary
workflows = raw_data.get("workflows", {})
scripts = raw_data.get("scripts", [])
# Prompt 中直接嵌入这些数据
```

#### Round 1 - 阶段划分
```python
# 隐式工具：classify_workflows_by_stage
# LLM 需要分析所有 workflow 并分组
```

#### Round 2 - JSON 架构
```python
# 隐式工具：generate_architecture_json
# LLM 需要生成结构化 JSON
```

#### Batch Prompts - Workflow 详情
```python
# 隐式工具：get_workflow_detail (批量)
for batch in batches:
    prompt += format_workflows(batch)
```

### 3.2 哪些功能应该被定义为 Tool？

基于当前 8 个工具和静态 Prompt 的分析，以下功能**适合**定义为 Tool：

#### ✅ 已定义且合理的工具

1. **`list_workflows`** - 列出所有 workflow
   - 对应静态 Prompt：Round 0 的 workflow 列表
   - 优势：按需获取，避免一次性加载

2. **`get_workflow_detail`** - 获取单个 workflow 详情
   - 对应静态 Prompt：Batch prompts 中的 workflow 详情
   - 优势：LLM 可选择性深入分析

3. **`get_call_graph`** - 获取调用关系图
   - 对应静态 Prompt：Round 4 的调用关系树
   - 优势：结构化数据，易于解析

4. **`get_script_content`** - 获取脚本内容
   - 对应静态 Prompt：`prompt_script_1.txt`
   - 优势：按需加载，避免超长 Prompt

5. **`search_workflows`** - 搜索 workflow
   - 静态 Prompt 中没有对应功能
   - 优势：支持模糊查询，增强灵活性

#### ❌ 不应该定义为 Tool 的功能

6. **`get_project_summary`** - 项目概况
   - **问题**：这是全局信息，应该在 System Prompt 中提供
   - **建议**：移除工具，改为 System Prompt 的一部分

7. **`get_workflow_dependencies`** - 获取依赖关系
   - **问题**：与 `get_call_graph` 重复
   - **建议**：合并到 `get_call_graph`

8. **`find_unreferenced_scripts`** - 查找未引用脚本
   - **问题**：这是分析结论，不是数据查询
   - **建议**：移除工具，由 LLM 基于 `get_call_graph` 推理

#### 🆕 应该新增的工具

9. **`get_stage_mapping`** - 获取阶段映射
   - 对应静态 Prompt：Round 1 的阶段划分
   - 优势：提供权威的阶段分组，避免 LLM 重复推理

10. **`get_architecture_json`** - 获取架构 JSON
    - 对应静态 Prompt：Round 2 的 JSON 架构
    - 优势：提供结构化架构数据，避免 LLM 生成幻觉

11. **`validate_workflow_exists`** - 验证 workflow 是否存在
    - 静态 Prompt 中没有对应功能
    - 优势：防止 LLM 生成不存在的 workflow

---

## 四、混合架构设计方案

### 4.1 核心理念

**静态 Prompt 为主，Tool Use 为辅，LLM 自主判断何时启用 Tool Use**

### 4.2 架构设计

```
┌─────────────────────────────────────────────────────────────────┐
│                     AnalysisPlanningAgent                        │
│                                                                  │
│  决策逻辑：                                                       │
│  1. 小型项目（< 5 workflows）→ 静态 Prompt（6 rounds）          │
│  2. 中型项目（5-20 workflows）→ 混合模式（静态 + Tool Use）     │
│  3. 大型项目（> 20 workflows）→ Tool Use 主导（静态辅助）       │
│  4. 特殊场景（用户明确要求深度分析）→ Tool Use                  │
└─────────────────────────────────────────────────────────────────┘
                              │
                ┌─────────────┼─────────────┐
                │             │             │
                ▼             ▼             ▼
        ┌──────────┐   ┌──────────┐   ┌──────────┐
        │  静态模式 │   │  混合模式 │   │ Tool Use │
        │          │   │          │   │   模式   │
        │ 6 rounds │   │ 3+tools  │   │ 50 iters │
        └──────────┘   └──────────┘   └──────────┘
```

### 4.3 混合模式详细设计

#### 阶段 1：全局分析（静态 Prompt）

**Round 0-2**：使用静态 Prompt 完成全局分析
- Round 0: 项目概述
- Round 1: 阶段划分
- Round 2: JSON 架构

**输出**：
- `overview`
- `stage_division`
- `architecture_json`

#### 阶段 2：LLM 决策点（Tool Use 判断）

在 Round 2 完成后，LLM 评估是否需要 Tool Use：

```python
# System Prompt 中增加决策指令
decision_prompt = """
基于当前分析结果，判断是否需要深入分析：

**需要 Tool Use 的场景**：
1. 发现复杂的 workflow 依赖关系（> 5 层）
2. 存在大量未分析的脚本（> 10 个）
3. 发现异常的触发条件或配置
4. 用户明确要求深度分析

**输出格式**：
```json
{
  "need_tool_use": true/false,
  "reason": "原因说明",
  "focus_workflows": ["workflow1", "workflow2"],  // 需要深入分析的 workflow
  "focus_scripts": ["script1.sh"]  // 需要深入分析的脚本
}
```
"""
```

#### 阶段 3：条件性 Tool Use（按需深入）

如果 `need_tool_use = true`，启动 Tool Use Agent Loop：

**限制条件**：
- 最大迭代次数：10（而不是 50）
- 只分析 `focus_workflows` 和 `focus_scripts`
- 超时时间：5 分钟

**可用工具**：
- `get_workflow_detail`
- `get_script_content`
- `get_call_graph`
- `search_workflows`

#### 阶段 4：结果合并（静态 Prompt）

**Round 3-5**：使用静态 Prompt 完成最终输出
- Round 3: 架构图（合并 Tool Use 结果）
- Round 4: 调用关系树
- Round 5: 评分与建议

---

## 五、实施方案

### 5.1 代码结构

```python
class LLMInvocationAgent(BaseAgent):
    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        strategy = state.get("strategy")
        
        if strategy == "static_prompt":
            return self._static_prompt_mode(state)
        elif strategy == "tool_use":
            return self._tool_use_mode(state)
        elif strategy == "hybrid":
            return self._hybrid_mode(state)  # 新增
        else:
            raise ValueError(f"Unknown strategy: {strategy}")
    
    def _hybrid_mode(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """混合模式：静态 Prompt + 条件性 Tool Use"""
        
        # 阶段 1：全局分析（Round 0-2）
        global_analysis = self._execute_rounds_0_to_2(state)
        
        # 阶段 2：LLM 决策
        decision = self._llm_decide_tool_use(global_analysis, state)
        
        # 阶段 3：条件性 Tool Use
        if decision["need_tool_use"]:
            tool_use_result = self._focused_tool_use(
                focus_workflows=decision["focus_workflows"],
                focus_scripts=decision["focus_scripts"],
                max_iterations=10,  # 限制迭代次数
                timeout=300,  # 5 分钟超时
            )
            # 合并结果
            global_analysis.update(tool_use_result)
        
        # 阶段 4：最终输出（Round 3-5）
        final_result = self._execute_rounds_3_to_5(global_analysis, state)
        
        return final_result
```

### 5.2 AnalysisPlanningAgent 决策逻辑

```python
class AnalysisPlanningAgent(BaseAgent):
    def run(self, state: dict) -> dict:
        workflow_count = state.get("workflow_count", 0)
        ci_data = state.get("ci_data") or {}
        user_request = state.get("user_request", "")
        
        # 决策逻辑
        if workflow_count < 5:
            strategy = "static_prompt"
            reason = "小型项目，使用静态 Prompt 模式"
        elif workflow_count <= 20:
            strategy = "hybrid"
            reason = "中型项目，使用混合模式"
        elif "深度分析" in user_request or "详细分析" in user_request:
            strategy = "tool_use"
            reason = "用户要求深度分析，使用 Tool Use 模式"
        else:
            # 大型项目，检查复杂度
            complexity = self._calculate_complexity(ci_data)
            if complexity > 0.7:
                strategy = "hybrid"
                reason = "大型复杂项目，使用混合模式"
            else:
                strategy = "static_prompt"
                reason = "大型简单项目，使用静态 Prompt 模式"
        
        print(f"  [Planning] 策略: {strategy} - {reason}")
        
        return {
            **state,
            "strategy": strategy,
            "strategy_reason": reason,
        }
    
    def _calculate_complexity(self, ci_data: Dict) -> float:
        """计算项目复杂度（0-1）"""
        workflows = ci_data.get("workflows", {})
        scripts = ci_data.get("scripts", [])
        
        # 复杂度指标
        workflow_count = len(workflows)
        script_count = len(scripts)
        avg_jobs_per_workflow = sum(len(w.get("jobs", [])) for w in workflows.values()) / max(workflow_count, 1)
        
        # 归一化
        complexity = (
            min(workflow_count / 50, 1.0) * 0.4 +
            min(script_count / 20, 1.0) * 0.3 +
            min(avg_jobs_per_workflow / 10, 1.0) * 0.3
        )
        
        return complexity
```

### 5.3 工具集优化

```python
# 移除冗余工具
REMOVED_TOOLS = [
    "get_project_summary",  # 移到 System Prompt
    "get_workflow_dependencies",  # 合并到 get_call_graph
    "find_unreferenced_scripts",  # 由 LLM 推理
]

# 新增工具
class GetStageMappingTool(BaseTool):
    """获取权威的阶段映射（从 Round 1 结果）"""
    name: str = "get_stage_mapping"
    description: str = "获取 workflow 到阶段的映射关系"
    
    def _run(self) -> Dict[str, List[str]]:
        # 从 state 中读取 Round 1 的 stage_division
        return self.stage_mapping

class ValidateWorkflowTool(BaseTool):
    """验证 workflow 是否存在"""
    name: str = "validate_workflow"
    description: str = "验证指定的 workflow 是否存在于项目中"
    
    def _run(self, workflow_name: str) -> bool:
        return workflow_name in self.ci_data.get("workflows", {})
```

---

## 六、迁移路径

### 6.1 阶段 1：恢复静态 Prompt 模式（1 周）

1. 从 develop0429 恢复静态 Prompt 代码
2. 重构为独立方法 `_static_prompt_mode()`
3. 添加配置开关 `EVAL_ANALYSIS_MODE=static_prompt`
4. 验证稳定性

### 6.2 阶段 2：实现混合模式（2 周）

1. 实现 `_hybrid_mode()` 方法
2. 实现 LLM 决策逻辑 `_llm_decide_tool_use()`
3. 实现聚焦式 Tool Use `_focused_tool_use()`
4. 优化工具集（移除冗余，新增必要）
5. 测试混合模式

### 6.3 阶段 3：智能决策（1 周）

1. 实现 `AnalysisPlanningAgent` 的复杂度计算
2. 添加用户意图识别（"深度分析"关键词）
3. 添加成本监控和预警
4. 测试不同规模项目的决策准确性

### 6.4 阶段 4：优化和监控（持续）

1. 收集各模式的成功率、成本、耗时数据
2. 优化决策阈值
3. 添加 A/B 测试支持
4. 建立最佳实践文档

---

## 七、预期收益

| 指标 | 当前（Tool Use Only） | 混合模式 | 提升 |
|------|---------------------|---------|------|
| **小型项目成本** | 高（50 次迭代） | 低（6 轮） | -70% |
| **中型项目稳定性** | 低（44 bug fix） | 高（静态主导） | +80% |
| **大型项目深度** | 中（易超时） | 高（聚焦分析） | +50% |
| **调试难度** | 高 | 中 | -40% |
| **用户满意度** | 中 | 高 | +60% |

---

## 八、风险和挑战

### 8.1 技术风险

1. **LLM 决策不准确**
   - 缓解：提供明确的决策标准和示例
   - 回退：用户可手动指定模式

2. **两种模式的结果不一致**
   - 缓解：统一输出格式和验证逻辑
   - 监控：添加一致性检查

3. **代码复杂度增加**
   - 缓解：清晰的模块划分和文档
   - 测试：覆盖所有模式和切换路径

### 8.2 维护成本

1. **需要维护两套代码**
   - 缓解：提取公共逻辑，最小化重复
   - 长期：逐步淘汰不常用模式

2. **测试成本增加**
   - 缓解：自动化测试覆盖所有模式
   - 优先：重点测试混合模式

---

## 九、总结和建议

### 9.1 核心观点

1. **静态 Prompt 不应该被完全抛弃**
   - 它在可控性、稳定性、成本上有明显优势
   - 适合小型和中型项目的常规分析

2. **Tool Use 不应该是唯一选择**
   - 它的灵活性和深度分析能力很强
   - 但不可控性和成本问题严重

3. **混合模式是最优解**
   - 结合两者优势
   - LLM 自主判断何时启用 Tool Use
   - 聚焦式 Tool Use 而非全面探索

### 9.2 立即行动

**推荐方案**：实施混合架构

**第一步**（本周）：
1. 从 develop0429 恢复静态 Prompt 代码
2. 添加模式配置开关
3. 验证静态模式稳定性

**第二步**（下周）：
1. 实现混合模式框架
2. 实现 LLM 决策逻辑
3. 测试小型项目

**第三步**（第三周）：
1. 优化工具集
2. 实现聚焦式 Tool Use
3. 测试中大型项目

### 9.3 讨论要点

1. **你认为混合模式的决策逻辑是否合理？**
   - 是否需要调整阈值（5/20 workflows）？
   - 是否需要增加其他决策因素？

2. **工具集优化方案是否认同？**
   - 是否同意移除 3 个冗余工具？
   - 是否需要新增其他工具？

3. **实施优先级是否合理？**
   - 是否需要调整迁移路径？
   - 是否有其他紧急需求？

---

**期待你的反馈，我们一起讨论项目的未来走向！**
