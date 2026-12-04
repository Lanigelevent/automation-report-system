# -*- coding: utf-8 -*-
"""`core/weather_text.py` 的行为用例（纯函数，无网络）。

重点锁两条：
1. **`N/A` 不归一**（与宏的死条目行为对齐）—— 这是对账判据第一跑抓到的真实差异；
2. 码表/风向/时间的**边界**（`0` 是有效值、无 `T` 给 `N/A`、45° 的整数边界）。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from monitor_tool.core import weather_text as wt  # noqa: E402


def test_wmo_known_codes():
    assert wt.wmo_to_cn(0) == "晴"
    assert wt.wmo_to_cn(61) == "小雨"
    assert wt.wmo_to_cn(95) == "雷暴"


def test_wmo_unknown_code_is_unknown_not_guessed():
    """码表里没有 ⇒ `未知`（不猜一个天气）。"""
    assert wt.wmo_to_cn(999) == "未知"
    assert wt.wmo_to_cn(None) == "未知"
    assert wt.wmo_to_cn("") == "未知"


def test_safe_num_zero_is_valid_but_empty_is_none():
    """`0` 是有效值（温度/风速都可能是 0），空串与 NaN 才是 None。"""
    assert wt.safe_num(0) == 0
    assert wt.safe_num("0") == 0
    assert wt.safe_num("") is None
    assert wt.safe_num(None) is None
    assert wt.safe_num("abc") is None
    assert wt.safe_num(float("nan")) is None
    assert wt.safe_num(float("inf")) is None


def test_fmt_time_takes_five_chars_after_t():
    assert wt.fmt_time("2026-08-09T05:12:33") == "05:12"
    assert wt.fmt_time("2026-08-09") == "N/A"
    assert wt.fmt_time(None) == "N/A"
    assert wt.fmt_time("") == "N/A"


def test_wind_direction_eight_points():
    assert wt.deg_to_wind_dir(0) == "北风"
    assert wt.deg_to_wind_dir(90) == "东风"
    assert wt.deg_to_wind_dir(180) == "南风"
    assert wt.deg_to_wind_dir(270) == "西风"
    assert wt.deg_to_wind_dir(360) == "北风"      # 归一到 0
    assert wt.deg_to_wind_dir(-90) == "西风"      # 负数也归一
    assert wt.deg_to_wind_dir(None) == "N/A"


def test_standardize_strips_brackets_and_spaces_then_maps():
    """去括号 ⇒ 去空白 ⇒ 小写 ⇒ 查表。"""
    assert wt.standardize_desc("毛毛雨") == "小雨"
    assert wt.standardize_desc("毛毛雨（局部）") == "小雨"
    assert wt.standardize_desc("雷 阵 雨") == "雷阵雨"
    assert wt.standardize_desc("冰粒") == "霰"


def test_na_is_not_normalized_to_unknown():
    """⚠ 这条是与宏对齐的**关键差异**，别"顺手改好"。

    宏查表前已 `toLowerCase()`，而宏表里的键是**大写** `N/A` ⇒ 那条永不命中 ⇒
    输入 `N/A` 时宏返回小写原文 `n/a`。本模块若把 `n/a` 归一成 `未知`，
    软件接管天气后用户会看到与宏不同的值。
    """
    assert wt.standardize_desc("N/A") == "n/a"
    assert wt.standardize_desc("n/a") == "n/a"
    # 而中文的"未知/无/暂无"确实在表里（不受 lower 影响）⇒ 正常归一
    assert wt.standardize_desc("暂无") == "未知"
    assert wt.standardize_desc("无") == "未知"


def test_standardize_truncates_long_unknown_desc():
    """表里没有 ⇒ 原样（小写）返回，超 20 字截断。"""
    long_desc = "很" * 30
    assert wt.standardize_desc(long_desc) == long_desc[:20]


def test_standardize_empty_is_unknown():
    assert wt.standardize_desc("") == "未知"
    assert wt.standardize_desc(None) == "未知"


def test_retained_headers_archive_adds_two():
    """archive 额外不产出 pop/uv（上游事实：只有 forecast 供）。"""
    forecast = wt.retained_headers("forecast")
    archive = wt.retained_headers("archive")
    assert "能见度" in forecast and "AQI" in forecast
    assert set(archive) - set(forecast) == {"降水概率", "紫外线指数"}
    assert len(archive) == len(forecast) + 2


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))
