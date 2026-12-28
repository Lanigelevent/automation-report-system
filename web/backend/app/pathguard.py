# -*- coding: utf-8 -*-
"""本地路径的「允许根」守卫（R4-4 · 绝对路径注入）。

为什么需要
----------
``POST /api/tasks`` 的 ``dailyPath`` / ``pdfPath`` 此前只校验**扩展名**，
接受任意绝对本地路径。而这两个参数都是**写目标**：

* ``dailyPath`` —— 服务会**打开并保存**它（刷新外部链接 → Save），
  还会在它旁边建 ``backups/``。⇒ 可把服务当"任意 xlsx 改写器"用；
* ``pdfPath``  —— 服务会**先删后写**（``wps_pdf._guard_pdf_target``）。

配合 ``--allow-anonymous``（局域网暴露）且未启用 token 时，远程主机就能
让服务去动**任意本地文件**。这与仓内已有的两条同型判据是同一类问题：
"上传名只取 basename + 扩展名白名单"（``api/datasets.py``）、
"下载按记录白名单"（``api/reports.py``）。

口径
----
**路径必须落在"已配置的根"之内**，否则 400。根有三类来源，缺一不可：

1. **模板目录**（``config.TEMPLATE_DIRS``）—— 汇总表与日报表本来就住在这里；
   Web 界面的日报表下拉框也**只列**这些目录里的文件 ⇒ 本守卫与界面**完全一致**，
   不会挡住用户能选出来的任何一个日报表。
2. **数据目录**（``config.DATA_DIR`` / ``config.REPORTS_DIR``）—— 工具自己的产物落点。
3. **用户显式追加的根**：
   · 环境变量 ``MONITOR_WEB_PATH_ROOTS``（``os.pathsep`` 分隔）；
   · 设置项 ``settings.pathRoots``（字符串数组，界面「设置 · 允许的目录」可编辑）。

第 3 条是"**已配置**"三个字的落点：交付目录（如 ``D:\\交付\\``）不在默认根里，
用户必须**显式**把它登记进来 —— 这正是"允许任意路径"与"拒绝任意路径"之间
那条可审计的中间地带。

判据实现
--------
输入**必须是绝对路径**（``~`` 展开后判；``C:foo`` 这类盘符相对也拒）——
相对写法按进程 CWD 解析，而 CWD 随启动方式变化（源码直跑 = 仓库根，
冻结态 = 用户目录）⇒ 同一请求两种形态落到不同文件。这条在 ``resolve()``
**之前**判定，且文案与"越界"分开（相对路径的修法是改绝对，不是登记目录）。

``Path.resolve()`` 后用 ``is_relative_to`` 判定 ⇒

* ``..`` 穿越被**归一化**掉（``C:\\ok\\..\\..\\Windows\\x.pdf`` ⇒ 落到 ``C:\\Windows\\x.pdf`` ⇒ 拒绝）；
* 符号链接/目录联接被**解引用**（允许目录里指向外部的联接 ⇒ 解引用后在外面 ⇒ 拒绝）；
* Windows 上大小写不敏感（``PureWindowsPath`` 的比较是 casefold 的）。

⚠ **只守 Web API 边界，不下沉到 ``core.run_core``**：桌面版（``src/monitor_tool``）
与真机 UAT 脚本都把**任意临时目录**当日报表/产物落点（那是它们的设计），
下沉会直接打断它们。Web 服务的不信任输入**只从 HTTP 进来**，API 层就是那道边界。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable

from . import config

# 额外的允许根：环境变量（os.pathsep 分隔；Windows 是 ';'，POSIX 是 ':'）
ENV_EXTRA_ROOTS = "MONITOR_WEB_PATH_ROOTS"
# 设置里的额外允许根（设置键名；字符串数组）
SETTINGS_EXTRA_KEY = "pathRoots"


def _resolve(raw: Any) -> Path | None:
    """把**配置项**（根目录）解析成绝对路径；解析不了（非法/空）⇒ None。

    ⚠ 只给"根"用。**不可信输入**必须走 :func:`_resolve_input` —— 那个会拒绝
    相对路径，理由见其 docstring（这不是洁癖，是同一请求在两种形态下指向
    不同文件的实测隐患，见评审报告 P3）。
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return Path(text).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def is_absolute_input(raw: Any) -> bool:
    """不可信输入是否**自带完整位置**（``~`` 展开后再判）。

    ``C:foo`` 这类"盘符相对"写法**不算**绝对路径（``Path.is_absolute()`` 为 False）
    —— 它同样按进程 CWD 解析，正是本判据要挡住的东西。
    """
    if raw is None:
        return False
    text = str(raw).strip()
    if not text:
        return False
    try:
        return Path(text).expanduser().is_absolute()
    except (OSError, RuntimeError, ValueError):
        return False


def _unsafe_win_component(part: str) -> bool:
    """Windows 会把分量尾随空格/点归一掉；含 ``:`` 的是 ADS（``file.xlsm:stream``）。

    ``.`` / ``..`` 是合法相对分量（由 resolve 归一），不算不安全。
    """
    if part in (".", "..", "/", "\\"):
        return False
    return part != part.rstrip(" .") or ":" in part


def _resolve_input(raw: Any) -> Path | None:
    """把**不可信输入**解析成绝对路径；空 / 非法 / **非绝对** ⇒ None。

    为什么输入必须绝对（2026-10-30 · 评审 P3 收口）
    -----------------------------------------------
    相对路径会按**服务端进程的工作目录**解析，而这个目录随启动方式变化：
    源码直跑 = 仓库根，冻结态 = 用户目录（甚至快捷方式的"起始位置"）。
    ⇒ 同一条 ``dailyPath`` 请求在两种形态下**落到不同文件**，日志上却长得
    一模一样 ⇒ 不可审计。老实现虽然 ``resolve()`` 后才比较根，但相对写法
    照样能经 CWD 落进允许目录并通过 —— 等于把"路径是谁定的"交给了启动方式。
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        candidate = Path(text).expanduser()
        if not candidate.is_absolute():
            return None
        # 【2026-12-25 审查轮】Windows 归一化陷阱：尾随点/空格会被系统吃掉、
        # ``:`` 后缀是 ADS ⇒ 词法校验看到的路径与实际落点可以不是同一个文件。显式拒绝。
        if os.name == "nt":
            parts = candidate.parts
            start = 1 if candidate.anchor else 0
            for part in parts[start:]:
                if _unsafe_win_component(part):
                    return None
        return candidate.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _dedup(paths: Iterable[Path | None]) -> list[Path]:
    """去重（Windows 上按小写比较），保序。"""
    out: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        if p is None:
            continue
        key = str(p).lower() if os.name == "nt" else str(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def template_roots() -> list[Path]:
    """模板/日报表所在目录（配置的「模板目录」）。"""
    return _dedup(_resolve(d) for d in config.TEMPLATE_DIRS)


def extra_roots(settings: dict[str, Any] | None = None) -> list[Path]:
    """用户**显式登记**的额外允许根（环境变量 ∪ 设置项）。

    ⚠ **只认绝对路径**：相对路径会被按**服务端进程的工作目录**解析 ——
    而那个目录随启动方式变化（源码直跑 = 仓库根，冻结态 = 用户目录）⇒
    同一份配置在两种形态下指向**不同地方** ⇒ "我明明登记了 D:\\交付" 却报不在允许列表内。
    设置项那侧由 ``api/system.py::_clean_path_roots`` 直接 400 拒掉（用户能看见）；
    环境变量这侧是运维口径，**静默跳过**并在 ``policy()`` 里如实反映（不生效就不列）。
    """
    roots: list[Path | None] = []
    for part in (os.environ.get(ENV_EXTRA_ROOTS, "") or "").split(os.pathsep):
        part = part.strip().strip('"')
        if part and os.path.isabs(part):
            roots.append(_resolve(part))
    if settings:
        vals = settings.get(SETTINGS_EXTRA_KEY)
        if isinstance(vals, (list, tuple)):
            for v in vals:
                if isinstance(v, str) and v.strip() and os.path.isabs(v.strip()):
                    roots.append(_resolve(v.strip()))
    return _dedup(roots)


def input_roots(settings: dict[str, Any] | None = None) -> list[Path]:
    """日报表（**读 + 写**目标）允许落在哪些根。"""
    return _dedup(list(template_roots()) + list(extra_roots(settings)))


def output_roots(settings: dict[str, Any] | None = None) -> list[Path]:
    """PDF（**写 / 删**目标）允许落在哪些根。

    比 :func:`input_roots` 多两个：数据目录与报表目录 —— PDF 本来就该落在这儿
    （界面默认值「留空 = 落到数据目录」）。
    """
    return _dedup(
        [_resolve(config.DATA_DIR), _resolve(config.REPORTS_DIR)]
        + list(template_roots())
        + list(extra_roots(settings))
    )


def resolve_within(raw: Any, roots: Iterable[Path | None]) -> Path | None:
    """``raw`` 归一化后若落在任一根之内 ⇒ 返回该绝对路径；否则 None。

    ⚠ **相对路径一律 None**（哪怕经 CWD 解析后恰好落在根内）：见
    :func:`_resolve_input` 的理由与 ``check_within`` 的专用文案。
    """
    p = _resolve_input(raw)
    if p is None:
        return None
    for root in roots:
        if root is None:
            continue
        try:
            if p == root or p.is_relative_to(root):
                return p
        except (OSError, ValueError):
            continue
    return None


def describe_roots(roots: Iterable[Path | None]) -> str:
    """把根列表渲染成给用户看的短清单。"""
    vals = [str(r) for r in roots if r is not None]
    if not vals:
        return "（当前没有任何允许的目录）"
    if len(vals) > 4:
        return "、".join(vals[:4]) + f" 等 {len(vals)} 个目录"
    return "、".join(vals)


def check_within(raw: Any, roots: Iterable[Path | None], *, label: str) -> tuple[bool, str]:
    """路径是否在允许根之内。返回 ``(是否通过, 失败时的可执行说明)``。

    ⚠ 失败文案必须**可执行**：说清"哪些目录被允许"+"怎么把目录加进来"，
    否则用户只看到一句"路径非法"却无从下手（本仓反复吃过的亏）。
    """
    roots = list(roots)
    if resolve_within(raw, roots) is not None:
        return True, ""
    # 相对路径与"越界"是**两种**失败，文案必须分开：前者改成绝对路径即可，
    # 后者才需要登记目录。混成一句会让用户去登记一个本来就允许的目录。
    text = "" if raw is None else str(raw).strip()
    if text and not is_absolute_input(text):
        return False, (
            "{label}必须是绝对路径（当前写法：{path}）。\n"
            "相对路径会按服务端进程的工作目录解析 —— 源码直跑与打包后的工作目录不同，"
            "同一条请求会落到不同文件，因此一律拒绝。\n"
            "请改成以盘符开头的完整路径（如 D:\\交付\\日报表.xlsm）；"
            "该目录若不在允许列表里，请先在「设置 · 允许的目录」登记它"
            "（或用环境变量 {env} 指定）。"
        ).format(label=label, path=text, env=ENV_EXTRA_ROOTS)
    return False, (
        "{label}必须位于本工具管理的目录之内，当前路径：{path}\n"
        "允许的目录：{roots}\n"
        "若该目录确实是你要写入的交付目录，请先在「设置 · 允许的目录」里登记它"
        "（或用环境变量 {env} 指定），再重试。"
    ).format(label=label, path=str(raw), roots=describe_roots(roots), env=ENV_EXTRA_ROOTS)


def policy(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """当前生效的路径策略（给 ``/api/system/info``，界面据此提示用户）。"""
    return {
        "inputRoots": [str(r) for r in input_roots(settings)],
        "outputRoots": [str(r) for r in output_roots(settings)],
        "extraRootsEnv": ENV_EXTRA_ROOTS,
        "extraRootsSetting": SETTINGS_EXTRA_KEY,
    }
