"""LangSmith trace 体积控制：_apply_default_hide_io 单测。

背景：大体量项目 trace body 过大 → 上传写超时 → SDK buffer 堆积 →
zstd 压缩 OOM 进程崩溃。修复让全局 cached client 默认 hide_inputs/outputs。
"""

import pytest

from evaluator.llm.tracing import _apply_default_hide_io


HIDE_KEYS = ("LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS")


@pytest.fixture
def clean_hide_env(monkeypatch):
    """清掉 hide 相关环境变量 + langsmith get_env_var 的 lru_cache，回到默认态。"""
    for key in HIDE_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("EVAL_TRACE_DEBUG", raising=False)
    # 清 lru_cache，避免测试间 / 与进程内其他查询的缓存泄漏
    try:
        from langsmith.utils import get_env_var

        get_env_var.cache_clear()
    except Exception:
        pass
    return monkeypatch


class TestApplyDefaultHideIO:
    def test_default_sets_hide(self, clean_hide_env):
        """默认（无 EVAL_TRACE_DEBUG、无显式 hide）：执行后 hide == 'true'。"""
        _apply_default_hide_io()
        import os

        assert os.getenv("LANGSMITH_HIDE_INPUTS") == "true"
        assert os.getenv("LANGSMITH_HIDE_OUTPUTS") == "true"

    def test_trace_debug_skips(self, clean_hide_env):
        """EVAL_TRACE_DEBUG=true：不设 hide（保留既有默认）。"""
        clean_hide_env.setenv("EVAL_TRACE_DEBUG", "true")
        _apply_default_hide_io()
        import os

        assert os.getenv("LANGSMITH_HIDE_INPUTS") is None
        assert os.getenv("LANGSMITH_HIDE_OUTPUTS") is None

    def test_respects_explicit_user_value(self, clean_hide_env):
        """用户已显式设 LANGSMITH_HIDE_INPUTS=false：不被覆盖。"""
        clean_hide_env.setenv("LANGSMITH_HIDE_INPUTS", "false")
        _apply_default_hide_io()
        import os

        assert os.getenv("LANGSMITH_HIDE_INPUTS") == "false"
        # 未显式设的 OUTPUTS 仍被默认设为 true
        assert os.getenv("LANGSMITH_HIDE_OUTPUTS") == "true"

    def test_idempotent(self, clean_hide_env):
        """幂等：重复调用不改变已设值。"""
        _apply_default_hide_io()
        import os

        assert os.getenv("LANGSMITH_HIDE_INPUTS") == "true"
        # 再次调用不应报错，值保持不变
        _apply_default_hide_io()
        _apply_default_hide_io()
        assert os.getenv("LANGSMITH_HIDE_INPUTS") == "true"
        assert os.getenv("LANGSMITH_HIDE_OUTPUTS") == "true"

    def test_cache_clear_after_prior_query(self, clean_hide_env):
        """加固边界：即使 HIDE_INPUTS 在设值前被 get_env_var 查询过（缓存 None），
        _apply_default_hide_io 内部的 cache_clear 仍能让后续查询读到 true。"""
        try:
            from langsmith.utils import get_env_var
        except ImportError:
            pytest.skip("langsmith 不可用")
        import os

        # 设值前先查询，污染缓存（模拟"早期 env 查询"）
        assert get_env_var("HIDE_INPUTS") is None
        assert get_env_var.cache_info().currsize >= 1
        # 调用修复（内部应 cache_clear）
        _apply_default_hide_io()
        assert os.getenv("LANGSMITH_HIDE_INPUTS") == "true"
        # 关键：缓存已清，重新查询拿到新值而非陈旧的 None
        assert get_env_var("HIDE_INPUTS") == "true"
