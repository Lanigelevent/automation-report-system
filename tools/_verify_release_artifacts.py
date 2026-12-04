#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""发版产物守卫：每次发版**必然**同时有「发布说明 + SBOM + SHA256SUMS」。

为什么需要（R3-2 · 2026-10-19 实测）
------------------------------------
  · `docs/release/SBOM_*.json` 只有 **8 个 component**（= `requirements.txt` 的**直接**依赖），
    而 `requirements.lock` 有 **78 个包** ⇒ SBOM **少报了 70 个包**（exe 实际打包了
    jinja2/itsdangerous/click/blinker 等）；
  · `tools/release.py` 全文 0 处 `sha256` / `sbom` ⇒ **校验和根本没被生成**；
  · 最近两个版本（2026.10.14.2307 / 2026.10.18.2232）**既无校验和文件也无 SBOM**。

⇒ 光有生成器不够：还得有"缺了就判红"的守卫，否则又是"靠人记得做"。

判据
----
1. **规则起点**（`CUTOFF_VERSION`）：该版本**及之后**的每次发版，必须同时存在
   `发布说明_<v>.md` + `SBOM_<v>.json` + `SHA256SUMS_<v>.txt`。
   ⚠ 更早的历史版本**一律不适用**：它们的构建产物早已不归档，
   **哈希无法补算**（凭空造一个哈希比没有更糟 —— 它会让"校验和"变成装饰）。
   起点前的版本在 `docs/release/README.md` 的历史表里可查。
2. **SBOM 结构**：CycloneDX 头正确、component 非空、**每个 component 都带 SHA-256**
   （没有哈希的 SBOM 等于没锁）。
3. **SBOM ↔ lock 一致性**：只对**最新一次**发版强制（component 集合 == 当前
   `requirements.lock` 的包集合）。⚠ 只对最新一次：老版本的 SBOM 对应的是**当时**的
   lock，而 lock 会随版本变化 ⇒ 拿今天的 lock 去比老 SBOM 必然判红，那是**判据腐坏**
   而不是产物有问题。
   **例外（2026-10-30 · W1-3）**：**上一次发版之后才新增的「开发专用」直接依赖**
   （`requirements-dev.txt` 声明、`requirements.txt` 没有 ⇒ 不进 exe；名字按 PEP 503
   归一），且 SBOM 里**完全没有同名 component** ⇒ 从 lock 侧剔除后再比。
   三条缺一不可：② 保证它不在交付物里；③ 保证是"SBOM 之后才就位"。
   为什么不能靠重生成 SBOM 代替：SBOM 是**那次构建**的证据，事后重生成等于把新工具
   冒名记进旧产物（构建环境当时并没有它）。同名 component 已存在时**不豁免** ⇒
   开发工具的版本漂移/删除照旧判红；运行期依赖无论何时变动都不豁免。
4. **SHA256SUMS 格式**：至少一条数据行，每行 `<64 位小写十六进制>  <文件名>`，
   且必须包含该版本的发布说明（否则它压根没覆盖交付内容）。
5. **SHA256SUMS ↔ 交付包内字节**（本机有该版本 zip 时）：逐条解包核对。
   ⚠ 用户手册打包时会被 `_strip_cross_doc_links` **改写**（跨目录 md 链接转纯文本）
   ⇒ 清单若按 `release/` 源文件哈希，`sha256sum -c` 对包内手册**必 FAIL**
   （2026-10-20 实测：源 53,848 B / 包内 53,232 B）。

手跑::

    web/backend/.venv/Scripts/python.exe tools/_verify_release_artifacts.py
    web/backend/.venv/Scripts/python.exe tools/_verify_release_artifacts.py --selftest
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
import hashlib
import json
import os
import re
import sys
import zipfile
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
RELEASE_DIR = os.path.join(_ROOT, "records", "releases")
LOCK = os.path.join(_ROOT, "requirements.lock")
# 判据 3 的例外要用到「哪些包是开发专用」：dev 清单声明、运行期清单没有 ⇒ 不进 exe。
DEV_REQ = os.path.join(_ROOT, "requirements-dev.txt")
RUN_REQ = os.path.join(_ROOT, "requirements.txt")

# 规则起点：该版本及之后的发版必须自带 SBOM + SHA256SUMS。
# 更早的历史版本产物已不归档 ⇒ 无法补算哈希 ⇒ 不适用（不是"忘了做"）。
CUTOFF_VERSION = "2026.10.18.2232"

_NOTE = re.compile(r"^发布说明_(\d{4}\.\d{1,2}\.\d{1,2}\.\d{4})\.md$")
_SUM_LINE = re.compile(r"^[0-9a-f]{64}  \S+$")
_SUM_GROUPS = re.compile(r"^([0-9a-f]{64})  (\S+)$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def ver_tuple(v: str) -> tuple:
    """版本 → 数值元组（**不能**用字符串比：'2026.10.9' > '2026.10.18' 是错的）。"""
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return (0,)


def parse_lock_names(text: str) -> set[tuple[str, str]]:
    """lock → {(name, version)} 集合（与生成器同一套解析口径）。"""
    sys.path.insert(0, _HERE)
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_gra", os.path.join(_HERE, "_gen_release_artifacts.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return {(p["name"], p["version"]) for p in m.parse_lock(text)}


def _canon(name) -> str:
    """包名规范化（PEP 503）：`pre-commit` / `pre_commit` / `Pre.Commit` 是同一个包。

    lock 里的名字来自 pip 报告（如 `pre_commit`），`requirements-dev.txt` 里是
    声明名（`pre-commit`）⇒ 比对前必须归一，否则"同一个包"会被判成两个。
    """
    return re.sub(r"[-_.]+", "-", str(name)).strip().lower()


def parse_requirements_names(text: str) -> set[str]:
    """requirements 清单 → **直接依赖**的规范化包名集合。

    只取声明行（`包名==版本` / `包名[extra]>=版本` / `包名; 标记`）；跳过
    `-r`/`-c` 包含行、注释与空行，行尾注释先剥掉。
    """
    names: set[str] = set()
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", line)
        if m:
            names.add(_canon(m.group(0)))
    return names


def dev_only_direct_names(dev_text: str, runtime_text: str) -> set[str]:
    """**开发专用**直接依赖：dev 清单声明、运行期清单没有 ⇒ 不进 exe。

    这是「SBOM ↔ lock」判据唯一的豁免口径（见模块 docstring 判据 3 的例外）。
    假定两份清单本身分得对：运行期需要的东西必须写进 `requirements.txt`
    （`requirements-dev.txt` 已 `-r` 引用它 ⇒ 只写 dev 会让 exe 缺包，
    那是打包面的缺陷，不该由本守卫豁免）。
    """
    return parse_requirements_names(dev_text) - parse_requirements_names(runtime_text)


def check_sums_against_zip(sums_path: str, zip_path: str) -> list[str]:
    """逐条核对 SHA256SUMS 与**交付包内字节**（返回问题列表，空 = 一致）。

    ⚠ 不能拿 `release/` 源文件对：用户手册打包时会被改写（见模块 docstring 判据 5）。
    zip 整包自身那一行跳过（它不可能在包内）。
    """
    problems: list[str] = []
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = set(zf.namelist())
            base = os.path.basename(zip_path)
            with open(sums_path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            for ln in lines:
                m = _SUM_GROUPS.match(ln.strip())
                if not m:
                    continue
                digest, name = m.group(1), m.group(2)
                if name == base:
                    continue
                if name not in names:
                    problems.append("校验和列出的「%s」不在交付包内" % name)
                    continue
                got = hashlib.sha256(zf.read(name)).hexdigest()
                if got != digest:
                    problems.append(
                        "校验和与交付包内字节不一致：「%s」（清单 %s… / 包内 %s…）"
                        % (name, digest[:12], got[:12]))
    except (OSError, zipfile.BadZipFile) as e:
        problems.append("交付包不可读：%s（%r）" % (os.path.basename(zip_path), e))
    return problems


def check_release_dir(release_dir: str, lock_names: set[tuple[str, str]],
                      cutoff: str = CUTOFF_VERSION,
                      zip_dir: str | None = None,
                      dev_only: set[str] | None = None) -> list[str]:
    """检查一个发版目录（**纯函数**：只读，返回问题列表，空 = 通过）。

    ``dev_only``：**开发专用**直接依赖的（规范化）包名集合，只用于判据 3 的例外
    —— 给出 ``None``/空集 = 不豁免（旧行为）。
    """
    problems: list[str] = []
    try:
        names = os.listdir(release_dir)
    except OSError as e:
        return ["读不到发版目录 %s：%r" % (release_dir, e)]

    versions = []
    for fn in names:
        m = _NOTE.match(fn)
        if m:
            versions.append(m.group(1))
    versions.sort(key=ver_tuple)
    if not versions:
        return ["发版目录里没有任何 发布说明_*.md"]

    in_scope = [v for v in versions if ver_tuple(v) >= ver_tuple(cutoff)]
    for v in in_scope:
        sbom = "SBOM_%s.json" % v
        sums = "SHA256SUMS_%s.txt" % v
        if sbom not in names:
            problems.append("缺 SBOM：%s（该版本的发版产物必须自带 SBOM）" % sbom)
        if sums not in names:
            problems.append("缺校验和：%s（该版本的发版产物必须自带 SHA256SUMS）" % sums)

    # ③ SBOM ↔ lock：只对**最新一次**在范围内的发版强制
    if in_scope:
        newest = in_scope[-1]
        sbom_path = os.path.join(release_dir, "SBOM_%s.json" % newest)
        if os.path.isfile(sbom_path):
            try:
                data = json.load(open(sbom_path, encoding="utf-8"))
            except Exception as e:  # noqa: BLE001
                problems.append("SBOM 不可解析：SBOM_%s.json（%r）" % (newest, e))
                data = None
            if isinstance(data, dict):
                if data.get("bomFormat") != "CycloneDX":
                    problems.append("SBOM_%s.json 的 bomFormat 不是 CycloneDX" % newest)
                comps = data.get("components")
                if not isinstance(comps, list) or not comps:
                    problems.append("SBOM_%s.json 没有 component（空 SBOM 等于没锁）" % newest)
                else:
                    for c in comps:
                        if not isinstance(c, dict):
                            problems.append("SBOM_%s.json 有非对象 component" % newest)
                            continue
                        hs = c.get("hashes") or []
                        if not hs or not all(
                                isinstance(h, dict) and h.get("alg") == "SHA-256"
                                and _HEX64.match(str(h.get("content", "")))
                                for h in hs):
                            problems.append(
                                "SBOM_%s.json 的 component「%s」没有合法的 SHA-256 哈希"
                                % (newest, c.get("name")))
                    if lock_names:
                        got = {(c.get("name"), c.get("version"))
                               for c in comps if isinstance(c, dict)}
                        # 【W1-3 · 2026-10-30】判据 3 例外：发版之后**新增的开发专用
                        # 直接依赖**（不进 exe）且 SBOM 里**没有同名 component**
                        # ⇒ 从 lock 侧剔除。同名已存在则照旧比（版本漂移/删除仍判红）。
                        expected = lock_names
                        dev_canon = {_canon(n) for n in (dev_only or ())}
                        if dev_canon:
                            sbom_canon = {_canon(c.get("name"))
                                          for c in comps if isinstance(c, dict)}
                            exempt = {(n, v) for (n, v) in lock_names
                                      if _canon(n) in dev_canon
                                      and _canon(n) not in sbom_canon}
                            expected = lock_names - exempt
                        if got != expected:
                            miss = expected - got
                            extra = got - expected
                            problems.append(
                                "SBOM_%s.json 与 requirements.lock 不一致"
                                "（应含 %d 包，SBOM %d 个；少 %s / 多 %s）"
                                % (newest, len(expected), len(got),
                                   sorted(miss)[:5] or "无", sorted(extra)[:5] or "无"))

    # ④ SHA256SUMS 格式
    for v in in_scope:
        sums_path = os.path.join(release_dir, "SHA256SUMS_%s.txt" % v)
        if not os.path.isfile(sums_path):
            continue
        try:
            lines = open(sums_path, encoding="utf-8").read().splitlines()
        except OSError as e:
            problems.append("读不到 SHA256SUMS_%s.txt：%r" % (v, e))
            continue
        data_lines = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
        if not data_lines:
            problems.append("SHA256SUMS_%s.txt 没有数据行（空校验和文件等于没做）" % v)
            continue
        for ln in data_lines:
            if not _SUM_LINE.match(ln.strip()):
                problems.append("SHA256SUMS_%s.txt 有格式非法的行：%r" % (v, ln[:80]))
                break
        if not any("发布说明_%s.md" % v in ln for ln in data_lines):
            problems.append("SHA256SUMS_%s.txt 没有覆盖该版本的发布说明" % v)

    # ⑤ SHA256SUMS ↔ 交付包内字节（仅当本机有该版本 zip；归档后不在场则不判）
    if zip_dir:
        try:
            znames = os.listdir(zip_dir)
        except OSError:
            znames = []
        for v in in_scope:
            sums_path = os.path.join(release_dir, "SHA256SUMS_%s.txt" % v)
            if not os.path.isfile(sums_path):
                continue
            match = next((fn for fn in znames if fn.endswith("_v%s.zip" % v)), None)
            if match:
                problems.extend(check_sums_against_zip(
                    sums_path, os.path.join(zip_dir, match)))
    return problems


def _selftest() -> int:
    """判别力自检：缺 SBOM / 缺校验和 / SBOM 少包 / 缺哈希 / 格式非法 / 清单与包内字节
    不一致 ⇒ 都必须判红；判据 3 例外（开发专用新增依赖）要窄且不误伤。"""
    import shutil
    import tempfile
    problems: list[str] = []
    tmp = tempfile.mkdtemp(prefix="rel_artifacts_")
    try:
        v = "2026.10.20.1234"
        note = "发布说明_%s.md" % v
        (Path(tmp) / note).open("w", encoding="utf-8").write("x")
        sbom = {
            "bomFormat": "CycloneDX", "specVersion": "1.5",
            "components": [{"type": "library", "name": "flask", "version": "3.1.3",
                            "hashes": [{"alg": "SHA-256", "content": "a" * 64}]}],
        }
        json.dump(sbom, (Path(tmp) / ("SBOM_%s.json" % v)).open("w", encoding="utf-8"))
        (Path(tmp) / ("SHA256SUMS_%s.txt" % v)).open("w", encoding="utf-8").write(
            "# h\n%s  %s\n" % ("b" * 64, note))
        lock_names = {("flask", "3.1.3")}

        if check_release_dir(tmp, lock_names):
            problems.append("齐备的目录被判红（误报）：%s" % check_release_dir(tmp, lock_names))

        os.remove(os.path.join(tmp, "SBOM_%s.json" % v))
        if not any("缺 SBOM" in p for p in check_release_dir(tmp, lock_names)):
            problems.append("缺 SBOM 未判红（恒真）")
        json.dump(sbom, (Path(tmp) / ("SBOM_%s.json" % v)).open("w", encoding="utf-8"))

        os.remove(os.path.join(tmp, "SHA256SUMS_%s.txt" % v))
        if not any("缺校验和" in p for p in check_release_dir(tmp, lock_names)):
            problems.append("缺校验和未判红（恒真）")
        (Path(tmp) / ("SHA256SUMS_%s.txt" % v)).open("w", encoding="utf-8").write(
            "# h\n%s  %s\n" % ("b" * 64, note))

        # SBOM 少包（lock 有 2 个，SBOM 只有 1 个）⇒ 判红
        if not any("与 requirements.lock 不一致" in p
                   for p in check_release_dir(tmp, {("flask", "3.1.3"), ("click", "8.0.0")})):
            problems.append("SBOM 少包未判红（恒真）")

        # component 没有 sha256 ⇒ 判红
        bad = json.loads(json.dumps(sbom))
        bad["components"][0]["hashes"] = []
        json.dump(bad, (Path(tmp) / ("SBOM_%s.json" % v)).open("w", encoding="utf-8"))
        if not any("没有合法的 SHA-256" in p for p in check_release_dir(tmp, lock_names)):
            problems.append("SBOM 缺哈希未判红（恒真）")
        json.dump(sbom, (Path(tmp) / ("SBOM_%s.json" % v)).open("w", encoding="utf-8"))

        # 【W1-3 · 2026-10-30】判据 3 例外（开发专用新增依赖）的判别力：豁免要
        # **窄**——只有「dev 专用 + SBOM 无同名」才豁免；同名版本漂移、运行期依赖
        # 照旧判红，SBOM 已含同名同版本时必须不误报。
        lock_plus_dev = {("flask", "3.1.3"), ("hypothesis", "6.170.13")}
        got = check_release_dir(tmp, lock_plus_dev, dev_only={"hypothesis"})
        if got:
            problems.append("新增开发专用依赖被误判为 SBOM 不一致（过判）：%s" % got)
        if not any("与 requirements.lock 不一致" in p
                   for p in check_release_dir(tmp, lock_plus_dev)):
            problems.append("开发专用新增依赖未豁免前未判红（豁免口径覆盖过宽）")
        # ② 同名 component 已在 SBOM 里（版本不同）⇒ 不豁免 ⇒ 版本漂移判红
        sbom2 = json.loads(json.dumps(sbom))
        sbom2["components"].append(
            {"type": "library", "name": "hypothesis", "version": "6.170.0",
             "hashes": [{"alg": "SHA-256", "content": "c" * 64}]})
        json.dump(sbom2, (Path(tmp) / ("SBOM_%s.json" % v)).open("w", encoding="utf-8"))
        if not any("与 requirements.lock 不一致" in p
                   for p in check_release_dir(tmp, lock_plus_dev, dev_only={"hypothesis"})):
            problems.append("开发专用依赖版本漂移未判红（豁免过宽）")
        # ③ SBOM 已含**同名同版本**（未来发版按新 lock 生成 SBOM 的正常形态）⇒ 必须不误报
        sbom3 = json.loads(json.dumps(sbom))
        sbom3["components"].append(
            {"type": "library", "name": "hypothesis", "version": "6.170.13",
             "hashes": [{"alg": "SHA-256", "content": "d" * 64}]})
        json.dump(sbom3, (Path(tmp) / ("SBOM_%s.json" % v)).open("w", encoding="utf-8"))
        got = check_release_dir(tmp, lock_plus_dev, dev_only={"hypothesis"})
        if got:
            problems.append("SBOM 已含同名同版本却被误判（豁免条件写反）：%s" % got)
        json.dump(sbom, (Path(tmp) / ("SBOM_%s.json" % v)).open("w", encoding="utf-8"))
        # ④ 运行期新增（click 不在 dev_only 里）⇒ 照旧判红
        if not any("与 requirements.lock 不一致" in p
                   for p in check_release_dir(
                       tmp, {("flask", "3.1.3"), ("click", "8.0.0")},
                       dev_only={"hypothesis"})):
            problems.append("运行期新增依赖未判红（豁免过宽）")
        # ⑤ 名单解析口径：`-r` 行/注释不参与，dev 声明 − 运行期声明 = 开发专用
        if dev_only_direct_names(
                "-r requirements.txt\npytest==9.1.1\nhypothesis==6.170.13  # 属性测试\n",
                "pytest==9.1.1\nflask==3.1.3\n") != {"hypothesis"}:
            problems.append("dev_only_direct_names 解析口径不符")

        # 【2026-10-20】校验和 ↔ 交付包内字节：包内与清单不一致 ⇒ 判红；
        # 按包内字节重算后 ⇒ 不再判红（证明判据既能抓错、也不会误报）。
        zpath = os.path.join(tmp, "交付包_v%s.zip" % v)
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr(note, "打包后的发布说明")
            zf.writestr("用户手册.md", "打包后手册")
        sums_p = os.path.join(tmp, "SHA256SUMS_%s.txt" % v)
        Path(sums_p).open("w", encoding="utf-8").write("# h\n%s  %s\n" % ("b" * 64, note))
        if not any("与交付包内字节不一致" in p
                   for p in check_release_dir(tmp, lock_names, zip_dir=tmp)):
            problems.append("校验和与包内字节不一致未判红（恒真）")
        zhash = hashlib.sha256("打包后的发布说明".encode("utf-8")).hexdigest()
        Path(sums_p).open("w", encoding="utf-8").write("# h\n%s  %s\n" % (zhash, note))
        if any("交付包" in p for p in check_release_dir(tmp, lock_names, zip_dir=tmp)):
            problems.append("校验和已按包内字节计算却被判红（过判）")
        os.remove(zpath)

        # 校验和格式非法 ⇒ 判红
        Path(sums_p).open("w", encoding="utf-8").write("not-a-hash  %s\n" % note)
        if not any("格式非法" in p for p in check_release_dir(tmp, lock_names)):
            problems.append("校验和格式非法未判红（恒真）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL -----")
        return 1
    print("  判别力自检：齐备不误报 / 缺 SBOM / 缺校验和 / SBOM 少包 / 缺哈希 / 格式非法 / "
          "清单与包内字节不一致（含不误报）/ 开发专用新增依赖豁免（同名漂移、运行期新增、"
          "名单解析口径均不放过），十一类均符合预期 ✓")
    print("----- 结果：PASS -----")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="发版产物守卫（SBOM + SHA256SUMS 齐备性）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（临时目录）")
    ap.add_argument("--release-dir", default=RELEASE_DIR)
    ap.add_argument("--lock", default=LOCK)
    args = ap.parse_args(argv)

    print("===== _verify_release_artifacts =====")
    if args.selftest:
        return _selftest()

    try:
        lock_text = open(args.lock, encoding="utf-8").read()
    except OSError as e:
        print("  SKIP：读不到 requirements.lock（%r）" % e)
        return 2
    lock_names = parse_lock_names(lock_text)
    if not lock_names:
        print("  SKIP：requirements.lock 解析不出包（环境异常，不假红）")
        return 2

    # 判据 3 例外的输入：开发专用直接依赖（dev 清单有、运行期清单没有）。
    # 清单读不到 ⇒ SKIP（检出残缺，不拿空集硬跑成"更严"或"更松"的假结论）。
    try:
        dev_text = open(DEV_REQ, encoding="utf-8").read()
        run_text = open(RUN_REQ, encoding="utf-8").read()
    except OSError as e:
        print("  SKIP：读不到依赖清单（%r）" % e)
        return 2
    dev_only = dev_only_direct_names(dev_text, run_text)

    problems = check_release_dir(args.release_dir, lock_names,
                                 zip_dir=os.path.join(_ROOT, "release"),
                                 dev_only=dev_only)
    for p in problems:
        print("  FAIL " + p)
    if problems:
        print("----- 结果：FAIL（%d 项）-----" % len(problems))
        print("  修复：跑 `py -3 tools/_gen_release_artifacts.py --sbom --sha256sums --version <全版本>`")
        print("  ⚠ 只在依赖真的属于该次发版时才重生成；发版后才新增的开发专用依赖"
              "由判据 3 例外覆盖，**不要**把它冒名写进旧 SBOM。")
        return 1
    print("  每个发版（%s 起）都自带 SBOM + SHA256SUMS，SBOM 与 requirements.lock 一致"
          % CUTOFF_VERSION)
    if dev_only:
        print("  开发专用直接依赖 %d 个（%s）：仅当 SBOM 无同名 component 时才豁免"
              % (len(dev_only), "、".join(sorted(dev_only))))
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
