# -*- coding: utf-8 -*-
"""R0-2 · 「截断备份成为恢复源」复现判据（缺口在场 ⇒ 现状全绿）。

缺陷链（2026-12-11 审查 F1-2/F1-3 核实，本文把它钉成可执行判据）：
    ① 创建侧 ``macro_patch._backup_template_before_write`` 直接
       ``shutil.copy2(path, dst)`` 到**最终名** ⇒ 磁盘满 / 断电时留下**截断的正式备份**；
    ② 选择侧 ``backup.latest_auto_backup`` 按文件名倒序取 ``files[0]``
       ⇒ 时间戳最新的截断件**必被选中**；
    ③ 恢复侧 ``backup.restore_from_backup`` 只查 ``os.path.isfile`` + ``file_is_locked``
       ⇒ **无完整性校验** ⇒ 半截 zip 原子覆盖到好文件。

⇒ 两条用例各守一段，按修复进度已/将反转：
    · ``test_disk_full_leaves_no_truncated_formal_backup`` —— 创建侧原子化
      （F1-2 · 2026-12-11 落地：磁盘满不再留下正式名的截断件）；
    · ``test_truncated_backup_rejected_before_touching_good_file`` —— 恢复侧
      （F1-3 · 2026-12-11 落地：坏源必须被拒绝恢复，且不触发 pre-backup）。

判别力自检（提交前必做）：
    把「新的完好备份」与「半截备份」对调 ⇒ 断言「选中半截」必须 FAIL。
"""
from __future__ import annotations

import os
import sys
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from monitor_tool.core import (
    auto_backup,  # noqa: E402
    macro_patch,  # noqa: E402
)
from monitor_tool.core.backup import (  # noqa: E402
    latest_auto_backup,
    restore_from_backup,
)

_TEMPLATE_NAME = "汇总表"


def _make_valid_xlsm(path: str) -> bytes:
    """造一个**合法 zip** 形态的最小 xlsm，返回其字节。

    ``restore_from_backup`` / ``latest_auto_backup`` 都不校验内容；F1-3 的
    完整性校验只要求 zip 结构合法（``testzip()`` 能被调用）⇒ 一个最小包就够。
    """
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("xl/padding.bin", b"P" * 4096)   # 让「写一半」真的破坏 zip 尾
    with open(path, "rb") as fh:
        return fh.read()


def _make_truncated_xlsm(path: str, valid_bytes: bytes) -> None:
    """写「前一半字节」的半截 zip（缺 EOCD / 中央目录 ⇒ 结构性损坏）。"""
    with open(path, "wb") as fh:
        fh.write(valid_bytes[: len(valid_bytes) // 2])


def _backups_dir(tmp_path) -> str:
    d = os.path.join(str(tmp_path), "backups")
    os.makedirs(d, exist_ok=True)
    return d


def test_disk_full_leaves_no_truncated_formal_backup(tmp_path, monkeypatch):
    """F1-2：磁盘满时**不得**留下正式名的截断件，临时件也必须清掉。

    模拟：``shutil.copy2`` 写一半后抛 ``OSError``（磁盘满的等价形态）。
    实现：先写同目录 ``.__bk_tmp__`` 再 ``os.replace`` ⇒ 失败只可能留下临时件，
    且清理分支必须把它删掉。
    """
    template = str(tmp_path / f"{_TEMPLATE_NAME}.xlsm")
    _make_valid_xlsm(template)
    bk_dir = _backups_dir(tmp_path)

    def _half_then_fail(src, dst, *a, **k):
        data = open(src, "rb").read()
        with open(dst, "wb") as fh:
            fh.write(data[: len(data) // 2])
        raise OSError("模拟磁盘满：写一半")

    monkeypatch.setattr(auto_backup.shutil, "copy2", _half_then_fail)

    got = macro_patch._backup_template_before_write(template)
    assert got is None, "写前备份失败必须返回 None（既有契约），实际 %r" % (got,)

    leftovers = os.listdir(bk_dir)
    formal = [f for f in leftovers if f.startswith(_TEMPLATE_NAME + ".自动备份_")]
    assert formal == [], (
        "F1-2：磁盘满不得留下**正式备份名**的截断件（轮转池会把它当回滚点）；实际=%r"
        % (formal,))
    assert not any(f.endswith(".__bk_tmp__") for f in leftovers), (
        "F1-2：失败后必须清掉同目录临时件；实际=%r" % (leftovers,))


def test_disk_full_leaves_no_truncated_prerun_snapshot(tmp_path, monkeypatch):
    """F1-2 同族：预运行快照也必须原子写 —— 磁盘满不得留下截断的 ``.预运行_``。

    截断件若成为「最新预运行快照」，``undo_last_append`` 会选中它（按名倒序），
    完整性校验报损坏、撤销失败并掩盖更早的有效快照。
    """
    template = str(tmp_path / f"{_TEMPLATE_NAME}.xlsm")
    _make_valid_xlsm(template)
    bk_dir = _backups_dir(tmp_path)

    def _half_then_fail(src, dst, *a, **k):
        data = open(src, "rb").read()
        with open(dst, "wb") as fh:
            fh.write(data[: len(data) // 2])
        raise OSError("模拟磁盘满：写一半")

    monkeypatch.setattr(auto_backup.shutil, "copy2", _half_then_fail)

    got = auto_backup._backup_template_prerun(template)
    assert got is None, "预运行快照失败必须返回 None（既有契约），实际 %r" % (got,)

    leftovers = os.listdir(bk_dir)
    formal = [f for f in leftovers if f.startswith(_TEMPLATE_NAME + ".预运行_")]
    assert formal == [], (
        "磁盘满不得留下正式名的截断预运行快照；实际=%r" % (formal,))
    assert not any(f.endswith(".__prerun_tmp__") for f in leftovers), (
        "失败后必须清掉同目录临时件；实际=%r" % (leftovers,))


def test_truncated_backup_rejected_before_touching_good_file(tmp_path):
    """F1-3：最新截断备份仍会被“选中”入口，但恢复必须**拒绝**且不动好文件。"""
    template = str(tmp_path / f"{_TEMPLATE_NAME}.xlsm")
    valid = _make_valid_xlsm(template)
    bk_dir = _backups_dir(tmp_path)

    # 旧备份：完好；新备份：半截（文件名时间戳更大 ⇒ 选择侧必选它）
    old_ok = os.path.join(bk_dir, f"{_TEMPLATE_NAME}.自动备份_20261210-100000-000000.xlsm")
    new_bad = os.path.join(bk_dir, f"{_TEMPLATE_NAME}.自动备份_20261211-100000-000000.xlsm")
    _make_valid_xlsm(old_ok)
    _make_truncated_xlsm(new_bad, valid)
    with pytest.raises(zipfile.BadZipFile):
        zipfile.ZipFile(new_bad).close()   # 夹具核对：新备份确实是结构性损坏的半截 zip

    picked = latest_auto_backup(template)
    assert picked == new_bad, (
        "latest_auto_backup 按文件名倒序仍会选中**最新的截断件**（选择侧口径未变）；"
        "实际选中 %r" % (picked,))

    backups_before = set(os.listdir(bk_dir))
    with pytest.raises(RuntimeError) as ei:
        restore_from_backup(template, picked)
    msg = str(ei.value)
    assert os.path.basename(new_bad) in msg, (
        "拒绝恢复的文案必须**点名损坏的备份文件**；实际=%r" % (msg,))
    assert "当前汇总表未被修改" in msg, "必须明说好文件没有被改；实际=%r" % (msg,)

    with open(template, "rb") as fh:
        after = fh.read()
    assert after == valid, "F1-3：坏源不得覆盖好文件（汇总表必须逐字节保持原样）"
    assert set(os.listdir(bk_dir)) == backups_before, (
        "校验必须在 pre-backup **之前**：拒绝恢复时不得新增自动备份（轮转不得挤掉好版本）")
    assert not os.path.exists(template + ".__restore__"), (
        "拒绝恢复时不得留下 .__restore__ 临时件")


def test_corrupt_member_backup_rejected_with_part_name(tmp_path):
    """F1-3 另一半：zip 结构可读但**部件内容 CRC 坏** ⇒ testzip 点名部件并拒绝。"""
    template = str(tmp_path / f"{_TEMPLATE_NAME}.xlsm")
    valid = _make_valid_xlsm(template)
    bk_dir = _backups_dir(tmp_path)
    bad = os.path.join(bk_dir, f"{_TEMPLATE_NAME}.自动备份_20261211-110000-000000.xlsm")

    with zipfile.ZipFile(bad, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("xl/workbook.xml", b"<workbook>" + b"A" * 64 + b"</workbook>")
    data = bytearray(open(bad, "rb").read())
    pos = data.find(b"<workbook>")
    assert pos >= 0, "夹具核对：payload 应原样存储（ZIP_STORED）"
    data[pos] = ord("X")          # 篡改一个字节 ⇒ CRC 失配，但中央目录仍可读
    with open(bad, "wb") as fh:
        fh.write(bytes(data))

    backups_before = set(os.listdir(bk_dir))
    with pytest.raises(RuntimeError) as ei:
        restore_from_backup(template, bad)
    msg = str(ei.value)
    assert "xl/workbook.xml" in msg, "必须点名损坏的部件；实际=%r" % (msg,)
    assert "当前汇总表未被修改" in msg, msg
    with open(template, "rb") as fh:
        assert fh.read() == valid, "坏备份不得覆盖好文件"
    assert set(os.listdir(bk_dir)) == backups_before, "拒绝恢复不得新增 pre-backup"


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))