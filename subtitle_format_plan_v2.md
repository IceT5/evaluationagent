# 子标题格式修复方案 v2

## 问题分析

### 当前问题
小标题之间没有间距，内容挤在一起：
```
目的: 使用MegaLinter...
触发条件:
...
依赖关系: 无
执行步骤详情:
...
```

### 期望效果
小标题之间有间距，但**小标题和冒号必须在同一行**：
```
目的: 使用MegaLinter...

触发条件:
...

依赖关系: 无

执行步骤详情:
...
```

## 修改方案

### 核心思路
- **不能使用** `display: block`，因为会让 `<strong>` 独占一行，导致冒号被挤到下一行
- **使用** `::before` 伪元素添加一个 `display: block` 的空内容，实现换行效果
- 这样 `<strong>目的</strong>:` 会保持在同一行，但前面会有间距

### 具体修改

**文件：** `src/evaluator/agents/reporter_agent.py`

**位置：** CSS 样式部分（约 1095 行）

**修改内容：**

```css
.workflow-card-body strong {
    font-weight: 600;
    color: var(--dark);
}

/* 使用 ::before 伪元素在小标题前添加间距 */
.workflow-card-body strong::before {
    content: "";
    display: block;
    height: 20px;        /* 间距高度，可调整 */
}

/* 第一个小标题不需要间距 */
.workflow-card-body > strong:first-child::before {
    display: none;
}

/* 紧跟在 h3/h4 后的小标题使用较小的间距 */
.workflow-card-body h3 + strong::before,
.workflow-card-body h4 + strong::before {
    height: 8px;
}
```

### 工作原理

1. **`<strong>` 保持 `inline`**
   - 不设置 `display: block`
   - 这样 `<strong>目的</strong>: 内容` 会在同一行

2. **`::before` 伪元素**
   - 添加一个空的伪元素（`content: ""`）
   - 设置 `display: block` 让伪元素独占一行
   - 设置 `height: 20px` 创建间距

3. **效果**
   ```
   [伪元素占据 20px 高度]
   目的: 使用MegaLinter...
   ```

4. **特殊处理**
   - 第一个小标题的伪元素设置 `display: none`，不显示
   - 紧跟在标题后的小标题使用较小的间距（8px）

### 渲染效果示意

**HTML 结构：**
```html
<strong>目的</strong>: 使用MegaLinter...
<strong>触发条件</strong>:<br>
<pre>...</pre>
<strong>依赖关系</strong>: 无
```

**渲染效果：**
```
目的: 使用MegaLinter...
[20px 间距]
触发条件:
...
[20px 间距]
依赖关系: 无
```

## 验证方法

1. 修改 CSS 后重新生成 HTML 报告
2. 在浏览器中打开报告
3. 检查：
   - ✅ 小标题和冒号在同一行
   - ✅ 小标题之间有适当的间距
   - ✅ 第一个小标题前没有多余间距

## Demo 文件

已生成新的 demo 文件：`F:/code/evaluationagent/subtitle_format_demo_v2.html`

请在浏览器中打开查看效果，确认是否符合预期。

## 可调整参数

- **间距高度：** `height: 20px` 可以调整为其他值（如 16px、24px）
- **第一个小标题后的间距：** 可以通过 `h3 + strong::before` 调整
