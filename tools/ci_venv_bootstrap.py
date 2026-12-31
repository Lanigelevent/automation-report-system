#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""CI「后端 venv 自举」步骤脚本（A-37 · WP-08：内联脚本下沉 tools/，一处实现四处复用）。

逐条等价于原 ci.yml 内联 bash：
  1. 基础解释器 = ``CI_PYTHON`` 环境变量（缺省内联默认）——不存在 ⇒ 打印 FATAL 并 **rc=2**；
  2. venv 不存在 ⇒ ``基础解释器 -m venv web/backend/.venv``（幂等）；
  3. 从 ``requirements.lock`` 读 ``pip==`` 版本（读不到 ⇒ rc=2，锁漂移不静默）；
  4. 有界重试 3 次 × 间隔 10s：``pip install --require-hashes -r requirements.lock`` 后
     ``pip install --upgrade pip==<锁版本>``；全败 ⇒ rc=1（响亮、不吞）；
  5. 导入校验 ``flask/pytest/mypy/openpyxl/win32com.client/PyInstaller/pip``（失败原样报红）。

用法（CI）：``python tools/ci_venv_bootstrap.py "$GITHUB_WORKSPACE/repo"``
"""
from __future__ import annotations

try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 控制台编码兜底，失败不影响主逻辑
    pass

import os
import re
import subprocess
import sys
import time

_DEFAULT_PYBASE = "<user>/AppData/Local/Python/pythoncore-3.14-64/python.exe"
_RE_PIP_PIN = re.compile(r"^pip==([^\s#]+)", re.IGNORECASE | re.MULTILINE)


def read_lock_pip_version(lock_path: str) -> str:
    """从 requirements.lock 读 pip 钉版版本；读不到返回空串（调用方判 rc=2）。"""
    try:
        with open(lock_path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return ""
    m = _RE_PIP_PIN.search(text)
    return m.group(1) if m else ""


def bootstrap(repo: str, base_python: str | None = None, *, sleep=time.sleep) -> int:
    """在 repo 内自举/校验 venv；返回退出码（0/1/2）。参数可注入（供自检）。"""
    venv = os.path.join(repo, "web", "backend", ".venv")
    pyexe = os.path.join(venv, "Scripts", "python.exe")
    pybase = base_python or os.environ.get("CI_PYTHON") or _DEFAULT_PYBASE
    if not os.path.exists(pybase):
        print("  [FATAL] 基础解释器不存在：%s（设 CI_PYTHON 覆盖）" % pybase)
        return 2
    if not os.path.exists(pyexe):
        r = subprocess.run([pybase, "-m", "venv", venv], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            print("  [FATAL] venv 创建失败：\n%s\n%s" % (r.stdout[-1500:], r.stderr[-800:]))
            return 1
    lock = os.path.join(repo, "requirements.lock")
    pip_ver = read_lock_pip_version(lock)
    if not pip_ver:
        print("从 requirements.lock 读不到 pip 版本（锁漂移）", file=sys.stderr)
        return 2
    ok = False
    last_err = ""
    for attempt in (1, 2, 3):
        r1 = subprocess.run([pyexe, "-m", "pip", "install", "--disable-pip-version-check",
                             "-q", "--require-hashes", "-r", lock], capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
        if r1.returncode == 0:
            r2 = subprocess.run([pyexe, "-m", "pip", "install", "--disable-pip-version-check",
                                 "-q", "--upgrade", "pip==%s" % pip_ver],
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r2.returncode == 0:
                ok = True
                break
            last_err = (r2.stdout or "") + (r2.stderr or "")
        else:
            last_err = (r1.stdout or "") + (r1.stderr or "")
        print("::warning::依赖安装第 %d/3 次失败（pypi 索引抖动？），10s 后重试" % attempt)
        if attempt < 3:
            sleep(10)
    if not ok:
        if last_err:
            print(last_err[-2000:])
        print("::error::依赖安装连续 3 次失败（pypi 索引不可用）")
        return 1
    r3 = subprocess.run(
        [pyexe, "-c", "import flask, pytest, mypy, openpyxl, win32com.client, PyInstaller; "
                      "import pip; print('venv 自举校验通过')"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(r3.stdout, end="")
    if r3.returncode != 0:
        print(r3.stderr, file=sys.stderr)
        return 1
    return 0


def _selftest() -> int:
    """判别力自检：基础解释器缺失必 rc=2；lock 缺 pip 钉版必 rc=2（纯内存合成树）。"""
    import tempfile

    bad = []
    with tempfile.TemporaryDirectory(prefix="ci_boot_self_") as tmp:
        rc = bootstrap(tmp, base_python=os.path.join(tmp, "不存在.exe"))
        if rc != 2:
            bad.append("基础解释器缺失应为 2，实得 %r" % rc)
        rc = bootstrap(tmp, base_python=sys.executable)
        if rc != 2:
            bad.append("lock 缺 pip 钉版应为 2，实得 %r" % rc)
        with open(os.path.join(tmp, "requirements.lock"), "w", encoding="utf-8") as fh:
            fh.write("# lock\npip==9.9.9\n")
        if read_lock_pip_version(os.path.join(tmp, "requirements.lock")) != "9.9.9":
            bad.append("lock pip 版本解析错误")
    if bad:
        for b in bad:
            print("  FAIL", b)
        print("ci_venv_bootstrap selftest FAIL")
        return 1
    print("ci_venv_bootstrap selftest PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    """命令行入口：第一个位置参数是仓库根；``--selftest`` 只跑自检。"""
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--selftest"]:
        return _selftest()
    if len(args) != 1:
        print("用法：python tools/ci_venv_bootstrap.py <repo_dir> | --selftest")
        return 2
    return bootstrap(args[0])


if __name__ == "__main__":
    raise SystemExit(main())
