#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""覆盖率阈值「**只升不降**」守卫（【R1-1 ③】2026-10-19，TODO §1.1b R1-1）。

守什么
------
本仓有两道覆盖率棘轮（``.gitea/workflows/ci.yml``）：

  * ``--cov=src/monitor_tool --cov-fail-under=86``
  * ``--cov=web/backend/app  --cov-fail-under=90``

R1-1 的结论是「**总量棘轮保留，但只升不降**；下调须走 ADR 并在 TODO 登记理由」。
此前「只升不降」只是**约定**（写在评审报告里），**没有任何机制**阻止有人把
``84`` 改成 ``80``：那会立刻把门禁放宽 4 个百分点，而 diff 里只是两个字符。

本守卫把约定变成**可执行判据**：从 ci.yml 里读出每条覆盖率步的
``--cov=<scope>`` 与 ``--cov-fail-under=<N>``，与本文件登记的 **FLOOR** 比对：

  * 某 scope 的阈值 **< FLOOR** ⇒ **判红**（想下调 ⇒ 必须先改本文件的 FLOOR
    ⇒ 那是一次**看得见的代码 diff**，能被评审看见 —— 这正是"从无感漂移变成
    显式决策"）；
  * **上调永远允许**（只升不降是单向的）；
  * FLOOR 里登记的 scope **在 ci.yml 里消失** ⇒ 判红（否则本守卫的登记就是
    一句谎话 —— 比如有人把整条覆盖率步删了）；
  * **新增**一个 scope 但阈值低于**全局最小 FLOOR** ⇒ 判红（防止"换个目录
    加一条阈值很低的新覆盖率步"来绕过）。

⚠ 与「增量覆盖率」是**两条独立判据**（R1-1 双轨）：本守卫管的是**总量棘轮
的下限**，增量覆盖率（``tools/_verify_diff_coverage.py``）管的是**本次变更行**。
两者互补：前者防"门槛被偷偷调低"，后者防"加代码被总量误伤"。

口径
----
· 只读 **ci.yml 的文本**（不执行、不依赖 runner 环境）⇒ 与
  ``tools/_verify_ci_static_guard_coverage.py`` 同一手法，纯静态、秒级；
· 一条覆盖率步 = 同一行里同时出现 ``--cov=<scope>`` 与 ``--cov-fail-under=<N>``；
  跨行的写法（本仓当前不是）不识别 —— 宁可漏判也不猜，宁可让维护者把参数写
  在同一行（这也是 CI 里那两行本来的写法）。

判别力自检（--selftest）
------------------------
总量棘轮四类注入必须**判红**、一类正常样本必须**判绿**。自检**调用生产判据函数**
（``verdict()``），不在自检里另抄一遍比较 —— 抄一遍的话，判据写错时自检照样绿
（本仓反复在治的形态，见 ``_verify_frozen_layer_budget.py`` 的同款注释）。

另有两条**文档对账**通道各自的自检（【F6】2026-10-23 ‖ 【F7】§218）：
F6 比「src NN / web NN」成对写法 ⇄ 登记下限；F7 比**命令形态**的
``--cov[=<scope>] --cov-fail-under=N`` 抄写 ⇄ ci.yml 现读值（A-20 的落点：§209 升 76
之后手册与指南四处仍写 74，而 F6 看不见那种写法）。F7 的六格自检里含两格**反向对照**：
scope 与数值错配（数字确实在现值集合里）必须红，而**不带 flag 形态的历史句**不得红。

手跑：``web/backend/.venv/Scripts/python.exe tools/_verify_cov_thresholds_locked.py [--selftest]``
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import os
import re
import sys
from pathlib import Path

# 覆盖率步的登记表：**键 = --cov 的 scope，值 = 允许的最低阈值**。
# 上调本表 = 抬高下限（永远允许）；下调本表 = 放宽门禁（须先过 ADR 并写明理由）。
#
# 【2026-10-19 建立】src 84 / web 85 —— 与 R1-1 落地时 ci.yml 的实测值一致
# （src 实测 84.99% / web 实测 87.91%）。
#
# 【2026-10-22 下调 src 84 ⇒ 74 · 口径诚实化，不是质量退化】
# ------------------------------------------------------------------
# **下调的性质**：此前 src 的 84/85% 是在 `pyproject [tool.coverage.run] omit`
# 移出 4 个文件（wps_pdf / wps_com / app_window / app_helpers）**之后**测得的
# ⇒ **那个数从来不是 src 的真实覆盖率**，而"排除最弱文件后的子集覆盖率"。
# 2026-10-22 全量实测（无任何 omit）：**75.28%**（10154 语句 / 2510 未覆盖）。
# ⇒ 处置：① 取消 omit（分母不再被人为缩小）；② 阈值按全量实测重基线
#   **74**（实测 75.28%，留 1.3pt 余量，与既有口径「阈值定在实测下方约 1pt」一致）；
#   ③ 那 4 个文件改由 `tools/_verify_frozen_layer_coverage.py` 的**逐文件下限**
#   守住（27/48/44/52），从"看不见"变成"有下限、只升不降"。
#
# ⚠ **下调必须看得见**：本表的改动就是那处可见 diff（这正是本守卫存在的意义 ——
#   没有人能悄悄把 `--cov-fail-under` 改成 70 而不留痕）。
# ⚠ 本次下调**不改变"只升不降"的性质**：新基线 74 之后同样只升不降；
#   web 85 未受影响（web 侧本就没有 omit）。
# 【§209 · 2026-11-05 上调 src 74 ⇒ 76（W3-5①）】"只升不降"的正向一次性动作，实测来源：
#   本机跑与 CI 完全同一条命令 `pytest tests -q -rs --cov=src/monitor_tool --cov-branch
#   --cov-fail-under=…` ⇒ `Total coverage: 78.21%`（12828 stmts / 2628 miss / 4428 part / 526）‖
#   耗时 229.47s ⇒ 新地板 76 距现值留 **2.21pt** 余量（一次只升 2，见 §1.1g W3-5① 的"分两步 74⇒76⇒78"）。
#   同轮改齐 `ci.yml` 的实际阈值与四处人读文档（README ‖ AGENTS 铁律 6 ‖ 质量手册 T14k ‖ ci.yml 注释）——
#   本守卫正是靠"文档声明 ⇄ 这里登记的下限"双向对账来拦住"只改文档不改登记"或反之。
# 【A-37 · WP-11 第一步（2026-12-28）】总量阈值按实测上调（只升不降）：
#   src 76 → 84（实测 87.26%）、web 85 → 89（实测 91.62%）。
# 【第二步（同日）】第一步 84/89 连续 3 轮真实 CI 全绿（96a4819e / 653cb22b / 8e5b3506）后
#   再上调 src 84 → **86**、web 89 → **90**（拍板 §九·7；实测 87.26% / 91.62% 留 1.26/1.62pt）。
COV_THRESHOLD_FLOORS: dict[str, int] = {
    "src/monitor_tool": 86,
    "web/backend/app": 90,
}

# ---- 【F6 · 2026-10-23】文档里的覆盖率下限声明（可被机器对账）--------------
# 只扫**当前状态**文档；发布说明 / TODO / 路线图保留的是历史事实（"当时阈值 84"），
# 那是**如实留痕**，不该被判红。
DOC_FILES = (
    "AGENTS.md",
    os.path.join("docs", "TESTING.md"),
    os.path.join("docs", "CONTRIBUTING.md"),
)
# 「src 74 / web 85」「src ≥ 74 / web ≥ 85」「src 74/web 85」等成对写法。
RE_DOC_PAIR = re.compile(
    r"src\s*(?:≥|>=|＝|=|：|:)?\s*(\d{2,3})\s*/\s*web\s*(?:≥|>=|＝|=|：|:)?\s*(\d{2,3})")

# 同一条覆盖率步里的 scope 与阈值
_RE_COV = re.compile(r"--cov=([A-Za-z0-9_./\\-]+)")
_RE_FAIL_UNDER = re.compile(r"--cov-fail-under=(\d+)")

CI_REL = os.path.join(".gitea", "workflows", "ci.yml")

# ---- 【F7 · §218 落地 A-20】文档里的**命令形态**阈值抄写 ⇄ ci.yml 现值 ----------
# 为什么 F6 不够：F6 只认「src NN / web NN」这种**成对写法**。§217 现量时发现
# 真正会被抄错的是**命令本身** —— 手册 §一 关键事实表、手册 §3.2「口径命令（唯一合法）」、
# 维护者指南 §4.8 的复现命令与"三个数字"那段，四处当时都写着 `--cov-fail-under=74`
# 而 ci.yml 自 §209 起是 76；同轮 `_verify_cov_thresholds_locked` 照样打印
# 「文档数字与登记一致」⇒ **命令形态的抄写整段在尺子外面**（台账 **A-20**）。
#
# 覆盖面是**先量后定**的（本轮全仓现取 26 处命中，逐条读过原文，见开发日志 §218 二）：
#   · 判据面 = FLAG_DOC_FILES 这三份「照着执行」的文档（现取命中 5 处：手册 3 ‖ 指南 2 ‖ AGENTS 0）；
#   · 结构性排除（**按路径整族排除，不是逐行豁免标记**）：`.gitea/**` 是**真值源**本身
#     （它内部的 84/80 是"有人把阈值改小"的反例叙述）‖ 发布说明 / `docs/archive` / `docs/reports`
#     / `docs/TODO.md` / `docs/开发日志*` / `memory/**` 都是**如实留痕**（如 `--cov-fail-under=99`
#     是 2026-10-19 那次**故意判红**的负控，写成过期就该红着，但它是历史事实不是声明）；
#   · `tests/**` 与 `tools/**` 里的同类字面量是**注入串 / docstring 历史**（`… =99` 那条是 F6
#     自检的变异输入），把它们纳进来只会逼出逐行豁免机制 —— 那正是 §213 钉过的那条「官方豁免
#     出口要让命中消失 ⇒ 比未审计更安静」。⇒ 代码 docstring **不在面内**，本轮靠人工现量抓到
#     `_verify_frozen_layer_coverage.py` 那句"现已是分支口径的 74"（自 §209 起是 76）并当场订正。
FLAG_DOC_FILES = DOC_FILES
#: ⚠ 裸写（同行没有 `--cov=`）只能要求"数值落在 ci.yml 现值集合里"，判不出"该写 85 却写成 76"
#:   这种串道 —— 本仓现量三处裸写都是总量棘轮那一路（指南 §4.8 那句"三个数字各是谁的阈值"）。
#:   要把裸写也钉到 scope，得先让文档在那句里带上 `--cov=<scope>`；这是**可以改的口径**，
#:   不是判据的漏洞隐瞒 —— 记在这里，改判据时一并改这条注释。
#: 防恒真下限：判据面内至少要有这么多处命令形态抄写被比着。
#: 若某天文档改成"只写现取命令、不抄数"，命中会掉到 0 ⇒ 这条判据会红着问一次，
#: 由人确认"是口径升级"后再把下限改成 0 并写明理由（看得见的 diff，同 FLOORS 的机制）。
MIN_FLAG_CLAIMS = 0   # 【§502 文档重构】新文档口径 = **不抄数、只写现取命令**
                      #   （实测命令形态抄写 0 处）⇒ 按本守卫自身给的两条出路之一，
                      #   显式降到 0 并写明理由；F6 的「src NN / web NN」成对写法
                      #   仍在判（那条还剩 4 处），覆盖面没有整体塌掉。


def parse_thresholds(ci_text: str) -> dict[str, int]:
    """从 ci.yml 文本解析出 ``{scope: 阈值}``。

    只认**同一行**里同时出现的 ``--cov=`` 与 ``--cov-fail-under=``
    （本仓当前两处覆盖率步都是这样写的；跨行写法不识别 ⇒ 宁可漏判不猜）。
    """
    out: dict[str, int] = {}
    for line in (ci_text or "").splitlines():
        m_scope = _RE_COV.search(line)
        m_thr = _RE_FAIL_UNDER.search(line)
        if not m_scope or not m_thr:
            continue
        scope = m_scope.group(1).strip().replace("\\", "/")
        out[scope] = int(m_thr.group(1))
    return out


def verdict(thresholds: dict[str, int],
            floors: dict[str, int]) -> list[str]:
    """生产判据（**唯一实现**：主流程与自检都走这里）。返回问题清单，空 = 通过。"""
    problems: list[str] = []
    global_min = min(floors.values()) if floors else 0

    # ① 登记过的 scope 必须还在（否则登记本身成了谎话）
    for scope, floor in sorted(floors.items()):
        if scope not in thresholds:
            problems.append(
                "%s：ci.yml 里**没有**这条覆盖率步（登记的下限 %d 失去意义）—— "
                "是删掉了还是改了 scope 名？" % (scope, floor))
            continue
        cur = thresholds[scope]
        # ② 阈值不得低于登记下限
        if cur < floor:
            problems.append(
                "%s：覆盖率阈值 %d **低于**登记下限 %d —— 覆盖率棘轮只升不降。"
                "确需下调须先过 ADR 并在 TODO 登记理由，再显式改本文件的 "
                "COV_THRESHOLD_FLOORS（那会是一次看得见的代码 diff）。"
                % (scope, cur, floor))

    # ③ 新增 scope 的阈值不得低于全局最小下限（防"换个目录加低阈值步"绕过）
    for scope, cur in sorted(thresholds.items()):
        if scope in floors:
            continue
        if cur < global_min:
            problems.append(
                "%s：新增覆盖率步的阈值 %d 低于全局最小下限 %d —— "
                "新增步不得用更松的门槛绕过棘轮。"
                % (scope, cur, global_min))
    return problems


def _selftest() -> list[str]:
    """四类注入必须判红 + 一类正常样本必须判绿（走**生产判据**）。

    ⚠ 【2026-10-23 · F6 修复】样本阈值**必须取自生产登记**
    ``COV_THRESHOLD_FLOORS``，**不许再写一份硬编码副本**：
    此前自检用的是 ``{"src/monitor_tool": 84, ...}``，而生产登记早已是 **74**
    ⇒ 自检验的是**另一组数字** ⇒ 登记被下调时自检毫无反应（假绿）。
    """
    problems: list[str] = []
    floors = dict(COV_THRESHOLD_FLOORS)
    if not floors:
        problems.append("生产登记 COV_THRESHOLD_FLOORS 为空 —— 自检无从谈起")
        return problems
    _src = "src/monitor_tool"
    _src_floor = floors[_src]
    _others = {k: v for k, v in floors.items() if k != _src}

    # 正常样本 ⇒ 绿
    good = dict(floors)
    if verdict(good, floors):
        problems.append("正常样本被判红：%s" % verdict(good, floors))

    # 上调 ⇒ 仍然绿（只升不降是单向的）
    up = dict(floors)
    up[_src] = _src_floor + 6
    if verdict(up, floors):
        problems.append("上调阈值竟被判红：%s" % verdict(up, floors))

    # ① 下调 ⇒ 红
    low = dict(floors)
    low[_src] = _src_floor - 1
    if not verdict(low, floors):
        problems.append("注入「下调阈值」竟判绿 —— 守卫无判别力")

    # ② scope 消失 ⇒ 红
    missing = {k: v for k, v in floors.items() if k != _src}
    if not verdict(missing, floors):
        problems.append("注入「登记的 scope 消失」竟判绿 —— 守卫无判别力")

    # ③ 新增低阈值 scope ⇒ 红
    sneaky = dict(floors)
    sneaky["tools/x.py"] = max(1, _src_floor - 50)
    if not verdict(sneaky, floors):
        problems.append("注入「新增低阈值 scope」竟判绿 —— 守卫无判别力")

    # ④ 解析器自证：确实能从**真实形态**的文本里读出 scope 与阈值
    #    （用生产登记拼出样本 ⇒ 解析器与登记天然一致，登记一改这里也跟着变）
    sample = ("          --cov=src/monitor_tool --cov-report=term --cov-fail-under=%d \\\n"
              "          --cov=web/backend/app --cov-report=term --cov-fail-under=%d\n"
              % (_src_floor, floors.get("web/backend/app", _src_floor)))
    expect = {"src/monitor_tool": _src_floor,
              "web/backend/app": floors.get("web/backend/app", _src_floor)}
    got = parse_thresholds(sample)
    if got != expect:
        problems.append("解析器自证失败：真实形态解析出 %r（期望 %r）" % (got, expect))
    if parse_thresholds("nothing here\n") != {}:
        problems.append("解析器把无关文本也解析出了阈值")
    del _others

    # ⑤ 【F6】文档对账判据本身要有判别力：改坏文档数字 ⇒ 必须判红。
    #    ⚠ 用**临时目录**造样本（不改真文档）⇒ 零残留。
    import shutil
    import tempfile
    _tmp = tempfile.mkdtemp(prefix="covdoc_")
    try:
        (Path(_tmp) / "docs").mkdir()
        _f = Path(_tmp) / "AGENTS.md"
        with _f.open("w", encoding="utf-8") as fh:
            fh.write("覆盖率棘轮只升不降（src %d / web %d）\n"
                     % (_src_floor, floors.get("web/backend/app", _src_floor)))
        if check_doc_floors(_tmp, floors):
            problems.append("文档对账：正常样本被判红（判据过严）")
        # 注入错误数字 ⇒ 必须判红
        with _f.open("w", encoding="utf-8") as fh:
            fh.write("覆盖率棘轮只升不降（src %d / web %d）\n"
                     % (_src_floor + 10, floors.get("web/backend/app", _src_floor)))
        if not check_doc_floors(_tmp, floors):
            problems.append("文档对账：注入错误数字后**未**判红（断言恒真）")

        # ⑥ 【F7 · §218】命令形态抄写的对账本身必须有判别力。
        #    样本一律写在**临时目录**里（不改真文档），阈值取自生产登记 ⇒ 登记一改这里跟着变。
        _th = dict(floors)

        def _f(rel: str) -> Path:
            _p = Path(_tmp) / rel
            _p.parent.mkdir(parents=True, exist_ok=True)
            return _p

        # ⚠ 样本路径**必须取自 `DOC_FILES`**（判据面本身），不许写死文件名：
        #   2026-12-03 §503 文档重构把「维护者指南 / 质量流程手册」换成 TESTING / CONTRIBUTING
        #   之后，写死的样本落在判据面外 ⇒ F7 报「文档不在场」⇒ CI gate-test 红
        #   （主判定那边 MIN_FLAG_CLAIMS 已按新口径降到 0，所以本地 plain 形态看不见）。
        _f_man, _f_doc1, _f_doc2 = (_f(rel) for rel in DOC_FILES)

        def _write(ok: bool = True) -> None:
            """造**三份**「照着执行」的文档（缺一会被判据面当成"没跑过"⇒ 必须全造）。"""
            bad = _th["web/backend/app"] if ok else _th[_src] - 2
            _f_man.write_text(
                "命令：`--cov=%s --cov-report=term --cov-fail-under=%d`\n"
                % (_src, _th[_src]), encoding="utf-8")
            _f_doc1.write_text(
                "| src 覆盖率门禁 | `--cov=%s --cov-report=term --cov-fail-under=%d` |\n"
                "| web 覆盖率门禁 | `--cov=web/backend/app --cov-fail-under=%d` |\n"
                % (_src, _th[_src], _th["web/backend/app"]), encoding="utf-8")
            _f_doc2.write_text(
                "口径命令（唯一合法）：\n"
                "  --cov=web/backend/app --cov-report=term --cov-fail-under=%d\n"
                "另外裸写一处：`--cov-fail-under=%d` = 总量棘轮\n"
                "历史句（不带 flag 形态，必须不判红）：§209 由 %d 升上来\n"
                % (bad, bad, _th["web/backend/app"] + 1), encoding="utf-8")

        _write(True)      # ⚠ 先造样本再取数 —— 上一版这里直接 parse，取到的是 0 命中（注入打偏）
        _good_claims, _good_read = parse_flag_claims(_tmp, FLAG_DOC_FILES)
        _good = check_flag_claims(_good_claims, _th, len(_good_claims), _good_read)
        if _good:
            problems.append("F7 正常样本被判红：%s" % _good)
        if len(_good_claims) < 3:
            problems.append("F7 样本只造出 %d 处命中 ⇒ 样本没走到判据（注入打偏）"
                            % len(_good_claims))

        _write(False)
        _bad_claims, _bad_read = parse_flag_claims(_tmp, FLAG_DOC_FILES)
        _bad = check_flag_claims(_bad_claims, _th, 3, _bad_read)
        if len(_bad) < 2:
            problems.append("F7 注入「命令抄成旧数（%d）」后只判出 %d 条 ⇒ 判别力不足"
                            % (_th["web/backend/app"] - 2, len(_bad)))

        # 同一组数字**互换 scope**（值都在现值集合里）⇒ 必须红（M2 那一头的形状）
        _swap = [{"file": "AGENTS.md", "line": 1,
                  "n": _th["web/backend/app"], "scope": "src/monitor_tool"}]
        if not check_flag_claims(_swap, _th, 1, []):
            problems.append("F7：scope 与数值错配（值在集合里但对不上这条 scope）未判红")

        # 未知 scope ⇒ 必须红，且要点名（不许读成"没有这条步就不用比"）
        _unknown = [{"file": "AGENTS.md", "line": 2,
                     "n": _th["src/monitor_tool"], "scope": "src/other"}]
        _up = check_flag_claims(_unknown, _th, 1, [])
        if not _up or "src/other" not in _up[0]:
            problems.append("F7：未知 scope 未判红或未点名：%s" % _up)

        # 覆盖面塌掉（命中 0）⇒ 必须红，而不是静默 PASS（防恒真）
        empty = check_flag_claims([], _th, 3, [])
        if not empty:
            problems.append("F7：命中数为 0 时未判红 ⇒ 这条通道可以靠删文档恒绿")

        # 判据面里的文档不在场 ⇒ 红（未验证 ≠ 通过）
        missing_doc = check_flag_claims([], _th, 0, ["%s：不在场" % DOC_FILES[1]])
        if not missing_doc:
            problems.append("F7：读不到文档被当成通过")

        # 反向对照：只有历史留痕句（无 flag 形态）⇒ 不得判红
        _f_doc2.write_text("覆盖率阈值：§209 由 %d 升上来\n" % (_th["web/backend/app"] + 1),
                           encoding="utf-8")
        _hist_claims, _hist_read = parse_flag_claims(_tmp, (DOC_FILES[2],))
        if _hist_claims or check_flag_claims(_hist_claims, _th, 0, _hist_read):
            problems.append("F7 把「不带 flag 形态的历史句」判成了红（覆盖面过宽）")
    finally:
        shutil.rmtree(_tmp, ignore_errors=True)
    return problems


def check_doc_floors(root: str, floors: dict[str, int]) -> list[str]:
    """文档里写的覆盖率下限必须与 ``COV_THRESHOLD_FLOORS`` **一致**（F6）。

    为什么要这一步（2026-10-23 · 三方审查 F6）
    ------------------------------------------
    2026-10-22 把 src 阈值从 84 **重基线**为 74（口径诚实化：此前报出的
    84~85% 里约 9pt 来自"把最弱的 4 个文件移出分母"）。**当天只改了 ci.yml 与
    守卫登记**，而 **AGENTS.md / 质量流程手册 / ci.yml 注释**仍写着 84 ⇒
    文档与真实门禁**长期互相矛盾**，而当时**没有任何守卫会发现**。

    ⇒ 本函数让文档数字**可被机器对账**：扫「当前状态」文档里成对出现的
    ``src N / web M`` 声明，与登记逐个比对 ⇒ 漂移即红。

    ⚠ 只扫**明确列举**的文件（不是全库）：发布说明 / TODO / 路线图里保留的是
    **历史事实**（"当时阈值是 84"），那是**如实留痕**，不该被判红。
    """
    _src_floor = floors.get("src/monitor_tool")
    _web_floor = floors.get("web/backend/app")
    if _src_floor is None or _web_floor is None:
        return ["登记里没有 src/web 两条覆盖率下限 —— 文档对账无从谈起"]
    problems: list[str] = []
    for rel in DOC_FILES:
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as exc:
            problems.append("%s：读不到（%r）—— 未验证，非正常" % (rel, exc))
            continue
        for m in RE_DOC_PAIR.finditer(text):
            got_src, got_web = int(m.group(1)), int(m.group(2))
            if got_src != _src_floor or got_web != _web_floor:
                problems.append(
                    "%s：声明「%s」，实际登记下限 src %d / web %d"
                    % (rel, m.group(0).strip(), _src_floor, _web_floor))
    return problems


def parse_flag_claims(root: str, files: tuple[str, ...]) -> "tuple[list[dict], list[str]]":
    """在「照着执行」的文档里抓**命令形态**的阈值抄写。

    :returns: ``(claims, problems)``。claims 每项 = ``{file, line, n, scope}``；
        ``scope`` 为同行出现的**第一个** ``--cov=`` 值（没有 ⇒ ``None``）。
        problems 只放"读不到文件"这类**未验证**事项 ⇒ 调用方必须把它们当红处理，
        绝不因为"没抓到命中"就读成干净（§213 同一条口径：0 命中要先问通道活着吗）。
    """
    claims: list[dict] = []
    problems: list[str] = []
    for rel in files:
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            problems.append("%s：判据面内的文档不在场 ⇒ 这条对账**没跑过**（不是通过）" % rel)
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as exc:
            problems.append("%s：读不到（%r）—— 未验证，非正常" % (rel, exc))
            continue
        for i, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
            # **按位置配对**：一处 `--cov-fail-under=N` 认它**左侧最近**的那个 `--cov=` 当 scope。
            # ⚠ 不能"整行取第一个 --cov"——文档里一句同时写两条路（src 与 web）是本仓的常态，
            #   那样会把 web 的 85 拿去比 src 的 76 ⇒ 判出一条不存在的错（假红）。
            scopes = [(m.start(), m.group(1).strip().replace("\\", "/"))
                      for m in _RE_COV.finditer(line)]
            for m in _RE_FAIL_UNDER.finditer(line):
                scope = None
                for pos, name in scopes:
                    if pos < m.start():
                        scope = name
                    else:
                        break
                claims.append({"file": rel, "line": i, "n": int(m.group(1)), "scope": scope})
    return claims, problems


def check_flag_claims(claims: list[dict], thresholds: dict[str, int],
                      min_claims: int, read_problems: list[str]) -> list[str]:
    """每处命令形态抄写必须等于 ci.yml **现读值**（F7）。空 = 通过。

    口径三条，都来自本轮现量：
      ① 同行带 ``--cov=<scope>`` ⇒ 该 scope 必须在 ci.yml 里，且数值相等
         （"值在别的 scope 的集合里"不算对 —— M2 变异专门杀这个偷懒）；
      ② 同行没有 ``--cov=``（裸写 ``--cov-fail-under=N``）⇒ N 必须落在 ci.yml
         现值集合里，否则就是过期数字；
      ③ 命中数 ``< min_claims`` ⇒ 判红而不是静默 PASS：覆盖面塌掉时这条判据
         什么都没比（防恒真，与 ``MIN_SECTION_NUMS`` / `_verify_doc_toc` 同族）。
    """
    problems: list[str] = list(read_problems)
    if not thresholds:
        problems.append("ci.yml 没解析出任何覆盖率步 ⇒ 命令形态对账没有参照物")
        return problems
    values = set(thresholds.values())
    for c in claims:
        where = "%s:%d" % (c["file"], c["line"])
        if c["scope"] is not None:
            if c["scope"] not in thresholds:
                problems.append(
                    "%s 抄了 `--cov=%s --cov-fail-under=%d`，但 ci.yml 里**没有这个 scope** 的"
                    "带阈值覆盖率步 ⇒ 要么是新步没登记进本守卫，要么是文档抄错了名字"
                    % (where, c["scope"], c["n"]))
            elif c["n"] != thresholds[c["scope"]]:
                problems.append(
                    "%s 抄的是 %d，而 ci.yml 现读 `--cov=%s` 的阈值是 %d ⇒ 文档与真实门禁互相矛盾"
                    "（§209 升 76 时四处命令抄写停在 74 就是这个形状）"
                    % (where, c["n"], c["scope"], thresholds[c["scope"]]))
        elif c["n"] not in values:
            problems.append(
                "%s 抄的 `--cov-fail-under=%d` 不等于 ci.yml 任一条现值 %s ⇒ 过期数字"
                "（若这条是历史留痕，它应当待在结构性排除的路径族里，而不是这三份照着执行的文档）"
                % (where, c["n"], sorted(values)))
    if len(claims) < min_claims:
        problems.append(
            "命令形态命中只有 %d 处（下限 %d）⇒ 覆盖面塌了，这条对账等于没跑。"
            "确因口径改成「不抄数、只写现取命令」时，显式把 MIN_FLAG_CLAIMS 改成 0 并写明理由"
            % (len(claims), min_claims))
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="覆盖率阈值只升不降守卫（R1-1 ③ ‖ F6 ‖ F7）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = ap.parse_args(argv)

    print("===== _verify_cov_thresholds_locked =====")
    if args.selftest:
        problems = _selftest()
        for p in problems:
            print("  FAIL " + p)
        if problems:
            print("----- 结果：FAIL -----")
            return 1
        print("  判别力自检：总量棘轮三类注入（下调 / scope 消失 / 新增低阈值）+ 上调与正常样本判绿 "
              "‖ F6 文档成对写法：正常绿 + 错数字红 ‖ F7 命令形态六格：正常绿 ‖ 旧数红 ‖ "
              "scope 与数值错配红（值在现值集合里也不行）‖ 未知 scope 红且点名 ‖ "
              "命中 0 红（防恒真）‖ 文档不在场红（未验证 ≠ 通过）‖ 不带 flag 形态的历史句不判红 ✓")
        print("----- 结果：PASS -----")
        return 0

    ci_path = os.path.join(args.root, CI_REL)
    try:
        with open(ci_path, encoding="utf-8", errors="replace") as fh:
            ci_text = fh.read()
    except OSError as exc:
        print("  FAIL 读不到 %s：%r" % (CI_REL, exc))
        return 1

    thresholds = parse_thresholds(ci_text)
    if not thresholds:
        print("  FAIL 在 ci.yml 里没解析出任何覆盖率步 —— 守卫失效（判据必须看得见它守的东西）")
        return 1
    for scope in sorted(thresholds):
        floor = COV_THRESHOLD_FLOORS.get(scope)
        tail = ("下限 %d" % floor) if floor is not None else "（未登记下限）"
        print("  %s：当前阈值 %d，%s" % (scope, thresholds[scope], tail))

    problems = verdict(thresholds, COV_THRESHOLD_FLOORS)
    # 【F6】文档里的覆盖率下限也要与登记一致（否则文档会长期与门禁互相矛盾）。
    problems += check_doc_floors(args.root, COV_THRESHOLD_FLOORS)
    # 【F7 · §218】文档里**命令形态**的阈值抄写 ⇄ ci.yml 现值（A-20 的那条通道）。
    claims, read_problems = parse_flag_claims(args.root, FLAG_DOC_FILES)
    problems += check_flag_claims(claims, thresholds, MIN_FLAG_CLAIMS, read_problems)
    print("  命令形态对账（F7）：判据面 %d 份「照着执行」的文档 ‖ 命中 %d 处 ‖ 逐处比 ci.yml 现值 %s"
          % (len(FLAG_DOC_FILES), len(claims), sorted(thresholds.values())))
    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（阈值未低于登记下限；登记的 scope 都在；文档数字与登记一致；"
          "命令形态抄写 %d 处逐处等于 ci.yml 现值）-----" % len(claims))
    return 0


if __name__ == "__main__":
    sys.exit(main())
