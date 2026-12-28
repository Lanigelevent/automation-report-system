"""路径解析工具行为守卫（O5，2026-10-11 最优冲刺轮；覆盖此前 43% 的 paths.py）。

为什么值得一个独立套件
--------------------
`utils/paths.py` 是**数据落点**的单一权威源：模板自动发现、运行日志、settings、
crash 落盘全从 `_resolve_base_dir()` 取基目录。它的两条分支各对应一类真实事故：
  · 冻结态 + exe 目录不可写 → %LOCALAPPDATA% 回退（P2-6，缺失则 backups/logs/config
    在 Program Files 下**静默失效**）；
  · 源码态上溯项目根（不能误停在 src/ 层级——注释记录过的真实偏差）。
此前 43% 覆盖率意味着这两条关键分支全靠"没改坏它"的运气。本套件把每个分支
钉成行为断言（真实调用 + 临时目录 + monkeypatch，非字面锚点）。

判别力（每条都对应"改坏就会红"的具体行为）
----------------------------------------
· `_project_root` 从 src/monitor_tool/utils 深处上溯——若误判 src/ 为根，红；
· `_resolve_base_dir` 冻结分支读 `sys.executable` 目录——改回 `__file__` 目录，红；
· 不可写回退分支——去掉回退逻辑（直接用不可写目录），红；
· `_dir_writable` 缓存——去掉缓存会重复探测（用计数探针抓）。
"""
from __future__ import annotations

import os
import sys

# 套件自建 sys.path（CI 以 PYTHONPATH= 清空后跑，每套件自举是本目录约定）
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(PROJECT_ROOT, "src"), PROJECT_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

from monitor_tool.utils import paths as P


# --------------------------------------------------------------------------- #
# _project_root / _is_project_root：上溯定位（源码态基目录的根基）
# --------------------------------------------------------------------------- #
def test_is_project_root_requires_standard_layout(tmp_path):
    """标准布局 = d 直接含 src/{monitor_tool/, app.py}；缺一即不是根。"""
    (tmp_path / "src" / "monitor_tool").mkdir(parents=True)
    (tmp_path / "src" / "app.py").write_text("", encoding="utf-8")
    assert P._is_project_root(str(tmp_path)) is True
    assert P._is_project_root(str(tmp_path / "src")) is False, \
        "src/ 自身同时含 monitor_tool 与 app.py，绝不能误判成根（注释记录过的真实偏差）"


def test_project_root_ascends_from_deep_module_file(tmp_path):
    """从 src/monitor_tool/utils/xxx.py 深处上溯，必须停在本项目的根，不误停 src/。"""
    (tmp_path / "src" / "monitor_tool" / "utils").mkdir(parents=True)
    (tmp_path / "src" / "app.py").write_text("", encoding="utf-8")
    probe = tmp_path / "src" / "monitor_tool" / "utils" / "paths.py"
    probe.write_text("", encoding="utf-8")
    assert P._project_root(str(probe)) == str(tmp_path)
    # 到盘符根仍找不到 → 兜底返回起点目录（绝不返回空）
    assert P._project_root(str(probe), ) == str(tmp_path)


def test_project_root_falls_back_to_start_dir_when_no_root(monkeypatch, tmp_path):
    """无标准布局标记（如纯孤目录）→ 兜底返回 start_file 所在目录，不抛不空。

    ⚠ **2026-10-21 CI 抓出的测试自身缺陷**：CI 的 pytest ``--basetemp`` 落在
      **仓库内部**（``$GITHUB_WORKSPACE/repo/.pytest-tmp/...``）⇒ 孤目录的祖先里
      **真的有**本项目的根 ⇒ 不隔离判定函数时 ``_project_root`` 会上溯到仓根
      ⇒ 断言失败。这不是产品缺陷，而是本用例隐含假设"孤目录祖先没有项目根"
      在 CI 下不成立。
    ⇒ 把 ``_is_project_root`` 打桩为**恒 False**：只测"上溯 8 层都找不到 ⇒ 返回
      起点目录"这条兜底本身，与 tmp 落在哪里无关（本地/CI 同结论）。
    """
    monkeypatch.setattr(P, "_is_project_root", lambda _d: False)
    orphan = tmp_path / "somewhere"
    orphan.mkdir()
    probe = orphan / "x.py"
    probe.write_text("", encoding="utf-8")
    assert P._project_root(str(probe)) == str(orphan)


# --------------------------------------------------------------------------- #
# _dir_writable：探测 + 进程内缓存
# --------------------------------------------------------------------------- #
def test_dir_writable_true_and_false(tmp_path):
    ok_dir = tmp_path / "ok"
    assert P._dir_writable(str(ok_dir)) is True
    assert (ok_dir / f"_write_probe_{os.getpid()}.tmp").exists() is False, \
        "探测文件必须清理，不得残留"
    # 不可写分支由 test_resolve_base_dir_frozen_unwritable_falls_back_to_appdata
    # 经数据级替身（_dir_writable 恒 False）覆盖——真实「不可写」在现代 Windows
    # 上没有可移植的构造法（只读标志不拦写入、con 保留名不可靠），不写假测试。


def test_dir_writable_caches_per_directory(monkeypatch, tmp_path):
    """结果按目录缓存：第二次调用不得再探测（P2-6 的进程内只探一次契约）。"""
    calls = {"n": 0}
    real_makedirs = os.makedirs
    target = str(tmp_path / "cached")

    def counting_makedirs(path, *a, **kw):
        if path == target:
            calls["n"] += 1
        return real_makedirs(path, *a, **kw)

    monkeypatch.setattr(os, "makedirs", counting_makedirs)
    assert P._dir_writable(target) is True
    assert P._dir_writable(target) is True
    assert calls["n"] == 1, "同一目录第二次调用不得重复探测（缓存被删=红）"


def test_dir_writable_cache_reset_between_tests(monkeypatch, tmp_path):
    """缓存是模块级可变状态——测试间必须可复位（monkeypatch 清空即隔离）。"""
    monkeypatch.setattr(P, "_DIR_OK_CACHE", {})
    d = str(tmp_path / "fresh")
    assert P._dir_writable(d) is True
    assert P._DIR_OK_CACHE[d] is True


# --------------------------------------------------------------------------- #
# _resolve_base_dir：冻结/源码两条分支（数据落点总闸）
# --------------------------------------------------------------------------- #
@pytest.fixture()
def reset_base_cache(monkeypatch):
    """每个用例独享模块缓存与 sys 状态，结束必还原（防跨用例污染）。

    monkeypatch 对「属性不存在」也安全（raising=False）——源码态本无 sys.frozen，
    测试注入、teardown 自动还原，不靠手工 try/del。"""
    monkeypatch.setattr(P, "_BASE_DIR_CACHE", None)
    yield


def test_project_root_ascends_from_nested_file_to_root(tmp_path):
    """源码态上溯：从 <root>/src/monitor_tool/utils/x.py 一路上溯到 <root>。

    ⚠ 两条要点，各自对应一处会判错的实现：
      · 必须**连续上溯多层**（模块比根深两层），停在任何中间层都算错；
      · **不能停在 `src/`** —— `src/` 自己也含 `monitor_tool` 与 `app.py`，
        判据若退化成"含 monitor_tool 且含 app.py"就会在 src/ 层误判成根
        （源码注释记录过的真实偏差：模板发现扫错目录、日志/settings 落错位）。
    这里造一棵**最小项目树**，不依赖本仓的真实位置 —— 否则变异副本落在临时目录时
    这条用例必然失败，整个模块都量不了（§466 `job_tree` 同型）。
    """
    root = tmp_path / "proj"
    (root / "src" / "monitor_tool" / "utils").mkdir(parents=True)
    (root / "src" / "app.py").write_text("", encoding="utf-8")
    fake = root / "src" / "monitor_tool" / "utils" / "paths.py"
    fake.write_text("", encoding="utf-8")
    assert P._project_root(str(fake)) == str(root), "深两层必须一路上溯到根"
    assert P._project_root(str(root / "src" / "app.py")) == str(root), "不得停在 src/ 层"


def test_project_root_falls_back_to_here_dir_when_no_marker(tmp_path):
    """没有任何项目根标记时兜底返回**起点目录**（不是空、不是盘符根）。"""
    lone = tmp_path / "lone"
    lone.mkdir()
    f = lone / "x.py"
    f.write_text("", encoding="utf-8")
    assert P._project_root(str(f)) == str(lone)


def test_resolve_base_dir_source_mode_uses_project_root(reset_base_cache, monkeypatch):
    """源码态：基目录 = `_project_root()`（本仓真实布局用**测试文件自己**的 __file__ 验）。

    ⚠ 这里不能用被测模块的 `__file__` 去验：变异副本落在临时目录时上溯必然失败，
      整条用例与被测逻辑无关地变红（§466 同型坑）。用测试文件的路径验"真实布局
      能被识别"，用 monkeypatch 验"`_resolve_base_dir` 确实取的是它的返回值"。
    """
    root = P._project_root(__file__)
    assert os.path.isdir(os.path.join(root, "src")), \
        "本仓真实布局必须被识别成项目根（否则模板发现/日志/settings 全部落错位）"
    monkeypatch.setattr(P, "_project_root", lambda *a, **k: "/sentinel-root")
    assert P._resolve_base_dir() == "/sentinel-root", "源码态必须直接用 _project_root()"


def test_resolve_base_dir_frozen_uses_exe_dir(reset_base_cache, tmp_path, monkeypatch):
    """冻结态：基目录 = sys.executable 所在目录（用户把 exe 与模板放一起即可被发现）。"""
    fake_exe = tmp_path / "工具.exe"
    fake_exe.write_bytes(b"MZ")
    monkey_sys = tmp_path
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    assert P._resolve_base_dir() == str(monkey_sys)


def test_resolve_base_dir_frozen_unwritable_falls_back_to_appdata(
        reset_base_cache, tmp_path, monkeypatch, capsys):
    """P2-6：冻结态 exe 目录不可写 → 回退 %LOCALAPPDATA%/监测数据自动添加工具/ 并**留痕告警**。"""
    fake_exe = tmp_path / "工具.exe"
    fake_exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    fallback = tmp_path / "appdata" / "监测数据自动添加工具"
    monkeypatch.setattr(P, "_fallback_appdata_dir", lambda: str(fallback))
    # 让 exe 目录探测失败：把 _dir_writable 打成恒 False（数据级判别，不经路径猜测）
    monkeypatch.setattr(P, "_dir_writable", lambda d: False)
    got = P._resolve_base_dir()
    assert got == str(fallback), "不可写必须回退 LOCALAPPDATA（直接用 exe 目录=静默失效）"
    assert os.path.isdir(fallback), "回退目录必须被创建"
    out = capsys.readouterr().out
    # §501：只查 "回退" 两个字太松 —— 用户要能照着提示找到**落在哪**。
    assert str(fallback) in out and "回退" in out, \
        "告警必须给出回退后的具体目录（否则用户不知道数据写到哪去了）"


def test_resolve_base_dir_cached_after_first_call(reset_base_cache, monkeypatch):
    """进程内缓存：第二次调用直接命中（冻结标志/可写性在进程内不变）。"""
    monkeypatch.setattr(P, "_project_root", lambda *a, **k: "/cached-root")
    first = P._resolve_base_dir()
    assert first == "/cached-root"
    # 即使后续把 sys.frozen 改脏，也必须仍返回缓存值（缓存即契约）
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\somewhere\else\tool.exe")
    assert P._resolve_base_dir() == first


def test_safe_exe_dir_never_raises(reset_base_cache, monkeypatch):
    """崩溃日志写入目录的兜底：任何异常都回落 "."（崩溃路径不能再崩）。"""
    monkeypatch.setattr(P, "_project_root", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")))
    assert P._safe_exe_dir() == "."


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))


def test_fallback_appdata_prefers_localappdata_env(monkeypatch, tmp_path):
    """回退根优先取 `%LOCALAPPDATA%`（有就用它，没有才拼 `~/AppData/Local`）。

    ⚠ `os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), …)`
      的 `or` 写成 `and` ⇒ 两边都非空时返回**右边**，即`<用户家目录>/AppData/Local`
      ⇒ 在 LOCALAPPDATA 被重定向的机器（漫游/组策略/多用户）上，回退数据目录落到
      一个**不存在**的路径，P2-6 的"不静默失效"反而变成静默失效在别处。
    """
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert P._fallback_appdata_dir() == str(tmp_path / "Local" / "监测数据自动添加工具")

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    got = P._fallback_appdata_dir()
    assert got == str(tmp_path / "home" / "AppData" / "Local" / "监测数据自动添加工具"), got


def test_is_project_root_needs_all_three_markers(tmp_path):
    """项目根判定是**三个标记全都要**：`src/` + `src/monitor_tool/` + `src/app.py`。

    ⚠ 三段 `and` 任一写成 `or` ⇒ 只要有一个标记就把该目录认成根：
      · 缺 `src/app.py` 的半成品/旧布局会被认成根 ⇒ 上溯**过早停止**；
      · 缺 `src/monitor_tool` 的目录同理。
      两者都会让模板发现扫错目录、日志与 settings 落错位（源码注释记录过的真实偏差）。
    """
    full = tmp_path / "full"
    (full / "src" / "monitor_tool").mkdir(parents=True)
    (full / "src" / "app.py").write_text("", encoding="utf-8")
    assert P._is_project_root(str(full)) is True

    no_entry = tmp_path / "no_entry"
    (no_entry / "src" / "monitor_tool").mkdir(parents=True)      # 缺 src/app.py
    assert P._is_project_root(str(no_entry)) is False, "缺 app.py 不得算根"

    no_pkg = tmp_path / "no_pkg"
    (no_pkg / "src").mkdir(parents=True)
    (no_pkg / "src" / "app.py").write_text("", encoding="utf-8")  # 缺 monitor_tool
    assert P._is_project_root(str(no_pkg)) is False, "缺 monitor_tool 不得算根"

    assert P._is_project_root(str(tmp_path / "nonexistent")) is False
