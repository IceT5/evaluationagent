"""共享 prompt 工具函数

提供 token 估算、通用分批、Markdown 转 HTML 等能力，
供 CICD 和 AI 分析子图共用。
"""

import re
from typing import Any, Callable, Dict, List, Optional


def estimate_token_size(text: str) -> int:
    """估算文本的 token 数（简单策略：字符数 / 4）

    Args:
        text: 输入文本

    Returns:
        估算的 token 数
    """
    if not text:
        return 0
    return len(text) // 4


# tiktoken encoding 单例：None=未尝试，encoding 对象=可用，False=不可用
_tiktoken_encoding = None


def _get_tiktoken_encoding():
    """获取 tiktoken cl100k_base encoding（单例缓存）。不可用返回 None。

    tiktoken 首次 get_encoding 可能联网下载 BPE 文件，离线/受限环境会失败，
    失败后标记 False 避免重复尝试。
    """
    global _tiktoken_encoding
    if _tiktoken_encoding is False:
        return None
    if _tiktoken_encoding is not None:
        return _tiktoken_encoding
    try:
        import tiktoken

        _tiktoken_encoding = tiktoken.get_encoding("cl100k_base")
        return _tiktoken_encoding
    except Exception:
        _tiktoken_encoding = False
        return None


def count_tokens(text: str) -> int:
    """精确计数文本 token（tiktoken cl100k_base）。

    比 chars//4 准确得多（实测：中文 chars//4 低估约 58%、YAML 低估 25%、英文高估 82%）。
    tiktoken 不可用（离线/受限环境）或编码失败时降级为 len//4。
    """
    if not text:
        return 0
    enc = _get_tiktoken_encoding()
    if enc is None:
        return len(text) // 4
    try:
        return len(enc.encode(text))
    except Exception:
        return len(text) // 4


def split_items_by_tokens(
    items: List[Any],
    get_size_fn: Callable[[Any], int],
    budget: int,
    fixed_overhead: int = 0,
    max_items: Optional[int] = None,
) -> List[List[Any]]:
    """通用分批：按 token 预算将 items 分成多批

    镜像 CICD 的 _split_workflows_by_tokens，抽象为通用接口。

    原则：单个 item 不截断，超预算时单独成批。

    Args:
        items: 待分批的 item 列表
        get_size_fn: 计算单个 item 大小的函数
        budget: 单批次 token 预算（字节）
        fixed_overhead: 每批次的固定开销（如 global_context + 模板）
        max_items: 单批次最大 item 数量（防止 size 估算不准导致超时）

    Returns:
        分批后的 item 列表
    """
    if not items:
        return []

    batches: List[List[Any]] = []
    current_batch: List[Any] = []
    current_size = fixed_overhead

    for item in items:
        item_size = get_size_fn(item)

        size_exceeded = current_size + item_size > budget
        count_exceeded = max_items is not None and len(current_batch) >= max_items
        if (size_exceeded or count_exceeded) and current_batch:
            batches.append(current_batch)
            current_batch = []
            current_size = fixed_overhead

        current_batch.append(item)
        current_size += item_size

    if current_batch:
        batches.append(current_batch)

    return batches


def markdown_to_html(content: str) -> str:
    """将 Markdown 转换为 HTML（轻量版，不依赖第三方库）

    支持：标题(h2-h4)、粗体、斜体、行内代码、代码块、
          有序/无序列表、表格、水平线、段落分隔。

    Args:
        content: Markdown 文本

    Returns:
        HTML 字符串
    """
    if not content:
        return ""

    html = content

    # 保护代码块
    code_blocks: List[tuple] = []

    def _replace_code(match: re.Match) -> str:
        lang = match.group(1) or "plaintext"
        code = _escape_html(match.group(2))
        idx = len(code_blocks)
        code_blocks.append((lang, code))
        return f"__CODE_BLOCK_{idx}__"

    html = re.sub(r"```([^\n`]*)?\n(.*?)```", _replace_code, html, flags=re.DOTALL)
    html = re.sub(r"`([^`]+)`", lambda m: f"<code>{_escape_html(m.group(1))}</code>", html)

    # 表格
    lines = html.split("\n")
    result_lines: List[str] = []
    in_table = False
    for line in lines:
        if line.startswith("|") and "|" in line[1:]:
            if not in_table:
                result_lines.append("<table>")
                in_table = True
            if re.match(r"^\|[\s\-:|]+\|$", line):
                continue
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if cells:
                cell_tag = "th" if result_lines[-1] == "<table>" else "td"
                row = "<tr>" + "".join(f"<{cell_tag}>{c}</{cell_tag}>" for c in cells) + "</tr>"
                result_lines.append(row)
        else:
            if in_table:
                result_lines.append("</table>")
                in_table = False
            result_lines.append(line)
    if in_table:
        result_lines.append("</table>")
    html = "\n".join(result_lines)

    # 标题
    html = re.sub(r"^####\s+(.+)$", r"<h4>\1</h4>", html, flags=re.MULTILINE)
    html = re.sub(r"^###\s+(.+)$", r"<h3>\1</h3>", html, flags=re.MULTILINE)
    html = re.sub(r"^##\s+(.+)$", r"<h2>\1</h2>", html, flags=re.MULTILINE)

    # 粗体 / 斜体
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    html = re.sub(r"\*(.+?)\*", r"<em>\1</em>", html)

    # 列表
    lines = html.split("\n")
    result: List[str] = []
    list_type: Optional[str] = None
    list_buffer: List[str] = []

    def flush_list() -> None:
        nonlocal list_type, list_buffer, result
        if list_type and list_buffer:
            tag = "<ol>" if list_type == "ol" else "<ul>"
            close_tag = "</ol>" if list_type == "ol" else "</ul>"
            result.append(tag)
            result.extend(list_buffer)
            result.append(close_tag)
            list_buffer = []
            list_type = None

    i = 0
    while i < len(lines):
        line = lines[i]
        if re.match(r"^\s*[-*]\s+", line):
            if list_type != "ul":
                flush_list()
                list_type = "ul"
            list_buffer.append("<li>" + line.lstrip("-* ").strip() + "</li>")
            i += 1
        elif re.match(r"^\s*\d+\.\s+", line):
            if list_type != "ol":
                flush_list()
                list_type = "ol"
            list_buffer.append("<li>" + re.sub(r"^\s*\d+\.\s+", "", line) + "</li>")
            i += 1
        elif re.match(r"^\s*$", line):
            if list_type and list_buffer:
                next_idx = i + 1
                if next_idx < len(lines):
                    next_line = lines[next_idx]
                    if not (re.match(r"^\s*[-*]\s+", next_line) or re.match(r"^\s*\d+\.\s+", next_line)):
                        flush_list()
                        result.append(line)
                else:
                    flush_list()
            else:
                result.append(line)
            i += 1
        else:
            flush_list()
            result.append(line)
            i += 1
    flush_list()

    html = "\n".join(result)

    # 水平线 & 多余空行
    html = re.sub(r"^---$", "<hr>", html, flags=re.MULTILINE)
    html = re.sub(r"\n{3,}", "\n\n", html)

    # 还原代码块
    for idx, (lang, code) in enumerate(code_blocks):
        html = html.replace(f"__CODE_BLOCK_{idx}__", f'<pre><code class="language-{lang}">{code}</code></pre>')
    html = re.sub(r"<pre><code[^>]*>\s*</code></pre>", "", html)

    return html


def _escape_html(text: str) -> str:
    """转义 HTML 特殊字符"""
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
