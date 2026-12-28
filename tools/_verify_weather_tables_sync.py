# -*- coding: utf-8 -*-
"""天气码表对账：`src` 里的两张表 ⇄ 模板宏里的两张表，**逐条比对**。

为什么需要它（2026-11-08 §274）
-------------------------------
`core/weather_text.py` 的 `WMO_CN` / `DESC_STANDARD` 与宏的 `getWmoMap()` /
`WEATHER_STANDARDIZATION` 是**两份必须并存的实现**（宏要在 WPS 里独立跑）。
历史上它们靠注释声称"逐字抄自宏"来保持同步 —— 那是**没有判据的承诺**：
宏改了 Python 没跟上，谁都不会发现，直到某天天气描述漂移。

本判据把承诺变成可执行：解码 `xl/JDEData.bin` ⇒ 解析两张表 ⇒ 与 `src` 逐条比。

三种失败形态（都要判红）：
  A 键集合不同（宏多一项 / Python 多一项）
  B 同一键的值不同
  C 宏**内部**多处定义彼此不一致（`WEATHER_STANDARDIZATION` 在宏里出现多次）

⚠ 模板不存在 ⇒ **显式 SKIP(rc=2)**，不得当成通过（本仓「禁静默假绿」）。

用法::

    py -3 -X utf8 tools/_verify_weather_tables_sync.py            # 对账
    py -3 -X utf8 tools/_verify_weather_tables_sync.py --selftest  # 判别力自检（注入差异必红）
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402 — 守卫脚手架单源（台账 N5）

from monitor_tool.core import weather_text  # noqa: E402

TEMPLATE = os.path.join(ROOT, "data", "templates", "模板.xlsm")

#: `getWmoMap()` 里的对象字面量：`0: "晴", 1: "少云", …`
_WMO_ENTRY = re.compile(r'(\d+)\s*:\s*"([^"]*)"')

#: `WEATHER_STANDARDIZATION` 里的键值对：`"毛毛雨":"小雨", …`
_DESC_ENTRY = re.compile(r'"([^"]+)"\s*:\s*"([^"]*)"')


def _decode_template(path: str) -> str | None:
    """取模板里宏 JS 文本；模板不可读 ⇒ ``None``（由调用方 SKIP）。"""
    if not os.path.isfile(path):
        return None
    try:
        from monitor_tool.core.template_patch import decode_bin
        with zipfile.ZipFile(path) as zf:
            return decode_bin(zf.read("xl/JDEData.bin"))
    except Exception:  # noqa: BLE001 — 模板结构不认识/部件缺失 ⇒ 当"读不到"
        return None


def _block_after(lines: list[str], marker: str) -> list[list[str]]:
    """取 `marker` 之后第一个 `{ ... };` 区间的**所有**出现（可能有多次定义）。"""
    blocks: list[list[str]] = []
    for i, ln in enumerate(lines):
        if marker not in ln:
            continue
        depth = 0
        started = False
        chunk: list[str] = []
        for ln2 in lines[i:]:
            chunk.append(ln2)
            depth += ln2.count("{") - ln2.count("}")
            if "{" in ln2:
                started = True
            if started and depth <= 0:
                break
        if started:
            blocks.append(chunk)
    return blocks


def parse_wmo(js: str) -> dict[int, str]:
    """从宏 JS 里解析 WMO 码表（`getWmoMap` 的 cache 字面量）。"""
    lines = js.split("\n")
    blocks = _block_after(lines, "getWmoMap.cache")
    out: dict[int, str] = {}
    for chunk in blocks:
        for code, name in _WMO_ENTRY.findall("\n".join(chunk)):
            out[int(code)] = name
    return out


def parse_desc(js: str) -> list[dict[str, str]]:
    """解析 `WEATHER_STANDARDIZATION` 的**每一处**定义（返回列表，便于查"宏内部不一致"）。"""
    lines = js.split("\n")
    blocks = _block_after(lines, "WEATHER_STANDARDIZATION")
    out: list[dict[str, str]] = []
    for chunk in blocks:
        table = dict(_DESC_ENTRY.findall("\n".join(chunk)))
        # 只保留"看起来是描述表"的块（键值都含中文/至少 10 项），避免误抓别处
        if len(table) >= 10:
            out.append(table)
    return out


def _diff(mine: dict, macro: dict, label: str) -> list[str]:
    """逐条比：只在一边的键、值不同。"""
    problems: list[str] = []
    only_macro = sorted(set(macro) - set(mine), key=str)
    only_mine = sorted(set(mine) - set(macro), key=str)
    if only_macro:
        problems.append("%s：宏有而 src 没有 %d 项（前 5：%s）"
                        % (label, len(only_macro), only_macro[:5]))
    if only_mine:
        problems.append("%s：src 有而宏没有 %d 项（前 5：%s）"
                        % (label, len(only_mine), only_mine[:5]))
    diffs = [(k, mine[k], macro[k]) for k in sorted(set(mine) & set(macro), key=str)
             if mine[k] != macro[k]]
    if diffs:
        problems.append("%s：同键不同值 %d 项（前 3：%s）" % (label, len(diffs), diffs[:3]))
    return problems


def _report(mine_wmo: dict, mine_desc: dict, macro_wmo: dict,
            macro_desc_list: list[dict]) -> int:
    """对账主体（参数化，便于自检注入差异）。"""
    fails = 0
    for p in _diff(mine_wmo, macro_wmo, "WMO 码表"):
        _lib.bad(p)
        fails += 1
    if not fails:
        _lib.ok("WMO 码表：%d 项逐条一致" % len(mine_wmo))

    if not macro_desc_list:
        _lib.bad("宏里没解析到 WEATHER_STANDARDIZATION（判据本身失效，不是通过）")
        return fails + 1
    # C 形态：宏内部多处定义必须彼此一致
    base = macro_desc_list[0]
    for idx, other in enumerate(macro_desc_list[1:], start=2):
        inner = _diff(other, base, "宏内部第 %d 处 vs 第 1 处" % idx)
        for p in inner:
            _lib.bad(p)
            fails += 1
    if len(macro_desc_list) == 1:
        _lib.ok("宏内 WEATHER_STANDARDIZATION 只有 1 处定义")
    elif not fails:
        _lib.ok("宏内 WEATHER_STANDARDIZATION %d 处定义彼此一致" % len(macro_desc_list))

    before = fails
    for p in _diff(mine_desc, base, "描述归一表"):
        _lib.bad(p)
        fails += 1
    if fails == before:
        _lib.ok("描述归一表：%d 项逐条一致（宏内 %d 处定义）"
                % (len(mine_desc), len(macro_desc_list)))
    return fails


def _selftest() -> int:
    """判别力自检：注入三类差异都必须判红（否则守卫恒绿）。

    ⚠ 判定用**局部布尔**，不靠 `_lib.rc()` 的累计值 —— 注入期产生的 bad 只为证明"判得出"，
    最后一并 `reset()` 掉，只看三个布尔。上一版把 `reset()` 放在最后判定之前，
    等于把证据抹掉 ⇒ 自检恒通过（"恒真的断言也是绿的"）。
    """
    macro_wmo = {0: "晴", 1: "少云", 2: "多云"}
    macro_desc = {"晴": "晴", "毛毛雨": "小雨"}
    mine_wmo, mine_desc = dict(macro_wmo), dict(macro_desc)

    base = _report(mine_wmo, mine_desc, macro_wmo, [macro_desc])
    if base != 0:
        _lib.bad("基线自检失败：一致的输入被判红 %d 处" % base)

    bad_wmo = dict(mine_wmo)
    bad_wmo[2] = "阴"          # B 形态：同键不同值
    del bad_wmo[1]             # A 形态：只在宏里
    bad_wmo[9] = "沙暴"        # A 形态：只在 src 里
    hit_a = _report(bad_wmo, mine_desc, macro_wmo, [macro_desc]) > 0

    bad_desc = dict(mine_desc)
    bad_desc["毛毛雨"] = "毛毛雨"   # 描述表漂移（宏是"小雨"）
    hit_b = _report(mine_wmo, bad_desc, macro_wmo, [macro_desc]) > 0

    other = {"晴": "晴朗", "毛毛雨": "小雨"}   # C 形态：宏内部两处不一致
    hit_c = _report(mine_wmo, mine_desc, macro_wmo, [macro_desc, other]) > 0

    _lib.reset()   # 注入期的一切计数到此作废，只看下面这条结论
    if base == 0 and hit_a and hit_b and hit_c:
        _lib.ok("判别力自检：基线零发现 ‖ A/B/C 三类注入都判红 ✓")
    else:
        _lib.bad("判别力自检失败：base=%d a=%s b=%s c=%s（任一为假说明判据失去判别力）"
                 % (base, hit_a, hit_b, hit_c))
    return _lib.rc()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="天气码表对账（src ⇄ 宏）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（不读模板）")
    ap.add_argument("--template", default=TEMPLATE, help="模板路径")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    js = _decode_template(args.template)
    if js is None:
        _lib.skip("读不到模板宏（%s）⇒ 无法对账" % args.template)
        return 2

    macro_wmo = parse_wmo(js)
    macro_desc_list = parse_desc(js)
    # 宏查表前已 toLowerCase ⇒ 表里含大写字母的键**永远匹配不到**（死条目）：
    # 它们不参与"必须一致"，但要如实报告条数（否则人会以为那几项在生效）。
    dead = sorted({k for t in macro_desc_list for k in t if k != k.lower()})
    if dead:
        _lib.ok("宏内有 %d 项死条目（含大写字母，查表前已 lower ⇒ 永不命中）：%s"
                % (len(dead), dead[:5]))
    macro_desc_list = [{k: v for k, v in t.items() if k == k.lower()}
                       for t in macro_desc_list]
    if not macro_wmo:
        _lib.bad("宏里没解析到 getWmoMap（判据本身失效，不是通过）")
        return _lib.rc()

    fails = _report(weather_text.WMO_CN, weather_text.DESC_STANDARD,
                    macro_wmo, macro_desc_list)
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
