"""cli/app.py _handle_compare 展示层单测。

覆盖 spec docs/specs/compare-cli-fixes.md §5 cli 展示层部分：
- --type ai 不崩（结构维度 score=None 正确 N/A）
- --type both 终端含 AI 评分维度/结构健康度/配置差异/新增移除 Items/AI 建议（归一化渲染）
- --type cicd 输出零回归（CICD 维度得分表，:.0f 保留）
- 省略 --type 默认 both，不报错，有默认提示
"""

from evaluator.cli.app import CommandHandler


def _make_handler():
    out = []
    cli = CommandHandler(output_func=out.append)
    return cli, out


class TestCompareRender:
    def test_compare_ai_mode_no_crash(self):
        """--type ai：结构维度 score=None 不崩（None 防护）。"""
        cli, out = _make_handler()
        final_state = {
            "errors": [],
            "comparison_result": {
                "analysis_type": "ai",
                "dimensions": [
                    {
                        "name": "架构设计",
                        "score_a": 8.0,
                        "score_b": 7.0,
                        "winner": "A",
                        "metrics": [],
                    },
                    {
                        "name": "结构健康度",
                        "score_a": None,
                        "score_b": None,
                        "winner": "N/A",
                        "metrics": [
                            {
                                "name": "Skill 复用度",
                                "value_a": 50.0,
                                "value_b": None,
                                "unit": "%",
                                "winner": "A",
                            },
                        ],
                    },
                ],
                "summary": "",
                "added_items": [],
                "removed_items": [],
                "changed_items": [],
                "recommendations": [],
                "semantic_diff": "",
            },
            "comparison_dir": None,
        }
        cli._invoke_graph = lambda state: final_state
        args = {
            "project_a": "pA",
            "project_b": "pB",
            "version_a": None,
            "version_b": None,
            "analysis_type": "ai",
            "dimensions": None,
        }
        # 不抛异常即通过
        cli._handle_compare(args)
        text = "\n".join(out)
        assert "AI 评分维度" in text
        assert "结构健康度" in text
        # value_b None → N/A，不崩
        assert "N/A" in text

    def test_compare_both_shows_ai_dims(self):
        """--type both：终端含 AI 评分维度/结构健康度/配置差异/新增移除 Items/AI 建议。"""
        cli, out = _make_handler()
        final_state = {
            "errors": [],
            "comparison_result": {
                "analysis_type": "both",
                # CICD 顶层
                "dimensions": [
                    {
                        "name": "复杂度",
                        "score_a": 80.0,
                        "score_b": 60.0,
                        "winner": "A",
                        "metrics": [],
                    },
                ],
                "summary": "cicd summary",
                "recommendations": ["cicd rec"],
                "semantic_diff": "",
                # AI 归一化前的 ai_diff（键名前缀不一致）
                "ai_diff": {
                    "added_items": ["new_skill"],
                    "removed_items": ["old_skill"],
                    "changed_items": [{"name": "s1", "changes": [{"field": "type"}]}],
                    "added_domains": [],
                    "removed_domains": [],
                    "ai_dimensions": [
                        {
                            "name": "架构设计",
                            "score_a": 9.0,
                            "score_b": 6.0,
                            "winner": "A",
                            "metrics": [],
                        },
                        {
                            "name": "结构健康度",
                            "score_a": None,
                            "score_b": None,
                            "winner": "N/A",
                            "metrics": [
                                {
                                    "name": "Skill 复用度",
                                    "value_a": 60.0,
                                    "value_b": 40.0,
                                    "unit": "%",
                                    "winner": "A",
                                },
                            ],
                        },
                    ],
                    "ai_summary": "ai summary",
                    "ai_recommendations": ["ai rec"],
                    "ai_semantic_diff": "",
                },
            },
            "comparison_dir": None,
        }
        cli._invoke_graph = lambda state: final_state
        args = {
            "project_a": "pA",
            "project_b": "pB",
            "version_a": None,
            "version_b": None,
            "analysis_type": "both",
            "dimensions": None,
        }
        cli._handle_compare(args)
        text = "\n".join(out)
        # CICD 段
        assert "CICD 维度得分" in text
        # AI 段（从 ai_diff 归一化渲染）
        assert "AI 评分维度" in text
        assert "结构健康度" in text
        assert "新增 Items" in text
        assert "new_skill" in text
        assert "移除 Items" in text
        assert "old_skill" in text
        assert "配置差异" in text
        assert "AI 改进建议" in text

    def test_compare_cicd_unchanged(self):
        """--type cicd 输出与改前一致（CICD 维度得分表，:.0f 保留，零回归）。"""
        cli, out = _make_handler()
        final_state = {
            "errors": [],
            "comparison_result": {
                # cicd 模式：无 analysis_type 键（视为 cicd），顶层是 CICD 字段
                "dimensions": [
                    {
                        "name": "复杂度",
                        "score_a": 80.0,
                        "score_b": 60.0,
                        "winner": "A",
                        "metrics": [],
                    },
                ],
                "summary": "s",
                "recommendations": ["r"],
                "semantic_diff": "diff",
            },
            "comparison_dir": None,
        }
        cli._invoke_graph = lambda state: final_state
        args = {
            "project_a": "pA",
            "project_b": "pB",
            "version_a": None,
            "version_b": None,
            "analysis_type": "cicd",
            "dimensions": None,
        }
        cli._handle_compare(args)
        text = "\n".join(out)
        # CICD 渲染：:.0f 整数
        assert "CICD 维度得分" in text
        assert "pA=80" in text and "pB=60" in text
        # 不应出现 AI 段
        assert "AI 评分维度" not in text

    def test_compare_default_type_both(self):
        """省略 --type → analysis_type 默认 both，不报错，有默认提示。"""
        cli, out = _make_handler()
        final_state = {
            "errors": [],
            "comparison_result": {
                "analysis_type": "both",
                "dimensions": [],
                "summary": "",
                "recommendations": [],
                "semantic_diff": "",
                "ai_diff": {
                    "added_items": [],
                    "removed_items": [],
                    "changed_items": [],
                    "added_domains": [],
                    "removed_domains": [],
                    "ai_dimensions": [],
                    "ai_summary": "",
                    "ai_recommendations": [],
                    "ai_semantic_diff": "",
                },
            },
            "comparison_dir": None,
        }
        cli._invoke_graph = lambda state: final_state
        args = {
            "project_a": "pA",
            "project_b": "pB",
            "version_a": None,
            "version_b": None,
            "analysis_type": None,
            "dimensions": None,  # 省略 --type
        }
        # 不报错返回
        cli._handle_compare(args)
        text = "\n".join(out)
        assert "默认 both" in text  # 默认提示
