#!/usr/bin/env python3
"""测试混合模式（静态 Prompt + Tool Use）"""
import json
from pathlib import Path

# 测试配置
TEST_PROJECT = "data/projects/TensorRT-LLM/latest"
CI_DATA_PATH = f"{TEST_PROJECT}/ci_data.json"

def test_hybrid_mode():
    """测试混合模式"""
    print("=" * 80)
    print("测试混合模式（静态 Prompt + Tool Use）")
    print("=" * 80)

    # 1. 加载 CI 数据
    print("\n[1] 加载 CI 数据...")
    with open(CI_DATA_PATH, 'r', encoding='utf-8') as f:
        ci_data = json.load(f)

    workflow_count = len(ci_data.get("workflows", {}))
    script_count = len(ci_data.get("scripts", []))
    print(f"    - Workflows: {workflow_count}")
    print(f"    - Scripts: {script_count}")

    # 2. 测试工具集
    print("\n[2] 测试工具集...")
    from evaluator.skills.ci_analyzer.cicd_tools import CICDToolkit

    toolkit = CICDToolkit(ci_data)  # 使用 ci_data 内 repo_path 作为默认基准
    tools = toolkit.get_tools()
    print(f"    - 工具数量: {len(tools)}")
    for tool in tools:
        print(f"      * {tool.name}: {tool.description}")

    # 3. 测试单个工具
    print("\n[3] 测试 list_workflows 工具...")
    list_workflows_tool = tools[0]
    workflow_names = list_workflows_tool._run()
    print(f"    - 返回 {len(workflow_names)} 个 workflow")
    print(f"    - 前 5 个: {workflow_names[:5]}")

    # 4. 测试 get_workflow_detail 工具
    print("\n[4] 测试 get_workflow_detail 工具...")
    if workflow_names:
        get_detail_tool = tools[1]
        detail = get_detail_tool._run(workflow_names[0], detail_level="summary")
        print(f"    - Workflow: {detail.get('name')}")
        print(f"    - Jobs: {detail.get('job_count')}")
        print(f"    - Triggers: {detail.get('triggers')}")

    # 5. 测试 get_call_graph 工具
    print("\n[5] 测试 get_call_graph 工具...")
    get_call_graph_tool = next(t for t in tools if t.name == "get_call_graph")
    call_graph = get_call_graph_tool._run()
    print(f"    - Workflow calls: {len(call_graph.get('workflow_calls', {}))}")
    print(f"    - Job dependencies: {len(call_graph.get('job_dependencies', {}))}")

    # 5.1 测试 read_script_raw 工具（新增）
    print("\n[5.1] 测试 read_script_raw 工具...")
    read_script_raw_tool = next(t for t in tools if t.name == "read_script_raw")
    scripts = ci_data.get("scripts", [])
    if scripts:
        sample_script_path = scripts[0].get("path")
        raw_result = read_script_raw_tool._run(sample_script_path)
        if "error" in raw_result:
            print(f"    - read_script_raw 警告: {raw_result['error']}")
        else:
            print(f"    - 读取脚本: {raw_result.get('path')} ({raw_result.get('size')} 字符)")
    else:
        print("    - 无脚本可测")

    # 5.2 测试 list_ci_configs/get_ci_config_detail（新增）
    print("\n[5.2] 测试 CI 配置工具...")
    list_ci_configs_tool = next(t for t in tools if t.name == "list_ci_configs")
    get_ci_config_detail_tool = next(t for t in tools if t.name == "get_ci_config_detail")
    ci_configs = list_ci_configs_tool._run()
    print(f"    - 外部 CI 配置数量: {len(ci_configs)}")
    if ci_configs:
        sample_cfg = ci_configs[0]
        cfg_detail = get_ci_config_detail_tool._run(sample_cfg["path"], "summary")
        print(f"    - 示例配置: {cfg_detail.get('system')} / {cfg_detail.get('path')}")

    # 5.3 测试 get_script_call_chain（新增）
    print("\n[5.3] 测试脚本调用链工具...")
    get_script_call_chain_tool = next(t for t in tools if t.name == "get_script_call_chain")
    if scripts:
        entry = scripts[0].get("name") or scripts[0].get("path")
        chain = get_script_call_chain_tool._run(entry=entry, max_depth=2)
        print(f"    - 调用链入口: {chain.get('resolved_entry')}")
        print(f"    - 边数量: {len(chain.get('edges', []))}, 路径数量: {len(chain.get('paths', []))}")

    # 6. 测试配置
    print("\n[6] 测试配置...")
    from evaluator.config import config
    print(f"    - batch_tool_use_enabled: {config.batch_tool_use_enabled}")
    print(f"    - batch_tool_use_max_iterations: {config.batch_tool_use_max_iterations}")
    print(f"    - batch_tool_use_timeout: {config.batch_tool_use_timeout}")

    # 7. 测试 LLMClient.chat_with_tools_limited
    print("\n[7] 测试 LLMClient.chat_with_tools_limited...")
    try:
        from evaluator.llm import get_default_client
        llm = get_default_client()

        # 创建一个简单的测试 prompt
        test_prompt = f"""
请分析以下 CI/CD 项目：
- Workflow 数量: {workflow_count}
- Script 数量: {script_count}

请使用 list_workflows 工具列出所有 workflow，然后选择前 3 个 workflow 使用 get_workflow_detail 工具获取详情。

最后，总结这些 workflow 的主要特点。
"""

        print(f"    - 测试 prompt: {test_prompt[:100]}...")
        print(f"    - 工具数量: {len(tools)}")

        response, tool_call_history = llm.chat_with_tools_limited(
            initial_prompt=test_prompt,
            tools=tools,
            max_iterations=5,
            timeout=60,
        )

        print(f"    - 响应长度: {len(response)} 字符")
        print(f"    - 工具调用次数: {len(tool_call_history)}")
        for i, call in enumerate(tool_call_history, 1):
            print(f"      {i}. {call['tool']}({list(call['args'].keys())})")

        print(f"\n    - 响应摘要:")
        print(f"      {response[:200]}...")

    except ValueError as e:
        print(f"    - 跳过 LLM 测试（需要配置 DEFAULT_MODEL）: {e}")
    except Exception as e:
        print(f"    - 错误: {e}")

    print("\n" + "=" * 80)
    print("测试完成！")
    print("=" * 80)


if __name__ == "__main__":
    test_hybrid_mode()
