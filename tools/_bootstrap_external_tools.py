# -*- coding: utf-8 -*-
"""外部安全工具的**可重建自举**（§372 · 修 §371 查出的"目录曾经在过"病根）。

为什么需要
----------
§362 把 gitleaks / osv-scanner 下到 `tools/bin/` 就写进手册，但那是**未入库且未被忽略**的
会话态目录：一次 untracked 清理就消失；代理端口 3608 也是会话态（现取 env 才是 6337）。
本模块把"临时目录"变成**随时可重建、可校验**的资产：

* 版本、URL、镜像与 sha256 单一源在 `tools/external_tools.json`（入库）；
* 下载走**当前 env 的 HTTPS_PROXY**（绝不传 `--proxy` 覆盖）；
* 先验**下载字节**哈希，再验**落盘目标**哈希，两者不符即拒绝安装（fail-closed）；
* 原子写盘（临时文件 + `os.replace`），中途失败不留下半成品；
* 缺工具 / 哈希不符一律**显式报告**，消费方按 SKIP 处理 —— 绝不把"没扫"算成"扫过且干净"。

用法::

    py -3 tools/_bootstrap_external_tools.py --check          # 现取状态
    py -3 tools/_bootstrap_external_tools.py --apply           # 缺失才下载
    py -3 tools/_bootstrap_external_tools.py --apply --only gitleaks
    py -3 tools/_bootstrap_external_tools.py --selftest        # 合成字节跑真链路
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_REL = Path("tools") / "external_tools.json"
TARGET_REL = Path("tools") / "bin"
Fetch = Callable[[str], bytes]


def _sha(data: bytes) -> str:
    """字节级 sha256（校验的是真实下载字节，不是文件名或 HTTP 状态）。"""
    return hashlib.sha256(data).hexdigest()


def load_manifest(path: str | Path | None = None) -> dict[str, Any]:
    """读并校验清单；任何字段缺失 / schema 不符都抛，不让坏清单变成"全部就绪"。"""
    p = Path(path) if path else ROOT / MANIFEST_REL
    data = json.loads(p.read_text(encoding="utf-8"))
    if data.get("schema") != 1 or not isinstance(data.get("tools"), dict):
        raise ValueError("清单 schema 不对或 tools 不是对象：%s" % p)
    for name, cfg in data["tools"].items():
        for key in ("version", "url", "kind", "target", "sha256", "target_sha256"):
            if not cfg.get(key):
                raise ValueError("清单项 %s 缺字段 %s" % (name, key))
        for key in ("sha256", "target_sha256"):
            if len(str(cfg[key])) != 64:
                raise ValueError("清单项 %s 的 %s 不是 64 位 sha256" % (name, key))
    return data


def bin_dir(path: str | Path | None = None) -> Path:
    """工具落盘目录（可被自检替换成临时目录，不碰真实 tools/bin）。"""
    return Path(path) if path else ROOT / TARGET_REL


def status(name: str, *, manifest: dict[str, Any] | None = None,
           directory: str | Path | None = None) -> dict[str, str]:
    """现取一个工具的状态：READY / MISSING / HASH_MISMATCH。"""
    cfg = (manifest or load_manifest())["tools"][name]
    target = bin_dir(directory) / str(cfg["target"])
    if not target.is_file():
        return {"state": "MISSING", "path": str(target),
                "reason": "工具不在场，未核查（不是通过）；用 --apply 重建"}
    got = _sha(target.read_bytes())
    if got != cfg["target_sha256"]:
        return {"state": "HASH_MISMATCH", "path": str(target),
                "reason": "落盘 sha256=%s … 期望 %s … ⇒ 文件被换过，拒绝使用"
                          % (got[:12], str(cfg["target_sha256"])[:12])}
    return {"state": "READY", "path": str(target),
            "reason": "版本 %s，sha256 与清单一致" % cfg["version"]}


def _fetch(url: str) -> bytes:
    """走**环境自带**代理下载（不传 --proxy）；调用方会依次试官方 URL 与镜像。

    只允许 https + 具名主机：清单是入库的，但清单若被改坏也不能变成 `file://`
    任意本地文件读取（bandit B310 的实义，不是形式合规）。
    """
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("自举只接受 https + 具名主机，拒绝 %r" % url)
    # nosec B310：上面已显式限定 scheme=https 且 netloc 非空；入口 URL 来自入库清单，
    # 不接受任何用户输入，故不存在 file:// 任意读风险。
    with urllib.request.urlopen(url, timeout=120) as resp:  # nosec B310
        return resp.read()


def _extract(cfg: dict[str, Any], payload: bytes) -> bytes:
    """按 kind 取目标可执行字节（zip 取 entry，raw 原样）。"""
    if cfg["kind"] == "raw":
        return payload
    if cfg["kind"] != "zip":
        raise ValueError("不支持的 kind：%r" % cfg["kind"])
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        entry = str(cfg.get("entry") or cfg["target"])
        names = zf.namelist()
        if entry not in names:
            raise ValueError("zip 内没有 %s（实际有 %s）" % (entry, names[:5]))
        return zf.read(entry)


def ensure(name: str, *, manifest: dict[str, Any] | None = None,
           directory: str | Path | None = None,
           fetch: Fetch | None = None) -> dict[str, str]:
    """缺失或哈希不符时重建并复验；返回 ``status`` 同形字典（永不返回假 READY）。"""
    current = status(name, manifest=manifest, directory=directory)
    if current["state"] == "READY":
        return current
    man = manifest or load_manifest()
    cfg = man["tools"][name]
    download = fetch or _fetch
    urls = [str(cfg["url"])] + [m.format(url=cfg["url"]) for m in cfg.get("mirrors", [])]
    errors: list[str] = []
    payload = b""
    for url in urls:
        try:
            payload = download(url)
        except Exception as exc:  # noqa: BLE001 - 镜像逐个试，最后统一报
            errors.append("%s: %s %s" % (url[:60], type(exc).__name__, str(exc)[:90]))
            continue
        if _sha(payload) == cfg["sha256"]:
            break
        errors.append("%s: 下载字节 sha256 与清单不符" % url[:60])
        payload = b""
    if not payload:
        return {"state": "MISSING", "path": current["path"],
                "reason": "所有来源都失败/哈希不符：" + "；".join(errors[:3])}
    try:
        target_bytes = _extract(cfg, payload)
    except Exception as exc:  # noqa: BLE001
        return {"state": "MISSING", "path": current["path"],
                "reason": "解包失败：%r" % exc}
    if _sha(target_bytes) != cfg["target_sha256"]:
        return {"state": "MISSING", "path": current["path"],
                "reason": "目标字节 sha256 与清单不符（拒绝落盘）"}
    dest = bin_dir(directory)
    # target 可含子目录（§373 的 OSV DB 落在 osv-scalibr/PyPI/all.zip）：
    # 必须建到 final 的父级，否则 tmp.write_bytes 会因父目录不存在而失败。
    final = dest / str(cfg["target"])
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = final.with_name(final.name + ".part")
    tmp.write_bytes(target_bytes)
    os.replace(tmp, final)
    return status(name, manifest=manifest, directory=directory)


def selftest() -> list[str]:
    """合成清单 + 合成字节跑真链路：READY / MISSING / HASH_MISMATCH / 镜像回退。"""
    bad: list[str] = []
    payload = b"FAKE-BINARY-FOR-SELFTEST"
    digest = _sha(payload)
    manifest = {"schema": 1, "tools": {"probe": {
        "version": "test", "url": "https://invalid.example/probe.bin",
        "mirrors": ["https://mirror.example/{url}"], "kind": "raw",
        "target": "probe.exe", "sha256": digest, "target_sha256": digest}}}
    with tempfile.TemporaryDirectory(prefix="bootstrap_tools_") as td:
        d = Path(td)
        st = status("probe", manifest=manifest, directory=d)
        if st["state"] != "MISSING":
            bad.append("空目录应报 MISSING，实际 %r" % st)
        calls: list[str] = []

        def _fake(url: str) -> bytes:
            calls.append(url)
            if url.startswith("https://invalid.example"):
                raise OSError("官方源不可用（合成）")
            return payload

        got = ensure("probe", manifest=manifest, directory=d, fetch=_fake)
        if got["state"] != "READY":
            bad.append("镜像回退后应 READY，实际 %r" % got)
        if len(calls) != 2 or "mirror.example" not in calls[-1]:
            bad.append("没按顺序试官方→镜像：%r" % calls)
        landed = d / "probe.exe"
        if not landed.is_file():
            bad.append("镜像回退成功却没落盘")
        elif landed.read_bytes() != payload:
            bad.append("落盘字节与下载字节不一致")

        # 哈希不符 ⇒ 拒绝使用（改坏落盘文件）
        (d / "probe.exe").write_bytes(payload + b"TAMPERED")
        st2 = status("probe", manifest=manifest, directory=d)
        if st2["state"] != "HASH_MISMATCH":
            bad.append("篡改后应 HASH_MISMATCH，实际 %r" % st2)

        # 下载字节哈希不符 ⇒ 不落盘
        (d / "probe.exe").unlink()

        def _wrong(_url: str) -> bytes:
            return payload + b"WRONG"

        st3 = ensure("probe", manifest=manifest, directory=d, fetch=_wrong)
        if st3["state"] == "READY" or (d / "probe.exe").exists():
            bad.append("下载字节哈希不符却落盘/报 READY：%r" % st3)
    # zip 形态专测：目标字节相同、但**压缩包字节被改**（zip comment）⇒ 下载哈希闸必须拦住
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("probe.exe", payload)
    good_zip = buf.getvalue()
    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zf:
        zf.writestr("probe.exe", payload)
        zf.comment = b"tampered-archive"
    bad_zip = buf2.getvalue()
    if _sha(good_zip) == _sha(bad_zip):
        bad.append("合成 zip 与篡改 zip 哈希相同，样本无效")
    else:
        zmanifest = {"schema": 1, "tools": {"zprobe": {
            "version": "test", "url": "https://invalid.example/z.zip", "mirrors": [],
            "kind": "zip", "entry": "probe.exe", "target": "zprobe.exe",
            "sha256": _sha(good_zip), "target_sha256": digest}}}
        with tempfile.TemporaryDirectory(prefix="bootstrap_zip_") as td2:
            stz = ensure("zprobe", manifest=zmanifest, directory=td2,
                         fetch=lambda _url: bad_zip)
            if stz["state"] == "READY" or (Path(td2) / "zprobe.exe").exists():
                bad.append("压缩包字节被改但目标字节相同 ⇒ 下载哈希闸未拦住：%r" % stz)

    # 子目录 target（§373 OSV DB 落在 osv-scalibr/PyPI/all.zip）必须能落盘
    nested = {"schema": 1, "tools": {"dbprobe": {
        "version": "test", "url": "https://invalid.example/db.zip",
        "mirrors": [], "kind": "raw",
        "target": "osv-scalibr/PyPI/all.zip",
        "sha256": digest, "target_sha256": digest}}}
    with tempfile.TemporaryDirectory(prefix="bootstrap_nested_") as td3:
        stn = ensure("dbprobe", manifest=nested, directory=td3,
                     fetch=lambda _url: payload)
        landed = Path(td3) / "osv-scalibr" / "PyPI" / "all.zip"
        if stn["state"] != "READY" or not landed.is_file():
            bad.append("子目录 target 未正确落盘：state=%s exists=%s"
                       % (stn["state"], landed.is_file()))

    # 真清单结构必须可读（不联网）
    try:
        real = load_manifest()
        if not {"gitleaks", "osv-scanner"} <= set(real["tools"]):
            bad.append("真清单缺工具：%r" % sorted(real["tools"]))
    except Exception as exc:  # noqa: BLE001
        bad.append("真清单读不出：%r" % exc)
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="外部安全工具自举（现取代理 + 双重 sha256 校验）")
    ap.add_argument("--check", action="store_true", help="只报状态，不写盘")
    ap.add_argument("--apply", action="store_true", help="缺失/哈希不符时重建")
    ap.add_argument("--only", help="只处理指定工具名")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        problems = selftest()
        for p in problems:
            print("  FAIL " + p)
        print("----- 结果：%s -----" % ("FAIL" if problems else "PASS（合成字节判别力全过）"))
        return 1 if problems else 0
    if not args.check and not args.apply:
        print("需要 --check / --apply / --selftest 之一")
        return 2
    man = load_manifest()
    names = [args.only] if args.only else sorted(man["tools"])
    for n in names:
        if n not in man["tools"]:
            print("  FAIL 清单里没有工具 %r" % n)
            return 1
    states = []
    for n in names:
        if args.apply:
            st = ensure(n, manifest=man)
            print("  %-12s %-14s %s" % (n, st["state"], st["reason"]))
        else:
            st = status(n, manifest=man)
            print("  %-12s %-14s %s" % (n, st["state"], st["reason"]))
        states.append(st["state"])
    ready = all(s == "READY" for s in states)
    print("----- 结果：%s（%s）-----" % (
        "READY" if ready else "NOT-READY：未核查，不是通过", ", ".join("%s=%s" % (n, s)
        for n, s in zip(names, states))))
    return 0 if ready else 2


if __name__ == "__main__":
    raise SystemExit(main())
