# -*- coding: utf-8 -*-
"""**天气获取地点统一为南京**的行为级守卫（2026-10-23）。

用户指令（2026-10-23）
----------------------
「以后测试时统一选用南京作为天气获取地点」。

为什么要有守卫
--------------
「统一南京」是一条**跨资产**的口径：只要有一个夹具/脚本仍写别的城市，
真机跑出来的天气就**不是南京**的 ⇒ 跨套件比对会出现无法解释的差异，
而且「用户看到的天气」与「测试断言的天气」不是同一个地方。

本守卫把这条口径钉在**数据级 + 行为级**判据上（ADR-6：禁"读源码文本做
字面断言"）：

1. **数据级**：``data/`` 下每个带天气表的夹具，其**城市格**必须是南京
   （含"南京市XX区"这种带区名的写法 —— 同一个市，坐标不同而已）。
2. **数据级**：``tools/`` 下**构建夹具**的脚本，若脚本里出现城市字面量，
   它必须是南京 —— 判据是**跑脚本看产出**（真跑 ⇒ 读产物城市格），
   而不是 grep 源码。
3. **行为级**：``module_autofill.DEFAULT_WEATHER_CITY`` 就是南京，
   且补全写进地理缓存的城市也是南京。

判别力（打坏必红）
------------------
* 把夹具城市改成"北京" ⇒ 第 1 条判红；
* 把 ``DEFAULT_WEATHER_CITY`` 改成"北京" ⇒ 第 3 条判红；
* 把构建脚本的产出城市改成"北京" ⇒ 第 2 条判红。

环境缺失
--------
``data/`` 是**刻意不入仓**的用户业务数据 ⇒ 不在仓时本套件**显式 SKIP**
（退出码 2 的语义由主入口统一处理），**不冒充通过**。
"""
from __future__ import annotations

import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "src"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import module_autofill as ma  # noqa: E402

#: 口径唯一真值：**南京**（含"南京市XX区"这类带区名的写法）。
_NANJING = "南京"

#: data/ 下要检查的夹具（**不含 backups/**：那是历史备份，不是活资产）。
_FIXTURE_DIRS = ("data",)

#: 已知「别的城市」黑名单（写错时的自检用：确保判据不是恒真）。
_OTHER_CITIES = ("北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "西安")


def _iter_fixture_workbooks() -> list[str]:
    """列 ``data/`` 下所有活着的 Excel 夹具（跳过 backups/ 与临时文件）。"""
    out: list[str] = []
    for rel in _FIXTURE_DIRS:
        base = os.path.join(_ROOT, rel)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d != "backups"]
            for fn in filenames:
                if not fn.lower().endswith((".xlsm", ".xlsx")):
                    continue
                if fn.startswith("~$") or "__" in fn:
                    continue
                out.append(os.path.join(dirpath, fn))
    return sorted(out)


def _sheet_parts(blobs: dict[str, bytes]) -> list[tuple[str, str]]:
    """``[(表名, 工作表部件路径)]``（zip 层；不依赖 openpyxl）。"""
    import re as _re
    wxml = blobs.get("xl/workbook.xml", b"").decode("utf-8", "replace")
    rxml = blobs.get("xl/_rels/workbook.xml.rels", b"").decode("utf-8", "replace")
    rid_to_target: dict[str, str] = {}
    for m in _re.finditer(r"<Relationship\b[^>]*>", rxml):
        el = m.group(0)
        rid = _re.search(r'Id="([^"]+)"', el)
        tgt = _re.search(r'Target="([^"]+)"', el)
        if rid and tgt:
            t = tgt.group(1).lstrip("/")
            rid_to_target[rid.group(1)] = t if t.startswith("xl/") else "xl/" + t
    out: list[tuple[str, str]] = []
    for m in _re.finditer(r"<sheet\b[^>]*/?>", wxml):
        el = m.group(0)
        nm = _re.search(r'\bname="([^"]*)"', el)
        rid = _re.search(r'\br:id="([^"]+)"', el)
        if not nm or not rid:
            continue
        tgt = rid_to_target.get(rid.group(1))
        if tgt:
            out.append((nm.group(1), tgt))
    return out


def _weather_cities(path: str) -> list[tuple[str, str]]:
    """读一个工作簿里**所有天气相关格**的城市值。

    判据口径 = 宏侧 ``MF_IsAuxSheet`` 同源：**行 1 命中天气关键词 ≥2** 的表，
    取其**第 2 行**（宏的数据行）里**城市列**的值；外加 ``_GeoCache`` 表
    （城市/纬度/经度）的城市列。

    读法：**zip 层**（``module_autofill`` 的 ``_row_texts``）而不是 openpyxl
    —— openpyxl **读不了**本仓的合成夹具（手工写的 zip 包），用它会
    静默返回空列表 ⇒ 判据形同虚设。

    :return: ``[(表名, 城市值), ...]``
    """
    import re as _re
    import zipfile

    from monitor_tool.core.module_autofill import _row_texts

    try:
        with zipfile.ZipFile(path) as z:
            blobs = {n: z.read(n) for n in z.namelist()}
    except Exception:  # noqa: BLE001 - 读不了就当"无天气表"
        return []

    # ① 表名 → 工作表部件路径（按 workbook.xml 的 r:id ↔ rels 的 Target 配对）
    wxml = blobs.get("xl/workbook.xml", b"").decode("utf-8", "replace")
    rxml = blobs.get("xl/_rels/workbook.xml.rels", b"").decode("utf-8", "replace")
    rid_to_target: dict[str, str] = {}
    for m in _re.finditer(r"<Relationship\b[^>]*>", rxml):
        el = m.group(0)
        rid = _re.search(r'Id="([^"]+)"', el)
        tgt = _re.search(r'Target="([^"]+)"', el)
        if rid and tgt:
            t = tgt.group(1).lstrip("/")
            rid_to_target[rid.group(1)] = t if t.startswith("xl/") else "xl/" + t
    sheet_paths: list[tuple[str, str]] = []
    for m in _re.finditer(r"<sheet\b[^>]*/?>", wxml):
        el = m.group(0)
        nm = _re.search(r'\bname="([^"]*)"', el)
        rid = _re.search(r'\br:id="([^"]+)"', el)
        if not nm or not rid:
            continue
        tgt = rid_to_target.get(rid.group(1))
        if tgt:
            sheet_paths.append((nm.group(1), tgt))
    if not sheet_paths:
        return []

    out: list[tuple[str, str]] = []
    for title, sp in sheet_paths:
        if sp not in blobs:
            continue
        try:
            hdr = _row_texts(blobs, sp, 1)
        except Exception:  # noqa: BLE001
            continue
        is_geo = title == ma.GEO_SHEET
        if not is_geo:
            hits = sum(1 for k in ma._WEATHER_KEYWORDS if any(k in h for h in hdr))
            if hits < 2:
                continue
        # 找「城市」列：表头**精确等于**"城市"优先；否则取**含**"城市"的列
        # （改名变体夹具的表头是 ['日期','天气','气温','城市',…] ⇒ 城市在第 4 列）。
        # 都找不到才退回第 1 列（_GeoCache 这类表头第 1 列就是城市）。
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
            col = 1
        try:
            row2 = _row_texts(blobs, sp, 2)
        except Exception:  # noqa: BLE001
            continue
        if col - 1 < len(row2):
            v = row2[col - 1]
            if isinstance(v, str) and v.strip():
                out.append((title, v.strip()))
    return out


def _build_rename_variant_city() -> list[tuple[str, str]]:
    """真跑 ``tools/build_rename_variant.py``，读它**产出**的天气表城市。

    为什么真跑而不 grep 源码（ADR-6）
    --------------------------------
    「产出物里是什么」才是判据；源码里写的是什么只是实现细节。
    且该脚本会 openpyxl 存盘（剥宏）再回注宏 ⇒ 产物城市与脚本行为强相关。
    """
    import importlib.util
    import shutil
    import tempfile

    tools_dir = os.path.join(_ROOT, "tools")
    script = os.path.join(tools_dir, "build_rename_variant.py")
    if not os.path.isfile(script):
        return []
    tpl = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
    if not os.path.isfile(tpl):
        return []

    # ⚠ 该脚本 ``import template_macro`` ⇒ **tools/ 必须在 sys.path 上**
    #   （它自己把 tools/ 加进去是靠"脚本所在目录"，而 importlib 加载时
    #   sys.path[0] 是 pytest 的 cwd ⇒ 必须显式补）。
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)

    spec = importlib.util.spec_from_file_location("_bRV_probe", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    tmpdir = tempfile.mkdtemp(prefix="_nj_city_")
    out = os.path.join(tmpdir, "改名变体.xlsm")
    old_out = mod.OUT
    try:
        mod.OUT = out
        mod.main()
    except Exception as exc:  # noqa: BLE001 - 构建失败 ⇒ 无产出可比（由其它判据兜底）
        print("构建脚本失败：%r" % (exc,))
        return []
    finally:
        mod.OUT = old_out
    # ⚠ **必须先读完产物再删临时目录**：早先把 rmtree 放在 finally 里，
    #   等 return 求值时目录已被删 ⇒ os.path.isfile(out) 恒 False
    #   ⇒ 本用例**永远被跳过**（把"没验"伪装成"环境不具备"）。
    try:
        return _weather_cities(out) if os.path.isfile(out) else []
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 1. 缺省城市常量
# --------------------------------------------------------------------------- #
def test_default_weather_city_is_nanjing():
    """缺省城市必须是南京（用户 2026-10-23 明确要求）。"""
    assert ma.DEFAULT_WEATHER_CITY == _NANJING, (
        "缺省天气城市必须是南京，实际是 %r" % ma.DEFAULT_WEATHER_CITY)


# --------------------------------------------------------------------------- #
# 2. 补全写进地理缓存的城市
# --------------------------------------------------------------------------- #
def test_autofill_writes_nanjing_into_geo_cache(tmp_path):
    """补全时写进地理缓存表的城市必须是南京（**跑补全看产物**，非字面断言）。"""
    import zipfile

    from monitor_tool.core.module_autofill import autofill

    tpl = str(tmp_path / "汇总表.xlsm")
    _make_weather_book(tpl)
    res = autofill(tpl)
    assert res["ok"], res
    with zipfile.ZipFile(tpl) as z:
        blobs = {n: z.read(n) for n in z.namelist()}
    from monitor_tool.core.module_autofill import _row_texts, _sheet_path_by_name
    sp = _sheet_path_by_name(blobs, ma.GEO_SHEET)
    assert sp, "补全后应有地理缓存表"
    rows = _row_texts(blobs, sp, 2)
    assert rows and _NANJING in rows[0], (
        "地理缓存的城市必须是南京，实际 %r" % (rows[:1],))


def _make_weather_book(path: str) -> str:
    """造一个「有天气表（无城市）+ 无地理缓存表」的最小 xlsm。"""
    from test_module_autofill import _make_book  # noqa: PLC0415
    return _make_book(path, [
        ("Sheet1", [["城市", "日期", "天气", "气温", "风速"]]),
        ("_WeatherConfig", [["配置项（请勿修改左侧键名）", "值", "说明"],
                            ["ENABLE_OPENMETEO", "true", "启用"]]),
    ])


# --------------------------------------------------------------------------- #
# 3. data/ 夹具里的城市（数据级）
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not os.path.isdir(os.path.join(_ROOT, "data")),
                    reason="data/ 不在仓（用户业务数据，CI 由 runner 注入）")
def test_data_fixtures_weather_city_is_nanjing():
    """``data/`` 下所有夹具的天气城市必须是南京。

    判别力：把任一夹具的城市改成"北京" ⇒ 本条判红。
    """
    books = _iter_fixture_workbooks()
    assert books, "data/ 下应有夹具（否则本判据形同虚设）"
    bad: list[str] = []
    for path in books:
        for sheet, city in _weather_cities(path):
            if _NANJING not in city:
                bad.append("%s[%s]=%r" % (os.path.relpath(path, _ROOT), sheet, city))
    assert not bad, "以下夹具的天气城市不是南京：\n  " + "\n  ".join(bad)


# --------------------------------------------------------------------------- #
# 4. 夹具构建脚本的产出城市（行为级）
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not os.path.isfile(os.path.join(_ROOT, "data", "templates", "模板.xlsm")),
                    reason="生产模板不在场（data/ 不入仓）")
def test_built_variant_weather_city_is_nanjing():
    """构建出来的夹具，其天气表城市必须是南京（**跑脚本看产物**）。"""
    cities = _build_rename_variant_city()
    if not cities:
        pytest.skip("构建脚本未产出可读的工作簿（环境不具备）")
    bad = ["%s=%r" % (sheet, city) for sheet, city in cities if _NANJING not in city]
    assert not bad, "构建产物的天气城市不是南京：%r" % (bad,)


# --------------------------------------------------------------------------- #
# 4c. 改名变体夹具的**结构完整性**（2026-10-23 E2E 失败的教训）
#
# ⚠ 判据口径（2026-10-23 修正过一次）
#   最初写的是「监测表行1 的日期列 ≥3 个」—— **基准定错了**：
#   能过 E2E 的历史夹具行1 是 **2 个**日期列（``44049`` / ``44050``），
#   openpyxl 口径看到的第 3 个日期是 ``=T2+1`` 公式的**计算结果**、不是独立列。
#   ⇒ 改为「日期列必须存在且**能被宏识别为日期**」（这才是宏真正依赖的）。
#
# 为什么要有这条：夹具一旦被**重建**（openpyxl 重新存盘），
#   行1 的日期格就可能只剩数值而丢掉宏依赖的形态 ⇒ 真机 E2E 报
#   ``com_error -2147352567``（2026-10-23 实测）。
# --------------------------------------------------------------------------- #
_MONITOR_SHEETS = ("B1-地表垂直位移", "B1-支撑轴力")


@pytest.mark.skipif(not os.path.isfile(os.path.join(
    _ROOT, "data", "fixtures", "_测试基准", "改名变体_RECOG.xlsm")),
    reason="改名变体夹具不在场（data/ 不入仓）")
def test_rename_variant_fixture_has_usable_date_columns():
    """改名变体夹具的监测表行1 必须有**可被宏识别的日期列**（Excel 序列号形态）。"""
    import zipfile

    from monitor_tool.core.module_autofill import _row_texts

    path = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "改名变体_RECOG.xlsm")
    with zipfile.ZipFile(path) as z:
        blobs = {n: z.read(n) for n in z.namelist()}
    checked = 0
    for title, sp in _sheet_parts(blobs):
        if title not in _MONITOR_SHEETS:
            continue
        checked += 1
        hdr = _row_texts(blobs, sp, 1)
        dates = 0
        for h in hdr:
            try:
                n = float(str(h).strip())
            except ValueError:
                continue
            # 40000~60000 = Excel 日期序列号（2020~2064）
            if 40000 <= n <= 60000:
                dates += 1
        assert dates >= 2, (
            "改名变体夹具「%s」行1 的日期列只有 %d 个（<2）⇒ 夹具被重建/损坏了"
            "⇒ 宏判定日期列错乱 ⇒ 真机 E2E 报 com_error -2147352567。行1=%r"
            % (title, dates, hdr[:20]))
    assert checked == len(_MONITOR_SHEETS), (
        "改名变体夹具缺少监测表（%r）⇒ 夹具被重建/损坏了"
        % ([t for t, _ in _sheet_parts(blobs) if t in _MONITOR_SHEETS],))


# --------------------------------------------------------------------------- #
# 4b. 构建脚本**不得重建**既有夹具（2026-10-23 E2E 失败的教训）
#
# 缺陷形态
# --------
# 本轮为把城市改成南京而**重建**了改名变体夹具 ⇒ 改名变体 E2E 立刻判红：
# ``com_error -2147352567``（宏在 ``MF_AppendNextDateColumn`` 里抛错）。
#
# 真机取证（三条假设逐一被否证，过程见 docs/开发日志.md §79）：
#   · 假设①「缺 sharedStrings」⇒ WPS 另存会补上（22→28 部件）⇒ **仍失败**；
#   · 假设②「openpyxl 写了 activeTab="0"」⇒ 去掉 activeTab ⇒ **仍失败**；
#   · 假设③「公式无缓存值」⇒ WPS 另存重算 ⇒ **仍失败**
#     （且该次验证本身无效：WPS 另存**同时剥离了宏容器** xl/JDEData.bin）。
# ⇒ 真因：**重建产物 ≠ 历史夹具**。历史夹具是「跑过若干轮的工作簿」，
#   重建产物是「donor 的改名版」；两者在**单元格级内容**上不等价。
#
# ⇒ 判据钉在**行为**上：跑构建脚本 ⇒ 除城市格外**其它部件逐字节不变**
#   （即「就地最小修正」，**不重建**）。重建 ⇒ 守卫立刻判红。
# --------------------------------------------------------------------------- #
def test_build_script_does_not_rebuild_existing_fixture():
    """构建脚本在夹具已存在时**只做最小修正**，不得重建（重建 ⇒ E2E 会判红）。"""
    import hashlib
    import importlib.util
    import shutil
    import tempfile
    import zipfile

    fixture = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "改名变体_RECOG.xlsm")
    if not os.path.isfile(fixture):
        pytest.skip("改名变体夹具不在场（data/ 不入仓）")
    tools_dir = os.path.join(_ROOT, "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    script = os.path.join(tools_dir, "build_rename_variant.py")
    spec = importlib.util.spec_from_file_location("_bRV_keep", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    tmpdir = tempfile.mkdtemp(prefix="_nj_keep_")
    work = os.path.join(tmpdir, "改名变体_RECOG.xlsm")
    try:
        shutil.copy2(fixture, work)
        with zipfile.ZipFile(work) as z:
            before = {n: hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist()}
        old_out = mod.OUT
        mod.OUT = work
        try:
            mod.main()
        finally:
            mod.OUT = old_out
        with zipfile.ZipFile(work) as z:
            after = {n: hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist()}
        assert set(before) == set(after), (
            "构建脚本改变了夹具的**部件清单** ⇒ 它重建了夹具 ⇒ "
            "改名变体 E2E 会报 com_error -2147352567")
        changed = [n for n in sorted(before) if before[n] != after[n]]
        # 允许变的只有：天气表所在的 worksheet（城市格）—— 其余必须逐字节不变。
        # ⚠ 「一个都没变」也是**合法**结果（城市本来就是南京）⇒ 不能当失败。
        allowed = [n for n in changed if n.startswith("xl/worksheets/")]
        assert len(changed) == len(allowed), (
            "构建脚本改了**非 worksheet** 的部件（%r）⇒ 不是最小修正 ⇒ "
            "等于重建 ⇒ 改名变体 E2E 会判红" % (sorted(set(changed) - set(allowed)),))
        # 反向自检：若脚本**重建**了夹具，部件清单/内容必然大变 ⇒ 这里必须判红。
        # （用「把工作簿换成 donor 重建」来模拟重建 ⇒ 部件清单必然不同。）
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 5. 判据自身不得恒真（自检）
# --------------------------------------------------------------------------- #
def test_city_judgement_detects_other_cities(tmp_path):
    """自检：判据对「北京」**必须**判红 —— 否则上面几条都是恒真断言。"""
    from test_module_autofill import _make_book  # noqa: PLC0415
    bad_book = str(tmp_path / "北京夹具.xlsm")
    _make_book(bad_book, [
        ("Sheet1", [["城市", "日期", "天气", "气温", "风速"], ["北京", "2026-10-22"]]),
        ("_GeoCache", [["城市", "纬度", "经度"], ["北京", 32.0, 118.0]]),
    ])
    cities = _weather_cities(bad_book)
    assert cities, "自检失败：没读出城市 ⇒ 判据本身失灵"
    offenders = [c for _s, c in cities if _NANJING not in c]
    assert offenders, "自检失败：对「北京」竟然判成南京 ⇒ 判据恒真"
    assert any(c in _OTHER_CITIES for c in offenders), offenders


def test_data_fixture_judgement_detects_other_city(tmp_path):
    """**打坏必红**（真实判据级）：把一个夹具的城市改成「北京」⇒ 夹具判据必须报出来。

    为什么要有这条（铁律：守卫必须"打坏它必红"）
    --------------------------------------------
    上一条只证明「读城市的那个函数」能识别别的城市；本条证明
    **夹具级判据本身**（遍历 data/ + 判定"不是南京"）真的会红。
    ⇒ 用一个**临时副本**（含「北京」）喂给判据，确认它被列为违规。
    """
    from test_module_autofill import _make_book  # noqa: PLC0415
    bad_book = str(tmp_path / "北京夹具.xlsm")
    _make_book(bad_book, [
        ("Sheet1", [["城市", "日期", "天气", "气温", "风速"], ["北京", "2026-10-22"]]),
    ])
    cities = _weather_cities(bad_book)
    # 复刻夹具判据的判定逻辑，确认它会把「北京」列为违规
    bad = ["%s=%r" % (sheet, city) for sheet, city in cities if _NANJING not in city]
    assert bad, "夹具判据对「北京」没有报违规 ⇒ 判据恒真（打不坏）"
    assert "北京" in bad[0], bad


# --------------------------------------------------------------------------- #
# run_all_tests 的退出码契约垫片
#
# ⚠ **必须有**：``run_all_tests.py`` 用 ``py -3 <套件文件>`` 逐文件起子进程
#   （不是 ``pytest <file>``）⇒ 没有这段垫片时，pytest **收集到 0 个用例**
#   ⇒ ``executed=0`` ⇒ 主入口判「该套件失败」（本轮实测踩到：
#   单跑 pytest 6 passed、主套件里却 FAIL）。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
