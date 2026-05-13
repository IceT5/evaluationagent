# 子标题格式修复方案

## 问题分析

### 当前问题
在 workflow 详情卡片中，小标题（目的、触发条件、依赖关系、执行步骤详情等）之间没有间距，内容挤在一起：

```html
<strong>目的</strong>: 使用MegaLinter...
<strong>触发条件</strong>:<br>
<pre>...</pre>
<strong>包含的Job</strong>（共1个）:<br>
<table>...</table>
<strong>依赖关系</strong>: 无
<strong>执行步骤详情</strong>:
<ul>...</ul>
```

渲染效果：
```
目的: 使用MegaLinter...
触发条件:
...
包含的Job（共1个）:
[表格]
依赖关系: 无
执行步骤详情:
...
```

### 期望效果
每个小标题前后都有适当的间距：

```
目的: 使用MegaLinter...

触发条件:
...

包含的Job（共1个）:
[表格]

依赖关系: 无

执行步骤详情:
...
```

## 修改方案

### 方案概述
通过 CSS 为 `.workflow-card-body` 中的 `<strong>` 标签添加上下边距，实现小标题之间的间距。

### 具体修改

**文件：** `src/evaluator/agents/reporter_agent.py`

**位置：** CSS 样式部分（约 1095 行）

**修改内容：**

```css
.workflow-card-body strong {
    display: block;           /* 让小标题独占一行 */
    margin-top: 20px;         /* 小标题前的间距 */
    margin-bottom: 8px;       /* 小标题后的间距 */
    font-weight: 600;
    color: var(--dark);
}

/* 第一个小标题不需要上边距 */
.workflow-card-body > strong:first-child {
    margin-top: 0;
}

/* 紧跟在 h3/h4 后的小标题使用较小的上边距 */
.workflow-card-body h3 + strong,
.workflow-card-body h4 + strong {
    margin-top: 8px;
}
```

### 关键点说明

1. **`display: block`**
   - 让 `<strong>` 标签独占一行
   - 这样 `<strong>目的</strong>:` 会作为一个整体独占一行
   - 冒号和后面的内容会在下一行

2. **`margin-top: 20px`**
   - 在小标题前添加 20px 的间距
   - 让小标题与前面的内容有明显的分隔

3. **`margin-bottom: 8px`**
   - 在小标题后添加 8px 的小间距
   - 让小标题与后面的内容有适当的距离

4. **特殊处理**
   - 第一个小标题（`:first-child`）不添加上边距
   - 紧跟在标题后的小标题（`h3 + strong`）使用较小的上边距（8px）

### 注意事项

⚠️ **重要：** 这个方案会让 `<strong>目的</strong>:` 独占一行，冒号后的内容会在下一行。

如果用户希望 `目的: 内容` 在同一行，则需要调整 HTML 结构，而不是仅通过 CSS。

## 验证方法

1. 修改 CSS 后重新生成 HTML 报告
2. 在浏览器中打开报告
3. 检查 workflow 详情卡片中的小标题间距
4. 确认每个小标题前后都有适当的空白

## Demo 文件

已生成 demo 文件：`F:/code/evaluationagent/subtitle_format_demo.html`

请在浏览器中打开查看对比效果。
