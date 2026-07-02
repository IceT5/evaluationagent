"""storage/manager._get_version_dir 前缀模糊匹配单测。

覆盖 spec docs/specs/compare-cli-fixes.md §5 storage 部分：
- 精确命中
- 前缀匹配 v1 → v1_<ts>
- v1 不误匹配 v10_
- 多匹配报 Ambiguous
- 无匹配报 ValueError（被 get_version_dir catch 为 None）
- version_id=None 取 latest
"""

import pytest

from storage.manager import StorageManager


def _make_versions(root, project, names):
    proj_dir = root / "projects" / project
    proj_dir.mkdir(parents=True, exist_ok=True)
    for n in names:
        (proj_dir / n).mkdir(exist_ok=True)


class TestGetVersionDirPrefix:
    def test_get_version_dir_exact(self, tmp_path):
        sm = StorageManager(data_dir=str(tmp_path))
        _make_versions(tmp_path, "p1", ["v1_20260701_120000", "v2_20260702_090000"])
        d = sm._get_version_dir("p1", "v1_20260701_120000")
        assert d.name == "v1_20260701_120000"

    def test_get_version_dir_prefix_match(self, tmp_path):
        sm = StorageManager(data_dir=str(tmp_path))
        _make_versions(tmp_path, "p1", ["v1_20260701_120000", "v2_20260702_090000"])
        d = sm._get_version_dir("p1", "v1")
        assert d.name == "v1_20260701_120000"

    def test_get_version_dir_prefix_no_v10_collision(self, tmp_path):
        """仅有 v10_xxx 时，'v1' 不应误匹配（v1_ 前缀 != v10_）。"""
        sm = StorageManager(data_dir=str(tmp_path))
        _make_versions(tmp_path, "p1", ["v10_20260701_120000"])
        with pytest.raises(ValueError):
            sm._get_version_dir("p1", "v1")

    def test_get_version_dir_ambiguous_raises(self, tmp_path):
        """同前缀多匹配 → ValueError(Ambiguous)，不静默猜测。"""
        sm = StorageManager(data_dir=str(tmp_path))
        _make_versions(tmp_path, "p1", ["v1_aaa_120000", "v1_bbb_130000"])
        with pytest.raises(ValueError, match="Ambiguous"):
            sm._get_version_dir("p1", "v1")

    def test_get_version_dir_no_match_raises(self, tmp_path):
        """不存在的 version_id → ValueError（get_version_dir catch 为 None）。"""
        sm = StorageManager(data_dir=str(tmp_path))
        _make_versions(tmp_path, "p1", ["v1_20260701_120000"])
        # _get_version_dir 直接抛 ValueError
        with pytest.raises(ValueError):
            sm._get_version_dir("p1", "v9")
        # 公开 wrapper 返回 None
        assert sm.get_version_dir("p1", "v9") is None

    def test_get_version_dir_none_latest(self, tmp_path):
        """version_id=None 仍取最新（不回归）。"""
        sm = StorageManager(data_dir=str(tmp_path))
        _make_versions(tmp_path, "p1", ["v1_20260701_120000", "v2_20260702_090000"])
        d = sm._get_version_dir("p1", None)
        # _list_versions sort 后取 [-1]
        assert d.name == "v2_20260702_090000"
