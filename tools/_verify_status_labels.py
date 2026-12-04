# -*- coding: utf-8 -*-
"""状态枚举与中文标签的**单源一致性守卫**（2026-10-17）。

为什么需要它
------------
「一个状态该叫什么」此前有两份，**并且已经漂移**：

* 后端 ``api/system.py`` 的 ``_DS_STATUS`` / ``_TASK_STATUS``（CSV 导出与图例）；
* 前端 ``lib/format.ts`` 的 ``datasetStatus()`` / ``taskStatus()``（界面 chip）。

漂移实证：``running`` 后端写「执行中」、前端写「生成中」——同一个状态两个中文名，
界面与导出的 CSV 各说各话；前端还有一条 ``warning → 含异常`` 分支，而数据集状态
**永远不会是 warning**（``warning`` 只出现在 store 种子数据的 projects 里）。

而**两侧都没有任何测试盯着**：后端契约对这批文案零断言，前端测试把 lib/format
整体 mock。⇒ 这是典型的双向盲区（与 ``_verify_api_routes.py`` 同族）。

现收敛为两份单源，本守卫做五件事（①②为**双向**对账，③④⑤为**无绕过**检查）：

  ① **枚举一致**：后端两张表的键集合 == 前端两张表的键集合；
  ② **标签逐字一致**：同一个状态码两侧的中文名必须完全相同；
  ③ **chip 齐备**：前端 chip 色表的键集合 == 状态集（漏配颜色界面会露白）；
  ④ **单源在场**：两侧单源都必须解析出**非空**结果（防解析器退化造成静默假绿）；
          ⑤ **无第二张映射表**：交付代码里不得再有「状态码 → 中文名」的映射表
             （单源文件与测试除外）。

             ⚠ 判据 ⑤ 的形态必须**收窄到映射表**，不能做成「文案里出现这些词就判红」——
             首版正是后者，实测 27 条命中里只有 1 条是真缺陷，其余全是说明性文案
             （``"执行失败：%s" % detail`` 日志正文、「本周已交付」KPI 名、
             「缺列的文件会被判为校验未通过」提示语等）。判「文案出现」会把守卫
             变成噪音，噪音守卫的下场是被加豁免进而整体失效。

             真缺陷长这样（首版抓到的）：``ImportData.tsx`` 的状态筛选下拉手写了一份
             ``{ value: 'pending', label: '待校验' }`` —— 那是**第三份真源**，
             后端加状态时它不会跟着变。

  ⑥ **运行态集合双向一致**（2026-10-17 追加）：「进行中」＝``RUNNING_STATUSES``
     在两侧各有一份且逐项一致，并且必须是任务状态集的**子集**——写错字面量会
     得到一个永不命中的死集合（表现是「所有任务都不算运行中」，KPI 恒 0）。
  ⑦ **无手写组合判定**：交付代码里不得再自己拼「运行态」判据
     （Python 的 ``("queued", "running")`` 二元组、TS 的
     ``a === 'running' || a === 'queued'``），应改用两侧单源的
     ``is_running()`` / ``isTaskRunning()``。判据的**状态名集合从后端单源派生**，
     不在本守卫里另写一份（否则守卫自己成了新真源）。

判别力自检（``--selftest``）：在**临时合成工程**上调用真实 ``check()``，
五类注入（后端多一状态 / 前端少一状态 / 标签改一字 / chip 漏一态 /
他处硬编码文案）都必须判红，干净输入必须判绿。
⚠ 刻意**不用**「在内存里比一下两个变量」式探针——那是恒真的假自检。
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
import ast
import os
import re
import shutil
import sys
from pathlib import Path
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BE_SRC = os.path.join("web", "backend", "app", "status_labels.py")
FE_SRC = os.path.join("web", "frontend", "src", "constants", "status.ts")

BE_SCAN_DIR = os.path.join("web", "backend", "app")
FE_SCAN_DIR = os.path.join("web", "frontend", "src")
FE_EXCLUDE_SUFFIX = (".test.ts", ".test.tsx")

# 状态中文名（由后端单源派生出的「不得出现在他处」的字面量清单，运行时计算）
_LABELS_CACHE: dict[str, list[str]] = {}


# 读文本单源（§128 轮 · 台账 N5）：本守卫的 `_read(root, rel)` 与另三个守卫**逐字相同**
# ⇒ 别名转发到 `tools/_lib.read_rel`（口径逐字不变：缺文件返回空串）。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入

_read = _lib.read_rel


def _str_map(node: ast.AST) -> dict[str, str]:
    """取 ast 里的 {str: str} 字面量字典（支持带类型标注的 AnnAssign）。"""
    if isinstance(node, ast.Dict):
        out: dict[str, str] = {}
        for k, v in zip(node.keys, node.values):
            if (isinstance(k, ast.Constant) and isinstance(k.value, str)
                    and isinstance(v, ast.Constant) and isinstance(v.value, str)):
                out[k.value] = v.value
        return out
    return {}


def _backend_maps(root: str) -> tuple[dict[str, str], dict[str, str]]:
    """解析后端单源的两张标签表（用 AST，不导入模块 —— 免依赖 Flask）。"""
    txt = _read(root, BE_SRC)
    ds: dict[str, str] = {}
    ts: dict[str, str] = {}
    if not txt:
        return ds, ts
    try:
        tree = ast.parse(txt)
    except SyntaxError:
        return ds, ts
    want = {"DATASET_STATUS_LABELS": "ds", "TASK_STATUS_LABELS": "ts"}
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign):
            continue
        name = getattr(node.target, "id", None)
        key = want.get(name or "")
        if not key or node.value is None:
            continue
        if key == "ds":
            ds = _str_map(node.value)
        else:
            ts = _str_map(node.value)
    return ds, ts


def _ts_map(txt: str, const_name: str) -> dict[str, str]:
    """从 TS 源码里取 ``const X: Record<..., string> = { a: '甲', ... }``。"""
    m = re.search(re.escape(const_name) + r"[^=]*=\s*\{(.*?)\}", txt, re.S)
    if not m:
        return {}
    return {k: v for k, v in re.findall(r"([A-Za-z_][\w]*)\s*:\s*'([^']*)'", m.group(1))}


def _ts_list(txt: str, const_name: str) -> list[str]:
    m = re.search(re.escape(const_name) + r"\s*=\s*\[([^\]]*)\]", txt)
    if not m:
        return []
    return re.findall(r"'([^']+)'", m.group(1))


def _backend_running(root: str) -> list[str]:
    """取后端 ``RUNNING_STATUSES`` 的字符串元组（AST，不导入模块）。"""
    txt = _read(root, BE_SRC)
    if not txt:
        return []
    try:
        tree = ast.parse(txt)
    except SyntaxError:
        return []
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign):
            continue
        if getattr(node.target, "id", None) != "RUNNING_STATUSES" or node.value is None:
            continue
        if isinstance(node.value, (ast.Tuple, ast.List)):
            return [e.value for e in node.value.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return []


def _frontend_running(root: str) -> list[str]:
    """取前端 ``RUNNING_STATUSES``（`as const` 数组）。"""
    return _ts_list(_read(root, FE_SRC), "RUNNING_STATUSES")


def _logical_lines(path: str):
    """产出 `(起始行号, 逻辑行文本)`：把跨行表达式拼成一行，剔除注释。

    为什么要拼：``task.status !== 'running' && task.status !== 'queued'`` 常被
    格式化工具折成两行，逐行判据会漏掉它（漏检 = 假绿）。
    """
    buf: list[str] = []
    start = 1
    in_block = False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for i, line in enumerate(fh, 1):
            stripped = line.strip()
            if in_block:
                if "*/" in stripped:
                    in_block = False
                continue
            if stripped.startswith("/*") or stripped.startswith("{/*"):
                if "*/" not in stripped:
                    in_block = True
                continue
            code = line.split("//", 1)[0].rstrip()
            if not code.strip():
                continue
            if not buf:
                start = i
            buf.append(code.strip())
            if code.rstrip().endswith((";", "{", "}", "(", ",", "=>")):
                yield start, " ".join(buf)
                buf = []
    if buf:
        yield start, " ".join(buf)


def _running_pairs(root: str, run_set: set[str]) -> list[str]:
    """交付代码里手写的「运行态组合判定」（应改用两侧单源的 is_running / isTaskRunning）。

    只认**形态**，不认「出现状态名」：必须同时满足
      · 两个运行态码都出现在同一条逻辑表达式里；
      · 表达式中含布尔运算（``and``/``or``，或 TS 的 ``&&``/``||``）。
    ``status === 'running'``（单码判定，如时间线的"当前步"）**不在此列**。
    """
    if not run_set:
        return []
    hits: list[str] = []

    # ---- 后端：AST。二元元组/列表 + 布尔表达式 ---------------------------------
    base = os.path.join(root, BE_SCAN_DIR.replace("/", os.sep))
    if os.path.isdir(base):
        for dirpath, _dn, files in os.walk(base):
            for f in files:
                if not f.endswith(".py"):
                    continue
                full = os.path.join(dirpath, f)
                rel = os.path.relpath(full, root).replace("\\", "/")
                if rel == BE_SRC.replace("\\", "/"):
                    continue
                try:
                    with open(full, encoding="utf-8", errors="replace") as fh:
                        tree = ast.parse(fh.read())
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if isinstance(node, (ast.Tuple, ast.List)) and len(node.elts) == 2:
                        vals = [e.value for e in node.elts
                                if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                        if len(vals) == 2 and set(vals) == run_set:
                            hits.append("%s:%d  手写运行态元组 %s"
                                        % (rel, node.lineno, tuple(vals)))
                    if isinstance(node, ast.BoolOp):
                        consts = {n.value for n in ast.walk(node)
                                  if isinstance(n, ast.Constant) and isinstance(n.value, str)}
                        if run_set <= consts:
                            hits.append("%s:%d  手写运行态布尔判定（状态名 %s）"
                                        % (rel, node.lineno, "、".join(sorted(run_set))))

    # ---- 前端：逻辑行 + 形态判据 ----------------------------------------------
    base = os.path.join(root, FE_SCAN_DIR.replace("/", os.sep))
    if os.path.isdir(base):
        for dirpath, _dn, files in os.walk(base):
            for f in files:
                if not (f.endswith(".ts") or f.endswith(".tsx")) or f.endswith(FE_EXCLUDE_SUFFIX):
                    continue
                full = os.path.join(dirpath, f)
                rel = os.path.relpath(full, root).replace("\\", "/")
                if rel == FE_SRC.replace("\\", "/"):
                    continue
                for lineno, code in _logical_lines(full):
                    literals = {m[0] or m[1] for m in re.findall(r"'([A-Za-z_]+)'|\"([A-Za-z_]+)\"", code)}
                    if not run_set <= literals:
                        continue
                    if ("||" in code or "&&" in code) and ("===" in code or "!==" in code):
                        hits.append("%s:%d  手写运行态布尔判定 %s"
                                    % (rel, lineno, code[:70]))
    return hits


def _frontend_maps(root: str) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    """解析前端单源：数据集标签 / 任务标签 / 数据集 chip / 任务 chip。"""
    txt = _read(root, FE_SRC)
    return (_ts_map(txt, "DATASET_STATUS_LABELS"),
            _ts_map(txt, "TASK_STATUS_LABELS"),
            _ts_map(txt, "DATASET_STATUS_CHIP"),
            _ts_map(txt, "TASK_STATUS_CHIP"))


def _second_maps(root: str) -> list[str]:
    """找出交付代码里的**第二张**「状态码 → 中文名」映射表（排除两侧单源与测试）。

    只认**映射表形态**，不认「文案里恰好出现这些词」——后者会命中大量说明性
    文案（日志正文 / KPI 名 / 提示语），噪音守卫的下场是被加豁免直至失效。
    """
    be_ds, be_ts = _backend_maps(root)
    codes = set(be_ds) | set(be_ts)
    labels = set(be_ds.values()) | set(be_ts.values())
    if not codes or not labels:
        return []
    hits: list[str] = []

    # ---- 后端：AST 扫 dict 字面量，键 ⊆ 状态码 且 值 ⊆ 中文名 且 ≥2 项 ------
    base = os.path.join(root, BE_SCAN_DIR.replace("/", os.sep))
    if os.path.isdir(base):
        for dirpath, _dn, files in os.walk(base):
            for f in files:
                if not f.endswith(".py"):
                    continue
                full = os.path.join(dirpath, f)
                rel = os.path.relpath(full, root).replace("\\", "/")
                if rel == BE_SRC.replace("\\", "/"):
                    continue
                try:
                    with open(full, encoding="utf-8", errors="replace") as fh:
                        tree = ast.parse(fh.read())
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Dict) or len(node.keys) < 2:
                        continue
                    m = _str_map(node)
                    if len(m) < 2 or not set(m) <= codes or not set(m.values()) <= labels:
                        continue
                    hits.append("%s:%d  第二张状态映射表 %s" % (rel, node.lineno, m))

    # ---- 前端：{ value: '状态码', label: '中文名' } 或 case '状态码' + label -
    base = os.path.join(root, FE_SCAN_DIR.replace("/", os.sep))
    opt_re = re.compile(r"\{\s*value\s*:\s*'([^']+)'\s*,\s*label\s*:\s*'([^']+)'\s*\}")
    case_re = re.compile(r"case\s*'([^']+)'\s*:\s*return\s*\{\s*label\s*:\s*'([^']+)'")
    if os.path.isdir(base):
        for dirpath, _dn, files in os.walk(base):
            for f in files:
                if not (f.endswith(".ts") or f.endswith(".tsx")):
                    continue
                if f.endswith(FE_EXCLUDE_SUFFIX):
                    continue
                full = os.path.join(dirpath, f)
                rel = os.path.relpath(full, root).replace("\\", "/")
                if rel == FE_SRC.replace("\\", "/"):
                    continue
                in_block = False
                with open(full, encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh, 1):
                        # 注释不是代码：块注释（含**续行**）里举例说明旧写法必须
                        # 放行，否则「在注释里写下错误示范」也会被判红（自指陷阱）。
                        # 块注释跨行，故必须跟踪状态，只判首行的 `/*` 会漏掉续行。
                        stripped = line.strip()
                        if in_block:
                            if "*/" in stripped:
                                in_block = False
                            continue
                        # JSX 里的块注释写作 `{/* ... */}`，故前缀要一并认
                        if stripped.startswith("/*") or stripped.startswith("{/*"):
                            if "*/" not in stripped:
                                in_block = True
                            continue
                        code = line.split("//", 1)[0]
                        if code.strip().startswith("*"):
                            continue
                        for rx in (opt_re, case_re):
                            m = rx.search(code)
                            if m and m.group(1) in codes and m.group(2) in labels:
                                hits.append("%s:%d  第二张状态映射表 %s → %s"
                                            % (rel, i, m.group(1), m.group(2)))
                                break
    return hits


def check(root: str) -> list[str]:
    problems: list[str] = []
    be_ds, be_ts = _backend_maps(root)
    fe_ds, fe_ts, fe_ds_chip, fe_ts_chip = _frontend_maps(root)

    # ④ 单源在场（防解析器退化 → 静默假绿）
    if not be_ds or not be_ts:
        problems.append("后端单源读不到非空标签表（%s）—— 判据已失效" % BE_SRC)
    if not fe_ds or not fe_ts:
        problems.append("前端单源读不到非空标签表（%s）—— 判据已失效" % FE_SRC)
    if any((not be_ds, not be_ts, not fe_ds, not fe_ts)):
        return problems

    for kind, be, fe, chip in (("数据集", be_ds, fe_ds, fe_ds_chip),
                               ("报表任务", be_ts, fe_ts, fe_ts_chip)):
        # ① 枚举双向一致
        miss_fe = sorted(set(be) - set(fe))
        miss_be = sorted(set(fe) - set(be))
        if miss_fe:
            problems.append("%s状态：前端缺 %s（后端有而前端无）" % (kind, "、".join(miss_fe)))
        if miss_be:
            problems.append("%s状态：后端缺 %s（前端有而后端无）" % (kind, "、".join(miss_be)))
        # ② 标签逐字一致
        for k in sorted(set(be) & set(fe)):
            if be[k] != fe[k]:
                problems.append("%s状态「%s」中文名不一致：后端「%s」/ 前端「%s」"
                                % (kind, k, be[k], fe[k]))
        # ③ chip 齐备
        miss_chip = sorted(set(fe) - set(chip))
        if miss_chip:
            problems.append("%s状态：前端 chip 色表缺 %s（漏配颜色界面会露白）"
                            % (kind, "、".join(miss_chip)))

    # ⑤ 无第二张映射表
    for h in _second_maps(root):
        problems.append("第二张状态映射表（应取单源 %s / %s）：%s"
                        % (BE_SRC, FE_SRC, h))

    # ⑥ 运行态集合双向一致，且是任务状态的子集（死值会让 KPI 恒 0）
    be_run = _backend_running(root)
    fe_run = _frontend_running(root)
    if not be_run or not fe_run:
        problems.append("运行态集合读不到（两侧应各有 RUNNING_STATUSES）—— 判据已失效")
    else:
        if sorted(be_run) != sorted(fe_run):
            problems.append("运行态集合不一致：后端 %s / 前端 %s"
                            % (sorted(be_run), sorted(fe_run)))
        dead = sorted(set(be_run) - set(be_ts))
        if dead:
            problems.append("运行态集合含非任务状态 %s —— 永不命中（判据已失效的形态）"
                            % "、".join(dead))

    # ⑦ 无手写组合判定（状态名集合从后端单源派生，守卫不自带真源）
    for h in _running_pairs(root, set(be_run)):
        problems.append("手写运行态判定（应取单源 %s 的 is_running / 前端 isTaskRunning）：%s"
                        % (BE_SRC, h))
    return problems


# --------------------------------------------------------------------------- #
# 判别力自检：在临时合成工程上跑真实 check()
# --------------------------------------------------------------------------- #
_BE_TMPL = '''from __future__ import annotations

DATASET_STATUS_LABELS: dict[str, str] = {
%(ds)s
}

TASK_STATUS_LABELS: dict[str, str] = {
%(ts)s
}

RUNNING_STATUSES: tuple[str, ...] = (%(run)s)
'''

_FE_TMPL = '''export const DATASET_STATUSES = [%(ds_keys)s] as const
export const TASK_STATUSES = [%(ts_keys)s] as const
export const RUNNING_STATUSES = [%(run)s] as const

export const DATASET_STATUS_LABELS: Record<string, string> = {
%(ds)s
}

export const TASK_STATUS_LABELS: Record<string, string> = {
%(ts)s
}

export const DATASET_STATUS_CHIP: Record<string, string> = {
%(ds_chip)s
}

export const TASK_STATUS_CHIP: Record<string, string> = {
%(ts_chip)s
}
'''

_GOOD = {
    "ds": {"pending": "待校验", "validated": "已校验", "failed": "校验未通过"},
    "ts": {"queued": "排队中", "running": "生成中", "succeeded": "已交付",
           "failed": "执行失败", "cancelled": "已停止"},
}
_RUN = ("queued", "running")


def _build_synth(root: str, be_text: str, fe_text: str, extra: dict[str, str] | None = None) -> None:
    (Path(root) / BE_SRC).parent.mkdir(parents=True, exist_ok=True)
    (Path(root) / FE_SRC).parent.mkdir(parents=True, exist_ok=True)
    with (Path(root) / BE_SRC).open("w", encoding="utf-8") as fh:
        fh.write(be_text)
    with (Path(root) / FE_SRC).open("w", encoding="utf-8") as fh:
        fh.write(fe_text)
    for rel, content in (extra or {}).items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-8") as fh:
            fh.write(content)


def _py_mod(ds: dict[str, str], ts: dict[str, str],
            run: tuple[str, ...] = _RUN) -> str:
    def py(m: dict[str, str]) -> str:
        return "\n".join('    "%s": "%s",' % (k, v) for k, v in m.items())
    return _BE_TMPL % {"ds": py(ds), "ts": py(ts),
                       "run": ", ".join('"%s"' % k for k in run)}


def _ts_mod(ds: dict[str, str], ts: dict[str, str],
            ds_chip: dict[str, str] | None = None,
            ts_chip: dict[str, str] | None = None,
            run: tuple[str, ...] = _RUN) -> str:
    def tsl(m: dict[str, str]) -> str:
        return "\n".join("  %s: '%s'," % (k, v) for k, v in m.items())

    def keys(m: dict[str, str]) -> str:
        return ", ".join("'%s'" % k for k in m)
    return _FE_TMPL % {
        "ds": tsl(ds), "ts": tsl(ts),
        "ds_chip": tsl(ds_chip or {k: "chip-x" for k in ds}),
        "ts_chip": tsl(ts_chip or {k: "chip-x" for k in ts}),
        "ds_keys": keys(ds), "ts_keys": keys(ts),
        "run": keys({k: "" for k in run}),
    }


def _good_pair() -> tuple[str, str]:
    return (_py_mod(_GOOD["ds"], _GOOD["ts"]),
            _ts_mod(_GOOD["ds"], _GOOD["ts"]))


def _selftest_cases(root: str) -> list[tuple[str, bool, bool]]:
    """返回 [(用例名, 实际是否判红, 期望是否判红)]。每条都在临时工程上跑真实 check()。

    ⚠ 期望值必须**显式传参**，不能从用例名里推（首版用「名字是否以『判绿』结尾」
    判断，而用例名写作「…→ 判绿（不误报）」，结尾是「（不误报）」⇒ 期望被推成
    判红 ⇒ 自检自己报错。名字是给人看的，不是给程序解析的）。
    """
    out: list[tuple[str, bool, bool]] = []

    def run(name: str, be: str, fe: str, want_red: bool,
            extra: dict[str, str] | None = None) -> None:
        tmp = tempfile.mkdtemp(prefix="status_labels_selftest_")
        try:
            _build_synth(tmp, be, fe, extra)
            red = bool(check(tmp))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        out.append((name, red, want_red))

    g_be, g_fe = _good_pair()

    # 反向一：干净输入必须判绿（否则下面所有判红都可能是恒真）
    run("干净工程", g_be, g_fe, False)

    # ① 后端多一个状态（前端没跟）
    ds_more = dict(_GOOD["ds"]); ds_more["archived"] = "已归档"
    run("后端多一状态", _py_mod(ds_more, _GOOD["ts"]), g_fe, True)

    # ① 前端少一个状态
    ds_less = {k: v for k, v in _GOOD["ds"].items() if k != "failed"}
    run("前端少一状态", g_be, _ts_mod(ds_less, _GOOD["ts"]), True)

    # ② 标签改一字（这正是历史上真实发生过的漂移形态）
    ts_bad = dict(_GOOD["ts"]); ts_bad["running"] = "执行中"
    run("running 文案漂移", _py_mod(_GOOD["ds"], ts_bad), g_fe, True)

    # ③ chip 漏一态
    ts_chip = {k: "chip-x" for k in _GOOD["ts"] if k != "cancelled"}
    run("chip 漏配一态", g_be, _ts_mod(_GOOD["ds"], _GOOD["ts"], ts_chip=ts_chip), True)

    # ⑤ 他处另建映射表（单源被绕过）
    run("后端第二张映射表", g_be, g_fe, True,
        {os.path.join("web", "backend", "app", "api", "x.py"):
            '_S = {"validated": "已校验", "pending": "待校验"}\n'})
    run("前端第二张映射表", g_be, g_fe, True,
        {os.path.join("web", "frontend", "src", "pages", "X.tsx"):
            "const opts = [{ value: 'validated', label: '已校验' }]\n"})

    # 反向二：说明性文案里出现同名词**不得**误报（首版判据正是死在这里）
    run("说明性文案含同名词（不误报）", g_be, g_fe, False,
        {os.path.join("web", "backend", "app", "api", "x.py"):
            'msg = f"执行失败：{d}"   # 日志正文，不是映射表\n'})

    # ⑥ 运行态集合：两侧不一致 / 含死值
    run("运行态集合两侧不一致", _py_mod(_GOOD["ds"], _GOOD["ts"], run=("running",)),
        g_fe, True)
    run("运行态集合含死值（非任务状态）", _py_mod(_GOOD["ds"], _GOOD["ts"],
                                                  run=("queued", "running", "paused")),
        _ts_mod(_GOOD["ds"], _GOOD["ts"], run=("queued", "running", "paused")), True)

    # ⑦ 手写组合判定（应改走单源 is_running / isTaskRunning）
    run("后端他处手写运行态元组", g_be, g_fe, True,
        {os.path.join("web", "backend", "app", "api", "x.py"):
            'def f(s):\n    return s in ("queued", "running")\n'})
    run("前端他处手写运行态布尔", g_be, g_fe, True,
        {os.path.join("web", "frontend", "src", "pages", "X.tsx"):
            "const r = t.status === 'running' || t.status === 'queued'\n"})
    # 反向三：**单码**判定（如时间线的"当前步"）不得误报
    run("单码状态判定（不误报）", g_be, g_fe, False,
        {os.path.join("web", "frontend", "src", "components", "X.tsx"):
            "const cur = t.status === 'running' && i === idx\n"})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="状态标签单源一致性守卫")
    ap.add_argument("--root", default=PROJECT_ROOT)
    ap.add_argument("--selftest", action="store_true", help="判别力自检（临时合成工程，不改磁盘）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    print("===== _verify_status_labels =====")
    be_ds, be_ts = _backend_maps(root)
    fe_ds, fe_ts, _, _ = _frontend_maps(root)
    print("  后端：数据集 %s · 任务 %s" % (sorted(be_ds), sorted(be_ts)))
    print("  前端：数据集 %s · 任务 %s" % (sorted(fe_ds), sorted(fe_ts)))

    problems = check(root)

    if args.selftest:
        cases = _selftest_cases(root)
        if problems:
            problems.append("判别力自检失败：干净输入本应零发现，实得 %d 条" % len(problems))
        bad = 0
        for name, red, want_red in cases:
            if red == want_red:
                bad += 1
            else:
                problems.append("判别力自检失败：用例「%s」期望%s，实际%s（判据失效）"
                                % (name, "判红" if want_red else "判绿",
                                   "判红" if red else "判绿"))
        print("  判别力自检：%d/%d 条符合预期（含 %d 条反向「不得误报」）"
              % (bad, len(cases), sum(1 for _n, _r, w in cases if not w)))

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（前后端状态枚举与中文名一致 · chip 齐备 · 无硬编码）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
