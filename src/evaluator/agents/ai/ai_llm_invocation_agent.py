"""AI LLM 调用 Agent - 执行 3 轮 main + batch 并发分析

核心 Agent，负责：
1. 3 轮 main rounds（概览 + 域划分 + JSON 域结构）- 连续多轮对话
2. Batch 并发分析 - 支持 Tool Use
3. 提取 ai_domain_mapping_data（JSON 域结构）
"""
import json
import re
import time
from typing import Any, Dict, List, Optional

from evaluator.agents.base_agent import BaseAgent, AgentMeta
from evaluator.utils.concurrency import parallel_execute
from evaluator.llm.client import (
    LLMRetryableError,
    LLMFatalError,
    get_max_retries,
    get_retry_base_delay,
)

try:
    from evaluator.core.interrupt import interrupt_controller, InterruptException
    HAS_INTERRUPT = True
except ImportError:
    HAS_INTERRUPT = False

    class _DummyInterrupt:
        def check(self):
            pass
    interrupt_controller = _DummyInterrupt()


def _get_tool_use_timeout() -> int:
    """获取 Tool Use 单次调用超时（对齐 CICD 读取 config.batch_tool_use_timeout）"""
    try:
        from evaluator.config import config
        return config.batch_tool_use_timeout if config else 300
    except ImportError:
        return 300


class SimpleToolUseMonitor:
    """Tool Use 监控器：配额限制 + 重复检测"""

    def __init__(self, total_items: int, max_per_item: int = 20):
        self.max_per_item = max_per_item
        self.max_total = total_items * 15
        self.item_call_count: Dict[str, int] = {}
        self.total_calls = 0
        self.call_history: List[Dict] = []

    def check_before_call(self, item_name: str, tool_name: str, args: Dict) -> tuple:
        count = self.item_call_count.get(item_name, 0)
        if count >= self.max_per_item:
            return False, f"{item_name} 已达配额上限 ({self.max_per_item} 次)", None
        if self.total_calls >= self.max_total:
            return False, f"整个 batch 已达配额上限 ({self.max_total} 次)", None
        sig = (item_name, tool_name, json.dumps(args, sort_keys=True))
        for h in self.call_history:
            if h["signature"] == sig:
                return False, "重复查询", h.get("result")
        return True, "", None

    def record_call(self, item_name: str, tool_name: str, args: Dict, result: Any):
        self.item_call_count[item_name] = self.item_call_count.get(item_name, 0) + 1
        self.total_calls += 1
        self.call_history.append({
            "item": item_name,
            "tool": tool_name,
            "args": args,
            "signature": (item_name, tool_name, json.dumps(args, sort_keys=True)),
            "result": result,
        })

    def get_stats(self) -> Dict:
        return {
            "total_calls": self.total_calls,
            "items_analyzed": len(self.item_call_count),
            "avg_calls_per_item": sum(self.item_call_count.values()) / len(self.item_call_count) if self.item_call_count else 0,
        }



class AILLMInvocationAgent(BaseAgent):
    """AI LLM 调用 Agent

    职责：执行 3 轮 main rounds + batch 并发分析
    输入：ai_main_rounds, ai_batch_inputs, llm
    输出：ai_llm_responses, ai_rounds_data, ai_batch_outputs_data, ai_domain_mapping_data
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AILLMInvocationAgent",
            description="执行 AI 分析的 LLM 调用（多轮 + batch + tool use）",
            category="analysis",
            inputs=["ai_main_rounds", "ai_batch_inputs"],
            outputs=["ai_llm_responses", "ai_domain_mapping_data"],
            dependencies=["AIAnalysisPlanningAgent"],
        )

    def __init__(self, llm: Optional[Any] = None):
        super().__init__()
        self.llm = llm
        self._tool_cache: Dict[str, Any] = {}

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        strategy = state.get("ai_strategy", "skip")
        if strategy == "skip":
            return {**state, "ai_llm_responses": []}

        llm = self.llm
        if not llm:
            return {
                **state,
                "errors": state.get("errors", []) + ["AIInvoke: LLM 客户端未初始化"],
            }

        # Clear tool cache on first attempt
        if state.get("ai_retry_count", 0) == 0:
            self._tool_cache = {}

        retry_hint = state.get("ai_retry_hint")
        quota_per_item = state.get("ai_tool_quota_per_item", 20)

        # Step 1: Execute 3 main rounds (continuous conversation)
        main_rounds = state.get("ai_main_rounds", [])
        system_prompt = state.get("ai_main_system_prompt", "")
        rounds_data = self._execute_main_rounds(llm, main_rounds, system_prompt, retry_hint)

        # Extract domain_mapping_data from Round 2
        domain_mapping_data = self._extract_domain_json(rounds_data)

        # Step 2: Execute batch analysis (parallel)
        batch_inputs = state.get("ai_batch_inputs", [])
        ai_data = state.get("ai_data", {})
        project_path = state.get("project_path", ".")

        # 用 ai_data 里的真实 description 覆盖 LLM 生成的值（避免截断或错误）
        if domain_mapping_data:
            domain_mapping_data = self._fix_domain_mapping_descriptions(domain_mapping_data, ai_data)

        batch_outputs = self._execute_batches(
            llm, batch_inputs, ai_data, project_path,
            quota_per_item, retry_hint,
            system_prompt=system_prompt,
        )

        return {
            **state,
            "ai_llm_responses": rounds_data.get("responses", []) + batch_outputs.get("responses", []),
            "ai_rounds_data": rounds_data,
            "ai_batch_outputs_data": batch_outputs,
            "ai_domain_mapping_data": domain_mapping_data,
        }

    def _execute_main_rounds(
        self, llm: Any, rounds: List[str], system_prompt: str, retry_hint: Optional[Dict]
    ) -> Dict[str, Any]:
        """执行 3 轮 main rounds（连续多轮对话）"""
        conversation = []
        responses = []
        parsed_artifacts = []

        for idx, round_prompt in enumerate(rounds):
            if HAS_INTERRUPT:
                interrupt_controller.check()

            messages = [{"role": "system", "content": system_prompt}]
            # Add conversation history first (correct order)
            for msg in conversation:
                messages.append(msg)

            # Current round prompt last
            if retry_hint and idx == 0:
                hint_text = "\n\n## 上次分析存在以下问题，请特别注意：\n"
                for issue in retry_hint.get("previous_issues", [])[:5]:
                    hint_text += f"- {issue}\n"
                messages.append({"role": "user", "content": round_prompt + hint_text})
            else:
                messages.append({"role": "user", "content": round_prompt})

            try:
                response = self._call_llm(llm, messages)
                conversation.append({"role": "user", "content": round_prompt})
                conversation.append({"role": "assistant", "content": response})

                responses.append({
                    "round_id": f"round_{idx}",
                    "success": True,
                    "response": response,
                    "index": idx,
                })
                parsed_artifacts.append({
                    "round_id": f"round_{idx}",
                    "response": response,
                })

                print(f"  [AIInvoke] Round {idx} 完成 ({len(response)} chars)")
            except Exception as e:
                print(f"  [AIInvoke] Round {idx} 失败: {e}")
                responses.append({
                    "round_id": f"round_{idx}",
                    "success": False,
                    "error": str(e),
                    "index": idx,
                })

        return {
            "rounds": parsed_artifacts,
            "responses": responses,
            "diagnostics": [],
        }

    def _execute_batches(
        self, llm: Any, batch_inputs: List[Dict], ai_data: Dict,
        project_path: str, quota_per_item: int, retry_hint: Optional[Dict],
        system_prompt: str = "",
    ) -> Dict[str, Any]:
        """执行 batch 分析（并发）"""
        if not batch_inputs:
            return {"batches": [], "responses": [], "diagnostics": []}

        def _run_batch(batch_input: Dict) -> Dict:
            return self._run_single_batch_with_retry(
                llm, batch_input, ai_data, project_path, quota_per_item, retry_hint,
                system_prompt=system_prompt,
            )

        # Parallel execution
        tasks = [lambda bi=bi: _run_batch(bi) for bi in batch_inputs]
        results = parallel_execute(tasks, max_concurrent=4)

        all_responses = []
        batches = []
        for i, result in enumerate(results):
            batch_data = {
                "batch_id": f"batch_{i}",
                "batch_index": batch_inputs[i].get("batch_index", i),
                "success": result.get("success", False),
                "response": result.get("response", ""),
                "tool_stats": result.get("tool_stats", {}),
                # 保留 batch↔item 映射，供 AIMerge 精确定位（避免按 ## 标题反推导致同名 spec 互相覆盖）
                "items": batch_inputs[i].get("items", []),
                "is_spec_batch": batch_inputs[i].get("is_spec_batch", False),
            }
            batches.append(batch_data)
            all_responses.append({
                "batch_id": f"batch_{i}",
                "success": result.get("success", False),
                "response": result.get("response", ""),
                "prompt_path": batch_inputs[i].get("prompt", "")[:100],
                "index": i,
            })
            status = "完成" if result.get("success") else "失败"
            print(f"  [AIInvoke] Batch {i+1}/{len(batch_inputs)} {status}")

        # P0: Batch 执行统计
        successful_batches = sum(1 for r in results if r.get("success", False))
        failed_batches = len(results) - successful_batches
        total_tool_calls = sum(r.get("tool_stats", {}).get("total_calls", 0) for r in results)
        batches_with_tools = sum(1 for r in results if r.get("tool_stats", {}).get("total_calls", 0) > 0)

        print(f"  [AIInvoke] Batch 执行完成: {successful_batches}/{len(batch_inputs)} 成功, {failed_batches} 失败")
        if total_tool_calls > 0:
            print(f"  [AIInvoke] Tool Use 统计: {batches_with_tools}/{len(batch_inputs)} 个批次, 共 {total_tool_calls} 次调用")

            # 统计工具调用分布
            tool_breakdown = {}
            for r in results:
                for tool_name, count in r.get("tool_stats", {}).get("tool_breakdown", {}).items():
                    tool_breakdown[tool_name] = tool_breakdown.get(tool_name, 0) + count

            if tool_breakdown:
                breakdown_str = ', '.join(f'{k}:{v}' for k, v in sorted(tool_breakdown.items(), key=lambda x: x[1], reverse=True))
                print(f"  [AIInvoke] 工具调用分布: {breakdown_str}")

        return {
            "batches": batches,
            "responses": all_responses,
            "diagnostics": [],
        }

    def _interruptible_sleep(self, seconds: float):
        """可中断的 sleep"""
        if not HAS_INTERRUPT or not interrupt_controller:
            time.sleep(seconds)
            return

        end_time = time.time() + seconds
        while time.time() < end_time:
            if interrupt_controller.is_interrupted():
                raise InterruptException("用户中断")
            remaining = end_time - time.time()
            time.sleep(min(1.0, remaining))

    def _run_single_batch_with_retry(
        self, llm: Any, batch_input: Dict, ai_data: Dict,
        project_path: str, quota_per_item: int, retry_hint: Optional[Dict],
        system_prompt: str = "",
    ) -> Dict:
        """执行单个 batch（含 Tool Use），带外层重试保护

        与 CICD 的 _two_stage_batch_call_single 保持一致的重试策略
        """
        max_retries = get_max_retries()
        retry_delay_base = get_retry_base_delay()

        for attempt in range(max_retries):
            if HAS_INTERRUPT and interrupt_controller and interrupt_controller.is_interrupted():
                raise InterruptException("用户中断")

            try:
                return self._run_single_batch_core(
                    llm, batch_input, ai_data, project_path,
                    quota_per_item, retry_hint, system_prompt
                )
            except InterruptException:
                raise
            except LLMFatalError:
                raise
            except LLMRetryableError as e:
                if attempt < max_retries - 1:
                    if e.retry_after:
                        delay = min(e.retry_after, 60)
                    else:
                        base = retry_delay_base * (2 ** attempt)
                        delay = min(max(base, 5) if e.is_rate_limit else base, 60)
                    batch_idx = batch_input.get("batch_index", "?")
                    print(f"  [AIInvoke] Batch {batch_idx} {type(e).__name__}({e.status_code})，{delay}s 后重试 {attempt + 2}/{max_retries}...")
                    self._interruptible_sleep(delay)
                else:
                    raise
            except Exception as e:
                if attempt < max_retries - 1:
                    delay = retry_delay_base * (2 ** attempt)
                    batch_idx = batch_input.get("batch_index", "?")
                    print(f"  [AIInvoke] Batch {batch_idx} 失败: {e}，{delay}s 后重试 {attempt + 2}/{max_retries}...")
                    self._interruptible_sleep(delay)
                else:
                    raise

        return {
            "success": False,
            "response": "",
            "error": "max retries exceeded",
            "tool_stats": {"total_calls": 0, "avg_calls_per_item": 0, "tool_breakdown": {}},
        }

    def _run_single_batch_core(
        self, llm: Any, batch_input: Dict, ai_data: Dict,
        project_path: str, quota_per_item: int, retry_hint: Optional[Dict],
        system_prompt: str = "",
    ) -> Dict:
        """执行单个 batch 的核心逻辑（不含重试）"""
        prompt = batch_input.get("prompt", "")
        items_in_batch = batch_input.get("items", [])
        total_items = len(items_in_batch)

        # 打印 batch 开始日志
        item_names = [i.get("name", "?") if isinstance(i, dict) else str(i) for i in items_in_batch]
        preview = ', '.join(item_names[:4])
        if len(item_names) > 4:
            preview += f" ... ({len(item_names)} 个)"
        batch_idx = batch_input.get("batch_index", "?")
        print(f"  [AIInvoke] Batch {batch_idx} 开始: [{preview}]")

        # Add retry hint to prompt
        if retry_hint:
            hint_text = "\n\n## 上次分析存在以下问题，请特别注意：\n"
            for issue in retry_hint.get("previous_issues", [])[:5]:
                hint_text += f"- {issue}\n"
            prompt = prompt + hint_text

        # 创建 AI 工具集
        from evaluator.skills.ai_analyzer.ai_tools import AIToolkit
        toolkit = AIToolkit(ai_data, project_path=project_path)
        tools = toolkit.get_tools()

        # 使用 CICD 验证过的 chat_with_tools_limited 方法
        response, tool_call_history = llm.chat_with_tools_limited(
            initial_prompt=prompt,
            tools=tools,
            system_prompt=system_prompt,
            max_iterations=15,
            timeout=_get_tool_use_timeout(),
        )

        # 统计工具调用
        stats = {
            "total_calls": len(tool_call_history),
            "avg_calls_per_item": len(tool_call_history) / max(len(batch_input.get("items", [])), 1),
            "tool_breakdown": {},
        }
        for call in tool_call_history:
            tool_name = call.get("tool", "unknown")
            stats["tool_breakdown"][tool_name] = stats["tool_breakdown"].get(tool_name, 0) + 1

        print(f"  [AIInvoke] Batch {batch_idx} 完成: {len(tool_call_history)} 次工具调用, 响应 {len(response)} chars")
        return {
            "success": True,
            "response": response,
            "tool_stats": stats,
        }

    def _call_llm(self, llm: Any, messages: List[Dict]) -> str:
        """调用 LLM"""
        if hasattr(llm, "invoke"):
            response = llm.invoke(messages)
            if hasattr(response, "content"):
                return response.content
            return str(response)
        elif hasattr(llm, "chat"):
            # chat 接口：将历史拼接为上下文，确保传入当前轮 prompt
            history_text = ""
            for msg in messages[1:-1]:
                role = msg.get("role", "")
                content = msg.get("content", "")
                if role == "user":
                    history_text += f"[用户]: {content}\n\n"
                elif role == "assistant":
                    history_text += f"[助手]: {content}\n\n"
            last_msg = messages[-1]["content"]
            if history_text:
                last_msg = f"[对话历史]\n{history_text}\n[当前问题]\n{last_msg}"
            system = messages[0]["content"] if messages and messages[0].get("role") == "system" else ""
            return llm.chat(last_msg, system_prompt=system)
        else:
            raise RuntimeError("不支持的 LLM 接口")

    def _extract_domain_json(self, rounds_data: Dict) -> Optional[Dict]:
        """从 Round 2 响应中提取 domain mapping JSON"""
        rounds = rounds_data.get("rounds", [])
        # 优先从 Round 2 提取，fallback 到其他 rounds
        ordered = sorted(rounds, key=lambda r: 0 if r.get("round_id") == "round_2" else 1)
        for round_item in ordered:
            response = round_item.get("response", "")

            # 1. AI_DOMAIN_JSON 标记（首选）
            match = re.search(
                r"<!--\s*AI_DOMAIN_JSON\s*(.*?)\s*AI_DOMAIN_JSON\s*-->",
                response,
                re.DOTALL,
            )
            if match:
                result = self._try_parse_json(match.group(1).strip())
                if result is not None:
                    return result

            # 1b. 标记只有开头没有结尾（LLM 输出被截断）
            open_only = re.search(r"<!--\s*AI_DOMAIN_JSON\s*(.*)", response, re.DOTALL)
            if open_only and not match:
                # 尝试从开头到响应末尾，截断修复
                raw = open_only.group(1)
                result = self._try_parse_json(self._repair_truncated_json(raw))
                if result is not None:
                    print(f"  [AIInvoke] Round 2 JSON 截断修复成功")
                    return result

            # 2. ```json 块
            json_match = re.search(r"```json\s*(.*?)\s*```", response, re.DOTALL)
            if json_match:
                result = self._try_parse_json(json_match.group(1).strip())
                if result is not None:
                    return result

            # 3. 裸 JSON fallback：搜索包含 "domains" 键的 JSON 对象
            bare_match = re.search(r'(\{[^{}]{0,50}"domains"\s*:\s*\[)', response, re.DOTALL)
            if bare_match:
                start = bare_match.start()
                # 尝试从该位置解析完整 JSON（逐步扩展直到合法）
                depth = 0
                for i, ch in enumerate(response[start:], start):
                    if ch == '{':
                        depth += 1
                    elif ch == '}':
                        depth -= 1
                        if depth == 0:
                            result = self._try_parse_json(response[start:i + 1])
                            if result is not None:
                                return result
                            break

        # 提取失败时打印诊断信息
        if ordered:
            preview = ordered[0].get("response", "")[:300].replace("\n", "\\n")
            print(f"  [AIInvoke] ⚠️ Round 2 JSON 提取失败，响应前缀: {preview!r}")
        return None

    @staticmethod
    def _try_parse_json(text: str) -> Optional[Dict]:
        """尝试解析 JSON，失败后尝试修复常见 LLM 输出问题"""
        # 1. 直接解析
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # 2. 修复常见问题后再解析
        repaired = text
        # 移除尾逗号: , ] → ], , } → }
        repaired = re.sub(r',\s*([}\]])', r'\1', repaired)
        # 移除 JSON 中的 // 注释
        repaired = re.sub(r'//[^\n]*', '', repaired)

        try:
            return json.loads(repaired)
        except json.JSONDecodeError:
            pass

        return None

    @staticmethod
    def _repair_truncated_json(text: str) -> str:
        """修复被截断的 JSON：找到最后一个完整值的位置，截断后用括号栈补齐闭合"""
        safe_end = -1
        in_string = False
        escape = False

        for i, ch in enumerate(text):
            if escape:
                escape = False
                continue
            if ch == '\\':
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                if not in_string:
                    # String closed — check if it's a key (followed by ':') or a value
                    rest = text[i + 1:].lstrip()
                    if rest and rest[0] == ':':
                        pass  # This is a key, not a complete value
                    else:
                        safe_end = i + 1  # Complete string value
                continue
            if in_string:
                continue
            if ch in ('}', ']'):
                safe_end = i + 1
            elif ch == ',':
                safe_end = i

        if safe_end <= 0:
            return text

        truncated = text[:safe_end].rstrip()
        truncated = re.sub(r',\s*$', '', truncated)

        # Use bracket stack to determine correct closing order
        bracket_stack = []
        in_string = False
        escape = False
        for ch in truncated:
            if escape:
                escape = False
                continue
            if ch == '\\':
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == '{':
                bracket_stack.append('}')
            elif ch == '[':
                bracket_stack.append(']')
            elif ch in ('}', ']'):
                if bracket_stack and bracket_stack[-1] == ch:
                    bracket_stack.pop()

        close = ''.join(reversed(bracket_stack))
        return truncated + close

    def _fix_domain_mapping_descriptions(self, domain_mapping: Dict, ai_data: Dict) -> Dict:
        """用 ai_data 里的真实 description 覆盖 LLM 生成的值，避免截断或错误"""
        item_desc_map = {
            i["name"]: i.get("description", "")
            for i in ai_data.get("items", [])
        }
        for domain in domain_mapping.get("domains", []):
            for item in domain.get("items", []):
                name = item.get("name", "")
                if name in item_desc_map:
                    item["description"] = item_desc_map[name]
        # Also fix descriptions in ungrouped_phases
        for phase in domain_mapping.get("ungrouped_phases", []):
            for item in phase.get("items", []):
                name = item.get("name", "")
                if name in item_desc_map:
                    item["description"] = item_desc_map[name]

        # Auto-attach cross-platform siblings:
        # If LLM mapped "ad-debug-agent" but not "ad_debug_agent",
        # find the unmapped sibling and add it to the same domain.
        self._attach_cross_platform_siblings(domain_mapping, ai_data)

        return domain_mapping

    def _attach_cross_platform_siblings(self, domain_mapping: Dict, ai_data: Dict) -> None:
        """对 domain_mapping 中未覆盖的 item，查找已映射的同逻辑 item，自动归入同一域"""
        all_items = ai_data.get("items", [])

        # Collect all mapped names
        mapped_names = set()
        for domain in domain_mapping.get("domains", []):
            for item in domain.get("items", []):
                mapped_names.add(item.get("name", ""))
        for phase in domain_mapping.get("ungrouped_phases", []):
            for item in phase.get("items", []):
                mapped_names.add(item.get("name", ""))

        # Find unmapped items
        unmapped = [i for i in all_items if i.get("name", "") not in mapped_names]
        if not unmapped:
            return

        # Build normalized lookup: normalized_name → (mapped_name, domain_index, phase_index)
        # Use a simple normalization: lowercase + remove separators (- _ .)
        def _normalize(name):
            return name.lower().replace("-", "").replace("_", "").replace(".", "")

        # Build lookup from mapped items to their location in domain_mapping
        mapped_norm_to_location = {}
        for di, domain in enumerate(domain_mapping.get("domains", [])):
            for item in domain.get("items", []):
                norm = _normalize(item.get("name", ""))
                if norm:
                    mapped_norm_to_location[norm] = ("domains", di)
        for pi, phase in enumerate(domain_mapping.get("ungrouped_phases", [])):
            for item in phase.get("items", []):
                norm = _normalize(item.get("name", ""))
                if norm:
                    mapped_norm_to_location[norm] = ("ungrouped_phases", pi)

        # For each unmapped item, try to find a mapped sibling
        attached = 0
        for item in unmapped:
            norm = _normalize(item.get("name", ""))
            location = mapped_norm_to_location.get(norm)
            if not location:
                continue

            container_key, idx = location
            if container_key == "domains":
                domain_mapping["domains"][idx].setdefault("items", []).append({
                    "name": item.get("name", ""),
                    "type": item.get("type", ""),
                    "description": item.get("description", ""),
                })
            else:
                domain_mapping["ungrouped_phases"][idx].setdefault("items", []).append({
                    "name": item.get("name", ""),
                    "type": item.get("type", ""),
                    "description": item.get("description", ""),
                })
            attached += 1

        if attached:
            print(f"  [AIInvoke] 跨平台同名补充: {attached} 个 item 自动归入已映射的域")


class AILLMMultiRoundAgent(AILLMInvocationAgent):
    """AI 多轮对话 Agent（只执行 rounds）

    从 AILLMInvocationAgent 拆分出来，专门执行 Round 0/1/2。
    在 check_multi_round 之前运行，避免 rounds 质量问题导致 batch token 浪费。
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AILLMMultiRoundAgent",
            description="执行 AI 多轮对话（rounds only）",
            category="analysis",
            inputs=["ai_strategy", "ai_main_rounds", "ai_main_system_prompt", "ai_data"],
            outputs=["ai_rounds_data", "ai_domain_mapping_data", "ai_llm_responses"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """只执行多轮对话 + domain_mapping 提取"""
        strategy = state.get("ai_strategy", "skip")
        if strategy == "skip":
            return {
                **state,
                "ai_rounds_data": {"responses": [], "round_outputs": []},
                "ai_domain_mapping_data": None,
                "ai_llm_responses": [],
            }

        llm = self.llm
        if not llm:
            return {
                **state,
                "errors": state.get("errors", []) + ["AIInvoke: LLM 客户端未初始化"],
                "ai_rounds_data": {"responses": [], "round_outputs": []},
                "ai_domain_mapping_data": None,
                "ai_llm_responses": [],
            }

        # 选择性重试模式：跳过 rounds，复用已有的 domain_mapping
        retry_result = state.get("ai_retry_result") or {}
        if retry_result.get("retry_mode") == "selective_batch":
            print("  [AIInvoke] 选择性重试模式: 跳过 rounds，复用已有 domain_mapping")
            return {
                **state,
                # 不修改 ai_rounds_data 和 ai_domain_mapping_data，复用已有值
            }

        # Clear tool cache on first attempt
        if state.get("ai_retry_count", 0) == 0:
            self._tool_cache = {}

        retry_hint = state.get("ai_retry_hint")

        # Execute 3 main rounds
        main_rounds = state.get("ai_main_rounds", [])
        system_prompt = state.get("ai_main_system_prompt", "")
        rounds_data = self._execute_main_rounds(llm, main_rounds, system_prompt, retry_hint)

        # Extract domain_mapping_data from Round 2
        domain_mapping_data = self._extract_domain_json(rounds_data)

        # Fix descriptions and attach cross-platform siblings
        ai_data = state.get("ai_data", {})
        if domain_mapping_data:
            domain_mapping_data = self._fix_domain_mapping_descriptions(domain_mapping_data, ai_data)

        return {
            **state,
            "ai_rounds_data": rounds_data,
            "ai_domain_mapping_data": domain_mapping_data,
            "ai_llm_responses": rounds_data.get("responses", []),
        }


class AILLMBatchAgent(AILLMInvocationAgent):
    """AI batch 分析 Agent（只执行 batch）

    从 AILLMInvocationAgent 拆分出来，专门执行 batch 分析。
    在 build_batch_input 之后运行，确保 batch 输入契约已验证。
    """

    @classmethod
    def describe(cls) -> AgentMeta:
        return AgentMeta(
            name="AILLMBatchAgent",
            description="执行 AI batch 分析（batch only）",
            category="analysis",
            inputs=["ai_strategy", "ai_batch_inputs", "ai_data", "ai_main_system_prompt"],
            outputs=["ai_batch_outputs_data", "ai_llm_responses", "ai_item_summary_cards"],
        )

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """只执行 batch 分析"""
        strategy = state.get("ai_strategy", "skip")
        if strategy == "skip":
            return {
                **state,
                "ai_batch_outputs_data": {"responses": [], "batch_results": []},
                "ai_item_summary_cards": [],
            }

        llm = self.llm
        if not llm:
            return {
                **state,
                "errors": state.get("errors", []) + ["AIInvoke: LLM 客户端未初始化"],
                "ai_batch_outputs_data": {"responses": [], "batch_results": []},
                "ai_item_summary_cards": [],
            }

        retry_hint = state.get("ai_retry_hint")
        quota_per_item = state.get("ai_tool_quota_per_item", 20)
        system_prompt = state.get("ai_main_system_prompt", "")

        # Execute batch
        batch_inputs = state.get("ai_batch_inputs", [])
        ai_data = state.get("ai_data", {})
        project_path = state.get("project_path", ".")

        # 选择性重试模式：只重新执行缺失的 items
        retry_result = state.get("ai_retry_result") or {}
        if retry_result.get("retry_mode") == "selective_batch":
            missing_items = state.get("ai_missing_items", [])
            if missing_items:
                print(f"  [AIInvoke] 选择性重试模式: 只重新执行 {len(missing_items)} 个缺失 items")
                # 从 batch_inputs 中过滤出只包含缺失 items 的 batches
                filtered_batch_inputs = []
                for bi in batch_inputs:
                    items_in_batch = bi.get("items", [])
                    # 检查这个 batch 是否包含缺失的 item
                    has_missing = any(
                        (i.get("name") if isinstance(i, dict) else str(i)) in missing_items
                        for i in items_in_batch
                    )
                    if has_missing:
                        filtered_batch_inputs.append(bi)

                if filtered_batch_inputs:
                    batch_inputs = filtered_batch_inputs
                    print(f"  [AIInvoke] 过滤后 batch 数量: {len(filtered_batch_inputs)}")
                else:
                    print("  [AIInvoke] 警告: 没有找到包含缺失 items 的 batch")

        batch_outputs = self._execute_batches(
            llm, batch_inputs, ai_data, project_path,
            quota_per_item, retry_hint,
            system_prompt=system_prompt,
        )

        # Extract summary cards from batch outputs
        item_summary_cards = []
        for batch_result in batch_outputs.get("batch_results", []):
            cards = batch_result.get("summary_cards", [])
            if cards:
                item_summary_cards.extend(cards)

        # Combine with existing round responses
        existing_responses = state.get("ai_llm_responses", [])
        all_responses = existing_responses + batch_outputs.get("responses", [])

        # 选择性重试模式：合并新的 cards 到已有的 cards
        existing_cards = state.get("ai_item_summary_cards", [])
        if retry_result.get("retry_mode") == "selective_batch" and existing_cards:
            # 移除已有的缺失 items 的 cards，然后合并新的
            existing_card_names = {c.get("name") for c in existing_cards}
            new_card_names = {c.get("name") for c in item_summary_cards}
            # 保留已有的非缺失 items 的 cards
            merged_cards = [c for c in existing_cards if c.get("name") not in new_card_names]
            merged_cards.extend(item_summary_cards)
            item_summary_cards = merged_cards
            print(f"  [AIInvoke] 合并后 summary cards 数量: {len(merged_cards)}")

        return {
            **state,
            "ai_batch_outputs_data": batch_outputs,
            "ai_llm_responses": all_responses,
            "ai_item_summary_cards": item_summary_cards,
        }
