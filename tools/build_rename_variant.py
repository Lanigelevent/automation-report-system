# -*- coding: utf-8 -*-
"""构建「改名 + 改数据长度」变体模板，用于验证 exe / 宏 对改名模板的完美识别。

做法（保留宏）：
  1) openpyxl 改名工作表（配置表 / 全部监测表）+ 新增一张改名后的天气表 + 扩展某监测表行数；
  2) 因 openpyxl 保存会剥离 JDEData.bin，再用 inject_macro_from_donor 从已修好的 模板.xlsm 回注宏。

改名映射（证明「按内容指纹识别」而非按名）：
  _WeatherConfig      -> 监测参数配置表        （配置表改名）
  地表垂直位移        -> B1-地表垂直位移        （监测表改名，共 10 张）
  ...（其余 9 张同加 B1- 前缀）
  新增 气象资料        （天气表改名；行1 含天气/气温/城市/降水量/风速/日照）

数据长度变化：
  B1-地表垂直位移 在末尾追加 5 个测点行（行数 105 -> 110），验证宏按 End(xlUp) 动态探测数据范围。

用法：
  py -3 tools/build_rename_variant.py
产出： _测试基准/改名变体_RECOG.xlsm
"""
# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

import openpyxl  # noqa: E402
import template_macro as tm  # noqa: E402

# 天气城市口径（2026-10-23 用户明确：测试统一用南京）。
# ⚠ **不再硬编码城市名** —— 跟随产品的缺省常量，避免两处漂移。
#   （此前此处写死"北京"，与用户要求的"统一南京"相悖。）
_SRC = os.path.join(_PARENT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
from monitor_tool.core.module_autofill import DEFAULT_WEATHER_CITY  # noqa: E402

TPL = os.path.join(_PARENT, "data", "templates", "模板.xlsm")
OUT = os.path.join(_PARENT, "data", "fixtures", "_测试基准", "改名变体_RECOG.xlsm")

CONFIG_NEW = "监测参数配置表"
WEATHER_NEW = "气象资料"

# 监测表 -> 改名后名（加工程前缀，证明监测表也可改名）
MONITOR_MAP = {
    "地表垂直位移": "B1-地表垂直位移",
    "墙顶垂直位移": "B1-墙顶垂直位移",
    "墙顶水平位移": "B1-墙顶水平位移",
    "立柱垂直位移": "B1-立柱垂直位移",
    "立柱水平位移": "B1-立柱水平位移",
    "坑外水位": "B1-坑外水位",
    "墙身测斜": "B1-墙身测斜",
    "支撑轴力": "B1-支撑轴力",
    "水压力": "B1-水压力",
    "地墙应力": "B1-地墙应力",
}


def _strip_active_tab(path: str) -> None:
    """去掉工作簿里的 ``activeTab``（zip 手术；其余部件逐字节保留）。

    为什么（2026-10-23 真机实证）
    --------------------------
    openpyxl 存盘会写 ``<workbookView ... activeTab="0" .../>``
    ⇒ WPS 打开时**活动表 = 第 0 张**
    ⇒ 宏里取 ``app.ActiveSheet`` 的那几步（天气步等）就跑在**第 0 张监测表**上
    ⇒ 真机报 ``com_error -2147352567``。

    去掉 ``activeTab`` 后由 WPS 自己决定活动表（与用户模板同口径），
    正是 §75 修「跑宏前激活天气表」时对齐的行为。
    """
    import re as _re
    import zipfile

    with zipfile.ZipFile(path) as z:
        blobs = {n: z.read(n) for n in z.namelist()}
    name = "xl/workbook.xml"
    if name not in blobs:
        return
    xml = blobs[name].decode("utf-8", "replace")
    new = _re.sub(r'(\s+activeTab="[^"]*")', "", xml, count=1)
    if new == xml:
        print("  workbookView 本就没有 activeTab（无需处理）")
        return
    blobs[name] = new.encode("utf-8")
    tmp = path + ".tmp_at"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in blobs.items():
            z.writestr(n, data)
    os.replace(tmp, path)
    print("  已去掉 workbookView 的 activeTab（避免活动表落到第 0 张监测表）")


def _fix_city_in_place(path: str, city: str) -> int:
    """把天气表里的**城市格**就地改成 ``city``（zip 手术；其余部件逐字节保留）。

    返回改动的格数。

    为什么必须「就地改」而不是重建（2026-10-23 真机实证）
    ------------------------------------------------------
    本脚本用 openpyxl **重建**整个工作簿 ⇒ 产出的是「donor 的改名版」；
    而 ``data/fixtures/_测试基准/改名变体_RECOG.xlsm`` 这个**历史夹具**
    是「跑过若干轮的工作簿」—— 两者**不等价**：
      · 历史夹具「B1-地表垂直位移」行1 有 **3 个日期列**（44049/44050/44050）；
      · 重建产物只有 **2 个**（且第 3 个是**公式** ``=T2+1`` 而非日期）。
    ⇒ 宏 ``MF_AppendNextDateColumn`` 在重建产物上判定日期列错乱
      ⇒ 真机报 ``com_error -2147352567``（改名变体 E2E 判红）。
    ⇒ 城市这种**内容级**修正必须走**最小改动**（只改目标单元格）。
    """
    import re as _re
    import zipfile

    from monitor_tool.core.module_autofill import _row_texts

    with zipfile.ZipFile(path) as z:
        blobs = {n: z.read(n) for n in z.namelist()}
    wxml = blobs.get("xl/workbook.xml", b"").decode("utf-8", "replace")
    rxml = blobs.get("xl/_rels/workbook.xml.rels", b"").decode("utf-8", "replace")
    rid = {}
    for mm in _re.finditer(r"<Relationship\b[^>]*>", rxml):
        el = mm.group(0)
        a = _re.search(r'Id="([^"]+)"', el)
        t = _re.search(r'Target="([^"]+)"', el)
        if a and t:
            tt = t.group(1).lstrip("/")
            rid[a.group(1)] = tt if tt.startswith("xl/") else "xl/" + tt
    changed = 0
    for mm in _re.finditer(r"<sheet\b[^>]*/?>", wxml):
        el = mm.group(0)
        nm = _re.search(r'\bname="([^"]*)"', el)
        r = _re.search(r'\br:id="([^"]+)"', el)
        if not nm or not r:
            continue
        sp = rid.get(r.group(1))
        if not sp or sp not in blobs:
            continue
        try:
            hdr = _row_texts(blobs, sp, 1)
        except Exception:  # noqa: BLE001
            continue
        hits = sum(1 for k in ("天气", "气温", "城市", "降水量", "风速", "日照")
                   if any(k in h for h in hdr))
        if hits < 2:
            continue
        col = 0
        for i, h in enumerate(hdr, start=1):
            if h.strip() == "城市":
                col = i
                break
        if not col:
            for i, h in enumerate(hdr, start=1):
                if "城市" in h:
                    col = i
                    break
        if not col:
            continue
        xml = blobs[sp].decode("utf-8", "replace")
        letter = chr(ord("A") + col - 1)
        for rn in (2, 3):
            cm = _re.search(r'<c\b([^>]*)\br="%s%d"([^>]*)>(.*?)</c>' % (letter, rn),
                             xml, _re.S)
            if not cm:
                continue
            if ">%s<" % city in cm.group(3):
                continue
            attrs = (cm.group(1) + cm.group(2)).replace(' t="s"', "")
            xml = xml[:cm.start()] + '<c%s><is><t>%s</t></is></c>' % (attrs, city) \
                + xml[cm.end():]
            changed += 1
        blobs[sp] = xml.encode("utf-8")
    if not changed:
        return 0
    tmp = path + ".tmp_city"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in blobs.items():
            z.writestr(n, data)
    os.replace(tmp, path)
    return changed


def main():
    # ⓪ **夹具已存在 ⇒ 只做「城市就地修正」**（最小改动）
    #    理由见 :func:`_fix_city_in_place` 的 docstring（重建产物与历史夹具不等价，
    #    会让改名变体 E2E 判红）。openpyxl 重建只作为「夹具缺失」时的兜底。
    # 【变异探针开关】FORCE_REBUILD=1 ⇒ 跳过「就地修正」直接重建。
    # 生产**永远**不要设它（重建产物与历史夹具不等价 ⇒ 真机 E2E 会判红）。
    _force_rebuild = os.environ.get("MONITOR_RENAME_VARIANT_FORCE_REBUILD") == "1"
    if os.path.exists(OUT) and not _force_rebuild:
        n = _fix_city_in_place(OUT, DEFAULT_WEATHER_CITY)
        print("夹具已存在 ⇒ 只就地修正城市：%d 格 → %r（未重建，避免与历史夹具不等价）"
              % (n, DEFAULT_WEATHER_CITY))
        js, _raw = tm._read_bin_js(OUT)
        print("=== 变体宏自检 ===")
        print("  is_patched:", tm.is_patched(js))
        print("产出:", OUT)
        return OUT
    if _force_rebuild:
        print("  [变异探针] FORCE_REBUILD=1 ⇒ 走重建路径（该产物**不等价**于历史夹具）")

    print("加载 模板.xlsm ...")
    wb = openpyxl.load_workbook(TPL, data_only=False, keep_vba=False)

    # 1) 改名配置表
    assert "_WeatherConfig" in wb.sheetnames, "源模板缺少 _WeatherConfig"
    wb["_WeatherConfig"].title = CONFIG_NEW
    print("  配置表 ->", CONFIG_NEW)

    # 2) 改名全部监测表
    renamed = []
    for old, new in MONITOR_MAP.items():
        if old in wb.sheetnames:
            wb[old].title = new
            renamed.append(new)
    print("  监测表改名 %d 张: %s" % (len(renamed), renamed))

    # 3) 数据长度：扩展 B1-地表垂直位移 行数（追加 5 个测点）
    ws = wb[MONITOR_MAP["地表垂直位移"]]
    start = ws.max_row + 1  # 末尾（含既有空行）之后追加
    for i in range(5):
        r = start + i
        ws.cell(row=r, column=1, value="D1-X%d" % (i + 1))   # 点号
        ws.cell(row=r, column=2, value=0.0)                  # 初始值
    print("  数据长度扩展 %s: %d -> %d 行" % (MONITOR_MAP["地表垂直位移"], ws.max_row - 5, start + 4))

    # 4) 新增改名后的天气表（行1 含天气类关键词，供内容指纹识别）
    if WEATHER_NEW in wb.sheetnames:
        del wb[WEATHER_NEW]
    wws = wb.create_sheet(WEATHER_NEW)
    headers = ["日期", "天气", "气温", "城市", "降水量", "风速", "日照"]
    for c, h in enumerate(headers, start=1):
        wws.cell(row=1, column=c, value=h)
    # 填两行示例数据，避免空表被判异常
    for rr in (2, 3):
        wws.cell(row=rr, column=1, value="2026/8/%d" % rr)
        wws.cell(row=rr, column=2, value="晴")
        wws.cell(row=rr, column=3, value=30)
        wws.cell(row=rr, column=4, value=DEFAULT_WEATHER_CITY)
    print("  新增天气表 ->", WEATHER_NEW, "（行1 头:", headers, "）")

    # 5) 关闭天气自动处理（BATCH_WEATHER=false），避免宏在变体上触碰天气引擎路径
    cfg = wb[CONFIG_NEW]
    for r in range(1, cfg.max_row + 1):
        if cfg.cell(row=r, column=1).value == "BATCH_WEATHER":
            cfg.cell(row=r, column=3, value="false")
            print("  配置表 BATCH_WEATHER -> false")
            break

    # 6) 保存（宏会被剥离）
    if os.path.exists(OUT):
        os.remove(OUT)
    wb.save(OUT)
    print("  已保存变体（暂不含宏）:", OUT)
    print("  ⚠⚠ **重建告警**：本产物是「donor 的改名版」，与历史夹具"
          "（跑过若干轮的工作簿）**不等价** —— 历史夹具的监测表行1 有 **3 个日期列**，"
          "重建产物只有 2 个（第 3 个是公式）⇒ 宏判定日期列错乱 ⇒ "
          "`verify_rename_e2e.py` 会报 com_error -2147352567。"
          "⇒ 正常流程**不要重建**（夹具已存在时本脚本只做城市就地修正）。")

    # 6b) **去掉 openpyxl 写死的 ``activeTab="0"``**（2026-10-23 真机实证）
    #     ⚠ 为什么必须做：openpyxl 存盘会写 ``<workbookView ... activeTab="0">``
    #       ⇒ WPS 打开时**活动表 = 第 0 张**（"B1-地表垂直位移"）
    #       ⇒ 宏的天气步（取 ``app.ActiveSheet``）跑在**监测表**上
    #       ⇒ 真机实测：改名变体 E2E 报 ``com_error -2147352567``（宏在监测表里
    #         找不到日期列而抛错）。
    #     ⇒ 这里用 **zip 手术**只改 ``xl/workbook.xml`` 的 ``workbookView``，
    #       去掉 ``activeTab``（回到 WPS 默认 = 无 activeTab），
    #       其余部件逐字节保留。
    _strip_active_tab(OUT)

    # 7) 回注已修好的宏（来自 模板.xlsm，含正确注入的 RECOG 函数）
    inj = tm.inject_macro_from_donor(OUT, TPL)
    print("  宏注入:", inj)
    rel = tm.ensure_macro_relationship(OUT)
    print("  宏关系:", rel)

    # 7b) 打到**当前世代**。
    #
    # 为什么不靠 donor 带着走：``data/templates/模板.xlsm`` 刻意停留在旧世代
    # （它是"用户手上的老模板"的模拟对象，用来覆盖运行期自动重打那条路径）。
    # 但本变体的用途是**识别**（改名后的表/配置识别），不该顺带引入
    # "运行时被自动重打"这个额外变量 —— 那会让夹具内容在每次真机跑里变化，
    # 现场也就不可复现了。
    # 判据：``tools/_verify_fixture_generation.py`` 盯「基准夹具是否当前世代」。
    from monitor_tool.core.template_patch import repair_macro as _repair_generation

    _gen = _repair_generation(OUT)
    print("  补丁世代:", "ok" if (_gen.get("after") or {}).get("ok") else "未成功")

    # 8) 自检
    js, raw = tm._read_bin_js(OUT)
    print("=== 变体宏自检 ===")
    print("  is_patched:", tm.is_patched(js))
    print("  function MF_IsAuxSheet(ws) 定义:", "function MF_IsAuxSheet(ws)" in js)
    print("  function MF_FindConfigSheet(wb) 定义:", "function MF_FindConfigSheet(wb)" in js)
    print("  Sheets(\"_WeatherConfig\") 残留:", js.count('Sheets("_WeatherConfig")'))
    print("产出:", OUT)
    return OUT


if __name__ == "__main__":
    main()
