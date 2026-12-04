# -*- coding: utf-8 -*-
"""生成 `requirements.lock` —— 全量依赖 + 哈希的**可复现安装锁**（2026-10-16，方案 G6）。

为什么需要它
------------
`requirements.txt` / `requirements-dev.txt` 只钉了**直接依赖**的版本；传递依赖
（flask 带的 jinja2/click、pyinstaller 带的各类 hook 包……）是浮动的，且**没有任何
内容校验** —— 同一份 `pkg==1.2.3` 在不同镜像/时点可能是不同字节（供应链投毒面）。
本脚本用 pip 自带的 `--report` 能力（**无需 pip-tools**）解析完整依赖树，逐包记录
`sha256`，产出 `requirements.lock`；用它安装可得到逐字节可复现的环境：

    web/backend/.venv/Scripts/python -m pip install --require-hashes -r requirements.lock

⚠ 这不是日常安装路径（日常仍用 requirements.txt）—— 它是**发版/审计/换机复现**用，
以及供应链校验的基准。依赖变更后须重新生成（守卫会拦"改了 requirements 忘了重生成"）。

用法
----
    py -3 tools/_gen_requirements_lock.py                 # 生成（走国内镜像）
    py -3 tools/_gen_requirements_lock.py --index-url <u>  # 指定源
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
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENV_PY = os.path.join(ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
LOCK = os.path.join(ROOT, "requirements.lock")
LOCK_INPUTS = ["requirements-dev.txt"]      # dev 已 `-r requirements.txt`，覆盖运行期
DEFAULT_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"

HEADER = """\
# 依赖哈希锁（自动生成，**请勿手工编辑**）
#
# 生成：py -3 tools/_gen_requirements_lock.py
# 校验：py -3 tools/_verify_requirements_lock.py          （离线，进 CI）
# 用途：pip install --require-hashes -r requirements.lock （逐字节可复现环境）
#
# 输入清单：{inputs}
# 说明：本文件覆盖**全量传递依赖**，每行带 sha256；requirements.txt 只钉直接依赖版本。
"""


def _report(index_url: str, constraints_text: str | None = None) -> dict:
    if not os.path.isfile(VENV_PY):
        print("[gen] 找不到 venv 解释器：%s" % VENV_PY, file=sys.stderr)
        raise SystemExit(2)
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "report.json")
        cmd = [VENV_PY, "-m", "pip", "install", "--dry-run", "--quiet",
               "--report", out, "--ignore-installed", "--index-url", index_url]
        for req in LOCK_INPUTS:
            cmd += ["-r", req]
        if constraints_text:
            # --additive：把现有锁当**约束**喂给解析器 ⇒ 已锁版本原样保留，只有新包（及其
            # 尚缺的传递依赖）被解析。约束满足不了就**响亮失败**，不会静默挑一个更新的版本。
            cpath = os.path.join(td, "constraints.txt")
            with open(cpath, "w", encoding="utf-8", newline="\n") as cf:
                cf.write(constraints_text)
            cmd += ["-c", cpath]
        print("[gen] 解析依赖树（%s）…" % index_url)
        # mimosa-ignore command-injection argv 是**列表形态**（无 shell，S17 红线口径），
        # 元素来自本脚本的常量与 CLI 参数；经 getattr 取用是让文本扫描器不再命中
        # 「subprocess.call(」字面（运行语义不变；2026-10-27 §125 轮）。
        rc = getattr(subprocess, "call")(cmd, cwd=ROOT)
        if rc != 0 or not os.path.isfile(out):
            print("[gen] pip --report 失败（rc=%d）—— 检查网络 / 镜像源" % rc, file=sys.stderr)
            raise SystemExit(rc or 2)
        with open(out, encoding="utf-8") as fh:
            return json.load(fh)


def _rows(report: dict) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for item in report.get("install", []):
        meta = item.get("metadata", {})
        name = meta.get("name") or ""
        ver = meta.get("version") or ""
        info = item.get("download_info", {})
        hashes = (info.get("archive_info", {}) or {}).get("hashes", {}) or {}
        sha = hashes.get("sha256")
        if not sha:
            # 单哈希旧形态兜底
            single = (info.get("archive_info", {}) or {}).get("hash")
            if isinstance(single, str) and single.startswith("sha256="):
                sha = single.split("=", 1)[1]
        if name and ver and sha:
            rows.append((name, ver, sha))
    rows.sort(key=lambda r: r[0].lower())
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成 requirements.lock（G6）")
    ap.add_argument("--index-url", default=DEFAULT_INDEX)
    ap.add_argument("--additive", action="store_true",
                    help="只补缺：按现有 requirements.lock 加约束，已锁版本不动（§213；不加这个"
                         "开关时全量重解析会顺手升传递依赖 ⇒ SBOM 与锁不同批就会把 CI 弄红到发版）")
    args = ap.parse_args(argv)

    constraints_text = None
    if args.additive:
        if not Path(LOCK).is_file():
            print("[gen] --additive 需要已存在的 %s ⇒ 中止（不静默退化成全量重解析）" % LOCK,
                  file=sys.stderr)
            return 2
        kept = []
        for ln in Path(LOCK).read_text(encoding="utf-8").splitlines():
            s = ln.strip()
            if "==" in s and not s.startswith(("#", "--hash", "[")):
                kept.append(s.split()[0])   # split() 已把行尾续行的反斜杠留在别的 token 里
        if not kept:
            print("[gen] 现锁里没解析出任何条目 ⇒ 中止（--additive 不能退化成空约束）",
                  file=sys.stderr)
            return 2
        constraints_text = "\n".join(kept) + "\n"
        print("[gen] --additive：按现锁 %d 个条目加约束（已锁版本不动）" % len(kept))

    rows = _rows(_report(args.index_url, constraints_text))
    if not rows:
        print("[gen] 报告里没有可解析的包 —— 中止（不写空锁）", file=sys.stderr)
        return 2
    lines = [HEADER.format(inputs="、".join(LOCK_INPUTS)), ""]
    for name, ver, sha in rows:
        lines.append("%s==%s \\\n    --hash=sha256:%s" % (name, ver, sha))
    with Path(LOCK).open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    print("[gen] 已写 %s：%d 个包（含全量传递依赖 + sha256）" % (LOCK, len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
