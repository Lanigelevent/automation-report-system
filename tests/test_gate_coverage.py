# -*- coding: utf-8 -*-
"""门禁覆盖面自检：CI 的 ruff 阻断门禁是否真的扫到了**随交付物发布的**代码。

## 为什么要单独一条套件

2026-09-17 实测发现：`pyproject.toml` 的 `[tool.ruff] include` 只写了 `src/**/*.py`，
于是整个 `web/`（打包进 exe 的外壳就是它）**零静态分析**。后果不是"理论上可能漏"，
而是**已经漏了**：

  `web/backend/run.py::_install_stdio_guard` 里用了 `os.devnull` 却没 `import os`
  —— NameError 被同函数内的 `except Exception: pass` 静默吞掉，
  「防 GBK 编码崩」这道防护在那个分支上**从来没生效过**，而 CI 一路绿灯。
  把 `web/**/*.py` 加进 include 后，ruff 的 F821 立刻命中该行（已实测）。

同批还查明：CI 注释里写的「ruff 已清零至 0」在当时**不成立** ——
HEAD 净检出上跑 CI 原样命令（`py -3` + ruff 0.16.2）报 1 条 F401
（`src/monitor_tool/app_helpers.py` 漏删的 `COLOR_CARDLINE` 导入）。
两条同批修掉，本套件守住不再回退。

## 这条断言怎么防止自己变成假绿

只断言"字符串 `web/**/*.py` 出现在 include 里"是**没有判别力**的：改成
`include = ["web/**/*.py"]`（把 src 丢掉）照样绿，新增第三个交付目录也照样绿。

所以这里改成**行为断言**：把 `pyproject.toml` 的 include 当规则，
去匹配**磁盘上真实存在的**交付物 Python 文件，逐个校验。
新增任何顶层交付目录 / 新文件只要落不进 include，本用例立刻变红。

再做三条判别力自检，钉死"断言不是恒真"：
  · 扫到的文件数必须 ≥ 一个下限（否则 include 写空了也是绿）；
  · 每个交付根目录都必须有文件被扫到；
  · `tests/` 与 `tools/` 下的文件**必须被** include 覆盖（A-37 · WP-06，2026-12-28 起由反向断言翻转：
    此前写「tests 不纳入」，于是 tests/tools 只有 pre-commit 拦三个规则，死变量 / 重名 / 坏格式串没人看）；
  · `tools/bin/`（外部工具落点，不入库）**必须被** pyproject 显式排除，且不得被扫到（证明这不是"什么都匹配"）。

运行： py -3 tests/test_gate_coverage.py

2026-10-07 迁 pytest（R1 第十批 · 计数型）
------------------------------------------
原为**本地** `ok()/bad()` 计数脚本。

* ⚠⚠ **函数名是 `g1_*`…`g5_*`，不是 `test_*` —— pytest 收集到零个测试。**
  这是 R1 至今发现的**第三类「零测试函数」形态**（前两类：逻辑塞在 `main()`、
  函数名 `a1_*`/`a3_*`）。一条**专门监督门禁自身的套件**自己却从未在 pytest 下
  运行过 —— 若不是迁移，它会一直「看起来在管门禁」。已改名。
* g2 的三判据、g5 的四组方向原本是「第一条不过就 `bad` + return」的串联，
  已拆为**独立 assert**（原写法后续组永不执行 = 恒真失效形态）。
* g4 环境缺 node/esbuild 时原本记一条 **PASS**（消息里写着「未验证，非通过」）。
  改用 `pytest.skip`：让「没验证」在报告里显示为 skipped 而不是 passed。
"""
import datetime
import glob
import os
import re
import subprocess
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

try:
    import tomllib
except ImportError:  # pragma: no cover - py<3.11
    tomllib = None

# 交付物 + 测试/工具脚本实际包含 Python 的顶层目录（tests / tools 自 A-37 · WP-06 起）。
# ⚠ 新增这样一个目录时，必须同步加进本列表 **并且** 加进 pyproject 的 ruff include。
SHIPPED_ROOTS = ("src", "web", "tests", "tools")

# 落在这些前缀下的文件按 pyproject 的 extend-exclude 排除（现值只有 tools/bin：外部工具落点）。
# 现取而不写死：写死就会和 pyproject 漂移。

# 分发/缓存目录，不属于"随交付物发布的源码"（与 ruff 内置默认 exclude 口径一致）
SKIP_PARTS = {".venv", "node_modules", "__pycache__", ".data", ".ruff_cache", "build", "dist"}

# include 至少要扫到这么多文件。定得比实际略低，避免增删文件就误报；
# 但足够高以保证 include 被写空/写窄时会红。
MIN_SCANNED = 25

_PYPROJECT = os.path.join(_ROOT, "pyproject.toml")
_CI = os.path.join(_ROOT, ".gitea", "workflows", "ci.yml")

# g4 的测试代码排除判据（与 node 脚本里的 isTestFile / inTestDir 同口径）。
# 放在 Python 侧是为了能对它做判别力自检 —— node 里的正则无法在套件内直接断言。
_TEST_FILE_RE = re.compile(r"\.(test|spec)\.(tsx|jsx)$")
_TEST_DIR_PARTS = frozenset(("test", "tests", "__tests__", "__mocks__"))
# 前端源码根 —— 段判定必须相对它，见 _is_test_path 的 docstring。
_FRONTEND_SRC = "web/frontend/src"


def _is_test_path(abs_path, root):
    """该文件是否属于「测试代码」（node 侧 isTestFile || inTestDir 的 Python 等价物）。

    ⚠ **段判定必须相对 `root` 计算，不能对绝对路径判** —— 否则把仓库克隆到
    `…\\tests\\proj\\` 或 `…\\test\\proj\\` 下时，路径自带的 test 段会让**每个组件
    都被误判成测试文件而全量跳过**，守卫安静地什么都不查（恒真，失效形态最坏）。
    node 侧已于 2026-10-06 修正（见 _MD_STAR_NODE 内注释）；本函数是它的可测镜像。
    """
    rel = os.path.relpath(abs_path, root)
    parts = rel.split(os.sep)
    if _TEST_FILE_RE.search(parts[-1]):
        return True
    return any(seg in _TEST_DIR_PARTS for seg in parts[:-1])


def _read_ruff_list(key):
    """读取 [tool.ruff] 里的列表项（include / extend-exclude）；缺失即视为空（而非默认全扫）。"""
    with open(_PYPROJECT, encoding="utf-8") as fh:
        text = fh.read()
    if tomllib is None:                      # 兜底：极简解析，够本项目用
        got, in_sec = [], False
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("[tool.ruff]"):
                in_sec = True
                continue
            if s.startswith("[") and in_sec:
                break
            if in_sec and s.startswith(key + " ") or (in_sec and s.startswith(key + "=")):
                body = s.split("=", 1)[1].strip()
                if body.startswith("[") and body.endswith("]"):
                    got = [x.strip().strip('"').strip("'")
                           for x in body[1:-1].split(",") if x.strip()]
        return got
    cfg = tomllib.loads(text)
    return list(cfg.get("tool", {}).get("ruff", {}).get(key) or [])


def _read_ruff_include():
    """include：没有它就是**没有扫描范围**（g1 会红）。"""
    return _read_ruff_list("include")


def _read_ruff_excludes():
    """extend-exclude：目录前缀（posix 风格）。"""
    return [x.replace("\\", "/").rstrip("/") for x in _read_ruff_list("extend-exclude")]


def _is_excluded(rel_posix, excludes):
    """路径是否落在某个排除前缀之下（目录语义：``tools/bin`` 排除它里面的一切）。"""
    return any(rel_posix == x or rel_posix.startswith(x + "/") for x in excludes)


def _scan(patterns):
    """按 include 的 glob 递归展开，返回相对仓库根的路径集合（posix 风格字符串）。

    用 glob 的 `**`（零层或多层目录都匹配）对齐 ruff 的 globset 语义，
    并同步剔掉缓存/分发目录 —— 与 ruff 内置默认 exclude 的口径一致。
    """
    excludes = _read_ruff_excludes()
    out = set()
    for pat in patterns:
        for hit in glob.glob(pat, root_dir=_ROOT, recursive=True):
            rel = hit.replace("\\", "/")
            parts = rel.split("/")
            if SKIP_PARTS & set(parts):
                continue
            if _is_excluded(rel, excludes):
                continue
            out.add(rel)
    return out


def test_g1_shipped_python_fully_covered():
    """g1：每一个随交付物发布的 .py 都必须落在 ruff 扫描范围内。"""
    include = _read_ruff_include()
    assert include, "pyproject.toml 有 [tool.ruff] include"   # 缺失=门禁没有扫描范围

    scanned = _scan(include)
    excludes = _read_ruff_excludes()
    on_disk, missing_roots = set(), []
    for root in SHIPPED_ROOTS:
        base = os.path.join(_ROOT, root)
        if not os.path.isdir(base):
            missing_roots.append(root)
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_PARTS]
            for fn in filenames:
                if not fn.endswith(".py"):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, fn), _ROOT).replace("\\", "/")
                if SKIP_PARTS & set(rel.split("/")):
                    continue
                if _is_excluded(rel, excludes):
                    continue
                on_disk.add(rel)

    assert not missing_roots, "SHIPPED_ROOTS 与实际目录一致"     # 清单需要更新
    uncovered = sorted(on_disk - scanned)
    assert not uncovered, "交付物 Python 全部落在 ruff 门禁内"  # 局部 uncovered 带清单


def test_g2a_include_has_minimum_coverage():
    """g2a：扫到的文件数必须 ≥ 下限（否则 include 写空了也是绿）。"""
    scanned = _scan(_read_ruff_include())
    assert len(scanned) >= MIN_SCANNED, "include 覆盖面下限"     # 覆盖范围被改窄了


def test_g2b_every_shipped_root_covered():
    """g2b：每个交付根目录都必须有文件被扫到。"""
    scanned = _scan(_read_ruff_include())
    absent = [r for r in SHIPPED_ROOTS
              if not any(p.split("/")[0] == r for p in scanned)]
    assert not absent, "每个交付根目录都被覆盖"                 # 局部 absent 带未覆盖根


def test_g2c_tests_and_tools_included_and_tools_bin_excluded():
    """g2c：`tests/` 与 `tools/` **必须被** include 覆盖；`tools/bin/` **必须被**显式排除且扫不到。

    2026-12-28（A-37 · WP-06）由反向断言翻转：原断言「tests/ 不纳入」是在证明 include 不是
    "什么都匹配"；现在那一半改由 tools/bin 承担（它是第三方包源码，不是本仓代码）。
    """
    scanned = _scan(_read_ruff_include())
    for probe in ("tests/run_all_tests.py", "tools/dev.py"):
        assert probe in scanned, probe + " 必须落在 ruff 范围内"      # 断言失去区分度
    excludes = _read_ruff_excludes()
    assert "tools/bin" in excludes, "tools/bin 必须在 extend-exclude 里（外部工具落点，不是本仓代码）"
    assert not any(p.startswith("tools/bin/") for p in scanned)


def test_g3_ci_command_matches_assumption():
    """g3：CI 跑的是 `ruff check --select F`（不额外传 include），须与本套件假设一致。

    PASS 文案（迁移前 `_ok` 记录）：
        CI ruff 阻断门禁命令与本套件假设一致（ruff check --select F）
    """
    if not os.path.isfile(_CI):
        pytest.skip("本地无 .gitea/workflows/ci.yml，跳过 CI 命令一致性（不判失败）")
    with open(_CI, encoding="utf-8") as fh:
        text = fh.read()
    assert "ruff check --select F" in text, "CI ruff 命令一致"  # 命令变了需同步


# JSX 文本在 esbuild 转译后会变成**字符串字面量**（中文被编码成 \uXXXX），
# 因此在转译产物上找"同时含 `**` 与中文的字符串"即可精确定位，
# 不必再自己写 JSX 状态机（手写两版都漏报，见上）。
_MD_STAR_NODE = r'''
const path = require('path');
const fs = require('fs');
// 【2026-11-19 · Vite 8 升级】Vite 8 用 Rolldown/Oxc 取代了 esbuild，
// node_modules/esbuild 不再存在 ⇒ 原 require 会让本守卫整条 SKIP（未验证≠通过）。
// 改用项目**已有的 typescript** 做等价转译：transpileModule + jsx=ReactJSX 同样把
// JSX 文本落成字符串字面量（React.createElement 的第 3+ 参数），判据语义不变。
const ts = require(process.env.MDSTAR_TYPESCRIPT);
const ROOT = process.env.MDSTAR_SRC;
const STR = /"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`/g;
const CJK = /[\u4e00-\u9fff]/;
const dec = (s) => s.replace(/\\u([0-9a-fA-F]{4})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));
const hits = [];
const isTestFile = (name) => /\.(test|spec)\.(tsx|jsx)$/.test(name);
const inTestDir = (rel) => rel.split(/[\\/]/).slice(0, -1)
  .some((seg) => seg === 'test' || seg === 'tests' || seg === '__tests__' || seg === '__mocks__');
const TRANSPILE = { compilerOptions: {
  jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext,
  allowJs: false, isolatedModules: true,
  // 【关键】esbuild 默认移除注释；TS 默认保留 ⇒ 注释里带 ASCII 引号的 `**文案**`
  // 会被 STR 当字符串误报。removeComments 对齐 esbuild 语义（只查真正会渲染的文本）。
  removeComments: true,
} };
(function walk(d) {
  for (const e of fs.readdirSync(d, { withFileTypes: true })) {
    const p = path.join(d, e.name);
    if (e.isDirectory()) { if (e.name !== 'node_modules') walk(p); continue; }
    if (!/\.(tsx|jsx)$/.test(e.name)) continue;
    if (isTestFile(e.name) || inTestDir(path.relative(ROOT, p))) continue;
    let out;
    try { out = ts.transpileModule(fs.readFileSync(p, 'utf8'), TRANSPILE).outputText; }
    catch (err) { hits.push({ file: p, text: '转译失败：' + String(err).slice(0, 140) }); continue; }
    let m; STR.lastIndex = 0;
    while ((m = STR.exec(out))) {
      const body = dec(m[0].slice(1, -1));
      if (body.indexOf('**') >= 0 && CJK.test(body)) hits.push({ file: p, text: body.trim().slice(0, 90) });
    }
  }
})(ROOT);
process.stdout.write(JSON.stringify(hits));
'''


def _node_md_star_hits():
    """跑 node 侧检查。返回 (hits, skip_reason)：任一为 None 表示另一项有效。"""
    import json
    import shutil
    import subprocess
    import tempfile

    node = shutil.which("node")
    if not node:
        return None, "本机无 node"
    # 【2026-11-19 · Vite 8】esbuild 已被 Rolldown/Oxc 取代 ⇒ 改用已有的 typescript 包。
    typescript = os.path.join(_ROOT, "web", "frontend", "node_modules", "typescript")
    if not os.path.isdir(typescript):
        return None, "未找到 web/frontend/node_modules/typescript（前端依赖未安装）"

    fd, tmp = tempfile.mkstemp(suffix=".cjs", text=True)
    os.close(fd)
    try:
        with Path(tmp).open("w", encoding="utf-8") as fh:
            fh.write(_MD_STAR_NODE)
        env = dict(os.environ)
        env["MDSTAR_TYPESCRIPT"] = typescript
        env["MDSTAR_SRC"] = os.path.join(_ROOT, "web", "frontend", "src")
        proc = subprocess.run([node, tmp], capture_output=True, text=True,
                              env=env, timeout=60, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            return None, "node 检查进程退出码 %d：%s" % (proc.returncode, (proc.stderr or "")[:200])
        return json.loads(proc.stdout or "[]"), None
    except Exception as exc:                                  # noqa: BLE001
        return None, "node 检查异常：%s" % exc
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def test_g4_no_markdown_stars_rendered():
    r"""g4：前端源码里不得残留会被**原样显示给用户**的 Markdown `**`（实测踩过 4 次）。

    写文案时顺手用 `**加粗**`，React 会把两个星号原样渲染给用户；
    界面不报错、`tsc` 与 `vite build` 也全绿，只有肉眼看截图才发现 ——
    必须由门禁兜住，不能靠自觉。

    **判据交给真正的解析器**：用 esbuild（vite 既有依赖）把每个 `.tsx` 转译成 JS，
    JSX 文本会变成字符串字面量（中文编码为 `\uXXXX`），此时"同时含 `**` 与中文的
    字符串"就是残留的 Markdown。注释里的 `**` 在转译时已被剔除，不会误报。

    ⚠ 手写状态机的两版实现都**漏报**（跨行 JSX 文本 / JSX 文本里的 ASCII 引号），
    两次都是靠"注入缺陷后仍为绿"暴露的；故此处不退回手写方案。

    ⚠ **反向局限（务必知道，否则会误判守卫的覆盖范围）**：esbuild 把 JSX 文本与
    JS 字符串**压成同一种形态**（都是字符串字面量），故本判据**天然分不清**
    「会被渲染给用户的文案」与「只存在于源码里的字符串」。凡「中文 + `**`」的字符串
    都会被算作命中，**包括**测试用例名 / describe 名（2026-10-06 真实踩坑：
    门禁全红而代码无问题）、断言文本、fixture 名、错误消息常量等。
    处置是**按文件维度排除测试代码**（`*.test.*` / `*.spec.*` / test 类目录），
    而非细化判据去猜「哪个字符串会被渲染」。
    ⚠ 排除只认**文件/目录本身**是测试代码，不认「路径里出现过 test 字样」，
    以免真实组件被误放过（段判定相对 `web/frontend/src` 计算，见脚本内注释）。
    换言之：**本守卫覆盖的是「文件」，不是「字符串的用途」**。
    新增此类误伤时**先判断那个字符串是否面向用户**，再决定改哪一侧：
      · **面向用户**（真会渲染到界面）→ 是**判据漏了**，改本守卫；
      · **不面向用户**（本意是注释却写进了 JSX 文本等）→ 是**调用方写错了**，
        改文案，不要为了让它变绿而放宽守卫。
    ⚠ 别把「不要改文案」当硬规则 —— 那会让本可改对的文案被永久固化。
    环境缺 node 或 esbuild 时**如实报 SKIP**，不冒充通过。

    PASS 文案（迁移前 `_ok` 记录）：
        无会被原样渲染的 Markdown 星号（esbuild 转译全量校验）
    """
    hits, skip = _node_md_star_hits()
    if skip:
        # 原实现记一条 PASS（消息里写「未验证，非通过」）。改用 skip：
        # 让「没验证」在报告里显示为 skipped，而不是混进 passed。
        #
        # ⚠ 本条属**部分跳过**（本文件其余用例照跑，`executed>0 & skipped>0`），
        #   **不能**登记进 `_SKIP_DECLARED` —— 那只管「整个文件 executed==0」的整文件
        #   空转；给它登记会立刻命中反向校验（"登记了但本轮并未全 skip" ⇒ 过期凭据判红）。
        #   所以四要素挂在 **skip 文案**里走评审层面，不占判据层面的登记位（TODO §4.17 L2）。
        pytest.skip(
            "【部分跳过】无会被原样渲染的 Markdown 星号 —— %s（未验证，非通过）"
            " | 四要素：原因=%s；责任人=改动 _MD_STAR_NODE 的引入者（git blame）；"
            "补跑=装好 node + web/frontend/node_modules/esbuild 后重跑本用例；"
            "复核=每轮发版 Go/No-Go 第 11 项核对" % (skip, skip))
    assert not hits, "无会被原样渲染的 Markdown 星号"     # 局部 hits 带位置与文本


def test_g5a_test_files_excluded():
    """g5① 该跳过的：测试文件（三种命名）必须判为测试代码，否则排除形同虚设。"""
    root = os.path.join(_ROOT, _FRONTEND_SRC)
    assert os.path.isdir(root), "测试代码排除判据"            # 前端源码根不存在
    missed = [name for name in ("Foo.test.tsx", "Foo.spec.tsx", "Foo.test.jsx")
              if not _is_test_path(os.path.join(root, "components", name), root)]
    assert not missed, "测试文件被排除"                     # 局部 missed 带文件名


def test_g5b_test_dirs_excluded():
    """g5② 该跳过的：test 类目录（含 `__tests__` / `__mocks__`）。"""
    root = os.path.join(_ROOT, _FRONTEND_SRC)
    assert os.path.isdir(root), "测试代码排除判据"
    rels = ("test/helpers.tsx", "tests/legacy.tsx",
            "components/__tests__/Foo.tsx", "components/__mocks__/Bar.tsx")
    missed = [rel for rel in rels
              if not _is_test_path(os.path.join(root, *rel.split("/")), root)]
    assert not missed, "测试目录被排除"                     # 局部 missed 带相对路径


def test_g5c_real_components_not_excluded():
    """g5③ 不该跳过的必须不跳（真实组件）—— 否则判据被写成「跳过一切」。"""
    root = os.path.join(_ROOT, _FRONTEND_SRC)
    assert os.path.isdir(root), "测试代码排除判据"
    rels = ("components/Foo.tsx", "pages/Dashboard.tsx", "App.tsx")
    wrongly = [rel for rel in rels
               if _is_test_path(os.path.join(root, *rel.split("/")), root)]
    assert not wrongly, "真实组件未被误排除"               # 守卫会静默失效


def test_g5d_path_prefix_with_test_segment_not_treated_as_test():
    """g5④ 回归钉子：仓库位于 `tests/` 路径树下时，真实组件**仍须**被检查。

    这条锁死「段判定必须相对 root」—— 改回绝对路径判定，本条立刻变红。

    PASS 文案（迁移前 `_ok` 记录）：
        测试代码排除判据具备区分度（该跳的跳过 / 不该跳的不跳，含 tests 路径回归钉子）
    """
    wrongly = []
    for prefix in ("/home/u/tests/proj", "/home/u/test/proj", "D:\\work\\__tests__\\proj"):
        fake_root = os.path.join(prefix, _FRONTEND_SRC)
        p = os.path.join(fake_root, "components", "Foo.tsx")
        if _is_test_path(p, fake_root):
            wrongly.append(prefix)
    assert not wrongly, "克隆路径含 test 段时的排除判据"     # 段判定退化成绝对路径判定


# ---------------------------------------------------------------------------
# 执行判据自检（2026-10-18 P0「假绿通道批」batch-1）
#
# 背景（实测）：78 个主套件里 **21 个没有脚本入口**，`py -3 tests/x.py` 只定义
# 函数就退出 → `rc=0` 且**输出 0 字节**；`run_one` 的 `ok = (rc == 0)` 把它读成
# PASS。同时 57 个 `pytest.main` 型套件输出 `22 passed`，而 `_parse_counts` 只认
# `N PASS / M FAIL` ⇒ **计数通道 0/78 生效**。「双通道判定」从未真正双通道过。
#
# 本组用例把新判据钉死。**缺任何一条，这组就是装饰**：
#   ① 七种输出形态逐字段断言（含 `xfailed` 不得算 failed、warning 不计）
#   ② 空产出必红
#   ③ 用例级全 skip（rc=0、executed=0）无凭据必红
#   ④ 负向对照：正常套件必须绿（否则前三条可用「永远判红」通过）
#   ⑤ **端到端真跑 pytest**：手写样本会跟着格式一起漂，真跑不会
# ---------------------------------------------------------------------------
import run_all_tests as _rat  # noqa: E402

# (输出文本, 期望字段, 期望 form)
_SEVEN_FORMS = (
    ("22 PASS / 0 FAIL", {"passed": 22, "failed": 0, "executed": 22}, "legacy"),
    ("4 passed in 0.09s", {"passed": 4, "executed": 4}, "pytest"),
    ("1 failed, 3 passed in 0.5s", {"passed": 3, "failed": 1, "executed": 4}, "pytest"),
    ("2 skipped in 1.85s", {"skipped": 2, "executed": 0}, "pytest"),
    ("2 errors in 0.5s", {"error": 2, "executed": 0}, "pytest"),
    ("no tests ran in 0.01s", {"executed": 0}, "pytest-empty"),
    ("1 passed, 1 warning in 0.1s", {"passed": 1, "executed": 1}, "pytest"),
)


def test_parse_counts_line_seven_forms():
    for text, expect, form in _SEVEN_FORMS:
        got = _rat.parse_counts_line(text)
        assert got is not None, "未解析：%r" % (text,)
        assert got["form"] == form, (text, got["form"])
        for key, want in expect.items():
            assert got[key] == want, "%r 的 %s 应为 %d，实得 %r" % (
                text, key, want, got[key])


def test_parse_counts_line_executed_excludes_error_and_skipped():
    # executed 必须由分项重算，且 error/skipped **不计入**：
    # 若含 error，删掉判据②后「全 error」就再也抓不到（抗删改）。
    got = _rat.parse_counts_line("1 failed, 2 passed, 3 error, 4 skipped in 1s")
    assert got["passed"] == 2 and got["failed"] == 1
    assert got["error"] == 3 and got["skipped"] == 4
    assert got["executed"] == 3, "executed 应为 passed+failed=3，实得 %r" % (got["executed"],)


def test_parse_counts_line_xfailed_is_not_failed():
    # `1 xfailed` 里含 "failed" 子串；宽松正则会把 xfail 读成 fail。
    got = _rat.parse_counts_line("1 xfailed, 2 passed in 0.2s")
    assert got["failed"] == 0, "xfailed 不得计入 failed"
    assert got["xfailed"] == 1 and got["passed"] == 2 and got["executed"] == 2


def test_parse_counts_line_zero_passed_zero_failed_is_executed_zero():
    # 负向对照：不能被读成「解析失败(None)」——两者归因不同（前者红，后者也红但原因不同）
    got = _rat.parse_counts_line("0 passed, 0 failed in 0.01s")
    assert got is not None, "显式的 0 passed 必须可解析，不能退化成 None"
    assert got["executed"] == 0


_PROBE_SHIM = (
    "\nif __name__ == \"__main__\":\n"
    "    import os as _o, sys as _s\n"
    "    import pytest as _p\n"
    # 【2026-10-24 · 第四修】**把嵌套 pytest 的 rootdir 钉死在探针自己的目录**。
    # 症状（2026-10-24 05:26 真机批次实测）：本套件在批次里红了，单跑全绿；
    # 失败现场写着 `FileNotFoundError: %TEMP%\kotlin-backups<随机>` ⇒
    # **别的进程**（本机某个 Kotlin daemon）在 %TEMP% 里造了又删的目录。
    #
    # ⚠ 机制（2026-10-24 实测钉死）：探针住在 %TEMP% 下，而 pytest 判定 rootdir 时
    #   会**向上**找 ini 文件 ⇒ 找不到就一路走到**用户主目录** ⇒ 实测
    #   `rootdir: <user>` ⇒ 于是 pytest 收集阶段的 **conftest 扫描覆盖整棵
    #   用户目录树** ⇒ 扫描途中撞上一个"正在消失"的条目 ⇒
    #   `1 error during collection` ⇒ 探针零执行 ⇒ 判红。
    #
    # ⇒ 钉死 `--rootdir`（= 探针所在目录）后，扫描范围收缩到探针自己的目录，
    #    %TEMP% / 用户主目录里别人的动静与它**完全无关** ⇒ 这一类噪声被根除。
    #    （本文件此前已修过三次同类抖动：继承 basetemp / 默认 basetemp 符号链接 /
    #      其它进程占用 ⇒ 这次是第四类：**rootdir 向上走**。）
    "    _s.exit(_p.main([_o.path.abspath(__file__), \"-q\",\n"
    "                    \"--rootdir=\" + _o.path.dirname(_o.path.abspath(__file__))]))\n")


def _pytest_python():
    """选一个**装了 pytest** 的解释器跑探针。

    本套件既可能被 venv pytest 收集，也可能被 `py -3 tests/run_all_tests.py`
    以子进程方式执行；后者 `sys.executable` 是系统 Python，不保证有 pytest
    （实测探针会报 `1 error: No module named pytest`）。优先用工程 venv，
    与 CI / release-gate 的解释器口径一致；venv 不存在才回落 sys.executable。
    """
    venv = os.path.join(_ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
    return venv if os.path.isfile(venv) else sys.executable


def _run_probe(tmp_path, monkeypatch, body, name="test_probe.py", as_script=True):
    """把探针文件写进 tmp_path，并把 run_one 的 _HERE 指过去（不动真 tests/）。

    ``as_script=True`` 时补上脚本入口垫片——不加垫片时探针只定义函数就退出 0，
    正是本轮要治的「零产出」形态（那一条单独由 test_run_one_red_on_empty_output 覆盖）。
    """
    text = body + (_PROBE_SHIM if as_script else "")
    (tmp_path / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(_rat, "_HERE", str(tmp_path))
    monkeypatch.setattr(_rat, "_RUN_RECORDS", [], raising=False)
    # run_one 用 sys.executable 跑套件；系统 py -3 不保证有 pytest，
    # 这里显式指向装了 pytest 的解释器（与 CI 口径一致）。
    monkeypatch.setattr(_rat.sys, "executable", _pytest_python())
    # ⚠【2026-10-20 修复】**清掉继承来的 PYTEST_ADDOPTS**：
    #   主套件给每个套件注入 `--basetemp=<该套件自己的目录>`，而本探针会
    #   **再 spawn 一次 pytest**（探针自己的 __main__ 垫片）⇒ 嵌套 pytest
    #   继承到外层的 --basetemp，而 pytest 会校验"basetemp 不能是 cwd 的祖先"
    #   （pytest/main.py::validate_basetemp）⇒ 嵌套 pytest 直接 rc=4
    #   ⇒ 探针"零执行" ⇒ 主套件里本套件判红。
    #   症状：**只有跑主套件才红**（`pytest tests` 聚合跑不注入 basetemp ⇒ 绿）。
    #
    # ⚠【2026-10-23 修正 · 抖动变确定性红】上面对"继承 basetemp"的处理是
    #   **整个删掉** ⇒ 嵌套 pytest 退回**默认** basetemp（%TEMP%\pytest-of-<用户>）
    #   ⇒ 它的收尾阶段 `cleanup_dead_symlinks` 要 unlink `pytest-current` 符号链接，
    #   **Windows 上抛 PermissionError**（_pytest/pathlib.py:357，没有 try/except）
    #   ⇒ 异常穿透 terminal reporter ⇒ `pytest_terminal_summary` 永不执行
    #   ⇒ **嵌套 pytest 退出码非 0** ⇒ 探针判红 ⇒ 本套件**时绿时红**（抖动）。
    #   ⇒ 正确做法：**不是删，而是换成嵌套专属的 basetemp**（既不与外层冲突，
    #   又不碰默认 basetemp 的符号链接）⇒ 抖动消失。
    nested_bt = tmp_path / "nested_basetemp"
    nested_bt.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PYTEST_ADDOPTS", "--basetemp=" + nested_bt.as_posix())
    # ⚠【§121 轮 · 2026-10-26】墙钟上限 60 → **180** 秒（**仍有界**，挂死照旧判红）。
    #   根因（2026-10-26 取证结清，**不是**代码缺陷、也不是"某次抖动"）：
    #   ① CI 的 `gate-test` / `gate-static` / `gate-frontend` **三者互相无 `needs`**
    #      ⇒ **同一台 runner 上并发跑 3 个 job**（且该 runner **还跑别的仓**的 job）
    #      ⇒ 机器被抢 ⇒ **依赖墙钟**的用例（嵌套探针要 spawn 一个完整 pytest）会被拖慢；
    #   ② 本地主套件是**一文件一进程顺序执行**（`tests/run_all_tests.py`）
    #      ⇒ 永远没有这种争抢 ⇒ **本地必绿、CI 偶发红**；
    #   ③ 这就是「**本地绿 ≠ 提交绿**」的**具体机制**（台账 P1-4 的实证）。
    #   ⇒ 上限按「CI 实测负载」留余量：3 个并发 job + 冷启动 + 磁盘争抢 ⇒ 60s 不够、180s 有界够用。
    #   ⚠ **不放宽判据**：探针**真挂死**时仍然超时 ⇒ 仍然判红（只是更慢）。
    return _rat.run_one("探针", name, 180)


def test_run_one_red_on_empty_output(tmp_path, monkeypatch):
    ok, detail, status = _run_probe(tmp_path, monkeypatch, "import sys\nsys.exit(0)\n",
                                    as_script=False)
    assert ok is False, "空产出（rc=0、零输出）必须判红，实得：%s" % detail
    assert status == "FAIL", status
    assert "EMPTY" in detail


def test_run_one_green_on_normal_suite(tmp_path, monkeypatch):
    # 负向对照：没有这一条，上面「必红」可用「永远判红」通过
    ok, detail, status = _run_probe(
        tmp_path, monkeypatch, "def test_a():\n    assert True\n")
    assert ok is True, detail
    assert status == "PASS", status
    assert "COUNTS=passed=1" in detail, detail


def test_run_one_red_on_all_skipped_without_credential(tmp_path, monkeypatch):
    monkeypatch.setattr(_rat, "_SKIP_DECLARED", {}, raising=False)
    body = ("import pytest\n"
            "@pytest.mark.skip(reason='x')\n"
            "def test_a():\n    assert True\n")
    ok, detail, status = _run_probe(tmp_path, monkeypatch, body)
    assert ok is False, "用例级全 skip 且无凭据必须判红，实得：%s" % detail
    assert status == "FAIL", status
    assert "SKIP_REASON=all_skipped" in detail, detail
    assert "evidence=none" in detail, detail


def test_run_one_skipped_not_counted_as_pass(tmp_path, monkeypatch):
    """B1/B2：有凭据的全 skip 记 SKIPPED——不是 PASS，且 SKIP_REASON 两态都输出。

    旧实现把三态折叠成布尔 ok（SKIPPED 时 ok=True），汇总会把它算进
    「全部 N 个套件通过 / ALL PASS」；同时 SKIP_REASON 只在判红分支输出，
    SKIPPED 路径没有该行，batch-2 接凭据时仍要改格式。
    """
    monkeypatch.setattr(_rat, "_ROOT", str(tmp_path))
    monkeypatch.setattr(_rat, "_HERE", str(tmp_path))
    monkeypatch.setattr(_rat, "_SKIP_DECLARED", {
        "test_probe.py": {"reason": "缺夹具", "who": "sre",
                          "compensation": "发版前手跑", "when": "2099-12-31"},
    }, raising=False)
    body = ("import pytest\n"
            "@pytest.mark.skip(reason='x')\n"
            "def test_a():\n    assert True\n")
    ok, detail, status = _run_probe(tmp_path, monkeypatch, body)
    assert status == "SKIPPED", "有凭据的全 skip 应记 SKIPPED，实得 %s：%s" % (status, detail)
    assert ok is False, "SKIPPED 不是 PASS，ok 必须为 False（B1）"
    assert "SKIP_REASON=all_skipped" in detail, detail
    assert "evidence=sre" in detail, detail
    assert "compensation=发版前手跑" in detail, detail


def test_parse_counts_line_end_to_end_real_pytest(tmp_path):
    """端到端防漂移：pytest 升级改了输出格式，手写样本会跟着一起改，这条不会。"""
    probe = tmp_path / "test_probe_e2e.py"
    probe.write_text("".join(
        "def test_%d():\n    assert True\n\n" % i for i in range(4)), encoding="utf-8")
    # 【R0-1 修复 2026-10-19】**剥离 PYTEST_* 与 PYTHONPATH**（与本文件 :806 的
    # `_run_count_probe` 同一口径 —— 那条路径已把「最终 env 里没有 PYTEST_*」写成
    # 断言，见本文件 L1 约束②；本探针此前是**唯二**没有遵守该约束的 spawn）。
    # 为什么必须剥离：R0-1 给套件进程注入了 `PYTEST_ADDOPTS=--basetemp=<路径>`，
    # 而 pytest 的 `getbasetemp` 在启动时会 `rm_rf` 该目录 ⇒ 嵌套探针若继承它，
    # 就会把**外层正在使用的** basetemp 整个删掉（连带删掉外层的 tmp_path
    # fixture）⇒ 外层用例假红。探针必须与环境隔离，这正是本文件既有约束的本意。
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("PYTEST_") and k != "PYTHONPATH"}
    # ⚠ 剥离 PYTEST_* 之后，探针会回落到 pytest 的**默认** basetemp
    #   （%TEMP%\pytest-of-<user>）—— 那正是 R0-1 要绕开的路径：收尾阶段
    #   `cleanup_dead_symlinks` 清理父目录里已失效的 `pytest-current` 符号链接时，
    #   Windows 上 `os.unlink` 抛 `PermissionError: [WinError 5]`
    #   （_pytest/pathlib.py:357）⇒ 异常穿透 terminal reporter ⇒
    #   **摘要不打印、退出码非 0** ⇒ 本用例的 `returncode == 0` 断言会假红。
    #   故给探针**自己**的 basetemp（放在 tmp_path 里，父目录必然存在 ——
    #   pytest 的 `basetemp.mkdir(mode=0o700)` 不带 parents=True）。
    proc = subprocess.run(
        [_pytest_python(), "-m", "pytest", str(probe), "-q", "-p", "no:cacheprovider",
         "--basetemp=" + str(tmp_path / "probe_bt_e2e")],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=120, env=env)
    assert proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")
    got = _rat.parse_counts_line(proc.stdout)
    assert got is not None, "真实 pytest 输出无法解析（格式可能已漂移）：%r" % proc.stdout
    assert got["passed"] == 4, "真实 pytest 输出应解析出 passed=4，实得 %r" % (got,)
    assert got["executed"] == 4


# ---------------------------------------------------------------------------
# batch-2：孤儿三态与两处「CI 兜住孤儿」假话的回归。
#
# 为什么这些用例必须是纯函数 / monkeypatch，而不是造真文件后跑 pytest：
#   · 造真文件到 tests/ 会被 pytest 自己收集到，形成自指；
#   · 走 subprocess 又会让用例依赖 git 状态（CI 是干净 clone，pre-commit 是暂存区），
#     两种环境结论不同 —— 纯函数 + 注入 read_text/suites/tools_declared 才可复现。
# ---------------------------------------------------------------------------
def test_classify_orphans_detects_unlisted():
    got = _rat._classify_orphans(
        ["tests/test_new_probe.py"],
        read_text=lambda _rel: "",
        suites=frozenset({"test_known.py"}),
        tools_declared={},
    )
    assert got == ["tests/test_new_probe.py"], got


def test_classify_orphans_negative_controls():
    """负向对照：非测试路径 / 下划线前缀 / 缓存目录 / 已收录 / 已声明都不得判孤儿。"""
    got = _rat._classify_orphans(
        [
            "src/x.py",                            # 不在扫描根
            "tests/_harness.py",                   # 不匹配 test_/verify_ 前缀
            "tests/__pycache__/test_x.py",         # 目录层排除
            "tests/test_known.py",                 # 已进 SUITES
            "tools/_uat_declared.py",              # 文件内 NOT_IN_SUITES
        ],
        read_text=lambda rel: "# NOT_IN_SUITES\n" if "declared" in rel else "",
        suites=frozenset({"test_known.py"}),
        tools_declared={},
    )
    assert got == [], "负向对照出现误报：%r" % (got,)


def test_classify_paths_examined_counts_only_test_assets():
    """examined 只数测试资产；src/x.py 不能把 SKIP 的 examined=0 污染掉。"""
    _o, _d, examined = _rat._classify_paths(
        ["src/x.py", "docs/a.md", "tests/test_known.py"],
        read_text=lambda _rel: "",
        suites=frozenset({"test_known.py"}),
        tools_declared={},
    )
    assert examined == 1, "examined 应只计 tests/tools 下的测试资产，实得 %d" % examined


def test_staged_paths_returns_none_on_git_failure(monkeypatch):
    """git 读不到 → None（不可判定），不是 []（干净）。旧实现把失败当空列表放行。"""
    class _Proc:
        returncode = 1
        stdout = ""
        stderr = "fatal: not a git repository"

    monkeypatch.setattr(_rat.subprocess, "run", lambda *a, **k: _Proc())
    assert _rat._staged_paths() is None


def test_staged_paths_returns_none_on_exception(monkeypatch):
    def _boom(*_a, **_k):
        raise OSError("git missing")

    monkeypatch.setattr(_rat.subprocess, "run", _boom)
    assert _rat._staged_paths() is None


def test_main_staged_exit_codes(monkeypatch, capsys):
    """--check-orphans-staged 四态：None→2 / 空→SKIP+0 / 干净→PASS+0 / 孤儿→REFUSE+2。

    历史缺陷：孤儿命中曾 `return 1`，与全量入口的 REFUSE(2) 不一致；本用例钉死 2。
    """
    monkeypatch.setattr(_rat, "_staged_paths", lambda: None)
    assert _rat.main(["--check-orphans-staged"]) == 2
    assert "ORPHAN_CHECK=ERROR" in capsys.readouterr().out

    monkeypatch.setattr(_rat, "_staged_paths", lambda: [])
    assert _rat.main(["--check-orphans-staged"]) == 0
    out = capsys.readouterr().out
    assert "ORPHAN_CHECK=SKIP reason=no-staged-test-assets examined=0" in out, out

    monkeypatch.setattr(_rat, "_staged_paths",
                        lambda: ["tests/test_gate_coverage.py"])
    assert _rat.main(["--check-orphans-staged"]) == 0
    assert "ORPHAN_CHECK=PASS examined=1" in capsys.readouterr().out

    monkeypatch.setattr(_rat, "_staged_paths",
                        lambda: ["tests/test_orphan_probe_xyz.py"])
    # 该探针不在真实索引里；这里只测 main 的分派，注入空内容让它走到"孤儿"分支
    # （"索引读失败"由 test_staged_index_read_failure_is_refuse 单独覆盖）。
    monkeypatch.setattr(_rat, "_git_show_index", lambda _rel: "")
    assert _rat.main(["--check-orphans-staged"]) == 2, "孤儿命中必须 REFUSE(2)，不是 1"
    assert "ORPHAN_CHECK=REFUSE" in capsys.readouterr().out


def test_tools_declared_returns_relative_path(tmp_path, monkeypatch):
    """tools/ 未登记脚本必须报仓库相对路径，不能只给 basename（子目录同名会找错文件）。"""
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "_uat_probe.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(_rat, "_TOOLS_DIR", str(tools))
    got = _rat.check_tools_declared()
    assert got == ["tools/_uat_probe.py"], got


def test_tools_declared_accepts_not_in_suites(tmp_path, monkeypatch):
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "_uat_probe.py").write_text("# NOT_IN_SUITES\n", encoding="utf-8")
    monkeypatch.setattr(_rat, "_TOOLS_DIR", str(tools))
    monkeypatch.setattr(_rat, "_read_repo_text",
                        lambda _rel: "# NOT_IN_SUITES\n")
    assert _rat.check_tools_declared() == []


def test_classify_paths_subdir_basename_does_not_shadow():
    """F2：子目录同名文件不得因 basename 命中 SUITES 而被判"已登记"。

    `run_one` 只跑顶层（`_HERE/script`），`tests/sub/test_x.py` 永远不会被执行；
    旧实现按 basename 判定 → 它被当成"已覆盖"，属"登记了但永不执行"的遮蔽形态。
    """
    kw = dict(read_text=lambda _rel: "pass",
              suites=frozenset({"test_perf_budget.py"}),
              tools_declared={})
    assert _rat._classify_orphans(["tests/sub/test_perf_budget.py"], **kw) == [
        "tests/sub/test_perf_budget.py"], "子目录同名必须判孤儿"
    # 负向对照：顶层同名仍是已登记，不能修过头
    assert _rat._classify_orphans(["tests/test_perf_budget.py"], **kw) == []


def _git_repo(tmp_path):
    (tmp_path / "tests").mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(tmp_path), check=True,
                   capture_output=True, text=True)
    return tmp_path


def test_staged_reads_index_not_worktree(tmp_path, monkeypatch):
    """F1a：索引无标记、工作区补了但没 git add → 必须判孤儿（读索引，不读工作区）。"""
    repo = _git_repo(tmp_path)
    probe = repo / "tests" / "test_probe_orphan.py"
    probe.write_text("def test_a():\n    assert True\n", encoding="utf-8")
    subprocess.run(["git", "add", "tests/test_probe_orphan.py"],
                   cwd=str(repo), check=True, capture_output=True, text=True)
    probe.write_text('NOT_IN_SUITES=("x",)\ndef test_a():\n    assert True\n',
                     encoding="utf-8")
    monkeypatch.setattr(_rat, "_ROOT", str(repo))
    orphans, examined = _rat.check_no_orphan_in_staged(
        ["tests/test_probe_orphan.py"])
    assert orphans == ["tests/test_probe_orphan.py"], (
        "索引里没有 NOT_IN_SUITES，工作区有也不算——门禁读的是索引：%r" % (orphans,))
    assert examined == 1


def test_staged_index_marker_wins_over_worktree(tmp_path, monkeypatch):
    """F1b（负向对照）：索引有标记、工作区删掉 → 不得误判孤儿。"""
    repo = _git_repo(tmp_path)
    probe = repo / "tests" / "test_probe_declared.py"
    probe.write_text('NOT_IN_SUITES=("x",)\ndef test_a():\n    pass\n',
                     encoding="utf-8")
    subprocess.run(["git", "add", "tests/test_probe_declared.py"],
                   cwd=str(repo), check=True, capture_output=True, text=True)
    probe.write_text("def test_a():\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(_rat, "_ROOT", str(repo))
    orphans, examined = _rat.check_no_orphan_in_staged(
        ["tests/test_probe_declared.py"])
    assert orphans == [], "索引里有标记即已声明，工作区删掉不改变入库内容"
    assert examined == 1


def test_staged_index_read_failure_is_refuse(monkeypatch, capsys):
    """F1-c：git show 失败 → REFUSE(2)，不得当空内容/干净放行。"""
    def _boom(_rel):
        raise _rat._IndexReadError("git show failed")

    monkeypatch.setattr(_rat, "_git_show_index", _boom)
    monkeypatch.setattr(_rat, "_staged_paths",
                        lambda: ["tests/test_probe_orphan.py"])
    assert _rat.main(["--check-orphans-staged"]) == 2
    out = capsys.readouterr().out
    assert "ORPHAN_CHECK=ERROR reason=index-unreadable" in out, out


# ---------------------------------------------------------------------------
# pytest 计数语义探针（2026-10-19 · TODO §4.17 L1）
#
# 钉住一个此前没写进任何判据的语义假设：**xpass（标了 xfail 却通过）算不算进 `passed`**。
# 它决定 `executed = passed + failed` 会不会虚高 —— 而 `executed` 是判红绿的唯一执行量。
# 该语义随 pytest 版本变化，本仓当前 `xpassed=0` ⇒ 看不出来 ⇒ 升级当天静默换口径。
#
# ⚠ 为什么必须自建样本，不能解析全仓 `pytest tests` 的输出：
#   仓内 xfail/xpass 标记数为 0（2026-10-19 实测），`xpassed=0` 时
#   「switch 取 0 还是 1」对任何恒等式都没有影响 ⇒ 那样的用例**从出生起不可能失败**，
#   是个永绿格子。前瞻性的正确含义是「现在能测、将来继续能测」，不是「将来才起作用」。
# ---------------------------------------------------------------------------

# 冻结常量 —— **模块内字面量**。禁止写成由本次运行推导的形式（如 `d["passed"] - 1`），
# 否则判据退化成"用自己解释自己"，pytest 升级当天永远绿。
XPASS_ALSO_IN_PASSED = False   # pytest 现行语义：xpass 单列，不并入 passed
_EXPECT_PASSED = 1             # 4 条里真正 passed 的条数
_EXPECT_XPASSED = 1            # 标了 xfail 却通过
_EXPECT_XFAILED = 1            # 标了 xfail 且确实失败
_EXPECT_SKIPPED = 1
_EXPECT_COLLECTED = 4          # 收集总数（= 上面四项之和）

_PROBE_SRC = '''\
import pytest


def test_pass():
    assert True


@pytest.mark.xfail(reason="预期失败，须保持失败")
def test_xfailed():
    assert False


@pytest.mark.xfail(reason="预期失败但通过了 -> xpass")
def test_xpassed():
    assert True


@pytest.mark.skip(reason="环境跳过")
def test_skipped():
    assert True
'''


def _run_count_probe(tmp_path):
    """在 `tmp_path` 里当场生成 4 条用例并真跑一次 pytest，返回 `(counts, env)`。

    环境构造三条（缺一即失去判别力）：
      ① 清掉 `PYTEST_*` 与 `PYTHONPATH` —— 全局 `PYTEST_ADDOPTS` 会改变输出形态，
         而「两次都错但结果一致」这种假象**无法靠双跑发现**（双跑只抓抖动，
         不证明隔离，见 TODO §4.17 L1 约束③）；
      ② `cwd = tmp_path` —— 不继承本仓 pyproject/pytest 配置与 conftest；
      ③ `-p no:cacheprovider` —— 不落 `.pytest_cache`（"只读命令 ≠ 不写盘"的实例）。
    """
    f = tmp_path / "probe_counts.py"
    f.write_text(_PROBE_SRC, encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("PYTEST_") and k != "PYTHONPATH"}
    # ⚠ 同上：剥掉 PYTEST_* 后若不显式给 basetemp，探针会回落到默认路径 ⇒
    #   收尾期 `pytest-current` 符号链接 unlink 抛 PermissionError（Windows）
    #   ⇒ 探针退出码非 0 ⇒ 本探针的计数解析拿到的是**残缺输出**。
    #   给它自己的 basetemp（父目录 tmp_path 必然存在）。
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", f.name, "-q", "--no-header",
         "-p", "no:cacheprovider",
         "--basetemp=" + str(tmp_path / "probe_bt_counts")],
        cwd=str(tmp_path), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120)
    return _rat.parse_counts_line(proc.stdout), env


def test_probe_environment_is_isolated(tmp_path):
    """L1 约束②：断言的是「最终 env 里没有 PYTEST_*」，不是「我删了几个变量」。

    动作正确 ≠ 结果正确 —— 只断言自己删过什么，等于没断言。
    """
    _, env = _run_count_probe(tmp_path)
    leaked = sorted(k for k in env if k.startswith("PYTEST_") or k == "PYTHONPATH")
    assert leaked == [], "探针环境泄漏，输出形态会被全局配置改变：%s" % leaked


def test_xpass_is_not_counted_in_passed(tmp_path):
    """L1 约束①④：xpass 单列、`passed` 不吸收它，`executed` 不因此虚高。

    判别力来源：本探针自建样本 ⇒ **本次 run 的 `xpassed == 1`**。
    若 pytest 改为把 xpass 并入 `passed`，则 `passed` 变 2、与冻结字面量 1 不符 ⇒ 红。
    """
    d, _ = _run_count_probe(tmp_path)
    assert d is not None, "探针输出未被解析 —— 判据与输出格式脱钩（本批根因）"
    # 样本自证：没有 xpass 就没有判别力（"绿着但已失去判别力"比红更危险）
    assert d["xpassed"] >= 1, "自建样本里没产生 xpass —— 本用例失去判别力"

    expected_passed = _EXPECT_PASSED + (_EXPECT_XPASSED if XPASS_ALSO_IN_PASSED else 0)
    assert d["passed"] == expected_passed, (
        "passed=%d，与冻结语义不符（XPASS_ALSO_IN_PASSED=%s ⇒ 应为 %d）—— "
        "pytest 计数口径变了，executed 会随之虚高/虚低"
        % (d["passed"], XPASS_ALSO_IN_PASSED, expected_passed))
    assert d["skipped"] == _EXPECT_SKIPPED
    assert d["xfailed"] == _EXPECT_XFAILED

    # 解析器没丢类目：分项之和必须等于收集数（XPASS_ALSO_IN_PASSED=False 语义下）
    total = d["passed"] + d["failed"] + d["skipped"] + d["xfailed"] + d["xpassed"]
    assert total == _EXPECT_COLLECTED, (
        "分项之和 %d ≠ 收集数 %d —— 解析器丢了某个类目（或输出多出未解析的条目）"
        % (total, _EXPECT_COLLECTED))

    # executed = passed + failed：`xpass`/`xfail`/`skip` 都**不计入**执行量。
    # 保守口径：宁可把"只跑出 xpass"判成空转，也不让它撑起一个绿。
    assert d["executed"] == _EXPECT_PASSED, (
        "executed=%d，应为 %d（xpass/xfail/skip 不计入执行量）"
        % (d["executed"], _EXPECT_PASSED))


# ---------------------------------------------------------------------------
# L4：「声明了不由门禁执行、且不在任何 SUITES」= **永不执行**，必须是一条被记录过的决定，
#     不能是烂在角落里的静默资产（`verify_value_level_equivalence.py` 就是这样活了很久）。
# ---------------------------------------------------------------------------

# 冻结清单：文件名 -> 复核到期日（YYYY-MM-DD）。
# 新增一个这样的脚本 ⇒ 本用例判红，直到有人把它写进这里、并说明为什么它可以永不执行。
_NEVER_EXECUTED_ALLOWED = {
    "verify_value_level_equivalence.py": "2027-04-19",
}


def test_declared_but_never_executed_is_a_recorded_decision(monkeypatch):
    """L4：脱离所有自动执行的脚本，必须是**被记录过的决定**，且复核期未过。

    「文件内写了 NOT_IN_SUITES 且不在 SUITES/E2E_SUITES/PACK_SUITES 任何一张表里」的脚本：
    既不会被全量入口跑，也没有 `test_` 前缀可被 pytest 收集 ⇒ **常年静默**。
    本用例把这类脚本钉成一份冻结清单：
      · 新增一个 ⇒ 红（直到补上理由与到期日）；
      · 到期未复核 ⇒ 红（与 `_SKIP_DECLARED` 的「到期转红」同款口径）。
    """
    listed = {s[1] for s in _rat.SUITES} | {s[1] for s in _rat.E2E_SUITES} \
        | {s[1] for s in _rat.PACK_SUITES}
    found = {}
    for d, pref in _rat._SCAN_ROOTS:
        rel_dir = "tests" if d == _rat._HERE else "tools"
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".py") or not any(fn.startswith(p) for p in pref):
                continue
            text = _rat._read_repo_text("%s/%s" % (rel_dir, fn)) or ""
            if "NOT_IN_SUITES" in text and fn not in listed:
                found[fn] = text

    # 匹配器自证：至少要抓到 1 个，否则"扫不到任何东西"会恒绿（V-1）
    assert len(found) >= 1, "扫描未命中任何「声明且永不执行」的脚本 —— 匹配器可能已失效"

    today = _rat._today()
    for fn, text in sorted(found.items()):
        assert fn in _NEVER_EXECUTED_ALLOWED, (
            "%s 声明了 NOT_IN_SUITES 且不在任何 SUITES（永不执行），但不在冻结清单里 —— "
            "要么把它收进 SUITES/E2E/PACK，要么显式登记理由与复核到期日" % fn)
        # 声明必须带说明，不能只有一个光秃秃的标记
        line = next(l for l in text.splitlines() if "NOT_IN_SUITES" in l)
        assert len(line.strip()) > len("NOT_IN_SUITES") + 10, \
            "%s 的 NOT_IN_SUITES 声明没有说明理由" % fn
        # 到期转红：诊断结论不能无限期挂着不复核
        m = re.search(r"_DIAG_REVIEW_BY\s*=\s*[\"'](\d{4}-\d{2}-\d{2})[\"']", text)
        assert m, "%s 缺少 _DIAG_REVIEW_BY（永不执行的脚本必须自带复核到期日）" % fn
        assert m.group(1) == _NEVER_EXECUTED_ALLOWED[fn], (
            "%s 的 _DIAG_REVIEW_BY=%s 与冻结清单的 %s 不一致"
            % (fn, m.group(1), _NEVER_EXECUTED_ALLOWED[fn]))
        assert today < datetime.date.fromisoformat(m.group(1)), (
            "%s 的复核期 %s 已过 —— 请复核其结论（修判据 / 收进 SUITES / 删除）后重签到期日"
            % (fn, m.group(1)))


# ---------------------------------------------------------------------------
# 七、WPS COM 环境缺失的受控转换守卫（2026-10-19，主理人批准）
#
# `tests/conftest.py` 把「环境起不来 WPS」的失败转成显式 skip。本组用例守的是
# **这个守卫本身**：它必须在"该转的时候转、不该转的时候千万别转"。
# 洗掉真回归比留着红更糟 —— 所以"探测可用时保持红"这条是重点。
# ---------------------------------------------------------------------------

_WPS_FAIL_SAMPLE = (
    "无法启动 WPS 表格（已尝试 Ket.Application, ET.Application, et.application）："
    "Ket.Application: (-2147221005, '无效的类字符串', None, None)")


def test_wps_com_guard_signature_discriminates():
    """判据①：只认 WPS-COM 启动失败这一**特定**形态，别的一律不转换。"""
    import conftest as _cg
    assert _cg.is_wps_com_failure(RuntimeError(_WPS_FAIL_SAMPLE)) is True
    assert _cg.is_wps_com_failure(AssertionError("别的东西坏了")) is False
    assert _cg.is_wps_com_failure(RuntimeError("磁盘读不到")) is False
    assert _cg.is_wps_com_failure(None) is False


def test_wps_com_guard_probe_wins_over_signature(monkeypatch):
    """判据②（重点）：探测**能**派发 ⇒ 即使签名匹配也必须保持红。

    这一条防的是"把真 COM 回归洗成 skip"。若它失效，守卫就从"环境适配"
    退化成"掩盖失败"—— 比没有守卫更危险。
    """
    import conftest as _cg
    monkeypatch.setattr(_cg, "wps_com_available", lambda: True)
    assert _cg.should_convert_to_skip(RuntimeError(_WPS_FAIL_SAMPLE)) is False


def test_wps_com_guard_converts_only_when_probe_unavailable(monkeypatch):
    """判据合取：签名匹配 **且** 探测不可用 ⇒ 才转换。"""
    import conftest as _cg
    monkeypatch.setattr(_cg, "wps_com_available", lambda: False)
    assert _cg.should_convert_to_skip(RuntimeError(_WPS_FAIL_SAMPLE)) is True
    # 签名不匹配时，探测再不可用也不转（否则所有失败都会被洗成 skip）
    assert _cg.should_convert_to_skip(AssertionError("x")) is False


def test_wps_com_guard_probe_independent_of_prod_constants():
    """探测必须独立于被测代码：ProgID 列表是**守卫内的字面量**。

    若改成 `from monitor_tool.core.constants import PROG_IDS`，生产把列表改坏时
    探测会跟着失败 ⇒ 守卫把回归归类为"环境问题" ⇒ 静默放行。
    """
    import conftest as _cg

    from monitor_tool.core import constants as _c
    assert isinstance(_cg._PROG_IDS, tuple) and all(isinstance(x, str) for x in _cg._PROG_IDS)
    assert _cg._PROG_IDS is not _c.PROG_IDS, (
        "探测的 ProgID 列表不得与生产的 PROG_IDS 是同一个对象")


def test_wps_probe_progids_cover_production():
    """🔴【§123 轮 · P1-5】独立 ≠ 可以少：**探测候选表必须 ⊇ 生产候选表**。

    上一那条用例把两份表**推开**（不许 import 同一对象），推开的代价是它们会各自
    漂移 —— 而漂移的方向不是中性的：

        生产候选 = {A, B, C, D}      探测候选 = {A, B, C}      （探测少一项 D）
        ⇒ 本机只有 D 派发得起来（WPS 版本/注册表差异是真实存在的，
          `run_core._try_launch_portable_wps` 整段就是为"ProgID 没注册"而写的）
        ⇒ 生产侧用 D **成功**启动了 WPS，用例随后因**真 bug** 失败；
        ⇒ 但 `should_convert_to_skip` 的第二个条件是"独立探测也派发不了"，
          而探测只试了 A/B/C，全失败 ⇒ 它判定"本环境起不来 WPS"
        ⇒ 那条真失败被转成 SKIP ⇒ **环境守卫把回归洗白**。

    所以判据取 **superset** 而不是相等：
      · 探测**多**几个候选没有代价（探测更乐观 ⇒ 更容易判"环境可用" ⇒ 更少转换）；
      · 探测**少**一个候选就是上面那条通道。
    另加一条同向约束：探测表自己也必须只含**表格** ProgID —— 守卫若私藏一个文字版
    候选，它探到的"能用"就不是表格能用，整条判据的可信度归零。
    （ProgID 红线本身由 `tests/test_gui_logic.py::test_progid_whitelist_red_line`
    的全仓 AST 扫描守着，这里是守卫侧的第二道，判据不同、不重复。）

    比较**大小写不敏感**：COM 查注册表不分大小写，`et.Application` 与
    `et.application` 是同一个类。按字面判红只会逼人把探测表抄成逐字一样，
    而真正要防的是"少一项"，不是"写法不同"。
    """
    import _wps_quiesce as _q
    import conftest as _cg

    from monitor_tool.core import constants as _c

    def missing_from_probe(prod, probe):
        """生产里有、探测里没有的候选（按小写归一比较）。"""
        have = {p.lower() for p in probe}
        return [p for p in prod if p.lower() not in have]

    probes = {
        "tests/conftest.py::_PROG_IDS（COM 失败→SKIP 的独立探测）": _cg._PROG_IDS,
        "tests/_wps_quiesce.py::_PROGIDS（真机静默化的实例定位）": _q._PROGIDS,
    }
    gaps = {name: missing_from_probe(_c.PROG_IDS, table) for name, table in probes.items()}
    # 探测表里的项也必须都是**表格** ProgID —— 否则探测会"探到一个文字版实例能用"，
    # 从而在真回归时错误地保持红/或错误地转换（两个方向都不可信）。
    probe_offenders = {name: [p for p in table if "kwps" in p.lower() or "kwpp" in p.lower()]
                       for name, table in probes.items()}

    # 判别力自检（铁律 1）：同一判据对"探测少一项"的人造表必须给出非空缺口。
    probe_selfcheck = missing_from_probe(["Ket.Application", "ET.Application"],
                                         ["Ket.Application"])
    assert len(probe_selfcheck) == 1, "superset 判据失去判别力：少一项却挑不出来"
    # 反向自检：多一项必须**不**判红（否则会把"探测更保守"也拦掉，逼人抄平）。
    assert missing_from_probe(["Ket.Application"],
                              ["Ket.Application", "ET.Application"]) == [], (
        "判据过严：探测多一个候选也被判红")

    assert not any(gaps.values()), (
        "§123 轮 P1-5：探测候选表必须是生产 PROG_IDS 的**超集**，缺项会把真回归洗成 "
        "SKIP：%s" % ({k: v for k, v in gaps.items() if v},))
    assert not any(probe_offenders.values()), (
        "探测候选表里不得出现文字/演示版 ProgID（红线同样适用于守卫）：%s"
        % {k: v for k, v in probe_offenders.items() if v})


def test_wps_com_guard_converts_setup_phase_too():
    """阶段策略：**setup 与 call 可转、teardown 不可转**。

    setup 必须可转 —— CI 实测那 19 个失败全是 `ERROR at setup`（WPS 在夹具里启动），
    第一版守卫只写 `when == "call"`，结果一个都没转，白批准了一轮。
    teardown 不可转 —— 那意味着用例已经跑完、只是清理失败，是真问题。
    """
    import conftest as _cg
    assert _cg.convertible_phase("setup") is True
    assert _cg.convertible_phase("call") is True
    assert _cg.convertible_phase("teardown") is False


def test_guard_discrimination_anchors_are_fresh():
    """§582：判别力普查的注入锚点必须随模块拆分同批迁移，且预检本身有判别力。

    夜间 `guard-discrimination` 曾在 11 处拆分后锚点上「0 命中拒绝注入」判红，而
    push 轮/本地 gate 看不见 —— 这里把只读锚点预检前移到主套件（每次 push gate-test）。
    """
    import _verify_guard_discrimination as gd

    cases = list(gd._ALL_CASES)
    assert len(cases) >= 30, (
        "注入清单缩水到 %d 条（期望 ≥30）⇒ 预检有被架空风险" % len(cases))
    problems = gd.check_anchor_freshness()
    assert problems == [], (
        "判别力普查锚点漂移（拆分后未随迁）共 %d 处：\n  - %s"
        % (len(problems), "\n  - ".join(problems)))

    # 判别力自检（铁律 1）：人造陈旧锚点/缺文件必须被同一检查器抓出来。
    synthetic = [
        ("陈旧锚点", "src/monitor_tool/core/backup.py", "__NO_SUCH_ANCHOR__", "x", "自检"),
        ("缺文件", "src/monitor_tool/core/__no_such_file__.py", "x", "y", "自检"),
    ]
    got = gd.check_anchor_freshness(cases=synthetic)
    assert len(got) == 2, "自检应报 2 处，实际：%r" % (got,)
    assert any("锚点命中 0 次" in g for g in got), got
    assert any("目标文件不存在" in g for g in got), got
    assert gd.check_anchor_freshness(cases=[]) == ["CASES 为空：锚点预检失去判别力"]


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 本文件历史上函数名为 `g1_*`…`g5_*`，pytest **收集到零个测试**（见文件头）。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))