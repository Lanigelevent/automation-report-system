# -*- coding: utf-8 -*-
"""偏好文件 PII 脱敏 + 配置版本守卫（多视角审查③🟡）。

钉死四件事：
  1) last_* 绝对路径落盘前折叠为 ~（磁盘配置不含用户名 PII）；
  2) 读回时展开还原为绝对路径（exists 校验 / UI 回填功能不变）；
  3) 同机 round-trip 一致（存绝对 -> 读回仍是原绝对路径）；
  4) 写入钉死 config_version（未来迁移钩子可依赖）；非用户目录路径原样保留。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 8 条 base 全部保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...`**。
* 原「第一条不满足就 `_bad(...)` + return」的串联检查**全部拆成独立 assert** ——
  原来第一条不过时后面几条**永不检查**（恒真失效形态），拆开是有意加强。
* tkinter 探测从「`sys.exit(0)` 直接退进程」改为 `pytest.importorskip`：
  原写法在 pytest 收集期会以 exit 0 结束整个进程 = 最危险的静默全绿。
"""
import os
import shutil
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src"),
           os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

pytest.importorskip("tkinter", reason="需要 tkinter 的运行环境")
settings = pytest.importorskip(
    "monitor_tool.core.settings", reason="需要 monitor_tool.core.settings")

_HOME = os.path.expanduser("~")
_USER = os.path.basename(_HOME)          # 用户名（PII），磁盘配置不得出现
_NON_HOME = os.path.join(os.path.dirname(_HOME), "NonHomeDir", "foo.xlsm")  # 用户目录之外


def test_collapse_expand_roundtrip():
    """home 下路径折叠为 ~ 且不含用户名；非 home 路径原样保留。

    PASS 文案（迁移前 `_ok` 记录）：
        home 路径折叠且不含用户名 / 非 home 原样保留 / 往返一致
    """
    under = os.path.join(_HOME, "Desktop", "汇总表.xlsm")
    col = settings._collapse_user(under)
    assert col.startswith("~"), "折叠 home 路径"              # 局部 col 带实际值
    assert _USER not in col, "折叠 home 路径"
    assert settings._expand_user(col) == under, "折叠 home 路径"
    # 非 home 路径：原样保留（不折叠）
    assert settings._collapse_user(_NON_HOME) == _NON_HOME, "非 home 路径保留"


def test_save_disk_has_no_username():
    """save_settings 落盘内容不含用户名，且含 config_version。

    PASS 文案（迁移前 `_ok` 记录）：落盘配置不含用户名且钉死 config_version
    """
    tmp = tempfile.mkdtemp(prefix="settings_pii_")
    sp = os.path.join(tmp, "settings.json")
    orig = settings.SETTINGS_PATH
    settings.SETTINGS_PATH = sp
    try:
        under = os.path.join(_HOME, "Desktop", "汇总表.xlsm")
        settings.save_settings({"last_template": under, "last_daily": under,
                                "last_pdf": under, "theme": "dark"})
        with open(sp, "r", encoding="utf-8") as fh:
            raw = fh.read()
        assert _USER not in raw, "落盘无用户名"                 # 局部 raw 带落盘原文
        assert "config_version" in raw, "落盘无用户名"
    finally:
        settings.SETTINGS_PATH = orig
        shutil.rmtree(tmp, ignore_errors=True)


def test_load_restores_absolute():
    """load_settings 读回展开为绝对路径（功能不变），且 config_version 正确。

    PASS 文案（迁移前 `_ok` 记录）：读回展开为绝对路径且 config_version 一致
    """
    tmp = tempfile.mkdtemp(prefix="settings_pii_load_")
    sp = os.path.join(tmp, "settings.json")
    orig = settings.SETTINGS_PATH
    settings.SETTINGS_PATH = sp
    try:
        under = os.path.join(_HOME, "Desktop", "汇总表.xlsm")
        settings.save_settings({"last_template": under})
        loaded = settings.load_settings()
        assert loaded.get("last_template") == under, "读回展开绝对路径"   # 局部 loaded
        assert (loaded.get("config_version") == settings.CONFIG_VERSION), "读回 config_version"
    finally:
        settings.SETTINGS_PATH = orig
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))