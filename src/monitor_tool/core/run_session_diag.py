# -*- coding: utf-8 -*-
"""会话打开失败诊断与工作簿查找（从 ``core/run_session.py`` 抽出的诊断层）。"""
from __future__ import annotations

import contextlib
import os
from typing import Any

from monitor_tool.core.common import file_is_locked
from monitor_tool.core.config_validate import INT_BOUNDS

# 【E1 · 2026-10-20】限差判官：判"落盘值还能不能由模板公式产生" +
# "抽样被模板夹取的概率"。⚠ **不判**"这一轮是否触发了修正"—— 回读侧
# 可证不可判定（修正是多对一映射，见 core/limit_judge.py 文件头 §三）。
# 2026-09-02（ADR-3）：macro_patch / sheet_sync 的符号原置于文件尾破环。二者均不再
# 反向 import run_core（环已解耦），Archi 已实测无真实环 → 按决策③前移至顶部。
# 【2026-10-23】模板契约（结构前置断言）：吸收外部经验「Templates are a contract」
#   ⇒ 跑之前把「这张模板还具备跑出完整产物的结构吗」断言一次。
# 2026-10-19 P7-1②：模板体检（幻影 UsedRange 预检）。纯函数判据 + 两级筛，
# 只在宏之前读一次 UsedRange 列数；判定阈值与 tools/_verify_template_health.py 同源。
from monitor_tool.utils import perf_switches
from monitor_tool.utils.applog import app_logger


def _rs():
    """惰性取 run_session 模块（ADR-3-lazy：测试按模块属性 patch，需动态解析）。"""
    from monitor_tool.core import run_session  # ADR-3-lazy: 测试 patch 面在 run_session 命名空间
    return run_session


def _norm_path(p: str) -> str:
    """规范化路径（大小写 + 分隔符统一），用于「工作簿是否已打开」的比对。"""
    try:
        return os.path.normcase(os.path.abspath(p))
    except Exception:
        return p


def _collect_open_failure_evidence(app: Any, path: str) -> list[str]:
    """采集「开簿失败」的**现场信息**（每条都尽量不抛异常）。

    为什么需要（2026-10-23）
    ----------------------
    「单趟首期偶发无法打开汇总表」（``-2147352567`` / DISP_E_EXCEPTION）
    自 v2026.10.23.2330 起登记、**至今未复现** ⇒ 没有现场证据就**无法定位**。
    ⇒ 把它变成「**一旦发生就自动留证**」：诊断文案里带上这些事实，
    用户把报错贴回来时，证据已经在里面了（不必再复现一次）。
    """
    out: list[str] = []
    # ① 文件是否被独占锁住
    try:
        out.append("文件被独占锁住：%s" % ("是" if _rs()._file_is_locked(path) else "否"))
    except Exception as exc:  # noqa: BLE001 - 取不到就如实说取不到
        out.append("文件锁状态：取不到（%r）" % (exc,))
    # ② 自动化实例的窗口句柄（0 = 无窗口 ⇒ 僵尸实例的典型特征）
    try:
        out.append("WPS 实例窗口句柄：%s" % (int(getattr(app, "Hwnd", 0) or 0),))
    except Exception as exc:  # noqa: BLE001
        out.append("WPS 实例窗口句柄：取不到（%r）" % (exc,))
    # ③ 工作簿集合状态（Count / 能否遍历）
    try:
        wbs = app.Workbooks
        n = int(wbs.Count)
        out.append("当前实例已打开工作簿数：%d" % n)
        broken = []
        for i in range(n):
            try:
                _ = str(wbs.Item(i + 1).FullName)
            except Exception as exc:  # noqa: BLE001
                broken.append("#%d 读 FullName 失败(%r)" % (i + 1, exc))
        if broken:
            out.append("工作簿集合**已损坏**：" + "；".join(broken))
        else:
            out.append("工作簿集合可正常遍历")
    except Exception as exc:  # noqa: BLE001
        out.append("工作簿集合**不可用**（%r）" % (exc,))
    # ④ 目标文件是否存在/可读（区分「文件没了」）
    try:
        out.append("目标文件存在：%s（大小 %d 字节）"
                   % (os.path.exists(path),
                      os.path.getsize(path) if os.path.exists(path) else -1))
    except Exception as exc:  # noqa: BLE001
        out.append("目标文件状态：取不到（%r）" % (exc,))
    return out


def _diagnose_open_failure(app: Any, path: str, err: Exception) -> str | None:
    """开簿失败归因：识别「残留 WPS 实例劫持」并给可执行指引，否则 None。

    【O4 修复 · 2026-10-14】见 run_core 中 S1 处的调用点注释。
    判据（三者同时成立才判定为僵尸劫持，宁可不判也不误报）：
      ① 文件**未被**独占锁住（`_rs()._file_is_locked` 为假 ⇒ 不是文件占用问题）；
      ② 本实例的 ``Workbooks`` 集合不可用（遍历/取FullName 抛异常，
         这是被中断实例的典型症状：集合已损坏）；
      ③ 该 WPS 进程**没有可见主窗口**（``Hwnd`` 为 0，即无头僵尸）。
    三者都满足时给「关闭残留 WPS 后重试」的指引；否则返回 None 让上层
    沿用通用报错（避免把真实原因——文件占用/权限/损坏——误导成僵尸问题）。

    【2026-10-23 新增】``-2147352567``（DISP_E_EXCEPTION）类故障**自动取证**：
      该错误码自 v2026.10.23.2330 起登记为「单趟首期偶发无法打开汇总表」，
      至今**未复现** ⇒ 没有现场证据就无法定位。
      ⇒ 命中该码时**无条件**返回一段带**现场信息**的诊断
      （实例窗口句柄 / 已打开工作簿数 / 集合是否损坏 / 文件锁 / 文件大小），
      用户把报错贴回来时证据已在其中 ⇒ 下次复现即可定位，不必再复现一次。
    """
    # 【2026-10-23】DISP_E_EXCEPTION（-2147352567）/ RPC_E_CALL_REJECTED（-2147418111）
    #   这两个码都表示「COM 调用被中断」，但**原因不明** ⇒ 先留证再给通用指引。
    _text = str(err)
    if "-2147352567" in _text or "-2147418111" in _text:
        _ev = _rs()._collect_open_failure_evidence(app, path)
        return (
            "打不开汇总表：WPS 自动化调用被中断（%s）。\n"
            "这是一次**偶发**故障（自 2026-10-23 起多次登记，至今未能复现定位）。\n"
            "下面的**现场信息**请连同报错一起反馈（拿到它才能定位，不必再复现）：\n"
            "  - %s\n"
            "  - 目标文件：%s\n"
            "处理办法：关掉所有 WPS 窗口后在任务管理器结束残留的 wps.exe / et.exe，"
            "再重新运行；若仍失败，请把上面的现场信息一并反馈。"
            % ("-2147352567" if "-2147352567" in _text else "-2147418111",
               "\n  - ".join(_ev), path))
    # 判据①②：文件未被独占锁住 + Workbooks 集合可正常遍历。
    # 任一环节抛异常都不硬判，一律按「无法确认正常」处理、继续走判据③
    # （宁可不判也不误报，见本函数 docstring）。
    healthy = False
    with contextlib.suppress(Exception):
        if _rs()._file_is_locked(path):
            return None                                   # 真是文件占用
        wbs = app.Workbooks
        n = wbs.Count
        for i in range(int(n)):
            _ = str(wbs.Item(i + 1).FullName)             # 僵尸实例在此抛异常
        healthy = True
    if healthy:
        return None                                       # 集合正常，不是劫持
    # 取 Hwnd 失败（如连属性访问都抛）⇒ **无法确认无窗口**，按「宁可不判不误报」放行。
    # 判据 ③ 必须是「确证无窗口」，不能是「取不到窗口句柄」。
    try:
        hwnd = int(getattr(app, "Hwnd", 0) or 0)
    except Exception:
        return None
    if hwnd:
        return None                                       # 有可见窗口 ⇒ 正常实例
    return (
        "打不开汇总表，原因不是文件本身：当前连到的是一个**残留的 WPS 进程**"
        "（无窗口的自动化实例，多为上一次运行异常中断留下的），"
        "它的工作簿集合已损坏，故拒绝服务。\n"
        f"目标文件：{path}\n"
        "处理办法：关掉所有 WPS 窗口后，在任务管理器「进程」里结束 "
        "残留的 wps.exe / et.exe（无窗口的那些），再重新运行。"
        "若你确认没有残留进程，再检查文件是否被 Excel 或其它程序占用。")


def _find_same_basename_workbook(app: Any, path: str) -> tuple[Any, str] | None:
    """在当前 WPS 实例里找**同名但不同路径**的工作簿；找到返回 ``(簿, 全名)``。

    为什么必须查（2026-10-23 · AGENTS.md 明文红线「同名文件不能同时打开」）
    --------------------------------------------------------------------
    :func:`_rs()._find_open_workbook` 按**规范化全路径**比对 ⇒ 只认"同一个文件"；
    而 WPS 认的是"**同名文档**" ⇒ 当实例里开着另一个目录下的同名簿
    （典型：上一轮运行/另一个项目留下的 `汇总表.xlsm`），再打开本次的文件就会
    触发 WPS 的同名冲突（实测形态：RPC 服务器不可用 / 打开后 0 个已保存的工作簿 /
    无法枚举工作表 —— **都与真实原因无关**，用户会去查文件权限，方向全错）。

    ⇒ 这里把"同名另一路径"**显式认出来**，让调用方给出**可执行**的指引，
    而不是让 WPS 弹一个模态框（看门狗会自动点「是」⇒ 可能丢掉用户未保存的修改）。

    :return: ``None`` = 实例里没有同名簿；否则 ``(工作簿对象, 全名)``。
    """
    try:
        base = os.path.basename(_rs()._norm_path(path))
    except Exception:  # noqa: BLE001
        return None
    if not base:
        return None
    target = _rs()._norm_path(path)
    with contextlib.suppress(Exception):
        for w in app.Workbooks:
            name = None
            with contextlib.suppress(Exception):
                name = str(w.FullName)
            if not name:
                continue
            try:
                same_base = os.path.basename(_rs()._norm_path(name)) == base
            except Exception:  # noqa: BLE001
                continue
            if same_base and _rs()._norm_path(name) != target:
                return (w, name)
    return None


def _find_open_workbook(app: Any, path: str) -> Any:
    """在当前 WPS 实例中查找已打开的目标工作簿（按规范化 FullName 比对）。

    【P0 · 2026-08-30】若文件已在本实例打开而代码仍调用 Workbooks.Open，WPS 会弹出
    「已打开，是否重新打开？」模态框；看门狗的 AFFIRMATIVE 关键词含「是」，会自动点击
    -> 丢弃用户尚未保存的修改。因此打开前必须先查重并复用，绝不可重复 Open。
    """
    target = _rs()._norm_path(path)
    found = None
    # 集合本身遍历不了（实例正在拆卸/已损坏）时 found 保持 None，由调用方的占用检查
    # 与 open_workbook 失败分支如实报错，不会静默当作「确定未打开」。
    with contextlib.suppress(Exception):
        for w in app.Workbooks:
            # 逐个工作簿比对：FullName 取不到只跳这一个（O4 已实证这在残留 WPS 实例
            # 上是常态）。目标簿若恰好取不到 FullName，本函数会误报「未打开」，
            # 但调用方紧接着的 _rs()._file_is_locked 会给出明确的「被占用」报错。
            name = None
            with contextlib.suppress(Exception):
                name = str(w.FullName)
            if name is not None and _rs()._norm_path(name) == target:
                found = w
                break
    return found


def _file_is_locked(path: str) -> bool:
    """目标文件是否被其它进程独占（WPS/Excel 打开后通常持有独占句柄）。

    提前探测可在 WPS 弹出「文件已锁定 / 只读」提示之前给出明确错误，避免弹窗被看门狗误点。

    【2026-09-02 P0-B】实现已下沉到 ``core.common.file_is_locked``，供
    openpyxl 写回路径（random_inject / config_io）共用——此前只有本模块有
    占用检查，两套写后端因此可能同时对同一文件生效。此处保留同名包装，
    以免牵动既有调用点。
    """
    return file_is_locked(path)


def _c2_sleep(hooks, seconds: float) -> None:
    """（默认关）：开册段固定等待按已验证的 0.3 系数缩短。

    ⚠ **不改成零等待/纯条件轮询**：`app.Ready` 为真不代表版面已重排，
    直接取消等待的历史症状是「偶发数据未加载完 ⇒ 宏写错表」。保留一个真实的
    等待（0.3×），让真机 A/B 去判定生产大模板上够不够；开关关时逐字等价。
    """
    hooks.sleep(seconds * (0.3 if perf_switches.on("c2") else 1.0))


def _clamp_gen_ints(values: dict[str, str]) -> dict[str, str]:
    """把生成类整数字段钳进合法区间（**运行路径**的唯一守门）。

    为什么必须在这里做：`config_validate.INT_BOUNDS` 只被"保存配置"路径使用，
    而 `run_core` 是把面板给的 `config_values` **直接写进配置表**的。
    实测缺陷（Tessa 2026-10-18）：`GEN_INTERVAL_DAYS=99999` 从未被拦，
    宏里只判 `iv >= 1` ⇒ 相邻两期被算到同一天（如 2300-05-23），
    只产出 1 份 PDF 却仍报 ok —— 属"跳过不可见"，违反本仓红线。

    这里做**钳制 + 响亮提示**（不是静默丢弃）：值仍可用，但用户看得到它被改过。
    """
    out = dict(values)
    for key in ("GEN_PERIODS", "GEN_INTERVAL_DAYS"):
        if key not in out:
            continue
        raw = str(out[key]).strip()
        try:
            iv = int(raw)
        except (TypeError, ValueError):
            # 【2026-10-18】非数字/空串**不能静默放行**：宏里 `parseInt` 会回落成 1，
            # 结果"设了却按 1 跑"且没有任何提示。这里显式改成合法默认值并喊出来。
            out[key] = "1"
            app_logger.info(f"! {key}={raw!r} 不是整数，已按 1 处理（否则宏会静默停用该设置）。")
            continue
        lo, hi = INT_BOUNDS.get(key, (None, None))
        if lo is None or hi is None:
            continue
        if not (lo <= iv <= hi):
            fixed = max(lo, min(hi, iv))
            out[key] = str(fixed)
            app_logger.info(f"! {key}={iv} 超出合法范围 {lo}~{hi}，已钳到 {fixed}"
                  "（否则会生成错误日期/期数）")
    return out
