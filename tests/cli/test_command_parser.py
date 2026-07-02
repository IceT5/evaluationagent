"""CommandParser compare 参数顺序无关解析单测。

回归：原 compare 正则把 --version-a/--version-b/--type/--dim 顺序写死，
用户把 --type 放在最前（与帮助示例一致）则整条解析失败、回退到用法提示。
修复后由 _parse_compare_options 做 token 解析，顺序任意。
"""

from evaluator.cli.app import CommandParser


class TestCompareParseOrderFree:
    def test_type_first_then_versions(self):
        """--type 在 --version-a/b 前（用户实测报错的顺序）。"""
        cmd, args = CommandParser.parse(
            "/compare pytorch TensorRT-LLM --type ai --version-a v49_x --version-b v104_y"
        )
        assert cmd == "compare"
        assert args["project_a"] == "pytorch"
        assert args["project_b"] == "TensorRT-LLM"
        assert args["analysis_type"] == "ai"
        assert args["version_a"] == "v49_x"
        assert args["version_b"] == "v104_y"

    def test_versions_first_then_type(self):
        """--version-a/b 在 --type 前（原正则要求的顺序，仍兼容）。"""
        cmd, args = CommandParser.parse("/compare A B --version-a v1 --version-b v2 --type cicd")
        assert args["analysis_type"] == "cicd"
        assert args["version_a"] == "v1"
        assert args["version_b"] == "v2"

    def test_no_options(self):
        """无任何 --flag：仅 project_a/b，options 键不残留。"""
        cmd, args = CommandParser.parse("/compare A B")
        assert cmd == "compare"
        assert args["project_a"] == "A"
        assert args["project_b"] == "B"
        assert "options" not in args
        assert "analysis_type" not in args

    def test_default_type_omitted(self):
        """省略 --type：analysis_type 不出现（由 _handle_compare 默认 both）。"""
        cmd, args = CommandParser.parse("/compare A B --version-a v1")
        assert "analysis_type" not in args
        assert args["version_a"] == "v1"

    def test_dim_with_type(self):
        cmd, args = CommandParser.parse("/compare A B --type both --dim complexity,best_practices")
        assert args["analysis_type"] == "both"
        assert args["dimensions"] == "complexity,best_practices"

    def test_dim_before_type(self):
        """--dim 在 --type 前：dim 值不被后续 --type 吃掉。"""
        cmd, args = CommandParser.parse("/compare A B --dim complexity --type cicd")
        assert args["dimensions"] == "complexity"
        assert args["analysis_type"] == "cicd"

    def test_invalid_type_ignored(self):
        """--type 后跟非法值时不写入 analysis_type（其余仍解析）。"""
        cmd, args = CommandParser.parse("/compare A B --type foo --version-a v1")
        assert "analysis_type" not in args
        assert args["version_a"] == "v1"
