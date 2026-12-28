#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""dist 新鲜度闸：**源码改了而 exe 落后 ⇒ 判红**（2026-07-20 交付评审 · 阻断项）。

问题
----
2026-07-20 实测：``dist/监测数据自动添加工具.exe`` 的文件版本是 **2026.10.18.2232**，
此后 8 个提交改了 ``web/backend/app/**`` 与 ``web/desktop_shell.py``（含 R4 鉴权修复）。
而 ``tools/release.py`` 第 ⑦ 步**优先读 exe 自己的版本资源**、只检查四件套"存在" ⇒
**今日直接跑第⑦步会打旧 exe，并且全绿** —— 照现状发版＝交付旧程序。

判据
----
1. ``dist/`` 里没有 exe ⇒ **显式 SKIP**（退出码 2；本机没构建过，不是缺陷）。
2. 读 exe 的文件版本（``年.月.日.HHMM``）⇒ 折成**构建时刻**。
3. 取**最后一次改动「随 exe 发布的代码」的提交时刻**：

   - ``src/**``（业务实现）、
   - ``web/**``（后端 + 前端 + 桌面外壳）、
   - ``packaging/*.spec``（打包配置）、
   - ``requirements.txt`` / ``requirements-dev.txt``（声明的运行期/构建工具链输入）。
     ``requirements.lock`` 是生成物、构建链不读 ⇒ 不计入（见下方 2026-12-06 说明）。

   ⚠ **不含** docs/ tests/ tools/：改了文档不该让"exe 过期"。
4. 构建时刻 **早于** 最后一次改动时刻 ⇒ **判红**（exe 里没有那些改动）。
5. 另加一条：exe 版本与 ``src/monitor_tool/utils/version.py`` 的**版本段**不一致 ⇒
   判红（发版号与程序里的版本号对不上 ⇒ 用户看到的版本号是假的）。

用法
----
::

    web/backend/.venv/Scripts/python.exe tools/_verify_dist_freshness.py
    web/backend/.venv/Scripts/python.exe tools/_verify_dist_freshness.py --selftest

退出码：0 = 新鲜；1 = 过期（须重建）；2 = 环境缺失（显式 SKIP，不是"通过"）。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import os
import re
import subprocess
import sys

# Windows 控制台默认 cp936：判据文案含 ⇒ 等符号时必须降级，不能让"打印失败"
# 伪装成守卫失败（其余 tools 脚本采用同一兜底口径）。
for _stream in (sys.stdout, sys.stderr):
    getattr(_stream, "reconfigure", lambda **_kwargs: None)(errors="replace")

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import _lib  # noqa: E402 — 版本段比对口径的单一源（见 _lib.release_date_parts）

EXE_NAME = "监测数据自动添加工具.exe"

# 会进 exe 的代码/配置路径（改了它们 ⇒ 必须重建 exe）
# ⚠ 只含**进 exe 的东西**：
#   · src/ web/            —— 业务实现 + 后端 + 前端 + 桌面外壳；
#   · packaging/*.spec     —— 打包配置（决定 exe 里装了什么）；
#   · requirements.txt / requirements-dev.txt —— 声明的运行期/构建工具链输入。
# ⚠ **不含 `requirements.lock`**（2026-12-06 · §521）：它是**生成物**（审计/可复现安装用），
#   构建链本身不读它；锁里既有运行期传递依赖、也有 pure-dev 包（filelock / virtualenv 一类，
#   不在 PYZ 里）。把它当"随包代码"会让一次 pure-dev 的 CVE 修复也要求重建 + 真机全批，
#   而 exe 内容实际不变。运行期直接依赖仍由 `requirements.txt` 守住；构建工具链由
#   `requirements-dev.txt` 守住。锁的新鲜度由 `_verify_requirements_lock` + CI 的 pip-audit 守。
# ⚠ **不含** `packaging/installer.iss`：它只决定**安装器**长什么样，**不进 exe**。
#   （它的一致性由 tools/_verify_installer_version.py 单独守：A-37 · WP-12 起改为
#   「无兜底版本 + 漏传 /DAppVersion 即 #error 失败」，不再比对本文件里的版本号。）
#   2026-07-20 实测踩到：发版后只改 installer.iss 里的版本字面量
#   （构建时用的是显式 /DAppVersion=，字面量对本版安装器**毫无影响**），
#   却因它落在"打包目录"里而把 exe 判成过期 ⇒ **误报**，会让人以为必须重建。
SHIPPED_PATHS = ("src", "web", "packaging/监测报表平台_WebView.spec",
                 "packaging/监测数据自动添加工具.spec",
                 "requirements.txt", "requirements-dev.txt")

#: **不进 exe 的测试资产**（2026-10-24 补口径）：
#:   · ``web/backend/tests/**`` —— 后端契约测试（含 conftest / 夹具）
#:   · ``web/frontend/src/**/*.test.ts(x)`` / ``*.spec.ts(x)`` —— 前端单测
#:
#: ⚠ **为什么必须排除**：本守卫的 docstring 明写「⚠ **不含** docs/ **tests**/ tools/：
#:   改了文档不该让"exe 过期"」⇒ 但原实现按路径前缀 ``web/`` **整体**纳入 ⇒
#:   把 ``web/backend/tests/**`` 也算成了「随 exe 发布的代码」⇒ **口径与声明矛盾**。
#:   实测后果（2026-10-24）：改一条**契约测试**就让本守卫判红 ⇒ 要求「重建 exe +
#:   安装器」⇒ 而本机**没有 Inno Setup** ⇒ 安装器重建不了 ⇒ **死锁**
#:   （改测试本不该动交付物）。
#:   ⇒ 现按**声明**对齐：测试资产不参与"exe 是否过期"的判定。
#:
#: ⚠ **不放宽真判据**：``web/backend/app/**``、``web/desktop_shell.py``、
#:   ``web/frontend/src/**``（非测试）、``src/**``、``packaging/*.spec``、
#:   ``requirements.txt`` / ``requirements-dev.txt`` 仍计入 ⇒ 改了它们照样判红
#:   （见 --selftest 的断言）；``requirements.lock`` 是生成物、构建链不读 ⇒ 不计入。
NOT_SHIPPED_PREFIXES = ("web/backend/tests/",)
NOT_SHIPPED_SUFFIXES = (".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx")


def _is_shipped(rel: str) -> bool:
    """该路径是否属于「随 exe 发布的代码/配置」。"""
    rel = rel.replace("\\", "/")
    # ⚠ 测试资产**不进 exe** ⇒ 先排除（否则改一条契约测试就要求重建 exe）
    if rel.startswith(NOT_SHIPPED_PREFIXES):
        return False
    if rel.endswith(NOT_SHIPPED_SUFFIXES):
        return False
    if rel.startswith("src/") or rel.startswith("web/"):
        return True
    if rel.startswith("packaging/") and rel.endswith(".spec"):
        return True
    return rel in ("requirements.txt", "requirements-dev.txt")


def _git(*args: str) -> str:
    try:
        r = subprocess.run(["git"] + list(args), cwd=_ROOT, capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
    except OSError as exc:
        raise RuntimeError("git 不可用：%r" % (exc,))
    return (r.stdout or "").strip()


def _exe_version(path: str) -> str:
    """exe 的文件版本（``年.月.日.HHMM``）；读不出返回空串。"""
    sys.path.insert(0, _HERE)
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_rel", os.path.join(_HERE, "release.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    try:
        return m._exe_file_version(path) or ""
    except Exception:  # noqa: BLE001 — 读不出版本不该让守卫崩
        return ""


def _version_stamp(ver: str) -> _dt.datetime | None:
    """``2026.10.18.2232`` ⇒ datetime（当天的 22:32）。"""
    parts = ver.split(".")
    if len(parts) != 4:
        return None
    try:
        return _dt.datetime(int(parts[0]), int(parts[1]), int(parts[2]),
                            int(parts[3][:2]), int(parts[3][2:]))
    except (ValueError, IndexError):
        return None


#: git 查询时的**分块大小**（每块一条 git 命令）。
#:
#: ⚠ **为什么分块而不是「一条命令塞全部路径」**：argv 有长度上限（Windows 32 767 字符）
#:   ⇒ 146 个受管路径已约 5 000 字符 ⇒ 随仓库长到 ~900 个文件就**撞上限**
#:   ⇒ git 抛 OSError ⇒ 旧实现**吞掉异常 ⇒ 静默 PASS**（守卫恒绿，比守卫红更坏）。
#:   ⇒ 分块后每条命令只有 40 个路径（≈1 600 字符）⇒ **永不撞上限**。
#:   ⚠ 为什么**不按目录前缀**分组：`web/backend/tests/**` 是**测试资产、不进 exe**
#:     （见 NOT_SHIPPED_PREFIXES）⇒ 按目录查会把「只改了测试」的提交算成
#:     「改了交付代码」⇒ **假红**（改测试就要重建 exe）⇒ 路径集必须**逐字精确**。
_CHUNK = 40


def _exe_mtime(path: str) -> "_dt.datetime | None":
    """exe 文件的 mtime（本地时区、naive）；取不到 ⇒ **None**（不参与判定，不猜）。"""
    try:
        return _dt.datetime.fromtimestamp(os.path.getmtime(path))
    except OSError:
        return None


def _chunks(items: list[str], size: int) -> list[list[str]]:
    """把列表切成固定大小的块（保序）。"""
    return [items[i:i + size] for i in range(0, len(items), size)]


def _git_in(root: str, *args: str) -> str:
    """在指定仓库根跑只读 git 命令；**失败必须响亮**（rc≠0 抛 RuntimeError ⇒ 上层判红）。

    旧实现失败返回空串，调用方 ``if not sha: continue`` 静默跳过该分块 ⇒ 某个分块
    失败就可能漏掉最新改动（与 S6-3「git 查询失败 ⇒ 判红，不得静默 PASS」自相矛盾）。
    """
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30)
    if r.returncode != 0:
        raise RuntimeError("git %s 失败（rc=%d）：%s"
                           % (" ".join(args), r.returncode,
                              (r.stderr or "").strip()[:200]))
    return (r.stdout or "").strip()


def _last_shipped_change(root: str = _ROOT) -> tuple[tuple[str, _dt.datetime] | None, str]:
    """最后一次改动「随 exe 发布的代码」的提交。

    返回 ``((sha, 时刻), 说明)``；**提交为 None ⇒ 说明里写清「为什么判不出」**。

    ⚠【§120 轮 · S6-3 · 修 fail-open】旧实现把「git 查询失败」与「没有 git 历史」
      **一并**吞成 ``None`` ⇒ 上层一律当「判不了 ⇒ 不假红 ⇒ PASS」
      ⇒ **守卫恒绿**（最坏的一种失效）。⇒ 现在**如实区分**：
      · 无 ``.git``（导出的源码包）⇒ 环境缺失 ⇒ 上层判 **SKIP(2)**；
      · git 查询失败（OSError / 非法输出）⇒ **判红**（不得静默 PASS）。
    """
    if not os.path.isdir(os.path.join(root, ".git")):
        return None, ("本目录**不是 git 检出**（无 .git）⇒ 判不出「exe 是否落后于源码」"
                      "（这是环境缺失，不是「通过」）")
    try:
        files = subprocess.run(["git", "ls-files", "-z"], cwd=root,
                               capture_output=True).stdout.decode("utf-8", "replace")
        paths = [p for p in files.split("\0") if p and _is_shipped(p)]
        if not paths:
            return None, "git 里没有任何「随 exe 发布的代码」⇒ 判不出"
        best: tuple[str, _dt.datetime] | None = None
        for chunk in _chunks(paths, _CHUNK):
            sha = _git_in(root, "log", "-1", "--format=%H", "--", *chunk)
            if not sha:
                continue
            ts = _git_in(root, "log", "-1", "--format=%cI", "--", *chunk)
            try:
                # ⚠ 统一成**本地 naive** 时刻：exe 版本号（年.月.日.HHMM）就是本地构建时刻，
                #   而 %cI 带时区偏移 ⇒ 不归一就会 "can't compare offset-naive and offset-aware"。
                when = _dt.datetime.fromisoformat(ts).astimezone().replace(tzinfo=None)
            except (TypeError, ValueError):
                continue
            if best is None or when > best[1]:
                best = (sha, when)
        if best is None:
            return None, "git log 对「随 exe 发布的代码」查不到任何提交 ⇒ 判不出"
        return best, ""
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        return None, "git 查询失败：%r" % (exc,)


def _source_release_version() -> str:
    """读语义版本单一源（`src/monitor_tool/utils/version.py` 的 `__version__`）。

    读不到 ⇒ 空串（调用方据此**不做**版本段判定，而不是猜一个）。
    刻意不 import 那个模块：本守卫要在任何环境下秒级跑，而 import 会连带触发
    `monitor_tool/__init__.py`（同 `_verify_exe_icon.source_version` 的理由）。
    """
    try:
        text = open(os.path.join(_ROOT, "src", "monitor_tool", "utils", "version.py"),
                    encoding="utf-8").read()
    except OSError:
        return ""
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else ""


def _unpadded(version: str) -> str:
    """把语义版本的前三段转成「exe 里会长的样子」（去前导零）。

    exe 的 `FileVersion` 是 Windows 数值四段 ⇒ `2026.11.01` 进 exe 必然变成 `2026.11.1`；
    本函数只做这一件事，供 `--selftest` 构造"同一个版本的 exe 侧写法"。
    解析不出三段 ⇒ 空串（自检会因此判红，不静默跳过）。
    """
    parts = _lib.release_date_parts(version)
    return "" if parts is None else ".".join(str(x) for x in parts)


def _bump_day(dotted: str) -> str:
    """把「年.月.日」的**日**加一（自检用：构造一个只差一天的"真漂移"版本）。

    ⚠ 不做日历进位（12 月 31 日会变 32）——自检只关心"三段里有一段不同"，
      日期合法性与本题无关；若 `dotted` 解析不出则原样返回（上层会因此判红）。
    """
    parts = _lib.release_date_parts(dotted)
    if parts is None:
        return dotted
    return ".".join(str(x) for x in (parts[0], parts[1], parts[2] + 1))


def check_freshness(exe_path: str, notes: "list[str] | None" = None) -> list[str]:
    """返回问题列表（空 = 新鲜）。纯函数式判定，便于 --selftest 喂合成输入。

    ``notes``：可选的**说明收集器**（不改变判定，只把「用了第二条证据」这件事带出来）；
    传 None 时不收集 ⇒ 判定与从前逐字相同。
    """
    problems: list[str] = []
    ver = _exe_version(exe_path)
    if not ver:
        return ["读不出 exe 的文件版本（%s）—— 无法判定新鲜度，请重建" % exe_path]
    built = _version_stamp(ver)
    if built is None:
        return ["exe 版本号格式异常：%r（期望 年.月.日.HHMM）" % ver]
    last, why = _last_shipped_change()
    if last is None:
        # ⚠【§120 轮 · S6-3】判不出 ⇒ **判红**，不再静默 PASS
        #   （旧实现把「git 查询失败」也吞成 None ⇒ 守卫恒绿 ⇒ 最坏的失效形态）。
        #   「本机不是 git 检出」由 main() 提前判成 SKIP(2)（环境缺失 ≠ 缺陷）。
        return ["无法判定「最后一次改动交付代码的提交」：%s\n"
                "      ⇒ **判红**（不得静默 PASS：守卫恒绿比守卫红更坏）" % why]
    sha, when = last
    # ⚠ **必须按「分钟」比**：exe 的版本号（年.月.日.HHMM）只有**分钟**精度，
    #   而提交时间带秒 ⇒ 同一分钟内"先提交、后构建"会被算成"构建早于提交" ⇒ **误报**
    #   （2026-07-20 实测踩到：01:46 提交、01:46 构建 ⇒ 判成 exe 落后，打不出包）。
    #   ⇒ 口径：**提交落在构建分钟的下一分钟或更晚** ⇒ 才算 exe 落后。
    # ⚠【§120 轮 · S6-3】**分钟粒度是故意保留的**（改秒级会**假红**：exe 版本号只知道
    #   构建时刻到**分钟** ⇒ 提交 21:27:30、构建 21:27:00 会被误判成「exe 落后」）。
    #   代价是**漏判**「同一分钟内先构建、后提交」⇒ 该边界在此**如实登记**（不假装没有）。
    if when.replace(second=0, microsecond=0) > built.replace(second=0, microsecond=0):
        # 【§163 · run 1771 实测】版本戳那四段**不是同一个时钟**：日期段来自**发布版号**
        #   （`version_info.txt` / `version.py`），HHMM 段来自**构建那一刻的时钟** ⇒ CI 与任何
        #   跨过午夜的构建，把两段拼出来的时间**不代表一个真实时刻**：本地 00:44 构建 ⇒ 戳成
        #   「2026.11.1.0044」而文件真正写出是在 11-02 00:44 ⇒ 被判「落后约 24 小时」。
        #   run 1771 的 `release-gate` 就红在这一格 ⇒ **真机 E2E 那一格根本没被执行**；
        #   夜间 schedule 历来全红（runs 表里 1521/1578/1626/1670/1707 无一幸免）同因。
        # ⇒ 口径（**不是放宽，是补第二条证据**）：版本戳说落后时再看 exe 的**文件写出时刻**；
        #   只有「文件确实是在那次提交之后写出来的」才放行，并把这条替代证据**打印出来**。
        #   版本戳不落后时**根本不查 mtime** ⇒ 本地正常发版路径与从前逐字相同，不开新洞。
        #   ⚠ 已登记的漏判面：把一份**同版号**的旧 exe 复制进 dist（mtime 变新）可骗过这一格；
        #     同日的第一判据仍然生效，且 `_verify_release_artifacts` / 交付四件套的 sha 对账
        #     会在别处把「复制来的件」顶出来 ⇒ 不为这一面把夜间门禁永久打死。
        mtime = _exe_mtime(exe_path)
        if mtime is not None and mtime.replace(second=0, microsecond=0) >= when.replace(
                second=0, microsecond=0):
            if notes is not None:
                notes.append(
                    "exe 版本戳 %s 的日期段来自发布版号、HHMM 来自构建时钟 ⇒ 拼出的时刻不代表真实"
                    "构建瞬间（跨过午夜必然如此）；改由文件写出时刻 %s 作证 ⇒ 判新鲜。"
                    "⚠ 这条替代证据只救「时间轴」，不救版本号一致性判据。"
                    % (ver, mtime.strftime("%Y-%m-%d %H:%M")))
        else:
            problems.append(
                "dist 里的 exe **落后于源码**：exe 版本 %s（构建于 %s），"
                "而最后一次改动「随 exe 发布的代码」的提交 %s 在 %s ⇒ 那些改动**不在**exe 里%s"
                % (ver, built.strftime("%Y-%m-%d %H:%M"), sha[:8],
                   when.strftime("%Y-%m-%d %H:%M"),
                   "" if mtime is None else
                   "（文件 mtime=%s 也早于该提交 ⇒ 两条证据都说旧）"
                   % mtime.strftime("%Y-%m-%d %H:%M")))
    # 版本段与 version.py 是否一致
    src_ver = _source_release_version()
    if src_ver:
        # ⚠ **按数值比前三段**（口径单源在 `_lib.same_release_date`）：exe 的
        #   FileVersion 是 Windows **数值**四段、存不下前导零 ⇒ 源 `2026.11.01`
        #   进 exe 必然变 `2026.11.1`；按字符串比会把同一个版本判成"漂移"
        #   （§161 轮日号 <10 时首次假红，`_verify_exe_icon` 同时红）。
        same = _lib.same_release_date(ver, src_ver)
        if same is False:
            problems.append(
                "exe 的版本号与源码不一致：exe=%s / 源码 version.py=%s ⇒ "
                "用户看到的版本号是假的" % (ver, src_ver))
        elif same is None:
            problems.append(
                "exe 或源码的版本段解析不出来（exe=%s / version.py=%s）⇒ "
                "**判红不猜**（铁律 2：读不出不等于一致）" % (ver, src_ver))
    return problems


def _selftest() -> list[str]:
    """判别力自检：合成输入下判定必须正确。"""
    global _exe_version, _last_shipped_change, _source_release_version, _exe_mtime
    problems: list[str] = []
    # 版本号 → 时刻
    if _version_stamp("2026.10.18.2232") != _dt.datetime(2026, 10, 18, 22, 32):
        problems.append("版本号 → 时刻 解析不对")
    if _version_stamp("乱写") is not None or _version_stamp("2026.10.18") is not None:
        problems.append("非法版本号没有被判为 None")
    # 路径口径（2026-10-24 补）：**交付代码算 shipped / 测试资产不算**
    # ⚠ 这四条是本守卫「哪些改动会让 exe 过期」的核心判据 ⇒ 必须有判别力：
    #   把排除逻辑去掉（把 tests 重新算成交付代码）⇒ 下面两条必须判红。
    shipped_must = (
        "web/backend/app/api/tasks.py",       # 后端交付代码
        "web/desktop_shell.py",               # 桌面外壳
        "web/frontend/src/pages/Settings.tsx",  # 前端源码（非测试）
        "src/monitor_tool/core/readback.py",  # 业务实现
        "requirements.txt",                   # 运行期直接依赖（进 exe 闭包）
        "requirements-dev.txt",               # 构建工具链（PyInstaller 等）
    )
    for rel in shipped_must:
        if not _is_shipped(rel):
            problems.append("交付代码 %s 被误判为「不进 exe」⇒ 改它不会重建 exe（漏判）" % rel)
    not_shipped_must = (
        "web/backend/tests/test_api_contract.py",  # 后端契约测试
        "web/backend/tests/conftest.py",            # 契约夹具
        "web/frontend/src/pages/Settings.test.tsx",  # 前端单测
        "docs/开发日志.md",                        # 文档（本来就不算）
        "requirements.lock",                       # 生成物：审计/复现用，构建链不读
    )
    for rel in not_shipped_must:
        if _is_shipped(rel):
            problems.append("测试/文档资产 %s 被算成「随 exe 发布」⇒ 改它就要求重建 exe（误判）" % rel)
    # 【2026-10-30 · W0-1 复核】**判不出 ⇒ 必须判红**（§120 S6-3 的 fail-open 修复）。
    # ⚠ 用合成输入直接打 `check_freshness` 的「last 为 None」分支：
    #   把 exe 版本与「最后提交」都替换成桩 ⇒ 不依赖本机 dist / git 状态。
    #   若有人把它改回 `return []`（静默 PASS）⇒ 本自检立刻判红。
    _orig_ver, _orig_last = _exe_version, _last_shipped_change
    _orig_src = _source_release_version
    _orig_mtime = _exe_mtime
    _exe_version = lambda _p: "2026.10.18.2232"  # noqa: E731
    _last_shipped_change = lambda *_a, **_k: (None, "模拟：git 查询失败")  # noqa: E731
    try:
        _probs = check_freshness("dummy-not-used.exe")
    finally:
        _exe_version, _last_shipped_change = _orig_ver, _orig_last
    if not _probs:
        problems.append("判不出最后提交时未判红（fail-open 复发：守卫恒绿）")
    src = _source_release_version()
    if not src:
        problems.append("读不到 version.py 的 __version__ ⇒ 版本段判据无法自检")
    else:
        # 【§161 轮】版本段比对的**三向**判别力（前导零假红的根治实证）。
        # exe 的 FileVersion 是 Windows **数值**四段 ⇒ 语义源 `2026.11.01` 进 exe 必然变成
        # `2026.11.1`。若判据仍按字符串比前三段，本机现在就会**假红**（本轮实测踩过），
        # 所以这一支必须"判绿"；而"真漂移"和"读不出"两支必须"判红"——
        # 三只一起钉，短路成恒绿或恒红都过不了自检。
        fresh_when = _dt.datetime(2000, 1, 1)      # 让"落后于源码"那一判据恒不触发
        unp = _unpadded(src)
        if unp == src:
            print("  （本机 version.py 三段都无前导零 ⇒ 补零那一支与「恒等」同形，如实说明）")
        for tag, exe_ver, src_stub, want_red in (
            ("同一版本（exe 侧无前导零）", unp + ".1214", src, False),
            ("真漂移（日号 +1）", _bump_day(unp) + ".1214", src, True),
            ("源版本段读不出", unp + ".1214", "乱写", True),
        ):
            _exe_version = lambda _p, _v=exe_ver: _v  # noqa: E731 - 桩：喂合成 exe 版本
            _last_shipped_change = lambda *_a, **_k: (((("s" * 40), fresh_when)), "")  # noqa: E731
            _source_release_version = lambda _s=src_stub: _s  # noqa: E731
            try:
                got = check_freshness("unused.exe")
            finally:
                (_exe_version, _last_shipped_change,
                 _source_release_version) = _orig_ver, _orig_last, _orig_src
            red = any("版本" in x for x in got)
            if red != want_red:
                problems.append("版本段自检「%s」期望 %s，实际 %s（exe=%s / 源=%s，读数=%s）"
                                % (tag, "判红" if want_red else "判绿",
                                   "判红" if red else "判绿", exe_ver, src_stub, got))
    # 【§163 · run 1771】「第二条证据」那一支的四格判别力。
    #   背景：exe 版本戳的日期段来自**发布版号**、HHMM 段来自**构建时钟** ⇒ 跨过午夜后两者拼出来
    #   的不是真实时刻（CI 与夜间轮次被这条假红挡着，真机 E2E 因此从未被执行）。放行只发生在
    #   「文件确实是提交之后写出来的」，而且**必须留下说明**（不静默放宽）。
    _stale_ver = "2026.11.1.0044"                       # 戳 = 2026-11-01 00:44
    _commit_at = _dt.datetime(2026, 11, 2, 0, 34)      # 提交 = 11-02 00:34（晚于戳 ⇒ 旧判据会假红）
    # ⚠ 这三格测的是**时间轴**（跨午夜假红 + mtime 兜底），所以桩必须**内部自洽**：「源版本」
    #   跟着合成 exe 的发布日期走，**绝不读真实 version.py**。原先读的是 `_unpadded(_orig_src())`
    #   ⇒ 每次 bump 版本，`check_freshness` 顺带判出「版本号与源码不一致」，把「放行」那格撑成判红
    #   —— §161 那族「只有发版当天才露头」的判据缺陷又一格（本轮 bump 到 2026.11.02 时撞上：
    #   **红的是自检，不是产品**）。下面那格「读数里不许出现版本轴」把这条依赖钉成判据。
    _stale_src = _unpadded(_stale_ver)
    _time_cases = (
        ("mtime 新于提交 ⇒ 放行且必须有说明", _dt.datetime(2026, 11, 2, 0, 44), False, True),
        ("mtime 也早于提交 ⇒ 必须判红并点名两条证据", _dt.datetime(2026, 10, 31, 9, 0), True, False),
        ("mtime 取不到 ⇒ 必须判红（不猜）", None, True, False),
    )

    def _time_axis(src_stub):
        """跑三格并返回逐格读数；桩只由**入参与合成常量**决定（不碰本机 dist / git / 真实源）。"""
        global _exe_version, _last_shipped_change, _source_release_version, _exe_mtime
        out = []
        for _t, _mt, _want_red, _want_note in _time_cases:
            _exe_version = lambda _p, _v=_stale_ver: _v  # noqa: E731
            _last_shipped_change = lambda *_a, **_k: (("s" * 40, _commit_at), "")  # noqa: E731
            _source_release_version = lambda _s=src_stub: _s  # noqa: E731
            _exe_mtime = (lambda _p, _m=_mt: _m)  # noqa: E731
            _notes: list[str] = []
            try:
                _got = check_freshness("synthetic.exe", notes=_notes)
            finally:
                (_exe_version, _last_shipped_change, _source_release_version,
                 _exe_mtime) = _orig_ver, _orig_last, _orig_src, _orig_mtime
            out.append((_t, bool(_got), bool(_notes), _got))
        return out

    for (_tag, _red, _noted, _got), (_t2, _mt, _want_red, _want_note) in zip(
            _time_axis(_stale_src), _time_cases):
        if _red != _want_red:
            problems.append("第二条证据自检「%s」期望 %s，实际读数=%s"
                            % (_tag, "判红" if _want_red else "判绿", _got))
        if _noted != _want_note:
            problems.append("「%s」的说明在场=%s（期望=%s）⇒ 放行必须留下证据，不得静默放宽"
                            % (_tag, _noted, _want_note))
        if any(("与源码不一致" in x or "版本段解析不出来" in x) for x in _got):
            problems.append("时间轴格「%s」的读数里出现**版本轴**判据（%s）⇒ 桩读到了真实 version.py "
                            "或不内部自洽 ⇒ 每次 bump 版本都会把自检撑成假红"
                            % (_tag, next(x for x in _got
                                          if ("与源码不一致" in x or "版本段解析不出来" in x))[:70]))
        if _want_red and _mt is not None and _got and "两条证据都说旧" not in _got[0]:
            problems.append("判红时没点名两条证据（读数=%s）⇒ 修法信息不全" % _got[0][:90])
    # 反向第四格：版本戳本来就新 ⇒ **不许去查 mtime**（否则判据被整体换成 mtime = 开了新洞）
    _exe_version = lambda _p: "2026.11.2.0100"  # noqa: E731 - 戳晚于提交
    _last_shipped_change = lambda *_a, **_k: (("s" * 40, _commit_at), "")  # noqa: E731
    _source_release_version = lambda: _stale_src  # noqa: E731

    def _boom(_p):
        raise AssertionError("版本戳新鲜时不该查 mtime")

    _exe_mtime = _boom  # noqa: E731
    _got2 = ["<未到达>"]
    try:
        _got2 = check_freshness("synthetic.exe")
    except AssertionError as _exc:
        problems.append("版本戳不落后时仍然去查了 mtime（%s）⇒ 判据被整体替换，开了新洞" % (_exc,))
    finally:
        (_exe_version, _last_shipped_change, _source_release_version,
         _exe_mtime) = _orig_ver, _orig_last, _orig_src, _orig_mtime
    # 只看**新鲜度**那条读数：本格的桩故意让版本号轴不一致（合成戳必须晚于提交才能测
    # 「不查 mtime」这条路径），而版本段一致性由上面「版本段两向」那几格负责。
    if any("落后于源码" in x for x in _got2):
        problems.append("版本戳新鲜却被判「落后于源码」（误红）：%s"
                        % next(x for x in _got2 if "落后于源码" in x)[:90])

    # 新鲜 vs 过期
    exe = os.path.join(_ROOT, "dist", EXE_NAME)
    if os.path.isfile(exe):
        real = check_freshness(exe)
        if real:
            print("  （提示：本机 dist 当前就是过期的 —— 那是真结论，不算自检失败）")
            for p in real:
                print("    · " + p)
    print("  判别力自检：版本解析 / 过期判定 / 路径口径 / 判不出必红（fail-closed）/"
          "版本段两向（含前导零）五类、跨午夜那条假红的**第二条证据**四格（放行必留说明 / "
          "mtime 也旧必红 / mtime 取不到必红 / 戳新时不许查 mtime）均符合预期 ✓")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="dist 新鲜度闸（源码改了而 exe 落后 ⇒ 判红）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检")
    ap.add_argument("--exe", default=os.path.join(_ROOT, "dist", EXE_NAME))
    args = ap.parse_args(argv)

    print("===== _verify_dist_freshness =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("----- 结果：PASS -----")
        return 0

    if not os.path.isfile(args.exe):
        print("  SKIP：没有 %s（本机没构建过）—— 显式跳过，不是『通过』" % args.exe)
        return 2
    # ⚠【§120 轮 · S6-3】**不是 git 检出** ⇒ 判不出「exe 是否落后于源码」
    #   ⇒ 判 **SKIP(2)**（环境缺失 ≠ 缺陷），而不是静默 PASS（守卫恒绿）。
    if not os.path.isdir(os.path.join(_ROOT, ".git")):
        print("  SKIP：本机**不是 git 检出**（无 .git）⇒ 判不出「exe 是否落后于源码」"
              "—— 这是环境缺失，**不是「通过」**")
        return 2
    notes: list[str] = []
    problems = check_freshness(args.exe, notes=notes)
    for n in notes:
        print("  说明 " + n)
    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL（%d 项）-----" % len(problems))
        print("  修复：重建 exe（py -3 tools/dev.py build --version <全版本>）"
              "—— 发版前必须让 dist 与源码一致。")
        return 1
    print("  dist 的 exe 与源码一致（构建时刻不早于最后一次代码改动）✓")
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
