# -*- coding: utf-8 -*-
"""前端覆盖率**口径守卫**：守住两件容易被"顺手改掉"的事。

① `src/types.ts` 必须真的是纯类型模块
   它被排除在 coverage 统计之外。凭什么排除？因为实测转译产物只剩注释与
   TS 的空模块标记 `export {}`（35 interface + 6 type alias，零值级代码）——
   那 496 条"语句"在运行时不存在，永远不可能被执行，却实占分母 8.6%。
   ⚠ 但这个前提**会失效**：一旦有人往 types.ts 里加 `export const` / `enum` /
   函数，文件就有了真实运行时代码，此时排除它就是**掩盖真实缺口**，
   本守卫必须判红并要求移回统计范围。

② 覆盖率阈值不得被下调
   `vite.config.ts > test.coverage.thresholds` 是棘轮（只应上调）。
   下调阈值是最省事的"让门禁变绿"手法，故钉死下限。

判别力自检（--selftest）
------------------------
全程**只改内存里的文本**、不碰磁盘：注入 `export const` 到 types.ts、
下调阈值、移除 exclude 项，三条都必须判红；反向（合法文本）必须不红。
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
import os
import re
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FE = os.path.join(PROJECT_ROOT, "web", "frontend")
TYPES_TS = os.path.join(FE, "src", "types.ts")
VITE_CFG = os.path.join(FE, "vite.config.ts")

# 2026-10-17 O 轮实测基线（补测后，462 用例 / 18 文件）：
#   statements 93.73% · branches 88.69% · functions 82.93% · lines 93.73%
#   （补测前 88.79 / 85.96 / 73.22 / 88.79 —— 本轮补齐 ImportData 上传与批次主操作链、
#    LineChart 悬停/阈值交互、RunParamsFields 的 7 个 onChange。）
# 阈值按「实测 − 约 3 个百分点」定死在此：只许升不许降。
# 分母会随新增源码文件变动，故留余量；但余量被吃掉、实测跌破 vitest 阈值时，
# `vitest run --coverage` 自己会失败 —— 阈值是真阻断，不是装饰。
BASELINE = {"statements": 90, "branches": 85, "functions": 80, "lines": 90}

# 值级构造：出现任何一个，types.ts 就不再是「纯类型」，排除即失效
RE_VALUE = re.compile(
    r"^\s*(?:export\s+)?(?:declare\s+)?(?:const|let|var|function|class|enum|namespace)\b",
    re.M,
)
# 顶层非 type 的具名导出（`export { A }` 而非 `export type { A }`）
RE_NAMED_EXPORT = re.compile(r"^\s*export\s*\{[^}]*\}", re.M)
RE_EXPORT_TYPE = re.compile(r"^\s*export\s+type\b|^\s*import\s+type\b")

RE_THRESHOLDS = re.compile(
    r"thresholds\s*:\s*\{(.*?)\}", re.S)
RE_COVERAGE_BLOCK = re.compile(r"coverage\s*:\s*\{", re.S)
RE_EXCLUDE_BLOCK = re.compile(r"exclude\s*:\s*\[(.*?)\]", re.S)


def check_types_pure(text: str) -> list[str]:
    """types.ts 必须是纯类型模块。"""
    bad: list[str] = []
    for m in RE_VALUE.finditer(text):
        line = text[:m.start()].count("\n") + 1
        bad.append("src/types.ts:%d 出现值级构造「%s」—— 该文件不再是纯类型模块，"
                   "不得排除出 coverage 统计" % (line, m.group(0).strip()))
        break
    stripped = RE_EXPORT_TYPE.sub("", text)
    for m in RE_NAMED_EXPORT.finditer(stripped):
        seg = m.group(0)
        if not seg.strip().startswith("export type"):
            line = text[:m.start()].count("\n") + 1
            bad.append("src/types.ts:%d 出现非 type 的具名导出「%s」—— 同上"
                       % (line, seg.strip()[:40]))
            break
    return bad


def check_exclude_present(cfg: str) -> list[str]:
    """vite.config.ts 的 coverage.exclude 数组里必须仍然列着 types.ts。

    ⚠ 这里**不能**用「全文找 substring」—— exclude 上方那段解释性注释里也写着
    `src/types.ts`，于是真把 exclude 项删掉后全文照样能搜到，守卫恒绿。
    这个坑是 --selftest 实测抓出来的（初版正是这么写的，注入后不红）。
    故改为**先定位 coverage 块、再定位其中的 exclude 数组**，只看数组内容。
    """
    cov = RE_COVERAGE_BLOCK.search(cfg)
    if not cov:
        return ["vite.config.ts 里找不到 test.coverage 块"]
    m = RE_EXCLUDE_BLOCK.search(cfg, cov.end())
    if not m:
        return ["vite.config.ts 的 test.coverage 块里找不到 exclude 数组"]
    items = [s.strip() for s in re.findall(r"['\"]([^'\"]+)['\"]", m.group(1))]
    if "src/types.ts" not in items:
        return ["vite.config.ts 的 coverage.exclude 未列 'src/types.ts'（实际项：%s）—— "
                "要么补回排除项，要么删掉本守卫，别留半套" % (", ".join(items) or "空")]
    return []


def check_thresholds(cfg: str) -> list[str]:
    """阈值不得低于基线（棘轮只许升不许降）。"""
    bad: list[str] = []
    m = RE_THRESHOLDS.search(cfg)
    if not m:
        return ["vite.config.ts 的 test.coverage.thresholds 块未找到"]
    body = m.group(1)
    for key, floor in BASELINE.items():
        tm = re.search(r"\b%s\s*:\s*(\d+)" % key, body)
        if not tm:
            bad.append("阈值缺 `%s` 项" % key)
            continue
        val = int(tm.group(1))
        if val < floor:
            bad.append("阈值 `%s` = %d，低于 2026-10-16 实测基线 %d —— 棘轮只许升不许降"
                       % (key, val, floor))
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="前端覆盖率口径守卫（types.ts 纯类型 + 阈值棘轮）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入，不改磁盘）")
    args = ap.parse_args(argv)

    print("===== _verify_frontend_coverage_scope =====")
    for p in (TYPES_TS, VITE_CFG):
        if not os.path.isfile(p):
            print("FAIL 文件缺失：%s" % p)
            return 1
    types_txt = open(TYPES_TS, encoding="utf-8").read()
    cfg_txt = open(VITE_CFG, encoding="utf-8").read()

    problems = check_types_pure(types_txt) + check_exclude_present(cfg_txt) + check_thresholds(cfg_txt)

    n_iface = len(re.findall(r"^export interface ", types_txt, re.M))
    n_alias = len(re.findall(r"^export type ", types_txt, re.M))
    print("  src/types.ts：%d interface + %d type alias，值级构造 0（纯类型，符合排除前提）"
          % (n_iface, n_alias))
    print("  阈值下限（棘轮）：" + " · ".join("%s≥%d" % (k, v) for k, v in BASELINE.items()))

    if args.selftest:
        bad = 0

        def _set_threshold(text: str, key: str, value: int) -> str:
            """把 thresholds 里某个键改成任意值（**按正则**，不依赖当前数字）。

            2026-10-17 L2：原探针写成 `cfg_txt.replace("statements: 82", "statements: 10")`
            —— 阈值一旦上调（本轮 82→88），replace 不再命中、文本原样返回、守卫当然不判红，
            于是**探针静默失效而自检仍报"全绿"**（因为它只检查"是否判红"，而替换失败时
            恰好返回的是"合规文本"）。这与本项目最忌的恒真断言同源：探针自己也得能被判红。
            """
            if key not in text:
                return text
            return re.sub(r"(%s\s*:\s*)\d+" % re.escape(key), r"\g<1>%d" % value, text, count=1)

        probes = [
            ("types.ts 注入 export const", lambda: check_types_pure(types_txt + "\nexport const X = 1\n")),
            ("types.ts 注入 enum", lambda: check_types_pure(types_txt + "\nexport enum E { A }\n")),
            ("types.ts 注入非 type 具名导出", lambda: check_types_pure(types_txt + "\nexport { Foo }\n")),
            ("移除 exclude 中的 types.ts",
             lambda: check_exclude_present(
                 re.sub(r"['\"]src/types\.ts['\"],\s*", "", cfg_txt, count=1))),
            ("下调 statements 阈值", lambda: check_thresholds(_set_threshold(cfg_txt, "statements", 10))),
            ("下调 branches 阈值", lambda: check_thresholds(_set_threshold(cfg_txt, "branches", 20))),
            ("下调 functions 阈值", lambda: check_thresholds(_set_threshold(cfg_txt, "functions", 5))),
            ("下调 lines 阈值", lambda: check_thresholds(_set_threshold(cfg_txt, "lines", 10))),
            # ⚠ 这里必须用 re.sub 真删，不能 replace(RE_...pattern) ——
            #   pattern 是正则**源码字符串**，用它当字面量去 replace 什么也删不掉，
            #   于是探针静默无效、断言恒真（初版就踩了，已修）。
            ("删除 thresholds 块",
             lambda: check_thresholds(RE_THRESHOLDS.sub("", cfg_txt, count=1))),
            ("删除整个 coverage 块",
             lambda: check_exclude_present(re.sub(r"coverage\s*:\s*\{.*", "", cfg_txt, count=1, flags=re.S))),
        ]
        # 探针自身的有效性预检：改了值就必须真的改掉（否则下面的"判红"是恒真）
        for key in ("statements", "branches", "functions", "lines"):
            if _set_threshold(cfg_txt, key, 7) == cfg_txt:
                problems.append("判别力自检失效：探针无法改写 %s 阈值（正则需要更新）" % key)
        # 反向：原始文本必须零发现
        if check_types_pure(types_txt) or check_exclude_present(cfg_txt) or check_thresholds(cfg_txt):
            problems.append("判别力自检失败：基线文本本身被判红（守卫过宽 / 配置已不合规）")
        for label, fn in probes:
            try:
                found = fn()
            except Exception as exc:                       # noqa: BLE001
                problems.append("判别力自检失败：探针「%s」执行异常 %r" % (label, exc))
                continue
            if not found:
                problems.append("判别力自检失败：注入「%s」后**未**判红（断言恒真）" % label)
            else:
                bad += 1
        print("  判别力自检：%d/%d 条注入均判红 ✓" % (bad, len(probes)))

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（排除口径成立 + 阈值未下调）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())