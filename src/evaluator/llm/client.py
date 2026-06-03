"""LLM 客户端 - Agent 的核心组件"""
import os
import time
import logging
from typing import Optional, List, Dict, Any, Tuple
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage
from langchain_core.callbacks import BaseCallbackHandler
import httpx

from evaluator.llm.tracing import traceable_llm

logger = logging.getLogger(__name__)


class LLMCallbackHandler(BaseCallbackHandler):
    """LLM 调用回调处理器 - 用于可观测性"""
    
    def __init__(self, agent_name: str = "LLMClient"):
        self.agent_name = agent_name
        self._start_time: Optional[float] = None
        self._token_count: int = 0
    
    def on_llm_start(self, serialized: Dict, prompts: List[str], **kwargs):
        self._start_time = time.time()
        logger.debug(f"[{self.agent_name}] LLM 开始调用")
    
    def on_llm_end(self, response, **kwargs):
        duration = time.time() - self._start_time if self._start_time else 0
        try:
            token_usage = response.response_metadata.get("token_usage", {})
            prompt_tokens = token_usage.get("prompt_tokens", 0)
            completion_tokens = token_usage.get("completion_tokens", 0)
            total_tokens = token_usage.get("total_tokens", 0)
            logger.debug(f"[{self.agent_name}] LLM 调用完成: {duration:.2f}s, tokens: {total_tokens}")
        except Exception:
            logger.debug(f"[{self.agent_name}] LLM 调用完成: {duration:.2f}s")
    
    def on_llm_error(self, error: BaseException, **kwargs):
        logger.error(f"[{self.agent_name}] LLM 调用错误: {error}")


class LLMClient:
    """
    LLM 调用客户端
    
    作为 Agent 的核心组件，提供 LLM 调用能力。
    支持 OpenAI API 及兼容的 API（如 Azure OpenAI, 本地模型等）
    """
    
    def __init__(
        self,
        provider: str,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ):
        # 如果没有指定模型，从环境变量读取
        if model is None:
            model = os.getenv("DEFAULT_MODEL")
            if not model:
                raise ValueError("必须设置 DEFAULT_MODEL 环境变量或传入 model 参数")
        """
        初始化 LLM 客户端
        
        Args:
            provider: LLM 提供商 (openai, azure, etc.)
            model: 模型名称
            api_key: API Key（不传则从环境变量读取）
            base_url: API 基础 URL（用于自定义端点）
            temperature: 温度参数
            max_tokens: 最大输出 token 数（None 表示不限制，由模型决定）
        """
        self.provider = provider
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        
        # 从环境变量获取配置
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.base_url = base_url or os.getenv("OPENAI_BASE_URL")
        
        if not self.api_key:
            raise ValueError(
                "API Key 未设置。请设置 OPENAI_API_KEY 环境变量，或在初始化时传入 api_key 参数。"
            )
        
        # 创建 LangChain ChatOpenAI 实例
        self._callback_handler = LLMCallbackHandler(self.__class__.__name__)

        try:
            from evaluator.config import config
            has_config = True
        except ImportError:
            has_config = False

        request_timeout = config.llm_request_timeout if has_config else 300
        default_max_tokens = config.llm_max_tokens if has_config else 131072
        ssl_verify = config.llm_ssl_verify if has_config else True
        user_agent = (
            config.llm_user_agent
            if has_config
            else "opencode/1.3.13 ai-sdk/provider-utils/4.0.21 runtime/bun/1.3.11"
        )

        # 创建可取消的 HTTP 客户端
        self._httpx_client = httpx.Client(
            timeout=httpx.Timeout(request_timeout),
            verify=ssl_verify
        )

        client_kwargs = {
            "model": model,
            "api_key": self.api_key,
            "base_url": self.base_url,
            "temperature": temperature,
            "request_timeout": request_timeout,
            "callbacks": [self._callback_handler],
            "http_client": self._httpx_client,
            "default_headers": {"User-Agent": user_agent},
        }
        client_kwargs["max_tokens"] = max_tokens if max_tokens is not None else default_max_tokens

        self._client = ChatOpenAI(**client_kwargs)

        # 注册中断回调
        self._register_interrupt_callback()
    
    def _register_interrupt_callback(self):
        """注册中断回调，用于关闭 HTTP 连接"""
        try:
            from evaluator.core.interrupt import interrupt_controller, InterruptException
            self._InterruptException = InterruptException
            interrupt_controller.register_callback(self._cancel)
        except ImportError:
            self._InterruptException = Exception
    
    def _cancel(self):
        """中断回调：关闭 HTTP 连接"""
        try:
            self._httpx_client.close()
        except Exception:
            pass
    
    def _should_retry(self, error: Exception) -> bool:
        """判断是否应该重试（429 限流、超时、网络错误）"""
        error_str = str(error).lower()
        retry_keywords = ["429", "rate limit", "too many requests", "timeout", "connection", "network"]
        return any(keyword in error_str for keyword in retry_keywords)

    @traceable_llm("chat")
    def chat(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
    ) -> str:
        """
        发送 prompt 并获取响应

        Args:
            prompt: 用户输入
            system_prompt: 系统提示（可选）

        Returns:
            LLM 的响应文本
        """
        messages = []

        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))

        messages.append(HumanMessage(content=prompt))

        max_retries = 3
        for attempt in range(max_retries + 1):
            try:
                response = self._client.invoke(messages)
                content = response.content
                if isinstance(content, str):
                    return content
                elif isinstance(content, list):
                    return "".join(
                        item.get("text", "") if isinstance(item, dict)
                        else (item.text if hasattr(item, 'text') else str(item))
                        for item in content
                    )
                return str(content)
            except (httpx.StreamClosed, httpx.CloseError, httpx.ProtocolError):
                raise self._InterruptException("LLM 请求已取消")
            except self._InterruptException:
                raise
            except Exception as e:
                # Check if we should retry
                if attempt < max_retries and self._should_retry(e):
                    wait_time = 2 ** attempt  # Exponential backoff: 1s, 2s, 4s
                    logger.warning(f"[{self.__class__.__name__}] LLM 调用失败，{wait_time}s 后重试 (attempt {attempt + 1}/{max_retries}): {e}")
                    time.sleep(wait_time)
                    continue
                raise RuntimeError(f"LLM 调用失败: {e}")
    
    def chat_with_file(
        self,
        prompt_file: str,
        system_prompt: Optional[str] = None,
    ) -> str:
        """
        从文件读取 prompt 并获取响应
        
        Args:
            prompt_file: prompt 文件路径
            system_prompt: 系统提示（可选）
        
        Returns:
            LLM 的响应文本
        """
        with open(prompt_file, "r", encoding="utf-8") as f:
            prompt = f.read()
        
        return self.chat(prompt, system_prompt)
    
    def chat_with_context(
        self,
        prompt: str,
        context: dict,
        system_prompt: Optional[str] = None,
    ) -> str:
        """
        带 context 的对话
        
        Args:
            prompt: 用户输入
            context: 上下文信息（会被格式化到 prompt 中）
            system_prompt: 系统提示
        
        Returns:
            LLM 的响应文本
        """
        # 将 context 格式化到 prompt
        context_str = "\n".join(f"- {k}: {v}" for k, v in context.items())
        full_prompt = f"上下文信息:\n{context_str}\n\n{prompt}"
        
        return self.chat(full_prompt, system_prompt)
    
    @traceable_llm("chat_multi_round")
    def chat_multi_round(
        self,
        rounds: List[str],
        system_prompt: Optional[str] = None,
        timeout: int = 300,
    ) -> Tuple[List[str], List[str]]:
        """
        多轮对话
        
        Args:
            rounds: 每轮的 user message 列表
            system_prompt: 系统提示（可选）
            timeout: 单轮超时时间（秒）
        
        Returns:
            Tuple[List[str], List[str]]: (每轮的响应列表, 每轮的耗时列表)
        
        Raises:
            RuntimeError: 对话失败
        """
        messages = []
        
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        
        responses = []
        durations = []
        
        for i, user_message in enumerate(rounds):
            messages.append(HumanMessage(content=user_message))
            
            try:
                start_time = time.time()
                response = self._invoke_with_timeout(messages, timeout)
                duration = time.time() - start_time
                
                content = response.content
                if isinstance(content, str):
                    response_text = content
                elif isinstance(content, list):
                    response_text = "".join(
                        item.get("text", "") if isinstance(item, dict)
                        else (item.text if hasattr(item, 'text') else str(item))
                        for item in content
                    )
                else:
                    response_text = str(content)
                
                messages.append(AIMessage(content=response_text))
                responses.append(response_text)
                durations.append(f"{duration:.1f}s")
                
            except self._InterruptException:
                raise
            except (httpx.StreamClosed, httpx.CloseError, httpx.ProtocolError):
                raise self._InterruptException("LLM 请求已取消")
            except Exception as e:
                raise RuntimeError(f"多轮对话第 {i+1}/{len(rounds)} 轮失败: {e}")
        
        return responses, durations

    def chat_with_tools_limited(
        self,
        initial_prompt: str,
        tools: List,
        system_prompt: Optional[str] = None,
        max_iterations: int = 15,
        timeout: int = 300,
    ) -> Tuple[str, List[Dict]]:
        """
        限制迭代次数的 Tool Use Agent Loop

        Args:
            initial_prompt: 初始任务描述
            tools: LangChain BaseTool 列表
            system_prompt: 系统提示（可选）
            max_iterations: 最大迭代次数（默认 15）
            timeout: 单次调用超时时间（秒，默认 5 分钟）

        Returns:
            Tuple[str, List[Dict]]: (最终响应文本, tool_call_history)
        """
        messages = []
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        messages.append(HumanMessage(content=initial_prompt))

        # 绑定工具
        client_with_tools = self._client.bind_tools(tools)
        tool_map = {t.name: t for t in tools}
        tool_call_history = []

        for iteration in range(max_iterations):
            try:
                # 检查中断
                try:
                    from evaluator.core.interrupt import interrupt_controller
                    if interrupt_controller and interrupt_controller.is_interrupted():
                        raise self._InterruptException("用户中断")
                except ImportError:
                    pass

                # 调用 LLM
                response = self._invoke_with_timeout_tools(client_with_tools, messages, timeout)

                # 处理响应内容
                response_content = response.content
                if response_content is None:
                    response_content = ""
                elif isinstance(response_content, list):
                    response_content = "".join(
                        item.get("text", "") if isinstance(item, dict)
                        else (item.text if hasattr(item, 'text') else str(item))
                        for item in response_content
                    )

                # 构建 AIMessage
                safe_response = AIMessage(content=response_content)
                if response.tool_calls:
                    safe_response.tool_calls = response.tool_calls
                messages.append(safe_response)

                # 如果没有工具调用，说明任务完成
                if not response.tool_calls:
                    return response_content, tool_call_history

                # 执行工具调用
                for tool_call in response.tool_calls:
                    tool_name = tool_call["name"]
                    tool_args = tool_call.get("args", {})

                    if tool_name not in tool_map:
                        result = f"错误：工具 '{tool_name}' 不存在"
                    else:
                        try:
                            tool = tool_map[tool_name]
                            result = tool.invoke(tool_args)
                            if isinstance(result, dict):
                                import json
                                result = json.dumps(result, ensure_ascii=False, indent=2)
                            elif not isinstance(result, str):
                                result = str(result)
                        except Exception as e:
                            result = f"工具调用失败: {e}"

                    # 记录工具调用
                    tool_call_history.append({
                        "tool": tool_name,
                        "args": tool_args,
                        "result": result,
                        "result_size": len(result),
                    })

                    # 打印工具调用日志
                    args_preview = ", ".join(
                        f"{k}={str(v)[:40]!r}" if len(str(v)) > 40 else f"{k}={v!r}"
                        for k, v in list(tool_args.items())[:3]
                    )
                    print(f"    [Tool] {tool_name}({args_preview}) → {len(result)} chars")

                    # 添加工具结果到消息历史
                    from langchain_core.messages import ToolMessage
                    messages.append(ToolMessage(
                        content=result,
                        tool_call_id=tool_call.get("id", ""),
                    ))

            except self._InterruptException:
                raise
            except (httpx.StreamClosed, httpx.CloseError, httpx.ProtocolError):
                raise self._InterruptException("LLM 请求已取消")
            except Exception as e:
                raise RuntimeError(f"Tool Use 第 {iteration+1}/{max_iterations} 次迭代失败: {e}")

        # 达到最大迭代次数，返回最后一次响应
        final_response = messages[-1].content if messages else ""
        return final_response, tool_call_history

    def _invoke_with_timeout_tools(
        self,
        client_with_tools,
        messages: List,
        timeout: int = 300,
    ) -> Any:
        """
        带超时的 Tool Use LLM 调用

        Args:
            client_with_tools: 绑定了工具的 LLM 客户端
            messages: 消息列表
            timeout: 超时时间（秒）

        Returns:
            LLM 响应
        """
        import threading
        import contextvars

        result = {"response": None, "error": None}
        ctx = contextvars.copy_context()

        def invoke():
            try:
                result["response"] = client_with_tools.invoke(messages)
            except Exception as e:
                result["error"] = e

        thread = threading.Thread(target=ctx.run, args=(invoke,))
        thread.daemon = True
        thread.start()
        thread.join(timeout=timeout)

        if thread.is_alive():
            raise TimeoutError(f"LLM 调用超时 ({timeout}s)")

        if result["error"]:
            raise RuntimeError(f"LLM 调用失败: {result['error']}")

        if result["response"] is None:
            raise RuntimeError("LLM 调用未返回结果")

        return result["response"]

    def _invoke_with_timeout(
        self,
        messages: List,
        timeout: int = 300,
    ) -> Any:
        """
        带超时的 LLM 调用
        
        Args:
            messages: 消息列表
            timeout: 超时时间（秒）
        
        Returns:
            LLM 响应
        
        Raises:
            TimeoutError: 调用超时
            RuntimeError: 调用失败
        """
        import threading
        import contextvars
        
        result = {"response": None, "error": None}
        ctx = contextvars.copy_context()
        
        def invoke():
            try:
                result["response"] = self._client.invoke(messages)
            except Exception as e:
                result["error"] = e
        
        thread = threading.Thread(target=ctx.run, args=(invoke,))
        thread.daemon = True
        thread.start()
        thread.join(timeout=timeout)
        
        if thread.is_alive():
            raise TimeoutError(f"LLM 调用超时 ({timeout}s)")
        
        if result["error"]:
            raise RuntimeError(f"LLM 调用失败: {result['error']}")
        
        if result["response"] is None:
            raise RuntimeError("LLM 调用未返回结果")
        
        return result["response"]


# 默认客户端实例（延迟初始化）
_default_client: Optional[LLMClient] = None


def get_default_client() -> LLMClient:
    """获取默认的 LLM 客户端实例"""
    global _default_client

    if _default_client is None:
        model = os.getenv("DEFAULT_MODEL")
        if not model:
            raise ValueError("必须设置 DEFAULT_MODEL 环境变量")
        provider = os.getenv("LLM_PROVIDER")
        if not provider:
            raise ValueError("必须设置 LLM_PROVIDER 环境变量")
        _default_client = LLMClient(provider=provider, model=model)

    return _default_client


def create_client(
    model: Optional[str] = None,
    **kwargs,
) -> LLMClient:
    """
    创建 LLM 客户端的便捷函数

    Args:
        model: 模型名称（None 则从环境变量读取）
        **kwargs: 其他参数传递给 LLMClient

    Returns:
        LLMClient 实例
    """
    if model is None:
        model = os.getenv("DEFAULT_MODEL")
        if not model:
            raise ValueError("必须设置 DEFAULT_MODEL 环境变量或传入 model 参数")
    if "provider" not in kwargs:
        provider = os.getenv("LLM_PROVIDER")
        if not provider:
            raise ValueError("必须设置 LLM_PROVIDER 环境变量或传入 provider 参数")
        kwargs["provider"] = provider
    return LLMClient(model=model, **kwargs)