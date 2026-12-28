# -*- coding: utf-8 -*-
"""真机 WPS：每表参数（新增列取值）**COM 写回**端到端闸门。

补的是一个**其它闸门都覆盖不到**的集成面：

    engine._run_com 的第一步 —— 在跑宏**之前**把用户在界面上确认的每表参数写回汇总表。

为什么必须单独有它（2026-09-18 的实情）：
  · 写回默认走 **WPS COM**（`com_random_write`，原生保全、不销毁 OOXML 部件）；
  · 但项目里**所有自动流程**验的都是 `MONITOR_RANDOM_BACKEND=openpyxl` 回退后端
    （发布说明里已如实标注"真机 COM 写回路径未在自动流程中实跑"）。
  · 两个后端**产物逐格等价**已有专门套件证明（`verify_random_inject_equivalence.py`），
    但"等价"≠"COM 这条真的能跑通" —— 缺的正是本闸门。

⚠ 为什么在**副本**上做：写回是对汇总表**原地写盘**（与桌面版同口径）。
源模板是用户资产，绝不拿它做验证。

判据（含反假绿）：
  D1 前置：真机 WPS 可用（`Ket.Application` 能 Dispatch 且有 `Workbooks`）——不满足则直接退出
  D2 基线可读，且**基线值与待写入值不同**（否则"写成功"是恒真断言，判绿也说明不了任何事）
  D3 写回返回的 (表数, 处数) > 0，且与"实际发生变化的单元格"一致
  D4 用 openpyxl **独立通道**重读，确认新值真的落盘
  D5 **宏未被破坏**（COM 原生保全的意义所在：zip 里 bin 部件仍在）
  D6 不存在的表名 → 0 张 0 处，且文件 sha256 **不变**（不往模板里写垃圾）
  D7 无遗留 WPS 实例（进程数回到基线，不给后续真机套件留孤儿）

用法
----
  PYTHONPATH= py -3 tools/_verify_random_com.py
  # 保留受测副本以便复查（默认跑完即删）
  PYTHONPATH= py -3 tools/_verify_random_com.py --keep

退出码：0 = 全过；1 = 有 FAIL；2 = 前置不满足（无 WPS / 无源模板）。
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC = os.path.join(_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

TEMPLATE_SRC = os.path.join(_ROOT, "data", "汇总表.xlsm")

PASS, FAIL, DETAIL = 0, 0, []


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s  -> %s" % (desc, detail))
        DETAIL.append("%s -> %s" % (desc, detail))


def _wps_count() -> int:
    """当前 wps/et 进程数（用于确认没留孤儿）。"""
    try:
        out = subprocess.run(["tasklist"], capture_output=True, text=True,
                             errors="replace", timeout=20).stdout or ""
    except Exception:                                            # noqa: BLE001
        return -1
    n = 0
    for line in out.splitlines():
        low = line.lower()
        if low.startswith("wps.exe") or low.startswith("et.exe"):
            n += 1
    return n


def _sha(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _read_params(path: str):
    import openpyxl

    from monitor_tool.core.random_inject import _read_random_values
    wb = openpyxl.load_workbook(path)
    try:
        return _read_random_values(wb)
    finally:
        wb.close()


def _zip_entries(path: str):
    import zipfile
    with zipfile.ZipFile(path) as z:
        return set(z.namelist())


def _zip_text(path: str, entry: str) -> str:
    """取压缩包内某条目的文本（WPS 的 JSA 宏容器是 XML 转义文本）。"""
    import zipfile
    with zipfile.ZipFile(path) as z:
        return z.read(entry).decode("utf-8", "replace")


def _xml_ok(text: str) -> bool:
    """容器是否仍能解析为 XML（判"有没有被写坏"，不判"字节有没有变"）。

    XXE 收口（2026-10-27 §125 轮）：宏容器 XML 来自**客户文件**（不可信输入）
    ⇒ 经 ``monitor_tool.utils.xmlguard`` 收口（拒 DTD/实体声明 + 限长）后才进
    解析器；解析用 ``XMLParser.feed``（等价 ``fromstring`` 的逐段喂入），
    收口判 ``None`` ⇒ 按"解析失败"处理（本函数本就是布尔判定）。
    """
    import xml.etree.ElementTree as ET

    from monitor_tool.utils.xmlguard import dtd_safe_bytes
    data = dtd_safe_bytes(text)
    if data is None:
        return False
    # 已先过 xmlguard.dtd_safe_bytes（拒 DTD/实体 + 限长）才进解析器 ⇒ 行级豁免
    parser = ET.XMLParser()  # nosec B314
    try:
        parser.feed(data)  # mimosa-ignore xxe 已过 xmlguard 收口（拒 DTD/实体 + 限长）
        parser.close()
        return True
    except Exception:                                            # noqa: BLE001
        return False


def _macro_names(text: str) -> list:
    """从宏容器文本里提取**宏入口名**。

    不写死名字：从容器自身提取——
      · JSA 模块名（`name="Module1"` 这类）；
      · 源码里出现的 `function <名>()` 定义（这才是"能不能被调用"的判据）。
    """
    import re
    names = set(re.findall(r'name="(Module\d+)"', text))
    names |= set(re.findall(r"function\s+([A-Za-z_一-鿿][\w一-鿿]*)\s*\(", text))
    return sorted(names)


def _blank_macro(entry: str, path: str) -> None:
    """把副本里的宏容器替换成垃圾（供判别力自检用，只动副本）。"""
    import zipfile
    tmp = path + ".tmp"
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == entry:
                data = b"<document><broken"
            zout.writestr(it, data)
    os.replace(tmp, path)


def main(argv=None) -> int:
    global PASS, FAIL
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="保留受测副本")
    args = ap.parse_args(argv)

    print("===== 每表参数 · 真机 WPS COM 写回闸门 =====")

    # ---- D1 前置：真机 WPS 可用 ----
    try:
        import win32com.client  # noqa: F401

        from monitor_tool.core.com_support import ensure_late_binding
        ensure_late_binding()
        import win32com.client as _wc
        _probe = _wc.Dispatch("Ket.Application")
        ok = hasattr(_probe, "Workbooks")
        try:
            _probe.Quit()
        except Exception:                                        # noqa: BLE001
            pass
        check("D1 前置：真机 WPS 表格可用（Ket.Application 可 Dispatch 且有 Workbooks）",
              ok, "Dispatch 成功但缺 Workbooks 属性（可能派发到了文字组件）")
        if not ok:
            return 2
    except Exception as exc:                                     # noqa: BLE001
        check("D1 前置：真机 WPS 表格可用", False, str(exc)[:160])
        print("  → 无 WPS 环境，本闸门无意义，直接退出（未跑任何写入）")
        return 2

    if not os.path.isfile(TEMPLATE_SRC):
        check("D1 前置：源模板存在", False, TEMPLATE_SRC)
        return 2

    before_wps = _wps_count()
    tmp = tempfile.mkdtemp(prefix="randcom_")
    dst = os.path.join(tmp, "受测副本.xlsm")
    shutil.copy2(TEMPLATE_SRC, dst)
    print("  受测副本：%s" % dst)
    src_sha, baseline = _sha(TEMPLATE_SRC), _read_params(TEMPLATE_SRC)
    orig_entries = _zip_entries(dst)

    try:
        # ---- D2 基线可读，且与待写入值不同 ----
        sheets = list(baseline.keys())
        check("D2 基线可读且至少有一张带参数的表", bool(sheets), "baseline=%r" % baseline)
        if not sheets:
            return 2
        sheet = sheets[0]
        # 取一个"与原值明确不同"的目标区间：原值中位数 ±(10, 20)
        vals = [v for v in baseline[sheet].values() if isinstance(v, (int, float))]
        mid = (max(vals) + min(vals)) / 2 if vals else 0.0
        target = {"min": mid - 10.0, "max": mid + 20.0}
        if set(baseline[sheet]) >= {"min", "max"}:
            target = {"min": float(min(vals) - 10.0), "max": float(max(vals) + 20.0)}
        same = all(abs(float(baseline[sheet].get(k, 1e9)) - v) < 1e-9
                   for k, v in target.items())
        check("D2 待写入值与基线不同（否则写成功也说明不了任何事）", not same,
              "baseline=%r target=%r" % (baseline[sheet], target))
        if same:
            return 1

        # ---- D3 写回（默认后端 = WPS COM）----
        from monitor_tool.core.random_inject import _RANDOM_WRITE_BACKEND, _apply_random_values
        check("D3 写回后端确为 WPS COM（本闸门要验的就是它）",
              _RANDOM_WRITE_BACKEND != "openpyxl",
              "当前后端=%s（被 MONITOR_RANDOM_BACKEND 覆盖成回退后端了）"
              % _RANDOM_WRITE_BACKEND)
        sheets_n, cells_n = _apply_random_values(dst, {sheet: target})
        check("D3 写回返回 (表数, 处数) 且均 > 0", sheets_n > 0 and cells_n > 0,
              "sheets=%s cells=%s" % (sheets_n, cells_n))

        # ---- D4 独立通道重读确认落盘 ----
        after = _read_params(dst)
        got = after.get(sheet) or {}
        ok4 = all(abs(float(got.get(k, 1e9)) - v) < 1e-9 for k, v in target.items())
        check("D4 openpyxl 独立通道重读：新值已落盘", ok4,
              "期望 %r，实得 %r" % (target, got))
        check("D4 副本文件内容确实变了（sha256）", _sha(dst) != src_sha,
              "写入后 sha256 与源文件一致，说明没落盘")

        # ---- D5 宏未被破坏（COM 原生保全的意义）----
        # 宏部件名**从源模板推导**，不写死：WPS 把 JSA 宏放在 xl/JDEData.bin，
        # 与 Excel 的 xl/vbaProject.bin 不是同一个名字（本项目 2026-09-18 实测：
        # 源模板只有 xl/JDEData.bin）。写死部件名会让判据在换模板后失效。
        new_entries = _zip_entries(dst)
        # 宏判据**不能**用"逐字节不变"：2026-09-18 对照实验实测 ——
        #   仅"用 COM 打开 + Save"、**完全不写任何参数**，xl/JDEData.bin 也会从 274384
        #   变成 291934 字节。即 WPS 保存时会**重新序列化宏容器**。
        #   所以"字节不变"换成任何 WPS 保存都会失败，等于没在测我们的写回（恒失败断言）。
        # 有意义的口径 = **宏还能不能被调用**：
        #   · 容器仍在、且仍能解析为 XML（没被写坏）；
        #   · 源模板里的**宏入口名**逐个仍在（一键合并执行 / MF_* / Module1）；
        #   · 不是被截断成空壳。
        macro_entries = sorted(n for n in orig_entries
                               if n.startswith("xl/") and n.lower().endswith(".bin"))
        check("D5 源模板确实带宏容器（否则本判据无从施加）", bool(macro_entries),
              "源模板里没有 xl/*.bin —— 请确认测的是带宏的汇总表")
        if macro_entries:
            entry = macro_entries[0]
            src_text = _zip_text(TEMPLATE_SRC, entry)
            new_text = _zip_text(dst, entry)
            check("D5 宏容器仍可解析为 XML（未损坏）", _xml_ok(new_text),
                  "解析失败，前 120 字：%r" % new_text[:120])
            # 宏入口名从**源模板自己**提取（不写死），逐个必须在写回后仍存在
            names = _macro_names(src_text)
            missing = [n for n in names if n not in new_text]
            check("D5 源模板的 %d 个宏入口名全部仍在（%s…）"
                  % (len(names), "、".join(names[:3])),
                  bool(names) and not missing,
                  "丢失：%s" % missing)
            check("D5 宏容器未被截断（长度比 ≥ 0.8）",
                  len(new_text) >= len(src_text) * 0.8,
                  "写回前 %d 字 → 写回后 %d 字" % (len(src_text), len(new_text)))
            print("  [信息] 宏容器长度 %d → %d（WPS 保存会重新序列化，属预期）"
                  % (len(src_text), len(new_text)))
            # 判别力自检：把容器写坏后，同一判据必须判红
            bad = os.path.join(os.path.dirname(dst), "_坏容器副本.xlsm")
            shutil.copy2(dst, bad)
            _blank_macro(entry, bad)
            bad_text = _zip_text(bad, entry)
            broke = (not _xml_ok(bad_text)) or bool(
                [n for n in names if n not in bad_text])
            check("D5 判别力自检：把宏容器写坏后本组判据会判红", broke,
                  "写坏后仍全部判绿 —— 说明这组判据抓不到损坏")
            os.remove(bad)
        lost = orig_entries - new_entries
        check("D5 OOXML 部件无丢失（COM 原生保全，不销毁部件）", not lost,
              "丢失 %d 项：%s" % (len(lost), sorted(lost)[:5]))

        # ---- D6 不存在的表名 → 不写垃圾 ----
        sha_before = _sha(dst)
        s0, c0 = _apply_random_values(dst, {"__不存在的表__": {"min": 1.0, "max": 2.0}})
        check("D6 不存在的表名 → 0 张 0 处", s0 == 0 and c0 == 0, "sheets=%s cells=%s" % (s0, c0))
        check("D6 且文件 sha256 不变（没往模板里写垃圾）", _sha(dst) == sha_before,
              "文件被改动了")

        # ---- D7 无遗留 WPS 实例 ----
        after_wps = _wps_count()
        check("D7 无遗留 WPS 表格实例", after_wps <= before_wps,
              "写回前 %s 个 → 写回后 %s 个（留下了孤儿实例，会拖累后续真机套件）"
              % (before_wps, after_wps))
    finally:
        if args.keep:
            print("  已保留副本：%s" % dst)
        else:
            shutil.rmtree(tmp, ignore_errors=True)

    print("-" * 62)
    print("  源模板未被改动（sha256 一致）：%s" % (_sha(TEMPLATE_SRC) == src_sha))
    if _sha(TEMPLATE_SRC) != src_sha:
        FAIL += 1
        DETAIL.append("源模板被改动了！")
        print("  FAIL  源模板被改动了 —— 这是红线")
    print("----- 结果：%d PASS / %d FAIL -----" % (PASS, FAIL))
    for d in DETAIL:
        print("  ! %s" % d)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
