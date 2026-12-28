# -*- coding: utf-8 -*-
"""K12 · 运行前 JSA 宏丢失硬校验（2026-09-02）。

背景：模板宏是 WPS 专有 JSA（``xl/JDEData.bin``）。用 Microsoft Excel 打开
并另存该 xlsm 会**静默剥离**此部件。此后 run_core 的宏名解析
（``_read_bin_text`` 返回空串 → 兜底为默认宏名）完全不察觉，会照常启动 WPS、
调用一个不存在的宏，最终给出与「宏丢失」无关的报错。

本套件的重点是**防误报边界**：``check_macro_lost`` 只在能确证这是一份 xlsm
时才下断言，其余一律放行交给下游自然报错。这条边界必须被测试钉死，否则
"防误报"只是注释里的一句承诺。

2026-10-07 迁 pytest（R1 第三批）
--------------------------------
原为单个大 `main()` + 本地 `check(name, cond, extra)` + `PASS/FAIL` 计数器。迁移要点：

* **19 条断言一条不少、描述逐字保留**（`check` 的 name 成为 assert 的 msg）。
* 原本一整块 `main()` 按其自身分节注释拆成 7 个 test 函数，失败时直接定位到
  「哪一条边界」，不必再翻 `失败明细`。
* 本文件的 `check` 是**谓词式**（`cond` 为真即过），与 `test_run_core_pure` 的
  等值式不同，故一律写成 `assert <cond>, <name>`；原 `extra` 参数并入 msg。
* 修掉资源泄漏：原用 `tempfile.mkdtemp()` 且从不清理（每次跑留一个 `k12_*` 目录，
  同 `test_readback_summary` 的 `rb_*`），改用 pytest `tmp_path` 由其回收。

运行：
  py -3 tests/test_macro_lost.py                  # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_macro_lost.py -q
"""
import os
import sys
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if os.path.join(_ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "src"))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import pytest  # noqa: E402

from monitor_tool.core.template_recog import (  # noqa: E402
    MACRO_LOST_HINT,
    check_macro_lost,
)


def _make_xlsm(path, with_macro=True, with_workbook=True, macro_text=None):
    """构造一份最小 xlsm（合法 zip）。with_workbook=False 用于模拟非 OOXML zip。"""
    with zipfile.ZipFile(path, "w") as z:
        if with_workbook:
            z.writestr("xl/workbook.xml", '<?xml version="1.0"?><workbook/>')
        if with_macro:
            z.writestr("xl/JDEData.bin", macro_text if macro_text is not None
                       else "function MF_AppendNextDateColumn(){}")
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
    return path


# ---- 阻断路径（确证宏已丢失）----
def test_blocking_when_macro_part_absent(tmp_path):
    p = _make_xlsm(str(tmp_path / "lost.xlsm"), with_macro=False)
    r = check_macro_lost(p)
    assert r is not None, "1. 合法 xlsm 缺 JDEData.bin → 阻断"
    assert isinstance(r, str) and "Excel" in r and "JSA" in r, \
        "2. 返回的是归因文案（含可执行指引）"
    assert r == MACRO_LOST_HINT, "3. 归因文案 = 模块常量 MACRO_LOST_HINT"


# ---- 放行路径：宏健在 ----
def test_pass_when_macro_present(tmp_path):
    p = _make_xlsm(str(tmp_path / "ok.xlsm"), with_macro=True,
                   macro_text="function MF_AppendNextDateColumn(){}")
    assert check_macro_lost(p) is None, "4. 宏健在 → 放行"


# ---- 放行路径：无法确证是 xlsm（防误报边界，本项目最关键的一组）----
def test_no_false_positive_when_not_provable_xlsm(tmp_path):
    # 4 字节占位文件：test_run_core_fake.py 正是这么造模板的，绝不能被误判
    # （原 check 的 extra 参数「占位文件被误判会打挂 fake 套件」在此保留为注释 ——
    #   描述必须与迁移前逐字一致，否则保真比对会判红）
    p = tmp_path / "placeholder.xlsm"
    p.write_bytes(b"PK\x03\x04")
    assert check_macro_lost(str(p)) is None, \
        "5. 非合法 zip（4 字节占位）→ 放行（防误报）"

    p = tmp_path / "empty.xlsm"
    p.write_bytes(b"")
    assert check_macro_lost(str(p)) is None, "6. 空文件 → 放行"

    p = tmp_path / "notzip.xlsm"
    p.write_bytes(b"this is definitely not a zip file at all")
    assert check_macro_lost(str(p)) is None, "7. 非 zip 内容 → 放行"

    # 是合法 zip 但没有 OOXML 工作簿部件 → 可能是 docx/pptx/普通 zip，无法确证
    p = tmp_path / "noxl.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("some/other.xml", "<x/>")
    assert check_macro_lost(str(p)) is None, \
        "8. 合法 zip 但无 xl/workbook.xml → 放行（非工作簿）"


# ---- 边界：路径不存在 / 空路径 ----
def test_path_boundaries(tmp_path):
    assert check_macro_lost(str(tmp_path / "nope.xlsm")) is None, \
        "9. 文件不存在 → 放行"
    assert check_macro_lost("") is None, "10. 空路径 → 放行"
    assert check_macro_lost(None) is None, "11. None 路径 → 放行"


# ---- 幂等 / 无副作用：校验不改动文件 ----
def test_readonly_no_side_effect(tmp_path):
    p = _make_xlsm(str(tmp_path / "intact.xlsm"), with_macro=True)
    before = os.path.getsize(p)
    check_macro_lost(p)
    assert os.path.getsize(p) == before, "12. 只读校验，不改动文件"


# ---- 真实场景复现：先有宏，再被「Excel 另存」剥离 ----
def test_reproduce_excel_resave_strip(tmp_path):
    p = str(tmp_path / "real.xlsm")
    _make_xlsm(p, with_macro=True)
    assert check_macro_lost(p) is None, "13. 剥离前：放行"
    # 模拟 Excel 另存：重写 zip 时不含 JDEData.bin
    os.remove(p)
    _make_xlsm(p, with_macro=False)
    assert check_macro_lost(p) is not None, "14. 模拟 Excel 另存剥离宏后：阻断"


# ---- 宏内容为空字符串也算存在（只判存在性，不判内容）----
def test_empty_macro_part_still_counts_as_present(tmp_path):
    p = _make_xlsm(str(tmp_path / "emptymacro.xlsm"), with_macro=True,
                   macro_text="")
    assert check_macro_lost(p) is None, \
        "15. JDEData.bin 存在但内容为空 → 放行（只判存在性，内容归 _verify_template_macro）"


# ---- 集成：闸门必须拦在 start_app 之前（不白启动 WPS）----
# 这是 K12 的设计目标本身：宏丢失时连 WPS 都不该起来。用「绊线 hooks」验证——
# 若 start_app 被调用即抛出哨兵异常，据此判定闸门是否真的前置。
class _Tripwire(Exception):
    """哨兵：证明控制流已越过闸门、进入了 start_app。"""


class TripwireHooks:
    def __init__(self):
        self.started = False

    def start_app(self):
        self.started = True
        raise _Tripwire("start_app 被调用（闸门未拦住）")

    def pdf_exporter(self, mode):
        return lambda *a, **k: True


def _try_run_core(path):
    from monitor_tool.core.run_core import RunConfig, run_core
    hooks = TripwireHooks()
    try:
        run_core(RunConfig(template_path=path, macro="MF_AppendNextDateColumn",
                           config_values={}, sheet_values={},
                           config_label_map={}),
                 _hooks=hooks)
    except _Tripwire:
        return "tripwire", hooks
    except RuntimeError as e:
        return ("runtime", str(e)), hooks
    except Exception as e:  # noqa: BLE001
        return ("other", "%s: %s" % (type(e).__name__, e)), hooks
    return None, hooks


def test_gate_blocks_before_start_app(tmp_path, monkeypatch):
    # 密封性：不碰真实窗口。2026-10-16：改用 monkeypatch 安装（自动还原）——
    # 原来裸调 install_inert_win32() 会永久替换 wps_window.win32gui 属性，
    # 单进程 pytest tests 时污染同进程后续套件。
    from _win32_stub import InertWin32Gui

    import monitor_tool.wps.wps_window as _ww

    monkeypatch.setattr(_ww, "win32gui", InertWin32Gui())

    # 宏丢失的合法 xlsm → 必须抛 RuntimeError，且 start_app 未被调用
    p = _make_xlsm(str(tmp_path / "gate_lost.xlsm"), with_macro=False)
    res, hooks = _try_run_core(p)
    assert isinstance(res, tuple) and res[0] == "runtime", \
        "16. run_core 在宏丢失时抛 RuntimeError"
    assert isinstance(res, tuple) and res[1] == MACRO_LOST_HINT, \
        "17. 抛出的正是归因文案"
    assert hooks.started is False, \
        "18. 闸门前置：start_app 未被调用（不白启动 WPS）"

    # 对照：宏健在 → 闸门放行，控制流正常走到 start_app（抛出哨兵即证明）。
    # 【E13 · 2026-10-14】run_core 的 TZFIX 预检已从「告警」升级为硬闸（未打补丁的
    # 原装宏在真实模板上会令 WPS 崩溃 + COM 永久阻塞，faulthandler 真机取证），
    # 故对照夹具的宏文本必须满足**完整 TZFIX 判据**（标记 + _mfDateToSerial 定义 +
    # 单列表头序列号写法），否则会被新硬闸正确拦下（那正是硬闸的本职）。
    p = _make_xlsm(str(tmp_path / "gate_ok.xlsm"), with_macro=True,
                   macro_text="function MF_AppendNextDateColumn(){}\n"
                              "// [TZFIX-BATCH-V1] 表头必须写序列号\n"
                              "function _mfDateToSerial(d) {}\n"
                              "    hdrCell.Value2 = _mfDateToSerial(date);\n")
    res, hooks = _try_run_core(p)
    assert res == "tripwire" and hooks.started is True, \
        "19. 对照：宏健在且 TZFIX 完整时闸门放行（控制流抵达 start_app）"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码；
#   pytest 形态下没有垫片则「导入即空跑、exit 0」= 看起来全绿而实际零断言运行。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header", "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------------------
# §409：识别层的打分/选优/排除/宏体检边界（算子级变异首跑 22/72，50 个存活体）
#   假工作簿只暴露 sheetnames + __getitem__（走 _iter_sheets 的 openpyxl 分支）；
#   指纹函数用 monkeypatch 换成按表名返回值 —— 这样"命中数"是精确可控的输入。
# ---------------------------------------------------------------------------
class _FakeWs:
    def __init__(self, name):
        self.Name = name


class _FakeWb:
    def __init__(self, names):
        self.sheetnames = list(names)
        self._sheets = {n: _FakeWs(n) for n in names}

    def __getitem__(self, name):
        return self._sheets[name]


def _patch_hits(monkeypatch, cfg=None, wx=None):
    from monitor_tool.core import template_recog as tr

    cfg = cfg or {}
    wx = wx or {}
    monkeypatch.setattr(tr, "_config_hits", lambda ws: cfg.get(ws.Name, 0))
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: wx.get(ws.Name, 0))
    return tr


def test_fingerprint_threshold_includes_exactly_two_hits(monkeypatch):
    """两类指纹的门槛是「≥2」，恰好 2 必须命中（写 `>` 会漏掉最常见形态）。

    缺陷背景（§409 存活体 cmp-002 / cmp-003 / cmp-005）：`>= _MIN_HITS` 写成 `>`、
    `_pick` 的 `h >= min_hits` 写成 `>` ⇒ 恰好命中 2 个关键词的表一律不入选
    ⇒ 配置表/天气表认不出 ⇒ 参数写不进去、天气表被重复补建。
    """
    tr = _patch_hits(monkeypatch)
    ws = _FakeWs("X")
    monkeypatch.setattr(tr, "_config_hits", lambda _ws: 2)
    assert tr._is_config_sheet(ws) is True, "命中数恰为 2 必须算配置表"
    monkeypatch.setattr(tr, "_weather_hits", lambda _ws: 2)
    assert tr._is_weather_sheet(ws) is True
    chosen, cands = tr._pick([("X", 2)], {"X"}, min_hits=2)
    assert chosen == "X" and len(cands) == 1, "选优门槛同样是 ≥（不是 >）"


def test_score_sheets_counts_real_hits_and_reports_failed(monkeypatch):
    """打分必须取指纹真值，且**算失败的表单独记账**（不能与"命中 0"混为一谈）。

    缺陷背景（§409 存活体 bool-002 / bool-003 / cmp-004 / bool-004）：
      · `int(_config_hits(ws) or 0)` 的 `or` 写成 `and` ⇒ 任何真分数都变 **0**
        ⇒ 所有表都判"无指纹"，配置表/天气表识别全体失效；
      · `if _bad and failed_out is not None` 的 `and`→`or` / `is not`→`is`
        ⇒ 没传 failed_out 时去 append（AttributeError），或真失败时不记账
        ⇒ 调用方拿快照省算时把"没验过"的表当成正常数据表（本仓头号假绿形态）。
    """
    tr = _patch_hits(monkeypatch)

    def _cfg(ws):
        if ws.Name == "BAD":
            raise ValueError("boom")
        return 2

    monkeypatch.setattr(tr, "_config_hits", _cfg)
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: 3)
    failed: list = []
    scores = tr.score_sheets(_FakeWb(["GOOD", "BAD"]), failed_out=failed)
    assert scores["config"] == [("GOOD", 2), ("BAD", 0)], (
        "真分数必须保留，失败记 0；实际=%r" % (scores["config"],))
    assert scores["weather"] == [("GOOD", 3), ("BAD", 3)]
    assert failed == ["BAD"], "读不出来的表必须单独报出；实际=%r" % (failed,)
    # 不传 failed_out 时行为不变（不许 AttributeError）
    assert tr.score_sheets(_FakeWb(["GOOD"]))["config"] == [("GOOD", 2)]


def test_pick_prefers_known_name_then_hits_and_warns_only_on_ambiguity(monkeypatch):
    """选优：已知名优先于高分陌生名；**单候选**不许报歧义。

    缺陷背景（§409 存活体 cmp-007 / cmp-009 / cmp-011 / cmp-013 / cmp-015 / cmp-016）：
      · `_pick` 排序键里 `0 if p[0] in known else 1` 写反 ⇒ 高分陌生表顶掉已知配置表；
      · `if chosen is not None` 写成 `is` ⇒ 内容探测命中时不返回它、改走常量名回退；
      · `if CONFIG_SHEET in names` / `if _WEATHER_FALLBACK in names` 写反
        ⇒ 内容没命中时也不回退（或反过来永远回退）；
      · 两处 `len(cands) > 1` 写成 `>=` ⇒ 单表也刷"指纹歧义"（狼来了）。
    """
    tr = _patch_hits(monkeypatch)
    # 已知名 hits 低、陌生名 hits 高 ⇒ 仍选已知名
    pairs = [("重命名配置表", 5), ("_WeatherConfig", 2)]
    chosen, cands = tr._pick(pairs, tr._CONFIG_KNOWN, 2)
    assert chosen == "_WeatherConfig", "已知名优先；实际=%r" % (chosen,)

    # 内容探测命中优先于常量名回退（两张表：一张真配置表 + 一张常量名空表）
    monkeypatch.setattr(tr, "_config_hits", lambda ws: 3 if ws.Name == "真配置" else 0)
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: 0)
    wb = _FakeWb(["真配置", "_WeatherConfig"])
    assert tr.detect_config_sheet(wb) == "真配置"
    # 内容没命中 ⇒ 回退常量名
    monkeypatch.setattr(tr, "_config_hits", lambda _ws: 0)
    assert tr.detect_config_sheet(wb) == "_WeatherConfig"
    # 天气侧同一组两条分支
    monkeypatch.setattr(tr, "_weather_hits", lambda ws: 3 if ws.Name == "真天气" else 0)
    wb2 = _FakeWb(["真天气", "天气查询"])
    assert tr.detect_weather_sheet(wb2) == "真天气"
    monkeypatch.setattr(tr, "_weather_hits", lambda _ws: 0)
    assert tr.detect_weather_sheet(wb2) == "天气查询"
    # 单候选 ⇒ 零告警（`>=` 会在这里刷两条假歧义）
    assert tr.recognition_warnings(wb) == [], "单候选不许报歧义；实际=%r" % (
        tr.recognition_warnings(wb),)


def test_detect_data_sheets_sentinel_and_fail_closed(monkeypatch):
    """`_UNSET` ≠ `None`；`scores` 缺 `failed` 必须回落实算（不许把"没验"当正常表）。

    缺陷背景（§409 存活体 cmp-017 / cmp-018 / cmp-019 / cmp-020 / cmp-021 / bool-005）：
      · `if cfg_name is _UNSET` / `weather_name is _UNSET` 的 `is not` 写成 `is`
        ⇒ 显式传 `None`（"已探测过、没有"）时又白跑一遍全表枚举（每次 read_only 表都要重解析 XML）；
      · `if scores is not None and failed is not None` 的 `and`→`or`
        ⇒ scores 在、failed 缺时直接用快照 ⇒ 打分失败的表被当普通数据表放行；
      · `elif scores is not None` 写反 ⇒ fail-closed 分支不再生效。
    """
    tr = _patch_hits(monkeypatch, cfg={"CONFIGCOPY": 3})
    probes: list = []
    monkeypatch.setattr(tr, "detect_config_sheet",
                        lambda _wb, **_k: probes.append("cfg") or "CONFIGCOPY")
    monkeypatch.setattr(tr, "detect_weather_sheet",
                        lambda _wb, **_k: probes.append("wx") or "天气查询")
    wb = _FakeWb(["CONFIGCOPY", "垂直位移"])

    # 显式 None = "已探测没有" ⇒ 不得再探测（用探针计数，不看结果——结果会被内容指纹排除）
    tr.detect_data_sheets(wb, cfg_name=None, weather_name=None)
    assert probes == [], "显式 None 时不得再调探测函数；实际=%r" % (probes,)
    # 对照：不传时必须探测一次（防"一律跳过"的恒真）
    tr.detect_data_sheets(wb)
    assert probes == ["cfg", "wx"], "不传时各探测一次；实际=%r" % (probes,)

    # 给了 scores 却不给 failed ⇒ 回落实算：CONFIGCOPY 靠实算被排除
    scores = {"config": [("CONFIGCOPY", 3), ("垂直位移", 0)],
              "weather": [("CONFIGCOPY", 0), ("垂直位移", 0)]}
    got = tr.detect_data_sheets(wb, cfg_name=None, weather_name=None, scores=scores)
    assert got == ["垂直位移"], (
        "scores 缺 failed 必须 fail-closed 回落实算并排除配置副本；实际=%r" % (got,))


def test_detect_data_sheets_exclusion_guards_are_not_or_flipped(monkeypatch):
    """三处排除判据的 `and`/`or` 不许写反——写反会把**所有表**都排除掉。

    缺陷背景（§409 存活体 cmp-022 / cmp-024 / cmp-025 / bool-009 / cmp-027 / cmp-028 /
    bool-010 / cmp-029 / bool-011 / cmp-030）：
      · `cfg_name is not None and name == cfg_name` → `or` ⇒ 有 cfg_name 时所有表都"命中"；
      · `weather_name is not None and name == weather_name` → `or` ⇒ 同上；
      · `failed is not None and name in failed` → `or` ⇒ 有 failed 集合时所有表都被判"验失败"抛错；
      · 两处指纹排除 `cfg>=2 or wx>=2` → `and`、`_is_config or _is_weather` → `and`
        ⇒ 只命中一种指纹的配置副本/天气表不再被排除 ⇒ 参数写进错误的表。
    """
    # 表名不带配置/天气语义，三条判据才互不混淆
    tr = _patch_hits(monkeypatch, cfg={})
    wb = _FakeWb(["表A", "表B"])

    # ① 排除名：只排除指定那张（写 `or` 会把两张都排除）
    assert tr.detect_data_sheets(wb, cfg_name="表A", weather_name=None) == ["表B"]
    assert tr.detect_data_sheets(wb, cfg_name=None, weather_name="表B") == ["表A"]

    # ② failed 集合：只让集合里的那张抛错（写 `or` 会让两张都抛）
    scores = {"config": [("表A", 0), ("表B", 0)],
              "weather": [("表A", 0), ("表B", 0)]}
    try:
        tr.detect_data_sheets(wb, cfg_name=None, weather_name=None,
                              scores=scores, failed={"表A"})
    except RuntimeError as e:
        assert "表A" in str(e), "必须是集合里那张抛错；实际=%r" % (str(e),)
    else:
        raise AssertionError("failed 里的表必须抛错（不许当普通数据表放行）")

    # ③ 只命中 config 的表也必须排除（`and` 写反会把它当数据表）
    monkeypatch.setattr(tr, "_config_hits", lambda ws: 3 if ws.Name == "表A" else 0)
    got = tr.detect_data_sheets(wb, cfg_name=None, weather_name=None,
                                scores={"config": [("表A", 3), ("表B", 0)],
                                        "weather": [("表A", 0), ("表B", 0)]},
                                failed=set())
    assert got == ["表B"], "命中配置指纹的表必须排除；实际=%r" % (got,)


def test_check_tzfix_patch_two_levels_and_unprovable_paths(monkeypatch):
    """TZFIX 两级告警 + 无法确证时放行，三处边界都不许写反。

    缺陷背景（§409 存活体 bool-016 / bool-017）：
      · `if not path or not os.path.exists(path)` 改成 `if path or ...`
        ⇒ 存在的模板一律提前放行 ⇒ 老模板的 TZFIX 告警永远不出现；
      · `if _TZFIX_SERIAL_FN not in text or _TZFIX_SINGLE_HEADER not in text` 的 `or`→`and`
        ⇒ 只缺单列表头归一（E08 现场，支撑轴力出现 #DIV/0!）时不告警。
    """
    from monitor_tool.core import template_recog as tr

    path = str(_make_xlsm(str(_tmp_path_for("tz.xlsm")), with_macro=True))
    # 完整 ⇒ None
    monkeypatch.setattr(tr, "_read_bin_text", lambda _p: (
        tr._TZFIX_MARKER + tr._TZFIX_SERIAL_FN + tr._TZFIX_SINGLE_HEADER))
    assert tr.check_tzfix_patch(path) is None
    # 无标记 ⇒ MISSING
    monkeypatch.setattr(tr, "_read_bin_text", lambda _p: "function X(){}")
    assert tr.check_tzfix_patch(path) == tr.TZFIX_MISSING_HINT
    # 有标记但只缺单列表头 ⇒ INCOMPLETE（`or`→`and` 会在这里放行）
    monkeypatch.setattr(tr, "_read_bin_text", lambda _p: (
        tr._TZFIX_MARKER + tr._TZFIX_SERIAL_FN))
    assert tr.check_tzfix_patch(path) == tr.TZFIX_INCOMPLETE_HINT
    # 无法确证（不存在 / 文本为空）⇒ 放行，不重复 K12 的阻断
    assert tr.check_tzfix_patch("") is None
    monkeypatch.setattr(tr, "_read_bin_text", lambda _p: "")
    assert tr.check_tzfix_patch(path) is None


def _tmp_path_for(name):
    """本文件多数用例用 tmp_path fixture；本条只需一个存在的占位路径。"""
    import pathlib
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp(prefix="tzfix_"))
    return d / name


def test_check_macro_current_reports_missing_and_shortens_long_lists(monkeypatch):
    """世代体检：缺项要报、恰好 3 项不许写"另有"、超过 3 项必须折叠计数。

    缺陷背景（§409 存活体 bool-018 / not-009 / not-010 / not-011 / cmp-041 / cmp-042 / not-012）：
      · `if not path or not os.path.exists(path)` 改成 `if path or ...` ⇒ 存在的模板全放行；
      · `if not text` 改成 `if text` ⇒ 有文本时直接返回 None（永远不查标记）；
      · `token not in text` 写成 `in` ⇒ 缺项清单整个反过来；
      · `if not missing` 删 `not` ⇒ 全齐时报缺 0 项；
      · `len(missing) <= 3` 写成 `<` ⇒ 恰好缺 3 项时多写一句「（另有 0 项）」。
    """
    from monitor_tool.core import template_recog as tr
    from monitor_tool.core.common import MACRO_PATCH_MARKERS

    path = str(_tmp_path_for("cur.xlsm"))
    with open(path, "wb") as fh:
        fh.write(b"x")
    all_tokens = [t for t, _d in MACRO_PATCH_MARKERS]
    assert len(all_tokens) >= 4, "夹具前提：标记清单至少 4 项"

    # 全齐 ⇒ None（缺 `not` 会在这里误报）
    monkeypatch.setattr(tr, "_read_bin_text", lambda _p: " ".join(all_tokens))
    assert tr.check_macro_current(path) is None

    # 恰好缺 3 项 ⇒ 报 3 项，且**不许**出现"另有"
    monkeypatch.setattr(tr, "_read_bin_text", lambda _p: " ".join(all_tokens[3:]))
    msg = tr.check_macro_current(path)
    assert msg and "缺 3 项" in msg, "缺项要报；实际=%r" % (msg,)
    assert "另有" not in msg, "恰好 3 项时不许折叠文案；实际=%r" % (msg,)

    # 缺全部 ⇒ 报总数且折叠（另有一项）
    monkeypatch.setattr(tr, "_read_bin_text", lambda _p: "")
    # 空文本按设计无法确证 ⇒ None；用"有文本但一个标记都没有"走缺项分支
    monkeypatch.setattr(tr, "_read_bin_text", lambda _p: "function X(){}")
    msg2 = tr.check_macro_current(path)
    assert msg2 and "缺 %d 项" % len(all_tokens) in msg2, "全缺要报；实际=%r" % (msg2,)
    assert "另有" in msg2, "超过 3 项必须折叠计数；实际=%r" % (msg2,)
    assert tr.check_macro_current("") is None, "无法确证的路径必须放行"


def test_resolve_run_macro_rejects_signature_match_without_zero_arg(monkeypatch):
    """指纹形的"一键…"宏若带参：不许被当成入口（O3：app.Run 静默无效）。

    缺陷背景（§409 存活体 bool-014）：``if m and m.group(1) in zero:`` 的 `and`
    写成 `or` ⇒ 正则匹配到带参的 `一键合并执行(x)` 就返回它
    ⇒ run_core 报 macro_ok=True、saved_ok=True 而 0/10 表产出（真机实测）。
    """
    from monitor_tool.core.template_recog import resolve_run_macro

    text = ("function MF_AddColumnsToSheets(a,b){}\n"
            "function 一键合并执行(x){}\n")
    # preferred 带参 ⇒ 不优先；指纹命中但带参 ⇒ 也不认 ⇒ 兜底 preferred
    assert resolve_run_macro(text, preferred="MF_AddColumnsToSheets") == "MF_AddColumnsToSheets"
    # 对照：零参的一键入口要认得出（防"一律兜底"的恒真）
    text2 = "function 一键合并执行(){}"
    assert resolve_run_macro(text2, preferred="不存在的宏") == "一键合并执行"


def test_ambiguity_warning_needs_two_candidates_and_score_endpoint_is_excluded(monkeypatch):
    """歧义告警要**两**张候选；指纹排除的门槛是「≥2」，恰好 2 也必须排除。

    缺陷背景（§409 存活体 cmp-015 / cmp-016 / cmp-029 / cmp-030）：
      · `len(cands) > 1` 写成 `>=` ⇒ **单候选**也报"指纹歧义"（用户被要求检查一张并不存在的重复表）；
      · `cfg_by_name.get(name,0) >= _MIN_HITS` 写成 `>` ⇒ 恰好命中 2 个关键词的配置副本
        不再被排除 ⇒ 参数被写进这张副本，而用户以为写在真配置表上。
    """
    tr = _patch_hits(monkeypatch, cfg={"唯一配置": 2}, wx={"唯一天气": 2})
    wb = _FakeWb(["唯一配置", "唯一天气", "垂直位移"])
    assert tr.recognition_warnings(wb) == [], (
        "各只有一张候选时不许报歧义；实际=%r" % (tr.recognition_warnings(wb),))

    # 快照口径：分数恰好 2 的两张辅助表必须排除
    scores = {"config": [("唯一配置", 2), ("唯一天气", 0), ("垂直位移", 0)],
              "weather": [("唯一配置", 0), ("唯一天气", 2), ("垂直位移", 0)]}
    got = tr.detect_data_sheets(wb, cfg_name=None, weather_name=None,
                                scores=scores, failed=set())
    assert got == ["垂直位移"], (
        "分数恰好等于门槛也要排除（`>=`→`>` 会漏）；实际=%r" % (got,))


def test_fail_closed_ignores_stale_snapshot_and_converts_positive_scores(monkeypatch):
    """scores 缺 failed 时必须**忽略快照回落实算**；快照里两类分数都要真转换。

    缺陷背景（§409 存活体 bool-005 / bool-007）：
      · `scores is not None and failed is not None` 的 `and`→`or` ⇒ 快照里故意记 0 的
        "配置副本"被当成普通数据表放行 —— 这正是 fail-closed 闸要挡的形态
        （首版用例让快照与实算同值，所以两支结果相同、漏杀）；
      · `int(v or 0)` 的 `or`→`and` ⇒ weather 分数 3 被换成 0 ⇒ 天气表不再被排除。
    """
    tr = _patch_hits(monkeypatch, cfg={"配置副本": 3}, wx={"天气副本": 3})
    wb = _FakeWb(["配置副本", "天气副本", "垂直位移"])
    # 快照故意把两张副本记成 0（与实算相反）；缺 failed ⇒ 原版必须回落实算
    stale = {"config": [("配置副本", 0), ("天气副本", 0), ("垂直位移", 0)],
             "weather": [("配置副本", 0), ("天气副本", 0), ("垂直位移", 0)]}
    got = tr.detect_data_sheets(wb, cfg_name=None, weather_name=None, scores=stale)
    assert got == ["垂直位移"], (
        "缺 failed 时不得信快照（两类正分都要转成排他判据）；实际=%r" % (got,))

    # 两项都给齐时快照生效：此时 weather 副本靠 wx_by_name 的正分被排除
    got2 = tr.detect_data_sheets(wb, cfg_name=None, weather_name=None,
                                 scores=stale, failed=set())
    assert got2 == ["配置副本", "天气副本", "垂直位移"], (
        "failed 给齐时快照生效（副本记 0 ⇒ 不排除）；实际=%r" % (got2,))

    # weather 正分在快照路径里必须转成排他判据（`or 0`→`and 0` 会在这里漏排）
    honest = {"config": [("配置副本", 0), ("天气副本", 0), ("垂直位移", 0)],
              "weather": [("配置副本", 0), ("天气副本", 3), ("垂直位移", 0)]}
    got3 = tr.detect_data_sheets(wb, cfg_name=None, weather_name=None,
                                 scores=honest, failed=set())
    assert got3 == ["配置副本", "垂直位移"], (
        "weather 分数 3 必须排除天气副本；实际=%r" % (got3,))


def test_tzfix_and_current_do_not_abort_on_nonexistent_path(monkeypatch, tmp_path):
    """"路径不存在"是一个**非空字符串**：`not path` 为假，必须靠第二半 `not exists` 放行。

    缺陷背景（§409 存活体 bool-016 / bool-018）：两处
    ``if not path or not os.path.exists(path): return None`` 的 `or` 写成 `and`
    ⇒ 传入一个**存在的**路径时两半都为假、行为不变（首版用例只测空串 ⇒ 漏杀），
    但对"非空且不存在"的路径：`or` 版第二半为真⇒放行，`and` 版为假⇒继续读 bin
    ⇒ 在不该下结论的文件上报"TZFIX 缺失/宏不是当前世代"（把无法确证误报成有问题）。
    """
    from monitor_tool.core import template_recog as tr

    missing = str(tmp_path / "不存在.xlsm")
    monkeypatch.setattr(tr, "_read_bin_text", lambda _p: "没有标记的文本")
    assert tr.check_tzfix_patch(missing) is None, (
        "路径不存在 ⇒ 无法确证，必须放行；实际=%r" % (tr.check_tzfix_patch(missing),))
    assert tr.check_macro_current(missing) is None, (
        "路径不存在 ⇒ 无法确证，必须放行；实际=%r" % (tr.check_macro_current(missing),))
    # 对照：存在的路径必须真的检查（防"一律放行"的恒真）
    real = str(_tmp_path_for("real.xlsm"))
    with open(real, "wb") as fh:
        fh.write(b"x")
    assert tr.check_tzfix_patch(real) == tr.TZFIX_MISSING_HINT
    assert tr.check_macro_current(real) is not None
