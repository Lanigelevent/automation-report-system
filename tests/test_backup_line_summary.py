"""备份时间轴行摘要 `backup_line()` 的行为守卫（【覆盖率缺口】2026-10-13）。

为什么值得测：这是用户**挑备份时唯一看到的说明文字**（时间 · 类型 · 大小 · 文件名）。
它同时承担两个判断：

  · **类型**：写前自动备份 vs 预运行快照 —— 两类备份含义不同（前者是每次写盘前的
    滚动留底，后者是整轮运行前的干净起点），用户据此决定恢复哪一份；
  · **时间**：从文件名里的时间戳还原成人类可读时间 —— 同一个模板往往有多份备份，
    时间错了用户就会恢复错版本。

而这两个判断此前**零覆盖**（`src/monitor_tool/ui/backup_dialog.py` 覆盖率 16%）。
这里把它的分支逐条钉住，并验证判别力（改坏判定逻辑必须变红）。

【2026-10-22 · 本套件此前是一条**假绿**守卫，已修正】
  ① 夹具用的是一个生产**从不产出**的标记「``.预操作_``」；
     而生产真正写出的预运行标记是「``.预运行_``」（见 `core/macro_patch.
     _backup_template_prerun`）⇒ `backup_line` 认不出它 ⇒ **每一份真实的预运行
     快照在时间轴上都显示「时间未知」**（用户无法按时间挑备份），而本套件全绿。
  ② 类型名有三套说法（「备份」/「预运行快照」/「预操作快照」），本套件认的是
     第三套 ⇒ 同一件事三个界面三个说法。

现在：夹具一律用**生产命名**（`<stem>.<标记>_<时间戳><扩展名>`），类型名统一取
`core.backup` 的**单一事实源**（写前自动备份 / 预运行快照 / 备份），
并新增一条判据：**core 里登记的每一个受管标记都必须被时间轴认出来**（不许时间未知）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT / "src",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from monitor_tool.core.backup import MARKERS  # noqa: E402
from monitor_tool.ui.backup_dialog import backup_line  # noqa: E402


@pytest.fixture
def bk_file(tmp_path):
    """造一个真实存在的小文件，供 backup_line 读大小。"""
    def _make(name: str, size: int = 2048) -> str:
        p = tmp_path / name
        p.write_bytes(b"x" * size)
        return str(p)
    return _make


def test_auto_backup_kind_and_timestamp(bk_file):
    """写前自动备份：类型标对、时间戳正确还原为可读格式（**生产命名**）。"""
    p = bk_file("模板.自动备份_20261013-122600.xlsm", size=2 * 1024 * 1024)
    line = backup_line(p)
    assert "写前自动备份" in line, f"类型判定错：{line}"
    assert "2026-10-13 12:26:00" in line, f"时间戳还原错：{line}"
    assert line.endswith("模板.自动备份_20261013-122600.xlsm"), f"未带文件名：{line}"
    assert "2.0 MB" in line, f"大小格式错：{line}"


def test_prerun_backup_kind(bk_file):
    """预运行快照：与自动备份**区分开**，不能混为一类（**生产标记** ``.预运行_``）。

    ⚠ 这条是本轮**判别力**的关键用例：旧实现只认 ``.预操作_``（生产从不产出）
    ⇒ 真实的预运行快照会落进"时间未知"分支 ⇒ 本用例必红。
    """
    p = bk_file("模板.预运行_20261012-091530.xlsm")
    line = backup_line(p)
    assert "预运行快照" in line, f"类型判定错：{line}"
    assert "写前自动备份" not in line, f"两类备份被混为一类：{line}"
    assert "2026-10-12 09:15:30" in line, f"时间戳还原错：{line}"


def test_every_managed_marker_is_recognised(bk_file):
    """**core 登记的每一个受管标记**都必须被时间轴认出来（不许落到"时间未知"）。

    这条是"防假绿"的通用闸门：今后 core 再加一种标记而桌面端没跟上，
    本用例立刻变红（而不是让用户在时间轴上看到一堆"时间未知"）。
    """
    for marker in MARKERS:
        p = bk_file("模板%s20261013-122600.xlsm" % marker)
        line = backup_line(p)
        assert "时间未知" not in line, f"受管标记 {marker!r} 没被认出来：{line}"
        assert "2026-10-13 12:26:00" in line, f"受管标记 {marker!r} 的时间没还原：{line}"


def test_unknown_name_falls_back_but_still_names_kind(bk_file):
    """文件名里两种标记都没有：时间显示"时间未知"，类型仍说"备份"（不编造）。"""
    p = bk_file("随便起的名字.xlsm")
    line = backup_line(p)
    assert "时间未知" in line, f"无标记时应明说时间未知，而不是显示错时间：{line}"
    assert "备份" in line, f"无标记时的类型分支未定义：{line}"
    assert "预运行快照" not in line, f"不受管的文件被说成了预运行快照：{line}"


def test_malformed_timestamp_is_unknown_not_garbage(bk_file):
    """标记在但时间戳残缺（如 2026-1013-122600）：必须"时间未知"，不能刷乱码。

    ⚠ 只检查**时间字段**（第一个 " · " 之前），不能查整行：残缺串本来就
    会作为**文件名**出现在行尾，查整行必然误判（我自己第一版就这么写错的）。
    """
    p = bk_file("模板.自动备份_2026-1013-122600.xlsm")
    line = backup_line(p)
    time_field = line.split(" · ", 1)[0]
    assert time_field == "时间未知", f"残缺时间戳应回落到时间未知，实得：{time_field!r}"
    assert "2026-1013" not in time_field, f"残缺时间戳被当作时间展示：{time_field}"


def test_missing_file_reports_unknown_size_not_crash(bk_file, tmp_path):
    """备份文件已不在（被外部删除）：大小显示"?"，且**不能抛异常**。

    这条是关键：对话框会为每一份备份调 backup_line，一旦某份已被删掉就抛异常，
    整个时间轴列表都打不开 —— 用户将完全无法恢复。
    """
    p = str(tmp_path / "模板.自动备份_20261013-122600.xlsm")
    line = backup_line(p)
    assert "?" in line, f"取不到大小应显示 ?，实得：{line}"
    assert "2026-10-13 12:26:00" in line, f"文件不存在也该能从名字读出时间：{line}"


def test_size_reflects_actual_file_size(bk_file):
    """大小必须是真实文件大小（用户据此判断哪份是要找的版本）。"""
    p = bk_file("模板.自动备份_20261013-122600.xlsm", size=3 * 1024 * 1024)
    line = backup_line(p)
    assert "3.0 MB" in line, f"大小未按文件体积算：{line}"


def test_line_shape_is_stable_and_single_line(bk_file):
    """行摘要必须是单行且四段齐全（Listbox 一行一项，多行会把布局撑乱）。"""
    p = bk_file("模板.自动备份_20261013-122600.xlsm")
    line = backup_line(p)
    assert "\n" not in line and "\r" not in line, f"行摘要含换行：{line!r}"
    parts = [x.strip() for x in line.split(" · ")]
    assert len(parts) == 4, f"应为「时间 · 类型 · 大小 · 文件名」四段，实得 {len(parts)}：{parts}"


@pytest.mark.parametrize("name,expect_kind", [
    ("模板.自动备份_20261013-122600.xlsm", "写前自动备份"),
    ("模板.预运行_20261013-122600.xlsm", "预运行快照"),
])
def test_kind_is_determined_by_marker_not_by_order(bk_file, name, expect_kind):
    """类型只由**生产标记**决定（``.自动备份_`` / ``.预运行_``），不受其它因素影响。"""
    assert expect_kind in backup_line(bk_file(name))


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
