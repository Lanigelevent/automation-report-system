"""工作表随机写法检测、随机值格式化与应用。"""

from __future__ import annotations

import contextlib

# 2026-12-31 A4t：识别层/计划层拆到 random_inject_detect.py / random_inject_plan.py（显式再导出）
from monitor_tool.core.common import file_is_locked as file_is_locked
from monitor_tool.core.constants import _KIND_PARAMS as _KIND_PARAMS
from monitor_tool.core.constants import _KIND_UNIT as _KIND_UNIT
from monitor_tool.core.constants import (
    PROG_IDS,
)
from monitor_tool.core.macro_patch import _save_xlsm_preserve_macro as _save_xlsm_preserve_macro

# 2026-09-02（ADR-3）：_save_xlsm_preserve_macro 原置于文件尾破环。macro_patch
# 不反向 import random_inject（环已解耦）→ 按决策③前移至顶部。
from monitor_tool.core.random_inject_detect import (
    _detect_let_suffix as _detect_let_suffix,
)
from monitor_tool.core.random_inject_detect import (
    _detected_sheets as _detected_sheets,
)
from monitor_tool.core.random_inject_detect import (
    _infer_family_desc as _infer_family_desc,
)
from monitor_tool.core.random_inject_detect import (
    _iter_random_targets as _iter_random_targets,
)
from monitor_tool.core.random_inject_detect import (
    _let_parts as _let_parts,
)
from monitor_tool.core.random_inject_detect import (
    _resolve_spec as _resolve_spec,
)
from monitor_tool.core.random_inject_detect import (
    _scan_sheet_random as _scan_sheet_random,
)
from monitor_tool.core.random_inject_detect import (
    param_reachability as param_reachability,
)
from monitor_tool.core.random_inject_detect import (
    template_dimensions as template_dimensions,
)
from monitor_tool.core.random_inject_plan import _LOCKED_MSG as _LOCKED_MSG
from monitor_tool.core.random_inject_plan import _RANDOM_WRITE_BACKEND as _RANDOM_WRITE_BACKEND
from monitor_tool.core.random_inject_plan import _apply_random_to_wb as _apply_random_to_wb
from monitor_tool.core.random_inject_plan import (
    _apply_random_values_openpyxl as _apply_random_values_openpyxl,
)
from monitor_tool.core.random_inject_plan import _fmt_num as _fmt_num
from monitor_tool.core.random_inject_plan import _plan_block_writes as _plan_block_writes
from monitor_tool.core.random_inject_plan import _plan_inline_writes as _plan_inline_writes
from monitor_tool.core.random_inject_plan import _plan_let_writes as _plan_let_writes
from monitor_tool.core.random_inject_plan import _plan_random_writes as _plan_random_writes
from monitor_tool.core.random_inject_plan import (
    _plan_random_writes_from_disk as _plan_random_writes_from_disk,
)
from monitor_tool.core.random_inject_plan import _read_random_values as _read_random_values
from monitor_tool.core.random_inject_plan import _scan_rand_cells as _scan_rand_cells
from monitor_tool.core.random_inject_plan import _to_cell_value as _to_cell_value
from monitor_tool.core.random_param_domain import (
    RANDOM_PARAM_DOMAIN as RANDOM_PARAM_DOMAIN,
)
from monitor_tool.core.random_param_domain import (
    _domain_membership as _domain_membership,
)
from monitor_tool.core.random_param_domain import (
    _domain_of as _domain_of,
)
from monitor_tool.core.random_param_domain import (
    _domain_phrase as _domain_phrase,
)
from monitor_tool.core.random_param_domain import (
    _is_param_block_column as _is_param_block_column,
)
from monitor_tool.core.random_param_domain import (
    _param_block_value_sane as _param_block_value_sane,
)
from monitor_tool.core.random_param_domain import (
    _spec_values_sane as _spec_values_sane,
)
from monitor_tool.core.random_param_domain import (
    _to_finite_float as _to_finite_float,
)
from monitor_tool.core.random_param_domain import (
    coerce_param_for_write as coerce_param_for_write,
)
from monitor_tool.core.random_param_domain import (
    coerce_param_input as coerce_param_input,
)
from monitor_tool.core.random_param_domain import (
    param_in_domain as param_in_domain,
)
from monitor_tool.core.random_param_domain import (
    param_normalize as param_normalize,
)
from monitor_tool.core.template_recog import detect_data_sheets as detect_data_sheets
from monitor_tool.core.template_recog import detect_weather_sheet as detect_weather_sheet


def _write_plan_into(wb_com, plan) -> None:
    """把写计划逐格写进**已打开**的 COM 工作簿（不 Save、不 Close、不起实例）。

    抽出来给两个调用方共用，避免"逐格语义"（公式前缀剥离 / 数值走 `.Value`）
    出现第二份实现而悄悄漂移：
      · :func:`com_random_write` —— 自建 DispatchEx 实例（离线"仅保存配置"路径）；
      · :func:`write_in_session`  —— 写进 run_core 已握着的 wb（ADR-1 决策①）。
    """
    for sheet, addr, text, is_formula in plan:
        rng = wb_com.Worksheets(sheet).Range(addr)
        if is_formula:
            # 【2026-09-06 P2-11 热修】openpyxl 读到的原始 OOXML 公式带
            # _xlfn./_xlpm. 前缀（LET 等新函数的存储态），WPS COM 的
            # .Formula 拒收该形式（scode 0x8FE3…，曾致 UAT-C 随机写回
            # 失败）。COM 侧必须写用户级公式文本：剥离两类前缀。
            # openpyxl 后端继续用原始前缀文本（其 XML 存储要求不变）。
            rng.Formula = text.replace("_xlfn.", "").replace("_xlpm.", "")
        else:
            rng.Value = text


def _cell_same(disk, mem) -> bool:
    """磁盘值与会话内存值是否等价（公式忽略 OOXML 前缀差异，数值按 1e-9 比）。"""
    if disk is None and mem in (None, ""):
        return True
    d = str(disk).replace("_xlfn.", "").replace("_xlpm.", "").strip()
    m = str(mem).replace("_xlfn.", "").replace("_xlpm.", "").strip()
    if d == m:
        return True
    try:
        return abs(float(d) - float(m)) <= 1e-9
    except (TypeError, ValueError):
        return False


def mismatched_cells(wb, path: str, plan: list, limit: int = 8) -> list[str]:
    """逐格比对「磁盘值」与「会话内存值」，返回不一致的 ``表!地址``（最多 ``limit`` 条）。

    为什么必须有这道校验：:func:`write_in_session` 的写计划来自**磁盘**（openpyxl
    只读扫描），而写入目标是**内存**里那个已被 WPS 打开的 wb。两者在正常情况下一致；
    若用户在 WPS 里改过参数块且**未保存**，同一地址的内容就不同 —— 直接写会覆盖
    用户的修改；更糟的是用户若增删过行列，地址会整体错位 ⇒ **参数写到错误的单元格**
    （比"覆盖磁盘"更隐蔽：表格看起来有数字、但写错了位置）。

    故宁可拒绝并要求先保存，也不"猜"。
    """
    # ADR-3-lazy: 一致性校验只在"会话内写入"这条路径上用，且只做只读扫描
    import openpyxl
    try:
        book = openpyxl.load_workbook(path, data_only=False)
    except OSError as exc:
        # 🔴【2026-10-17 修复】原为 `return []` —— 读盘失败时返回"零处不一致"，
        # 调用方据此判定"校验通过"并继续写入。可实际是**根本没比对过**：
        # 磁盘读不到 ⇒ 无法证明地址一致 ⇒ 却当成一致 ⇒ 参数写进可能已错位的单元格。
        # 属"静默放过"：既不报错也不拒绝，只在事后表现为数据写错格。
        # 取向与函数自身一致（"宁可拒绝也不猜"）：读不到就拒绝，并把原因说清楚。
        raise RuntimeError(
            "无法读取汇总表的磁盘副本，随机参数的一致性校验**未能执行**，"
            "故拒绝写入（否则可能写到已经错位的单元格）：%s\n"
            "请确认文件未被独占、可正常打开后重试。" % exc) from exc
    bad: list[str] = []
    try:
        for sheet, addr, _text, _is_formula in plan:
            if sheet not in book.sheetnames:
                bad.append(f"{sheet}!{addr}（磁盘上无此表）")
            else:
                disk_val = book[sheet][addr].value
                try:
                    mem_val = wb.Worksheets(sheet).Range(addr).Formula
                except Exception:
                    mem_val = None
                if not _cell_same(disk_val, mem_val):
                    bad.append(f"{sheet}!{addr}")
            if len(bad) >= limit:
                break
    finally:
        book.close()
    return bad


def write_in_session(wb, path: str, random_values: dict[str, dict[str, float]],
                     notes: list | None = None,
                     sheet_values: dict[str, bool] | None = None) -> tuple[int, int]:
    """在**当前会话已打开**的工作簿上注入随机参数（ADR-1 决策① 的落地形态）。

    与 :func:`com_random_write` 的区别**只在生命周期**：

    | | `com_random_write` | 本函数 |
    |---|---|---|
    | 实例 | 自建 `DispatchEx` 隔离实例 | 复用调用方已打开的 wb |
    | Open / Save / Close | 全包 | **全不做**（随后的宏执行会写盘） |
    | `file_is_locked` 拦截 | 有 | **无**（文件开着是本路径的前提，不是异常） |

    ⚠ **不做占用拦截是刻意的**：ADR-1 §1 问题 2 记的正是「写前拦截」与「复用已开工作簿」
    两个目标相反 —— 在会话内复用路径上再拦一次，等于把这条路径本身禁掉。

    ⚠ **计划仍由 openpyxl 读磁盘构建**（`_plan_random_writes`，保证与 openpyxl 后端逐格
    等价）。这意味着：若用户在 WPS 里改过结构且**未保存**，磁盘地址与内存地址可能错位。
    调用方必须先确认"内存态与磁盘一致"（见 run_core 侧的校验步骤），否则会把参数写到
    错误单元格 —— 那比"覆盖磁盘"更隐蔽。

    返回 (修改表数, 修改单元格数)。
    """
    if sheet_values is None:
        plan = _plan_random_writes_from_disk(path, random_values, notes)
    else:
        plan = _plan_random_writes_from_disk(path, random_values, notes, sheet_values)
    if not plan:
        return 0, 0
    _write_plan_into(wb, plan)
    return len({p[0] for p in plan}), len(plan)


def com_random_write(path: str, random_values: dict[str, dict[str, float]],
                    notes: list | None = None) -> tuple[int, int]:
    """WPS COM 写后端（I3 默认）：用 DispatchEx 起隔离实例，逐格回写 random_values。

    与 _apply_random_values_openpyxl 产物逐格等价（tests/verify_random_inject_equivalence.py
    证明：6 表 / 42 参数，TOL=1e-9）。写盘前 file_is_locked 拦截；Save 语义风险由
    「DispatchEx 隔离实例（不复用用户已开 WPS）+ 占用拦截」双重化解。

    【2026-10-17 1a · 占用检查后移】原实现在函数**第一行**就 ``file_is_locked`` 并抛错，
    于是「汇总表正开着 WPS」这一状态在本函数里等于**致命**；而 ``run_core._open_session``
    把同一状态当作**可复用**（"已在本实例打开则绝不再次 Open…直接复用"，有 ``test_s1_*``
    守护）。两者都在 core/ 内，处置相反 ⇒ 编排层谁先执行谁说了算，而桌面端
    （``app_window``）恰好在本函数**之前**无条件调用它，于是 S1 复用路径在"有每表参数"时
    实际不可达（ADR-1 §1 问题 2 描述的就是这个矛盾）。

    现改为：**先只读扫描建计划**（这一步不写盘、不需要独占），
    ``if not plan`` 先行早退（零参数时本函数什么都不做，不该因文件开着而中止整次运行），
    **只在确实要写时**才做占用检查 —— 前置拦截的原目的（防 COM Save 覆盖用户在 WPS
    的未存修改）在此刻依然成立，且不再误拦"没什么可写"的常见场景。

    ⚠ 不要"只调顺序"就算修完：ADR-1 决策① 要求的是**迁入 run_core 的 COM 会话内复用
    同一 wb**（1b），那一步才能真正消除跨实例接缝。本次 1a 只对齐两端行为。

    返回 (修改表数, 修改单元格数)。"""
    plan = _plan_random_writes_from_disk(path, random_values, notes)
    changed_sheets = len({p[0] for p in plan})
    changed_cells = len(plan)
    if not plan:
        return 0, 0
    # 确实要写盘了 —— 此时才拦占用（原目的不变：防本次写入被 WPS 内存态回滚）。
    if file_is_locked(path):
        raise RuntimeError(_LOCKED_MSG.format(path=path))
    import win32com.client  # lazy：仅 COM 后端需要
    # 强制晚期绑定：本模块不经 com_support 引入 COM，需自行安装，
    # 否则会撞上 pywin32 gen_py 早绑定缓存残缺
    # （AttributeError: ... gen_py.<GUID> has no attribute 'CLSIDToClassMap'）。
    # 幂等；装不上不掩盖 —— 随后的 DispatchEx 会因 gen_py 缓存残缺抛
    # AttributeError，被下方 _errs 收集后转成可读中文错误抛出（失败照常可见）。
    with contextlib.suppress(Exception):
        from monitor_tool.core.com_support import ensure_late_binding
        ensure_late_binding()
    # 【2026-09-17 修复 · ProgID 单点硬编码】原先只 DispatchEx("KET.Application")。
    # 该 ProgID 在标准 WPS 安装下存在，但精简/绿色版或仅注册 ET.Application 的
    # 机器上会直接抛异常，随机注入整条路径失效（配置已落盘、随机参数没写）。
    # 项目既有约定（constants.PROG_IDS、wps_automation 的拉起逻辑）是按候选表
    # 逐个尝试，这里对齐：首个成功的即用，全失败则抛出可读错误。
    app = None
    _errs = []
    for _prog in PROG_IDS:
        try:
            app = win32com.client.DispatchEx(_prog)
            break
        except Exception as e:
            _errs.append(f"{_prog}: {e}")
    if app is None:
        raise RuntimeError("无法启动 WPS 表格（已尝试 {}）：{}".format(", ".join(PROG_IDS), "; ".join(_errs)))
    try:
        app.Visible = False
        app.DisplayAlerts = False
        app.ScreenUpdating = False
        wb_com = app.Workbooks.Open(path)
        try:
            _write_plan_into(wb_com, plan)
            wb_com.Save()
        finally:
            wb_com.Close(SaveChanges=False)   # 已 Save
    finally:
        # 数据安全：仅当实例中已无其它工作簿时才退出，避免误关用户文档
        try:
            remaining = int(app.Workbooks.Count)
        except Exception:
            remaining = 1
        if remaining <= 0:
            # 写盘与计数都已完成并返回给调用方；Quit 失败只剩一个空转的 et.exe，
            # 且本实例已无工作簿（上面已数过），不会被用户当成有未存文档的窗口。
            # run_core 的收尾本就按 PID 清理残留 WPS，故此处抑制即可。
            with contextlib.suppress(Exception):
                app.Quit()
    return changed_sheets, changed_cells


def _apply_random_values(path: str, random_values: dict[str, dict[str, float]],
                        notes: list | None = None) -> tuple[int, int]:
    """独立入口：把面板随机参数写回模板（供运行线程在宏前调用）。
    单次加载 + 单次原子保存；返回 (修改表数, 修改单元格数)。

    【2026-09-05 I3】按 _RANDOM_WRITE_BACKEND 选择写后端：
      - "com"（默认）：WPS COM（wb.Save，原生保全，根除 openpyxl 销毁部件隐患）；
      - "openpyxl"：zip 原地替换（回退用，MONITOR_RANDOM_BACKEND=openpyxl）。

    【2026-09-02 P0-B】写盘前必须先做占用检查（见 com_random_write / _apply_random_values_openpyxl 内部）。"""
    if _RANDOM_WRITE_BACKEND == "openpyxl":
        return _apply_random_values_openpyxl(path, random_values, notes)
    return com_random_write(path, random_values, notes)
