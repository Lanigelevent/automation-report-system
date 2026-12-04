#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""基准夹具「宏补丁世代」体检：`data/fixtures/_测试基准/*.xlsm` 是否缺 `MACRO_PATCH_MARKERS` 里的标记。

守什么
------
`docs/开发日志.md` §331 的真实事故（2026-11-15）：给宏加第 30 个补丁步
``[PREFILL-ROWS-V1]`` 后，**基准夹具** ``_测试基准/汇总表.xlsm`` 仍是旧世代。
两个 E2E 套件在**真机整批跑到第 50 分钟**时才红（各只跑 1.0s / 1.4s ——
它们是前置校验，一进场就拒），日志只能看出「基准模板已打当前权威补丁 -> FAIL」。
⇒ 同一件事在**开跑前 3 秒**就能查出来。

为什么值得单独有守卫
--------------------
补丁世代是**跨文件的一致性**：`MACRO_PATCH_MARKERS`（代码）↔ 基准夹具（数据）
↔ 从基准派生的变体（`build_switchoff_variant.py` 等）↔ CI 夹具镜像。
改一处不同步另几处，症状是"真机批次红但单跑绿 / 红在不同套件之间游走"，
排查成本极高。本守卫把「夹具是否当前世代」变成开跑前的一条**数据级判据**。

判据（数据级，读 xlsm 里的真实宏字节）
--------------------------------------
1. 逐文件读 ``xl/JDEData.bin`` → 解码 → 与全清单做子串匹配，算**实际缺失集合**。
2. 非白名单文件：缺失集合非空 ⇒ **红**（并给出 `tools/template_macro.py` 修复命令）。
3. 白名单（``EXPECTED_STALE``）：登记的是**预期缺失的标记文本全集**。
   * 实际缺失 == 登记 ⇒ 绿（例：``legacy_双偏移.xlsm`` 是"旧宏"对照组，本就该缺）；
   * 实际缺失 ⊃ 登记 ⇒ **红**（新增了标记但没人复核这个对照夹具还缺得对不对）；
   * 实际缺失 ⊂ 登记 ⇒ **红**（它已被补齐 ⇒ 白名单条目失效，别再豁免它）；
   * 白名单里的文件不存在 ⇒ **红**（条目悬空）。
   ⇒ 白名单**自带双向校验**：既不许"该缺的多缺"，也不许"补好了还豁免"。
4. 没有宏 bin 的文件（``日报表.xlsm`` / ``随机注入等价夹具.xlsm``）⇒ 计数跳过，不算缺口。
5. 读失败（zip 损坏 / 解码异常）⇒ **红**，绝不读成"没有缺失"。
   ⚠ 这是本类判据最大的假绿形态：读不到 → 缺失集合为空 → 一片绿。
6. 基准目录不在场 ⇒ 退出码 **2**（显式 SKIP，非开发机；SKIPPED ≠ 通过）。

退出码：0 = 全绿；1 = 有红；2 = 目录不在场（SKIP）。

判别力自检（``--selftest``）
----------------------------
* L1 合成数据（喂 ``judge``）：全齐 / 缺 1 项 / 白名单真缺 / 白名单已补齐 / 白名单悬空
  —— 五类必须全符合预期，否则判定逻辑恒真。
* L2 真实数据活体：真读一遍当前基准目录，**打印读到的带宏文件数与标记总数**。
  为什么必须有 L2：L1 只证明"判定逻辑对"，证明不了"读 xlsm 的那半段没错"
  （读不到 → 空缺失 → 绿，正是上面第 5 条要防的）。

手跑：py -3 -X utf8 tools/_verify_fixture_generation.py [--selftest]
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows cp936 下打印 ✓/✗ 会 UnicodeEncodeError ⇒ "崩"与"判红"不可分）
try:
    import sys as _sys_c

    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响判据
    pass

import argparse
import os
import sys
import zipfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC = os.path.join(_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from monitor_tool.core.common import MACRO_PATCH_MARKERS  # noqa: E402
from monitor_tool.core.template_patch import decode_bin  # noqa: E402

FIXTURE_DIR = os.path.join(_ROOT, "data", "fixtures", "_测试基准")

#: 允许**故意**停留在旧世代的夹具 → 它**预期缺失**的标记文本全集。
#:
#: 为什么登记的是"缺哪些"而不是"允许缺"：加新标记时，一个笼统的豁免会静默把
#: 新缺口也放过；登记全集则会在标记增长的那一刻判红，逼人复核这个对照夹具。
EXPECTED_STALE: dict[str, frozenset[str]] = {
    # 「旧宏 vs 新宏」等价闸的对照组 —— 它必须是旧宏，否则对照失去意义。
    "legacy_双偏移.xlsm": frozenset({"// [PREFILL-ROWS-V1]"}),
}


def missing_markers(js: str, markers: tuple[str, ...]) -> tuple[str, ...]:
    """返回 ``js`` 里缺失的标记（保持清单顺序，便于比对与打印）。"""
    return tuple(t for t in markers if t not in js)


def judge(actual: dict[str, tuple[str, ...]],
          expected_stale: dict[str, frozenset[str]],
          present: set[str]) -> list[str]:
    """判定核心（纯函数，便于 L1 合成自检）。

    :param actual: 文件名 → 实际缺失的标记元组（**只含带宏的文件**）
    :param expected_stale: 文件名 → 预期缺失集合
    :param present: 基准目录里实际存在的文件名集合
    :return: 问题列表（空 = 绿）
    """
    problems: list[str] = []

    for name, miss in sorted(actual.items()):
        miss_set = set(miss)
        exp = expected_stale.get(name)
        if exp is None:
            if miss_set:
                problems.append(
                    "%s 缺 %d 项标记：%s —— 旧世代夹具会让前置校验型套件一进场就拒"
                    "（修：py -3 -X utf8 tools/template_macro.py \"%s\"，"
                    "改完派生变体要重新生成）"
                    % (name, len(miss_set), "、".join(sorted(miss_set)),
                       os.path.join(FIXTURE_DIR, name)))
            continue

        extra = miss_set - set(exp)
        lack = set(exp) - miss_set
        if extra:
            problems.append(
                "%s 是登记的「故意旧世代」夹具，但比登记多缺 %d 项：%s "
                "—— 新增标记后必须复核这个对照夹具是否仍该缺这些"
                % (name, len(extra), "、".join(sorted(extra))))
        if lack:
            problems.append(
                "%s 被登记为「故意缺 %s」，实际它已经有这些标记 ⇒ 白名单条目失效，"
                "请删掉 EXPECTED_STALE 里的这一条（不许把已补齐的夹具继续豁免）"
                % (name, "、".join(sorted(lack))))

    for name in sorted(expected_stale):
        if name not in present:
            problems.append("%s 在 EXPECTED_STALE 里登记为豁免，但基准目录里没有这个文件"
                            " ⇒ 悬空白名单" % (name))
    return problems


def scan(fixture_dir: str, markers: tuple[str, ...]) -> tuple[dict, dict, list, list]:
    """真实扫描。

    :return: (带宏文件的缺失集合, 无宏文件列表, 读失败列表, 存量文件名集合)
    """
    actual: dict[str, tuple[str, ...]] = {}
    no_bin: list[str] = []
    errors: list[str] = []
    present: set[str] = set()

    for fn in sorted(os.listdir(fixture_dir)):
        if not fn.lower().endswith(".xlsm"):
            continue
        present.add(fn)
        path = os.path.join(fixture_dir, fn)
        try:
            with zipfile.ZipFile(path) as z:
                bins = [n for n in z.namelist() if n.endswith("JDEData.bin")]
                if not bins:
                    no_bin.append(fn)
                    continue
                js = decode_bin(z.read(bins[0]))
        except Exception as exc:  # noqa: BLE001 — 读失败必须判红，绝不读成"无缺失"
            errors.append("%s 读取失败：%s: %s" % (fn, type(exc).__name__, exc))
            continue
        actual[fn] = missing_markers(js, markers)
    return actual, no_bin, errors, present


def _selftest() -> int:
    """判别力自检：L1 合成五类 + L2 真实数据活体。"""
    print("===== 判别力自检 =====")
    markers = ("// [A]", "// [B]")
    exp = {"old.xlsm": frozenset({"// [B]"})}
    cases = [
        ("全齐", {"ok.xlsm": ()}, {"old.xlsm", "ok.xlsm"}, 0),
        ("缺 1 项", {"bad.xlsm": ("// [B]",)}, {"bad.xlsm"}, 1),
        ("白名单真缺", {"old.xlsm": ("// [B]",)}, {"old.xlsm"}, 0),
        ("白名单已补齐", {"old.xlsm": ()}, {"old.xlsm"}, 1),
        ("白名单悬空", {}, set(), 1),
        ("白名单多缺", {"old.xlsm": ("// [A]", "// [B]")}, {"old.xlsm"}, 1),
    ]
    bad = 0
    for desc, actual, present, want_min in cases:
        got = judge(actual, exp, present)
        ok = (len(got) >= want_min) if want_min else (not got)
        print("  %-14s 问题 %d 条 → %s" % (desc, len(got), "OK" if ok else "MISMATCH"))
        if not ok:
            bad += 1

    print("----- L2 真实数据活体 -----")
    if not os.path.isdir(FIXTURE_DIR):
        print("  基准目录不在场：%s（L2 跳过，不计为通过）" % FIXTURE_DIR)
    else:
        actual, no_bin, errors, present = scan(FIXTURE_DIR, tuple(t for t, _ in MACRO_PATCH_MARKERS))
        print("  带宏文件 %d 个 / 无宏 %d 个 / 读失败 %d 个 / 标记清单 %d 项"
              % (len(actual), len(no_bin), len(errors), len(MACRO_PATCH_MARKERS)))
        # 活体判据：至少读出一个带宏文件，否则说明扫描段自身失效（不是"很干净"）
        if not actual:
            print("  !! 一个带宏文件都没读到 ⇒ 扫描段失效（不得读成干净）")
            bad += 1
        else:
            sample = sorted(actual)[0]
            print("  样例 %s 缺失 %d 项" % (sample, len(actual[sample])))

    print("----- 结果：%s -----" % ("PASS" if not bad else "FAIL（%d 类不符预期）" % bad))
    return 0 if not bad else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="基准夹具宏补丁世代体检")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（合成 + 真实数据活体）")
    ap.add_argument("--dir", default=FIXTURE_DIR, help="基准夹具目录（测试用）")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    print("===== 基准夹具宏补丁世代体检 =====")
    if not os.path.isdir(args.dir):
        print("  基准目录不在场：%s" % args.dir)
        print("  ⇒ SKIP（非开发机/未初始化；SKIPPED 不等于通过）")
        return 2

    markers = tuple(t for t, _ in MACRO_PATCH_MARKERS)
    actual, no_bin, errors, present = scan(args.dir, markers)

    print("  标记清单 %d 项 ｜ 带宏文件 %d 个 ｜ 无宏跳过 %d 个 ｜ 读失败 %d 个"
          % (len(markers), len(actual), len(no_bin), len(errors)))
    if no_bin:
        print("  无宏（不参与世代判定）：%s" % "、".join(no_bin))

    problems = list(errors) + judge(actual, EXPECTED_STALE, present)
    if actual:
        for name in sorted(actual):
            tag = "缺 %d 项" % len(actual[name]) if actual[name] else "齐"
            note = "  ← 已登记豁免" if name in EXPECTED_STALE and actual[name] else ""
            print("  · %-30s %s%s" % (name, tag, note))

    if problems:
        print("\n  发现 %d 个问题：" % len(problems))
        for p in problems:
            print("    ✗ %s" % p)
        # ⚠ 必须压成一行：CI 的 `test_ci_only_guards_locally` 只回显末尾 8 行，
        #   多行提示会被截掉，留不下这条最关键的误导纠正（2026-11-15 §332 实测）。
        print("  ⚠ 若工程 data/ 已修好而这里仍红（尤其上面的路径落在 CI 临时检出里）"
              "⇒ 别给那个路径打补丁，先同步镜像：py -3 tools/dev.py sync-fixtures [--apply]")
        print("----- 结果：FAIL -----")
        return 1

    print("----- 结果：PASS（全部基准夹具均为当前世代，或已按白名单登记豁免）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
