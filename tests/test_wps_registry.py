# -*- coding: utf-8 -*-
"""ADR-4 / 债 I1「WPS 窗口特征清单外置 + 升级自检」守护测试（2026-09-02）。

背景：wps_window 的看门狗/弹窗消纳特征（AFFIRMATIVE / NEGATIVE / WPS_ALERT_TITLES /
DIALOG_TITLE_KEYWORDS / WPS_DIALOG_CLASSES / WPS_MAIN_WINDOW_CLASSES /
ERROR_DIALOG_KEYWORDS / WPS_IMAGE_NAMES / MIN_TITLE_MATCH_LEN）此前硬编码在
wps_window.py；本测试守护 ADR-4 落地后的三条铁律：

  1. **值守卫**：wps_window 绑定的模块级常量 == wps_registry 默认 profile 数据
     （行为字节级不变）；派生集（*_NOAMP）归一化正确。
  2. **结构守卫**：特征数据的唯一权威源是 wps_registry —— wps_window 源码
     **不得再出现**这些名字的整块字面量赋值（防回滚到硬编码）。
  3. **升级自检**：check_upgrade_warning 对「同代次 / 异代次 / 探测失败 /
     非标准版本串」四类输入给出正确判定；仅异代次才告警。
  （另：barrel re-export 完整、.spec hiddenimports 已登记，防打包漏跟。）

运行： py -3 tests/test_wps_registry.py

2026-10-07 迁 pytest（R1 第九批 · 计数型）
------------------------------------------
原为**本地** `ok()/bad()` 计数脚本，**零 test 函数**，四段全在 `main()`。

* 17 条 base 全部保留为 assert msg；PASS 文案保留在 docstring。
* ⚠ 10 条「语义哨兵」原本是**一个** `all(...)` 总判定：全过则记 1 条 PASS，
  否则**逐条**记 FAIL。迁移为 **`pytest.mark.parametrize` 的 10 个独立用例** ——
  原写法下一次失败要重跑整个脚本才知道是哪条哨兵挂了，且首条失败即掩盖后续。
  parametrize 后每条哨兵独立成例，失败直接指名。这是**有意加强**。
* 「值守卫」原本是循环里逐个 `bad("值守卫 %s" % key, ...)`：base 是**动态**字符串，
  保真工具按字面量收不到，故迁移为**一条聚合 assert**（`mismatched` 列表进局部）。
"""
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

import monitor_tool.wps.wps_registry as wps_registry  # noqa: E402  （O5 注入式用例用）

# 关键语义哨兵名称（值在 _check_sentinel 里按 profile 现算；名称在此列出供 parametrize）
SENTINEL_NAMES = [
    "AFFIRMATIVE 含「确定」",
    "AFFIRMATIVE 收敛：不含「继续/完成/成功」",
    "NEGATIVE 含「不保存/取消」",
    "DIALOG_TITLE_KEYWORDS 含「失败」(P1-2)",
    "DIALOG_TITLE_KEYWORDS 不含「监测」(F7)",
    "WPS_MAIN_WINDOW_CLASSES 含 XLMAIN",
    "主窗口类与对话框类互斥",
    "ERROR_DIALOG_KEYWORDS 含「失败」",
    "WPS_IMAGE_NAMES 覆盖 wps/et.exe",
    "MIN_TITLE_MATCH_LEN == 4",
]


@pytest.fixture(scope="module")
def reg():
    """默认 profile + 聚合层模块（哨兵/守卫都要用）。"""
    import monitor_tool.wps.wps_automation as A
    import monitor_tool.wps.wps_registry as R
    import monitor_tool.wps.wps_window as W
    return {"R": R, "W": W, "A": A, "prof": R.get_features()}


def _check_sentinel(name, prof):
    """按名称求值单条语义哨兵（防数据在迁移中被误改）。"""
    if name.startswith("AFFIRMATIVE 含"):
        return "确定" in prof["AFFIRMATIVE"]
    if name.startswith("AFFIRMATIVE 收敛"):
        return not ({"继续", "完成", "成功"} & prof["AFFIRMATIVE"])
    if name.startswith("NEGATIVE 含"):
        return {"不保存", "取消"} <= prof["NEGATIVE"]
    if name.startswith("DIALOG_TITLE_KEYWORDS 含"):
        return "失败" in prof["DIALOG_TITLE_KEYWORDS"]
    if name.startswith("DIALOG_TITLE_KEYWORDS 不含"):
        return "监测" not in prof["DIALOG_TITLE_KEYWORDS"]
    if name.startswith("WPS_MAIN_WINDOW_CLASSES 含"):
        return "XLMAIN" in prof["WPS_MAIN_WINDOW_CLASSES"]
    if name.startswith("主窗口类与对话框类互斥"):
        return not (set(prof["WPS_MAIN_WINDOW_CLASSES"])
                    & set(prof["WPS_DIALOG_CLASSES"]))
    if name.startswith("ERROR_DIALOG_KEYWORDS 含"):
        return "失败" in prof["ERROR_DIALOG_KEYWORDS"]
    if name.startswith("WPS_IMAGE_NAMES 覆盖"):
        return {"wps.exe", "et.exe"} <= set(prof["WPS_IMAGE_NAMES"])
    return prof["MIN_TITLE_MATCH_LEN"] == 4


def _src(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


# ------------------------------------------------------------------
# 1) 值守卫：绑定 == registry 默认 profile（行为字节级不变的根基）
# ------------------------------------------------------------------
def test_value_guard_bindings_match_profile(reg):
    """wps_window 绑定的模块级常量必须逐项等于 registry 默认 profile。

    PASS 文案（迁移前 `_ok` 记录）：
        值守卫：wps_window 绑定 == registry 默认 profile（N 项）
    """
    R, W, prof = reg["R"], reg["W"], reg["prof"]
    mismatched = []
    for key in R.FEATURE_KEYS:
        raw = prof[key]
        bound = getattr(W, key)
        # registry 存 frozenset/tuple/int；wps_window 绑定为 set/tuple/int
        if isinstance(raw, frozenset):
            same = bound == set(raw) and isinstance(bound, set)
        else:
            same = bound == raw and type(bound) is type(raw)
        if not same:
            mismatched.append("%s: bound=%r profile=%r" % (key, bound, raw))
    assert not mismatched, "值守卫 %s" % mismatched[0].split(":")[0] if mismatched \
        else "值守卫 %s" % R.FEATURE_KEYS[0]


def test_derived_noamp_sets_normalized(reg):
    """派生集 `*_NOAMP` 与按 AFFIRMATIVE/NEGATIVE 现算的结果一致。

    PASS 文案（迁移前 `_ok` 记录）：派生集 *_NOAMP 归一化正确
    """
    W = reg["W"]
    exp_aff = {t.replace("&", "").strip() for t in W.AFFIRMATIVE}
    exp_neg = {t.replace("&", "").strip().lower() for t in W.NEGATIVE}
    assert (W.AFFIRMATIVE_NOAMP == exp_aff and W.NEGATIVE_NOAMP == exp_neg), \
        "派生集 *_NOAMP"


@pytest.mark.parametrize("name", SENTINEL_NAMES)
def test_semantic_sentinel(reg, name):
    """10 条关键语义哨兵逐条判定（P0-C 收敛 / P1-2 / F7 / K10 / K11 值未漂移）。

    原为「一个 all(...) 总判定，全过记 1 条 PASS、否则逐条记 FAIL」——
    一次失败要知道是哪条哨兵挂了必须重跑整个脚本。改为 parametrize 后
    每条独立成例，失败直接指名（有意加强）。

    PASS 文案（迁移前 `_ok` 记录）：语义哨兵 10 项全过（值未漂移）
    """
    assert _check_sentinel(name, reg["prof"]), "语义哨兵"


def test_profile_values_immutable(reg):
    """registry 数据不可变（防运行期被改写）。

    PASS 文案（迁移前 `_ok` 记录）：profile 值类型全部不可变（frozenset/tuple/int）
    """
    R, prof = reg["R"], reg["prof"]
    mutable = [k for k in R.FEATURE_KEYS
               if not isinstance(prof[k], (frozenset, tuple, int))]
    assert not mutable, "profile 值类型"          # FEATURE_KEYS 中存在可变容器


# ------------------------------------------------------------------
# 2) 结构守卫：特征唯一权威源在 wps_registry，wps_window 不得回滚硬编码
# ------------------------------------------------------------------
def test_no_hardcoded_literals_in_wps_window(reg):
    """wps_window 源码不得再出现这些特征名的整块字面量赋值（防回滚硬编码）。

    PASS 文案（迁移前 `_ok` 记录）：
        结构守卫：wps_window 源码无 N 项特征的整块字面量赋值
    """
    R = reg["R"]
    wsrc = _src(os.path.join(_ROOT, "src", "monitor_tool", "wps", "wps_window.py"))
    re_literal = [k for k in R.FEATURE_KEYS
                  if re.search(r"^%s = [{\\([]" % k, wsrc, re.M)]
    assert not re_literal, "结构守卫：wps_window 回滚硬编码"


def test_binding_link_intact(reg):
    """wps_window 必须经 `from .wps_registry import` + `get_features(DEFAULT_PROFILE)` 绑定。

    PASS 文案（迁移前 `_ok` 记录）：
        结构守卫：wps_window 经 wps_registry 绑定（binding 链路完好）
    """
    wsrc = _src(os.path.join(_ROOT, "src", "monitor_tool", "wps", "wps_window.py"))
    ok = ("from .wps_registry import" in wsrc
          and "get_features(DEFAULT_PROFILE)" in wsrc)
    assert ok, "结构守卫：binding 链路"


def test_feature_keys_match_profile_keys(reg):
    """FEATURE_KEYS 与 profile 键集一一对应（新增特征必须进 FEATURE_KEYS 才被覆盖）。

    PASS 文案（迁移前 `_ok` 记录）：FEATURE_KEYS 与 profile 键集一一对应
    """
    R, prof = reg["R"], reg["prof"]
    miss_key = [k for k in R.FEATURE_KEYS if k not in prof]
    extra = set(prof.keys()) - {"version", "collected_from"} - set(R.FEATURE_KEYS)
    assert not miss_key and not extra, "FEATURE_KEYS 完整性"   # 局部带缺/多项


def test_get_features_default_semantics(reg):
    """`get_features()` 默认 == DEFAULT_PROFILE 条目；具名参数返回同一对象。

    PASS 文案（迁移前 `_ok` 记录）：get_features：默认/具名返回同一 profile 对象
    """
    R, prof = reg["R"], reg["prof"]
    ok = (R.get_features() is R.KNOWN_PROFILES[R.DEFAULT_PROFILE]
          and R.get_features(R.DEFAULT_PROFILE) is prof)
    assert ok, "get_features 默认语义"


def test_get_features_unknown_raises_keyerror(reg):
    """未知名必须抛 KeyError（不静默回落到默认 profile）。

    PASS 文案（迁移前 `_ok` 记录）：get_features：未知 profile 抛 KeyError
    """
    R = reg["R"]
    raised = None
    try:
        R.get_features("99.0.0.99999")
    except KeyError as e:
        raised = e
    assert isinstance(raised, KeyError), "get_features 未知 profile"


# ------------------------------------------------------------------
# 3) 升级自检 check_upgrade_warning 分支
# ------------------------------------------------------------------
def test_upgrade_same_gen_no_warning(reg):
    """同代次（12.1.0.30000 vs 12.x）→ 不告警。

    PASS 文案（迁移前 `_ok` 记录）：自检：同代次(12.1.0.30000 vs 12)不告警
    """
    R = reg["R"]
    _d, _e, ok_flag, msg = R.check_upgrade_warning(installed="12.1.0.30000")
    assert ok_flag and not msg, "自检：同代次"      # 局部 ok_flag/msg 带实得


def test_upgrade_new_gen_warns_via_log(reg):
    """异代次（13 vs 12）→ 告警，且经 log 回调输出（不能只 return 不出声）。

    PASS 文案（迁移前 `_ok` 记录）：自检：异代次(13 vs 12)告警且经 log 回调输出
    """
    R = reg["R"]
    log_calls = []
    _d, _e, ok_flag, msg = R.check_upgrade_warning(
        installed="13.0.0.100", log=lambda m: log_calls.append(m))
    assert (not ok_flag) and msg and log_calls and log_calls[0] == msg, "自检：异代次"


def test_upgrade_registered_version_no_warning(reg):
    """与登记版本完全相同 → 不告警，且 detected 原样返回。

    PASS 文案（迁移前 `_ok` 记录）：自检：与登记版本完全相同 → 不告警
    """
    R = reg["R"]
    d, _e, ok_flag, msg = R.check_upgrade_warning(installed="12.1.0.28488")
    assert ok_flag and d == "12.1.0.28488", "自检：登记版本"    # 局部 d 带实得


def test_upgrade_autodetect_path_safe(reg):
    """installed=None（运行时自动探测）→ **稳定不变量是「不误报」**。

    无论本机是否装 WPS / 装何版本：探测失败静默跳过，同代次不提醒。

    PASS 文案（迁移前 `_ok` 记录）：
        自检：自动探测路径安全（本机探测结果，无WPS/同代次均不误报）
    """
    R = reg["R"]
    d, _e, ok_flag, msg = R.check_upgrade_warning(installed=None)
    assert ok_flag and not msg, "自检：自动探测路径"    # 局部 d/msg 带实得


def test_upgrade_nonstandard_version_string(reg):
    """非标准版本串（"not-a-version"）→ 不误告警。

    PASS 文案（迁移前 `_ok` 记录）：自检：非标准版本串不误告警
    """
    R = reg["R"]
    _d, _e, ok_flag, msg = R.check_upgrade_warning(installed="not-a-version")
    assert ok_flag and not msg, "自检：非标准版本串"


def test_detect_installed_version_shape(reg):
    """探测函数只读零副作用：返回规范版本串或 None。

    PASS 文案（迁移前 `_ok` 记录）：detect_installed_version 返回规范版本串或 None
    """
    R = reg["R"]
    det = R.detect_installed_version()
    assert det is None or re.match(r"^\d+\.\d+\.\d+\.\d+$", det), \
        "detect_installed_version"      # 局部 det 带实得


# ------------------------------------------------------------------
# 4) 聚合层 / 打包面守卫
# ------------------------------------------------------------------
def test_barrel_reexports(reg):
    """barrel re-export：wps_automation 含 5 个注册表符号。

    PASS 文案（迁移前 `_ok` 记录）：barrel re-export：wps_automation 含 5 个注册表符号
    """
    A = reg["A"]
    missing = [n for n in ("KNOWN_PROFILES", "DEFAULT_PROFILE", "FEATURE_KEYS",
                           "get_features", "check_upgrade_warning")
               if not hasattr(A, n)]
    assert not missing, "wps_automation re-export"      # 局部 missing 带缺失符号


def test_spec_hiddenimports_registered(reg):
    """打包面：wps_registry 必须进 exe（否则打包后 ModuleNotFoundError）。

    【2026-10-17 判据改写】原判据是「spec 源码文本里含 'monitor_tool.wps.wps_registry'
    这一行字面量」。hiddenimports 改为**从源码树派生**后，spec 里不再有任何项目模块
    字面量 —— 旧判据会红，但它红的只是"登记方式变了"，而它真正要守的是
    「这个模块会被打进 exe」。故改为行为判据：调用 spec 用的**同一个派生入口**，
    断言派生结果里确有该模块。这样换任何登记方式（手工/派生）都不会假红，
    而真漏了（例如模块被误删、或派生被改为跳过 wps 子包）立刻红。

    PASS 文案（迁移前 `_ok` 记录）：
        打包面：.spec hiddenimports 已登记 monitor_tool.wps.wps_registry
    """
    # 【2026-09-16 结构整理】.spec 由仓库根移入 packaging/。
    spec_src = _src(os.path.join(_ROOT, "packaging", "监测数据自动添加工具.spec"))
    # 兜底 spec 走 monitor_tool 派生（不含 app 包）
    assert "derive_project_modules" in spec_src, "打包面：.spec 应走源码树派生"
    if os.path.join(_ROOT, "packaging") not in sys.path:
        sys.path.insert(0, os.path.join(_ROOT, "packaging"))
    import spec_modules                                          # noqa: PLC0415
    derived = spec_modules.derive_project_modules(_ROOT, include_app=False)
    assert "monitor_tool.wps.wps_registry" in derived, "打包面：.spec"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# --------------------------------------------------------------------------- #
# O5（2026-10-11 最优冲刺轮）：升级自检注入式行为 + 版本探测回退链
# 此前 check_upgrade_warning / check_pdf_upgrade_warning / detect_installed_version
# 的注入参数（installed/log）与探测回退（目录 → 注册表 → None）无覆盖（53%）。
# 全部经显式注入参数 / monkeypatch 探测函数，零真机依赖。
# --------------------------------------------------------------------------- #
def test_check_upgrade_warning_same_gen_no_warn():
    """同代次（12.x vs 采集版 12.1.0.28488）→ 不提醒。"""
    detected, expected, ok, msg = wps_registry.check_upgrade_warning(
        installed="12.9.9.9999", log=lambda m: None)
    assert ok is True and msg == "" and detected == "12.9.9.9999"


def test_check_upgrade_warning_cross_gen_warns_via_injected_log():
    """异代次（13.x）→ ok=False + 告警经**注入的 log 回调**输出（可捕获=可判别）。"""
    emitted: list[str] = []
    detected, expected, ok, msg = wps_registry.check_upgrade_warning(
        installed="13.0.1.2", log=emitted.append)
    assert ok is False
    assert "13.0.1.2" in msg and "12.1.0.28488" == expected
    assert emitted and "不同代次" in emitted[0], "告警必须经 log 回调可见"


def test_check_upgrade_warning_nonstandard_version_no_warn():
    """探测串非标准版本格式（_version_series=None）→ 不提醒（避免误报）。"""
    _, _, ok, msg = wps_registry.check_upgrade_warning(installed="开发版", log=lambda m: None)
    assert ok is True and msg == ""


def test_check_upgrade_warning_not_detected_no_warn(monkeypatch):
    """未探测到 WPS（探测链返回 None）→ 不提醒。

    ⚠ installed=None 的语义是「运行时自动探测」而非「没有」——本机装有 WPS 时
    直接调它会真探到版本。故必须 monkeypatch 探测函数本身（行为注入）。"""
    monkeypatch.setattr(wps_registry, "detect_installed_version", lambda: None)
    detected, _, ok, msg = wps_registry.check_upgrade_warning(
        installed=None, log=lambda m: None)
    assert ok is True and detected is None and msg == ""


def test_check_pdf_upgrade_warning_cross_gen_warns():
    """PDF 导出特征自检与窗口特征同语义：异代次必须告警（P1-6 的行为钉）。"""
    emitted: list[str] = []
    detected, expected, ok, msg = wps_registry.check_pdf_upgrade_warning(
        installed="13.1.0.1", log=emitted.append)
    assert ok is False and detected == "13.1.0.1"
    assert emitted and "PDF" in emitted[0]


def test_detect_installed_version_dir_hit(monkeypatch):
    """回退链①：%LOCALAPPDATA% 版本目录命中 → 直接采用，不碰注册表。"""
    monkeypatch.setattr(wps_registry, "_list_version_dirs", lambda: ["11.8.2.3"])
    touched = []
    monkeypatch.setattr(wps_registry, "_registry_version",
                        lambda: touched.append(1) or None)
    assert wps_registry.detect_installed_version() == "11.8.2.3"
    assert not touched, "目录命中后不得再走注册表探测"


def test_detect_installed_version_falls_back_to_registry(monkeypatch):
    """回退链②：目录探测空 → 注册表探测命中。"""
    monkeypatch.setattr(wps_registry, "_list_version_dirs", lambda: [])
    monkeypatch.setattr(wps_registry, "_registry_version", lambda: "12.1.0.28000")
    assert wps_registry.detect_installed_version() == "12.1.0.28000"


def test_detect_installed_version_all_fail_returns_none(monkeypatch):
    """回退链终点：两级探测全空/全炸 → None（只告警语义，绝不抛）。"""
    def _boom():
        raise OSError("no reg")
    monkeypatch.setattr(wps_registry, "_list_version_dirs", _boom)
    monkeypatch.setattr(wps_registry, "_registry_version", _boom)
    assert wps_registry.detect_installed_version() is None


# --------------------------------------------------------------------------- #
# §129 轮 N14：WPS 占用探针「单一真值源 + 不背 COM」的行为钉
#
# 背景（台账 §1.5 N14）：探针原写 `from monitor_tool.wps.wps_registry import
# WPS_IMAGE_NAMES`，但那个名字只是 wps_registry 里 **profile 字典的一个键**、
# 模块级**并不存在** ⇒ 第一级 import 每次都 ImportError ⇒ 真正生效的一直是被
# 称作「兜底」的第二级 `wps_automation` ⇒ 仅仅**导入**探针就把 wps_window /
# win32api / win32process 背了进来，与它自己注释里那句「只读一张清单，不背 COM
# 依赖」**相反**；而三级兜底链把这条恒失败洗成了「一切正常」（失败得越彻底越像
# 没事）。⇒ 改为字典取值（公开 accessor `get_features()`）+ 删掉兜底。
#
# 为什么断言长这样（铁律 3 / ADR-6：判据**行为化**，不读源码文本做字面断言）：
#   · 「清单 == 注册表 profile 值」钉单一真值源 —— 另抄一份、或 accessor 断链
#     取回空清单，两种形态都判红；对账基准**绕过 accessor** 直接按
#     `KNOWN_PROFILES[DEFAULT_PROFILE]` 取键（两种取法互为对照，不自证）；
#   · 「导入足迹」必须在**干净子进程**里量：本套件自己的 `reg` fixture 就 import
#     了 wps_automation / wps_window ⇒ 在本进程查 `sys.modules` 只会**恒红**，
#     什么也量不到（这条正是"改前必红、改后转绿"的那条）；
#   · fail-closed 用**注入空清单**验 —— 改前清单恒非空，这条根本无从写出。
#
# 变异实证（logs/_s129_mutate_n14.py）：把 accessor 换回
#   `from monitor_tool.wps.wps_registry import WPS_IMAGE_NAMES` ⇒ 下面 1/2/3/4 全红。
# --------------------------------------------------------------------------- #
_PROBE_REL = os.path.join("tools", "_verify_wps_idle.py")
_PROBE_PATH = os.path.join(_ROOT, _PROBE_REL)


@pytest.fixture(scope="module")
def probe():
    """以**文件路径**载入探针本体（tools/ 不在包路径里，只能 spec 载入）。"""
    import importlib.util

    assert os.path.isfile(_PROBE_PATH), "探针文件不在位：%s" % _PROBE_REL
    spec = importlib.util.spec_from_file_location("_vwi_under_test", _PROBE_PATH)
    assert spec is not None and spec.loader is not None, "探针 spec 构造失败"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _registry_image_names():
    """对账基准：**绕过** accessor，直接按 `KNOWN_PROFILES[DEFAULT_PROFILE]` 取键。"""
    return tuple(wps_registry.KNOWN_PROFILES[
        wps_registry.DEFAULT_PROFILE]["WPS_IMAGE_NAMES"])


def test_probe_names_equal_registry_profile_value(probe):
    """探针清单必须**逐字等于**注册表默认 profile 的键值（单一真值源）。"""
    assert probe._LOAD_ERROR == "", (
        "探针取真值源失败：%s —— 清单将为空 ⇒ 会被判成「WPS 空闲」" % probe._LOAD_ERROR)
    assert tuple(probe.WPS_IMAGE_NAMES) == _registry_image_names(), (
        "探针清单 != 注册表 profile 值（探针 %d 个 / 注册表 %d 个）"
        % (len(probe.WPS_IMAGE_NAMES), len(_registry_image_names())))
    assert probe.WPS_IMAGE_NAMES, "探针清单为空（fail-closed 会判红，但这里要指名根因）"


def test_probe_import_footprint_loads_no_com_modules(probe):
    """干净子进程里**只导入**探针 ⇒ 不得出现 COM / 窗口子系统模块。

    探针的职责是「读一张清单再数进程」，不该为此背上 pywin32 / uiautomation；
    原三级兜底恒落到第二级，实测改前 loaded 五项（`wps_window`/`win32api`/
    `win32process`/…）⇒ 本断言改前必红。
    """
    loaded, names, err = probe.import_footprint()
    assert err == "", "子进程里探针 _LOAD_ERROR 非空：%s" % err
    assert loaded == (), "仅导入探针就加载了重依赖/转手模块：%s" % "、".join(loaded)
    assert names == tuple(sorted(_registry_image_names())), (
        "子进程里探针清单与注册表值不逐字相同（子进程 %d 个 / 注册表 %d 个）"
        % (len(names), len(_registry_image_names())))


def test_probe_check_now_fail_closed_when_list_empty(probe, monkeypatch):
    """清单为空（真值源断链）⇒ 判「探针出错」(1)，**绝不**静默判「空闲」(0)。

    这是 N14 的**消费者侧**风险面：`decide()` 在空清单下按定义返回 0（没命中），
    而真机 UAT 过去正是直接调 `decide(_running_image_names())` ⇒ 拿用户的工作簿
    去抢 COM。`check_now()` 把「探针自身不可用」单列成 rc=1，消费者只调它。
    """
    monkeypatch.setattr(probe, "WPS_IMAGE_NAMES", ())
    rc, why = probe.check_now()
    assert rc == 1, "清单为空却返回 %s —— 空清单被读成「WPS 空闲」= 假绿" % rc
    assert why, "判 1 时必须给出原因（不得只给个码）"
    assert probe.main([]) == 1, "main() 同口径：探针失效不得静默放行"


def test_probe_check_now_judges_busy_idle_and_probe_error(monkeypatch, probe):
    """`check_now()` 三态走**注入的进程清单 + 注入的可驱动性**（零真机依赖）：
    占用 2 / 空闲且可驱动 0 / 探针错 1。

    ⚠ 【§163 D 项】为什么这里必须同时注入 `com_checker`：探针现在回答**两问**，
    空闲那一支会去查 ProgID 注册表。本用例的契约是「零真机依赖」⇒ 不注入就会把
    "这台机此刻装没装 WPS"读进单元断言（在没装 WPS 的机器上必红 = 测试设计退化）。
    """
    def _boom():
        raise OSError("tasklist 枚举进程失败：注入")

    monkeypatch.setattr(probe, "_running_image_names", _boom)
    assert probe.check_now()[0] == 1, "枚举失败必须判 1（探针自身出错 ≠ 空闲）"
    monkeypatch.setattr(probe, "_running_image_names", lambda: ["et.exe"])
    assert probe.check_now()[0] == 2, "命中 WPS 映像名必须判 2（被占用）"
    monkeypatch.setattr(probe, "_running_image_names", lambda: ["notepad.exe"])
    assert probe.check_now(com_checker=lambda: (True, "注入：可解析"))[0] == 0, (
        "非 WPS 进程不得算占用，且可驱动时必须判 0")


def test_probe_idle_but_not_driveable_is_red_not_skip(monkeypatch, probe):
    """【§163 D 项 · 本轮要钉住的那一格】空闲但 ProgID 全解析不到 ⇒ **判 1**，
    且带 NOT_DRIVEABLE 前缀；而**占用**仍然是 2（环境条件不被可驱动性抢判）。

    为什么这条必须进主套件：CI 此前一直是「探针说空闲 ⇒ 放行 ⇒ 真机批次跑到启动阶段
    才报 `mode=com available=False`」——前置探针只问占用、不问身份，等于把
    A19 第三张脸留给最贵的一次试错。
    """
    monkeypatch.setattr(probe, "_running_image_names", lambda: ["notepad.exe"])
    rc, why = probe.check_now(com_checker=lambda: (False, "注入：候选全部缺失"))
    assert rc == 1, "空闲但驱动不了必须判 1（结构性跑不了 ≠ 这次不方便）；现在 rc=%s" % rc
    assert why.startswith(probe.NOT_DRIVEABLE_PREFIX), (
        "必须带 NOT_DRIVEABLE 前缀，CI 才能把它与「探针自己坏了」分开报：%r" % why)
    assert probe.WPS_IMAGE_NAMES, "前置：映像名清单为空会让判 1 的原因不是本用例要验的那条"

    # 占用优先：有人开着 WPS 时仍是 2（不许被可驱动性改成 1）
    monkeypatch.setattr(probe, "_running_image_names", lambda: ["wps.exe"])
    assert probe.check_now(com_checker=lambda: (False, "注入：候选全部缺失"))[0] == 2


def test_probe_com_registrable_four_injected_shapes(probe):
    """可驱动性通道的四格注入（全缺 / 命中一条 / 候选表为空 / 查询抛错）各自的预期。"""
    ids = ("Ket.Application", "ET.Application", "et.application")
    ok, why = probe.com_registrable(ids, resolver=lambda p: False)
    assert not ok, "候选全解析不到却判可驱动（假绿）"
    assert all(p in why for p in ids), "判不可驱动时必须点名每条候选：%r" % why
    assert probe.com_registrable(ids, resolver=lambda p: p == "ET.Application")[0], (
        "候选里有一条能解析就该判可驱动（生产是按候选顺序试的）")
    ok2, why2 = probe.com_registrable((), resolver=lambda p: True)
    assert not ok2 and "PROG_IDS" in why2, "候选表为空必须判不可判定并说明原因"
    def _raise(_p):
        raise OSError("注入：注册表读不了")
    ok3, why3 = probe.com_registrable(ids, resolver=_raise)
    assert not ok3 and "不可判定" in why3, "查询抛异常不得被读成「没注册」，要说不可判定"


def test_probe_selftest_channel_still_passes(capsys, probe):
    """探针自己的判别力自检（含 N14 两条契约）必须绿 —— 把这条钉进主套件。

    ⚠ 走 `main(["--selftest"])` 而不是直接调 `_selftest()`：顺带钉住「--selftest
    这个入口确实存在且被分发」。整段在本机 CI 上秒级（子进程 + 一次 PowerShell）。
    """
    rc = probe.main(["--selftest"])
    out = capsys.readouterr().out
    assert rc == 0, "--selftest 判红（末段输出：%r）" % out[-500:]
    assert "真值源对账" in out and "导入足迹" in out, (
        "N14 两条契约没有真的跑起来（输出里没有它们：%r）" % out[-400:])


# ------------------------------------------------------------------
# 判据补齐（§468）：两条探测**内部**（此前只被整体 monkeypatch 掉）
#
# 为什么必须补：`detect_installed_version()` 的两级回退在既有用例里是**整体替身**
# （`_list_version_dirs` / `_registry_version` 直接被打桩）⇒ 这两个函数内部一个判断
# 都没被测过。而它们的判错后果是**整条版本漂移告警失效**：探测恒 None ⇒
# "环境没有 WPS" ⇒ 升级自检静默不报（ADR-4 的价值归零）。
# ------------------------------------------------------------------
class _FakeKey:
    def __init__(self, values, subs):
        self.values = values
        self.subs = subs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeWinreg:
    """够用的 winreg 替身：一棵"卸载表"树（子项 = (名字, 值, 无)）。"""

    KEY_READ = 0x20019
    KEY_WOW64_64KEY = 0x0100
    KEY_WOW64_32KEY = 0x0200
    HKEY_CURRENT_USER = "HKCU"
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, entries):
        self.entries = entries          # [(subname, {value_name: value})]

    def _subs(self):
        return [(name, values, []) for name, values in self.entries]

    def OpenKey(self, key, sub, *args):        # noqa: N802 - 模拟 winreg API
        if key in (self.HKEY_CURRENT_USER, self.HKEY_LOCAL_MACHINE):
            if not sub.endswith("Uninstall"):
                raise OSError(2, "no such key")
            return _FakeKey({}, self._subs())
        for name, values, subs in key.subs:
            if name == sub:
                return _FakeKey(values, subs)
        raise OSError(2, "no such subkey")

    def QueryInfoKey(self, key):               # noqa: N802
        return (len(key.subs), 0, 0)

    def EnumKey(self, key, index):             # noqa: N802
        return key.subs[index][0]

    def QueryValueEx(self, key, name):         # noqa: N802
        if name in key.values:
            return (key.values[name], 1)
        raise OSError(2, "value missing")


def test_list_version_dirs_scans_existing_roots_only(monkeypatch, tmp_path):
    """版本目录扫描：只扫**存在**的候选根，只收版本形态的目录名，降序返回。

    ⚠ `if not os.path.isdir(root)` 去掉 `not` ⇒ 只去扫**不存在**的根（listdir 抛、
      被 suppress）⇒ 恒返回空 ⇒ 回退到注册表；而绿色版/精简安装常常没有卸载项
      ⇒ `detect_installed_version()` 变 None ⇒ 升级自检永远"检测不到本机版本"。
    ⚠ `if _VERSION_RE.match(name or "")` 的 `or` 写成 `and` ⇒ 名字一律变 "" ⇒ 同样恒空。
    """
    (tmp_path / "12.1.0.28488").mkdir()
    (tmp_path / "12.1.0.29000").mkdir()
    (tmp_path / "not-a-version").mkdir()
    monkeypatch.setattr(wps_registry, "_WPS_INSTALL_DIR_CANDIDATES",
                        [str(tmp_path / "不存在"), str(tmp_path)])
    assert wps_registry._list_version_dirs() == ["12.1.0.29000", "12.1.0.28488"]


def test_registry_version_reads_only_kingsoft_wps_entries(monkeypatch):
    """卸载表探测：只认 DisplayName 同时含 `Kingsoft` 与 `WPS` 且版本形态合法的项。

    ⚠ 三处判据各自的方向：
      · `winreg is None` 写反 ⇒ **有注册表时反而直接返回 None**（本机常态）；
      · `name = str(... or "")` / `ver = str(... or "")` 的 `or` 写成 `and` ⇒ 名字恒空
        ⇒ 永远匹配不到 WPS（探测恒 None）；
      · `"Kingsoft" in name` / `"WPS" in name` 写成 `not in`、或两个 `and` 写成 `or`
        ⇒ 把 Chrome 这类**非 WPS 条目**的版本收进来（取 max 后返回 120.0 之类）。
    """
    fake = _FakeWinreg([
        ("wps", {"DisplayName": "Kingsoft WPS Office", "DisplayVersion": "12.1.0.29000"}),
        # ⚠ 版本串必须是**三段式**：这样它才满足 `_VERSION_RE`，
        #   把"只靠版本形态就收进来"（`and`→`or`）的那条错法暴露出来。
        ("chrome", {"DisplayName": "Google Chrome", "DisplayVersion": "120.0.6099.109"}),
        ("wps_no_ver", {"DisplayName": "Kingsoft WPS Office (补丁)"}),
    ])
    monkeypatch.setattr(wps_registry, "winreg", fake)
    assert wps_registry._registry_version() == "12.1.0.29000"


def test_pdf_upgrade_same_series_is_not_a_warning(monkeypatch):
    """PDF 与窗口版本同代次时**不得**告警（否则是每次运行都报的假警报）。

    ⚠ `if (exp is None or ins is None or ins == exp)` 的 `or` 写成 `and` ⇒ 同代次时
      三项里只有第三项为真、前两项为假 ⇒ 整体假 ⇒ 走告警分支 ⇒ **每次运行都提醒
      "WPS 版本与特征清单不同代次"**，运维很快学会忽略它，真正的跨代次告警被埋掉。
    """
    msgs: list[str] = []
    detected, _expected, ok, msg = wps_registry.check_pdf_upgrade_warning(
        installed="12.1.0.29158", log=msgs.append)
    assert ok is True and msg == "", (detected, msg)
    assert msgs == [], "同代次不得告警"
