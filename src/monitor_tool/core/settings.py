"""GUI 设置持久化（load/save settings.json）。"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

# 2026-09-02（I4/ADR-2）：SETTINGS_PATH 原在 core.constants（且随 constants 连带
# import threading/os/utils.paths）。路径-运行态归消费方属地：settings.json 是本模块
# 的唯一读写对象，故 SETTINGS_PATH 迁入本模块定义（解析仍单源 utils/paths）。
from monitor_tool.utils.paths import _resolve_base_dir

# 偏好文件路径（= <项目根或 exe 目录>/config/settings.json）。模块级解析一次，
# 与冻结态（sys.frozen）在解释器启动即定的事实一致，不存在导入时序差异。
SETTINGS_PATH = os.path.join(_resolve_base_dir(), "config", "settings.json")

# 【2026-09-05 审查③🟡】偏好文件治理：
# ① PII 脱敏 —— last_* 存的是用户上次打开文件的**绝对路径**，Windows 下形如
#    ``C:\Users\ZCX\Desktop\汇总表.xlsm``，含用户名。settings.json 一旦随 bug 报告
#    外发 / 云同步即泄漏 PII。落盘前把用户目录折叠为 ``~``（读取时展开还原），
#    磁盘上的配置不再含用户名，且同机功能不变（exists 校验仍有效）。
# ② 配置版本 + 迁移钩子 —— 旧 settings.json 无版本字段，未来字段不兼容变更时会
#    静默误读。写入时钉死 config_version，加载时按版本迁移（当前无历史迁移）。
_HOME = os.path.expanduser("~")
_PII_KEYS = ("last_template", "last_daily", "last_pdf")
CONFIG_VERSION = 2

# 外观可取值的**受管清单**。与 `ui/theme.py` 的 `MODE_SYSTEM/LIGHT/DARK` 同源，
# 但 core 不能反向 import ui（ADR-3 依赖方向），故此处声明 + 由守卫用例断言二者一致
# （见 tests/test_gui_logic.py::test_appearance_values_single_source）。
APPEARANCE_VALUES = ("system", "light", "dark")
APPEARANCE_KEY = "ui_theme"


def _collapse_user(p: str) -> str:
    """绝对路径折叠为用户目录（PII 脱敏）。与 _expand_user 对称。

    ``C:\\Users\\ZCX\\Desktop\\汇总表.xlsm`` -> ``~/Desktop/汇总表.xlsm``；
    非用户目录（网络盘 / 其它盘）原样保留。"""
    if not p or not isinstance(p, str):
        return p
    try:
        rp = os.path.normcase(os.path.abspath(p))
        rh = os.path.normcase(os.path.abspath(_HOME))
        if rp == rh or rp.startswith(rh + os.sep):
            return "~" + p[len(_HOME):]
    except Exception as e:
        # 【2026-10-16 S110 · A 类】折叠失败 = **脱敏失效**：绝对路径（含
        # C:\Users\<用户名>）会原样写进 settings.json。该文件会随 bug 报告外发 /
        # 云同步（见本模块 PII 治理说明），静默失败等于无声泄漏机主账号名。
        # 失败极罕见（一律按原值返回，功能不坏），因此补一条落盘留痕即可。
        # ADR-3-lazy: 日志链留到真正需要时才挂上（与 save_settings 同口径）
        from monitor_tool.utils.log import _disk_log
        _disk_log(f"! [设置] 偏好路径脱敏失败（该路径将以未折叠形式落盘，含用户目录）："
                  f"{p!r} -> {type(e).__name__}: {e}\n")
    return p


def _expand_user(p: str) -> str:
    """读回时展开 ``~`` 为用户目录（与 _collapse_user 对称）。"""
    if not p or not isinstance(p, str) or not p.startswith("~"):
        return p
    try:
        return os.path.expanduser(p)
    except Exception:
        return p


def _migrate(d: dict[str, Any]) -> None:
    """配置向前迁移钩子。

    🔴 规矩（TODO #62 的根因）：**凡是外观 / 偏好类的键，新增或改语义时必须在这里
    按 `config_version` 加分支配对**，不许"读不到就当没设置过"。

    理由：这类静默降级的用户可见症状是"我明明选了暗色，重启又变回亮色了"，
    而程序没有任何提示、日志里也没有线索 —— 是最难被归因的一类问题。
    在钩子里显式声明一次，等于把"这个键存在、它取哪些值、旧值怎么处理"钉成事实。

    v1 → v2：把 `ui_theme` 纳入受管字段并做取值归一化。
      · 缺失 / 空  → 写入默认（跟随系统），而不是留空等着各处各自 fallback；
      · 非法值      → 归一为默认，并保留原值到 `ui_theme_bad_value` 留痕，
                     便于支持时回答"为什么我的偏好被改了"。
    **绝不删除用户数据**（只做归一与补充）。
    """
    ver = d.get("config_version")
    if not isinstance(ver, int):
        ver = 0

    if ver < 2:
        raw = d.get(APPEARANCE_KEY)
        if isinstance(raw, str) and raw.strip().lower() in APPEARANCE_VALUES:
            d[APPEARANCE_KEY] = raw.strip().lower()
        else:
            if raw not in (None, ""):
                # 留痕：原值是什么。用户能看到偏好被归一过，支持也能据此归因。
                d["ui_theme_bad_value"] = raw
            d[APPEARANCE_KEY] = APPEARANCE_VALUES[0]
        d["config_version"] = 2


def _backup_corrupt_settings() -> str | None:
    """把损坏的 settings.json 复制成 ``.corrupt`` 留档；成功返回备份路径。

    「无源文件」与「复制失败」都返回 None（本函数只 copy2、**从不删除**原文件，
    因此失败也不会加重损坏）。失败无需再抛：调用方紧接着的「读取偏好失败」
    告警已覆盖本次故障，此处只把结果显式返回给上层决定要不要另行留痕。
    """
    if not os.path.exists(SETTINGS_PATH):
        return None
    corrupt = SETTINGS_PATH + ".corrupt"
    try:
        shutil.copy2(SETTINGS_PATH, corrupt)
    except OSError:
        return None
    return corrupt


def load_settings() -> dict[str, Any]:
    """读取偏好（settings.json）；损坏/缺失返回 {}（不阻断主流程）。

    【审查第3轮】settings.json 损坏（如写盘中途断电产生截断 JSON）时旧实现静默返回 {}，
    用户的所有面板配置与历史路径凭空消失且无任何提示。改为告警一次并保留损坏文件备份，
    便于人工恢复。"""
    try:
        if os.path.exists(SETTINGS_PATH):
            with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                # PII 还原：落盘时是 ~ 折叠态，读回展开为绝对路径（功能不变）
                for k in _PII_KEYS:
                    if isinstance(data.get(k), str):
                        data[k] = _expand_user(data[k])
                if not isinstance(data.get("config_version"), int):
                    data["config_version"] = 0  # 旧文件无版本 → 视为 0，触发潜在迁移
                _migrate(data)
                return data
            print(f"! 偏好文件格式异常（非 dict），已按空配置启动：{SETTINGS_PATH}")
    except Exception as e:
        print(f"! 读取偏好失败（已按空配置启动）：{type(e).__name__} -> {e}")
        corrupt = _backup_corrupt_settings()
        if corrupt:
            print(f"! 已备份损坏的偏好文件到：{corrupt}")
        elif os.path.exists(SETTINGS_PATH):
            # 源文件还在却复制不出来 = 真故障。原文件虽未被改动（用户仍可手工取回），
            # 但此前**任何地方都没记下「备份没做成」** —— 事后无从判断当时留没留档。
            # ADR-3-lazy: 日志链留到真正需要时才挂上（与 save_settings 同口径）
            from monitor_tool.utils.log import _disk_log
            _disk_log(f"! [设置] 损坏偏好文件备份失败（原文件仍在 {SETTINGS_PATH}，"
                      f"请手工复制留档）\n")
    return {}

def save_settings(data: dict[str, Any]) -> None:
    """写入偏好；失败仅告警，不阻断主流程。

    【审查第3轮】旧实现静默吞异常，导致“用户以为设置已保存、重启后全部丢失”。
    改为：先写临时文件再原子替换，避免写盘中断产生截断文件；失败明确告警。

    【2026-09-02 UAT 场景A发现】全新用户（首次双击 exe）机器上没有 config/
    目录，旧实现直接 open(tmp) 必然 FileNotFoundError → 偏好**永远**无法
    持久化；且告警只 print()，双击启动的窗口程序没有可见控制台，用户完全
    无感。修复：写前补建目录；告警同时落盘到运行日志（_disk_log）。"""
    tmp = SETTINGS_PATH + ".tmp"
    try:
        d = os.path.dirname(SETTINGS_PATH)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        # PII 脱敏：写盘前把 last_* 绝对路径折叠为 ~（磁盘配置不含用户名）；
        # 钉死 config_version，供未来迁移。不改动调用方持有的 data。
        out = dict(data)
        for k in _PII_KEYS:
            if isinstance(out.get(k), str):
                out[k] = _collapse_user(out[k])
        out["config_version"] = CONFIG_VERSION
        # tmp 由 SETTINGS_PATH（模块常量）+ 固定后缀 ".tmp" 派生，非用户输入；
        # os.replace(tmp, SETTINGS_PATH) 仍吃字符串形态，故此处保留 str 语义。
        with Path(tmp).open("w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, SETTINGS_PATH)
    except Exception as e:
        msg = f"! 保存偏好失败（本次设置可能未持久化）：{type(e).__name__} -> {e}"
        print(msg)
        # print 在窗口化 exe 里不可达（console=False → sys.stdout is None），故这条
        # 「设置没存住」的告警必须同时落盘。_disk_log 自身吞写盘异常，故此处只需
        # 兜住「日志链本身 import 不了」这一种失败（唯一落盘口此时还不存在）。
        with contextlib.suppress(Exception):
            from monitor_tool.utils.log import _disk_log
            _disk_log(msg + "\n")
        # 半截临时文件清理：纯收尾，留给下一次 save_settings 开头的 os.remove 兜底。
        with contextlib.suppress(OSError):
            if os.path.exists(tmp):
                os.remove(tmp)

