"""WPS PDF 导出链路里**防误移用户文件**的守卫（【覆盖率缺口】2026-10-13）。

这三个函数共同构成一条"宁可报导出失败，也不可误动用户文件"的防线，
而它们此前**零覆盖**（`src/monitor_tool/wps/wps_pdf.py` 覆盖率 19%）：

* ``_is_valid_pdf``   —— 只认 ``%PDF-`` 开头且 >0 字节。放空/半截文件过去，
  用户会拿到"导出成功但打不开"的产物。
* ``_guard_pdf_target`` —— 2026-09-02 全检 P1-6：目标路径不是 PDF 就**拒绝删除**
  （pdf_path 可来自文件对话框，谁都可能指到别的文件上）。
* ``_pdf_name_related`` —— 2026-08-30 加固，修的是**真的出过的事故**：原实现
  "时间窗口内任何新 .pdf 都 move 到目标名"，于是桌面上用户自己下载的 PDF
  会被**移走**（源文件消失）冒充成导出产物。此函数要求候选名与目标名
  实质相关（去扩展名与日期后缀后相等或互相包含）才采纳。

为什么值得单测：这三条全是"失败了会**静默损坏用户数据**"的类型 ——
误移文件不会报错、坏 PDF 也不报错。已按"改坏必须变红"逐条验过判别力。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT / "src",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from monitor_tool.wps.wps_pdf import (  # noqa: E402
    _find_new_pdf,
    _guard_pdf_target,
    _is_valid_pdf,
    _pdf_name_related,
)


# --------------------------------------------------------------------------- #
# _is_valid_pdf
# --------------------------------------------------------------------------- #
def test_real_pdf_is_accepted(tmp_path):
    p = tmp_path / "ok.pdf"
    p.write_bytes(b"%PDF-1.7\n" + b"x" * 64)
    assert _is_valid_pdf(str(p))


def test_empty_file_is_rejected(tmp_path):
    """空文件必须判无效（否则会把未写完的半截产物当成功）。"""
    p = tmp_path / "empty.pdf"
    p.write_bytes(b"")
    assert not _is_valid_pdf(str(p))


def test_truncated_header_is_rejected(tmp_path):
    """不足 5 字节（连 %PDF- 都放不下）必须判无效。"""
    p = tmp_path / "tiny.pdf"
    p.write_bytes(b"%PD")
    assert not _is_valid_pdf(str(p))


def test_non_pdf_bytes_are_rejected(tmp_path):
    """后缀是 .pdf 但内容不是 PDF（e.g. 误存）必须判无效。"""
    p = tmp_path / "fake.pdf"
    p.write_bytes(b"hello world, not a pdf")
    assert not _is_valid_pdf(str(p))


def test_missing_path_is_rejected():
    """空路径/不存在的路径一律判无效（不抛异常）。"""
    assert _is_valid_pdf("") is False
    assert _is_valid_pdf(None) is False
    assert _is_valid_pdf(r"C:\__definitely_missing__\x.pdf") is False


def test_directory_is_not_pdf(tmp_path):
    d = tmp_path / "adir.pdf"
    d.mkdir()
    assert not _is_valid_pdf(str(d))


# --------------------------------------------------------------------------- #
# _pdf_name_related：防误移用户文件的核心判据
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("cand,target,expect", [
    # 同名（最常见的正常形态）
    ("日报表.pdf", "日报表.pdf", True),
    # 带日期后缀：目标名带、候选名不带 → 仍应相关
    ("日报表.pdf", "日报表_2026-08-11.pdf", True),
    ("日报表_2026-08-11.pdf", "日报表.pdf", True),
    # 常见日期后缀形态
    ("日报表_2026.08.11.pdf", "日报表.pdf", True),
    ("日报表 20260811.pdf", "日报表.pdf", True),
    # 大小写不同也应视为相关
    ("A.pdf", "a.pdf", True),
    # ⚠ 不相关：正是要拦的那类（用户自己下载的别的 PDF）
    ("用户下载的资料.pdf", "日报表.pdf", False),
    ("别的报表.pdf", "日报表.pdf", False),
    # 空/无词干 → 一律不相关（宁缺勿错）
    ("", "日报表.pdf", False),
    ("2026-08-11.pdf", "2026-08-11.pdf", False),
])
def test_name_relatedness_rules(cand, target, expect):
    assert _pdf_name_related(cand, target) is expect, \
        f"候选名 {cand!r} 与目标 {target!r} 的相关性判定错"


def test_unrelated_name_is_rejected_with_date_suffix_on_candidate():
    """候选名带日期后缀、但词干不同 → 仍必须判不相关。

    这条专防"因为带了日期就误以为相关"：日期后缀会被归一化掉，
    剩下的词干不同就不能采纳。
    """
    assert not _pdf_name_related("用户下载_2026-08-11.pdf", "日报表_2026-08-11.pdf")


# --------------------------------------------------------------------------- #
# _guard_pdf_target：拒绝删除非 PDF 目标
# --------------------------------------------------------------------------- #
def test_guard_allows_pdf_target(tmp_path):
    p = tmp_path / "t.pdf"
    p.write_bytes(b"%PDF-1.4")
    _guard_pdf_target(str(p))          # 不得抛
    assert p.exists() and p.read_bytes() == b"%PDF-1.4", "放行不得改动目标文件"


def test_guard_rejects_non_pdf_target(tmp_path):
    """目标不是 PDF → 必须拒绝（并说明原因），绝不可继续执行删除。"""
    p = tmp_path / "模板.xlsm"
    p.write_bytes(b"x")
    with pytest.raises(Exception) as e:
        _guard_pdf_target(str(p))
    msg = str(e.value)
    assert "PDF" in msg, f"拒绝原因未说清是要 PDF：{msg}"
    assert p.exists(), "被拒后文件必须还在"


def test_guard_rejects_wrong_suffix_with_pdf_header(tmp_path):
    """内容像 PDF 但后缀不是 .pdf → 仍拒绝（按扩展名判，别猜内容）。"""
    p = tmp_path / "模板.bin"
    p.write_bytes(b"%PDF-1.4")
    with pytest.raises(Exception):
        _guard_pdf_target(str(p))


def test_guard_rejects_pdf_suffix_with_foreign_content(tmp_path):
    """★ 第二道校验：后缀是 .pdf 但内容不是 PDF（改了扩展名冒充的用户文档）。

    这是 `_guard_pdf_target` docstring 里两道校验中的第二道 ——
    "扩展名可改，魔数改不了；`.pdf` 后缀的 xlsx 同样不该被删"。
    只测第一道（扩展名）的话，这道一旦被删，用户的 xlsm 改名成 .pdf
    照样会被静默删除，而测试全绿。
    """
    p = tmp_path / "汇总表.pdf"          # 用户把 xlsm 改名成 .pdf
    p.write_bytes(b"PK\x03\x04" + b"x" * 32)   # 实际是 zip/xlsx 头
    with pytest.raises(Exception) as e:
        _guard_pdf_target(str(p))
    assert "%PDF-" in str(e.value), f"拒绝原因应指出头部不是 PDF：{e.value}"
    assert p.exists() and p.read_bytes().startswith(b"PK"), "用户的文件绝不能被删"


def test_guard_allows_empty_stale_file(tmp_path):
    """上一次导出失败留下的 0 字节残壳应放行（可安全覆盖）。"""
    p = tmp_path / "空壳.pdf"
    p.write_bytes(b"")
    _guard_pdf_target(str(p))          # 不得抛
    assert p.exists() and p.stat().st_size == 0, "放行不得改动 0 字节残壳"


def test_guard_allows_missing_path(tmp_path):
    """目标还不存在（首次导出）应放行。"""
    _guard_pdf_target(str(tmp_path / "新文件.pdf"))
    assert not (tmp_path / "新文件.pdf").exists(), "放行「不存在」不得顺手创建文件"


# --------------------------------------------------------------------------- #
# _find_new_pdf：两阶段查找 + 不误移
# --------------------------------------------------------------------------- #
def test_find_new_pdf_in_target_dir_without_name_gate(tmp_path):
    """阶段1：目标目录内的新 PDF 直接命中（不加文件名限制，保持既有行为）。"""
    t0 = time.time()
    old = tmp_path / "旧的.pdf"
    old.write_bytes(b"%PDF-old")
    os.utime(old, (t0 - 100, t0 - 100))
    time.sleep(0.05)
    new = tmp_path / "随便起的名.pdf"          # 名字与目标无关，但同目录
    new.write_bytes(b"%PDF-1.7\n" + b"x" * 100)
    target = tmp_path / "目标名.pdf"
    found = _find_new_pdf(t0, str(target))
    assert found == str(new), f"阶段1 应命中目标目录内新 PDF，实得 {found}"


def test_find_new_pdf_ignores_older_and_empty(tmp_path):
    """早于 start_time 的、以及空文件，都不得被采纳。"""
    t0 = time.time()
    stale = tmp_path / "过期.pdf"
    stale.write_bytes(b"%PDF-1.7")
    os.utime(stale, (t0 - 50, t0 - 50))
    empty = tmp_path / "空.pdf"
    empty.write_bytes(b"")
    target = tmp_path / "目标.pdf"
    assert _find_new_pdf(t0, str(target)) is None, \
        "过期 PDF 与空文件都不该被当成导出产物"


def test_find_new_pdf_returns_none_when_nothing_new(tmp_path):
    assert _find_new_pdf(time.time(), str(tmp_path / "x.pdf")) is None


def test_find_new_pdf_does_not_touch_user_files_in_broad_dirs(tmp_path, monkeypatch):
    """★ 宽泛目录里的**不相关**新 PDF 不得被采纳（这正是原事故形态）。"""
    t0 = time.time()
    # 伪造成"宽泛目录"，只放一个用户自己的 PDF
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    victim = desktop / "用户下载的资料.pdf"
    victim.write_bytes(b"%PDF-1.7\n" + b"x" * 200)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(desktop))
    # 目标目录另置且无新文件
    outdir = tmp_path / "out"
    outdir.mkdir()
    target = outdir / "日报表.pdf"
    found = _find_new_pdf(t0, str(target))
    assert found is None, f"不相关的用户 PDF 被采纳了：{found}"
    assert victim.exists(), "用户的 PDF 被动过（哪怕只是被选为候选也不该发生）"


import pytest  # noqa: E402  （放在末尾只为让上面用例区保持纯净）


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys
    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
