#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""**依赖钉版**守卫：CI 的安装命令 + 本机环境与锁的一致性（2026-10-24 · F10）。

它守什么
--------
F10（测试者审查）：「**release-gate 装未钉版依赖** ⇒ 真机证据与门禁跑在两套依赖上」。
⇒ 本守卫把这句话变成**两条可判定的判据**：

① **配置级**：``.gitea/workflows/ci.yml`` 里**每一处**装 requirements 的命令
   ⇒ 必须用 ``requirements.lock`` 且带 ``--require-hashes``。
   ⚠ 实测（2026-10-24）：CI 里有**两处**已按 lock+hash 装（quick-gate 与
   release-gate），但 **release-gate 的「后端 venv 自举」步的标题写着
   「钉版 requirements」**、实际却装 ``-r requirements.txt -r requirements-dev.txt``
   ⇒ **标题与实现不符** ⇒ 那一处就是 F10 的**残留病灶**。

② **数据级**：**本机 venv 已装的版本 == requirements.lock 的版本**。
   ⇒ 这是「真机证据（本地跑的那一遍）与门禁跑在同一套依赖上」的**直接判据**：
   真机证据是在**本机 venv** 里跑出来的 ⇒ 本机 venv 与锁不一致 ⇒
   证据与锁**不是一套** ⇒ 判红。

③ **审计级（§189 · A-12②新增）**：CI 里那处 SCA（``pip_audit``）的**目标必须是
   requirements.lock 且带 ``--require-hashes``** ⇒ 「审计对象 = 安装对象」。
   ⚠ 这条是本轮补上的**缺口本身**：此前 CI 按 lock 装、却按 `requirements.txt` 审，
   而 txt 只钉**直接依赖** ⇒ 传递依赖（virtualenv / filelock / certifi / setuptools）
   **从未被审过**；实测把目标换成 lock 当场抓到 **28 条已知漏洞 / 4 个包**（§189）。
   安装侧有判据①守着、审计侧过去**一条都没有** ⇒ 换回去不会有任何东西变红。

⚠ 为什么②不能省：①只保证 **CI** 按锁装 ⇒ 但**真机证据**是**本地**跑的
⇒ 本地环境漂了，CI 绿也不代表证据可信。

附：**依赖新鲜度提醒**（§213 · 路线图 W3-6 第②半 · 不是判据）
----------------------------------------------------
`requirements.lock` 上次被提交距今 > ``REMINDER_AGE_DAYS`` 天 ⇒ 打印一行「该重新解算了」。
⚠ 它**永远成不了判定**，理由是取数而不是态度：本守卫离线运行，拿不到 PyPI 上的
「最新可得版本」⇒ 龄期只能说明「多久没重新解算过」，**不能**说明「落后了多少」
（一个更安全的新版本同样会让龄期变长）。「已知漏洞」那一维由 CI 的 ``pip_audit``
（判据③，按 lock 审）负责 ⇒ 这里不重复造尺子，更不许因为"看起来旧"把门禁判红
（把正常操作判红 = 判据死亡，本仓踩过多次）。
⇒ `--selftest` 里有一格专门钉这件事：**超龄只给提示文字、不进 problems**。

判别力自检（``--selftest``；全部在**内存**里做文本/字典变换，零写盘）
--------------------------------------------------------------------
a) 把 CI 里某处安装改成 ``-r requirements-dev.txt`` ⇒ 必须判红
b) 去掉某处安装的 ``--require-hashes`` ⇒ 必须判红
c) 把 lock 里某包的版本改掉 ⇒ 必须判红（②）
d) 把本机已装版本改掉 ⇒ 必须判红（②）
e) 把审计目标从 lock 漂回 ``requirements.txt`` ⇒ 必须判红（③，§189）
f) 去掉审计命令的 ``--require-hashes`` ⇒ 必须判红（③）
g) 把审计命令整行删掉 ⇒ 必须判红（③：审计消失不得读成"没有漏洞"）

用法::

    py -3 tools/_verify_pinned_deps.py            # 判定
    py -3 tools/_verify_pinned_deps.py --selftest  # 判别力自检
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 控制台默认 cp936 ⇒ 打印 ✓/✗ 会 UnicodeEncodeError）
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CI_REL = os.path.join(".gitea", "workflows", "ci.yml")
BOOT_REL = os.path.join("tools", "ci_venv_bootstrap.py")
LOCK_REL = "requirements.lock"
VENV_REL = os.path.join("web", "backend", ".venv")

#: lock 条目：``name==version``（后面可能跟 ``\`` 续行）
RE_ENTRY = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<ver>[^\s\\]+)")

#: CI 里"装 requirements"的两种形态：
#:   ``-r "$GITHUB_WORKSPACE/repo/requirements.lock"``（单行）
#:   ``-r "$GITHUB_WORKSPACE/repo/requirements.txt" \``（跨行续）
RE_INSTALL_BLOCK = re.compile(
    r"pip\s+install[^\n]*(?:\n[^\n]*?)*?(?=\n\s*\n|\n\s{4,6}\S)", re.M)
RE_REQ_ARG = re.compile(r"-r\s+\"?\$?\{?GITHUB_WORKSPACE\}?/repo/(requirements[^\s\"']*)")

# 读文本单源（§128 轮 · 台账 N5）：与另两个守卫里的同名件逐字同构 ⇒ 转发到
# `tools/_lib.read_text`。这里取**宽松**档（缺文件返回空串）⇒ 口径逐字不变；
# 但宽松**必须**配兜底，否则就是假绿通道（本轮实测：lock 不在场时判据①根本不看
# lock ⇒ 阻断问题 0 ⇒ 守卫 rc 0）。兜底见 `check_text` 里的"空锁 ⇒ 判据失效"。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入


def _read(path: str) -> str:
    """宽松转发（缺文件 ⇒ 空串，由 `check_text` 的空锁兜底判红；见上方注释）。"""
    return _lib.read_text(path, required=False)


def parse_lock(lock_text: str) -> dict[str, str]:
    """解析 lock ⇒ ``{规范化包名: 版本}``。"""
    out: dict[str, str] = {}
    for raw in lock_text.splitlines():
        m = RE_ENTRY.match(raw.strip())
        if m:
            out[m.group("name").lower().replace("_", "-")] = m.group("ver")
    return out


def _normalize_name(name: str) -> str:
    """包名规范化（与 PEP 503 口径一致：小写 + 下划线转连字符）。"""
    return str(name).lower().replace("_", "-")


def collect_versions(dists) -> tuple[dict[str, str], dict[str, list[str]]]:
    """从 distribution 迭代器收集 ``(primary, all_versions)``（**纯函数** ⇒ 可注入自检）。

    ⚠⚠ **同名多版本必须取"首个"**（实测踩过两次）：本仓 venv 是
    ``include-system-site-packages = true`` ⇒ 同一个包可能**同时**存在于
    **venv**（新版本）与**系统 site-packages**（旧版本）⇒ ``distributions()``
    会把两份都吐出来 ⇒

    * 取**首个**（``sys.path`` 顺序 ⇒ venv 在前）= **运行时真正 import 的那个**
      ⇒ 与 ``importlib.metadata.version()`` / ``pip list`` 同口径；
    * 若后写覆盖（last-wins）⇒ 系统 site-packages 的**旧版本**会盖掉 venv 的
      新版本 ⇒ 明明已按锁同步过却报"不一致"（**假红**）。

    ⇒ 本函数对每个包名只保留**首次出现**的版本，另把其余候选记进
    ``all_versions``（供"影子版本"提示用，不判红）。
    """
    primary: dict[str, str] = {}
    all_versions: dict[str, list[str]] = {}
    for d in dists:
        try:
            name = d.metadata["Name"]
        except Exception:  # noqa: BLE001 - 个别发行物的 METADATA 异常，跳过
            continue
        if not name:
            continue
        key = _normalize_name(name)
        ver = str(d.version)
        bucket = all_versions.setdefault(key, [])
        if ver not in bucket:
            bucket.append(ver)
        primary.setdefault(key, ver)
    return primary, all_versions


def installed_versions(venv_dir: str) -> dict[str, str] | None:
    """**当前解释器**可见的已装包版本 ⇒ ``{规范化包名: 版本}``；取不到 ⇒ ``None``。

    ⚠ 为什么用 ``importlib.metadata`` 而不是扫 ``site-packages/*.dist-info``：
    本仓 venv 是 ``include-system-site-packages = true`` ⇒ ``openpyxl`` /
    ``pyinstaller`` 等装在**系统** site-packages 里 ⇒ 只扫 venv 目录会
    **误报"缺 15 个包"**（实测踩过）⇒ ⇒ 必须用与 ``pip list`` 同口径的读法。

    ⚠ 因此本函数读的是**当前解释器**的环境 ⇒ 守卫**必须用那个 venv 的 python 跑**
    （CI 里已是 ``web/backend/.venv/Scripts/python.exe``）⇒ 归属由
    :func:`interpreter_matches_venv` 单独校验。
    """
    try:
        from importlib.metadata import distributions
    except Exception:  # noqa: BLE001 - 老解释器没有这个模块
        return None
    try:
        primary, _all = collect_versions(distributions())
    except Exception:  # noqa: BLE001
        return None
    return primary or None


def shadow_versions(venv_dir: str) -> dict[str, list[str]]:
    """**影子版本**：同一包名在多个 site-packages 里有**不同**版本 ⇒ ``{包名: [版本…]}``。

    ⚠ 这**不判红**：本仓 venv 优先 ⇒ 运行时用的是"首个"（venv 里的）⇒ 影子版本
    不影响跑批结果；但它说明**系统 site-packages 还留着旧版** ⇒ 值得提示一句
    （避免"pip list 看到两个版本"时困惑）。
    """
    try:
        from importlib.metadata import distributions
    except Exception:  # noqa: BLE001
        return {}
    try:
        _primary, all_versions = collect_versions(distributions())
    except Exception:  # noqa: BLE001
        return {}
    return {k: v for k, v in all_versions.items() if len(v) > 1}


def interpreter_matches_venv(venv_dir: str) -> bool:
    """当前解释器**是不是**那个 venv 的（否则读到的已装版本不是"跑批用的那套"）。"""
    try:
        prefix = os.path.normcase(os.path.abspath(sys.prefix))
    except Exception:  # noqa: BLE001
        return False
    want = os.path.normcase(os.path.abspath(venv_dir))
    return prefix == want or prefix.startswith(want + os.sep)


def check_ci_installs(ci_text: str, bootstrap_text: str = "") -> list[str]:
    """判据①：CI 里装 requirements 的命令必须用 lock + ``--require-hashes``。

    WP-08 起内部脚本下沉：CI 各 job 的内联安装改为调用 `tools/ci_venv_bootstrap.py`
    （一处实现多处复用）。本判据同时审计该脚本的可执行字面量（引号形态，避免被
    docstring 里的反引号说明满足）—— 旧内联形态仍逐块检查，两条路径都不许逃。
    """
    problems: list[str] = []
    blocks = RE_INSTALL_BLOCK.findall(ci_text)
    checked = 0
    for blk in blocks:
        args = RE_REQ_ARG.findall(blk)
        if not args:
            continue
        checked += 1
        bad = [a for a in args if not a.startswith("requirements.lock")]
        if bad:
            problems.append(
                "CI 里有 pip install 装的是 **%s**（未钉哈希）⇒ 应改用 "
                "requirements.lock + --require-hashes" % ("、".join(bad)))
        if "--require-hashes" not in blk:
            problems.append(
                "CI 里有 pip install 装 requirements 但**缺 --require-hashes** ⇒ "
                "锁里的 sha256 不会被校验")
    if "ci_venv_bootstrap.py" in ci_text:
        if not (bootstrap_text or "").strip():
            problems.append(
                "CI 调用 tools/ci_venv_bootstrap.py，但脚本不在场/为空 ⇒ "
                "安装判据失去对象（不得读成通过）")
        else:
            if '"--require-hashes"' not in bootstrap_text:
                problems.append(
                    "tools/ci_venv_bootstrap.py 的 pip install **缺 \"--require-hashes\"** ⇒ "
                    "锁里的 sha256 不会被校验")
            if '"requirements.lock"' not in bootstrap_text:
                problems.append(
                    "tools/ci_venv_bootstrap.py 安装目标不是 \"requirements.lock\" ⇒ "
                    "锁未被使用")
            if ('"--require-hashes"' in bootstrap_text
                    and '"requirements.lock"' in bootstrap_text):
                checked += 1
    if checked == 0:
        problems.append("CI 里一处 pip install 装 requirements 都没找到 ⇒ 判据可能失效")
    return problems


#: SCA 审计命令（§189 · A-12②）：``-m pip_audit -r <目标> …``（同一行内）。
RE_AUDIT_CMD = re.compile(r"pip_audit\b[^\n]*")
RE_AUDIT_TARGET = re.compile(r"-r\s+\"?(?:\$?\{?GITHUB_WORKSPACE\}?/repo/)?(requirements[^\"\s\\]+)")


def check_ci_audit(ci_text: str) -> list[str]:
    """判据③（§189 · A-12②）：**审计对象 == 安装对象**。

    为什么要有这一条（不是给判据加花样，是它此前**从没被任何机器看着**）：
    CI 的自举步按 ``requirements.lock --require-hashes`` 装环境（判据①守的就是它），
    而 SCA 那一步读的却是 ``requirements.txt`` —— 那份文件**只钉直接依赖**，
    传递依赖（virtualenv / filelock / certifi / setuptools…）根本不在审计面里。
    ⇒ 「装进 CI 环境的字节」与「被审过的字节」是两件事，而门禁绿着：
    实测换目标即抓到 **28 条漏洞 / 4 个包**（详见开发日志 §189）。

    判定（纯文本、零网络、秒级）：每一处 ``pip_audit`` 调用都必须
    ① 以 ``requirements.lock`` 为 `-r` 目标；② 带 ``--require-hashes``。
    找不到任何 pip_audit ⇒ **判红**（审计步被删 = 判据消失，不当"没有漏洞"）。
    """
    problems: list[str] = []
    lines = [ln for ln in (ci_text or "").splitlines() if RE_AUDIT_CMD.search(ln)]
    cmds = [ln for ln in lines if "-m pip_audit" in ln or "pip_audit -r" in ln]
    if not cmds:
        problems.append("CI 里一处 pip_audit（SCA 审计）都没找到 ⇒ 审计门禁可能已被删掉"
                        "（**不得**读成「没有漏洞」）")
        return problems
    for ln in cmds:
        tgt = RE_AUDIT_TARGET.search(ln)
        if not tgt:
            problems.append("pip_audit 调用里找不到 `-r <清单>` ⇒ 审计目标不明（判据可能失效）："
                            "%s" % ln.strip()[:120])
            continue
        if not tgt.group(1).startswith("requirements.lock"):
            problems.append(
                "pip_audit 审的是 **%s**，而 CI 装的是 requirements.lock ⇒ "
                "**审计对象 ≠ 安装对象**（传递依赖从未被审）⇒ 应改为 "
                "`-r requirements.lock --require-hashes`" % tgt.group(1))
        if "--require-hashes" not in ln:
            problems.append("pip_audit 未带 --require-hashes ⇒ 锁里的 sha256 不参与审计校验")
    return problems


def check_env_matches_lock(lock: dict[str, str],
                           installed: dict[str, str]) -> list[str]:
    """判据②：venv 已装版本 == lock 的版本（**只报差异**，由调用方决定是红还是 SKIP）。"""
    problems: list[str] = []
    missing: list[str] = []
    diff: list[str] = []
    for name, ver in sorted(lock.items()):
        got = installed.get(name)
        if got is None:
            missing.append("%s(lock=%s)" % (name, ver))
        elif got != ver:
            diff.append("%s(lock=%s,已装=%s)" % (name, ver, got))
    if missing:
        problems.append("venv 缺 %d 个锁里的包：%s"
                        % (len(missing), "、".join(missing[:8])))
    if diff:
        problems.append("venv 与锁的版本**不一致**（%d 个）：%s"
                        % (len(diff), "、".join(diff[:8])))
    return problems


def tag_drift(notes: list[str]) -> list[str]:
    """给「venv 与锁不一致」的观察项打上 `DRIFT_TAG`（**纯函数** ⇒ 可正反双向自检）。

    ⚠ 抽成函数的理由：内联在 `check_text` 里时，「打标」与「是否调用它」两件事
    绑在一起 ⇒ 判别力自检要么绕路造假 venv、要么测不到。抽出来后可断言：
    ① 有输入 ⇒ 每个都带标签且内容不变；② **空输入 ⇒ 必须空输出**（防「标签恒真」，
    即无条件拼接导致注入与不注入都带标签 ⇒ 那条判据永远绿、永远没信息量）。
    """
    return [DRIFT_TAG + n for n in notes]


def check_text(ci_text: str, lock_text: str,
               installed: dict[str, str] | None,
               venv_dir: str, bootstrap_text: str = "") -> tuple[list[str], list[str]]:
    """返回 ``(阻断问题, 环境观察项)``（纯函数 ⇒ 可在内存里注入做判别力自检）。

    ⚠ **两类问题分开**（这是本守卫最关键的设计）：

    * **阻断问题**（⇒ 退出码 1）：**CI 的安装没按锁装** ⇒ 这是**代码/CI 配置**缺陷
      ⇒ 在 CI 上恒成立 ⇒ 必须阻断。
    * **环境观察项**（⇒ 退出码 2 显式 SKIP）：**本机 venv 与锁不一致** ⇒ 这是
      **环境**状态（开发者本机装的是旧版本）⇒ 不是代码缺陷 ⇒ 不得当"通过"，
      也不该挡别人的门禁 ⇒ 显式 SKIP + **如实报出差异与同步命令**。
      （口径同仓内既有约定：退出码 2 = 显式跳过，**绝不**读成 PASS。）
    """
    blocking = check_ci_installs(ci_text, bootstrap_text) + check_ci_audit(ci_text)
    # ⚠ 空锁兜底（§128 轮补的**守卫自身的洞**）：判据①只看 CI 文本、**不看** lock，
    # 而 `_read` 缺文件返回空串 ⇒ `requirements.lock` 不在场时"阻断问题 = 0"⇒
    # 守卫 rc 0 = **假绿**（本轮实测复现）。⇒ 空锁必须是**阻断问题**，不是"没得比"。
    if not lock_text.strip():
        blocking = blocking + [
            "requirements.lock 为空或不存在 ⇒ 判据①②全部失效（不得读成通过）"]
    env_notes: list[str] = []
    if installed is None:
        env_notes.append("venv 不存在（%s）⇒ 环境缺失，跳过判据②" % venv_dir)
    elif not interpreter_matches_venv(venv_dir):
        env_notes.append(
            "当前解释器**不是** %s 的（sys.prefix=%s）⇒ 读到的已装版本不是"
            "「跑批用的那套」⇒ 判据②的读数**无效**；请用 %s 的 python 跑本守卫"
            % (venv_dir, sys.prefix,
               os.path.join(venv_dir, "Scripts", "python.exe")))
    else:
        env_notes.extend(
            tag_drift(check_env_matches_lock(parse_lock(lock_text), installed)))
    return blocking, env_notes


#: 依赖新鲜度**提醒**的阈值（§213；只打印，不参与判定 ⇒ 调它不需要走"五处一致"）
REMINDER_AGE_DAYS = 90

#: 「venv 与锁版本不一致」的**分类标签**（§324）。
#:
#: 为什么需要它：本守卫 rc=2 有**三种完全不同的原因** ——
#: ① venv 不存在（真·环境缺失）② 解释器不符（读到的是另一套包，读数无效）
#: ③ **venv 与锁版本真不一致（真实偏差）**。
#: 三者原先在 `dev.py` 汇总里一律显示「环境缺失/按设计本地跳过」⇒ 看门的人会以为
#: 「本地没环境、CI 会跑」，而 CI 只跑 `--config-only`（判据①③）
#: ⇒ **判据②在两处都不执行**（§324 就是这么被漏掉的）。**跳过≠通过，更≠同一种跳过**。
DRIFT_TAG = "[真实偏差] "


def lock_age_days(root: str, now: float | None = None) -> int | None:
    """`requirements.lock` 上次被提交距今多少天（**离线**可算；取不到 ⇒ None，不猜）。

    口径 = `git log -1 --format=%ct -- requirements.lock` 的提交时间戳。
    注意它量的是「多久没重新解算依赖图」，**不是**「落后 PyPI 多少」——后者本守卫拿不到
    （离线 ⇒ 没有"最新可得版本"这一路真值），所以这条只能当提醒，不能当判据。
    """
    p = subprocess.run(["git", "log", "-1", "--format=%ct", "--", LOCK_REL],
                       cwd=root, capture_output=True)
    s = p.stdout.decode("utf-8", errors="replace").strip()
    if p.returncode != 0 or not s:
        return None
    try:
        ts = int(s.splitlines()[0])
    except ValueError:
        return None
    import time

    ref = time.time() if now is None else now
    return max(0, int((ref - ts) // 86400))


def freshness_note(age: int | None) -> list[str]:
    """把龄期写成**提示行**（永不返回 problems ⇒ 由 selftest 那一格钉住）。"""
    if age is None:
        return ["  [提醒] 依赖新鲜度：**取不到** `requirements.lock` 的提交时间 ⇒ 不判、不猜"
                "（要查就手动跑 `git log -1 --format=%ct -- requirements.lock`）"]
    if age < REMINDER_AGE_DAYS:
        return ["  [提醒] 依赖龄期 %d 天（阈值 %d 天，**只提示不判红**）" % (age, REMINDER_AGE_DAYS)]
    return ["  [提醒] 依赖龄期 %d 天 ≥ %d 天 ⇒ 建议重新解算一次："
            "`py -3 tools/_gen_requirements_lock.py --additive`（增量口径，只动新增项）"
            % (age, REMINDER_AGE_DAYS),
            "         ⚠ 这条**不是判据**：离线拿不到「最新可得版本」，龄期旧 ≠ 落后 ⇒ 永不判红；"
            "已知漏洞那一维在 CI 的 pip-audit（判据③）"]


def main(argv=None) -> int:
    """守卫入口：判定 + 可选的判别力自检。

    退出码：**0** 全绿 / **1** 有阻断问题（CI 配置级）/ **2** 环境级观察项
    （本机 venv 与锁不一致 ⇒ **显式 SKIP**，不当通过、也不当失败）。
    """
    ap = argparse.ArgumentParser(description="依赖钉版守卫（F10）")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--selftest", action="store_true",
                    help="判别力自检（内存注入，不改磁盘）")
    ap.add_argument("--config-only", action="store_true",
                    help="只判 **CI 配置级**（判据①）⇒ 供 CI 使用："
                         "CI 的 venv 是按锁现装的，判据②在 CI 上没有意义"
                         "（真机证据跑在**本机** venv 上）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    print("===== _verify_pinned_deps =====")
    ci_text = _read(os.path.join(root, CI_REL))
    boot_text = _read(os.path.join(root, BOOT_REL))
    lock_text = _read(os.path.join(root, LOCK_REL))
    venv = os.path.join(root, VENV_REL)

    if args.config_only:
        installed = None
    else:
        installed = installed_versions(venv)
    print("  CI：%s" % CI_REL)
    print("  锁：%d 个包" % len(parse_lock(lock_text)))
    n_install = len([b for b in RE_INSTALL_BLOCK.findall(ci_text)
                     if RE_REQ_ARG.findall(b)])
    print("  CI 里装 requirements 的处数：%d（每一处都须 lock + --require-hashes）"
          % n_install)
    if args.config_only:
        print("  模式：**只判 CI 配置级**（判据①③）⇒ 不读本机环境")
    else:
        print("  venv：%s（%s）"
              % (VENV_REL, "不在场 ⇒ 判据②跳过" if installed is None
                 else "%d 个已装包" % len(installed)))

    if args.config_only:
        problems = check_ci_installs(ci_text, boot_text) + check_ci_audit(ci_text)
        env_notes: list[str] = []
    else:
        problems, env_notes = check_text(ci_text, lock_text, installed, venv, boot_text)

    shadow = shadow_versions(venv) if not args.config_only else {}
    if shadow:
        print("  [提示] %d 个包在**多个 site-packages** 里有不同版本（venv 优先，"
              "不影响跑批）：" % len(shadow))
        for name, vers in sorted(shadow.items())[:5]:
            print("    - %s：%s" % (name, "、".join(vers)))
        print("    ⇒ 系统 site-packages 仍留着旧版；不影响判据（运行时用 venv 那份）")

    age = lock_age_days(root)
    for _line in freshness_note(age):
        print(_line)

    if args.selftest:
        ok = True

        def probe_ci_unpinned() -> bool:
            """把安装目标改成未钉版清单（内联块或下沉脚本）⇒ 必须判红。"""
            old_inline = "-r \"$GITHUB_WORKSPACE/repo/requirements.lock\""
            if old_inline in ci_text:
                bad = ci_text.replace(old_inline,
                                      "-r \"$GITHUB_WORKSPACE/repo/requirements-dev.txt\"")
                return bad != ci_text and bool(check_ci_installs(bad, boot_text))
            if '"requirements.lock"' in boot_text:
                bad = boot_text.replace('"requirements.lock"', '"requirements-dev.txt"')
                return bad != boot_text and bool(check_ci_installs(ci_text, bad))
            return False

        def probe_ci_no_hash() -> bool:
            """把哈希校验去掉（内联块或下沉脚本）⇒ 必须判红。"""
            has_inline_install = any(
                RE_REQ_ARG.findall(b) for b in RE_INSTALL_BLOCK.findall(ci_text))
            if has_inline_install:
                bad = ci_text.replace("--require-hashes", "")
                return bad != ci_text and bool(check_ci_installs(bad, boot_text))
            if '"--require-hashes"' in boot_text:
                bad = boot_text.replace('"--require-hashes"', '"--no-hashes"')
                return bad != boot_text and bool(check_ci_installs(ci_text, bad))
            return False

        def _audit_line(text: str) -> str:
            """取 CI 里那行真正的 pip_audit 命令（自检只做**行内**替换，不动别处）。"""
            hits = [ln for ln in text.splitlines() if "-m pip_audit" in ln]
            return hits[0] if hits else ""

        def probe_audit_target_drift() -> bool:
            """把审计目标从 lock 改回 requirements.txt ⇒ 判据③必须判红。

            ⚠ 这一格守的是**本轮刚修掉的那个假阴性**：审计对象一旦退回 txt，
            传递依赖（virtualenv / filelock / certifi / setuptools）就**又没人审了**，
            而 CI 照样绿 ⇒ 没有这一格，"审计对象=安装对象"就只是本轮的一句commit说明。
            """
            ln = _audit_line(ci_text)
            if not ln or "requirements.lock" not in ln:
                return False
            return bool(check_ci_audit(ci_text.replace(ln, ln.replace("requirements.lock",
                                                                      "requirements.txt"))))

        def probe_audit_no_hash() -> bool:
            """审计命令去掉 --require-hashes ⇒ 判据③必须判红。"""
            ln = _audit_line(ci_text)
            if not ln or "--require-hashes" not in ln:
                return False
            return bool(check_ci_audit(ci_text.replace(ln, ln.replace(" --require-hashes", ""))))

        def probe_audit_step_gone() -> bool:
            """整行审计命令被删（= 审计门禁消失）⇒ 判据③必须判红，不得读成"没有漏洞"。"""
            ln = _audit_line(ci_text)
            if not ln:
                return False
            return bool(check_ci_audit(ci_text.replace(ln, ln.replace("pip_audit", "pip_aUdit"))))

        def probe_lock_missing() -> bool:
            """lock 文本置空（模拟文件不在场）⇒ **必须**进阻断问题。

            这条探针守的是本轮补上的"守卫自身的洞"：判据①不看 lock ⇒ 空锁曾静默 rc 0。
            ⚠ 必须走 `check_text`（端到端的那支纯函数），只调 `check_ci_installs`
              的话本探针与洞无关 ⇒ 恒红/恒绿都证明不了任何东西。
            """
            blocking, _notes = check_text(ci_text, "", installed, venv, boot_text)
            return bool(blocking)

        def _base_installed(lock: dict[str, str]) -> dict[str, str]:
            """自检用的"已装版本"基准：优先真实环境；读不到时用**锁自身派生**。

            ⚠ 为什么要兜底：``--config-only`` / 无 venv 的环境里 ``installed`` 为
            ``None`` ⇒ 若直接返回 False，自检就会**静默失效**（探针"没判红"却
            因环境缺失而非判据有效）⇒ 铁律①要求"打坏它必红"必须**真能红**。
            """
            return dict(installed or lock)

        def probe_lock_version() -> bool:
            """锁里的版本被改 ⇒ 判据②必须判红。"""
            lock = parse_lock(lock_text)
            if not lock:
                return False
            first = sorted(lock)[0]
            bad = dict(lock)
            bad[first] = "0.0.0-not-a-real-version"
            return bool(check_env_matches_lock(bad, _base_installed(lock)))

        def probe_installed_version() -> bool:
            """本机已装版本被改 ⇒ 判据②必须判红。"""
            lock = parse_lock(lock_text)
            if not lock:
                return False
            first = sorted(lock)[0]
            bad = _base_installed(lock)
            bad[first] = "0.0.0-not-a-real-version"
            return bool(check_env_matches_lock(lock, bad))

        def probe_shadow_first_wins() -> bool:
            """同名多版本（venv 新 + 系统旧）⇒ 必须取**首个**（venv 优先）。

            ⚠ 这条守护的是**读数口径**：若哪天有人把 collect_versions 改成
            last-wins ⇒ 系统旧版本会盖掉 venv 新版本 ⇒ 明明同步过却报"不一致"
            （假红）。此处用**假的 distribution 序列**驱动真实函数 ⇒ 行为级断言。
            """
            class _FakeDist:
                """最小的 distribution 替身（只需 Name 与 version 两个事实）。"""

                def __init__(self, name: str, ver: str) -> None:
                    self._name = name
                    self._ver = ver

                @property
                def metadata(self):
                    return {"Name": self._name}

                @property
                def version(self) -> str:
                    return self._ver

            fake = [_FakeDist("Demo_Pkg", "2.0.0"), _FakeDist("demo-pkg", "1.0.0")]
            primary, all_v = collect_versions(fake)
            return (primary.get("demo-pkg") == "2.0.0"
                    and all_v.get("demo-pkg") == ["2.0.0", "1.0.0"])

        def probe_reminder_is_not_a_judgment() -> bool:
            """依赖龄期提醒必须**只是提示**：超龄 ⇒ 有文字，但不得进 problems。

            ⚠ 这一格守的是"提醒哪天悄悄变成尺子"：如果哪天有人把超龄写成判红，
            正常的"依赖还没动过"就会被判成缺陷（把正常操作判红 = 判据死亡）。
            判据本身（①②③）的红绿由上面那些探针守着，与这里无关。
            """
            note = freshness_note(REMINDER_AGE_DAYS + 1)
            joined = "\n".join(note)
            return ("建议重新解算" in joined and "不是判据" in joined
                    and not any("龄期" in p for p in problems))

        def probe_drift_is_tagged_end_to_end() -> bool:
            """端到端：venv 与锁**真不一致** ⇒ 观察项必须带标签、且**不得**升格成阻断。

            ⚠ 守的是 §324 实测漏掉的那条：rc=2 的三种原因混成一句「环境缺失」时，
            看门的人会以为「本地没环境、CI 会跑」，而 CI 只跑 `--config-only`
            ⇒ 判据②在两处都不执行。
            """
            if not interpreter_matches_venv(venv):
                # 前提不成立（读到的不是跑批那套包）⇒ **不当通过**；用 venv python 跑即可。
                print("       · 当前解释器不是 venv 的 ⇒ 端到端探针无法执行（请用 %s）"
                      % os.path.join(venv, "Scripts", "python.exe"))
                return False
            _lock = parse_lock(lock_text)
            if not _lock:
                return False
            _bad = dict(_lock)
            _bad[sorted(_bad)[0]] = "0.0.0-not-a-real-version"
            _b, _notes = check_text(ci_text, lock_text, _bad, venv, boot_text)
            return (not _b) and any(n.startswith(DRIFT_TAG) for n in _notes)

        def probe_tag_preserves_text() -> bool:
            """打标只加前缀、**不改内容**（否则差异详情会被吃掉，等于没报）。"""
            src = "venv 与锁的版本**不一致**（7 个）：click(lock=8.5.1,已装=8.5.0)"
            got = tag_drift([src])
            return got == [DRIFT_TAG + src] and got[0].endswith(src)

        def probe_no_tag_on_empty() -> bool:
            """**空输入必须空输出** ⇒ 防「标签恒真」（无条件拼接会让注入/不注入都带标签）。"""
            return tag_drift([]) == []

        probes = [
            ("CI 改成装 requirements-dev.txt（未钉版）", probe_ci_unpinned),
            ("CI 去掉 --require-hashes", probe_ci_no_hash),
            ("lock 里的版本被改", probe_lock_version),
            ("本机已装版本被改", probe_installed_version),
            ("同名多版本取首个（venv 优先）", probe_shadow_first_wins),
            ("依赖龄期提醒只是提示、不进 problems", probe_reminder_is_not_a_judgment),
            ("lock 为空/不在场 ⇒ 判据失效须判红", probe_lock_missing),
            ("审计目标从 lock 漂回 requirements.txt", probe_audit_target_drift),
            ("审计命令去掉 --require-hashes", probe_audit_no_hash),
            ("审计命令整行被删（审计门禁消失）", probe_audit_step_gone),
            ("venv 与锁不一致 ⇒ 观察项带「真实偏差」标签", probe_drift_is_tagged_end_to_end),
            ("打标只加前缀、不改内容", probe_tag_preserves_text),
            ("空输入不打标（防标签恒真）", probe_no_tag_on_empty),
        ]
        for name, fn in probes:
            hit = False
            try:
                hit = bool(fn())
            except Exception as exc:  # noqa: BLE001
                print("  [判别力] %s ⇒ 探针异常 %r" % (name, exc))
            print("  [判别力] %-34s ⇒ %s" % (name, "判红 OK" if hit else "**未判红 BAD**"))
            ok = ok and hit
        if not ok:
            problems.append("判别力自检失败（至少一个探针没判红）")

    if problems:
        print("  [FAIL] 发现 %d 条**阻断**问题：" % len(problems))
        for p in problems:
            print("    - %s" % p)
        return 1
    if env_notes:
        _drift = [p for p in env_notes if p.startswith(DRIFT_TAG)]
        if _drift:
            print("  [SKIP] 环境观察项 %d 条，其中 **%d 条是真实偏差**"
                  "（venv 落后于锁 —— 不是「本地没环境」，CI 侧判据②也不执行）："
                  % (len(env_notes), len(_drift)))
        else:
            print("  [SKIP] 环境观察项 %d 条（**不是**代码缺陷 ⇒ 显式跳过，不当通过）："
                  % len(env_notes))
        for p in env_notes:
            print("    - %s" % p)
        print("  同步办法：py -3 %s -m pip install --require-hashes -r requirements.lock"
              % os.path.join(VENV_REL, "Scripts", "python.exe"))
        print("  ⚠ 本次**未**判红，但「真机证据与门禁跑在两套依赖上」这件事**仍然成立** ⇒")
        print("    ⇒ 环境同步（并全量复验）仍需做 ⇒ 详见开发日志 §93。")
        return 2
    print("  [PASS] CI 的安装与**审计**都钉在锁上（lock + --require-hashes），"
          "且本机 venv 与锁一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
