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

形态（``kind``）
----------------
``raw`` 原样落盘；``zip`` 只取一个条目；``zip-tree`` 整包展开成**目录**并按「目录树摘要」复核
（§532 · WP-04b 的参照解析器 lxml wheel：多文件包，单个文件的 sha256 验不住）。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_REL = Path("tools") / "external_tools.json"
TARGET_REL = Path("tools") / "bin"
#: ``zip-tree`` 形态的解压上限：条目数与解压后总量（解压**前**按 zip 头声明的大小判）。
TREE_MAX_MEMBERS = 5000
TREE_MAX_BYTES = 200 * 1024 * 1024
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
        if cfg["kind"] not in ("raw", "zip", "zip-tree"):
            raise ValueError("清单项 %s 的 kind 不认识：%r" % (name, cfg["kind"]))
    return data


def bin_dir(path: str | Path | None = None) -> Path:
    """工具落盘目录（可被自检替换成临时目录，不碰真实 tools/bin）。"""
    return Path(path) if path else ROOT / TARGET_REL


def _tree_skip(rel: str) -> bool:
    """目录树摘要**忽略**字节码缓存：首次 import 会生成 ``__pycache__``，它不是清单内容。"""
    return "__pycache__" in rel.split("/") or rel.endswith((".pyc", ".pyo"))


def tree_digest(files: dict[str, bytes]) -> str:
    """目录树摘要：相对路径排序后逐项喂 ``路径\\0内容sha256\\n``（与磁盘上的排列无关）。"""
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(files[rel]).hexdigest().encode("ascii") + b"\n")
    return h.hexdigest()


def _unpack_tree(payload: bytes) -> dict[str, bytes]:
    """``zip-tree`` 解包：解压**前**逐条过闸，返回 ``{相对路径: 字节}``。

    挡的是「清单被改坏 / 镜像被换」时 zip 里的路径把文件写到目标目录之外（zip-slip）；
    下载字节的 sha256 已在调用方验过，这里是第二道。
    """
    files: dict[str, bytes] = {}
    total = 0
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        infos = zf.infolist()
        if len(infos) > TREE_MAX_MEMBERS:
            raise ValueError("zip 条目数 %d 超上限 %d" % (len(infos), TREE_MAX_MEMBERS))
        for info in infos:
            name = info.filename
            parts = name.rstrip("/").split("/")
            suspicious = (not name or name.startswith("/") or "\\" in name or ":" in name
                          or ".." in parts or any(p in ("", ".") for p in parts[:-1])
                          or any(ord(ch) < 32 for ch in name))
            if suspicious:
                raise ValueError("zip 条目名可疑（zip-slip）：%r" % name)
            if name.endswith("/"):
                continue                    # 目录条目：由文件路径自然带出
            if name in files:
                raise ValueError("zip 内重名条目：%r" % name)
            if info.file_size > TREE_MAX_BYTES or total + info.file_size > TREE_MAX_BYTES:
                raise ValueError("zip 解压后体积超上限：%r" % name)
            blob = zf.read(info)
            if len(blob) != info.file_size:
                raise ValueError("zip 条目实际大小与声明不符：%r" % name)
            total += len(blob)
            files[name] = blob
    if not files:
        raise ValueError("zip 里没有文件")
    return files


def _tree_on_disk(target: Path) -> dict[str, bytes]:
    """读回目录里的文件（跳过字节码缓存），供 ``status`` 算摘要。"""
    files: dict[str, bytes] = {}
    for p in target.rglob("*"):
        if p.is_file():
            rel = p.relative_to(target).as_posix()
            if not _tree_skip(rel):
                files[rel] = p.read_bytes()
    return files


def status(name: str, *, manifest: dict[str, Any] | None = None,
           directory: str | Path | None = None) -> dict[str, str]:
    """现取一个工具的状态：READY / MISSING / HASH_MISMATCH（``zip-tree`` 按目录树摘要）。"""
    cfg = (manifest or load_manifest())["tools"][name]
    target = bin_dir(directory) / str(cfg["target"])
    if cfg.get("kind") == "zip-tree":
        if not target.is_dir():
            return {"state": "MISSING", "path": str(target),
                    "reason": "目录不在场，未核查（不是通过）；用 --apply 重建"}
        files = _tree_on_disk(target)
        if not files:
            return {"state": "MISSING", "path": str(target),
                    "reason": "目录是空的（不是通过）；用 --apply 重建"}
        got = tree_digest(files)
    else:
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
    if cfg.get("kind") == "zip-tree":
        return _land_tree(name, cfg, payload, current, manifest=manifest, directory=directory)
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


def _land_tree(name: str, cfg: dict[str, Any], payload: bytes, current: dict[str, str], *,
               manifest: dict[str, Any] | None = None,
               directory: str | Path | None = None) -> dict[str, str]:
    """``zip-tree`` 落盘：解包过闸 ⇒ 目录树摘要对上清单 ⇒ 先写旁路目录再整体换入。"""
    try:
        files = _unpack_tree(payload)
    except Exception as exc:  # noqa: BLE001
        return {"state": "MISSING", "path": current["path"], "reason": "解包失败：%r" % exc}
    if tree_digest(files) != cfg["target_sha256"]:
        return {"state": "MISSING", "path": current["path"],
                "reason": "目录树摘要与清单不符（拒绝落盘）"}
    final = bin_dir(directory) / str(cfg["target"])
    staging = final.with_name(final.name + ".part")
    try:
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        for rel, blob in files.items():
            dest = staging / rel          # rel 已过闸：无绝对路径、无 ..
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob)
        if final.exists():
            shutil.rmtree(final)
        os.replace(staging, final)
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(staging, ignore_errors=True)
        return {"state": "MISSING", "path": current["path"],
                "reason": "落盘失败（目录被占用？先关掉用着它的进程）：%r" % exc}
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

    # zip-tree 形态（§532 · WP-04b）：整包展开成目录 + 目录树摘要
    def _zip(files: dict[str, str]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for n, b in files.items():
                zf.writestr(n, b)
        return buf.getvalue()

    tree_files = {"pkg/__init__.py": "", "pkg/mod.py": "VALUE = 1\n",
                  "pkg-1.0.dist-info/METADATA": "Name: pkg\n"}
    tree_zip = _zip(tree_files)
    tmanifest = {"schema": 1, "tools": {"tpkg": {
        "version": "test", "url": "https://invalid.example/t.whl", "mirrors": [],
        "kind": "zip-tree", "target": "tpkg", "sha256": _sha(tree_zip),
        "target_sha256": tree_digest({n: b.encode() for n, b in tree_files.items()})}}}
    with tempfile.TemporaryDirectory(prefix="bootstrap_tree_") as td4:
        d4 = Path(td4)
        stt = ensure("tpkg", manifest=tmanifest, directory=d4, fetch=lambda _url: tree_zip)
        if stt["state"] != "READY" or not (d4 / "tpkg" / "pkg" / "mod.py").is_file():
            bad.append("zip-tree 应 READY 并落成目录：%r" % stt)
        # 字节码缓存不进摘要（否则首次 import 后就误报 HASH_MISMATCH）；真实改动必须被抓住
        (d4 / "tpkg" / "pkg" / "__pycache__").mkdir()
        (d4 / "tpkg" / "pkg" / "__pycache__" / "mod.cpython-314.pyc").write_bytes(b"\x00cache")
        if status("tpkg", manifest=tmanifest, directory=d4)["state"] != "READY":
            bad.append("zip-tree 把 __pycache__ 算进摘要 ⇒ 首次 import 后就误报 HASH_MISMATCH")
        (d4 / "tpkg" / "pkg" / "mod.py").write_bytes(b"VALUE = 2\n")
        if status("tpkg", manifest=tmanifest, directory=d4)["state"] != "HASH_MISMATCH":
            bad.append("zip-tree 目录内文件被改却仍 READY")
    # zip-slip：条目名带 .. ⇒ 解包前就拒，目标目录内外都不许多出文件
    slip_zip = _zip({"../evil.txt": "x", "pkg/mod.py": "y"})
    smanifest = {"schema": 1, "tools": {"spkg": {
        "version": "test", "url": "https://invalid.example/s.whl", "mirrors": [],
        "kind": "zip-tree", "target": "spkg", "sha256": _sha(slip_zip),
        "target_sha256": "0" * 64}}}
    with tempfile.TemporaryDirectory(prefix="bootstrap_slip_") as base5:
        d5 = Path(base5) / "bin"
        d5.mkdir()
        sts = ensure("spkg", manifest=smanifest, directory=d5, fetch=lambda _url: slip_zip)
        if sts["state"] == "READY" or (d5 / "spkg").exists() or (Path(base5) / "evil.txt").exists():
            bad.append("zip-slip 条目被放进来了：%r" % sts)
    # 目录树摘要对不上 ⇒ 拒绝落盘
    smanifest["tools"]["spkg"].update(sha256=_sha(tree_zip), target_sha256="1" * 64)
    with tempfile.TemporaryDirectory(prefix="bootstrap_tsha_") as td6:
        stsha = ensure("spkg", manifest=smanifest, directory=td6, fetch=lambda _url: tree_zip)
        if stsha["state"] == "READY" or (Path(td6) / "spkg").exists():
            bad.append("目录树摘要不符却落盘：%r" % stsha)

    # 真清单结构必须可读（不联网）
    try:
        real = load_manifest()
        if not {"gitleaks", "osv-scanner", "lxml-ref"} <= set(real["tools"]):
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
