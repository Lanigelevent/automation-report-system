"""``run_core._round_pdf_name`` 的特征化测试（2026-10-15 第七批，TODO B5-1）。

背景
----
第七批动手前先量了覆盖率（不是猜）：``run_core._run_rounds`` 190 行 / cc 34，
**覆盖率仅 45%**（对照：``parser.parse_uploaded`` 拆分前是 93%）。45% 远达不到
``parse_uploaded`` 当初的拆分门槛，而该函数主体是 **WPS COM 编排**，覆盖它要伪造
整套 WPS COM 面 —— 与真 WPS 不一致的假 COM 只会给出**虚假的安全感**。

故本批采取"**能测的先下沉**"：把 COM 编排里那段**纯字符串逻辑**（逐轮 PDF 文件名）
提为独立纯函数，用本文直接断言。COM 编排本身保持不动。

为什么这段值得单测
------------------
文件名里直接拼**宏返回的日期字符串**，而该字符串源自**用户单元格**。不做白名单校验，
含 ``\\`` / ``..`` 的值就能让文件写到非预期目录（轻则写盘失败、重则静默跳过整轮）。
这是**安全相关判据**，不该只靠"E2E 没出事"来担保。

判别力（实测：把白名单校验去掉后复跑本文件）
--------------------------------------------
``_round_pdf_name`` 改成无条件拼日期 → ``test_round_pdf_name_rejects_path_traversal`` 红。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
for _p in (_PARENT, os.path.join(_PARENT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core.run_core import _round_pdf_name  # noqa: E402


def test_round_pdf_name_uses_date_when_valid():
    name, ok = _round_pdf_name(r"C:/out/日报.pdf", r"C:/in/日报.xlsm", "2026-09-01", 3)
    assert name == "C:/out/日报_2026-09-01.pdf", name
    assert ok is True


def test_round_pdf_name_normalizes_extension():
    """🔴 用户填了非 .pdf 路径 → **强制归一为 .pdf**（否则被后端 ``_guard_pdf_target``
    拒掉 → 好结果是报错、坏结果是整轮静默跳过）。"""
    for given in ("C:/out/x.PDF", "C:/out/x.pdf", "C:/out/x.txt", "C:/out/x"):
        name, ok = _round_pdf_name(given, r"C:/in/日报.xlsm", "2026-09-01", 2)
        assert name.lower().endswith(".pdf"), f"{given} 未归一：{name}"
        assert ok is True
    # 大写扩展名只保证后缀是 .pdf，不强行改写大小写
    assert _round_pdf_name("C:/out/x.PDF", r"C:/in/a.xlsm", "2026-09-01", 1)[0].endswith(".PDF")


def test_round_pdf_name_falls_back_to_round_number_without_date():
    """没有日期 / 日期格式非法 → 退化为 ``_第N轮``（数据追加不受影响，仅文件名不带日期）。"""
    for bad in (None, "", "   ", "abc", "20260901", "26-09-01", "2026/9/1/1"):
        name, ok = _round_pdf_name(r"C:/out/x.pdf", r"C:/in/a.xlsm", bad, 4)
        assert ok is False, f"{bad!r} 被判为合法日期：{name}"
        assert name.endswith("_第4轮.pdf"), (bad, name)


def test_round_pdf_name_accepts_looser_date_formats():
    """⚠ 实测：白名单是**格式**校验而非**合法性**校验，形态比 YYYY-MM-DD 宽。

    ``_DATE_RE = (\\d{4})[-/.年](\\d{1,2})[-/.月](\\d{1,2})日?`` —— 分隔符可以是
    ``- / . 年 月 日``，月日允许 1 位。所以 ``2026/9/1``、``2026.9.1``、``2026-9-1``
    都会被判为合法日期并拼进文件名。

    这是**有意**的：该串只当文件名片段用，不参与日期计算，且 ``/`` 在 Windows
    文件名里合法。**但它不是"合法日期"校验** —— ``2026-13-45`` 同样通过
    （见 test_date_whitelist_is_format_only_not_validity）。别把它当日期解析器用。
    """
    for d in ("2026-09-01", "2026/9/1", "2026.9.1", "2026-9-1"):
        name, ok = _round_pdf_name(r"C:/out/x.pdf", r"C:/in/a.xlsm", d, 1)
        assert ok is True, f"{d!r} 应被判为合法格式：{name}"
        assert name == "C:/out/x_%s.pdf" % d, name


def test_date_whitelist_is_format_only_not_validity():
    """⚠ 实测：``2026-13-45``（13 月 45 日）**能通过**白名单。

    记在这里是为了防止后人对该函数做出错误假设：它防的是**路径注入**
    （``\\`` / 多个 ``/`` / ``..``），**不**防"日期本身荒谬"。
    真要校验日期，得另加 ``datetime.date`` 构造（当前不需要——该串只做文件名用）。
    """
    name, ok = _round_pdf_name(r"C:/out/x.pdf", r"C:/in/a.xlsm", "2026-13-45", 1)
    assert ok is True, f"实测：13 月 45 日也通过格式白名单，得到 {name}"
    assert name == "C:/out/x_2026-13-45.pdf", name


def test_round_pdf_name_rejects_path_traversal():
    """🔴 **安全判据**：宏返回的日期串直接拼进文件名，必须做白名单校验。

    日期清单来自用户单元格，宏把该字符串原样返回。白名单挡的是**路径注入**：
    含 ``\\`` / 多个分隔符 / ``..`` 的值必须退化命名，否则能在非预期目录产生文件。
    """
    hostile = [
        "../../evil",
        "..\\..\\evil",
        "/etc/passwd",
        "C:\\Windows\\evil",
        "2026-09-01/../../x",
        "2026-09-01\x00evil",
        "20260901",
        "a" * 300,
        "2026-09-01..",
        "..\\",
    ]
    for h in hostile:
        name, ok = _round_pdf_name(r"C:/out/x.pdf", r"C:/in/a.xlsm", h, 9)
        assert ok is False, f"危险日期串 {h!r} 被判为合法日期（会拼进文件名）：{name}"
        assert "第9轮" in name, f"未退化命名：{name}"
        # 目录部分原样保留 —— 证明没有把 h 拼进去
        assert name.startswith("C:/out/") and name.endswith(".pdf"), name


def test_round_pdf_name_strips_surrounding_whitespace_when_valid():
    """合法日期带首尾空白 → strip 后仍算合法（与原实现一致）。"""
    name, ok = _round_pdf_name(r"C:/out/x.pdf", r"C:/in/a.xlsm", " 2026-09-01 ", 1)
    assert ok is True, name
    assert name == "C:/out/x_2026-09-01.pdf", name


def test_round_pdf_name_falls_back_to_daily_path_when_no_pdf_path():
    """未给 pdf_path → 由日报表工作簿路径派生（去原扩展名 + .pdf）。"""
    name, ok = _round_pdf_name("", r"C:/in/日报表.xlsm", "2026-09-02", 1)
    assert name == "C:/in/日报表_2026-09-02.pdf", name
    assert ok is True


def test_round_pdf_name_is_pure_no_side_effects():
    """纯函数：不碰磁盘、不读环境、不改入参（同输入必得同输出）。"""
    a = _round_pdf_name(r"C:/out/x.pdf", r"C:/in/a.xlsm", "2026-09-01", 1)
    b = _round_pdf_name(r"C:/out/x.pdf", r"C:/in/a.xlsm", "2026-09-01", 1)
    assert a == b
    # 不依赖 cwd：换目录后结果不变（隐式相对路径会是典型破绽）
    old = os.getcwd()
    try:
        os.chdir(os.path.dirname(_PARENT) or os.sep)
        assert _round_pdf_name(r"C:/out/x.pdf", r"C:/in/a.xlsm", "2026-09-01", 1) == a
    finally:
        os.chdir(old)


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
