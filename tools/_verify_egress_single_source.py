# -*- coding: utf-8 -*-
"""出口单源守卫（§178 A-7 + A-13）——把 AGENTS 那句「HTTP 出口统一走 netguard」变成**会红的判据**。

为什么现在才有它
----------------
2026-11-03 入库的五视角审查（`docs/reports/多视角全面审查报告_20261102.md`，H2 / M8）指出两件事：

1. **收口没有机器判据**：AGENTS 写「新增网络请求不得直连 ``urlopen``」，但全仓唯一的强制是
   ``bandit -r src/monitor_tool web/backend/app``——`web/desktop_shell.py`、`tools/`、`packaging/`
   全在扫描面之外 ⇒ 新增裸出口没人拦，例外只存在于口头。
2. **`.mimosa/security-policy.json` 是一张没有出处的声明**：它写 ``maxRedirects: 0``、
   ``blockPrivateNetworks: true``，而 `netguard.py` 的「已知边界」段明写**这两样都不做**，
   且全仓**零代码 / 零守卫**引用过这个文件 ⇒ 读它的人会按假前提升级威胁模型。

⇒ 本守卫一次做三件事：**数出口**、**验出口层真的会拒**、**把声明钉到实现上**（A-13 的正解是
**改声明去追实现**，而不是把历史读数抹平）。

判据（行为级，不是"读源码文本做字面断言"——ADR-6）
--------------------------------------------------
* **① 出口单源**：AST 扫受控目录，凡"被调用的函数是 ``urlopen`` / ``*.urlopen``"或**绕过形态**
  （``getattr(mod, "urlopen")`` 取到再调）都算一处出口。允许的只有 `web/backend/app/netguard.py`
  本身（单源）与策略文件 `network.egressExemptions` 里**逐文件登记了站点数**的豁免。
  两个方向都咬：新增未登记 ⇒ 红；登记了但文件已不直连 / 数量不符 ⇒ 也红（**陈旧登记也是红**）。
* **② 出口层真的会拒**（真调用、不用替身）：坏 scheme 与非白名单主机必须在**发请求之前**被
  ``ValueError`` 拒掉（拿到 ``URLError`` 反而说明放行到了 ``urlopen`` ⇒ 判据不成立）；
  中文地址必须被转义、纯 ASCII 地址必须逐字节不变。⇒ "白名单写了但没接进 `open_guarded`"
  这种形状会被当场抓住，而替身层看不见的那一层（§175 / 陷阱 A26 的病根）在这里现形。
* **③ 声明 ⇄ 实现同键**：策略文件必须有 `network.implemented`，每个 flag 的取值必须与 ② 的
  **实测结果**一致；声明 false 的能力**不许**再以强制性键（``maxRedirects`` /
  ``blockPrivateNetworks``）留在 `network` 段，且必须有一句 `_已知边界` 说明为什么不做。

不在本守卫射程（如实登记，别当全覆盖）
--------------------------------------
重定向逐跳、DNS rebinding、网段阻断；以及 `src/monitor_tool` 之外由 **WPS 宏**自己发的 XHR
（那是模板里的 JS，Python AST 看不见 ⇒ 宏侧口径见 `docs/自动更新配置与运维手册.md`）。

用法：`py -3 tools/_verify_egress_single_source.py [--selftest]`；0=PASS / 1=FAIL / 2=SKIP。
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICY_REL = os.path.join(".mimosa", "security-policy.json")
SINGLE_SOURCE_REL = "web/backend/app/netguard.py"
#: 扫描面：顶层第一段在这些目录里的受控 .py 才参与核账。
SCAN_ROOTS = ("src", "web", "tools", "tests", "packaging")
#: 能力声明为"不做"时，network 段不许再出现对应的强制性键（否则读者会当成已强制）。
_FORBIDDEN_CLAIM_KEYS = {"perHopRedirectCheck": "maxRedirects",
                         "privateNetworkRangeBlock": "blockPrivateNetworks"}
#: 实测时递给出口层的白名单（**不放外网主机**，让"放行"必然暴露成一次真实失败）。
_PROBE_HOST_ALLOW = ("127.0.0.1",)


def _eprint(*lines) -> None:
    """打印兜底：中文 Windows 控制台默认 cp936，吐 ⇒/✗ 会 UnicodeEncodeError ⇒
    「守卫崩了」与「守卫判红」就分不开了（本仓常客，见陷阱清单）。"""
    for line in lines:
        try:
            print(line)
        except UnicodeEncodeError:
            print(str(line).encode("utf-8", "replace").decode("utf-8", "replace"))


def single_rel() -> str:
    """单源的仓库相对路径（正斜杠形态，与判据共用同一个常量）。"""
    return SINGLE_SOURCE_REL.replace("\\", "/")


def tracked_py() -> list[str]:
    """git 视角（含 `add -N` 的新文件）的受控 .py 清单。

    ⚠ 用 `git ls-files -co --exclude-standard` 而不是走目录树：新写的守卫在 `git add -N`
      之前就该被数到（本轮已被「新文档没入库 ⇒ 断链守卫判红」咬过两次，同一族）。
    """
    r = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"],
                       cwd=_ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return []
    out = []
    for f in r.stdout.splitlines():
        norm = f.replace("\\", "/")
        if norm.endswith(".py") and norm.split("/")[0] in SCAN_ROOTS:
            out.append(norm)
    return sorted(out)


def _is_egress_call(node: ast.Call) -> bool:
    """"真的把请求发出去"的形状：urlopen / build_opener，或 getattr 取它们。

    §514：netguard 为逐跳校验重定向改成 `build_opener(_GuardedRedirect(...)).open(...)`，
    "出口"的实现形态变了但**收口边界没变** ⇒ 判据同步认两种形态（不是放宽：全仓受控目录
    里出现任一形态仍只在单源文件里被允许，别处出现一律判红）。
    """
    fn = node.func
    names = ("urlopen", "build_opener")
    if isinstance(fn, ast.Attribute) and fn.attr in names:
        return True
    if isinstance(fn, ast.Name) and fn.id in names:
        return True
    # 绕过形态：getattr(mod, "urlopen"/"build_opener")（外层调 getattr，参数带字面量）
    name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
    if name == "getattr":
        return any(isinstance(a, ast.Constant) and a.value in names for a in node.args)
    return False


def egress_sites(files: list[str]) -> dict[str, int]:
    """每个文件的**出口站点数**（按文件计数而非按行号：行号会随无关改动漂移 ⇒ 登记必然失真）。"""
    hits: dict[str, int] = {}
    for rel in files:
        try:
            src = open(os.path.join(_ROOT, rel), encoding="utf-8").read()
        except (OSError, UnicodeDecodeError):
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue          # 语法坏由 ruff / pre-commit 拦，这里不重复判
        n = sum(1 for node in ast.walk(tree) if isinstance(node, ast.Call) and _is_egress_call(node))
        if n:
            hits[rel] = n
    return hits


def probe_netguard() -> dict[str, bool]:
    """**真调用**出口层，测它实际做了哪几件事（不用替身 ⇒ 替身层看不见的那层在这里现形）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("_netguard_probe",
                                                  os.path.join(_ROOT, SINGLE_SOURCE_REL))
    if spec is None or spec.loader is None:
        return {}
    ng = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ng)

    def _rejected(url: str, needle: str) -> bool:
        """只有"被出口层自己的 ValueError 点名拒掉"才算拒 ⇒ 网络层错误说明已经放行。"""
        try:
            ng.open_guarded(url, timeout=1.0, allow_hosts=_PROBE_HOST_ALLOW)
        except ValueError as exc:
            return needle in str(exc)
        except Exception:                        # noqa: BLE001 - 走到网络层 = 没拦住
            return False
        return False                             # 压根没抛 = 放行了

    ok_scheme = _rejected("ftp://127.0.0.1/x", "不允许的 scheme")
    ok_host = _rejected("http://evil.example.invalid/x", "不在白名单")
    res = {"schemeHostWhitelist": bool(ok_scheme and ok_host)}
    try:
        esc = ng.encode_iri("http://127.0.0.1/目录/安装包_2026.11.2.2034.exe")
        plain = ng.encode_iri("http://127.0.0.1/dir/pkg.exe")
        res["iriToUriEscape"] = bool("%" in esc and "目录" not in esc
                                     and plain == "http://127.0.0.1/dir/pkg.exe")
    except Exception:                            # noqa: BLE001
        res["iriToUriEscape"] = False
    # perHopRedirectCheck（SEC-09 同步）：行为实测逐跳校验（不发网络）——越界主机 + https→http 降级
    try:
        import urllib.request as _ur
        h = ng._GuardedRedirect(tuple(_PROBE_HOST_ALLOW))
        bad_host = False
        try:
            h.redirect_request(_ur.Request("http://127.0.0.1:1/x"), None, 302, "Found", {},
                               "http://evil.example.invalid/x")
        except ValueError as exc:
            bad_host = "不在白名单" in str(exc)
        downgrade = False
        try:
            h.redirect_request(_ur.Request("https://127.0.0.1:1/x"), None, 302, "Found", {},
                               "http://127.0.0.1:1/y")
        except ValueError as exc:
            downgrade = "降级" in str(exc)
        res["perHopRedirectCheck"] = bool(bad_host and downgrade)
    except Exception:                            # noqa: BLE001
        res["perHopRedirectCheck"] = False
    return res


def check(hits: dict[str, int], policy: dict, probed: dict[str, bool]) -> list[str]:
    """三条判据合成的**唯一核账函数** ⇒ `--selftest` 注入的是数据而不是代码路径。"""
    problems: list[str] = []
    net = (policy or {}).get("network") or {}
    src_rel = single_rel()

    # ① 出口单源
    allow = {str(e.get("file") or "").replace("\\", "/"): int(e.get("sites") or 0)
             for e in (net.get("egressExemptions") or [])}
    for f, n in sorted(hits.items()):
        if f == src_rel:
            continue
        if f not in allow:
            problems.append("未登记的出口：%s 有 %d 处 ⇒ 要么走 netguard.open_guarded，"
                            "要么在 policy 的 network.egressExemptions 逐文件登记并写理由" % (f, n))
        elif allow[f] != n:
            problems.append("出口数量与登记不符：%s 登记 %d 处、实数 %d 处 ⇒ "
                            "新增要登记，删掉要**同时**销账" % (f, allow[f], n))
    for f in sorted(allow):
        if f not in hits:
            problems.append("登记了出口但文件里已数不到：%s ⇒ 豁免条目要删掉（陈旧登记也是红，"
                            "否则豁免面只会越积越大）" % f)
    if hits.get(src_rel, 0) < 1:
        problems.append("单源 %s 里数不到出口（urlopen / build_opener）⇒ 扫描面或单源实现塌了 ⇒ **不许**把零发现当通过"
                        % src_rel)

    # ② 出口层实测
    for k in ("schemeHostWhitelist", "iriToUriEscape"):
        if not probed.get(k):
            problems.append("出口层实测失败：%s ⇒ 该能力现在**不成立**，不能只在策略里声称" % k)

    # ③ 声明 ⇄ 实现同键
    impl = net.get("implemented")
    if not isinstance(impl, dict):
        problems.append("policy 缺 network.implemented ⇒ 声明与实现之间没有对账面（A-13 的病根）")
    else:
        for k in ("schemeHostWhitelist", "iriToUriEscape"):
            if impl.get(k) is not probed.get(k):
                problems.append("network.implemented.%s 声明 %r，实测 %r ⇒ 两处必须一致"
                                % (k, impl.get(k), probed.get(k)))
        for k in ("perHopRedirectCheck", "privateNetworkRangeBlock", "dnsRebindingGuard"):
            if k not in impl:
                problems.append("network.implemented 缺 %s ⇒ 做没做都要**点名**，缺项就是漂移面" % k)
                continue
            if k in probed:
                # 有行为实测的能力（perHopRedirectCheck）：声明 ⇄ 实测必须一致（真做也如实登记）
                if impl.get(k) is not probed.get(k):
                    problems.append("network.implemented.%s 声明 %r，实测 %r ⇒ 两处必须一致"
                                    % (k, impl.get(k), probed.get(k)))
            elif impl[k] is True:
                problems.append("network.implemented.%s 写 true，但出口层没有对应实现 ⇒ 假声明" % k)
                continue
            claim = _FORBIDDEN_CLAIM_KEYS.get(k)
            if impl.get(k) is False and claim and claim in net:
                problems.append("%s 已声明不做（implemented.%s=false），network 段却还留着强制性键 "
                                "%s=%r ⇒ 读者会按它提升威胁模型" % (claim, k, claim, net.get(claim)))
        if any(impl.get(k) is False for k in _FORBIDDEN_CLAIM_KEYS) \
                and not str(net.get("_已知边界") or "").strip():
            problems.append("有 capability 声明为不做，却没有 network._已知边界 说明为什么 ⇒ "
                            "「不做」也要有出处")
    return problems


def load_policy() -> dict:
    """读安全策略文件（A-13 之后它**第一次**有了代码消费者）。"""
    path = os.path.join(_ROOT, POLICY_REL)
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def run_selftest() -> int:
    """判别力自检：九类注入，坏的必须红、干净输入必须绿（防恒真 + 防误报）。"""
    src_rel = single_rel()
    clean_hits = {src_rel: 1, "tools/_probe_a.py": 1}
    base_net = {
        "allowedProtocols": ["http:", "https:"],
        "allowedHosts": ["127.0.0.1", "localhost", "::1"],
        "egressExemptions": [{"file": "tools/_probe_a.py", "sites": 1, "reason": "回环探针"}],
        "implemented": {"schemeHostWhitelist": True, "iriToUriEscape": True,
                        "perHopRedirectCheck": False, "privateNetworkRangeBlock": False,
                        "dnsRebindingGuard": False},
        "_已知边界": "不逐跳 / 不按网段 / 不做 DNS rebinding，依据见 netguard 的已知边界段",
    }
    probed = {"schemeHostWhitelist": True, "iriToUriEscape": True}

    def pol(**over):
        return {"network": {**base_net, **over}}

    cases = [
        ("干净输入 → 必须判绿（防误报）", False, check(clean_hits, pol(), probed)),
        ("新增未登记的裸出口 → 必须判红", True,
         check({**clean_hits, "web/backend/app/new_thing.py": 1}, pol(), probed)),
        ("登记数 2 而实数 1 → 必须判红", True,
         check(clean_hits, pol(egressExemptions=[
             {"file": "tools/_probe_a.py", "sites": 2, "reason": "x"}]), probed)),
        ("陈旧豁免（文件已无出口）→ 必须判红", True,
         check({src_rel: 1}, pol(egressExemptions=[
             {"file": "tools/_gone.py", "sites": 1, "reason": "x"}]), probed)),
        ("单源塌掉（netguard 里数不到出口形态）→ 必须判红", True,
         check({"tools/_probe_a.py": 1}, pol(), probed)),
        ("出口层实测失败 → 必须判红", True,
         check(clean_hits, pol(), {"schemeHostWhitelist": False, "iriToUriEscape": True})),
        ("implemented 缺项 → 必须判红", True,
         check(clean_hits, pol(implemented={"schemeHostWhitelist": True,
                                            "iriToUriEscape": True}), probed)),
        ("声明 maxRedirects=0 而 implemented=false → 必须判红", True,
         check(clean_hits, pol(maxRedirects=0), probed)),
        ("『不做』却没写 _已知边界 → 必须判红", True,
         check(clean_hits, pol(**{"_已知边界": ""}), probed)),
    ]
    # implemented 与实测不一致（声明 true 但实测 false）也要咬 ⇒ 单列，键名直接点名
    cases.append(("声明 iriToUriEscape=true 而实测 false → 必须判红", True,
                  check(clean_hits, pol(), {"schemeHostWhitelist": True,
                                            "iriToUriEscape": False})))
    # §554 · SEC-09：perHopRedirectCheck 已有行为实测 ⇒ 声明 true+实测 true 必须判绿；不一致判红
    probed_hop = {**probed, "perHopRedirectCheck": True}
    cases.append(("perHopRedirectCheck 声明 true 且实测 true → 必须判绿（实现已存在）", False,
                  check(clean_hits, pol(implemented={"schemeHostWhitelist": True,
                                                     "iriToUriEscape": True,
                                                     "perHopRedirectCheck": True,
                                                     "privateNetworkRangeBlock": False,
                                                     "dnsRebindingGuard": False}),
                        probed_hop)))
    cases.append(("perHopRedirectCheck 声明 false 而实测 true → 必须判红（声明落后于实现）", True,
                  check(clean_hits, pol(), probed_hop)))

    bad = 0
    for name, want_red, got in cases:
        ok = bool(got) == want_red
        _eprint("  %s %s ‖ 发现 %d 条%s"
                % ("PASS" if ok else "FAIL", name, len(got),
                   "" if ok else "（期望%s）" % ("判红" if want_red else "判绿")))
        if not ok:
            bad += 1
            for g in got[:2]:
                _eprint("        · %s" % g[:150])
    _eprint("----- selftest：%d/%d 格符合预期 -----" % (len(cases) - bad, len(cases)))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="出口单源 + 声明⇄实现对账（§178 A-7 / A-13）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（纯内存注入，不读盘）")
    args = ap.parse_args()
    if args.selftest:
        return run_selftest()

    _eprint("===== _verify_egress_single_source =====")
    policy = load_policy()
    if not policy:
        _eprint("SKIP：策略文件不在场（%s）⇒ 没有核账基准 ⇒ **显式跳过**，不当通过" % POLICY_REL)
        return 2
    files = tracked_py()
    if not files:
        _eprint("SKIP：git 清单读不到受控 .py ⇒ 扫描面为空，**不许**把零发现当通过")
        return 2
    hits = egress_sites(files)
    probed = probe_netguard()
    if not probed:
        _eprint("FAIL：单源模块载不进来 ⇒ ② 的实测根本没做成（这是判据塌了，不是「没发现」）")
        return 1
    problems = check(hits, policy, probed)
    _eprint("  扫描面 %d 个 .py（%s）‖ 出口站点 %d 处 ‖ 实测：%s"
            % (len(files), "/".join(SCAN_ROOTS), sum(hits.values()),
               " ".join("%s=%s" % kv for kv in sorted(probed.items()))))
    for f, n in sorted(hits.items()):
        _eprint("    · %-52s %d 处%s" % (f, n, "（单源）" if f == single_rel() else "（已登记豁免）"))
    if problems:
        for p in problems:
            _eprint("  FAIL %s" % p)
        _eprint("----- 结果：FAIL（%d 条发现）-----" % len(problems))
        return 1
    _eprint("  PASS 出口只出现在单源与已登记豁免里（双向核数，含陈旧登记）")
    _eprint("  PASS 出口层实测：坏 scheme / 非白名单主机被 ValueError 点名拒掉；中文转义、ASCII 逐字节不动")
    _eprint("  PASS policy.network.implemented 与实测逐键一致；未做的能力已撤下强制性键并写明 _已知边界")
    _eprint("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    try:
        for _st in (sys.stdout, sys.stderr):
            getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
    except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响判定
        pass
    raise SystemExit(main())
