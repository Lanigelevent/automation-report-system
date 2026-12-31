# -*- coding: utf-8 -*-
"""`tools/dev.py` 的**退出码词汇**守卫（A-24 · 2026-11-06 §229）。

守什么
------
一条通道能不能返回 `2`，取决于**这个码由谁定义**。
`_summary()` 按本仓三态口径把 rc=2 读成「显式跳过」（2026-10-22 为修「本地 `dev.py gate`
永远红」而立 —— 那时 2 确实只由本仓自己的守卫产生）。但**外部工具**的 2 是它们自己的语义，
而且多半正好表示「出了真问题」⇒ 必须先过 `_external()` 才允许进这张表。

为什么需要（五条读数全是 §229 本机现场跑出来的，不是推测）
------------------------------------------------------------
| 工具 | rc=2 的真实含义 | 本轮取证方式 |
|---|---|---|
| `tsc --noEmit` | 有编译错误（`DiagnosticsPresent_OutputsSkipped`） | 临时工程一行 `const x: number = "s"` ⇒ rc=2 |
| `ruff check` | 用法/配置错 | `--select NOPE` ⇒ rc=2（`Unknown rule selector`） |
| `mypy` | 命令行不认 | `--badflag-xyz` ⇒ rc=2 |
| `eslint` | 模式匹配不到任何文件（致命错） | 指向不存在的 `.tsx` ⇒ rc=2 |
| `pytest` | **收集中断**（含测试文件 import 失败） | 造一份 `import nonexistent_module_xyz` 的测试文件 ⇒ rc=2 |

⇒ 翻译之前：类型错误在 `dev.py fe` 里打成「tsc **SKIP**(rc=2 · 环境缺失…)」（台账 **A-24**
的案情，§228 由我自己写重的一行 `import` 抓到）；ruff 配置坏掉打成「ruff F,I SKIP」；
某个契约文件 import 崩掉打成「contract SKIP」。三格都在 `dev.py gate` 的汇总表里
⇒ 别的格子一绿，**整条提交前门禁以 rc=0 结束** = 本仓最忌讳的静默假绿。

判别力清单（改坏哪句、哪格必红）
--------------------------------
① `_external` 的语义表本身（0→0 ‖ 1..5→1，尤其 `_external(2) != 2`）；
② `cmd_fe`：tsc 拿回真退码 2 ⇒ 该格 FAIL、整条 rc=1，且输出**不许**出现「tsc … SKIP」；
   —— 摘掉那一格的 `_external(...)` ⇒ 本条当场红（这就是 A-24 的对症判据）；
③ 同族另外两处：eslint / vitest 的 2 同样判红；
④ `cmd_lint`：ruff 的 2、mypy 的 2 各自判红；
⑤ `_contract_run_locked`：pytest 的 2 判红（3/4/5 同理）；
⑥ `cmd_build`：vite 与 ISCC 的 2 判红；**签名那一格不过 `_external`**（`sign_dist.py`
   是本仓自己的入口，它的 2 = 「没有产物可签」是合法 SKIP —— 反向对照就在这条）；
⑦ SKIP 通道**仍然可达**：依赖入口不在场 ⇒ 该格显式 SKIP 且**不为它调用** `_run`
   （不许让「没装依赖」长成「跑挂了」）；
⑧ `_summary` 的三态：全 SKIP ⇒ **2**（一格都没跑成，不得返回 0）‖ 部分 SKIP ⇒ 0
   （这是 2026-10-22 那次修复要保住的行为，写反了本条红）‖ 有 FAIL ⇒ 1 ‖ 空表 ⇒ 2；
⑨ **前提**格：真起 node + 仓内 typescript 跑一份带类型错误的临时文件 ⇒ rc 必须**恰好是 2**。
   这条钉的是上面整张表的依据；哪天 typescript 改了退出码，这一格先叫，
   而不是让 `_external` 继续按旧语义翻译。

⚠ 本套件**不跑真的** tsc/eslint/vitest/ruff/mypy/pytest 全流程（那是门禁自己的活），
   ①~⑧ 走的是「真调用 `cmd_*` + 替身 `_run`」：判据是**这些函数自己的判定与输出**，
   不是源码文本（ADR-6）。⑨ 是唯一碰真工具链的一格，环境缺失时显式 skip。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "tools"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dev  # noqa: E402  被检对象（tools/dev.py）

#: 三格的入口脚本相对路径 —— 与 `dev.FE_TOOLS` 同源，不在这里抄第二份形状
FE_ENTRIES = [entry for _name, entry, _tail, _label in dev.FE_TOOLS]


def _fake_fe_tree(base: str, present: list[str]) -> str:
    """在 tmp 里造一棵「前端依赖入口在场/不在场」的树，只造文件、不装依赖。"""
    for entry in FE_ENTRIES:
        if entry not in present:
            continue
        fp = os.path.join(base, *entry.split("/"))
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        with open(fp, "w", encoding="utf-8") as fh:
            fh.write("// 占位：本套件用替身 _run，不会真执行 node\n")
    return base


def _stub_run(monkeypatch, codes: list[int]) -> list[list[str]]:
    """把 `dev._run` 换成替身：按调用顺序吐出 `codes`，并记录 argv 供「有没有真调用」对账。

    ⚠ 计数与顺序都是判据的一部分 —— 第 ⑦ 格要证明「入口不在场 ⇒ 压根不调用」，
      第 ⑥ 格要证明「前端构建判红 ⇒ 不往下走 PyInstaller」。
    """
    calls: list[list[str]] = []

    def fake_run(argv, cwd=dev.ROOT, env_extra=None, label=None):  # noqa: ANN001
        if len(calls) >= len(codes):
            raise AssertionError("替身被调用的次数超出预期（%s）⇒ 早停逻辑坏了" % (label or argv))
        calls.append([str(a) for a in argv])
        return codes[len(calls) - 1]

    monkeypatch.setattr(dev, "_run", fake_run)
    return calls


def _fe_args() -> argparse.Namespace:
    return argparse.Namespace()


# --------------------------------------------------------------------------- #
# ① `_external`：外部工具的退出码里没有「跳过」这一态
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw,expect", [(0, 0), (1, 1), (2, 1), (3, 1), (4, 1), (5, 1)])
def test_external_非零一律判红(raw: int, expect: int) -> None:
    """核心那句：`_external(2)` 必须等于 1 —— 借来的退出码语义不许进本仓三态表。"""
    assert dev._external(raw) == expect


# --------------------------------------------------------------------------- #
# ②③ `cmd_fe`：tsc / eslint / vitest 的 2 都是真问题
# --------------------------------------------------------------------------- #
def _fe(monkeypatch, tmp_path, codes: list[int],
        present: list[str] | None = None) -> tuple[int, list[list[str]]]:
    """真调用 `dev.cmd_fe`，替身 `_run` 按序给退出码 ⇒ (整条 rc, 调用记录)。

    逐格读数是 `cmd_fe` 打到 stdout 的汇总行 ⇒ 需要看它的用例用 `capsys` 自己取。
    """
    tree = _fake_fe_tree(str(tmp_path), FE_ENTRIES if present is None else present)
    monkeypatch.setattr(dev, "FE", tree)
    monkeypatch.setattr(dev, "_node", lambda: "node.exe")
    calls = _stub_run(monkeypatch, codes)
    return dev.cmd_fe(_fe_args()), calls


def test_fe_tsc的编译错误必须判红而不是跳过(monkeypatch, tmp_path, capsys) -> None:
    """A-24 的对症判据：tsc 返回它那个「有编译错误」的 2 ⇒ 该格 FAIL、整条 rc=1。"""
    rc, calls = _fe(monkeypatch, tmp_path, [2, 0, 0])
    captured = capsys.readouterr().out
    assert rc == 1, "类型错误被判成跳过 ⇒ A-24 复发（整条 rc=%d）" % rc
    assert len(calls) == 3, "三格都该真被调用一次"
    tsc_line = [l for l in captured.splitlines() if l.strip().startswith("tsc ")]
    assert tsc_line and "FAIL" in tsc_line[0], "tsc 那一格必须标 FAIL：%s" % tsc_line
    assert "SKIP" not in tsc_line[0]


@pytest.mark.parametrize("bad_index", [0, 1, 2])
def test_fe_三格各自的二都判红(monkeypatch, tmp_path, bad_index: int) -> None:
    """同族另两处：eslint / vitest 的 2 与 tsc 一样不是「跳过」。"""
    codes = [0, 0, 0]
    codes[bad_index] = 2
    rc, _calls = _fe(monkeypatch, tmp_path, codes)
    assert rc == 1


def test_fe_三格全绿返回零(monkeypatch, tmp_path) -> None:
    """反向对照（防「一律判红」）：三个 0 ⇒ 整条 0 = 真通过。"""
    rc, calls = _fe(monkeypatch, tmp_path, [0, 0, 0])
    assert rc == 0
    assert len(calls) == 3


# --------------------------------------------------------------------------- #
# ⑦ SKIP 通道仍然可达：缺的是**依赖入口**，不是"跑挂了"
# --------------------------------------------------------------------------- #
def test_fe_依赖入口不在场时显式跳过且不调用(monkeypatch, tmp_path, capsys) -> None:
    """三格入口全不在场 ⇒ 整条 rc=2（显式跳过），并且一次 `_run` 都不许发生。"""
    rc, calls = _fe(monkeypatch, tmp_path, [], present=[])
    captured = capsys.readouterr().out
    assert calls == [], "入口文件不在场还去调用 node ⇒ 会把「没装依赖」跑成「跑挂了」"
    assert rc == dev.SKIP_RC, "一格都没跑成 ⇒ 必须显式 2，不得返回 0（=%r）" % rc
    assert "npm ci" in captured, "跳过要给出补环境的命令：%s" % captured


def test_fe_单格入口不在场其余照常(monkeypatch, tmp_path) -> None:
    """只缺 tsc 一格：另两格照跑，整体是「有 PASS 也有 SKIP」⇒ 仍算 0（2026-10-22 的行为）。"""
    present = [e for e in FE_ENTRIES if not e.endswith("/tsc")]
    rc, calls = _fe(monkeypatch, tmp_path, [0, 0], present=present)
    assert len(calls) == 2
    assert rc == 0


# --------------------------------------------------------------------------- #
# ④ `cmd_lint`
# --------------------------------------------------------------------------- #
def _lint(monkeypatch, codes: list[int]) -> int:
    monkeypatch.setattr(dev, "_venv_python", lambda: "python.exe")
    _stub_run(monkeypatch, codes)
    return dev.cmd_lint(_fe_args())


@pytest.mark.parametrize("bad_index", [0, 1])
def test_lint_ruff与mypy的配置错必须判红(monkeypatch, bad_index: int) -> None:
    """`ruff check --select NOPE` 与 `mypy --badflag` 实测都是 2（本轮现场跑的）。"""
    codes = [0, 0]
    codes[bad_index] = 2
    assert _lint(monkeypatch, codes) == 1


def test_lint_两格全绿返回零(monkeypatch) -> None:
    """反向对照：lint 正常时仍是 0（摘掉翻译不会让这条红，摘错方向会）。"""
    assert _lint(monkeypatch, [0, 0]) == 0


# --------------------------------------------------------------------------- #
# ⑤ `_contract_run_locked`
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw,expect", [(0, 0), (1, 1), (2, 1), (4, 1), (5, 1)])
def test_contract_pytest的收集中断必须判红(monkeypatch, raw: int, expect: int) -> None:
    """pytest 的 2 = 收集中断（本轮实测：一份 import 失败的测试文件）⇒ 不是「跳过」。"""
    monkeypatch.setattr(dev, "_venv_python", lambda: "python.exe")
    _stub_run(monkeypatch, [raw])
    assert dev._contract_run_locked() == expect


def test_contract_互斥锁没抢到仍然是合法SKIP(monkeypatch) -> None:
    """反向对照（这条**不许**被翻译）：本仓自己的 REFUSE(2) 语义归本仓定义（§154）。"""
    monkeypatch.setattr(dev, "_acquire_contract_lock", lambda: (None, "别的批次在跑（测试桩）"))
    assert dev.cmd_contract(_fe_args()) == dev.SKIP_RC


# --------------------------------------------------------------------------- #
# ⑥ `cmd_build`：外部步骤判红、本仓签名那一格保留 SKIP
# --------------------------------------------------------------------------- #
def _build(monkeypatch, codes: list[int], sign: bool = False) -> tuple[int, list[list[str]]]:
    monkeypatch.setattr(dev, "_node", lambda: "node.exe")
    monkeypatch.setattr(dev, "_venv_python", lambda: "python.exe")
    monkeypatch.setattr(dev, "_iscc", lambda: "ISCC.exe")
    monkeypatch.setattr(dev, "_exe_build_version", lambda: "")
    calls = _stub_run(monkeypatch, codes)
    args = argparse.Namespace(sign=sign, version="0000.00.00.0000")
    return dev.cmd_build(args), calls


def test_build_前端构建判红就不许继续打包(monkeypatch) -> None:
    """vite 的 2（外部工具）⇒ 整条 1，且**只调用一次** `_run`（早停在 PyInstaller 之前）。"""
    rc, calls = _build(monkeypatch, [2])
    assert rc == 1
    assert len(calls) == 1, "前端构建没成还往下走 ⇒ 会产出嵌着旧前端的包"


def test_build_安装器步骤的外部退出码判红(monkeypatch) -> None:
    """ISCC 的非零（含 2）⇒ FAIL；两格前置都是 0 才走到它。"""
    rc, calls = _build(monkeypatch, [0, 0, 2])
    assert rc == 1
    assert len(calls) == 3


def test_build_签名那一格不许被翻译(monkeypatch, capsys) -> None:
    """`tools/sign_dist.py` 是本仓入口：它的 2 = 「没有产物可签」= 合法 SKIP（W1-1 口径）。

    期望：exe 签名那格返回 2 ⇒ 汇总里那一行标 **SKIP**（不是 FAIL），
    且**不继续**构建安装器（`cmd_build` 里那句「签不成就不打包」）。
    如果有人把 `_external` 套到签名那一格上，2 被洗成 1 ⇒ 这一行变 FAIL，本条立刻红。
    """
    monkeypatch.setattr(dev, "_node", lambda: "node.exe")
    monkeypatch.setattr(dev, "_venv_python", lambda: "python.exe")
    monkeypatch.setattr(dev, "_exe_build_version", lambda: "0000.00.00.0000")
    stub_calls: list[list[str]] = []

    def fake_run(argv, cwd=dev.ROOT, env_extra=None, label=None):  # noqa: ANN001
        stub_calls.append([str(a) for a in argv])
        return 0

    monkeypatch.setattr(dev, "_run", fake_run)
    monkeypatch.setattr(dev, "_sign_files", lambda files, report: dev.SKIP_RC)
    args = argparse.Namespace(sign=True, version="0000.00.00.0000")
    dev.cmd_build(args)
    captured = capsys.readouterr().out
    sign_line = [l for l in captured.splitlines() if l.strip().startswith("签名(exe)")]
    assert sign_line and "SKIP" in sign_line[0], \
        "签名那一格的 2 必须还是「跳过」，被翻译成就读不出来了：%s" % sign_line
    assert not any("ISCC" in " ".join(c) for c in stub_calls), "exe 没签成就不该构建安装器"


# --------------------------------------------------------------------------- #
# ⑧ `_summary`：三态的边界
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("rows,expect", [
    ([("a", 0), ("b", 0)], 0),
    ([("a", 0), ("b", dev.SKIP_RC)], 0),          # 部分跳过 = 2026-10-22 要保住的行为
    ([("a", dev.SKIP_RC)], dev.SKIP_RC),          # 一格都没跑成 ⇒ 不得返回 0
    ([("a", 1), ("b", dev.SKIP_RC)], 1),
    ([], dev.SKIP_RC),                            # 汇总表塌了 = 没查，不是「零项通过」
])
def test_summary_三态边界(rows: list[tuple[str, int]], expect: int) -> None:
    """`_summary` 只在「至少一格真 PASS」时给 0 —— SKIP 与「空表」都不算通过。"""
    assert dev._summary(rows) == expect


# --------------------------------------------------------------------------- #
# ⑨ 前提格：真起 node + 仓内 typescript，钉住「tsc 的 2 = 有编译错误」这句话
# --------------------------------------------------------------------------- #
def test_前提_tsc有类型错误时的退出码确实是二(tmp_path) -> None:
    """整张表建在这条事实上 ⇒ 它变了必须**先在这里叫**，而不是让 `_external` 按旧语义继续翻。"""
    node = dev._node()
    tsc = os.path.join(dev.FE, "node_modules", "typescript", "bin", "tsc")
    if not os.path.isfile(tsc):
        # 四要素内联（A-37 · WP-05）：CI runner 没装前端依赖 ⇒ 这里是「部分跳过」，本地通道
        # （run_all_tests.py::run_one 读 -rs 摘要）只认内联四要素与文案前缀，查不了登记表。
        pytest.skip("前端依赖未安装（缺 %s）⇒ 这一格没法问真工具，跳过不等于通过"
                    " | 四要素：原因=本机未装前端依赖（web/frontend/node_modules/typescript 缺失；"
                    "CI runner 常态）；责任人=维护者；"
                    "补跑=在装过 npm ci 的开发机上单跑本文件（或 dev.py fe）；"
                    "复核=2027-06-30" % tsc)
    bad = tmp_path / "s229_bad.ts"
    bad.write_text('export const x: number = "not-a-number";\n', encoding="utf-8")
    proc = subprocess.run([node, tsc, "--noEmit", "--strict", bad.name],
                          cwd=str(tmp_path), capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    assert proc.returncode == 2, (
        "tsc 在有编译错误时的退出码不再是 2（实得 %d，输出：%s）"
        "⇒ `_external` 的语义表与 A-24 的案情都要重新对账" % (proc.returncode, proc.stdout[:200]))
    assert "error TS" in (proc.stdout + proc.stderr)


def test_affected选跑与退回全量都走venv解释器(monkeypatch) -> None:
    """`py -3 tools/dev.py test --affected` 在系统 python 缺 pytest 时也必须可用。

    判别力：把 `_cmd_test_affected` 里的 `_venv_python()` 改回 `sys.executable`
    ⇒ 下列断言看到的不再是 VENV_PY ⇒ 判红。
    """
    calls: list[list[str]] = []

    def fake_run(argv, cwd=dev.ROOT, env_extra=None, label=None):  # noqa: ANN001
        calls.append([str(a) for a in argv])
        return 0

    monkeypatch.setattr(dev, "_run", fake_run)
    monkeypatch.setattr(dev, "_venv_python", lambda: "VENV_PY")

    rc = dev._cmd_test_affected(argparse.Namespace(
        changed="src/monitor_tool/core/limit_judge.py", base="master", dry_run=False))
    assert rc == 0
    assert calls and calls[-1][0] == "VENV_PY", calls
    assert calls[-1][1].endswith("run_all_tests.py")

    calls.clear()
    rc2 = dev._cmd_test_affected(argparse.Namespace(
        changed="pyproject.toml", base="master", dry_run=False))
    assert rc2 == 0
    assert calls and calls[-1][0] == "VENV_PY", "退回全量同样必须走 venv"
    assert "--only-scripts" not in " ".join(calls[-1])


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
