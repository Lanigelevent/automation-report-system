"""Authenticode 签名读回与校验判据（全仓**单一实现** · 2026-10-31 W1-2）。

为什么单独成模块
----------------
同一个问题在两处被问：
  · 构建机（``tools/sign_dist.py``）：签完的文件签名人是谁、结构对不对；
  · 客户机（``web/backend/app/updates_download.py``）：下载到的更新包是不是
    **我们那个签名人**签的。
两处各写一份 PowerShell 读回 ⇒ 一处改字段名、另一处静默读空 ⇒ 校验退化成
「有没有签名」甚至「恒过」。本仓在「同一语义两处实现」上栽过多次，故把
**读回**（``read_signature``）与**判据**（``evaluate_signature``）放在同一处，
``sign_dist`` 与更新侧都只调用本模块。

为什么客户机用 PowerShell 而不是 signtool
-----------------------------------------
signtool 只在 Windows SDK 里（构建机才有）；``Get-AuthenticodeSignature`` 是
Windows 自带，能同时给出签名结构与**本机信任链**结果（``Status``）。

已知边界（如实登记）
--------------------
* ``Status`` 取决于**本机是否已安装签发根证书**（内部 CA 方案见
  ``docs/签名与根证书部署.md``）：未装根 ⇒ ``UnknownError`` ⇒ 本模块判
  **不通过**。这是刻意的 fail-closed —— 信任锚不在，就没有「签名人可信」这回事。
* 本模块只回答「签名结构与信任状态」；文件**内容**完整性由调用方的 SHA256
  判据负责（两条判据互补，缺一不装）。
* 需要 Windows + PowerShell。取不到结果一律返回 ``None`` / 判不通过，**不得**
  当成「没有签名」以外的任何结论。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any

#: 路径经环境变量传入，避免把文件名拼进 PowerShell 命令行（引号注入）。
#: 名称沿用 ``sign_dist`` 的既有契约（构建机日志/排障文档按它查）。
CHECK_PATH_ENV = "MONITOR_SIGN_CHECK_PATH"


def _system32_exe(name: str) -> str:
    """系统目录下可执行文件的绝对路径（SEC-03）。

    裸命令名交给 ``subprocess`` 时由 PATH **和当前目录**解析（Windows 搜索顺序含当前
    目录）⇒ 从可写目录启动程序时，目录内同名 exe 可被劫持 ⇒ 可伪造更新验签结果。
    一律走 ``%SystemRoot%\\System32\\`` 绝对路径。

    ⚠ ``powershell.exe`` 不在 ``System32`` 根目录，而在 ``System32\\WindowsPowerShell\\v1.0\\``。
    """
    root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    if name.lower() == "powershell.exe":
        return os.path.join(root, "System32", "WindowsPowerShell", "v1.0", name)
    return os.path.join(root, "System32", name)

#: Authenticode 结构读回。输出 UTF-8 JSON 供解析。
PS_READ = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
    "$s = Get-AuthenticodeSignature -LiteralPath $env:" + CHECK_PATH_ENV + "; "
    "@{Present=($null -ne $s.SignerCertificate); "
    "Subject=if ($s.SignerCertificate) { $s.SignerCertificate.Subject } else { '' }; "
    "Thumbprint=if ($s.SignerCertificate) { $s.SignerCertificate.Thumbprint } else { '' }; "
    "Status=[string]$s.Status} | ConvertTo-Json -Compress"
)


def normalize_thumbprint(value: str) -> str:
    """指纹归一化：去空白/冒号/连字符、转大写（用户抄来的形态千奇百怪）。"""
    return re.sub(r"[^0-9A-Fa-f]", "", value or "").upper()


def read_signature(path: str, *, timeout: float = 60.0) -> dict[str, Any] | None:
    """读回 Authenticode 结构信息（PowerShell）；读不到返回 ``None``。

    ``None`` 与「没签名」是两件事：前者是**无法判定**（PowerShell 不可用 /
    超时 / 输出不是 JSON），调用方必须按失败处理，不得当成「没有签名」或「通过」。
    超时会杀掉子进程（``subprocess.run`` 的既有语义），不会把退出流程挂死。
    """
    env = {**os.environ, CHECK_PATH_ENV: os.path.abspath(path)}
    try:
        cp = subprocess.run(
            [_system32_exe("powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", PS_READ],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", env=env,
            timeout=timeout, check=False,
            # 交付形态是窗口化 exe：子进程默认会闪一个控制台窗口。
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = (cp.stdout or "").strip()
    if cp.returncode != 0 or not out.startswith("{"):
        return None
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def evaluate_signature(info: dict[str, Any] | None,
                       expected_thumbprint: str) -> tuple[bool, str]:
    """按**固定策略**判定一份读回结果是否可用于安装（fail-closed）。

    通过需要同时满足三条：
      ① 有签名（``Present``）；
      ② 本机信任链判定为 ``Valid``（未装根证书 ⇒ ``UnknownError`` ⇒ 不通过）；
      ③ 签名人指纹等于**本地配置的**预期指纹（空配置 = 无法核对 ⇒ 不通过）。

    指纹必须由调用方从**本地信任锚**（环境变量）给出，不能取自被校验文件旁的
    清单 —— 否则「清单说它是谁」就变成了「它就是谁」。
    """
    if info is None:
        return False, "无法读取数字签名信息（PowerShell 不可用或输出无法解析）"
    if not info.get("Present"):
        return False, "文件没有数字签名"
    status = str(info.get("Status") or "")
    if status != "Valid":
        return False, ("签名链不受信任（Status=%s）—— 请确认内部 CA 根证书已安装；"
                       "未受信的签名不得用于安装" % (status or "未知"))
    expected = normalize_thumbprint(expected_thumbprint)
    if not expected:
        return False, "未配置预期的签名指纹（无法核对签名人 ⇒ 拒绝安装）"
    actual = normalize_thumbprint(str(info.get("Thumbprint") or ""))
    if actual != expected:
        return False, "签名指纹不符：期望 %s，实际 %s" % (expected, actual or "（空）")
    return True, "签名有效且指纹匹配"


__all__ = ["CHECK_PATH_ENV", "PS_READ", "evaluate_signature",
           "normalize_thumbprint", "read_signature"]
