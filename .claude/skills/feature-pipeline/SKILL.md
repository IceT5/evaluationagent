---
name: feature-pipeline
description: >-
  Eval-Agent 特性交付流水线。当用户提出新功能/新特性/新需求、"加一个 X"、"实现 Y"、
  改造现有行为、修 bug、重构/架构优化，或任何会改动代码或用户可感知能力的诉求时，
  必须使用此 skill 按标准链执行，不要直接动手写代码。纯文案/配置/typo 走轻量路径。
---

# 特性交付流水线

## 第 0 步：分流（决定走哪条路径）
判定：
- `type`：feature / bugfix / refactor / trivial / docs
- `scope`：受影响层（CLI / Core / Agent / Skill / Storage / state / 报告）
- `risk`：low / medium / high
- `needs_symmetry`：是否触及 CICD 或 AI 单侧

**high-risk 信号**（命中即完整流程 + 对称 + 回归）：动 `state.py` / `main_graph.py` / `base_agent.py` / `cli/app.py` / `storage/` / `llm/` / `core/interrupt.py` / `skills/` 提取器 / `report_contract` / `*_assembled_data` / 双引擎单侧。

👤 risk=high 或 type 不明 → **给用户确认分类**后再继续。

---

## 轻量路径（trivial / docs）
直接改 → 调 `verify-eval-agent`（**仅 L1+L2+L3，跳 L4**）→ 更新 CHANGELOG → 本地 commit。**不进下面的完整链。**

---

## 完整链（feature / bugfix / refactor）

### 1. 复用检查
扫 `agents/` / `skills/` / `fix/` 是否已有可复用实现；查 `docs/reviewer-reporter-refactor-design.md`（约 1610 行待提炼公共模块）。能扩展就不新建。

### 2. 列方案
3-4 个候选 + 各自代价 + 推荐（不单一答案、不穷举）。

### 3. 独立评审（动手前，硬规则）
派 `design-reviewer`（opus，独立上下文）评审方案。**逐条处理**评审意见：采纳就改方案，不采纳给理由。

### 4. 外部符号核对
涉及 LangGraph / LangChain / Pydantic 外部 API → 真环境核对 linchpin，核对前标 `UNVERIFIED`。

### 5. 写实施文档
精确到 Agent / state 字段 / 图节点 / 测试用例边界（假定 implementer 零上下文）。

### 6. 开启 override（仅当需动高风险模块）
若实施会动高风险模块，**评审通过 + 用户确认后**执行 `python .claude/hooks/debug_override.py`（开 60 分钟 override 窗口）。👤 告知用户已开启及到期时间。

### 7. 实施
派 `implementer`（sonnet）按实施文档落地 + 单测。

### 8. 自验外部终态（硬门）
调 `verify-eval-agent`，跑四层（L1/L2/L3/L4）。
- 不过 → 回第 7 步让 implementer 修。
- **3 次仍不过 → 👤 退回人工介入**（不无限循环）。

### 9. 对称检查（仅 needs_symmetry）
`verify-eval-agent` 的 L3 已含双引擎对称 audit。不通过则补 AI/CICD 对称方，重跑 verify。

### 10. 独立 review
派 `code-reviewer`（opus，独立上下文）review + 必要时系统化调试。有问题回第 7 步。

### 11. 收尾
- 文档同源：`ARCHITECTURE.md`（Agent 清单/状态字段变了？）/ `README.md` / `CHANGELOG.md`（**CHANGELOG = commit message**）。
- 清除 override：`python .claude/hooks/debug_override.py clear`。
- 本地 git commit（项目规范：每次修改必须提交，不得遗漏）。

### 12. 若踩坑
复盘 → `docs/pitfalls.md`（症状/根因/修法，加最上面）+ `CLAUDE.md` 正向规则。更新 `docs/handoff.md`。

---

## 类型特别提示
- **bugfix**：第 2-3 步从轻，重点在**系统化调试（根因优先，禁止症状修复）** + verify 的**回归**断言。
- **refactor**：第 1 步复用检查是**重点**（对治技术债）+ verify 的**回归**（不破坏现有行为）+ 影响范围分析。
- **test / 测试基建**（补 fixture / 测试 / L4 黑盒门 / mock 等）：归类 refactor/test，走完整链；verify 重点是**新增测试本身能跑通（含 L4）+ 回归不破坏现有测试**，设计评审从轻。注意：补 L4 若要改 `llm/` 等高风险模块，仍需走完评审 + override。
