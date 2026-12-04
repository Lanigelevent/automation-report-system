# -*- coding: utf-8 -*-
"""依赖哈希锁守卫（2026-10-16，方案 G6）。

为什么需要它
------------
`requirements.lock` 是**生成物**：改过 `requirements.txt` / `requirements-dev.txt`
之后必须重新生成，否则锁里还是旧版本 —— 而用它做的"可复现安装"就复现了**错的**版本，
比没有锁更危险（看似有保障实则失效）。

判据（全部**离线**，进 CI）：
  ① lock 存在，且每个包条目都带 `--hash=sha256:`；
  ② **直接依赖版本一致**：requirements / requirements-dev 里每个 `name==ver`
     必须在 lock 里同版本出现（防"改了清单没重生成锁"）；
  ③ 反向：lock 里的包名不得重复。
（不校验"传递依赖是否完整"——那需要联网重解析；由生成脚本与人工在依赖变更时保证。）

判别力自检（``--selftest``）：三类注入（改版本 / 删条目 / 去哈希）都必须判红，
且真仓必须判绿。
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCK = os.path.join(ROOT, "requirements.lock")
REQ_FILES = ["requirements.txt", "requirements-dev.txt"]

RE_ENTRY = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<ver>[^\s\\]+)\s*\\?$")
RE_HASH = re.compile(r"--hash=sha256:[0-9a-f]{64}")

# 读文本单源（§128 轮 · 台账 N5）：与另两个守卫里的同名件逐字同构 ⇒ 转发到
# `tools/_lib.read_text`。这里取**宽松**档 `required=False`（缺文件返回空串）⇒
# 口径逐字不变；宽松在本守卫**不构成假绿**，因为它自己对空锁有兜底：
# `check_text` 首条判据即「requirements.lock 为空或不存在 ⇒ 判据失效」（实测 1 条问题）。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入


def _read(path: str) -> str:
    """宽松转发（缺文件 ⇒ 空串，交由本守卫的"空锁"判据判红；见上方注释）。"""
    return _lib.read_text(path, required=False)


def parse_directives(text: str) -> dict[str, str]:
    """从 requirements 文本里取直接依赖 {name(lower): version}。

    跳过注释 / 空行 / `-r` 引用 / 其它选项行。
    """
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)", line)
        if m:
            out[m.group(1).lower().replace("_", "-")] = m.group(2)
    return out


def parse_lock(text: str) -> tuple[dict[str, str], list[str]]:
    """解析 lock：返回 ({name: version}, [缺 hash 的行])。"""
    entries: dict[str, str] = {}
    missing_hash: list[str] = []
    lines = text.splitlines()
    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        m = RE_ENTRY.match(s)
        if not m:
            continue
        name = m.group("name").lower().replace("_", "-")
        entries[name] = m.group("ver")
        # 该条目要么本行带 hash，要么紧随的行带 hash
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if not (RE_HASH.search(s) or RE_HASH.search(nxt)):
            missing_hash.append(name)
    return entries, missing_hash


def check_text(lock_text: str, req_texts: dict[str, str]) -> list[str]:
    problems: list[str] = []
    if not lock_text.strip():
        return ["requirements.lock 为空或不存在 —— 判据已失效（%s）" % LOCK]

    entries, missing_hash = parse_lock(lock_text)
    if not entries:
        return ["requirements.lock 解析不出任何包条目 —— 结构变了？"]

    for name in missing_hash:
        problems.append("lock 条目缺 sha256：%s（--require-hashes 会拒绝安装）" % name)

    # ② 直接依赖版本一致
    for rel in REQ_FILES:
        for name, ver in parse_directives(req_texts.get(rel, "")).items():
            if name not in entries:
                problems.append("%s 里的 %s 未出现在 lock（改清单后须重生成："
                                "py -3 tools/_gen_requirements_lock.py）" % (rel, name))
            elif entries[name] != ver:
                problems.append("%s 声明 %s==%s，而 lock 里是 %s（锁已过期）"
                                % (rel, name, ver, entries[name]))

    # ③ 去重（解析成 dict 会掩盖重复，故显式再数一遍）
    seen: dict[str, int] = {}
    for raw in lock_text.splitlines():
        m = RE_ENTRY.match(raw.strip())
        if m:
            k = m.group("name").lower().replace("_", "-")
            seen[k] = seen.get(k, 0) + 1
    for k, n in seen.items():
        if n > 1:
            problems.append("lock 里 %s 出现 %d 次（重复条目）" % (k, n))
    return problems


def check(root: str) -> list[str]:
    lock_text = _read(os.path.join(root, "requirements.lock"))
    req_texts = {rel: _read(os.path.join(root, rel)) for rel in REQ_FILES}
    return check_text(lock_text, req_texts)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="依赖哈希锁守卫（G6）")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存注入，不改磁盘）")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    print("===== _verify_requirements_lock =====")
    lock_text = _read(os.path.join(root, "requirements.lock"))
    entries, _ = parse_lock(lock_text)
    print("  requirements.lock：%d 个包（全量传递依赖 + sha256）" % len(entries))

    problems = check(root)

    if args.selftest:
        req_texts = {rel: _read(os.path.join(root, rel)) for rel in REQ_FILES}

        def probe_version() -> bool:
            # 把 lock 里 Flask 的版本改掉 → 与清单不一致（⚠ lock 里包名保留 pip 报告的
            # 原大小写，如 `Flask`，故探针须忽略大小写）
            bad = re.sub(r"(?im)^flask==[^\s\\]+", "flask==0.0.0", lock_text)
            return bad != lock_text and bool(check_text(bad, req_texts))

        def probe_missing() -> bool:
            # 删掉 Flask 那条（含其 hash 行）
            bad = re.sub(r"(?im)^flask==[^\n]*\n(\s*--hash=sha256:[0-9a-f]{64}\n)?", "",
                         lock_text)
            return bad != lock_text and bool(check_text(bad, req_texts))

        def probe_no_hash() -> bool:
            bad = re.sub(r"(?m)^(\s*)--hash=sha256:[0-9a-f]{64}$", "", lock_text, count=1)
            return bad != lock_text and bool(check_text(bad, req_texts))

        probes = [
            ("直接依赖版本被改", probe_version),
            ("直接依赖条目被删", probe_missing),
            ("某条目缺哈希", probe_no_hash),
        ]
        if problems:
            problems.append("判别力自检失败：真仓本应零发现，实得 %d 条" % len(problems))
        bad_cnt = 0
        for label, fn in probes:
            try:
                r = bool(fn())
            except Exception as exc:                       # noqa: BLE001
                problems.append("判别力自检失败：探针「%s」异常 %r" % (label, exc))
                continue
            if r:
                bad_cnt += 1
            else:
                problems.append("判别力自检失败：探针「%s」未判红（判据恒真）" % label)
        if not problems:
            bad_cnt += 1
        else:
            problems.append("判别力自检失败：反向探针（真仓不应报警）未通过")
        print("  判别力自检：%d/%d 条注入均判红（含 1 条反向不误报）"
              % (bad_cnt, len(probes) + 1))

    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL " + p)
        return 1
    print("----- 结果：PASS（条目全带 sha256 · 直接依赖版本一致 · 无重复）-----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
