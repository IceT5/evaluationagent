"""LangSmith 追踪配置"""

import os
from typing import Optional

LANGSMITH_AVAILABLE = False
try:
    from langsmith import Client, traceable

    LANGSMITH_AVAILABLE = True
except ImportError:
    traceable = None


def _apply_default_hide_io():
    """默认隐藏 run inputs/outputs 以控制 trace 体积（大体量项目 OOM 防护）。

    - 默认：设 LANGSMITH_HIDE_INPUTS/HIDE_OUTPUTS=true，trace 不含 run io
      （根因：大体量项目 + 大 tool 返回值序列化进 run io → 单批 trace body
      达 2.6MB → 上传写超时 → SDK 后台 buffer 堆积 → zstd 压缩 OOM 进程崩溃）
    - EVAL_TRACE_DEBUG=true：不设（保留 io 供调试），与 base_agent 的
      EVAL_TRACE_DEBUG（控制 metadata 详细度）统一为"详细 trace 总开关"
    - 用户已在环境显式设过：尊重，不覆盖

    生效条件（关键）：LangChain 全局 tracer 用的是
    langchain_core.tracers.langchain.get_client() → langsmith 的全局 cached client，
    其 hide 默认值在构造时经 langsmith.utils.get_env_var('HIDE_INPUTS/OUTPUTS') 读取。
    该 get_env_var 带 @lru_cache——若在设 env 之前已被查询（缓存为 None），
    后设的环境变量会静默失效。故本函数设值后主动 cache_clear()，使生效条件
    不依赖"tracing.py 必须最先被 import"，消除未来新增早期 env 查询
    （如 conftest / env printer）静默破坏 OOM 防护的风险。
    """
    if os.getenv("EVAL_TRACE_DEBUG", "").lower() == "true":
        return
    for key in ("LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS"):
        if not os.getenv(key):
            os.environ[key] = "true"
    # langsmith get_env_var 带 @lru_cache：设值后清缓存，避免"先查后设"导致静默失效
    try:
        from langsmith.utils import get_env_var

        get_env_var.cache_clear()
    except Exception:
        pass


_apply_default_hide_io()  # 模块 import 时执行


class TracingConfig:
    """LangSmith 追踪配置"""

    def __init__(
        self,
        api_key: Optional[str] = None,
        project: str = "eval-agent",
        tracing_enabled: bool = False,
    ):
        self.api_key = api_key or os.getenv("LANGSMITH_API_KEY")
        self.project = project or os.getenv("LANGSMITH_PROJECT", "eval-agent")
        self.tracing_enabled = (
            tracing_enabled or os.getenv("LANGCHAIN_TRACING_V2", "").lower() == "true"
        )
        self._client = None

        if self.tracing_enabled and self.api_key:
            self._setup()

    def _setup(self):
        """设置追踪"""
        if not LANGSMITH_AVAILABLE:
            return

        # 显式写入 os.environ，确保 langsmith SDK 内部所有路径都能读取
        # 同时设置 LANGSMITH_* 和 LANGCHAIN_* 两套变量名（SDK 优先读 LANGSMITH_*）
        if self.api_key:
            os.environ["LANGSMITH_API_KEY"] = self.api_key
            os.environ["LANGCHAIN_API_KEY"] = self.api_key
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGCHAIN_TRACING_V2"] = "true"
        if self.project:
            os.environ["LANGSMITH_PROJECT"] = self.project
            os.environ["LANGCHAIN_PROJECT"] = self.project

        try:
            self._client = Client(api_key=self.api_key)
        except Exception:
            pass

    @property
    def client(self):
        """获取 LangSmith 客户端"""
        return self._client

    def is_enabled(self) -> bool:
        """检查是否启用"""
        return self.tracing_enabled and self.api_key and LANGSMITH_AVAILABLE

    def get_trace_url(self, run_id: str) -> str:
        """获取追踪 URL"""
        return f"https://smith.langchain.com/o/default/projects/p/{self.project}/r/{run_id}"

    def get_project_url(self) -> str:
        """获取项目 URL"""
        return f"https://smith.langchain.com/o/default/projects/p/{self.project}"


# 全局配置实例
_tracing_config: Optional[TracingConfig] = None


def setup_tracing(
    api_key: Optional[str] = None,
    project: str = "eval-agent",
) -> TracingConfig:
    """配置 LangSmith 追踪

    Args:
        api_key: LangSmith API Key
        project: 项目名称

    Returns:
        TracingConfig 实例
    """
    global _tracing_config
    _tracing_config = TracingConfig(
        api_key=api_key,
        project=project,
        tracing_enabled=True,
    )
    return _tracing_config


def get_tracing_config() -> TracingConfig:
    """获取全局追踪配置"""
    global _tracing_config
    if _tracing_config is None:
        _tracing_config = TracingConfig()
    return _tracing_config


def is_tracing_enabled() -> bool:
    """检查是否启用追踪"""
    return get_tracing_config().is_enabled()


def get_trace_url(run_id: str) -> str:
    """获取追踪 URL"""
    return get_tracing_config().get_trace_url(run_id)


def get_project_url() -> str:
    """获取项目 URL"""
    return get_tracing_config().get_project_url()


def traceable_agent(name: str):
    """Agent 追踪装饰器

    用法:
        @traceable_agent("CICDAgent")
        def run(self, state):
            ...
    """
    if not LANGSMITH_AVAILABLE or not traceable:

        def decorator(func):
            return func

        return decorator

    return traceable(
        name=name,
        run_type="chain",
        tags=["agent"],
    )


def traceable_tool(name: str):
    """工具追踪装饰器

    用法:
        @traceable_tool("extract_ci_data")
        def extract_ci_data(project_path: str):
            ...
    """
    if not LANGSMITH_AVAILABLE or not traceable:

        def decorator(func):
            return func

        return decorator

    return traceable(
        name=name,
        run_type="tool",
        tags=["tool"],
    )


def traceable_llm(name: str):
    """LLM 调用追踪装饰器

    用法:
        @traceable_llm("generate_analysis")
        def generate_analysis(prompt: str):
            ...
    """
    if not LANGSMITH_AVAILABLE or not traceable:

        def decorator(func):
            return func

        return decorator

    return traceable(
        name=name,
        run_type="llm",
        tags=["llm"],
    )


def auto_setup():
    """自动从环境变量设置追踪"""
    if os.getenv("LANGCHAIN_TRACING_V2", "").lower() == "true":
        setup_tracing()
