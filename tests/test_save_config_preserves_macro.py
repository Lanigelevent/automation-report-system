# -*- coding: utf-8 -*-
"""端到端守卫：`save_full_config`（离线配置写路径）必须保全宏容器，且配置真实生效。

为什么需要它
------------
ADR-1 的决策是「运行路径进 COM，离线保存留 openpyxl」，其「残留」一栏写明：
`config_io.save_full_config` 的**配置部分仍走 openpyxl**（已知、可接受）。
但「可接受」此前**没有任何一条闸门直接盯住 save_full_config 整条链路** ——
已有守卫（`test_write_parts_preserved` / `test_template_macro` / `test_macro_lost` 等）
测的都是底层 `_save_xlsm_preserve_macro`，也就是只验证了「**函数**对了」，
而非「这条**业务路径**对了」。

这个缺口的实际后果：一旦有人在 save_full_config 里绕过保全过程
（例如图省事改回 `wb.save()`，或新增分支忘了走保全），openpyxl 会**重建整个
OOXML 包**，把宏容器 `xl/JDEData.bin` 静默销毁 —— 而上述底层守卫仍然全绿。
这正是本项目最反复出现的故障（WPS/Excel 重存剥离宏，见 `test_macro_lost` 背景）。
**函数级绿灯不等于路径级安全**，本守卫补的就是这层。

判定口径
--------
  M0 基准模板宏必须完好（前提自检，否则后续判定都无意义）
  M1 宏容器 `xl/JDEData.bin` 仍在，且 Content_Types 仍注册 —— 红线（宏不能被销毁）
  M2 配置值确实写入并可回读 —— 防止"保住了宏却什么也没写进去"的假绿
  M3 开关按传入值写入
  S1 判别力自检：把保全过程换成裸 `wb.save()` 后，M1 **必须判红**
     —— 没有这条，M1 可能是恒真断言

不覆盖随机注入的 COM 分支（默认闸门无 WPS，由 E2E 组覆盖）。

2026-10-07 迁 pytest（R1 第八批 · 计数型 · 本地 harness）
------------------------------------------------------
原为**本地** `_ok/_bad`（未用 `_harness` 单源），**零 test 函数**，全在 `main()`。

* 9 条 base 全部保留为 assert msg；PASS 文案保留在 docstring。
* 「缺基准模板 → print 跳过并 return 0」改为 `pytest.skip`：
  原来**返回 0 = 记为通过**，即「没验证」被当成「通过了」——这是把缺证据当成绿灯。
* `main()` 里「读配置 → 构造写入 → 保存」是一串**有先后依赖**的前置动作，
  收进 **module 级 fixture**（M1/M2/M3 都依赖同一次保存的结果，故不可拆到函数级）。
* S1 判别力自检原为内联一段，迁移为**独立 test**（它本来就是自检，藏在内联里
  容易被当成普通步骤忽略）。注入的缺陷由**测试自己**完成，无需外部判别力工具。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(PROJECT_ROOT, "data", "templates", "模板.xlsm")
# 自注入 src：本套件直接 import monitor_tool.*，不能依赖外部是否设了 PYTHONPATH
# （总入口以 `PYTHONPATH= py -3 tests/run_all_tests.py` 调用，环境里并没有 src）。
for _p in (os.path.join(PROJECT_ROOT, "src"), PROJECT_ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

PROBE_KEY = "GUARD_TEST_KEY"
PROBE_VAL = "GUARD_TEST_VALUE"


def _pkg(path: str) -> tuple[list[str], str]:
    """返回 (zip 内部件名列表, [Content_Types].xml 文本)。"""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        try:
            ct = z.read("[Content_Types].xml").decode("utf-8", "ignore")
        except KeyError:
            ct = ""
    return names, ct


def _macro_intact(path: str) -> tuple[bool, str]:
    names, ct = _pkg(path)
    if "xl/JDEData.bin" not in names:
        return False, "xl/JDEData.bin 已丢失"
    if "JDEData" not in ct:
        return False, "Content_Types 中已无 JDEData 注册"
    return True, ""


@pytest.fixture(scope="module")
def cfg_env():
    """复制基准模板 → 读既有配置 → 真实保存一次，返回后续 M1/M2/M3 依赖的状态。

    module 级：M1/M2/M3 断言的是**同一次保存**的结果，拆到函数级会各存一次，
    语义就变了（且 S1 还要在同一 tmp 下另存一份做对照）。
    """
    from monitor_tool.core.config_io import read_full_config, save_full_config

    if not os.path.exists(SRC):
        pytest.skip("缺少基准模板 %s（未验证，非通过）" % SRC)
    tmp = tempfile.mkdtemp(prefix="cfgpreserve_")
    dst = os.path.join(tmp, "模板.xlsm")
    shutil.copyfile(SRC, dst)
    try:
        kv, switches, err = read_full_config(dst)
        assert not err and kv, "读取既有配置"          # 局部 err 带失败原因
        sheet_values = dict(switches) if switches else {}
        save_error = None
        appd = 0
        try:
            _upd, appd, _cs, _cc = save_full_config(
                dst, {PROBE_KEY: PROBE_VAL}, sheet_values, {}, None)
        except Exception as e:  # noqa: BLE001
            save_error = e
        yield {"tmp": tmp, "dst": dst, "kv": kv, "sheet_values": sheet_values,
               "appd": appd, "save_error": save_error}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_import_config_io():
    """前提：config_io 及其入口必须可导入（否则后续全部无从谈起）。

    PASS 文案（迁移前 `_ok` 记录）：导入 config_io
    """
    from monitor_tool.core import config_io  # noqa: F401
    from monitor_tool.core.config_io import read_full_config, save_full_config  # noqa: F401
    assert config_io is not None, "导入 config_io"


def test_save_full_config_callable(cfg_env):
    """前提：save_full_config 必须能被真实调用而不抛（否则 M1/M2/M3 全无意义）。"""
    save_error = cfg_env["save_error"]
    assert save_error is None, "调用 save_full_config"    # 局部带异常类型与消息


def test_m0_baseline_macro_intact(cfg_env):
    """M0 前提自检：原模板宏必须完好（否则后续判定都无意义）。

    PASS 文案（迁移前 `_ok` 记录）：M0 基准模板宏完好（前提自检）
    """
    ok0, why0 = _macro_intact(cfg_env["dst"])
    assert ok0, "M0 基准模板宏完好（前提自检）"     # 局部 why0 带丢失原因


def test_m1_macro_container_preserved(cfg_env):
    """M1 红线：save_full_config 写后宏容器 `xl/JDEData.bin` + Content_Types 仍完好。

    PASS 文案（迁移前 `_ok` 记录）：
        M1 save_full_config 写后宏容器仍完好（xl/JDEData.bin + Content_Types）
    """
    ok1, why1 = _macro_intact(cfg_env["dst"])
    assert ok1, "M1 save_full_config 写后宏容器仍完好"      # 局部 why1 带破坏详情


def test_m2_config_written_and_readable(cfg_env):
    """M2：配置值确实写入并可回读（防"保住了宏却什么也没写进去"的假绿）。

    PASS 文案（迁移前 `_ok` 记录）：M2 配置确实写入并可回读（新增 GUARD_TEST_KEY）
    """
    from monitor_tool.core.config_io import read_full_config
    kv2, raised = None, None
    try:
        kv2, _sw2, _err2 = read_full_config(cfg_env["dst"])
    except Exception as e:  # noqa: BLE001
        raised = e
    assert raised is None, "M2 配置值已写入并可回读"          # 局部 raised 带异常
    assert kv2.get(PROBE_KEY) == PROBE_VAL, "M2 配置确实写入并可回读"   # 局部 kv2


def test_m3_switches_written(cfg_env):
    """M3：开关按传入值写入（基准模板未识别到开关区块时跳过）。

    PASS 文案（迁移前 `_ok` 记录）：M3 开关按传入值写入（N 项）
    """
    from monitor_tool.core.config_io import read_full_config
    sheet_values = cfg_env["sheet_values"]
    if not sheet_values:
        pytest.skip("基准模板未识别到开关区块（M3 未验证）")
    _kv3, sw3, _e3 = read_full_config(cfg_env["dst"])
    mismatched = {k: (v, sw3.get(k)) for k, v in sheet_values.items()
                  if sw3.get(k) != v}
    assert not mismatched, "M3 开关按传入值写入"     # 局部 mismatched 带差异项


def test_s1_bypass_is_detected(cfg_env):
    """S1 判别力自检：绕过保全（裸 `wb.save()`）后 M1 **必须判红**。

    没有这条，M1 有可能是恒真断言。openpyxl 裸 save 写出的是 .xlsx 语义包，
    必然丢失 `xl/JDEData.bin` —— 这正是「有人在路径里绕过保全」时会发生的事。

    PASS 文案（迁移前 `_ok` 记录）：S1 判别力自检：绕过保全后 M1 判红（xl/JDEData.bin 已丢失）
    """
    from monitor_tool.core import config_io
    from monitor_tool.core.config_io import save_full_config

    tmp = cfg_env["tmp"]
    dst2 = os.path.join(tmp, "模板_bypass.xlsm")
    shutil.copyfile(SRC, dst2)
    original = config_io._save_xlsm_preserve_macro

    def _bypass(wb, path):  # noqa: ANN001, ANN202
        wb.save(path)  # 刻意绕过保全：模拟回归

    try:
        config_io._save_xlsm_preserve_macro = _bypass
        try:
            save_full_config(dst2, {PROBE_KEY: "BYPASS"}, {}, {}, None)
        except Exception:  # noqa: BLE001, S110
            pass  # 裸 save 可能抛错，不影响判别力判定
    finally:
        config_io._save_xlsm_preserve_macro = original

    ok2, why2 = _macro_intact(dst2)
    assert not ok2, "S1 判别力自检：绕过保全后 M1 判红"   # 局部 why2 为空即"仍完好"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------


# --------------------------------------------------------------------------- #
# 配置读写的行为边界（§424 · 算子级变异扩面时补）
#
# 为什么补：`config_io` 纳入算子级变异首跑 **6/18 = 0.3333、12 存活**。缺口全在
# 「开关区块」的读取与追加：区块边界判错 ⇒ 区块外的普通配置项被当成开关
# （界面多出几个"表"）、区块标题混进配置键、缺开关时不追加（宏拿不到启用表
# ⇒ 追加 0 列却报完成）。
#
# ⚠ 夹具里的 `=== … ===` 必须**强制按文本存储**（`data_type = "s"`）：
#   openpyxl 会把以 `=` 开头的字符串存成**公式**，而 `read_full_config` 用
#   `data_only=True` 读 ⇒ 公式格读回 None ⇒ 区块标题"消失"、开关整段读不到。
#   生产侧写该行时正是这么做的（`config_io.save_full_config` 里的 `.data_type = 's'`）。
# --------------------------------------------------------------------------- #
_CFG_SHEET = "_WeatherConfig"


def _cfg_wb(tmp_path, rows, name=_CFG_SHEET):
    """造一份最小配置工作簿（rows = [(A 列, B 列), …]）。"""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = name
    for r, (a, b) in enumerate(rows, start=1):
        cell = ws.cell(r, 1, a)
        if isinstance(a, str) and a.startswith("="):
            cell.data_type = "s"          # 强制文本：否则被当公式、data_only 读回 None
        if b is not None:
            ws.cell(r, 2, b)
    p = tmp_path / "汇总表.xlsm"
    wb.save(str(p))
    return str(p)


def test_switch_section_is_scoped_to_its_own_block(tmp_path):
    """开关只认**「工作表自动新增数据开关」区块内**的键；其它区块的键不算开关。

    判别力：`if in_section and _is_plausible_switch_key(a)` 的 `and` 写成 `or`
    ⇒ 任何"像键名"的行都成开关（界面上突然多出「城市」「备注」这些假表）；
    `in_section = (SWITCH_KEYWORD in a)` 写成 `not in` ⇒ 区块内**真开关全丢**、
    区块外的配置项反倒成了开关。
    """
    from monitor_tool.core.config_io import read_full_config
    from monitor_tool.core.constants import SWITCH_KEYWORD

    p = _cfg_wb(tmp_path, [
        ("=== %s ===" % SWITCH_KEYWORD, None),
        ("垂直位移", "TRUE"),
        ("=== 其它设置 ===", None),
        ("水平位移", "FALSE"),
        ("city", "南京"),
    ])
    kv, sw, err = read_full_config(p)
    assert err is None, err
    assert sw == {"垂直位移": True}, "开关区块判定错了：%r" % (sw,)
    assert kv.get("city") == "南京"


def test_config_kv_excludes_section_titles(tmp_path):
    """配置键里不得混进 `=== … ===` 区块标题行。

    判别力：`if a and not a.startswith("===")` 的 `and` 写成 `or` ⇒ 标题行（非空）
    全部进 all_kv ⇒ 保存配置时把标题当配置项写回，表里多出几行垃圾键。
    """
    from monitor_tool.core.config_io import read_full_config
    from monitor_tool.core.constants import SWITCH_KEYWORD

    p = _cfg_wb(tmp_path, [
        ("=== %s ===" % SWITCH_KEYWORD, None),
        ("垂直位移", "true"),
    ])
    kv, _sw, err = read_full_config(p)
    assert err is None, err
    assert not any(k.startswith("===") for k in kv), "区块标题混进了配置键：%r" % (kv,)


def test_switch_without_value_counts_as_enabled(tmp_path):
    """区块内**只写了表名、没写值**的开关按「开」处理（宏的缺省口径）。

    判别力：`(… == "true") if b is not None else True` 的 `is not None` 写成 `is`
    ⇒ 空值格反而走"比较字符串"分支 ⇒ `str(None)` 得到 "none" ⇒ 判成**关**
    （用户在表里加了一行表名，运行后这张表仍不追加）。
    """
    from monitor_tool.core.config_io import read_full_config
    from monitor_tool.core.constants import SWITCH_KEYWORD

    p = _cfg_wb(tmp_path, [
        ("=== %s ===" % SWITCH_KEYWORD, None),
        ("垂直位移", None),
    ])
    _kv, sw, err = read_full_config(p)
    assert err is None, err
    assert sw == {"垂直位移": True}, "空值开关必须按开：%r" % (sw,)


def test_save_appends_missing_switches(tmp_path):
    """保存配置时**缺的开关要追加**（否则宏拿不到启用表 ⇒ 追加 0 列却报完成）。

    判别力：`if not missing_on:` 去掉 `not` ⇒ 恰好反过来 —— 有缺失时**跳过追加**，
    用户新勾的表永远进不了配置表。
    """
    from monitor_tool.core.config_io import read_full_config, save_full_config
    from monitor_tool.core.constants import SWITCH_KEYWORD

    p = _cfg_wb(tmp_path, [
        ("=== %s ===" % SWITCH_KEYWORD, None),
        ("垂直位移", "true"),
    ])
    save_full_config(p, {"city": "南京"}, {"垂直位移": True, "墙身测斜": True},
                     {"city": "城市"})
    _kv, sw, err = read_full_config(p)
    assert err is None, err
    assert sw.get("墙身测斜") is True, "缺失开关没有被追加：%r" % (sw,)
    assert sw.get("垂直位移") is True


def test_save_creates_switch_section_without_clobbering_top_rows(tmp_path):
    """配置表**没有开关区块**时要在末尾新建，不得把已有的头几行顶掉。

    判别力：`if section_end_row > 0:` 写成 `>=` ⇒ "没有区块"（0）也走插入分支
    ⇒ 在**第 1 行**插入并在 base=0 处写开关 ⇒ 区块标题缺失、原首行被覆盖
    （重新读取时开关整段丢失）。
    """
    from monitor_tool.core.config_io import read_full_config, save_full_config

    p = _cfg_wb(tmp_path, [("city", "南京"), ("region", "苏北")])
    save_full_config(p, {"city": "淮安"}, {"垂直位移": True}, {"city": "城市"})
    kv, sw, err = read_full_config(p)
    assert err is None, err
    assert sw == {"垂直位移": True}, "新建区块后开关应可读：%r" % (sw,)
    assert kv.get("region") == "苏北", "原有配置被顶掉了：%r" % (kv,)

def test_random_write_backend_choice_routes_to_com(tmp_path, monkeypatch):
    """随机参数写回后端的**选择**：``_RANDOM_WRITE_BACKEND != "openpyxl"`` ⇒ 走 COM。

    判别力：`if _RANDOM_WRITE_BACKEND == "openpyxl":` 写成 `!=` ⇒ 配置为 COM 后端时
    反而走 openpyxl 分支（随机参数在 openpyxl 内存态写完就丢，WPS 的 ``wb.Save``
    再把它回滚 ⇒ 用户改的噪声上下限**静默不生效**）。

    ⚠ 用**替换 COM 写回函数**的方式判后端选择，不真起 WPS（离线套件的硬前提）。
    """
    from monitor_tool.core import config_io

    calls: list[tuple] = []
    monkeypatch.setattr(config_io, "_RANDOM_WRITE_BACKEND", "com")
    monkeypatch.setattr(config_io, "com_random_write",
                        lambda path, values: (calls.append((path, values)) or (1, 2)))
    monkeypatch.setattr(config_io, "recognition_warnings", lambda *a, **k: [])

    from monitor_tool.core.constants import SWITCH_KEYWORD
    p = _cfg_wb(tmp_path, [
        ("=== %s ===" % SWITCH_KEYWORD, None),
        ("垂直位移", "true"),
    ])
    _upd, _appd, cs, cc = config_io.save_full_config(
        p, {"city": "南京"}, {"垂直位移": True}, {"city": "城市"},
        random_values={"表A": {"NoiseMin": 1.0}})
    assert calls, "配置为 COM 后端时必须调用 com_random_write（否则随机参数白写）"
    assert (cs, cc) == (1, 2), "COM 后端返回的计数必须原样带出"

def _all_cell_texts(path: str) -> list:
    """整本所有工作表的非空单元格值（用来数"标题出现几次"）。"""
    import openpyxl

    wb = openpyxl.load_workbook(path)
    out: list = []
    for sname in wb.sheetnames:
        for row in wb[sname].iter_rows(values_only=True):
            out.extend(v for v in row if v is not None)
    return out


def test_save_extends_existing_section_without_duplicate_title(tmp_path):
    """开关区块**已存在**时必须在原区块内追加，不得在末尾再建一个同名区块。

    ⚠ `if section_end_row > 0` 写成 `< 0` 时永远走"新建区块"分支 ⇒ 每保存一次就多一个
      「=== 开关 ===」标题 ⇒ 配置表出现**两段开关**：宏按第一段读、面板按最后一段写
      ⇒ 用户勾了却不生效。而 `read_full_config` 仍能读回 `True`（新写的那行）
      ⇒ 既有断言照样绿 —— 只有"标题只允许一个"能看见这个错。
    """
    from monitor_tool.core.config_io import save_full_config
    from monitor_tool.core.constants import SWITCH_KEYWORD

    title = "=== %s ===" % SWITCH_KEYWORD
    p = _cfg_wb(tmp_path, [(title, None), ("垂直位移", "true")])
    save_full_config(p, {"city": "南京"}, {"垂直位移": True, "墙身测斜": True},
                     {"city": "城市"})
    texts = _all_cell_texts(p)
    assert texts.count(title) == 1, "区块标题被重复创建：%r" % (texts,)
    assert "墙身测斜" in texts, "缺失开关必须真的写进去"


def test_save_inserts_rows_and_preserves_rows_below_section(tmp_path):
    """区块**下方有内容**时必须插入空行再写，绝不能把那些行覆盖掉。

    ⚠ `ws.max_row > section_end_row` 写成 `<` 时认为"下面没内容"⇒ 直接从 section_end_row+1
      往下写 ⇒ 备注/说明行被静默覆盖（用户数据丢失，且没有任何提示）——
      与 COM 侧"插入失败即放弃追加"是同一条铁律。
    """
    from monitor_tool.core.config_io import save_full_config
    from monitor_tool.core.constants import SWITCH_KEYWORD

    title = "=== %s ===" % SWITCH_KEYWORD
    # ⚠ 尾部必须放**另一段区块标题**（而不是普通备注行）：`_iter_switch_rows` 会把
    #   "B 列有值的普通行"也算进开关区块 ⇒ section_end_row 等于 max_row ⇒ 插入分支压根
    #   不触发（第一版就是这么写的，变异照样存活）。标题行才把区块边界切断。
    other = "=== 其它配置 ==="
    p = _cfg_wb(tmp_path, [(title, None), ("垂直位移", "true"),
                           (other, None), ("备注", "这一行不能丢")])
    save_full_config(p, {"city": "南京"}, {"垂直位移": True, "墙身测斜": True},
                     {"city": "城市"})
    texts = _all_cell_texts(p)
    assert other in texts, "区块下方的既有区块标题被覆盖：%r" % (texts,)
    assert "这一行不能丢" in texts, "区块下方的既有行被覆盖：%r" % (texts,)
    assert "墙身测斜" in texts


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
