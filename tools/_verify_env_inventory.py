# -*- coding: utf-8 -*-
"""环境变量 ⇄ 文档权威清单 双向对账守卫（§199 轮立；起因是首页的一句指路）。

为什么需要它
------------
§198 把仓库首页 `README.md` 加厚时，在「配置、数据落点与环境变量」一节写了
「**完整清单以 `docs/OPERATIONS.md` §5 为权威**」，而那张自称「本表是权威清单」的表
当时只有 **15** 个变量。本轮现量：交付件（`src/**` + `web/backend/app/**` +
`web/backend/run.py` + `web/desktop_shell.py`）里**有真实读取点**的 `MONITOR_` 变量共 **26** 个
⇒ 指路的那一句比被指的表能兑现的范围大 11 个变量（自动更新 5 个、任务超时上下限 2 个、
`MONITOR_TRUSTED_HOSTS` / `MONITOR_WEB_PATH_ROOTS` 这类安全面各 1 个、`MONITOR_WEB_SERVER` /
`MONITOR_SIGN_CHECK_PATH` 各 1 个）。

这与 §191 的 dry-run、§193 的 §4.8、§198 的「§十一 只有三行」是同一族缺陷的**第四次**现身：
**声明的覆盖面比实际覆盖面大**。前几次都是人眼抓的 ⇒ 本轮把它钉成判据：

判定（双向，任何一边漂移都判红）
--------------------------------
1. **代码有、表里没有** ⇒ 🔴「权威清单漏项」（新变量落地当天文档没跟上，正是这类）。
2. **表里有、代码里没有读取点** ⇒ 🔴「清单里有条目已无读取点」（变量被改名/删掉而文档还写着，
   读者照做就无效）。
3. 读点识别用**代码事实**而不是文档文案：引号里的变量名出现在**非注释代码行**，且该行是环境读取
   语句 —— `os.environ` / `environ.` / `getenv` / `_env_xxx(` 四种标记之一（后者覆盖本仓三种实际
   形态：`os.environ.get("MONITOR_X")`、`_env_float("MONITOR_X", 1.0)`、
   `_env_timeout(_ENV_OP, DEFAULT)` 的「helper + 模块常量两跳」）。**只在注释或 docstring 里提一句
   不算读点**（防把历史说明读成现状）。
   ⚠ 这条规则是**被四条假红教出来的**：第一版只按 `environ` / `getenv` / `_env_float` / `_env_int` /
   `_env_str` / `_env_bool` 六个字符串标记匹配，于是 COM 超时族那种「helper + 常量」两跳写法被判成
   「清单里已无读点」⇒ 读数里的 4 条红是**判据窄了**而不是文档错（改成正则后两侧一致，且为这一形态
   单独加了一格自检）。
4. **fail-closed**：代码集为空、或找不到 §11.1 那张表、或表零数据行 ⇒ 一律判红而不是静默 PASS
   （表头改字 = 扫描面蒸发，那正是要报警的形态）。
5. **扫描面与排除面一起打印**：`tools/` `tests/` `web/backend/tests/` `packaging/` 里也有一批
   `MONITOR_` 名字（开发机 / 测试专用旋钮，含注释与 docstring 里的提及），**不在**本守卫的对账范围
   （§11.1 声称的是**交付件**全集），数量以运行时打印为准 —— 报出来是免得"没报"被读成"没有"。

退出码：`0` 一致 ‖ `1` 有漂移或判据失效 ‖ `2` 输入缺失（读不到代码树或手册，**不等于通过**）。

用法
----
::

    py -3 tools/_verify_env_inventory.py            # 现取
    py -3 tools/_verify_env_inventory.py --selftest # 判别力自检（合成树，13 格双向）
"""
from __future__ import annotations

import argparse
import io
import os
import re

# 控制台编码兜底：中文 Windows 控制台默认 cp936，打印 ⇒/🔴 会 UnicodeEncodeError
# ⇒ 「脚本崩」与「判红」不可分。只把「无法编码」降级为替换符。
try:
    import sys as _sys_c

    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

VAR_RE = re.compile(r"""["'](MONITOR_[A-Z0-9_]{3,})["']""")
NAME_RE = re.compile(r"\b(MONITOR_[A-Z0-9_]{3,})\b")
# 环境读取语句的三种实际形态（缺一就会把正常写法读成「已无读点」——本轮实测踩过）：
#   `os.environ.get("MONITOR_X")` / `os.environ[...]` ‖ `_env_float("MONITOR_X", 1)` 这类
#   封装 helper ‖ `_env_timeout(_ENV_OP, DEFAULT)`（COM 超时族：helper + 模块常量两跳）
ENV_READ_RE = re.compile(r"os\.environ|environ\.|getenv|_env_\w*\(")
# 交付件范围：目录（递归）与单文件分列，判据与文档口径必须一致
SHIP_DIRS = (("src",), ("web", "backend", "app"))
SHIP_FILES = (("web", "backend", "run.py"), ("web", "desktop_shell.py"))
NON_SHIP_DIRS = (("tools",), ("tests",), ("web", "backend", "tests"), ("packaging",))
# §502 文档重构：环境变量全集随用户手册拆分迁入 docs/OPERATIONS.md §5
MANUAL_REL = os.path.join("docs", "OPERATIONS.md")
#: 自检夹具按**同一路径**造合成手册（否则夹具写在用户手册上、守卫去读 OPERATIONS ⇒ 20+ 格假红）
_MANUAL_PARTS = tuple(MANUAL_REL.split(os.sep))
SECTION_KEY = ("环境变量全集",)
#: §11.1 表里「读取处」那一列的表头关键词（缺这一列 ⇒ 第④判据不判，只报「本表没有可核对的指认列」）
POINTER_HEAD = "读取处"
#: 「读取处」格里可核对的形态 = 反引号包住、以 `.py` 结尾的仓内相对路径。
#: ⚠ 刻意要求成对反引号且**整段就是路径**：`` `run.py --wps` `` 这种"带参数的说明"不当路径解析
#:   （否则会把命令行示例读成文件指认 ⇒ 假红一族）。
POINTER_CELL_RE = re.compile(r"`([A-Za-z0-9_./-]+\.py)`")
#: 「取值 / 默认」格里**只判带（默认）标记的那一个字面量** —— 一格常写成
#: `` `auto`（默认）/ `com` / `simulated` ``，把三个枚举值都拿去代码里找必然假红
#: （`com` 是合法取值但代码里不出现；本轮实测 26 行里有 3 行是这类不可比字面量）。
DEFAULT_MARK_RE = re.compile(r"`([^`\|]+)`（默认")
NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def _py_files(root: str, rel: tuple[str, ...], single: bool = False) -> list[str]:
    """展开一个范围（目录递归 / 单文件）成 .py 绝对路径列表；不存在的范围直接跳过。"""
    base = os.path.join(root, *rel)
    if single:
        return [base] if os.path.isfile(base) else []
    if not os.path.isdir(base):
        return []
    out: list[str] = []
    for dp, dn, fn in os.walk(base):
        dn[:] = [d for d in dn if d not in ("__pycache__", ".venv", "node_modules", "static")]
        out += [os.path.join(dp, f) for f in fn if f.endswith(".py")]
    return sorted(out)


def _read_lines(path: str) -> list[str]:
    """按行读一个源文件（统一成 LF；读不了就抛，由调用方 fail-closed 处理）。"""
    return io.open(path, "rb").read().decode("utf-8", errors="replace").replace("\r\n", "\n").split("\n")


def code_env_vars(root: str) -> tuple[dict, dict, int]:
    """交付件里有真实读取点的变量 ⇒ `(变量名 -> 首个读点 file:line 说明, 变量名 -> 全部读点文件, 扫描文件数)`。

    第二份是 W3-3②（OPT-6）要的：**文档「读取处」那一格必须与代码实际读点文件对得上**，
    而"首个读点"不够用（一个变量常在多处读，文档可以只写主入口）。
    """
    files: list[str] = []
    for rel in SHIP_DIRS:
        files += _py_files(root, rel)
    for rel in SHIP_FILES:
        files += _py_files(root, rel, single=True)
    hits: dict[str, str] = {}
    every: dict[str, set[str]] = {}
    const_map: dict[str, str] = {}
    for p in files:
        lines = _read_lines(p)
        rel_p = os.path.relpath(p, root).replace(os.sep, "/")
        for i, ln in enumerate(lines, 1):
            s = ln.strip()
            if s.startswith("#"):
                continue
            # ① 变量名被赋给模块常量（`_ENV_OP = "MONITOR_COM_OP_TIMEOUT"`）
            m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*[\"'](MONITOR_[A-Z0-9_]{3,})[\"']", s)
            if m:
                const_map.setdefault(m.group(1), m.group(2))
            # ② 同行既是引号里的变量名、又落在环境读取语句上
            if ENV_READ_RE.search(ln):
                for v in VAR_RE.findall(ln):
                    hits.setdefault(v, "%s:%d" % (rel_p, i))
                    every.setdefault(v, set()).add(rel_p)
                for cname, v in const_map.items():
                    if re.search(r"\b%s\b" % re.escape(cname), ln):
                        hits.setdefault(v, "%s:%d（经常量 %s 间接读取）" % (rel_p, i, cname))
                        every.setdefault(v, set()).add(rel_p)
    # 读点判定的两支都在 ②：变量名直接出现在环境读取行（②a），或该行引用了 ① 登记的模块常量
    # （②b —— `_ENV_OP = "MONITOR_COM_OP_TIMEOUT"` 这种两跳写法是本仓 COM 超时族与更新件的实际形态）。
    return hits, every, len(files)


def non_ship_env_count(root: str) -> tuple[int, int]:
    """排除面读数：非交付件目录里出现的 `MONITOR_` 变量数与文件数（只报数，不判红）。"""
    files: list[str] = []
    for rel in NON_SHIP_DIRS:
        files += _py_files(root, rel)
    names: set[str] = set()
    for p in files:
        names |= set(NAME_RE.findall("\n".join(_read_lines(p))))
    return len(names), len(files)


def doc_env_vars(manual_path: str) -> tuple[dict, dict, dict, int, list[str]]:
    """手册 §11.1 ⇒ `(变量 -> 行号, 变量 -> 「读取处」格, 变量 -> 「取值/默认」格, 数据行数, 诊断信息)`。

    诊断信息非空 = 定位失败（标题找不到 / 表零行），调用方据此 fail-closed 判红。
    「读取处」列缺席时 pointers 只放一个哨兵键（让调用方能区分"表没这一列"与"每格都空"）。
    """
    if not os.path.isfile(manual_path):
        return {}, {}, {}, 0, ["手册文件不存在：%s" % manual_path]
    lines = _read_lines(manual_path)
    head = None
    for i, ln in enumerate(lines):
        if ln.startswith("#") and all(k in ln for k in SECTION_KEY):
            head = i
            break
    if head is None:
        return {}, {}, {}, 0, ["没定位到「环境变量全集」标题（关键词 %s）⇒ 无法对账" % ("/".join(SECTION_KEY),)]
    out: dict[str, str] = {}
    pointers: dict[str, str] = {}
    values: dict[str, str] = {}
    rows = 0
    in_table = False
    ptr_col = None
    for i in range(head + 1, len(lines)):
        ln = lines[i].strip()
        if ln.startswith("|"):
            if re.match(r"^\|[\s:|-]+\|$", ln):
                in_table = True
                continue
            if not in_table:  # 表头行：先定位「读取处」在第几列（列序被人调过也不会错位）
                cols = [c.strip() for c in ln.split("|")[1:-1]]
                ptr_col = next((k for k, c in enumerate(cols) if POINTER_HEAD in c), None)
                continue
            cells = [c.strip() for c in ln.split("|")[1:-1]]
            if not cells:
                continue
            rows += 1
            for v in NAME_RE.findall(cells[0]):
                out.setdefault(v, "行%d" % (i + 1))
                values.setdefault(v, cells[1] if len(cells) > 1 else "")
                if ptr_col is not None and ptr_col < len(cells):
                    pointers.setdefault(v, cells[ptr_col])
        elif in_table:
            break
    if rows == 0:
        return {}, {}, {}, 0, ["§11.1 标题在位但其后没有数据行 ⇒ 扫描面为空，不静默放行"]
    if ptr_col is None:
        pointers["_MISSING_COL_"] = ""     # 让调用方能区分"表没这一列"与"每格都空"
    return out, pointers, values, rows, []


def check_pointers(root: str, pointers: dict, values: dict, every: dict) -> tuple[list[str], list[str], int, int, str]:
    """§11.1 的「读取处」与「取值 / 默认」两列 ⇄ 代码事实 的逐行对账（W3-3 第②半 = 原 OPT-6）。

    起因（§199 人工订正过两处）：`MONITOR_WPS_MODE` 与 `MONITOR_MAX_UPLOAD_MB` 那两格写着
    `src/monitor_tool/utils/config.py`，实际读点在 `web/backend/app/config.py` ⇒ 有人照着表去改代码
    会改不到地方。前四条判据只钉**成员集合**（变量名 ⇄ 表内行），三列文字不在面内 ⇒ 这一条把
    "指认"这一维变成机器判。

    「默认值」只判**带（默认）标记的那一个字面量**，且允许代码侧写成算式（`4 * 3600.0` ⇄ 文档 `14400.0`）
    —— 本轮实测：把整格里的字面量都拿去比，26 行里 10 行根本没有可比字面量（写的是散文，如
    「由桌面外壳生成并注入」）、3 行的枚举值（`com` / `simulated`）是合法取值但代码里不出现
    ⇒ 那种写法必然假红。判窄了比不判更糟（会把人逼去改措辞而不是改事实）。

    返回 `(判红项, 只列出不判红项, 指认核对条数, 默认值核对条数, 无这一列时的说明)`。
    """
    if "_MISSING_COL_" in pointers:
        return [], [], 0, 0, "§11.1 表里没有「读取处」这一列 ⇒ 第④⑤判据无扫描面（只报数，不当「已核对」）"
    problems: list[str] = []
    unlisted: list[str] = []
    n_ptr = n_def = 0
    for var, cell in sorted(pointers.items()):
        if var == "_MISSING_COL_":
            continue
        n_ptr += 1
        named = POINTER_CELL_RE.findall(cell)
        real = every.get(var, set())
        if not named:
            problems.append("`%s` 的「读取处」没有可核对的文件路径（整格：%r）⇒ 指认必须是反引号包住的仓内路径"
                            % (var, cell))
            continue
        ghost = [p for p in named if not os.path.isfile(os.path.join(root, *p.split("/")))]
        if ghost:
            problems.append("`%s` 的「读取处」指向不存在的文件：%s ⇒ 代码改过路径而文档没跟着改"
                            % (var, " ‖ ".join(ghost)))
            continue
        if real and not (set(named) & real):
            problems.append("`%s` 的「读取处」写着 %s，但代码里这个变量的读点在 %s ⇒ 照着表改会改不到地方"
                            % (var, " ‖ ".join(sorted(set(named))), " ‖ ".join(sorted(real))))
            continue
        extra = sorted(real - set(named))
        if extra:
            # 只列出，不判红：一个变量常在多处读，文档写主入口是**正常写法**；把"少写一个副读点"判红
            # 会逼人把表写成清单，反而读不动（判据不许把正常操作判红）。
            unlisted.append("`%s` 另有读点 %s（表里只写了 %s）"
                            % (var, " ‖ ".join(extra), " ‖ ".join(sorted(set(named)))))
        blob = ""
        for p in named:
            blob += "\n".join(_read_lines(os.path.join(root, *p.split("/"))))
        for lit in DEFAULT_MARK_RE.findall(values.get(var, "")):
            n_def += 1
            if lit in blob:
                continue
            try:                       # 文档写 `14400.0`、代码写 `4 * 3600.0` ⇒ 按数值比，不比字面
                want = float(lit)
            except ValueError:
                problems.append("`%s` 的默认值 %r 在指认的文件里找不到（字面与数值两种写法都比过）" % (var, lit))
                continue
            if not any(abs(float(t) - want) < 1e-6 for t in NUM_RE.findall(blob)):
                problems.append("`%s` 的默认值写着 %r，但指认的文件 %s 里没有这个数（字面与数值都比过）"
                                % (var, lit, " ‖ ".join(sorted(set(named)))))
    return problems, unlisted, n_ptr, n_def, ""


def evaluate(root: str) -> tuple[int, dict]:
    """核心判定 ⇒ `(退出码, 读数)`。"""
    code, every, n_files = code_env_vars(root)
    doc, pointers, values, n_rows, diag = doc_env_vars(os.path.join(root, MANUAL_REL))
    missing_in_doc = sorted(set(code) - set(doc))
    extra_in_doc = sorted(set(doc) - set(code))
    ptr_problems, ptr_unlisted, ptr_checked, def_checked, ptr_note = check_pointers(root, pointers, values, every)
    ns_vars, ns_files = non_ship_env_count(root)
    cov = {
        "files": n_files,
        "code_vars": len(code),
        "doc_rows": n_rows,
        "doc_vars": len(doc),
        "doc": doc,
        "missing_in_doc": missing_in_doc,
        "extra_in_doc": extra_in_doc,
        "first_read": code,
        "diag": diag,
        "non_ship_vars": ns_vars,
        "non_ship_files": ns_files,
        "ptr_problems": ptr_problems,
        "ptr_unlisted": ptr_unlisted,
        "ptr_checked": ptr_checked,
        "def_checked": def_checked,
        "ptr_note": ptr_note,
    }
    fail_closed = (not code) or bool(diag)
    rc = 1 if (fail_closed or missing_in_doc or extra_in_doc or ptr_problems) else 0
    return rc, cov


def render(cov: dict) -> list[str]:
    """把读数排成可核对的一屏（分子分母与两面差集都打印）。

    ⚠ 顺序即优先级：**判据看不见扫描面**（标题找不到 / 表零行 / 代码集为空）时只报根因，
    不再逐条列 26 个"漏项" —— 那是根因的后果，把它们一起打出来会把真正要修的那一行埋掉
    （§199 变异实证里第一次就是这么发现的：红是对的，但读屏的人看不出红从哪来）。
    """
    out = [
        "  扫描面：交付件 %d 个 .py 文件（`src/**` ‖ `web/backend/app/**` ‖ `web/backend/run.py` ‖ "
        "`web/desktop_shell.py`）⇒ 有真实读取点的变量 **%d** 个" % (cov["files"], cov["code_vars"]),
        "  文档面：`docs/OPERATIONS.md` §5 数据行 %d 行 ⇒ 表内变量 **%d** 个" % (cov["doc_rows"], cov["doc_vars"]),
        "  排除面（只报数，不在对账范围）：`tools/` `tests/` `web/backend/tests/` `packaging/` "
        "共 %d 个 .py 文件、%d 个 `MONITOR_` 变量（开发机 / 测试专用旋钮）"
        % (cov["non_ship_files"], cov["non_ship_vars"]),
    ]
    root_cause = list(cov["diag"])
    if not cov["code_vars"]:
        root_cause.append("交付件里一个读取点都没扫到（%d 个文件）⇒ 扫描面蒸发，不静默放行" % cov["files"])
    if root_cause:
        for d in root_cause:
            out.append("  🔴 判据失效：%s" % d)
        out.append("----- 结果：FAIL（fail-closed：判据看不见扫描面 ⇒ 差集不逐条打印，先修根因）-----")
        return out
    for v in cov["missing_in_doc"]:
        out.append("  🔴 权威清单漏项：`%s` 代码读点 %s ⇒ 手册 §11.1 没有这一行" % (v, cov["first_read"].get(v, "?")))
    for v in cov["extra_in_doc"]:
        out.append("  🔴 清单已无读点：`%s` 在手册 §11.1 里，但交付件里找不到环境读取语句" % v)
    # —— 第④判据（W3-3②）：「读取处」那一格 ⇄ 代码实际读点文件 ——
    if cov["ptr_note"]:
        out.append("  ⚠ %s" % cov["ptr_note"])
    for p in cov["ptr_problems"]:
        out.append("  🔴 指认不符：%s" % p)
    if cov["ptr_checked"]:
        out.append("  指认面：§11.1「读取处」逐行核对 %d 格 ‖「默认值」带标记可比 %d 个 ⇒ 判红 %d 条 ‖ 只列出 %d 条"
                   % (cov["ptr_checked"], cov.get("def_checked", 0),
                      len(cov["ptr_problems"]), len(cov["ptr_unlisted"])))
    for u in cov["ptr_unlisted"]:
        out.append("     （只列出，不判红）%s" % u)
    if cov["missing_in_doc"] or cov["extra_in_doc"] or cov["ptr_problems"]:
        out.append("----- 结果：FAIL（代码 %d ⇄ 文档 %d，差集 %d + %d ‖ 指认红 %d）-----"
                   % (cov["code_vars"], cov["doc_vars"], len(cov["missing_in_doc"]),
                      len(cov["extra_in_doc"]), len(cov["ptr_problems"])))
    else:
        out.append("----- 结果：PASS（交付件读取点 %d 个 ⇄ 手册 §11.1 清单 %d 个，双向一致 ‖ "
                   "「读取处」指认 %d 格全对得上）-----"
                   % (cov["code_vars"], cov["doc_vars"], cov["ptr_checked"]))
    return out


# --------------------------------------------------------------------------- #
# 判别力自检：合成树（临时目录），证明「漏项会响」「多余会响」「补上会复绿」「注释不算」
# --------------------------------------------------------------------------- #
def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "w", encoding="utf-8", newline="\n").write(text)


def selftest() -> int:
    """合成一份「代码 + 手册」，注入 11 类形态，断言每类的红/绿都符合预期。"""
    import tempfile

    base = tempfile.mkdtemp(prefix="env_inventory_")
    manual_tpl = """# 手册

## 十一、环境变量

### 11.1 环境变量全集（**本表是权威清单**）

| 变量 | 取值 / 默认 | 读取处 | 什么时候要设它 |
|---|---|---|---|
%(rows)s
"""

    def build(rows: str, extra_code: str = "", cols: int = 4) -> str:
        root = os.path.join(base, "t%d" % (abs(hash((rows, extra_code, cols))) % 10 ** 8))
        _write(os.path.join(root, "src", "a.py"),
               'import os\n'
               '_ENV_OP = "MONITOR_A_TIMEOUT"\n'
               'A = float(os.environ.get(_ENV_OP, "180.0"))\n'
               'B = float(os.environ.get("MONITOR_B_FLAG", "1"))\n'
               'C = _env_float("MONITOR_C_HB", 5.0)\n'
               'D = _env_int("MONITOR_D_PORT", 8770)\n'
               'E = _env_str("MONITOR_E_HOSTS", "")\n'
               '_ENV_T = "MONITOR_I_HOP2"\n'
               'def _env_timeout(name, default):\n'
               '    return float(os.environ.get(name) or default)\n'
               'I = _env_timeout(_ENV_T, 90.0)\n'
               '# MONITOR_COMMENT_ONLY 只在注释里 ⇒ 不该算读点\n'
               'NOTE = """文档串提到 MONITOR_DOCSTRING_ONLY，也不算"""\n'
               + extra_code)
        _write(os.path.join(root, "src", "b.py"), 'import os\nW = os.environ.get("MONITOR_C_HB", 9.0)\n')
        # 真实存在、但读的是**别的**变量 —— §199 人工订正那两处的形状（表里写它，实际读点在别处）
        _write(os.path.join(root, "src", "monitor_tool", "utils", "config.py"),
               'import os\nQ = os.environ.get("MONITOR_B_FLAG", "0")\n')
        _write(os.path.join(root, "web", "backend", "app", "config.py"),
               'import os\nX = os.environ.get("MONITOR_F_MODE", "auto")\n')
        _write(os.path.join(root, "web", "backend", "run.py"), 'import os\nY = os.environ.get("MONITOR_G_SRV", "w")\n')
        _write(os.path.join(root, "web", "desktop_shell.py"), 'import os\nZ = os.environ.get("MONITOR_H_TOK", "")\n')
        _write(os.path.join(root, "tools", "x.py"), 'import os\nT = os.environ.get("MONITOR_TOOL_ONLY", "1")\n')
        _write(os.path.join(root, *_MANUAL_PARTS), manual_tpl % {"rows": rows})
        return root

    # 变量名 → 合成树里的**真实读点文件**（第④判据要的就是这一格与代码对上）
    READ_AT = {
        "MONITOR_A_TIMEOUT": "src/a.py", "MONITOR_B_FLAG": "src/a.py", "MONITOR_C_HB": "src/a.py",
        "MONITOR_D_PORT": "src/a.py", "MONITOR_E_HOSTS": "src/a.py", "MONITOR_I_HOP2": "src/a.py",
        "MONITOR_F_MODE": "web/backend/app/config.py", "MONITOR_G_SRV": "web/backend/run.py",
        "MONITOR_H_TOK": "web/desktop_shell.py",
    }

    def row(v: str, ptr: str | None = None, cols: int = 4, val: str = "x") -> str:
        p = READ_AT.get(v, "src/a.py") if ptr is None else ptr
        cells = ["`%s`" % v, val]
        if cols >= 3:
            cells.append("`%s`" % p if p else "见代码")
        if cols >= 4:
            cells.append("说明")
        return "| " + " | ".join(cells) + " |"

    good = "\n".join(row(v) for v in
                     ("MONITOR_A_TIMEOUT", "MONITOR_B_FLAG", "MONITOR_C_HB", "MONITOR_D_PORT",
                      "MONITOR_E_HOSTS", "MONITOR_F_MODE", "MONITOR_G_SRV", "MONITOR_H_TOK",
                      "MONITOR_I_HOP2"))
    checks: list[tuple[str, bool]] = []

    rc, cov = evaluate(build(good))
    checks.append(("两面一致 ⇒ PASS（红绿都由差集决定，见下面四格）", rc == 0))
    checks.append(("注释与 docstring 里的变量不算读点",
                   not ({"MONITOR_COMMENT_ONLY", "MONITOR_DOCSTRING_ONLY"} & set(cov["first_read"]))))
    checks.append(("常量间接读取（_ENV_OP）算读点", "MONITOR_A_TIMEOUT" in cov["first_read"]))
    checks.append(("helper（_env_float/_env_int/_env_str）都算读点",
                   {"MONITOR_C_HB", "MONITOR_D_PORT", "MONITOR_E_HOSTS"} <= set(cov["first_read"])))
    checks.append(("「helper + 模块常量」两跳算读点（COM 超时族形态；窄了就把文档判红）",
                   "MONITOR_I_HOP2" in cov["first_read"]
                   and "间接读取" in cov["first_read"]["MONITOR_I_HOP2"]))
    checks.append(("tools/ 的变量计入排除面而不对账", cov["non_ship_vars"] >= 1
                   and "MONITOR_TOOL_ONLY" not in cov["first_read"]))

    rc2, cov2 = evaluate(build(good.replace("\n" + row("MONITOR_H_TOK"), "")))
    checks.append(("表里少一行 ⇒ 判红（权威清单漏项）", rc2 == 1 and "MONITOR_H_TOK" in cov2["missing_in_doc"]))
    rc3, cov3 = evaluate(build(good + "\n" + row("MONITOR_REMOVED_VAR")))
    checks.append(("表里多一行代码没有 ⇒ 判红（清单已无读点）",
                   rc3 == 1 and "MONITOR_REMOVED_VAR" in cov3["extra_in_doc"]))
    two = "| `MONITOR_TASK_HEARTBEAT`、`MONITOR_TASK_IDLE_TIMEOUT` | x | `src/a.py` | 说明 |"
    rc4, cov4 = evaluate(build(good + "\n" + two))
    checks.append(("一行写两个变量 ⇒ **两个**都被解析到（只取首格就漏判第二个）",
                   cov4["doc_vars"] == 11 and set(cov4["extra_in_doc"]) ==
                   {"MONITOR_TASK_HEARTBEAT", "MONITOR_TASK_IDLE_TIMEOUT"} and rc4 == 1))
    rc5, cov5 = evaluate(build(good, extra_code='V = os.environ.get("MONITOR_NEW_KNOB", "1")\n'))
    checks.append(("代码新变量未登记 ⇒ 判红（这是本守卫存在的意义）",
                   rc5 == 1 and "MONITOR_NEW_KNOB" in cov5["missing_in_doc"]))
    root6 = build(good)
    _write(os.path.join(root6, *_MANUAL_PARTS), "# 手册\n\n没有那张表的版本\n")
    rc6, cov6 = evaluate(root6)
    checks.append(("找不到 §11.1 标题 ⇒ fail-closed 判红而不是 PASS", rc6 == 1 and bool(cov6["diag"])))
    root7 = build(good)
    _write(os.path.join(root7, *_MANUAL_PARTS), manual_tpl % {"rows": ""})
    rc7, cov7 = evaluate(root7)
    checks.append(("标题在位但表零行 ⇒ fail-closed 判红", rc7 == 1 and bool(cov7["diag"])))
    root8 = os.path.join(base, "empty_tree")
    os.makedirs(root8, exist_ok=True)
    rc8, cov8 = evaluate(root8)
    checks.append(("交付件树为空 ⇒ 判红（扫描面蒸发）", rc8 == 1 and cov8["code_vars"] == 0))
    root9 = build(good)
    os.remove(os.path.join(root9, *_MANUAL_PARTS))
    rc9, cov9 = evaluate(root9)
    checks.append(("手册文件缺失 ⇒ 记入 diag 并判红（不静默放行）", rc9 == 1 and bool(cov9["diag"])))

    # ===== 第④判据：「读取处」那一格 ⇄ 代码实际读点（W3-3② ‖ 原 OPT-6）=====
    checks.append(("指认全部对得上 ⇒ 不新增红且核对条数 = 9",
                   evaluate(build(good))[0] == 0 and evaluate(build(good))[1]["ptr_checked"] == 9))
    wrong = good.replace(row("MONITOR_F_MODE"), row("MONITOR_F_MODE", "src/monitor_tool/utils/config.py"))
    rc10, cov10 = evaluate(build(wrong))
    checks.append(("「读取处」指到一个存在但不读该变量的文件 ⇒ 判红并打印实际读点"
                   "（§199 人工订正过的那两处就是这个形状）",
                   rc10 == 1 and any("MONITOR_F_MODE" in p for p in cov10["ptr_problems"])
                   and "web/backend/app/config.py" in " ".join(cov10["ptr_problems"])))
    ghost = good.replace(row("MONITOR_G_SRV"), row("MONITOR_G_SRV", "web/backend/nope.py"))
    rc11, cov11 = evaluate(build(ghost))
    checks.append(("「读取处」指向不存在的文件 ⇒ 判红", rc11 == 1
                   and any("nope.py" in p for p in cov11["ptr_problems"])))
    vague = good.replace(row("MONITOR_D_PORT"), row("MONITOR_D_PORT", ""))
    rc12, cov12 = evaluate(build(vague))
    checks.append(("「读取处」写成「见代码」这类不可核对的话 ⇒ 判红", rc12 == 1
                   and any("MONITOR_D_PORT" in p for p in cov12["ptr_problems"])))
    # 合成树里 `src/b.py` 也读 MONITOR_C_HB，而表里只写主入口 `src/a.py` ⇒ 这一条**不该判红**
    _rc, cov_multi = evaluate(build(good))
    checks.append(("变量在两个文件里都读、表只写主入口 ⇒ **不判红**，但副读点列出来（不静默）",
                   _rc == 0 and any("MONITOR_C_HB" in u for u in cov_multi["ptr_unlisted"])
                   and "src/b.py" in " ".join(cov_multi["ptr_unlisted"])))
    root14 = build(good)
    _write(os.path.join(root14, *_MANUAL_PARTS),
           "# 手册\n\n### 11.1 环境变量全集\n\n| 变量 | 取值 / 默认 |\n|---|---|\n%s\n"
           % "\n".join("| `%s` | x |" % v for v in READ_AT))
    rc14, cov14 = evaluate(root14)
    checks.append(("表里没有「读取处」这一列 ⇒ 不静默当已核对，打印无扫描面的说明",
                   rc14 == 0 and bool(cov14["ptr_note"]) and cov14["ptr_checked"] == 0))

    # ===== 第⑤判据：只判「（默认）」标了的那一个字面量（枚举值拿去比必然假红）=====
    marked = good.replace(row("MONITOR_A_TIMEOUT"),
                          row("MONITOR_A_TIMEOUT", val="`180.0`（默认）/ `60.0`"))
    rc15, cov15 = evaluate(build(marked))
    checks.append(("带（默认）标记且代码里就是这个数 ⇒ 判红 0 条并计入核对条数",
                   rc15 == 0 and cov15["def_checked"] == 1))
    stale = good.replace(row("MONITOR_A_TIMEOUT"), row("MONITOR_A_TIMEOUT", val="`999.0`（默认）"))
    rc16, cov16 = evaluate(build(stale))
    checks.append(("文档写的默认值在指认的文件里找不到 ⇒ 判红（改代码的人照表改会改错数）",
                   rc16 == 1 and any("MONITOR_A_TIMEOUT" in p for p in cov16["ptr_problems"])))
    enum_only = good.replace(row("MONITOR_F_MODE"), row("MONITOR_F_MODE", val="`auto`（默认）/ `com` / `simulated`"))
    rc17, cov17 = evaluate(build(enum_only))
    checks.append(("枚举合法值（`com` 代码里不出现）**不去比** ⇒ 只比带标记的那一个 ⇒ 不误伤",
                   rc17 == 0 and cov17["def_checked"] == 1))

    ok = True
    for name, res in checks:
        print("  %-6s %s" % ("PASS" if res else "FAIL", name))
        ok = ok and bool(res)
    print("----- _verify_env_inventory --selftest：%s（%d 格）-----" % ("PASS" if ok else "FAIL", len(checks)))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    """命令行入口：默认对账当前仓库；`--selftest` 跑判别力自检。"""
    ap = argparse.ArgumentParser(prog="_verify_env_inventory.py",
                                 description="环境变量 ⇄ 手册 §11.1 权威清单 双向对账（纯静态）")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--selftest", action="store_true", help="跑合成树的判别力自检")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    root = args.root
    if not os.path.isdir(os.path.join(root, "src")) or not os.path.isfile(os.path.join(root, MANUAL_REL)):
        print("  仓库树或手册读不到：%s ⇒ 不判（rc=2，别当成通过）" % root)
        return 2
    rc, cov = evaluate(root)
    for line in render(cov):
        print(line)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
