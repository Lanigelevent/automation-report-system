# -*- coding: utf-8 -*-
"""ADR-6 批次 4：偏好持久化守卫从「源码形状」迁移为「行为」。

被替换的旧守卫（原 `test_gui_logic.test_settings_atomic_write`，docstring 自称
"行为守卫"实则 `inspect.getsource` 字面匹配 5 条）：
  `'SETTINGS_PATH + ".tmp"' in src_s` / `"os.replace(tmp, SETTINGS_PATH)" in src_s`
  / `"保存偏好失败" in src_s` / `"读取偏好失败" in src_l` / `".corrupt" in src_l`

字面断言的漏报面：实现改成等价原子写法（如 `tempfile` + `os.replace`、或换告警文案）
→ 守卫全绿但没人知道行为是否还在；反之文案改一个字 → 假红。

本套件 monkeypatch `core.settings.SETTINGS_PATH` 到临时目录后**真实调用**：
  S1 正常写 → 读回一致（含 config_version 钉死）
  S2 原子性证据：写后目录中**无 .tmp 残留**（os.replace 完成的直接证据）
  S3 PII 往返：save 后**磁盘字节**不含用户目录（折叠为 ~），load 读回还原为原绝对路径
  S4 损坏注入（数据级判别）：截断 JSON → load 返回 {} + 告警 + .corrupt 备份存在
  S5 save 失败告警：目标路径是已存在目录（os.replace 必败）→ 告警恰出现，不抛断主流程

2026-10-07 迁 pytest（R1 第七批 · 计数型 · 本地 harness）
------------------------------------------------------
原为**本地** `_ok/_bad`（未用 `_harness` 单源），**零 test 函数**，全部塞在 `main()`。

* 5 个场景拆成 5 个 test 函数；base 身份全部保留为 assert msg。
* ⚠ 原 S5 的异常分支里有 **`return`**（直接跳到函数尾、跳过 `shutil.rmtree`
  与汇总行）—— 迁移为 fixture teardown 后该早退路径消失，清理不再有漏。
* PASS 文案保留在 docstring，**不写成 `assert True, ...`**（恒真断言）。
* S5 的两条检查（不抛 / 有告警）保持**两条独立 assert**：原实现里即使已记 FAIL
  仍继续检查告警，拆开后语义一致且失败信息更清楚。
"""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(PROJECT_ROOT, "src"), PROJECT_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


@pytest.fixture
def settings_env():
    """把 core.settings.SETTINGS_PATH 指向临时目录，teardown 还原并清理。

    原实现靠 `try/finally` + 函数内 `shutil.rmtree`；但 S5 的异常分支有 `return`，
    清理会被跳过。fixture 化之后无论断言怎么失败，清理都保证执行。
    """
    from monitor_tool.core import settings as st

    tmp = tempfile.mkdtemp(prefix="settings_behavior_")
    orig = st.SETTINGS_PATH
    try:
        yield st, tmp
    finally:
        st.SETTINGS_PATH = orig
        shutil.rmtree(tmp, ignore_errors=True)


def test_s1_write_read_roundtrip(settings_env):
    """S1 正常写 → 读回一致，且 config_version 已钉死为整数。

    PASS 文案（迁移前 `_ok` 记录）：S1 真实写后读回一致（config_version 已钉死）
    """
    st, tmp = settings_env
    real_path = os.path.join(tmp, "settings.json")
    st.SETTINGS_PATH = real_path
    with contextlib.redirect_stdout(io.StringIO()):
        st.save_settings({"lastSummaryPath": os.path.join(tmp, "a.xlsm"), "k": "v"})
        data = st.load_settings()
    ok = data.get("k") == "v" and isinstance(data.get("config_version"), int)
    assert ok, "S1 真实写后读回一致"          # 局部 data 带读回内容


def test_s2_atomic_no_tmp_left(settings_env):
    """S2 原子性证据：目标文件在，且目录中**无 .tmp 残留**（os.replace 已完成）。

    PASS 文案（迁移前 `_ok` 记录）：
        S2 原子性证据：目标文件在且无 .tmp 残留（os.replace 已完成）
    """
    st, tmp = settings_env
    real_path = os.path.join(tmp, "settings.json")
    st.SETTINGS_PATH = real_path
    with contextlib.redirect_stdout(io.StringIO()):
        st.save_settings({"k": "v"})
    listing = os.listdir(tmp)
    ok = os.path.isfile(real_path) and not [f for f in listing if f.endswith(".tmp")]
    assert ok, "S2 原子性证据"              # 局部 listing 带目录实况


def test_s3_pii_fold_roundtrip(settings_env):
    """S3 PII 往返：磁盘字节不含用户目录（折叠 ~），读回还原为原绝对路径。

    PASS 文案（迁移前 `_ok` 记录）：
        S3 PII 往返：磁盘字节不含用户目录（折叠 ~），读回还原为原绝对路径
    """
    st, tmp = settings_env
    real_path = os.path.join(tmp, "settings.json")
    st.SETTINGS_PATH = real_path
    pii_key = next(iter(st._PII_KEYS))
    abs_path = os.path.join(os.path.expanduser("~"), "piitest", "x.xlsm")
    with contextlib.redirect_stdout(io.StringIO()):
        st.save_settings({pii_key: abs_path})
    with open(real_path, encoding="utf-8") as fh:
        raw = fh.read()
    home_frag = os.path.expanduser("~").replace("\\", "/").split("/")
    user_hint = home_frag[-1] if len(home_frag) > 1 else "Users"
    on_disk_folded = (user_hint not in raw) or ("~" in raw)
    back = st.load_settings()
    assert on_disk_folded, "S3 PII 往返"                  # 局部 raw 带磁盘原文
    assert back.get(pii_key) == abs_path, "S3 PII 往返"   # 局部 back 带读回值


def test_s4_corrupt_injection(settings_env):
    """S4 损坏注入（截断 JSON）→ 返回 {} + 明确告警 + .corrupt 备份存在。

    PASS 文案（迁移前 `_ok` 记录）：
        S4 损坏注入：返回空配置 + 明确告警 + .corrupt 备份存在（数据级判别）
    """
    st, tmp = settings_env
    real_path = os.path.join(tmp, "settings.json")
    st.SETTINGS_PATH = real_path
    with Path(real_path).open("w", encoding="utf-8") as fh:
        fh.write('{"k": "truncat')  # 刻意截断
    with contextlib.redirect_stdout(io.StringIO()) as buf2:
        out = st.load_settings()
    corrupt = real_path + ".corrupt"
    warned = "读取偏好失败" in buf2.getvalue()
    # 原为「三者合一」的一条 _bad；拆三条让失败定位到具体哪一环（有意加强）
    assert out == {}, "S4 损坏注入"
    assert warned, "S4 损坏注入"                            # 局部 buf2 带告警原文
    assert os.path.isfile(corrupt), "S4 损坏注入"


def test_s5_save_failure_warns_only(settings_env):
    """S5 save 失败：目标路径是已存在目录 → os.replace 必败；须告警且**不抛断主流程**。

    PASS 文案（迁移前 `_ok` 记录）：
        S5 save 失败：明确告警出现且不抛断主流程
        S5 save 失败告警出现（附：异常未被吞，见上一条 FAIL）
    """
    st, tmp = settings_env
    blocked = os.path.join(tmp, "blocked_dir")
    os.makedirs(blocked, exist_ok=True)
    st.SETTINGS_PATH = blocked  # PATH+".tmp" 可写但 replace 必败
    raised = None
    with contextlib.redirect_stdout(io.StringIO()) as buf3:
        try:
            st.save_settings({"x": "1"})  # 实现须吞异常只告警，不得抛断主流程
        except Exception as exc:  # noqa: BLE001
            raised = exc
    warned = "保存偏好失败" in buf3.getvalue()
    assert raised is None, "S5 save 失败不抛断主流程"        # 局部 raised 带异常
    assert warned, "S5 save 失败：明确告警出现"             # 局部 buf3 带告警原文


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ============================================================================
# §443 偏好治理的迁移/脱敏边界（审计 7/18）
# ============================================================================

def test_settings_collapse_exact_home_path():
    """用户目录本身也要折叠成 ~（等于/前缀的等号侧不能漏）。"""
    from monitor_tool.core import settings as st
    assert st._collapse_user(st._HOME) == "~"


def test_settings_migrate_skips_when_version_already_current():
    """v2 配置必须原样保留（不能把用户自定义值/留痕再次归一化）。"""
    from monitor_tool.core import settings as st
    d = {"config_version": 2, "ui_theme": "DARK", "ui_theme_bad_value": "sentinel"}
    st._migrate(d)
    assert d == {"config_version": 2, "ui_theme": "DARK",
                 "ui_theme_bad_value": "sentinel"}


def test_settings_migrate_normalizes_and_records_bad_value():
    """受管取值需归一；非法值写 bad_value 留痕，缺失/空则不写。"""
    from monitor_tool.core import settings as st
    d = {"ui_theme": " DARK "}
    st._migrate(d)
    assert d["ui_theme"] == "dark" and "ui_theme_bad_value" not in d
    bad = {"ui_theme": "bogus"}
    st._migrate(bad)
    assert bad["ui_theme"] == "system" and bad["ui_theme_bad_value"] == "bogus"
    empty = {"ui_theme": ""}
    st._migrate(empty)
    assert empty["ui_theme"] == "system" and "ui_theme_bad_value" not in empty


def test_settings_migrate_rejects_non_string_theme_and_version():
    """`ui_theme=123` / `config_version='2'` 都不能让迁移崩掉，应回落到默认。"""
    from monitor_tool.core import settings as st
    d = {"ui_theme": 123}
    st._migrate(d)
    assert d["ui_theme"] == "system" and d["ui_theme_bad_value"] == 123
    v = {"config_version": "2"}
    st._migrate(v)
    assert v["config_version"] == 2 and v["ui_theme"] == "system"


def test_pytest_settings_path_is_isolated():
    """conftest 的全局夹具必须把偏好写路拦在临时目录，真实 config/settings.json 字节不变。

    ⚠ 这里**故意不** monkeypatch ``SETTINGS_PATH``：它验的是全局隔离本身；
      若夹具被删掉，本用例会往真实 config 写盘并判红（或至少路径断言失败）。
    """
    from monitor_tool.core import settings as st

    real_settings = os.path.join(PROJECT_ROOT, "config", "settings.json")
    before = open(real_settings, "rb").read() if os.path.exists(real_settings) else None
    assert os.sep.join(("config", "settings.json")) in st.SETTINGS_PATH.replace("/", os.sep)
    assert "pytest" in st.SETTINGS_PATH.lower() or tempfile.gettempdir().lower() in st.SETTINGS_PATH.lower(), \
        "偏好路径没有落到临时目录：%r" % st.SETTINGS_PATH
    st.save_settings({"lastSummaryPath": os.path.join(os.path.dirname(st.SETTINGS_PATH), "a.xlsm")})
    after = open(real_settings, "rb").read() if os.path.exists(real_settings) else None
    assert after == before, "全局隔离失效：测试写到了真实 config/settings.json"
    assert os.path.isfile(st.SETTINGS_PATH), "偏好应写到夹具指定的临时路径"
