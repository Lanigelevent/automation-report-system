# -*- coding: utf-8 -*-
"""依赖钉版一致性守卫：**声明的版本** vs **实际生效的版本**。

背景（2026-10-17 全面审查轮 P0-5 复盘）
------------------------------------------------------------------------------
`requirements.txt` / `requirements-dev.txt` 全部 `==` 钉版（项目策略：
"构建环境确定性优先于补丁灵活性"）。但**钉版文件存在 ≠ 环境符合钉版**：

  · `web/backend/.venv` 以 ``--system-site-packages`` 创建，
    `openpyxl` / `pywin32` / `PyInstaller` 等实际由**系统 Python** 提供
    （见 `web/backend/requirements.txt` 头注释）；
  · 系统包被升级/降级时，`pip install -r` 对已满足的包报 "already satisfied"
    而**不动 venv**；于是门禁跑在**没被声明过**的版本上，却依然全绿。
  · `openpyxl` 尤其敏感：`read_only` / `<dimension>` / 公式求值语义都会随版本变，
    而本项目有一条"`data_only=True` 会让随机参数静默不写"的踩坑史 ——
    这类缺陷的表现是"换台机器/换天就不一样"。

⚠ **为什么不直接把 venv 隔离**（2026-10-17 结论修正）
------------------------------------------------------------------------------
隔离 venv 需要把 pywin32 装进 venv 并执行 ``pywin32_postinstall -install``
（注册 pywintypes DLL，通常需管理员）。而本项目的 COM 自动化强依赖**系统已注册**
的那一份；在 venv 里再装一份会让 COM 从"能用"变成"看运气"。
⇒ ``--system-site-packages`` 是**有意的取舍**，不是疏忽。
本守卫因此只做**一致性核对**，不改变环境形态。

判据
------------------------------------------------------------------------------
1. 两份清单里的每个 ``name==version`` 都必须能在当前解释器里解析到，且版本相等；
2. 清单里声明的包**不得**在环境中缺席（缺席 = 新机直接跑不起来）；
3. 反向不检查（环境里有清单外的包是允许的：系统继承噪音，见根 requirements
   头注释"playwright/numpy/PySide6 等为系统继承噪音，不属于本项目契约"）。

运行： py -3 tools/_verify_deps_pinned.py [--selftest]
退出码：0 全部一致 / 1 有漂移或不一致 / 2 清单读不到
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
import os
import re
import sys
from importlib import metadata

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQUIREMENT_FILES = ("requirements.txt", "requirements-dev.txt")

# name==version（允许行尾注释；跳过注释行、-r/-e/选项行、空行）
_RE_PIN = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s#;]+)")


def _norm(name: str) -> str:
    """PEP 503 名字规范化：Flask / flask / typing_extensions / typing-extensions 同名。"""
    return re.sub(r"[-_.]+", "-", name).strip().lower()


def parse_pins(paths=REQUIREMENT_FILES) -> list[tuple[str, str, str]]:
    """返回 [(原始名, 规范化名, 声明版本)]。同一包在两份清单里重复时取首次声明。"""
    pins: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for rel in paths:
        path = os.path.join(_ROOT, rel)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                m = _RE_PIN.match(line)
                if not m:
                    continue
                raw, ver = m.group(1), m.group(2)
                key = _norm(raw)
                if key in seen:
                    continue
                seen.add(key)
                pins.append((raw, key, ver))
    return pins


def check(pins: list[tuple[str, str, str]]) -> list[str]:
    """逐条比对声明版本与实装版本。"""
    problems: list[str] = []
    for raw, key, want in pins:
        try:
            got = metadata.version(raw)
        except metadata.PackageNotFoundError:
            problems.append("未安装：%s（清单声明 %s）—— 新机/干净环境会直接缺包"
                            % (raw, want))
            continue
        # 版本号可能带本地标记（3.1.5+local），只比前段
        if got != want and not got.startswith(want + "+"):
            problems.append("%s 版本漂移：声明 %s，实装 %s" % (raw, want, got))
    return problems


def _selftest(pins: list[tuple[str, str, str]]) -> list[str]:
    """判别力自检：注入错误版本 / 不存在的包，必须判红；真实解析必须判绿。"""
    problems: list[str] = []
    if not pins:
        return ["判别力自检失败：清单里一条 `==` 都没解析到（正则或路径坏了）"]

    # ① 真实清单必须自洽（否则先修环境，别急着信守卫）
    real = check(pins)
    if real:
        problems.append("判别力自检失败：当前环境与清单已不一致：%s" % real[0])

    # ② 注入"版本写错" → 必须判红
    raw, _key, want = pins[0]
    mutated = [(raw, _key, "0.0.1")]
    if not check(mutated):
        problems.append("判别力自检失败：把 %s 声明改成 0.0.1 后**未**判红（断言恒真）" % raw)

    # ③ 注入"不存在的包" → 必须判红（守的是"缺席"，不只是"版本不符"）
    ghost = [("__definitely_not_installed_pkg__", "__x__", "1.0")]
    hits = check(ghost)
    if not hits or "未安装" not in hits[0]:
        problems.append("判别力自检失败：不存在的包未被判红（缺席分支失效）")

    # ④ 反向：允许本地版本标记（3.1.5+local 不应误报）
    if check([(raw, _key, want)]) and "+" not in want:
        problems.append("判别力自检失败：真实版本被误报")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="依赖钉版一致性守卫")
    ap.add_argument("--selftest", action="store_true",
                    help="判别力自检：注入错误版本/不存在的包，必须判红")
    args = ap.parse_args(argv)

    print("===== _verify_deps_pinned =====")
    pins = parse_pins()
    if not pins:
        print("  ✗ 两份清单里未解析到任何 `==` 声明 —— 路径或正则已失效")
        print("----- 结果：FAIL（清单读不到，守卫无从判定）-----")
        return 2
    print("  清单：%s（共 %d 条钉版）" % (" + ".join(REQUIREMENT_FILES), len(pins)))
    print("  解释器：%s" % sys.executable)

    problems = check(pins)
    for p in problems:
        print("  FAIL " + p)

    if args.selftest:
        sp = _selftest(pins)
        for p in sp:
            print("  FAIL " + p)
        if not sp:
            print("  判别力自检：错误版本 / 不存在的包 / 真实版本不误报，三类注入均符合预期 ✓")
        else:
            problems += sp

    if problems:
        print("----- 结果：FAIL（%d 项不一致）-----" % len(problems))
        return 1
    print("----- 结果：PASS（%d 条钉版声明与实装版本逐条一致）-----" % len(pins))
    return 0


if __name__ == "__main__":
    sys.exit(main())
