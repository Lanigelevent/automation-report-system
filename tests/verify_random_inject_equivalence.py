# -*- coding: utf-8 -*-
"""随机注入 openpyxl↔COM 产物等价性 E2E 闸门（I3 硬门槛 · 前置条件 #1）。

目的
----
I3 要把随机注入的写后端从 openpyxl（zip 原地替换）迁到 WPS COM（wb.Save）。
迁移前必须证明：**同一份 random_values 输入，两条写后端对随机目标的产物逐格等价**。
本闸门即该证明，也是迁移后的回归守卫。

做法
----
1. 以 `data/fixtures/_测试基准/随机注入等价夹具.xlsm` 为夹具（含 let/block/inline 各 ≥2 表，
   由 tools/build_random_inject_fixture.py 生成；缺失时自动重建）。
2. Path A（openpyxl，生产代码）：`_apply_random_values_openpyxl(copyA, rv)` → 产出 output_A，
   抽取每张随机表的参数终态 applied_A = {sheet:{token:数值}}。
3. Path B（WPS COM，生产代码）：`com_random_write(copyB, rv)` 直接写同一 rv → 产出
   output_B，抽取 applied_B。两条路径共享 _plan_random_writes 写计划，产物应逐格等价。
4. 断言 applied_A 与 applied_B **逐参数全等**（float 容差 1e-9），且三种 kind 各 ≥2 表。

为何同输入 rv 直接两端对比（而非回放终态）：闸门验证的是「两套真实生产写后端在
相同 random_values 输入下产物等价」，比回放更贴合生产调用；参数级抽取比对能识别
WPS 对公式的归一化，避免字符串比对的假阴性。

退出码：0=ALL PASS，1=FAIL，2=环境不具备（无 WPS / pywin32）。
"""
from __future__ import annotations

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
import shutil
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SRC = os.path.join(_ROOT, "src")
for _p in (_SRC, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _e2e_fixture as fx  # noqa: E402

# 2026-09-17：绕过本机损坏/不兼容的 gen_py 早绑定缓存（否则 DispatchEx 报
# CLSIDToClassMap 缺失）。幂等；干净机器上 no-op。必须在首次 Dispatch 前执行。
from monitor_tool.core.com_support import ensure_late_binding  # noqa: E402

ensure_late_binding()

from monitor_tool.core import random_inject as ri  # noqa: E402
from monitor_tool.core.constants import _KIND_PARAMS  # noqa: E402
from monitor_tool.core.template_recog import detect_data_sheets  # noqa: E402

FIXTURE = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "随机注入等价夹具.xlsm")
BUILDER = os.path.join(_ROOT, "tools", "build_random_inject_fixture.py")
TOL = 1e-9

# ── 测试随机值（刻意不同于默认值，确保「写」真实发生；block 仍满足 _spec_values_sane）──
# 【2026-10-18 修漂移】双维度升级（constants._BLOCK_SHEET_PARAMS 增 I17/I18、
# _LET_SHEET_PARAMS 增 MaxDeviationNow）后本表未同步 ⇒ 夹具重建即暴露
# 「文件 18 token vs 请求 15 token」的失败（真实原因与写后端无关）。
# 下方 _assert_tokens_cover 把这类漂移变成就地红，加参数时先同步本表。
BLOCK_TEST = {
    "I2": 1.2, "I3": -0.9, "I4": 0.30, "I5": 1, "I6": 2, "I7": 0.5,
    "I8": 15.0, "I9": 1, "I10": 5.0, "I11": 22.0, "I12": -1, "I13": 3.0,
    "I14": 30.0, "I15": 1, "I16": 4.0,
    "I17": 32.0, "I18": 1.2,
}
LET_TEST = {"NoiseMin": -2.0, "NoiseMax": 1.0, "MaxDeviation": 25.0,
            "MaxDeviationNow": 6.0, "CorrectionStep": 0.8}
INLINE_TEST = {"min": 2.0, "max": 8.0}


def _assert_tokens_cover() -> None:
    """测试值必须逐 token 覆盖 _KIND_PARAMS（防「加参数忘同步测试值」漂移）。

    漂移实例（2026-10-18）：双维度升级加 I17/I18/MaxDeviationNow 后，BLOCK_TEST/
    LET_TEST 没同步，闸门报「token 不同：文件 18 vs 请求 15」——一句与真实原因
    （测试数据旧）无关的失败。在此断言键集合，将来加参数时就地红并说清缺什么。
    """
    expect = {kind: {t for (t, _l, _d, _p) in toks}
              for kind, toks in _KIND_PARAMS.items()}
    for kind, got in (("block", BLOCK_TEST), ("let", LET_TEST), ("inline", INLINE_TEST)):
        missing, extra = expect[kind] - set(got), set(got) - expect[kind]
        assert not missing and not extra, (
            "%s 测试值与 _KIND_PARAMS[%s] 不一致：缺 %s / 多 %s（constants 加参数时请同步本表）"
            % (kind, kind, sorted(missing), sorted(extra)))


def _ensure_fixture():
    if not os.path.exists(FIXTURE):
        print("[fixture] 缺失，自动重建：%s" % BUILDER)
        subprocess.run([sys.executable, BUILDER], check=True)


def _scan_targets(wb):
    """返回 {sheet: {"kind":kind, "addrs":[(addr, is_formula)]}}。"""
    out = {}
    for s in detect_data_sheets(wb):
        spec, _f, _ = ri._resolve_spec(s, wb)
        if not spec:
            continue
        if spec["kind"] == "block":
            addrs = [(t, False) for (t, _l, _d, _p) in _KIND_PARAMS["block"]]
        else:
            addrs = []
            ws = wb[s]
            mr = ws.max_row or 0
            cap = mr if mr <= 4000 else 4000
            for row in ws.iter_rows(min_row=1, max_row=cap):
                for c in row:
                    if isinstance(c.value, str) and "RAND" in c.value:
                        addrs.append((c.coordinate, True))
        out[s] = {"kind": spec["kind"], "addrs": addrs}
    return out


def _build_rv(targets):
    rv = {}
    for s, info in targets.items():
        k = info["kind"]
        if k == "block":
            rv[s] = dict(BLOCK_TEST)
        elif k == "inline":
            rv[s] = dict(INLINE_TEST)
        else:  # let / let_mm
            rv[s] = dict(LET_TEST)
    return rv


# (写回逻辑已内联进 random_inject.com_random_write / _plan_random_writes；
#  本闸门直接调用生产函数 _apply_random_values_openpyxl 与 com_random_write 做两端对比。)


def _deep_eq(a, b):
    if set(a) != set(b):
        return False, "sheet 集合不同: %s vs %s" % (set(a), set(b))
    for s in a:
        ta, tb = a[s], b[s]
        if set(ta) != set(tb):
            return False, "%s token 不同: %s vs %s" % (s, set(ta), set(tb))
        for tok in ta:
            va, vb = ta[tok], tb[tok]
            if not (isinstance(va, (int, float)) and isinstance(vb, (int, float))):
                return False, "%s.%s 非数值: %r vs %r" % (s, tok, va, vb)
            if abs(float(va) - float(vb)) > TOL:
                return False, "%s.%s 不等: %r vs %r" % (s, tok, va, vb)
    return True, ""


def main(argv):
    _ensure_fixture()
    _assert_tokens_cover()
    import openpyxl
    try:
        import win32com.client  # noqa: F401
    except Exception as e:
        print("[环境] 无 pywin32 / WPS COM，闸门不可用：%s" % e)
        return 2

    work = tempfile.mkdtemp(prefix="rij_eq_")
    # 【2026-10-23 · F4 预防层】两份副本用**唯一文件名**（真机红线：同名文件不能
    # 同时打开）⇒ openpyxl 轨与 COM 轨的副本名**互不相同**，跨套件也不会撞名
    copy_a = fx.copy_unique(FIXTURE, work, "rij_a")
    copy_b = fx.copy_unique(FIXTURE, work, "rij_b")
    try:
        # 目标与测试值（基于夹具原簿探测）
        twb = openpyxl.load_workbook(FIXTURE)
        targets = _scan_targets(twb)
        rv = _build_rv(targets)
        print("[目标] 随机表 %d 张：%s" % (
            len(targets), {s: targets[s]["kind"] for s in targets}))

        # ── Path A：openpyxl 生产代码（显式指定，验证闸门仍对比两套真实后端）──
        cs, cc = ri._apply_random_values_openpyxl(copy_a, rv)
        print("[Path A · openpyxl] 改 %d 表 / %d 单元格" % (cs, cc))
        wa = openpyxl.load_workbook(copy_a)
        applied_a = ri._read_random_values(wa)

        # ── Path B：WPS COM 生产代码（显式调用真实 com_random_write）──
        ri.com_random_write(copy_b, rv)
        print("[Path B · WPS COM] 已用生产 com_random_write 写 %d 表" % len(targets))
        wb = openpyxl.load_workbook(copy_b)
        applied_b = ri._read_random_values(wb)

        # ── 断言 1：覆盖度（三种 kind 各 ≥2 表）──
        kind_count = {}
        for s, info in targets.items():
            kind_count.setdefault(info["kind"], []).append(s)
        coverage_ok = all(len(v) >= 2 for v in kind_count.values()) \
            and set(kind_count) >= {"let", "block", "inline"}
        print("[覆盖度] %s" % {k: len(v) for k, v in sorted(kind_count.items())})
        if not coverage_ok:
            print("FAIL  覆盖度不足（需 let/block/inline 各≥2）")
            return 1

        # ── 断言 2：openpyxl 路径确实把 rv 写进去了（写真实发生）──
        ok_a, why_a = _deep_eq(applied_a, rv)
        if not ok_a:
            print("FAIL  Path A 未正确写入 random_values：%s" % why_a)
            return 1

        # ── 断言 3：两后端产物逐参数全等（核心等价性）──
        ok, why = _deep_eq(applied_a, applied_b)
        if not ok:
            print("FAIL  两后端产物不等价：%s" % why)
            # 诊断：列出首个差异表的双方终态
            for s in applied_a:
                if set(applied_a[s]) == set(applied_b.get(s, {})):
                    for tok in applied_a[s]:
                        if abs(float(applied_a[s][tok]) - float(applied_b[s][tok])) > TOL:
                            print("   差异 %s.%s : A=%r B=%r" % (
                                s, tok, applied_a[s][tok], applied_b[s][tok]))
            return 1

        print("PASS  随机注入 openpyxl ↔ COM 产物逐格等价（%d 表 / %d 参数）" % (
            len(applied_a), sum(len(v) for v in applied_a.values())))
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
