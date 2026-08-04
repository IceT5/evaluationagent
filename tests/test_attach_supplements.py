"""L1 单测：_attach_supplements_to_workflow_details

验证 Phase B entity_tool_outputs 补证回挂到 workflow_details_data 的纯函数行为。
直接构造入参，不依赖 LLM。
"""

from evaluator.agents.cicd import llm_invocation_agent as _lia_module
from evaluator.agents.cicd.llm_invocation_agent import _attach_supplements_to_workflow_details


def _make_wdd(names):
    """构造结构化真相源 workflow_details_data，每个 entry 含初始 detail_markdown。"""
    return {
        "schema_version": "v1",
        "workflow_entries": {
            n: {"workflow_id": n, "header": f"### {n}", "detail_markdown": f"### {n}\n\n基础内容"}
            for n in names
        },
        "diagnostics": [],
    }


def _resp(entity_type="workflow", name=None, entity_id=None, incremental=""):
    """构造单条 batch_response，含一个 entity_tool_outputs 项。"""
    eto = {"entity_type": entity_type, "incremental_markdown": incremental}
    if name is not None:
        eto["name"] = name
    if entity_id is not None:
        eto["entity_id"] = entity_id
    return {"prompt_path": "p1", "response": "resp", "entity_tool_outputs": [eto]}


class TestAttachSupplements:
    def test_name_match_hit(self):
        """name 匹配命中 → detail_markdown 含「补证内容（Tool Use）」段落。"""
        wdd = _make_wdd(["ci.yml"])
        supp = _attach_supplements_to_workflow_details(
            wdd, [_resp(name="ci.yml", incremental="push 触发器补充说明。")]
        )
        assert supp["hit"] == 1
        assert supp["miss"] == 0
        detail = wdd["workflow_entries"]["ci.yml"]["detail_markdown"]
        assert "**补证内容（Tool Use）**" in detail
        assert "push 触发器补充说明。" in detail

    def test_unmatched_name_counts_miss_no_error(self):
        """不匹配 workflow 不报错，计入 miss，原 entry 不被改动。"""
        wdd = _make_wdd(["ci.yml"])
        original = wdd["workflow_entries"]["ci.yml"]["detail_markdown"]
        supp = _attach_supplements_to_workflow_details(
            wdd, [_resp(name="absent.yml", incremental="某补证")]
        )
        assert supp["hit"] == 0
        assert supp["miss"] == 1
        assert wdd["workflow_entries"]["ci.yml"]["detail_markdown"] == original

    def test_entity_type_not_workflow_filtered(self):
        """entity_type≠workflow（如 script）被过滤，不计 hit/miss。"""
        wdd = _make_wdd(["script.sh"])
        supp = _attach_supplements_to_workflow_details(
            wdd, [_resp(entity_type="script", name="script.sh", incremental="x")]
        )
        assert supp["hit"] == 0
        assert supp["miss"] == 0
        assert (
            "**补证内容（Tool Use）**"
            not in wdd["workflow_entries"]["script.sh"]["detail_markdown"]
        )

    def test_empty_incremental_skipped(self):
        """空 incremental（含纯空白）跳过，不计 hit/miss。"""
        wdd = _make_wdd(["ci.yml"])
        for blank in ["", "   ", "\n\t\n"]:
            supp = _attach_supplements_to_workflow_details(
                wdd, [_resp(name="ci.yml", incremental=blank)]
            )
            assert supp["hit"] == 0
            assert supp["miss"] == 0

    def test_missing_entity_tool_outputs_key(self):
        """batch_tool_use_enabled=false → response 无 entity_tool_outputs 键，不异常。"""
        wdd = _make_wdd(["ci.yml"])
        supp = _attach_supplements_to_workflow_details(
            wdd, [{"prompt_path": "p1", "response": "resp"}]
        )
        assert supp == {"hit": 0, "miss": 0, "chars": 0}

    def test_entity_id_fallback_when_name_missing(self):
        """name 缺失时从 entity_id（workflow:xxx.yml）回退匹配。"""
        wdd = _make_wdd(["build.yml"])
        supp = _attach_supplements_to_workflow_details(
            wdd, [_resp(entity_id="workflow:build.yml", incremental="补证 X")]
        )
        assert supp["hit"] == 1
        assert "补证 X" in wdd["workflow_entries"]["build.yml"]["detail_markdown"]

    def test_entity_id_fallback_miss(self):
        """entity_id 回退后仍不在 entries → 计 miss。"""
        wdd = _make_wdd(["ci.yml"])
        supp = _attach_supplements_to_workflow_details(
            wdd, [_resp(entity_id="workflow:absent.yml", incremental="补证")]
        )
        assert supp["hit"] == 0
        assert supp["miss"] == 1

    def test_cleaned_empty_skipped(self, monkeypatch):
        """清洗后为空 → 不追加空补证块，不计 hit。"""
        monkeypatch.setattr(_lia_module, "_clean_incremental_markdown", lambda s: "")
        wdd = _make_wdd(["ci.yml"])
        original = wdd["workflow_entries"]["ci.yml"]["detail_markdown"]
        supp = _attach_supplements_to_workflow_details(
            wdd, [_resp(name="ci.yml", incremental="会被清空的原始内容")]
        )
        assert supp["hit"] == 0
        assert wdd["workflow_entries"]["ci.yml"]["detail_markdown"] == original

    def test_chars_reflects_cleaned_length(self, monkeypatch):
        """chars 等于清洗后字符数（非原始 incremental 长度）。"""
        monkeypatch.setattr(_lia_module, "_clean_incremental_markdown", lambda s: "短")
        wdd = _make_wdd(["ci.yml"])
        supp = _attach_supplements_to_workflow_details(
            wdd, [_resp(name="ci.yml", incremental="这是一段非常非常长的原始增量内容")]
        )
        assert supp["chars"] == len("短")
        assert supp["hit"] == 1

    def test_aggregate_multiple_responses(self):
        """多个 batch_response + 多个 workflow 命中聚合。"""
        wdd = _make_wdd(["a.yml", "b.yml", "c.yml"])
        responses = [
            _resp(name="a.yml", incremental="补证 A"),
            {
                "prompt_path": "p2",
                "entity_tool_outputs": [
                    {"entity_type": "workflow", "name": "b.yml", "incremental_markdown": "补证 B"},
                    {
                        "entity_type": "script",
                        "name": "ignored",
                        "incremental_markdown": "应被过滤",
                    },
                    {
                        "entity_type": "workflow",
                        "name": "absent.yml",
                        "incremental_markdown": "未命中",
                    },
                ],
            },
        ]
        supp = _attach_supplements_to_workflow_details(wdd, responses)
        assert supp["hit"] == 2
        assert supp["miss"] == 1
        assert "补证 A" in wdd["workflow_entries"]["a.yml"]["detail_markdown"]
        assert "补证 B" in wdd["workflow_entries"]["b.yml"]["detail_markdown"]
        assert "**补证内容（Tool Use）**" not in wdd["workflow_entries"]["c.yml"]["detail_markdown"]

    def test_empty_batch_responses(self):
        """batch_responses 为 None / 空列表均不异常。"""
        wdd = _make_wdd(["ci.yml"])
        assert _attach_supplements_to_workflow_details(wdd, None) == {
            "hit": 0,
            "miss": 0,
            "chars": 0,
        }
        assert _attach_supplements_to_workflow_details(wdd, []) == {"hit": 0, "miss": 0, "chars": 0}

    def test_does_not_delete_other_fields(self):
        """回挂不删除 entry 上已有字段（state 超集精神：只增不删）。"""
        wdd = _make_wdd(["ci.yml"])
        wdd["workflow_entries"]["ci.yml"]["numbering"] = "1.2"
        wdd["workflow_entries"]["ci.yml"]["observed_stage"] = "build"
        _attach_supplements_to_workflow_details(wdd, [_resp(name="ci.yml", incremental="补证")])
        entry = wdd["workflow_entries"]["ci.yml"]
        assert entry["numbering"] == "1.2"
        assert entry["observed_stage"] == "build"
        assert entry["header"] == "### ci.yml"
