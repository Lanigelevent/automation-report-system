# -*- coding: utf-8 -*-
"""PDF 导出目标守卫（2026-09-02 全检 P1-6）。

背景：`export_pdf_via_wps_ui` / `export_pdf_via_com` 的第一步都是
`if os.path.exists(pdf_path): os.remove(pdf_path)`——**无条件删除**。
而 pdf_path 可以来自保存对话框，用户一旦误选 `重要报告.docx`，导出尚未开始
该文件就已被删除，且不可恢复。

两道校验（缺一不可）：
  · 扩展名必须是 `.pdf`（拦住误选）；
  · 已存在时文件头必须是 `%PDF-`（拦住"改名冒充 PDF"的用户文档——扩展名能改，魔数改不了）。

本测试同时钉死「防过度收紧」：合法的旧 PDF **必须**仍可覆盖，否则每次重跑都会
莫名失败，用户会绕过这个守卫（守卫被绕过 = 等于没有）。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：**有 `test_*` 函数、却一条 `assert` 都没有**。
实测该形态在 pytest 路径上是**恒真**的 —— 往 `_guard_pdf_target` 注入
「跳过魔数校验」的真实缺陷后，`pytest` 仍报 **6 passed**（脚本入口与主门禁会红，
因为它们读 `counts()`；只有 pytest 路径没牙）。故迁移的核心是把每条 `_ok/_bad`
变成**真的 assert**，让 pytest 路径也具备牙齿。

* 7 条描述**逐一保留**（原 11 次 `_ok/_bad` 调用，同一描述出现在互斥分支的合并为一条）。
* ⚠ **描述纪律（本项目已连踩三次）**：assert 的 msg 必须与原描述**逐字一致**，
  **不得追加细节后缀** —— 追加会让保真比对判「新增 + 丢失」。
  失败细节一律放进**局部变量**，由 pytest 在断言输出里展示。
* 原 `_expect_refuse` 把「已拒绝 / 拒绝但文件已被删 / 抛了非 RuntimeError / 未拒绝」
  四种结局汇成同一描述。迁移后**描述仍归调用点**（`_probe_refuse` 只返回探测结果、
  不自行断言），因此每个调用点都有字面量描述可保真；原「已拒绝：<detail>」的动态
  描述退化为局部变量 `detail`，信息不丢。

运行：
  py -3 tests/test_pdf_target_guard.py            # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_pdf_target_guard.py -q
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


def _probe_refuse(path, must_keep=True):
    """探测 `_guard_pdf_target` 的结局，**不自行断言**（描述归调用点的字面量）。

    返回 (refused, detail, kept)：
      refused ∈ {True, False, "wrong-exc"}；kept = 目标文件仍在（且非 0 字节）
    """
    from monitor_tool.wps.wps_pdf import _guard_pdf_target
    try:
        _guard_pdf_target(path)
    except RuntimeError as e:
        detail = str(e).splitlines()[0][:40]
        kept = (not must_keep) or bool(
            path and os.path.exists(path) and os.path.getsize(path) > 0)
        return True, detail, kept
    except Exception as e:  # noqa: BLE001
        return "wrong-exc", repr(e), False
    return False, "未抛异常", False


def test_refuse_non_pdf_extension():
    """误选 .docx：必须拒绝删除（拒绝≠删除，文件必须还在）。"""
    tmp = tempfile.mkdtemp(prefix="_pdfg_")
    try:
        p = os.path.join(tmp, "重要报告.docx")
        with Path(p).open("wb") as f:
            f.write(b"PK\x03\x04" + b"X" * 500)     # xlsx/docx 实为 zip 包
        refused, detail, kept = _probe_refuse(p)
        assert refused is True, "拒绝非 .pdf 扩展名"
        assert kept, "拒绝非 .pdf 扩展名"           # 局部变量 detail 已拒绝原因
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_refuse_fake_pdf_by_magic():
    """.pdf 后缀但内容不是 PDF（改名冒充）：魔数校验必须拦住。"""
    tmp = tempfile.mkdtemp(prefix="_pdfg_")
    try:
        p = os.path.join(tmp, "汇总表.pdf")
        with Path(p).open("wb") as f:
            f.write(b"PK\x03\x04" + b"X" * 500)     # 实为 xlsm 改名
        refused, detail, kept = _probe_refuse(p)
        assert refused is True, "拒绝伪造 PDF（魔数不符）"
        assert kept, "拒绝伪造 PDF（魔数不符）"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_allow_real_pdf_overwrite():
    """防过度收紧：真正的旧 PDF 必须允许覆盖（否则每次重跑都失败）。"""
    from monitor_tool.wps.wps_pdf import _guard_pdf_target
    tmp = tempfile.mkdtemp(prefix="_pdfg_")
    try:
        p = os.path.join(tmp, "old.pdf")
        with Path(p).open("wb") as f:
            f.write(b"%PDF-1.7\n" + b"X" * 200)
        refused = None
        try:
            _guard_pdf_target(p)
        except Exception as e:  # noqa: BLE001
            refused = e
        assert refused is None, "合法旧 PDF 允许覆盖"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_allow_missing_and_empty():
    """目标不存在 / 是上次失败留下的 0 字节残壳：都应放行。"""
    from monitor_tool.wps.wps_pdf import _guard_pdf_target
    tmp = tempfile.mkdtemp(prefix="_pdfg_")
    try:
        missing = os.path.join(tmp, "nope.pdf")
        empty = os.path.join(tmp, "empty.pdf")
        Path(empty).open("wb").close()
        refused = None
        try:
            _guard_pdf_target(missing)
            _guard_pdf_target(empty)
        except Exception as e:  # noqa: BLE001
            refused = e
        assert refused is None, "目标不存在 / 0 字节残壳均放行"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_refuse_empty_path():
    refused, detail, _kept = _probe_refuse("", must_keep=False)
    assert refused is True, "空路径被拒绝"


def test_export_entry_calls_guard():
    """集成：走 export_pdf_via_com 入口，误选 .docx 必须在**任何删除动作之前**被拒。

    用假 wb_target（Activate 是空实现、ExportAsFixedFormat 会抛）验证守卫先于 COM 执行。
    """
    # 【2026-09-16 结构整理】wps_pdf 已归入 monitor_tool/wps/ 子包。
    from monitor_tool.wps import wps_pdf
    tmp = tempfile.mkdtemp(prefix="_pdfg_")
    try:
        p = os.path.join(tmp, "重要报告.docx")
        with Path(p).open("wb") as f:
            f.write(b"PK\x03\x04" + b"X" * 500)

        class _FakeWB(object):
            def Activate(self):
                pass

            def ExportAsFixedFormat(self, *a):
                raise AssertionError("守卫失效：不该走到 COM 导出")

        raised = None
        try:
            wps_pdf.export_pdf_via_com(None, 0, set(), p, _FakeWB())
        except AssertionError:
            raised = "reached-com"       # 守卫失效，已进入 COM 导出
        except RuntimeError:
            raised = "refused"
        except Exception:  # noqa: BLE001
            raised = "other"

        assert raised == "refused", "导出入口在删除前拒绝"
        assert os.path.exists(p), "误选文件未被删除"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------------------
# 判据补齐（§468）：导出后"找新 PDF"这一段的搜捕规则
#
# 为什么重要：`_find_new_pdf` 找到的路径会被**移到**用户指定的目标名。
# 找错（把无关 PDF 当成果）⇒ 用户文件被改名/搬走；找不到 ⇒ 报导出失败。
# 这一段的判据此前只有"能导出成功"这一条正向路径，边界与否定面全空。
# ---------------------------------------------------------------------------
import pytest  # noqa: E402

import monitor_tool.wps.wps_pdf as wp  # noqa: E402


def _write(path, data=b"%PDF-1.4 test"):
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


def test_is_valid_pdf_accepts_exactly_five_byte_header(tmp_path):
    """5 字节的 `%PDF-` 也算合法（判据是 `< 5` 不是 `<= 5`）。

    ⚠ `getsize(path) < 5` 写成 `<= 5` ⇒ 恰好 5 字节的最小合法头被判非法。
      现实里这对应"WPS 正在写、刚写出魔数"的那一刻；判错会让上层把它当坏文件
      继续等待，多等一个超时周期（真机上表现为导出偶发慢 6 秒）。
    """
    assert wp._is_valid_pdf(_write(tmp_path / "tiny.pdf", b"%PDF-")) is True
    assert wp._is_valid_pdf(_write(tmp_path / "notpdf.pdf", b"hello")) is False
    assert wp._is_valid_pdf(str(tmp_path / "missing.pdf")) is False


def test_pdf_name_related_matches_by_stem_and_containment():
    """文件名相关性：去日期后缀后**相等或一方包含另一方**才算相关。

    ⚠ 四个方向各自都会造成误移/误拒：
      · `a in b` / `b in a` 写成 `not in` ⇒ 任何无关 PDF 都被判"相关"⇒ 用户下载的
        别的 PDF 被移动走；`or` 写成 `and` ⇒ 互含关系（"监测表.pdf" vs "监测表-完整.pdf"）
        被拒 ⇒ 明明找得到却报导出失败；`not a or not b` 写成 `and` ⇒ 任一方为空即放行。
    """
    assert wp._pdf_name_related("监测表_2026.10.22.pdf", "监测表.pdf") is True, "日期后缀必须剥掉"
    assert wp._pdf_name_related("监测表.pdf", "监测表-完整.pdf") is True, "一方包含另一方算相关"
    assert wp._pdf_name_related("监测表-完整.pdf", "监测表.pdf") is True, "反向包含也算相关"
    assert wp._pdf_name_related("发票.pdf", "监测表.pdf") is False, "无关文件绝不采纳"
    assert wp._pdf_name_related("", "监测表.pdf") is False, "候选名为空 ⇒ 不相关"
    assert wp._pdf_name_related("监测表.pdf", "") is False, "目标名为空 ⇒ 不相关"


def test_scan_dir_only_counts_pdf_with_content_after_start(tmp_path):
    """单目录扫描：只要 `.pdf`、只有**晚于** start 且**非空**的才参与。

    ⚠ 三处判据的方向：`endswith(".pdf")` 的 `not` 被删 ⇒ 反而跳过 PDF 收别人；
      `mtime > newest_time` 写成 `<` ⇒ 只挑比 start 更旧的；`getsize > 0` 的
      `and` 写成 `or` ⇒ **空壳 PDF**（上次导出残留）被当成新成果。
    """
    start = 1_700_000_000.0
    old = _write(tmp_path / "old.pdf")
    os.utime(old, (start - 100, start - 100))
    empty = _write(tmp_path / "empty.pdf", b"")
    os.utime(empty, (start + 100, start + 100))
    fresh = _write(tmp_path / "fresh.pdf")
    os.utime(fresh, (start + 200, start + 200))
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")

    assert wp._scan_dir_for_new_pdf(str(tmp_path), start) == fresh
    assert wp._scan_dir_for_new_pdf(str(tmp_path), start + 500) is None, "没有更新的文件 ⇒ None"


def test_scan_dir_applies_name_filter_only_when_asked(tmp_path):
    """给了 `must_match` 就只采纳**相关**文件；没给则不限。

    ⚠ `if must_match and not _pdf_name_related(...)`：`and` 写成 `or` ⇒ 给了过滤器
      反而把所有相关文件跳掉（恒 None）；`not` 被删 ⇒ 过滤器方向反转（只收无关文件）。
    """
    start = 1_700_000_000.0
    hit = _write(tmp_path / "监测表.pdf")
    miss = _write(tmp_path / "发票.pdf")
    os.utime(hit, (start + 10, start + 10))
    os.utime(miss, (start + 20, start + 20))

    assert wp._scan_dir_for_new_pdf(str(tmp_path), start, "监测表.pdf") == hit
    assert wp._scan_dir_for_new_pdf(str(tmp_path), start) == miss, "不限文件名时取最新"


def test_find_new_pdf_stage2_requires_related_and_valid(tmp_path, monkeypatch):
    """阶段1 空壳不算命中 ⇒ 走阶段2；阶段2 只收**相关且合法**的 PDF。

    ⚠ 判错后果分别是：`if found and _is_valid_pdf(found)` 的 `and` 写成 `or`
      ⇒ 空壳被当成果返回；`not os.path.isdir(directory)` 的 `not` 被删 ⇒ 跳过真实存在的
      目录（阶段2 形同关闭）；`abspath == target_dir` 写成 `!=` ⇒ 把目标目录也当"别的目录"
      反复扫；阶段2 同理。
    """
    target = tmp_path / "out"
    target.mkdir()
    _write(target / "监测表.pdf", b"")            # 空壳：阶段1 必然判非法
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    good = _write(desktop / "监测表_2026.10.22.pdf")
    unrelated = _write(desktop / "发票.pdf")

    monkeypatch.setattr(os.path, "expanduser",
                        lambda p: str(desktop) if p.endswith(("Desktop", "Documents", "Downloads")) else p)
    got = wp._find_new_pdf(1_700_000_000.0, str(target / "监测表.pdf"))
    assert got == good, "阶段2 应采纳**相关**的那个（实际 %r）" % (got,)

    # 桌面只有无关 PDF ⇒ 必须返回 None（绝不误移用户文件）
    os.remove(good)
    os.remove(unrelated)
    os.utime(str(target / "监测表.pdf"), (1_700_000_100, 1_700_000_100))
    assert wp._find_new_pdf(1_700_000_000.0, str(target / "监测表.pdf")) is None


def test_wait_pdf_stable_requires_valid_file(tmp_path, monkeypatch):
    """"大小稳定"≠"可用"：稳定之后仍必须过有效性判据；超时一律 False。

    ⚠ 这条守的是 `_wait_pdf_stable` 的收尾语义：稳定两轮就返回
      `_is_valid_pdf(path)`（不是 `True`）。否则"写了一半就卡住"的坏文件会被当完成，
      后续 PDF 校验/合并拿到的是残文件。
    """
    clock = {"t": 0.0}

    def fake_time():
        clock["t"] += 1.0
        return clock["t"]

    monkeypatch.setattr(wp.time, "time", fake_time)
    monkeypatch.setattr(wp, "_ssleep", lambda s: None)

    good = _write(tmp_path / "ok.pdf")
    assert wp._wait_pdf_stable(good, timeout=30) is True

    bad = tmp_path / "bad.pdf"
    bad.write_text("not a pdf", encoding="utf-8")
    clock["t"] = 0.0
    assert wp._wait_pdf_stable(str(bad), timeout=30) is False

    # 超时：deadline = 0 + 6，之后时钟直接跳到 1000（第一次取值算 deadline，其余都超时）
    seq = iter([0.0] + [1000.0] * 20)
    monkeypatch.setattr(wp.time, "time", lambda: next(seq))
    assert wp._wait_pdf_stable(good, timeout=6) is False, "超时就是没验成"
