# Reviewer/Reporter 公共模块提炼设计

> **状态**：待实施。AI 分析功能已交付，但本「公共模块提炼」重构（约 1610 行迁入 `common/`）截至 2026-06 仍未落地（仓库无 `common/` 模块），可择期实施。
>
> **2026-08-03 复核**：确认仍未落地——`src/evaluator/common/` 不存在；`FixExecutor` 仍在 `fix/strategy.py:120-164`（未迁 `common/fix/executor.py`）；`BidirectionalValidator`/`ReviewPolicy`/`MarkdownRenderer`/`HtmlPageBuilder` 均未抽取。本文档为**设计性质**，非已交付能力，阅读时勿误认为代码已如此组织。
> **背景**：基于对 reviewer_agent.py / reporter_agent.py / fix/ 目录的深度分析，识别出约 1,610 行可提炼的公共模块。当前暂不实施，原因是改动风险较高，优先保证 AI 分析功能的交付。

---

## 一、可提炼模块总览

### Tier 1：零成本搬迁（约 350 行，纯移文件，零逻辑改动）

| 来源文件 | 函数/类 | 行号 | 提炼目标 |
|---------|---------|------|---------|
| reporter_agent.py | `_to_anchor` | 442-445 | `common/html/anchor.py:to_anchor` |
| reporter_agent.py | `_escape_html` | 2490-2497 | `common/html/escape.py:escape_html` |
| reporter_agent.py | `_open_browser` | 2499-2508 | `common/io/browser.py:open_in_browser` |
| reporter_agent.py | `_load_architecture_json` | 187-195 | `common/io/loaders.py:load_json_safe` |
| reviewer_agent.py | `_load_ci_data`/`_load_report`/`_load_architecture` | 204-230 | `common/io/loaders.py:load_text_safe` |
| fix/strategy.py | `FixPosition`/`FixInstruction`/`FixResult` | models 全部 | `common/fix/models.py`（已合理，直接移） |
| fix/strategy.py | `FixExecutor.execute`/`execute_batch` | 120-164 | `common/fix/executor.py` |
| reviewer_agent.py | `_build_issue_signature` | 917-928 | `common/review/signature.py:build_issue_signature` |
| reviewer_agent.py | `_print_issues_detail` | 966-996 | `common/review/printer.py:print_issues_by_severity` |
| reviewer_agent.py | `_extract_section_by_lines`/`_check_section_empty` | 998-1026 | `common/markdown/extractor.py` |

---

### Tier 2：参数化即通用（约 600 行，需少量重构）

#### 2.1 双向验证框架（reviewer_agent.py:638-759）

**当前**：`_bidirectional_validate` 硬编码 workflow/job/trigger 三类实体

**提炼后**：
```python
# common/review/validator.py

@dataclass
class EntityCategory:
    name: str                          # 实体类别名（如 "workflow"、"item"）
    ground_truth: Set[str]             # 真实数据集合
    claimed: Set[str]                  # 报告声称的集合
    anchor_builder: Callable           # 构建 issue anchor 的函数
    severity: str = "major"            # 默认严重性

class BidirectionalValidator:
    def validate(self, categories: List[EntityCategory]) -> List[Issue]:
        """正向（遗漏）+ 反向（虚构）双向验证"""
        issues = []
        for cat in categories:
            # 遗漏检查
            for item in cat.ground_truth - cat.claimed:
                issues.append(Issue(type=f"{cat.name}_missing", ...))
            # 虚构检查
            for item in cat.claimed - cat.ground_truth:
                issues.append(Issue(type=f"{cat.name}_fake", ...))
        return issues
```

**CICD 侧**：注册 workflow/job/trigger 三个 EntityCategory
**AI 侧**：注册 item/domain 两个 EntityCategory

---

#### 2.2 Policy 决策树（reviewer_agent.py:800-879）

**当前**：`_classify_and_process` 硬编码 30% 遗漏阈值和 CICD 问题类型

**提炼后**：
```python
# common/review/policy.py

@dataclass
class PolicyThresholds:
    omission_ratio_for_retry: float = 0.3   # 遗漏比例超过此值触发 retry
    max_fix_attempts: int = 2               # fix 最大尝试次数

class ReviewPolicy:
    def decide(
        self,
        metrics: ReviewMetrics,
        issue_groups: Dict[str, List[Issue]],
        retry_state: RetryState,
        thresholds: PolicyThresholds,
    ) -> Literal["pass", "fix", "retry"]:
        """
        决策逻辑（与业务无关）：
        1. 结构问题 → retry
        2. 遗漏比例 > 阈值 → retry
        3. 有幻觉问题 → fix
        4. 否则 → pass
        """
```

**CICD 侧**：传入 `PolicyThresholds(omission_ratio_for_retry=0.3)`
**AI 侧**：传入 `PolicyThresholds(omission_ratio_for_retry=0.2)`（可以不同）

---

#### 2.3 Markdown 渲染器（reporter_agent.py:2345-2488）

**当前**：`_md_to_html` 内嵌 CICD 业务残留（ARCHITECTURE_JSON 注释清理、检查清单删除）

**提炼后**：
```python
# common/markdown/renderer.py

class MarkdownRenderer:
    def __init__(
        self,
        preprocessors: List[Callable[[str], str]] = None,
        postprocessors: List[Callable[[str], str]] = None,
    ):
        self.preprocessors = preprocessors or []
        self.postprocessors = postprocessors or []

    def render(self, md: str) -> str:
        """Markdown 子集转 HTML（表格/代码块/列表/标题/加粗/斜体/HR）"""
        for pre in self.preprocessors:
            md = pre(md)
        html = self._core_render(md)
        for post in self.postprocessors:
            html = post(html)
        return html

    def _core_render(self, md: str) -> str:
        # 现有 _md_to_html 主体逻辑（去掉 CICD 业务残留）
        ...
```

**CICD 侧**：
```python
renderer = MarkdownRenderer(
    preprocessors=[
        lambda md: re.sub(r'<!-- ARCHITECTURE_JSON.*?-->', '', md, flags=re.DOTALL),
        lambda md: md.replace('**检查清单**', ''),
    ]
)
```

**AI 侧**：`renderer = MarkdownRenderer()`（无需预处理）

---

#### 2.4 HTML 页面骨架（reporter_agent.py:489-639）

**当前**：`_generate_html` 骨架与 CICD 内容混在一起

**提炼后**：
```python
# common/html/builder.py

class HtmlPageBuilder:
    def __init__(self, title: str, project_name: str):
        self.title = title
        self.project_name = project_name
        self._sections = []
        self._nav_items = []
        self._extra_css = ""
        self._extra_js = ""

    def with_nav(self, nav_items: List[Dict]) -> "HtmlPageBuilder":
        self._nav_items = nav_items
        return self

    def with_css(self, css: str) -> "HtmlPageBuilder":
        self._extra_css = css
        return self

    def with_js(self, js: str) -> "HtmlPageBuilder":
        self._extra_js = js
        return self

    def add_section(self, html: str) -> "HtmlPageBuilder":
        self._sections.append(html)
        return self

    def build(self) -> str:
        """生成完整 HTML 页面"""
        ...
```

---

#### 2.5 章节提取（reporter_agent.py:197-263 + reviewer_agent.py:471-513）

**提炼后**：
```python
# common/markdown/extractor.py

def extract_section_by_title(
    content: str,
    title_pattern: str,
    fence_aware: bool = True,
    max_length: int = None,
) -> str:
    """按标题正则提取 Markdown 章节内容"""
    ...
```

---

### Tier 3：HTML/CSS/JS 资产（约 1,100 行）

#### 3.1 通用 CSS（reporter_agent.py:644-1262，约 700 行可提炼）

可提炼部分（与 CICD 无关）：
- `:root` CSS 变量（颜色、字体、间距）
- 布局（flex/grid）
- 表格样式
- 代码块（highlight.js 集成）
- 搜索面板
- 面包屑
- 返回顶部按钮
- 响应式断点

**不提炼**（CICD 专用）：
- `.workflow-card`
- `.stage-section`
- `.arch-*`（架构图相关）

#### 3.2 通用 JS（reporter_agent.py:1327-1862，约 480 行可提炼）

可提炼部分：
- 搜索功能（按 title/desc/content 三字段匹配 + 高亮 + debounce）
- 折叠/展开
- 面包屑导航
- 返回顶部
- SVG 缩放/拖拽/全屏/PNG 导出/popover（完全通用）

**不提炼**（CICD 专用）：
- `architectureData`/`workflowDetails`/`workflowJobs` 数据结构相关逻辑

---

### Tier 4：暂缓提炼（等第二个使用方出现再抽象）

- **`MultiFileSync`**（fix/strategy.py:167-336）：CICD 耦合太深，AI 分析的"多文件同步"语义不同
- **`_extract_jobs_with_llm`**（reviewer_agent.py:544-602）：Prompt 完全 CICD 化，复用收益低
- **`validate_*` 系列**（reviewer_agent.py:1028-1380）：需先确认是否为死代码（grep 调用方）

---

## 二、提炼后的模块结构

```
src/evaluator/common/
├── io/
│   ├── loaders.py            # load_json_safe, load_text_safe
│   └── browser.py            # open_in_browser
├── markdown/
│   ├── extractor.py          # extract_section_by_title, extract_section_by_lines, check_section_empty
│   ├── renderer.py           # MarkdownRenderer（含 preprocessors/postprocessors 钩子）
│   └── anchor.py             # to_anchor
├── html/
│   ├── escape.py             # escape_html
│   ├── builder.py            # HtmlPageBuilder
│   ├── components.py         # collapsible_list, search_panel_html, breadcrumb_html
│   └── assets/
│       ├── default.css       # 通用主题（剥离 .workflow-card/.stage-section/.arch-*）
│       └── interactive.js    # 搜索/折叠/面包屑/返回顶部/SVG 交互
├── review/
│   ├── validator.py          # BidirectionalValidator + EntityCategory
│   ├── policy.py             # ReviewPolicy（pass/fix/retry 决策树 + PolicyThresholds）
│   ├── metrics.py            # compute_review_metrics
│   ├── signature.py          # build_issue_signature
│   └── printer.py            # print_issues_by_severity
└── fix/
    ├── models.py             # FixPosition/FixInstruction/FixResult（已合理）
    ├── executor.py           # FixExecutor（已通用）
    └── resolver.py           # AnchorResolver（注册表式，业务方自行注册）
```

---

## 三、收益估算

| 维度 | 数据 |
|------|------|
| 总可提炼行数 | ~1,610 行 |
| AI ReviewerAgent 复用后节省 | 60-70% 代码 |
| AI ReporterAgent 复用后节省 | 70-80% 代码 |
| AI FixAgent 复用后节省 | 40-50% 代码 |

---

## 四、风险评估

| 风险 | 等级 | 缓解措施 |
|------|------|---------|
| `_md_to_html` 中的 CICD 业务残留（ARCHITECTURE_JSON 注释清理） | 中 | 抽出 preprocessors 钩子，CICD 业务方在自己的 Renderer 子类里注入 |
| CSS 中 `.workflow-card`/`.stage-section`/`.arch-*` 与现有 HTML 强耦合 | 中 | 公共 CSS 只保留通用部分，业务样式留在业务侧拼接 |
| `_extract_section_by_title` 在 reporter 和 reviewer 行为细节不同 | 中 | 统一为 fence-aware 版本，加 `fence_aware=True/False` 开关 |
| Policy 决策的阈值（30% 遗漏）跨业务不一定通用 | 低 | 提炼为 `PolicyThresholds` dataclass，构造时传入 |
| `BidirectionalValidator` 抽成基类后 issue 字段格式可能漂移 | 中 | 用 dataclass 强约束 issue schema，保留 `extra: Dict` 字段 |
| `MultiFileSync` 强行抽象会过度设计 | 高 | 暂不动，等第二个使用方出现再做接口抽象 |

---

## 五、推荐落地节奏

1. **第一波**（低风险高收益）：搬走 Tier 1 全部函数，约 350 行，纯重命名 + 移文件，无逻辑改动
2. **第二波**：提炼 `MarkdownRenderer` + `extract_section_by_title` + `HtmlPageBuilder`，配合单元测试覆盖现有 reporter 输出
3. **第三波**：抽 `BidirectionalValidator` / `ReviewPolicy`，先在 reviewer 内部用，验证可用后再供 AI 分析复用
4. **第四波（按需）**：`FixCoordinator` 注册式改造、CSS/JS 资产外置
5. **暂缓**：`MultiFileSync` 抽象、`_extract_jobs_with_llm` 通用化

---

## 六、前置条件

实施前需要确认：
- [ ] `validate_*` 系列（reviewer_agent.py:1028-1380）是否为死代码（grep 调用方）
- [ ] 现有 reporter 的单元测试覆盖率（提炼前需要有足够的测试保护）
- [ ] AI 分析功能已完成并稳定运行（确保提炼后的接口设计不会因 AI 分析需求变化而反复修改）
