# -*- coding: utf-8 -*-
"""撤销确认框的备份描述守卫（2026-09-02 全检 P1）。

原确认框只显示文件名 `汇总表.自动备份_20260901-143512-887431.xlsm`——
用户看不出这是哪天的、属于哪个文件、有多大，却要为一个**覆盖当前模板**的破坏性
操作点「是」。等于让人盲签。

`describe_backup` 负责把一份备份讲成人能据以决策的信息。本测试钉死：
  1. 五项信息齐全（来源/时间/距今/大小/类型）——少一项就退回「盲签」；
  2. 时间取自**文件名时间戳**而非文件 mtime——备份被 copy2 复制过之后 mtime 会变，
     若按 mtime 显示，所有备份都会显示成「刚刚」，信息完全失真；
  3. 来源文件名还原正确（剥掉 `.自动备份_时间戳` 尾巴）；
  4. 时间戳缺失时回退 mtime，不得返回空/崩溃（不虚构、也不拒绝）。

2026-10-07 迁 pytest（R1 第七批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 6 条 base 全部保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...`**。
* 原「多条 `_ok`/`_bad` 并列」（一次测试里依次记录多条）改为**多条独立 assert** ——
  原写法即使某条记了 FAIL，后续仍继续跑；pytest 下第一条不过即中止，
  所以这里刻意按检查顺序拆开，让每条都有独立身份。
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src"),
           os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


def test_all_fields_present():
    """五项信息齐全（少一项就退回「盲签」）。

    PASS 文案（迁移前 `_ok` 记录）：五项信息齐全
    """
    from monitor_tool.app_helpers import describe_backup
    tmp = tempfile.mkdtemp(prefix="_desc_")
    try:
        p = os.path.join(tmp, "汇总表.自动备份_20260815-093000-123456.xlsm")
        with Path(p).open("wb") as f:
            f.write(b"X" * 4096)
        s = describe_backup(p)
        need = ["来源文件", "备份时间", "距今", "大小", "类型"]
        missing = [k for k in need if k not in s]
        assert not missing, "五项信息齐全"          # 局部 missing 带缺项，s 带输出
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_uses_filename_stamp_not_mtime():
    """时间必须取自文件名时间戳（copy2 会改 mtime，按 mtime 会全显示成「刚刚」）。

    PASS 文案（迁移前 `_ok` 记录）：
        时间取自文件名时间戳
        距今按时间戳计算（非 mtime）
    """
    from monitor_tool.app_helpers import describe_backup
    tmp = tempfile.mkdtemp(prefix="_desc_")
    try:
        p = os.path.join(tmp, "汇总表.自动备份_20260815-093000-123456.xlsm")
        with Path(p).open("wb") as f:
            f.write(b"X" * 128)
        s = describe_backup(p)
        assert "2026年08月15日 09:30:00" in s, "时间取自文件名时间戳"    # 局部 s
        # 「刚才写入」的文件绝不能显示成「刚刚」
        assert "距今：刚刚" not in s, "距今按时间戳计算"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_source_name_restored():
    """来源文件名还原正确（剥掉 `.自动备份_时间戳` 尾巴）。

    PASS 文案（迁移前 `_ok` 记录）：来源文件名正确还原
    """
    from monitor_tool.app_helpers import describe_backup
    tmp = tempfile.mkdtemp(prefix="_desc_")
    try:
        p = os.path.join(tmp, "淮安管廊监测汇总.自动备份_20260815-093000-123456.xlsm")
        with Path(p).open("wb") as f:
            f.write(b"X" * 16)
        s = describe_backup(p)
        assert "淮安管廊监测汇总.xlsm" in s, "来源文件名正确还原"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_fallback_to_mtime():
    """文件名不含时间戳时回退 mtime，不得崩溃也不得返回空串。

    PASS 文案（迁移前 `_ok` 记录）：无时间戳时回退 mtime（备份时间取自文件 mtime）
    """
    from monitor_tool.app_helpers import describe_backup
    tmp = tempfile.mkdtemp(prefix="_desc_")
    try:
        p = os.path.join(tmp, "手动备份.xlsm")
        with Path(p).open("wb") as f:
            f.write(b"X" * 16)
        s = describe_backup(p)
        assert s and "来源文件" in s, "无时间戳时回退 mtime"      # 局部 s 带输出
        assert "备份时间" in s, "无时间戳时回退 mtime"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_empty_input_safe():
    """空输入不得抛异常、不得返回空串。

    PASS 文案（迁移前 `_ok` 记录）：空输入安全返回（未提供备份文件路径）
    """
    from monitor_tool.app_helpers import describe_backup
    s = describe_backup("")
    assert s, "空输入安全返回"                    # 局部 s 带实际返回


def test_age_line_omitted_when_clock_unavailable(tmp_path, monkeypatch):
    """系统时钟读不出来 ⇒ **省略「距今」这一项**，其余照常，**不崩、不编造**。

    【2026-10-25 · CI 推送时暴露】`core/backup.py` 的这条 `except
    (OverflowError, OSError, ValueError)` 分支此前**零覆盖** ⇒ 该文件的逐文件
    覆盖率下限（98%）在 CI 实测 **97.69%** ⇒ **CI 判红**。
    ⇒ 按「覆盖率棘轮**只升不降**」的纪律，**补测试把水位顶上去**（而不是下调下限）。

    语义要点：取不到就省略该项、**不虚构**（与本模块 docstring「任一项取不到就
    省略该项」一致）—— 宁可少一项，也不能给用户一个假的「距今：刚刚」。
    """
    import datetime as _dt

    from monitor_tool.core import backup as core_backup

    class _FakeNow:
        """只把 ``now()`` 换成会失败的；其余（strptime/fromtimestamp）委托给真 datetime。"""

        def __init__(self, real):
            self._real = real

        def now(self, *args, **kwargs):
            raise OSError("模拟系统时钟读取失败")

        def __getattr__(self, name):
            return getattr(self._real, name)

    class _FakeDatetimeModule:
        def __init__(self, real):
            self.datetime = _FakeNow(real.datetime)
            self.date = real.date
            self.timedelta = real.timedelta

    # ⚠ 只替换 **core.backup 模块自己的** datetime 名字（不碰全局 datetime 模块）
    monkeypatch.setattr(core_backup, "datetime", _FakeDatetimeModule(_dt))

    p = str(tmp_path / "汇总表.自动备份_20260815-093000-123456.xlsm")
    with Path(p).open("wb") as f:
        f.write(b"X" * 4096)

    s = core_backup.describe_backup(p)
    assert "距今" not in s, "时钟不可用时不得编造「距今」：%r" % s
    assert "来源文件" in s and "备份时间" in s and "类型" in s, (
        "其余项必须照常给出来：%r" % s)


# ---------------------------------------------------------------------------
# 边界判据（§413 · 算子级变异扩面时补）
#
# 为什么补这三格：`backup.py` 纳入算子级变异后首跑 22/26 = 0.8462，四个存活体
# 全部落在**单位换算的相等边界**与**摘要取值来源**上 —— 它们不是等价体，而是
# 从来没有样本取到的格：
#   · `sz < 1024*1024`          —— 恰好 1 MiB 的备份（落在 KB/MB 哪个口径）
#   · `secs >= 3600` / `>= 60`  —— 恰好 1 小时 / 恰好 1 分钟（相差一个字的口径）
#   · `backup_info` 的 `ts is None` —— 文件名时间戳**解析成功**时不得被 mtime 顶掉
#     （`copy2` 会把 mtime 改成复制时刻，取值来源判反 ⇒ 所有备份的 `at` 都是"刚才"）
# 每格都成对给「边界值」与「边界内一侧」，避免只钉一侧时反向变异仍然存活。
# ---------------------------------------------------------------------------


def test_size_unit_boundary_at_one_mib(tmp_path):
    """大小单位边界：**恰好 1 MiB** 走 MB 口径，差 1 字节走 KB 口径。

    判别力：`sz < 1024*1024` 写成 `<=` ⇒ 恰好 1 MiB 显示成「1024.0 KB」⇒ 本用例判红。
    """
    from monitor_tool.core import backup as core_backup

    exact = tmp_path / "汇总表.自动备份_20260815-093000-123456.xlsm"
    exact.write_bytes(b"X" * (1024 * 1024))
    assert "大小：1.0 MB" in core_backup.describe_backup(str(exact)), (
        "恰好 1 MiB 必须走 MB 口径：%r" % core_backup.describe_backup(str(exact)))

    under = tmp_path / "汇总表.自动备份_20260815-093000-123457.xlsm"
    under.write_bytes(b"X" * (1024 * 1024 - 1))
    assert "大小：1024.0 KB" in core_backup.describe_backup(str(under)), (
        "差 1 字节必须走 KB 口径：%r" % core_backup.describe_backup(str(under)))


class _FrozenNow:
    """把 `core.backup` 看到的 `datetime` 换成"现在恒等于某个时刻"，其余委托真实现。"""

    def __init__(self, real_module, now_dt):
        class _FakeDatetime(real_module.datetime):
            @classmethod
            def now(cls, tz=None):     # noqa: ARG003 — 生产侧只无参调用
                return now_dt

        self.datetime = _FakeDatetime
        self.date = real_module.date
        self.timedelta = real_module.timedelta


@pytest.mark.parametrize("secs,expect", [
    (3600, "距今：1 小时前"),     # 恰好 1 小时（`>=`→`>` 会掉成「60 分钟前」）
    (60, "距今：1 分钟前"),        # 恰好 1 分钟（`>=`→`>` 会掉成「刚刚」）
    (3599, "距今：59 分钟前"),     # 边界内一侧
    (59, "距今：刚刚"),           # 边界内一侧
])
def test_age_unit_boundaries(monkeypatch, tmp_path, secs, expect):
    """「距今」三级口径的**相等边界**必须落在上一档。

    判别力：`secs >= 3600` / `secs >= 60` 写成 `>` ⇒ 恰好 3600s 显示「60 分钟前」、
    恰好 60s 显示「刚刚」⇒ 对应参数化格判红。
    """
    import datetime as _dt

    from monitor_tool.core import backup as core_backup

    now = _dt.datetime(2026, 11, 26, 12, 0, 0)
    stamp = (now - _dt.timedelta(seconds=secs)).strftime("%Y%m%d-%H%M%S")
    p = tmp_path / ("汇总表.自动备份_%s-000001.xlsm" % stamp)
    p.write_bytes(b"X" * 64)

    monkeypatch.setattr(core_backup, "datetime", _FrozenNow(_dt, now))
    s = core_backup.describe_backup(str(p))
    assert expect in s, "期望 %r，实际：%r" % (expect, s)


def test_backup_info_prefers_filename_stamp_over_mtime(tmp_path):
    """`backup_info["at"]` 必须取自**文件名时间戳**，不被 mtime 顶掉。

    判别力：`if ts is None:` 写成 `if ts is not None:` ⇒ 解析成功的备份反而去读
    mtime（`copy2` 复制时刻）⇒ 本用例判红。用户按时间轴挑备份，`at` 错了等于挑错文件。
    """
    import os as _os

    from monitor_tool.core import backup as core_backup

    p = tmp_path / "汇总表.自动备份_20260815-093000-123456.xlsm"
    p.write_bytes(b"X" * 32)
    stale = _os.path.getmtime(str(p)) - 86400 * 7      # mtime 与文件名口径**必须不同**
    _os.utime(str(p), (stale, stale))

    info = core_backup.backup_info(str(p))
    assert info["at"] == "2026-08-15T09:30:00", "at 必须来自文件名时间戳：%r" % (info,)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))