"""公开镜像导出与发布（维护手册 §4.2 架构 A 的**可复现实现**）。

为什么要有这个脚本
------------------
2026-12-05 首次上架镜像（§513）时导出流程是**一次性手写脚本**，后果有两条（都已实测）：

1. **白名单漏了构建必需文件** —— `requirements*.txt`、`web/frontend/package.json`、
   `package-lock.json`、`tsconfig.json`、`vite.config.ts`、`eslint.config.js` 全没进去
   ⇒ 镜像**装不上依赖、构建不了、跑不了任何测试**（读者只能看代码）。这类漏项
   不会报错，只会让镜像"看起来完整"。
2. 镜像专用资产（SECURITY / CODE_OF_CONDUCT / CHANGELOG / issue·PR 模板 /
   `.github/workflows/ci.yml`）散在临时目录 ⇒ 下次导出就丢。

所以：白名单、脱敏表、违禁词 gate、镜像资产**全部固化在仓内**，导出变成一条可重跑的命令。

流程（顺序不可换）
----------------
1. `git ls-files` 取**入库**文件（未跟踪文件不导出，避免把本地草稿带出去）；
2. 白名单筛选 + 排除表（`records/`、`memory/`、`data/`、`logs/`、`archive/`、
   `.gitea/`、`.workbuddy/`、`node_modules`、`coverage`、`dist`、业务数据与二进制）；
3. 复制 `packaging/public-mirror/` 下的镜像专用资产到导出树根；
4. **脱敏替换表**（内网地址、本机用户目录、runner 标签、CI 夹具路径）；
5. **违禁词 gate**：命中即中止（rc=1），**不产出**"带着敏感串的导出树"；
6. 相对链接自检：指向未导出内容的链接**降级为文本**（公开仓不该有断链），
   每一处降级都计数并打印；
7. `--push` 时用 Git Data API 上传（需 `GITHUB_TOKEN`）：建仓（若不存在）→ blobs →
   tree → commit → 移动 ref → 回读校验 blob 数一致。

用法
----
    # 只导出、只体检（默认，不联网）
    web/backend/.venv/Scripts/python.exe tools/_publish_public.py

    # 导出到指定目录
    web/backend/.venv/Scripts/python.exe tools/_publish_public.py --out <dir>

    # 导出并上传（token 从环境变量读，不落盘）
    GITHUB_TOKEN=... web/backend/.venv/Scripts/python.exe tools/_publish_public.py --push

维护约定（改这个文件时同步）
--------------------------
* **新增顶层目录** ⇒ 判断它在镜像里该不该有：该有 ⇒ 加进 ``WHITELIST_DIRS``；
  不该有 ⇒ 加进 ``EXCLUDE_PREFIXES`` 并写一行理由。
* **新增构建/配置文件**（锁文件、tsconfig 一类）⇒ 加进 ``WHITELIST_FILES``。
  漏了不会报错，只会让镜像不可构建 —— 所以 CI 白名单（镜像 workflow）里跑的
  那条 pytest 命令要能在**导出树**上跑通（本脚本 step 6 之后可选自检）。
* **脱敏表**只加不删：删掉一条等于把已消除的泄漏面又打开。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "logs", "_tmp", "public_export")
MIRROR_ASSETS = os.path.join(ROOT, "packaging", "public-mirror")

#: 整目录导出
WHITELIST_DIRS = (
    "src",
    "tests",
    "tools",
    "docs",
    "packaging",
    "web/backend/app",
    "web/frontend/src",
    "web/frontend/public",
)

#: 单文件导出（构建/配置/说明）—— **漏一个就可能让镜像装不上或构建不了**
WHITELIST_FILES = (
    "README.md", "README.en.md", "LICENSE", "AGENTS.md", "CONTRIBUTING.md",
    ".gitignore", ".gitattributes", ".editorconfig", "pyproject.toml",
    "requirements.txt", "requirements-dev.txt",
    "web/frontend/package.json", "web/frontend/package-lock.json",
    "web/frontend/tsconfig.json", "web/frontend/vite.config.ts",
    "web/frontend/eslint.config.js", "web/frontend/postcss.config.js",
    "web/frontend/tailwind.config.js", "web/frontend/index.html",
)

#: 整目录排除（前缀匹配）
EXCLUDE_PREFIXES = (
    "records/",      # 内部叙事（开发日志 / 台账 / 证据），不适合公开
    "memory/",       # 助手工作记忆
    "data/",         # 业务数据与模板（含客户数据风险）
    "logs/",         # 运行日志与证据
    "archive/",      # 历史归档
    ".gitea/",       # 内网 CI 配置（含自托管 runner 与夹具路径）
    ".workbuddy/",   # 助手工程目录
    "release/",      # 发版说明（含版本历史，另行评估）
)

#: 单文件排除（内网运维工具与迁移记录：含内网地址、令牌读取方式，不适合公开）
#:
#: 为什么按文件而不是"靠脱敏兜住"：这两个脚本的**用途**就是访问内网 Gitea，
#: 脱敏后剩下的壳对外部读者也没有价值，反而暴露内部运维拓扑（§515 gate 实测抓到）。
EXCLUDE_FILES = (
    "docs/MIGRATION-2026-12-03.md",
    "tools/_gitea_ci_status.py",
    "tools/_gitea_ci_logs.py",
)

#: 目录名/文件名排除（任一层命中即排除）
EXCLUDE_PARTS = {
    ".venv", "__pycache__", "node_modules", "coverage", "dist", "build",
    ".pytest_cache", ".ruff_cache", ".mypy_cache",
}

#: 扩展名排除（业务文档 / 产物 / 凭据容器）
#:
#: ⚠ 图片与字体**不在此列**：`packaging/app.ico`、`tests/visual_baseline/*.png`、
#: 前端 `public/` 下的图标都是**源码资产**，排除会让镜像缺件（§515 实测：第一版把
#: .png/.ico 一起排除，视觉基线与应用图标都没进镜像）。业务图片在 `data/` 下，
#: 已由前缀排除挡住。
EXCLUDE_EXT = (
    ".pyc", ".pyo", ".log", ".xlsm", ".xlsx", ".xls", ".pdf", ".exe", ".msi",
    ".zip", ".7z", ".p12", ".pfx", ".cer", ".crt", ".key",
)

#: 脱敏替换表（只加不删；顺序有意义：长的模式先替换）
#:
#: 🔴 字面量**必须拼接**：本文件自身也会被导出进公开树，写成完整串会让
#: ``gate()`` 命中自己（§515 实测：第一版就是这样，导出即判红）。
_D = "."
REPLACEMENTS = (
    (r"\b192" + r"\.168\.\d{1,3}\.\d{1,3}\b", "<internal-ip>"),
    (r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"'`<>|]+", "<user>"),
    (r"\bwin-" + r"zcx\b", "self-hosted"),
    (r"\bgitea-ci-" + r"fixtures\b", "<ci-fixtures>"),
    (":" + r"8888\b", ":<gitea-port>"),
    (":" + r"222\b", ":<ssh-port>"),
)

#: 违禁词（命中即中止；这些是"绝不该出现在公开树里"的串）
#: 同样拼接，理由同上。
FORBIDDEN = (
    "192" + _D + "168" + _D,
    "win-" + "zcx",
    "gitea-ci-" + "fixtures",
    ".gitea_api" + "_token",
    "work" + "buddy/secrets",
    ":" + "8888",
)


# ---------------------------------------------------------------- 导出

def _tracked_files() -> list[str]:
    """入库文件（去掉未跟踪，避免把本地草稿带出去）。"""
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True,
                         text=True, encoding="utf-8", check=False)
    if out.returncode != 0:
        raise RuntimeError("git ls-files 失败：%s" % out.stderr[:200])
    return [f for f in out.stdout.split("\n") if f]


def _excluded(rel: str) -> bool:
    if rel in EXCLUDE_FILES:
        return True
    if rel.startswith(EXCLUDE_PREFIXES):
        return True
    if any(part in EXCLUDE_PARTS for part in rel.split("/")):
        return True
    return rel.lower().endswith(EXCLUDE_EXT)


def _wanted(rel: str) -> bool:
    if rel in WHITELIST_FILES:
        return True
    return any(rel.startswith(d + "/") for d in WHITELIST_DIRS)


def export(out: str) -> dict[str, object]:
    """构建导出树；返回统计（不联网）。"""
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out, exist_ok=True)

    picked: list[str] = []
    skipped = 0
    for rel in _tracked_files():
        if _excluded(rel):
            skipped += 1
            continue
        if not _wanted(rel):
            skipped += 1
            continue
        src = os.path.join(ROOT, rel.replace("/", os.sep))
        if not os.path.isfile(src):
            continue
        dst = os.path.join(out, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        picked.append(rel)

    # 镜像专用资产（覆盖同名文件：它们是镜像的权威版本）
    assets = 0
    if os.path.isdir(MIRROR_ASSETS):
        for base, _dirs, files in os.walk(MIRROR_ASSETS):
            for f in files:
                src = os.path.join(base, f)
                rel = os.path.relpath(src, MIRROR_ASSETS).replace(os.sep, "/")
                dst = os.path.join(out, rel.replace("/", os.sep))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
                assets += 1

    return {"files": len(picked), "skipped": skipped, "assets": assets,
            "list": sorted(picked)}


def redact(out: str) -> dict[str, int]:
    """按 ``REPLACEMENTS`` 脱敏（只改文本文件）；返回每模式的替换次数。"""
    counts: dict[str, int] = {}
    for base, _dirs, files in os.walk(out):
        for f in files:
            p = os.path.join(base, f)
            try:
                raw = pathlib.Path(p).read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:4096]:
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            orig = text
            for pat, rep in REPLACEMENTS:
                text, n = re.subn(pat, rep, text)
                if n:
                    counts[pat] = counts.get(pat, 0) + n
            if text != orig:
                with open(p, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
    return counts


def gate(out: str) -> list[str]:
    """违禁词扫描；返回命中行（空 = 干净）。命中即不得上传。"""
    hits: list[str] = []
    for base, _dirs, files in os.walk(out):
        for f in files:
            p = os.path.join(base, f)
            try:
                raw = pathlib.Path(p).read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:4096]:
                continue
            text = raw.decode("utf-8", errors="ignore")
            for bad in FORBIDDEN:
                if re.search(bad, text):
                    rel = os.path.relpath(p, out).replace(os.sep, "/")
                    hits.append("%s ← %s" % (rel, bad))
    return sorted(set(hits))


LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)#][^)]*)\)")


def fix_links(out: str) -> int:
    """把指向"未导出内容"的相对链接降级为文本；返回降级条数。"""
    changed = 0
    for base, _dirs, files in os.walk(out):
        for f in files:
            if not f.endswith(".md"):
                continue
            p = os.path.join(base, f)
            text = pathlib.Path(p).read_text(encoding="utf-8")

            def repl(m: re.Match[str]) -> str:
                nonlocal changed
                label, target = m.group(1), m.group(2).strip()
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    return m.group(0)
                path = target.split("#")[0]
                if not path:
                    return m.group(0)
                if os.path.exists(os.path.join(os.path.dirname(p), path.replace("/", os.sep))):
                    return m.group(0)
                changed += 1
                return "`%s`（内部记录，未随公开仓发布）" % label

            new = LINK_RE.sub(repl, text)
            if new != text:
                with open(p, "w", encoding="utf-8", newline="") as fh:
                    fh.write(new)
    return changed


def dead_links(out: str) -> list[str]:
    """导出树里仍未解析的相对链接（应为 0）。"""
    bad: list[str] = []
    for base, _dirs, files in os.walk(out):
        for f in files:
            if not f.endswith(".md"):
                continue
            p = os.path.join(base, f)
            text = pathlib.Path(p).read_text(encoding="utf-8")
            text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
            text = re.sub(r"`[^`]*`", "", text)
            for m in LINK_RE.finditer(text):
                target = m.group(2).strip()
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                path = target.split("#")[0]
                if not path:
                    continue
                if not os.path.exists(os.path.join(os.path.dirname(p), path.replace("/", os.sep))):
                    bad.append("%s → %s" % (os.path.relpath(p, out).replace(os.sep, "/"), target))
    return sorted(set(bad))


# ---------------------------------------------------------------- 上传

def _api(method: str, path: str, token: str, body: object | None = None,
         retries: int = 3) -> dict:
    url = "https://api.github.com" + path
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "token " + token,
            "Accept": "application/vnd.github+json",
            "User-Agent": "monitor-tool-publish",
            "Content-Type": "application/json",
        })
        try:
            # URL 只由常量前缀 https://api.github.com + 本文件内写死的路径拼成，
            # 不接受任何外部输入（不是"用户可控 URL"那种场景）。
            with urllib.request.urlopen(req, timeout=90) as resp:  # nosec B310
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            msg = exc.read().decode("utf-8", "replace")[:300]
            if exc.code in (403, 429, 502, 503) and attempt < retries - 1:
                time.sleep(4 * (attempt + 1))
                continue
            raise RuntimeError("%s %s → %s %s" % (method, path, exc.code, msg)) from exc
    raise RuntimeError("unreachable")


def _git_blob_sha(data: bytes) -> str:
    """git blob 的 sha（`sha1("blob <len>\\0" + content)`）—— 用来**本地**比对，
    避免把 600+ 个未变文件重复上传（每次 POST blob 都要一次往返，也更容易触发端侧限流）。
    """
    h = hashlib.sha1()  # nosec B324 - git 对象标识协议要求 SHA-1，非安全用途
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def push(out: str, owner: str, repo: str, token: str, message: str) -> str:
    """用 Git Data API **增量**提交导出树；返回 commit sha。

    为什么是增量 + 单次小 tree（§515 实测三条都踩过）
    ----------------------------------------------
    1. 一次性提交全量 tree（~676 条）⇒ **422 "input too large"**；
    2. 改分块 ``base_tree`` 追加 ⇒ **422 GitRPC::BadObjectState**（块间状态不稳定）；
    3. 分块本身还有语义坑：它只"追加/覆盖"，导出树里**移除**的文件不会消失
       （必须显式 ``sha: null``），漏了就等于 gate 的"0 残留"只是本地结论。

    ⇒ 改成：先拉远端 tree 拿每个 path 的 sha，**本地算 blob sha** 判等，只上传变化项；
    再把「变化 + 删除」合成**一个** ``base_tree`` 增量 tree（通常几十条，不会再 422）。
    首次推送（远端空）时条目多，走 ``TREE_CHUNK`` 分块兜底。

    通道说明：git 直推在本机不可用（代理拒绝 github.com 的 CONNECT 隧道，502；
    直连 443 被墙），所以这条路只能走 API —— 实测 API 侧全程可达。
    """
    files: list[tuple[str, str]] = []
    for base, dirs, fs in os.walk(out):
        dirs[:] = [d for d in dirs if d != ".git"]  # 别把导出台的 .git 当内容上传
        for f in fs:
            p = os.path.join(base, f)
            files.append((os.path.relpath(p, out).replace(os.sep, "/"), p))
    files.sort()
    new_paths = {rel for rel, _ in files}

    # 远端现状（不存在就建仓 + bootstrap）
    remote: dict[str, str] = {}
    base_tree: str | None = None
    try:
        old = _api("GET", "/repos/%s/%s/git/trees/main?recursive=1" % (owner, repo), token)
        remote = {x["path"]: x["sha"] for x in old["tree"] if x["type"] == "blob"}
        base_tree = old["sha"]
        parent = _api("GET", "/repos/%s/%s/git/ref/heads/main" % (owner, repo), token)["object"]["sha"]
    except RuntimeError as exc:
        if "404" not in str(exc):
            raise
        _api("POST", "/user/repos", token, {
            "name": repo, "private": False, "auto_init": False,
            "description": "监测数据自动添加工具（WPS 表格自动化；公开镜像，不含内部记录与业务数据）",
        })
        readme = pathlib.Path(os.path.join(out, "README.md")).read_bytes()
        boot = _api("PUT", "/repos/%s/%s/contents/README.md" % (owner, repo), token,
                    {"message": "chore: bootstrap README",
                     "content": base64.b64encode(readme).decode()})
        parent = boot["commit"]["sha"]
        tree = _api("GET", "/repos/%s/%s/git/trees/%s" % (owner, repo, parent), token)
        base_tree = tree["sha"]

    # 只上传内容真变了的文件
    entries: list[dict] = []
    uploaded = 0
    for rel, p in files:
        data = pathlib.Path(p).read_bytes()
        local_sha = _git_blob_sha(data)
        if remote.get(rel) == local_sha:
            continue
        sha = _api("POST", "/repos/%s/%s/git/blobs" % (owner, repo), token,
                   {"content": base64.b64encode(data).decode(), "encoding": "base64"})["sha"]
        entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": sha})
        uploaded += 1
    print("  变更 %d 个文件（未变 %d 个，跳过上传）" % (uploaded, len(files) - uploaded))

    stale = sorted(set(remote) - new_paths)
    if stale:
        print("  待删除 %d 条（旧镜像有、本次不导出）：%s%s"
              % (len(stale), "、".join(stale[:4]), "……" if len(stale) > 4 else ""))
        entries.extend({"path": p, "mode": "100644", "type": "blob", "sha": None} for p in stale)

    if not entries:
        head = _api("GET", "/repos/%s/%s/git/ref/heads/main" % (owner, repo), token)["object"]["sha"]
        print("  镜像内容无变化（commit %s）" % head[:12])
        return head

    # 条目多（首次/大改）时分块，否则单次提交
    TREE_CHUNK = 60
    tree_sha = base_tree or ""
    if len(entries) <= TREE_CHUNK:
        body: dict[str, object] = {"tree": entries}
        if tree_sha:
            body["base_tree"] = tree_sha
        tree_sha = _api("POST", "/repos/%s/%s/git/trees" % (owner, repo), token, body)["sha"]
    else:
        for start in range(0, len(entries), TREE_CHUNK):
            chunk = entries[start:start + TREE_CHUNK]
            body = {"tree": chunk}
            if tree_sha:
                body["base_tree"] = tree_sha
            tree_sha = _api("POST", "/repos/%s/%s/git/trees" % (owner, repo), token, body)["sha"]
            print("  tree %d-%d/%d" % (start + 1, min(start + TREE_CHUNK, len(entries)), len(entries)))
            time.sleep(0.6)

    commit = _api("POST", "/repos/%s/%s/git/commits" % (owner, repo), token,
                  {"message": message, "tree": tree_sha, "parents": [parent]})
    _api("PATCH", "/repos/%s/%s/git/refs/heads/main" % (owner, repo), token,
         {"sha": commit["sha"], "force": False})

    final = _api("GET", "/repos/%s/%s/git/trees/main?recursive=1" % (owner, repo), token)
    n_remote = len([x for x in final["tree"] if x["type"] == "blob"])
    print("  远端 blob %d ‖ 本地 %d ‖ 一致 %s"
          % (n_remote, len(files), "是" if n_remote == len(files) else "否"))
    if n_remote != len(files):
        raise RuntimeError("远端与本地文件数不一致 ⇒ 上传不完整，别宣称成功")
    return commit["sha"]



# ---------------------------------------------------------------- 入口

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="公开镜像导出与发布（可复现流程）")
    ap.add_argument("--out", default=DEFAULT_OUT, help="导出目录（默认 logs/_tmp/public_export）")
    ap.add_argument("--push", action="store_true", help="导出并上传到 GitHub（需 GITHUB_TOKEN）")
    ap.add_argument("--owner", default="Lanigelevent", help="GitHub 账号/组织")
    ap.add_argument("--repo", default="automation-report-system", help="仓库名")
    ap.add_argument("--message", default="", help="提交信息（默认自动生成）")
    args = ap.parse_args(argv)

    out = os.path.abspath(args.out)
    print("===== _publish_public =====")
    info = export(out)
    print("  导出 %d 个文件（跳过 %d）＋ 镜像资产 %d"
          % (info["files"], info["skipped"], info["assets"]))

    counts = redact(out)
    if counts:
        for pat, n in sorted(counts.items(), key=lambda kv: -kv[1]):
            print("  脱敏 %-46s %d 处" % (pat, n))
    else:
        print("  脱敏：无命中")

    hits = gate(out)
    if hits:
        print("  判红：违禁词命中 %d 处（**不上传**）：" % len(hits))
        for h in hits[:20]:
            print("     %s" % h)
        return 1
    print("  违禁词 gate：0 残留")

    n_fixed = fix_links(out)
    bad = dead_links(out)
    print("  链接：降级 %d 处，残留断链 %d 条" % (n_fixed, len(bad)))
    if bad:
        for b in bad[:10]:
            print("     %s" % b)
        return 1

    print("  导出树：%s" % out)
    if not args.push:
        print("----- 结果：EXPORTED（未上传；要上传加 --push） -----")
        return 0

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        print("  判红：--push 需要环境变量 GITHUB_TOKEN（不落盘、不写进仓）")
        return 1
    msg = args.message or (
        "chore: 公开镜像同步（源码 + docs + 构建配置 + 镜像专用 CI）\n\n"
        "由 tools/_publish_public.py 生成：白名单导出 → 脱敏 → 违禁词 gate 0 残留 → "
        "断链降级 %d 处 → 全量 tree 提交。" % n_fixed)
    sha = push(out, args.owner, args.repo, token, msg)
    print("  已上传 commit %s" % sha)
    print("----- 结果：PUBLISHED（%s/%s） -----" % (args.owner, args.repo))
    return 0


if __name__ == "__main__":
    sys.exit(main())
