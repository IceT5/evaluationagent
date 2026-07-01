"""L4 黑盒门（最小版）：聚焦 #2 tiktoken + #3 429 处理的端到端验证。

完整图全量黑盒（SKILL.md 的 cassette replay）需为图中每个 agent 录制精确的
LLM 响应序列，留作后续范式实测候选；本测试验证 #2/#3 改动在 client/agent 层
端到端生效，并建立 sample_project fixture（tests/fixtures/sample_project/）
作为后续完整 L4 的基础。
"""
import httpx
import openai
import pytest
from unittest.mock import MagicMock

from evaluator.llm.client import (
    LLMClient,
    LLMRetryableError,
    LLMFatalError,
    classify_llm_error,
)
from evaluator.utils.prompt_utils import count_tokens, split_items_by_tokens


def _openai_err(status: int, **headers) -> openai.APIStatusError:
    """构造一个 openai.APIStatusError 子类实例（带 response/headers）。"""
    req = httpx.Request("POST", "https://api.test/x")
    resp = httpx.Response(status, headers=headers, request=req)
    cls = {
        429: openai.RateLimitError,
        400: openai.BadRequestError,
        401: openai.AuthenticationError,
        403: openai.PermissionDeniedError,
        503: openai.InternalServerError,
    }[status]
    return cls("err", response=resp, body=None)


@pytest.fixture
def llm_client():
    """LLMClient（dummy 凭据，不连真 API）+ mock 掉底层 ChatOpenAI.invoke。"""
    client = LLMClient(
        provider="test",
        model="test-model",
        api_key="test-key",
        base_url="http://test",
    )
    client._client = MagicMock()
    return client


# ===== #3: 429 / 限流处理 =====


class TestClassifyLLMError:
    def test_429_reads_retry_after(self):
        e = classify_llm_error(_openai_err(429, **{"retry-after": "7"}))
        assert isinstance(e, LLMRetryableError)
        assert e.is_rate_limit and e.status_code == 429 and e.retry_after == 7.0

    def test_5xx_retryable(self):
        assert isinstance(classify_llm_error(_openai_err(503)), LLMRetryableError)

    def test_timeout_retryable(self):
        e = classify_llm_error(
            openai.APITimeoutError(request=httpx.Request("POST", "https://x"))
        )
        assert isinstance(e, LLMRetryableError)

    def test_4xx_fatal(self):
        for s in (400, 401, 403):
            assert isinstance(classify_llm_error(_openai_err(s)), LLMFatalError)

    def test_non_openai_returns_none(self):
        assert classify_llm_error(ValueError("not openai")) is None


class TestClientErrorTranslation:
    """#3 核心：client.py 把底层 openai 异常转成结构化错误，agent 层据此退避。"""

    def test_chat_translates_429(self, llm_client):
        llm_client._client.invoke.side_effect = _openai_err(429, **{"retry-after": "3"})
        with pytest.raises(LLMRetryableError) as ei:
            llm_client.chat("hi")
        assert ei.value.is_rate_limit and ei.value.retry_after == 3.0

    def test_chat_translates_400_fatal(self, llm_client):
        llm_client._client.invoke.side_effect = _openai_err(400)
        with pytest.raises(LLMFatalError):
            llm_client.chat("hi")

    def test_chat_success_passthrough(self, llm_client):
        """回归：正常路径不受异常分类改动影响。"""
        mock_resp = MagicMock()
        mock_resp.content = "ok"
        llm_client._client.invoke.return_value = mock_resp
        assert llm_client.chat("hi") == "ok"


# ===== #2: tiktoken 精确计数 =====


class TestCountTokens:
    def test_empty(self):
        assert count_tokens("") == 0

    def test_chinese_not_underestimated(self):
        """中文 chars//4 严重低估（实测约低估 58%）；tiktoken 应显著更大。"""
        zh = "你好世界，这是一个中文测试内容。" * 20
        assert count_tokens(zh) > len(zh) // 4 * 2

    def test_fallback_when_tiktoken_unavailable(self):
        """tiktoken 不可用时降级 len//4（离线/受限环境）。"""
        import evaluator.utils.prompt_utils as pu

        orig = pu._tiktoken_encoding
        pu._tiktoken_encoding = False
        try:
            assert pu.count_tokens("hello world") == len("hello world") // 4
        finally:
            pu._tiktoken_encoding = orig

    def test_split_uses_token_budget(self):
        """#2: split_items_by_tokens 配 count_tokens，budget 单位为 token。"""
        item = "你好世界" * 50
        item_tokens = count_tokens(item)
        items = [item] * 10
        # budget 略小于单 item token → 每个 item 独立成批（split 不截断单 item）
        batches = split_items_by_tokens(
            items, count_tokens, budget=item_tokens - 1, fixed_overhead=0
        )
        assert len(batches) == 10


def test_ai_batch_budget_is_tokens():
    """#2: ai_prompt_generator 去掉 *4，BATCH_TOKEN_BUDGET 单位为 token。"""
    from evaluator.skills.ai_analyzer.ai_prompt_generator import BATCH_TOKEN_BUDGET

    assert BATCH_TOKEN_BUDGET == 108_000
