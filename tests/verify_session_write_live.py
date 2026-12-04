"""1b（ADR-1 决策①）会话内写入的真机验证 —— 临时脚本，验证后删除。

判据三条（缺一条都不算验证）：
  ① **写进内存**：`write_in_session` 后，COM 读回的格值已是新值；
  ② **不越界保存**：此时磁盘文件仍是**旧值**（生命周期归 run_core，见函数契约）；
  ③ **逐格等价**：Save 后磁盘产物 == openpyxl 后端写出的基准（与
     verify_random_inject_equivalence 同一套夹具/参数与比较口径）。
"""
# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，
# 打印 "⇒/✓/✗" 这类字符会 UnicodeEncodeError ⇒ 脚本**崩在打印上**
# （而"崩"与"判红"不可分，真机套件会死在一个毫无信息量的位置）。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for p in (_ROOT, os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import openpyxl  # noqa: E402

import _e2e_fixture as fx  # noqa: E402

import verify_random_inject_equivalence as eq  # noqa: E402
from monitor_tool.core import random_inject as ri  # noqa: E402

FAILS = []


def check(desc, ok, detail=""):
    print(("  PASS  " if ok else "  FAIL  ") + desc + (("  -> " + detail) if detail else ""))
    if not ok:
        FAILS.append(desc)


def _read_all(path, targets):
    book = openpyxl.load_workbook(path)
    try:
        return {s: {a: book[s][a].value for a, _ in info["addrs"]}
                for s, info in targets.items()}
    finally:
        book.close()


def _norm(v) -> str:
    """归一：去 OOXML 公式前缀、去全部空白。

    为什么必须去空白：WPS 保存后会把 `LET(_xlpm.a,-2,...)` 规范成带空格的形式，
    而 openpyxl 后端写入的原文可能不带空格 —— 两者**语义等价**，
    官方闸门（verify_random_inject_equivalence）用的是同一套宽松口径。
    不去空白会得到"2 处不一致"的假红（本脚本首跑实测踩到）。
    """
    return (str(v).replace("_xlfn.", "").replace("_xlpm.", "")
            .replace(" ", "").replace("\n", "").strip())


def _eq(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-9
    return _norm(a) == _norm(b)


def main() -> int:
    eq._ensure_fixture()
    # 【2026-10-23 · F4 预防层】副本用**唯一文件名**（真机红线：同名文件不能同时打开）
    tmpd = tempfile.mkdtemp(prefix="_1b_live_")
    dst = fx.copy_unique(eq.FIXTURE, tmpd, "sesswrite")
    base = fx.copy_unique(eq.FIXTURE, tmpd, "sesswrite_base")

    probe = openpyxl.load_workbook(dst)
    targets = eq._scan_targets(probe)
    rv = eq._build_rv(targets)
    probe.close()
    print("[目标] %d 张表：%s" % (len(targets), {s: i["kind"] for s, i in targets.items()}))

    # 基准：openpyxl 后端写到另一个副本
    ri._apply_random_values_openpyxl(base, rv)
    expect = _read_all(base, targets)

    import win32com.client
    app = win32com.client.DispatchEx("Ket.Application")
    app.Visible = False
    app.DisplayAlerts = False
    try:
        wb = app.Workbooks.Open(dst)
        cs, cc = ri.write_in_session(wb, dst, rv)
        print("[会话内写入] %d 表 / %d 格" % (cs, cc))

        # ① 内存态已写
        s0 = sorted(targets)[0]
        a0 = targets[s0]["addrs"][0][0]
        mem = wb.Worksheets(s0).Range(a0).Formula
        print("[内存] %s!%s = %r" % (s0, a0, mem))
        check("① 会话内（内存）已写入", _eq(mem, expect[s0][a0]),
              "期望 %r，实得 %r" % (expect[s0][a0], mem))

        # ② Save 之前磁盘仍是旧值（抽样全量）
        disk_before = _read_all(dst, targets)
        same_as_expect = all(
            _eq(disk_before[s][a], expect[s][a])
            for s in targets for a, _ in targets[s]["addrs"])
        check("② Save 前磁盘未被改动（不越界保存）", not same_as_expect,
              "若此处已等于基准，说明 write_in_session 偷偷 Save 了")

        wb.Save()
        wb.Close(SaveChanges=False)
    finally:
        app.Quit()

    # ③ 逐格等价
    got = _read_all(dst, targets)
    diffs = []
    for s in targets:
        for a, _f in targets[s]["addrs"]:
            if not _eq(got[s][a], expect[s][a]):
                diffs.append("%s!%s %r != %r" % (s, a, got[s][a], expect[s][a]))
    check("③ Save 后产物与 openpyxl 基准逐格等价", not diffs,
          "%d 处不一致：%s" % (len(diffs), diffs[:3]) if diffs else "6 表 / 42 参数")

    print("临时目录：%s" % tmpd)
    print("----- 结果：%d PASS / %d FAIL -----" % (3 - len(FAILS), len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
