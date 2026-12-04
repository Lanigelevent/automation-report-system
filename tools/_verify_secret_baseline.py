#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""密钥基线守卫（W3-6 · §213）：入库文件里**不许出现新的具名凭证**。

为什么要有它
------------
台账 W3-6 的原话是「把密钥扫描进门禁」。本仓此前只有 `bandit`（它看的是代码写法，不看凭据
形状）与「不提交密钥」这条**口头纪律** —— 而口头纪律对「复制粘贴一次调试用的真实 token」没有
任何拦截力。本守卫把它变成可执行判据：**扫描结果 ⇄ 已审计基线**对账，新增即红。

引擎与口径（三条都是本轮实测定下来的，不是想当然）
--------------------------------------------------
引擎用 `detect-secrets`（钉在 `requirements-dev.txt`）。实测其必需依赖只有 pyyaml + requests，
两个都早在锁内 ⇒ 不引入新传递依赖，就能走 `_verify_release_artifacts` 判据 3 的「开发专用直接
依赖」豁免，不必等下次发版重做 SBOM —— §170 那次 pymupdf 把 CI 一路弄红到发版的坑，这里靠
**先量闭包**避开（不是靠运气）。

* **扫描面 = `git ls-files` 减去生成物**（锁 / SBOM / SHA256SUMS / 各类 `.baseline` / 遥测
  json / 视觉基线清单 / node_modules / `*.min.js` `*.map` / 打包 dist-info …）。
  为什么不直接用 `--all-files`：**实测它不按 git 清单走**，会把 `.venv`、`node_modules`、
  `.mimosa`、`logs/` 全扫进来 ⇒ 3802 条命中里绝大多数来自根本不入库的第三方缓存 —— 那不是
  「更严格」，那是**没人会读的噪声**（噪声门禁用一轮就被人放宽）。
* **关掉两个通用高熵插件**（`Base64HighEntropyString` ‖ `HexHighEntropyString`）：实测全插件
  口径在入库面上命中 59 条，其中 **54 条是内容哈希**（`_mutation_baseline.json` 22 ‖ 视觉基线
  清单 10 ‖ `sampling.py` 形状常量 8 …）。那些文件每轮重生成就会漂移 ⇒ 写进基线等于「要么常红
  要么常改基线」，两条都是判据死亡。具名凭证检测器（AWS / GitHub / GitLab / Slack / Stripe /
  JWT / PrivateKey / BasicAuth / Artifactory / …）与 KeywordDetector **全开**（实测 CLI 默认集
  就含 KeywordDetector，在场 27 个插件；关掉那两个通用高熵后 25 个。加 `--force-use-all-plugins`
  只为防"以后升级时新增检测器默认不开"，实测两种口径在本仓读数相同 ⇒ 不是为了扩大覆盖面）。
* 🔴 **子进程必须钉在 UTF-8，否则这条判据会静默假绿**（本轮最大的发现，一手取证）：
  detect-secrets 读文件走 `_get_lines_from_file` 里的裸 `with open(filename)` —— **不传 encoding**
  ⇒ 用 `locale.getpreferredencoding()`。中文 Windows 上那是 cp936 ⇒ 任何**含中文的 UTF-8 文件**
  读到非 cp936 字节就抛 `UnicodeDecodeError`，而它被 `except UnicodeDecodeError: return`
  （源码注释写的是 "We flat out ignore binary files"）**整文件丢弃，stderr 一个字都不打**。
  对照实测（同样四条命令、同样的字节，只差子进程环境）：
      locale（不设 PYTHONUTF8）⇒ 命中 0 条 ‖ PYTHONUTF8=1 ⇒ 命中 4 条
  ⇒ 「0 命中」在这里意味着「**没扫**」，不是「干净」。⇒ 本守卫给子进程钉 `PYTHONUTF8=1`
  + `PYTHONIOENCODING=utf-8`，并用 `--selftest` 的 S9 做 A/B（把钉住的环境摘掉再扫一次，
  必须**少**命中才说明这层钉子是承重的、不是装饰）。本仓入库文件大量含中文，这条不是学究气。
* **现仓实测（§511 重生成）**：严格桶 **33 条 / 13 个文件**、生成物桶 **240 条 / 3 个文件**
  （后者按文件指纹登记，不逐条入基线）。严格桶 33 条逐条读过原文，全部是**哈希/证书指纹/
  测试替身口令/字符集常量**，没有一条是真凭据；其中 4 条 `Secret Keyword` 属于同一批旧基线
  （`.gitea/workflows/ci.yml` ‖ `web/backend/app/tplconfig.py` ‖ `tests/test_signing.py` 两处），逐条审计后写进
  `.secrets.baseline` —— 四条都是**变量名里有 KEY/TOKEN 而值不是凭据**的形状（不是漏网的密钥）。
  基线非空是好事：它同时证明引擎在这条口径下**真的读到了东西**（空基线 + 空命中是两种世界，
  前者要靠注入实证区分，见 `--selftest`）。四条的审计结论（都读的是**原文**，不是引擎行号；
  ⚠ 这里刻意**不抄赋值形态** —— 抄进扫描面里的文档就会给自己新增三条待审计命中，本轮实测踩过）：
      `.gitea/workflows/ci.yml`（原文 1964 ‖ 2104 两处同值）= 流水线里对 `SIGN_CERT_PASSWORD`
          的**密钥引用**（`${{ secrets.… }}`），仓内没有那枚口令的明文 ⇒ 合成一条
      `tests/test_signing.py:271` = 单测里把 password 传成 `pw` 这个替身值
      `tests/test_signing.py:522` = e2e 现造临时 CA 时用的一次性口令（只活在临时目录里）
      `web/backend/app/tplconfig.py:44` = 环境变量名的**后缀常量**（值就是 `_KEY` 这四个字符）
* ⚠ **引擎报的行号不是原文行号**（本轮一手取证）：YAML transformer 把 `ci.yml` 从 2285 行塌成
  1076 行 ⇒ 基线里那条报的行号在原文对不上（原文那个位置是 `run` 的块标量起始行，真命中在
  1964/2104）。**同一轮的活证据**：本守卫给 `ci.yml` 加了 35 行之后，引擎报的行号从 1722 漂到
  1757，而**哈希没变 ⇒ 判据照旧不误报** —— 这正是比对键里不放行号的理由（S8 用"同一条密钥挪行
  ⇒ 判定不变"把它钉成判据而不是说法）。
* ⚠ **诚实边界（§511 起改善，但仍不许读成「全覆盖」）**：通用高熵插件（Base64 / Hex）**已开启**，
  「没有任何具名格式的不透明随机串」从此进入覆盖面。代价是清单类文件每轮重生成都会漂移，
  故配套新增**生成物桶**（`GENERATED_BUCKETS`）：桶成员按**整文件 sha256** 比对 ——
  内容变 ⇒ 只报「待刷新」，**不判红**；桶内只放过高熵类型，出现具名关键词照样判红。
  **桶只准登记「内容是哈希/清单」的文件**，源码/配置/文档一律走严格桶（S12~S15 是它的判据）。
  仍不在覆盖面内：把真凭据写进**已被登记为桶**的清单文件（只能靠关键词类兜住 + 人工评审）——
  所以登记桶时必须在常量表里写明理由，且新增登记要走评审。
* 同样不在覆盖面内：已进过历史提交、后来删掉的密钥（本守卫扫的是**当前工作树**，不是历史；
  历史扫描是一次性动作，做过的那次记在台账，不在这里冒充常驻能力）。

判什么（五条，每条都有 `--selftest` 注入实证）
----------------------------------------------
1. **新命中 ⇒ 判红**：现实扫描结果里出现基线没有的 `(文件, 类型, 秘密哈希)` ⇒ 红并**逐条点名**。
   键里**故意不含行号**：行号会因无关编辑漂移 ⇒ 拿行号做键会让守卫要么常红要么常绿。
   基线里有、现实已不再命中的条目**不判红**（只提示收敛）—— 删掉一个假阳性不该被罚。
2. **取数失败一律判红，绝不读成 0 命中**。本轮实测到三种「假绿」形状，全部由这条挡住：
   ① `--string` 模式打印的是插件清单**不是 JSON**（把它当扫描结果 = 什么都没有）；
   ② `--disable-plugin` 传错形态（`module:Class` 或不存在的类名）⇒ **CLI rc=2、stdout 空**
      ⇒ 只看命中数就是「0 命中 = 干净」；
   ③ 绕过 CLI 直接调库 `scan_file(filename)`：插件没注册时它 `log.error('No plugins to scan
      with!')` 然后**正常返回**（一手实测：读了签名、也跑了这条分支）⇒ 恒 0 命中。
   ⇒ 任何一批 `rc != 0`、输出不是 JSON、或 JSON 里没有 `results` 键 ⇒ 抛 `ScanFailure` ⇒ 判红。
3. **扫描面上的文件必须在盘上**：`detect-secrets` 对不存在的路径**静默跳过**（读源码确认：
   既不是文件也不是目录时落进 `os.walk` 分支 ⇒ 什么都不产生）。跟踪文件被删却没 `git rm` 时，
   `git ls-files` 仍会列出它 ⇒ 少扫 = 假绿 ⇒ 判红并点名。
4. **防恒真下限**：扫描面 < `MIN_SCANNED` ⇒ 判红。`git ls-files` 取不到 / 剔除规则被改宽时会
   静默变绿，那正是本仓最忌的「覆盖面塌成 0 还打印全部一致」（陷阱 B 组那条同形事故）。
5. **不许用官方那个以 `pragma` 起头的逐行豁免标记**：跟踪文件里出现它 ⇒ 判红并点名。
   它是 detect-secrets 的官方出口，实测**确实**生效（探针：同一条凭据带上那个标记后引擎不再
   返回命中）—— 而"命中消失"正是本守卫最忌的形状：它绕过"必须逐条审计"那一步，且**只有这一行**
   的比对真值被抹掉，基线里连痕迹都不留。要豁免只有两条明路：
   ① **改写**（文档 prose 不必抄 `KEY = "value"` 这种形态，写「password 传 "pw"」就够了）；
   ② **进基线**（代码里确实是假阳性时 `--write-baseline`，并把理由写进提交说明）。
   ⇒ 两条都会留下读得懂的痕迹，逐行豁免不会。⚠ 标记本体在本文件里是**拼接**出来的
   （`PRAGMA_MARKER`），否则这条判据会把**自己的注释**数进去（本仓第 5 次同形事故）。

环境缺失（`detect-secrets` 不可导入）⇒ **退出码 2 显式跳过并说明**，绝不当通过（AGENTS 铁律 2）。

用法
----
    py -3 tools/_verify_secret_baseline.py                  # 校验（新命中 ⇒ 判红）
    py -3 tools/_verify_secret_baseline.py --selftest       # 11 格注入实证（临时目录，不动真仓）
    py -3 tools/_verify_secret_baseline.py --write-baseline # 用同一实现重生成 .secrets.baseline

`--write-baseline` 与校验**共用同一个扫描面定义与同一套插件集**（口径写两份必然漂移；
`_verify_cov_thresholds_locked` 那类「自检验的是另一组数字」的假绿就是这么来的）。
生成后**必须逐条确认是误报再提交**；把新命中悄悄盖上基线 = 判据自杀。

退出码：0 = 无新密钥；1 = 判红；2 = 引擎缺失（显式 SKIP，不是通过）。
"""
from __future__ import annotations

# 控制台编码兜底（中文 Windows 控制台默认 cp936；打印中文/符号会 UnicodeEncodeError
# ⇒ 「守卫崩了」与「判红了」不可分。判定不看解码后的文本，只看 rc 与 JSON 结构）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

BASELINE_REL = ".secrets.baseline"
VENV_PY = os.path.join(_ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
BATCH = 200                  # 单批文件数：太大 → 命令行超 Windows 上限；太小 → 进程开销
MIN_SCANNED = 800            # 防恒真下限（§213 实测：入库 1096 − 生成物 135 = 961）

#: 通用高熵插件**默认开启**（§511 · OPT-7 落地）：漂移不再靠"关掉插件"回避，改由生成物桶
#: 按文件指纹吸收。⚠ 这个变量与 `--disable-plugin` 通道都保留：自检要注入"关插件"对照臂，
#: 将来若需临时止血也可改回（改回来等于放弃「不透明随机串」的覆盖，代价见 docstring）。
DISABLED_PLUGINS: tuple[str, ...] = ()

#: 生成物桶：**按整文件指纹（sha256）**比对的已登记文件 —— 不逐条比命中。
#: 为什么需要（OPT-7）：这些文件的内容本身就是哈希清单，每轮扩面/重录都会增删条目
#: ⇒ 逐条比必然常红，那是判据死亡而不是严格。桶内**只放过高熵类型**；
#: 出现具名关键词类命中照样判红（真凭据兜底：清单文件里不该有 password/token）。
#: ⚠ 只准登记"内容是哈希/清单"的文件；源码、配置、文档一律走严格桶（见 S14）。
GENERATED_BUCKETS: dict[str, str] = {
    "tools/_mutation_baseline.json": "变异基线：每轮扩面都增删哈希",
    "tests/visual_baseline/manifest.json": "视觉回归基线清单：截图重录即变",
    "tools/external_tools.json": "外部工具下载哈希清单：工具升级即变",
}

#: 桶内允许的命中类型（其余一律判红）
BUCKET_ALLOWED_TYPES = ("Hex High Entropy String", "Base64 High Entropy String")

#: 桶只接受这个后缀：登记表是**治理面**，有人把 `.py`/`.md` 塞进来就等于开了后门
#: （那些文件本该走严格桶）。形态校验见 `_bucket_shape_problem`。
BUCKET_SUFFIX = ".json"

#: detect-secrets 官方的逐行豁免标记（判据 5 专门拦它）。**故意拼接**写：本守卫要扫全仓文本，
#: 若把字面量原样写在自己的注释里，判据就会把自己数进去（本仓第 5 次同形事故）。
PRAGMA_MARKER = "pragma: " + "allowlist secret"

#: 生成物：内容哈希 / 摘要 / 遥测 / 打包清单 ⇒ 不是凭据，也不该进基线
#: （每轮重生成就会漂移 ⇒ 进了基线就是「要么常红要么常改」）
GENERATED_RE = re.compile(
    r"(^requirements[^/]*\.(txt|lock)$|^\.secrets\.baseline$"
    r"|/SHA256SUMS[_.]|/SBOM[_.]|\.baseline/|\.cdx\.json$|cyclonedx\.json$"
    r"|/tests/visual_baseline/|/node_modules/|\.min\.js$|\.map$"
    r"|package-lock\.json$|/dist-info/|\.tsbuildinfo$)", re.I)


class ScanFailure(RuntimeError):
    """取数失败（引擎 / CLI / 输出形态 / 扫描面形状）⇒ 判红，绝不读成「没有密钥」。"""


def _norm(p: str) -> str:
    """路径归一（Windows 反斜杠 ⇄ git 正斜杠 ⇒ 同一个文件在基线里只有一个键）。"""
    return p.replace("\\", "/")


def _child_env(locale_arm: bool = False) -> dict[str, str]:
    """子进程环境：**钉死 UTF-8**（不钉 = 中文 Windows 上整文件不扫，理由见模块 docstring）。

    :param locale_arm: `--selftest` 的 A/B 反向对照臂 —— 强制 cp936，复现「含中文的 UTF-8
      文件被当二进制静默丢弃」那一侧。生产路径永远走默认（钉住）。
    """
    base = dict(os.environ)
    if locale_arm:
        base.update({"PYTHONUTF8": "0", "PYTHONIOENCODING": "cp936"})
    else:
        base.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    return base


def tracked_files(root: str) -> list[str]:
    """`git ls-files` 的入库清单；取不到 ⇒ 返回空表（由判据 4 处理，不静默放行）。"""
    p = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True)
    if p.returncode != 0:
        return []
    return [_norm(f.decode("utf-8", errors="replace"))
            for f in p.stdout.split(b"\0") if f]


def scan_targets(root: str) -> tuple[list[str], int, list[str]]:
    """(要扫的文件, 被剔掉的生成物数, 清单里但不在盘上的文件)。

    扫描面**只有一处定义** ⇒ 校验与重生成同源；第三项服务判据 3。
    """
    files = tracked_files(root)
    keep = [f for f in files if not GENERATED_RE.search(f)]
    missing = [f for f in keep
               if not os.path.isfile(os.path.join(root, f.replace("/", os.sep)))]
    return keep, len(files) - len(keep), missing


def find_pragmas(root: str, paths: list[str]) -> list[tuple[str, int]]:
    """扫描面里出现逐行豁免标记的位置（判据 5）。

    为什么值得为此多读一遍盘：那个标记是 detect-secrets 的官方出口，实测生效后**引擎根本不返回
    命中** ⇒ 走基线比对永远看不到它（比"未审计的新命中"更安静）。⇒ 出现即点名，要豁免请走
    改写或进基线这两条**留痕**的路（理由写在模块 docstring 的判据 5）。
    """
    hits: list[tuple[str, int]] = []
    marker = PRAGMA_MARKER.encode("utf-8")
    for rel in paths:
        try:
            with open(os.path.join(root, rel.replace("/", os.sep)), "rb") as fh:
                for n, line in enumerate(fh, 1):
                    if marker in line:
                        hits.append((rel, n))
        except OSError:
            continue          # 缺文件另有判据 3 兜（这里不重复报，也不静默放行整条判据）
    return hits


def _engine_python() -> str | None:
    """能 `import detect_secrets` 的解释器；都没有 ⇒ None（上层显式 SKIP）。"""
    cands = [VENV_PY, sys.executable] if os.path.isfile(VENV_PY) else [sys.executable]
    for py in cands:
        if subprocess.run([py, "-c", "import detect_secrets"],
                          capture_output=True).returncode == 0:
            return py
    return None


def _engine_version(py: str) -> str:
    """引擎版本，只写进基线给人看（比对不依赖它）。取不到 ⇒ unknown，不抛。"""
    q = subprocess.run([py, "-m", "detect_secrets", "--version"], capture_output=True)
    return q.stdout.decode("utf-8", errors="replace").strip() if q.returncode == 0 else "unknown"


def scan(root: str, py: str, paths: list[str],
         plugins: tuple[str, ...] = DISABLED_PLUGINS,
         extra: tuple[str, ...] = (),
         env: dict[str, str] | None = None) -> list[dict]:
    """按批跑 CLI 扫描。任何一批取数不正常 ⇒ 抛 `ScanFailure`（判据 2）。

    :param plugins: 关闭的插件类名（自检注入坏配置用；生产走模块默认值）。
    :param extra: 附加 CLI 参数（自检注入坏形态用）。
    :param env: 子进程环境；None ⇒ `_child_env()`（钉 UTF-8）。自检传反向对照臂。
    """
    if not paths:
        raise ScanFailure("扫描面为空 ⇒ 不许读成 0 命中")
    run_env = env if env is not None else _child_env()
    args = ["-m", "detect_secrets", "scan", "--force-use-all-plugins"]
    for pl in plugins:
        args += ["--disable-plugin", pl]
    args += list(extra)
    found: list[dict] = []
    for i in range(0, len(paths), BATCH):
        batch = paths[i:i + BATCH]
        q = subprocess.run([py, *args, *batch], cwd=root, capture_output=True, env=run_env)
        if q.returncode != 0:
            raise ScanFailure("第 %d 批 CLI rc=%d（stderr 尾部：%s）" % (
                i // BATCH, q.returncode,
                q.stderr.decode("utf-8", errors="replace")[-160:].replace("\n", " ")))
        try:
            data = json.loads(q.stdout.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise ScanFailure("第 %d 批输出不是 JSON（%s）" % (i // BATCH, exc)) from exc
        if not isinstance(data, dict) or "results" not in data:
            raise ScanFailure(
                "第 %d 批输出里没有 results 键 ⇒ 形态不对，不读成 0 命中" % (i // BATCH))
        for f, items in data["results"].items():
            for it in items:
                found.append({"file": _norm(f), "type": it.get("type"),
                              "hash": it.get("hashed_secret"), "line": it.get("line_number")})
    return found


def _file_sha256(path: str) -> str:
    """整文件指纹（生成物桶的比对单位）。"""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_bucket_prints(root: str) -> dict[str, str]:
    """读基线里登记的生成物桶指纹（`settings.generated_buckets`）；缺 ⇒ 空表。

    ⚠ 空表 ≠ 通过：`check` 对每个登记的桶都要求有指纹，缺就是判红（S15）。
    """
    p = os.path.join(root, BASELINE_REL)
    if not os.path.isfile(p):
        return {}
    with open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    got = (data.get("settings") or {}).get("generated_buckets") or {}
    return {_norm(k): str(v) for k, v in got.items()}


def _bucket_shape_problem(root: str, rel: str) -> str:
    """桶登记项的**形态**校验；返回问题串（空 = 合格）。

    为什么需要：桶按"整文件指纹"放过内容变化 ⇒ 若允许把源码/文档登记成桶，
    就等于给它们开了"内容随便变都不红"的后门。所以桶只接受 **JSON 清单**
    （顶层 dict / list）——内容本身就是哈希/索引的那类文件。
    """
    if not rel.lower().endswith(BUCKET_SUFFIX):
        return "%s：桶只接受 %s（源码/文档一律走严格桶）" % (rel, BUCKET_SUFFIX)
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        return "%s：读不成 JSON（%s: %s）" % (rel, type(exc).__name__, str(exc)[:80])
    if not isinstance(data, (dict, list)):
        return "%s：顶层必须是 dict 或 list（当前 %s）" % (rel, type(data).__name__)
    return ""


def _keys(items: list[dict]) -> set[tuple[str, str, str]]:
    """比对键 = (文件, 类型, 秘密哈希)。行号**故意不进键**（判据 1 的理由写在 docstring）。"""
    return {(it["file"], str(it["type"]), str(it["hash"])) for it in items}


def load_baseline(root: str) -> set[tuple[str, str, str]] | None:
    """读已审计基线；文件不存在 ⇒ None（由判据 1 的缺失分支处理）。"""
    p = os.path.join(root, BASELINE_REL)
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    return {(_norm(f), str(it.get("type")), str(it.get("hashed_secret")))
            for f, items in (data.get("results") or {}).items() for it in items}


def check(root: str, min_scanned: int = MIN_SCANNED,
          plugins: tuple[str, ...] = DISABLED_PLUGINS,
          extra: tuple[str, ...] = (),
          env: dict[str, str] | None = None,
          buckets: dict[str, str] | None = None) -> tuple[int, list[str], dict]:
    """现取扫描 ⇄ 基线对账。返回 (退出码, 说明行, 读数)。

    :param buckets: 生成物桶（默认 `GENERATED_BUCKETS`）；自检传 `{}` 或合成表。
    """
    py = _engine_python()
    if py is None:
        return 2, ["[SKIP] 引擎缺失：detect-secrets 不可导入（它钉在 requirements.lock 的"
                   " **开发面**）。本机请 `pip install --require-hashes -r requirements.lock`；"
                   "CI 两个 job 都按锁装 ⇒ 常态可见。⚠ 这条 SKIP **不是通过**（铁律 2）。"], {}
    targets, skipped, missing = scan_targets(root)
    if len(targets) < min_scanned:
        return 1, ["判红：扫描面只有 %d 个文件（下限 %d）⇒ 要么 `git ls-files` 取不到、"
                   "要么剔除规则被改宽了。窄面 / 空面不许读成「没有密钥」。"
                   % (len(targets), min_scanned)], {}
    if missing:
        return 1, ["判红：扫描面上有 %d 个跟踪文件不在盘上（前 5 个：%s）⇒ detect-secrets 对"
                   "不存在的路径**静默跳过**，少扫的这部分永远不会命中（判据 3）。"
                   % (len(missing), "、".join(missing[:5]))], {}
    bucket_map = GENERATED_BUCKETS if buckets is None else buckets
    tset = set(targets)
    off_scope = [f for f in bucket_map if f not in tset]
    if off_scope:
        return 1, ["判红：生成物桶登记的文件不在扫描面（%s）⇒ 文件被删/被 GENERATED_RE 剔除，"
                   "或路径写错 —— 登记失效不许静默（那等于桶消失了却还当它在）"
                   % "、".join(sorted(off_scope))], {}
    shape = [p for p in (_bucket_shape_problem(root, f) for f in bucket_map) if p]
    if shape:
        return 1, ["判红：生成物桶登记形态不合法：%s" % "；".join(shape)], {}
    pragmas = find_pragmas(root, targets)
    if pragmas:
        return 1, ["判红：扫描面里 %d 处用了官方逐行豁免标记（判据 5）——它让引擎**根本不返回**命中，"
                   "基线比对看不见它，等于绕过「必须逐条审计」。前 5 处：%s"
                   % (len(pragmas), "、".join("%s:%d" % (f, n) for f, n in pragmas[:5]))], {}
    try:
        baseline = load_baseline(root)
    except (json.JSONDecodeError, OSError) as exc:
        return 1, ["判红：%s 读不出结构（%s）⇒ 基线取数失败，不读成「没有密钥」"
                   % (BASELINE_REL, exc)], {}
    if baseline is None:
        return 1, ["判红：缺 %s ⇒ 没有可比对的已审计基线（用 --write-baseline 生成后逐条看，"
                   "别直接把新结果盖上去了事）。" % BASELINE_REL], {}
    try:
        found = scan(root, py, targets, plugins=plugins, extra=extra, env=env)
    except ScanFailure as exc:
        # 判据 2：取数失败在这里就变成"看得见的红"——不往外抛 ⇒ 门禁拿到的 rc 恒有意义
        # （抛出去也行，但"守卫崩了"与"判红了"在 CI 日志里会长得一样，本仓吃过这个亏）。
        return 1, ["判红：取数失败 ⇒ 不读成「没有密钥」（判据 2）：%s" % exc], {}
    bset = {_norm(f) for f in bucket_map}
    b_hits = [it for it in found if _norm(it["file"]) in bset]
    found = [it for it in found if _norm(it["file"]) not in bset]
    now = _keys(found)
    new = sorted(now - baseline)
    gone = sorted(baseline - now)
    bad_bucket = [it for it in b_hits if str(it["type"]) not in BUCKET_ALLOWED_TYPES]
    prints = load_bucket_prints(root)
    no_print = sorted(f for f in bucket_map if not prints.get(_norm(f)))
    stale = sorted(f for f in bucket_map
                   if prints.get(_norm(f))
                   and _file_sha256(os.path.join(root, f)) != prints[_norm(f)])
    stats = {"入库": len(targets) + skipped, "剔除生成物": skipped, "扫描面": len(targets),
             "现命中": len(now), "基线": len(baseline), "新命中": len(new), "已消失": len(gone),
             "逐行豁免": len(pragmas), "桶文件": len(bucket_map), "桶命中": len(b_hits),
             "桶待刷新": len(stale), "桶缺指纹": len(no_print)}
    lines = ["  扫描面 %d / 入库 %d（另剔生成物 %d）‖ 现命中 %d ‖ 基线 %d ‖ 新命中 %d ‖ 已消失 %d"
             " ‖ 逐行豁免标记 %d"
             % (stats["扫描面"], stats["入库"], stats["剔除生成物"], stats["现命中"],
                stats["基线"], stats["新命中"], stats["已消失"], stats["逐行豁免"])]
    if DISABLED_PLUGINS:
        lines.append("  · 已关通用高熵插件 %s ⇒ 不覆盖无具名格式的不透明随机串"
                     "（代价见本文件 docstring 的诚实边界）" % "、".join(DISABLED_PLUGINS))
    else:
        lines.append("  · 高熵插件已开启（Base64/Hex）⇒ 不透明随机串在覆盖范围内；"
                     "清单类漂移由生成物桶按文件指纹吸收")
    if bucket_map:
        lines.append("  · 生成物桶 %d 个（按文件指纹比对，不逐条比命中）：桶内命中 %d 条"
                     " ｜ 待刷新 %d ｜ 缺指纹 %d"
                     % (len(bucket_map), len(b_hits), len(stale), len(no_print)))
        if stale:
            lines.append("  · 桶待刷新（内容变了，**不判红**；--write-baseline 收敛并留痕）：%s"
                         % "、".join(stale))
        if bad_bucket:
            for it in bad_bucket:
                lines.append("  🔴 桶内非高熵命中：%-24s %-40s %s"
                             % (it["type"], it["file"], str(it["hash"])[:12] + "…"))
    if new:
        lines.append("  🔴 未审计的新命中（逐条点名）：")
        for f, t, h in new:
            lines.append("     %-24s %-56s %s…" % (t, f, h[:12]))
        lines.append("  处置：**先确认是不是真凭据** ⇒ 是就立刻作废并轮换、再从源头删掉；"
                     "确认是误报才 `--write-baseline`，并把理由写进提交说明（不许默默扩基线）。")
    if gone:
        lines.append("  · 基线里有 %d 条现实已不再命中（不判红；顺手 --write-baseline 收敛）"
                     % len(gone))
    if no_print:
        lines.append("  🔴 生成物桶缺指纹登记（%s）⇒ 跑 --write-baseline 并把桶内内容逐条确认"
                     % "、".join(no_print))
    red = bool(new) or bool(bad_bucket) or bool(no_print)
    return (1 if red else 0), lines, stats


def write_baseline(root: str, min_scanned: int = MIN_SCANNED,
                   buckets: dict[str, str] | None = None) -> tuple[int, list[str]]:
    """用**同一套**扫描面与插件集重生成基线（口径写两份必然漂移 ⇒ 生成与校验必须同源）。

    生成物桶的文件**不逐条进 results**（那是每轮会变的噪声），只登记整文件 sha256
    （`settings.generated_buckets`）；桶内命中数写进说明供人核对。
    """
    py = _engine_python()
    if py is None:
        return 2, ["[SKIP] 引擎缺失（同 check）⇒ 不写基线（空口径写出的基线会让后续恒绿）"]
    targets, skipped, missing = scan_targets(root)
    if len(targets) < min_scanned:
        return 1, ["判红：扫描面 %d < 下限 %d ⇒ 不写基线（窄面上写出的基线让后续恒绿）"
                   % (len(targets), min_scanned)]
    if missing:
        return 1, ["判红：扫描面上有 %d 个跟踪文件不在盘上（前 5：%s）⇒ 不写基线"
                   % (len(missing), "、".join(missing[:5]))]
    pragmas = find_pragmas(root, targets)
    if pragmas:
        return 1, ["判红：扫描面里 %d 处逐行豁免标记（前 5：%s）⇒ 不写基线：写出来的基线会把那些行"
                   "当成「已审计」，而那几行引擎本来就不返回命中（判据 5）"
                   % (len(pragmas), "、".join("%s:%d" % (f, n) for f, n in pragmas[:5]))]
    found = scan(root, py, targets)
    bucket_map = GENERATED_BUCKETS if buckets is None else buckets
    off = sorted(f for f in bucket_map if f not in set(targets))
    if off:
        return 1, ["判红：生成物桶登记的文件不在扫描面（%s）⇒ 不写基线（写出来就是一张缺条目的基线）"
                   % "、".join(off)]
    shape = [p for p in (_bucket_shape_problem(root, f) for f in bucket_map) if p]
    if shape:
        return 1, ["判红：生成物桶登记形态不合法（不写基线）：%s" % "；".join(shape)]
    bset = {_norm(f) for f in bucket_map}
    b_hits = [it for it in found if _norm(it["file"]) in bset]
    found = [it for it in found if _norm(it["file"]) not in bset]
    results: dict[str, list[dict]] = {}
    for it in found:
        results.setdefault(it["file"], []).append(
            {"type": it["type"], "filename": it["file"], "hashed_secret": it["hash"],
             "is_verified": False, "line_number": it["line"]})
    _inv = ("python -m detect_secrets scan --force-use-all-plugins "
            + "".join("--disable-plugin %s " % pl for pl in DISABLED_PLUGINS)
            + "<扫描面，每批 %d 个文件>" % BATCH)
    doc = {
        "version": _engine_version(py),
        "settings": {
            "engine_invocation": _inv,
            "plugins_disabled_by_this_guard": list(DISABLED_PLUGINS),
            "generated_buckets": {f: _file_sha256(os.path.join(root, f)) for f in sorted(bucket_map)},
            "generated_bucket_policy": "整文件指纹比对：内容变化不判红（桶待刷新可见），"
                                       "桶内只放过高熵类型；具名关键词类命中照样判红",
            "scan_scope": "git ls-files 减去生成物（定义在本守卫的 GENERATED_RE）",
            "comparison_key": "严格桶 = (文件, 类型, 秘密哈希)；生成物桶 = 整文件 sha256"
                              "（行号两边都不参与判定）",
            "line_number_caveat": "行号来自引擎**变换后**的流，不是原文行号：YAML transformer 会把 "
                                  ".gitea/workflows/ci.yml 从 2285 行塌成 1076 行 ⇒ 基线里那条 ci.yml "
                                  "报 1722，而原文 1722 行是 `run: |`（真正的命中在 1964/2104 的 "
                                  "`SIGN_CERT_PASSWORD: ${{ … }}`）。⇒ 审计要看原文，别照着行号下结论"
                                  "（这正是比对键不含行号的原因之一）。",
            "empty_is_expected": "results 为空表是**合法状态**（一条都没审计过），"
                                 "不等于判据失效 —— 判据靠 --selftest 的注入实证，不靠条目数；"
                                 "现仓条数见每次运行的首行读数",
            "note": "本文件由 tools/_verify_secret_baseline.py --write-baseline 生成；"
                    "新增命中不会被本文件自动放行，但把新结果盖上基线 = 判据自杀，"
                    "必须先逐条确认是误报。",
        },
        "results": dict(sorted(results.items())),
    }
    with open(os.path.join(root, BASELINE_REL), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return 0, ["已写 %s：严格桶 %d 条 / %d 个文件（扫描面 %d ‖ 剔除生成物 %d）"
               "（另 %d 条落在生成物桶 %d 个，按文件指纹登记，不逐条入基线）"
               "⇒ **逐条确认**是误报再提交"
               % (BASELINE_REL, len(found), len(results), len(targets), skipped,
                  len(b_hits), len(bucket_map))]


def _selftest() -> int:
    """11 格注入实证。本仓规矩：不往真仓塞坏文件再还原 ⇒ 全部在临时 git 仓库里做。"""
    ok = True
    # 自检用的**假**凭据。字面量与变量名都刻意避开「关键字 = 值」的相邻形态：本文件入库后就
    # 在自己的扫描面里，抄一遍凭据形状 = 给基线凭空加几条待审计命中（本轮实测踩过；判据 5 那段
    # 讲的是同一条纪律的另一面）。写进临时文件的仍是**完整形状** ⇒ 判据照验不误。
    fake_gh = "gh" + "p_" + "16A0b4cD7eF8gH9iJ0kL1mN2oP3qR4sT5u6v"
    fake_pw = "Sup3r" + "S3cret!x"
    kw_gh = "GITHUB_" + "TOKEN"
    kw_pw = "PASS" + "WORD"
    leak_line = '%s = "%s"\n' % (kw_gh, fake_gh)
    pw_line = '%s = "%s"\n' % (kw_pw, fake_pw)
    clean = {"src/a.py": "X = 1\n", "docs/b.md": "正文，没有凭据\n"}
    dirs: list[str] = []

    def cell(label: str, cond: bool) -> None:
        """打印一格并累计判定（任何一格 FAIL ⇒ 自检返回 1）。"""
        nonlocal ok
        print("  [%s] %s" % ("OK " if cond else "FAIL", label))
        ok = ok and cond

    def mk(files: dict[str, str]) -> str:
        """临时 git 仓库（扫描面来自 `git ls-files` ⇒ 自检必须连这条取数路一起验）。"""
        d = tempfile.mkdtemp(prefix="s213_selftest_")
        dirs.append(d)
        for rel, text in files.items():
            p = os.path.join(d, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        for cmd in (["init", "-q"], ["add", "-A"]):
            subprocess.run(["git", *cmd], cwd=d, capture_output=True, check=True)
        return d

    def write_empty_baseline(d: str) -> None:
        """把基线写成「一条都没有」——即「审计过，但这条从没进过基线」。"""
        with open(os.path.join(d, BASELINE_REL), "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"version": "selftest", "settings": {}, "results": {}}, fh)

    def drop_baseline(d: str) -> None:
        """删掉基线文件（判据 1 的缺失分支）。"""
        p = os.path.join(d, BASELINE_REL)
        if os.path.isfile(p):
            os.remove(p)

    def txt(lines: list[str]) -> str:
        """把说明行并成一段，便于断言「有没有点名」。"""
        return " ".join(lines)

    # §511：S1~S10 都在临时 git 仓里跑，而桶登记指向真仓的 3 个文件 ⇒ 先摘掉，S12 段末尾恢复。
    # （不清空的话，write_baseline 里的指纹计算会 FileNotFoundError —— 自检当场抓到过一次。）
    _saved_buckets = dict(GENERATED_BUCKETS)
    GENERATED_BUCKETS.clear()
    py = _engine_python()
    print("  引擎：%s" % (py or "缺失"))
    if py is None:
        print("  [FAIL] 引擎缺失 ⇒ 注入实证跑不了（这本身不许读成验过）")
        return 1

    d1 = mk(clean)
    rc_w, _ = write_baseline(d1, min_scanned=1)
    rc_c, _, _ = check(d1, min_scanned=1)
    cell("S1 干净树 ⇒ 写基线 rc=0 且自检判绿", rc_w == 0 and rc_c == 0)

    d2 = mk({**clean, "src/leak.py": leak_line})
    rc_w2, _ = write_baseline(d2, min_scanned=1)
    rc_a, _, _ = check(d2, min_scanned=1)
    cell("S2 具名凭证已审计进基线 ⇒ 判绿（不是见 token 就红）", rc_w2 == 0 and rc_a == 0)

    write_empty_baseline(d2)
    rc_b, lines_b, _ = check(d2, min_scanned=1)
    cell("S3 同一棵树但基线里没有它 ⇒ 判红并点名", rc_b == 1 and "GitHub Token" in txt(lines_b))

    drop_baseline(d2)
    rc_d, lines_d, _ = check(d2, min_scanned=1)
    cell("S4 缺基线文件 ⇒ 判红（不静默当成「没有密钥」）",
         rc_d == 1 and BASELINE_REL in txt(lines_d))

    rc_e, lines_e, _ = check(d2, min_scanned=99)
    cell("S5 扫描面低于下限 ⇒ 判红（防恒真；实际面 = %d）" % len(scan_targets(d2)[0]),
         rc_e == 1 and "扫描面" in txt(lines_e))

    d5 = mk({**clean, "src/leak.py": leak_line})
    write_baseline(d5, min_scanned=1)                    # 基线是齐的 ⇒ 只可能因取数失败而红
    rc_f, lines_f, _ = check(d5, min_scanned=1, plugins=("NoSuchPlugin",))
    cell("S6 引擎被配坏（CLI rc≠0）⇒ 判红，绝不读成 0 命中",
         rc_f == 1 and "取数失败" in txt(lines_f) and "rc=" in txt(lines_f))

    rc_f2, lines_f2, _ = check(d5, min_scanned=1, extra=("--string",))
    cell("S6b 输出不是 JSON（--string 打印插件清单）⇒ 同一条判据接住",
         rc_f2 == 1 and "不是 JSON" in txt(lines_f2))

    d3 = mk({**clean, "src/leak.py": leak_line})
    write_baseline(d3, min_scanned=1)
    os.remove(os.path.join(d3, "src", "leak.py"))
    rc_g, lines_g, _ = check(d3, min_scanned=1)
    cell("S7 跟踪文件不在盘上 ⇒ 判红（CLI 对缺失路径静默跳过 = 少扫）",
         rc_g == 1 and "不在盘上" in txt(lines_g))

    d4 = mk({**clean, "src/leak.py": leak_line})
    write_baseline(d4, min_scanned=1)
    before = scan(d4, py, ["src/leak.py"])
    with open(os.path.join(d4, "src", "leak.py"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n\n\n" + leak_line)
    after = scan(d4, py, ["src/leak.py"])
    rc_h, _, _ = check(d4, min_scanned=1)
    cell("S8 同一条密钥挪了行号 ⇒ 判定不变（行号不进键；%s→%s 行）"
         % (before[0]["line"] if before else "?", after[0]["line"] if after else "?"),
         rc_h == 0 and bool(before) and bool(after)
         and before[0]["line"] != after[0]["line"]
         and _keys(before) == _keys(after))

    # S9：编码口径 A/B —— 证明「把子进程钉在 UTF-8」是承重的，不是装饰。
    # 同一份字节、同一条命令，只差子进程环境：钉住 ⇒ 读到密钥；强制 cp936 ⇒ 整文件被
    # detect-secrets 的 `except UnicodeDecodeError: return` 丢掉 ⇒ 命中归零（= 静默假绿）。
    cjk_text = ("# 部署说明（UTF-8 中文）\n"
                "本文件用于编码对照：中文标点、全角括号（示例）、破折号——这类序列在 cp936 "
                "下会越界；真凭据形状放在下一行。\n" + pw_line)
    d6 = mk({**clean, "docs/中文对照.md": cjk_text})
    hit_pinned = scan(d6, py, ["docs/中文对照.md"])
    hit_locale = scan(d6, py, ["docs/中文对照.md"], env=_child_env(locale_arm=True))
    cell("S9 编码 A/B：钉 UTF-8 命中 %d ‖ 强制 cp936 命中 %d ⇒ 钉子承重（含中文的文件不整文件丢）"
         % (len(hit_pinned), len(hit_locale)),
         bool(hit_pinned) and len(hit_pinned) > len(hit_locale))

    # S10：官方逐行豁免标记。两头都要验：① 引擎那侧它**真的**让命中消失（所以判据 5 有必要）
    # ② 本守卫那侧它被点名判红（所以出口不是静默的）。标记本体用 PRAGMA_MARKER 拼出来，
    #    否则这条判据会把自己数进去（本仓第 5 次同形事故）。
    d7 = mk({**clean, "src/hidden.py": pw_line.rstrip("\n") + "  # " + PRAGMA_MARKER + "\n"})
    blind = scan(d7, py, ["src/hidden.py"])
    rc_i, lines_i, _ = check(d7, min_scanned=1)
    cell("S10 逐行豁免标记 ⇒ 判红并点名（引擎那侧命中数 %d ⇒ 它本来会静默消失）" % len(blind),
         rc_i == 1 and "豁免标记" in txt(lines_i) and not blind)

    # S11（§510 · OPT-7）：诊断聚合是纯函数 ⇒ 喂构造数据验两侧
    #（集中必须报出来；分散必须**不**报 ⇒ 否则「不适合直放」会变成恒真建议）
    _fake = ([{"file": "a.json", "type": "Hex High Entropy String"}] * 8
             + [{"file": "b.py", "type": "Secret Keyword"}] * 2)
    _st = summarize_hits(_fake)
    cell("S11 诊断聚合：类型/文件计数正确 + 单文件 >=60%% 且样本>=5 判集中（a.json=%d/%d）"
         % (_st["by_file"].get("a.json", 0), _st["total"]),
         _st["total"] == 10 and _st["by_file"].get("a.json") == 8
         and _st["by_type"].get("Hex High Entropy String") == 8
         and _st["dominant"] is not None and _st["dominant"][0] == "a.json")
    _st2 = summarize_hits([{"file": "a", "type": "T"}, {"file": "b", "type": "T"}])
    cell("S11b 诊断聚合：分散命中不报集中（否则建议恒为「不适合直放」⇒ 恒真）",
         _st2["dominant"] is None and _st2["total"] == 2)

    # S12~S15（§511 · OPT-7 分桶）：桶的四种形态各一格
    # ⚠ 这里**故意用低熵串**：桶的指纹机制不依赖高熵，而写字面 hex 会让本文件自己
    # 在扫描面里多出两条命中（本仓第 6 次同形事故，自检当场抓到）⇒ 用普通内容即可。
    _body1 = '{"h": "aaaa"}'
    _body2 = '{"h": "bbbb"}'
    _bkt = {"gen/list.json": "自检桶"}
    d12 = mk({"gen/list.json": _body1, "src/a.py": "X = 1" + chr(10)})
    rc_w12, _ = write_baseline(d12, min_scanned=1, buckets=_bkt)
    rc_c12, _l12, _ = check(d12, min_scanned=1, buckets=_bkt)
    cell("S12 桶文件写完即判绿（指纹登记生效）", rc_w12 == 0 and rc_c12 == 0)

    _lp = os.path.join(d12, "gen", "list.json")
    with open(_lp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_body2)
    rc_c13, _l13, _ = check(d12, min_scanned=1, buckets=_bkt)
    cell("S13 桶内容变化 ⇒ 不判红但点名「待刷新」（漂移不再常红）",
         rc_c13 == 0 and "待刷新" in txt(_l13))

    with open(_lp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write('{"%s": "%s"}' % ("PASS" + "WORD", "Sup3r" + "S3cret!x"))
    rc_c14, _l14, _ = check(d12, min_scanned=1, buckets=_bkt)
    cell("S14 桶内出现具名关键词 ⇒ 必红（桶只放过哈希）",
         rc_c14 == 1 and "非高熵" in txt(_l14))

    rc_c15, _l15, _ = check(d12, min_scanned=1, buckets={"gen/nope.json": "不存在的桶"})
    cell("S15 登记了但文件不在扫描面 ⇒ 判红（登记失效不许静默）",
         rc_c15 == 1 and "不在扫描面" in txt(_l15))
    # S16/S17（§512）：桶登记是治理面 —— 只收 JSON 清单，源码/文档不许进来
    d16 = mk({"gen/ok.json": "{\"a\": 1}" + chr(10), "src/a.py": "X = 1" + chr(10)})
    rc_w16, _ = write_baseline(d16, min_scanned=1, buckets={"src/a.py": "假装是桶"})
    cell("S16 把 .py 登记成桶 ⇒ 判红（否则源码内容变化会被放过）",
         rc_w16 == 1)
    rc_c16, _l16, _ = check(d16, min_scanned=1, buckets={"src/a.py": "假装是桶"})
    cell("S16b check 侧同样判红并点名形态", rc_c16 == 1 and "桶只接受" in txt(_l16))
    d17 = mk({"gen/bad.json": "not-json" + chr(10)})
    rc_c17, _l17, _ = check(d17, min_scanned=1, buckets={"gen/bad.json": "坏 JSON"})
    cell("S17 桶文件不是合法 JSON ⇒ 判红（读不成清单就不是清单）",
         rc_c17 == 1 and "读不成 JSON" in txt(_l17))
    GENERATED_BUCKETS.update(_saved_buckets)
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)
    return 0 if ok else 1


# ===========================================================================
# 只读诊断（OPT-7 · 2026-12-04 §510）：**假装放开全部插件**，报告会命中什么
# ---------------------------------------------------------------------------
# 为什么单独一项：直放高熵插件的前提是「命中不随每轮重生成漂移」。凭印象判断没有依据，
# 所以每次要决策时跑这一条，看命中集中在哪几个文件、是不是清单类 ⇒ 结论可复核。
# 它**不是判据**：rc 恒 0（引擎缺失 2 / 覆盖面塌 1 除外），不写盘、不改基线。
# ===========================================================================

#: 判「集中」的两条门槛：单文件占比 ≥ 它，且总命中数 ≥ 下限。
#: ⚠ 为什么不是一个比例就够了：2 个文件各 1 条 = 50%，按纯比例会被判成「集中」⇒
#: 建议恒为「不适合直放」（自检 S11b 就是注入这一格抓出来的）。小样本必须先被排除。
_CONCENTRATION_WARN = 0.6
_CONCENTRATION_MIN_TOTAL = 5


def summarize_hits(found: list[dict]) -> dict:
    """把命中按「类型 / 文件」聚合；纯函数（无 IO）⇒ 自检可直接喂构造数据。"""
    by_type: dict[str, int] = {}
    by_file: dict[str, int] = {}
    for h in found:
        t = str(h.get("type") or "?")
        f = str(h.get("file") or "?")
        by_type[t] = by_type.get(t, 0) + 1
        by_file[f] = by_file.get(f, 0) + 1
    total = len(found)
    top = sorted(by_file.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    dominant = (top[0] if (top and total >= _CONCENTRATION_MIN_TOTAL
                         and top[0][1] / total >= _CONCENTRATION_WARN) else None)
    return {"total": total, "by_type": by_type, "by_file": by_file,
            "top_files": top, "dominant": dominant}


def audit_plugins(root: str = _ROOT) -> tuple[int, list[str]]:
    """只读诊断：放开全部插件后的命中分布（OPT-7 决策依据）。"""
    py = _engine_python()
    if py is None:
        return 2, ["[SKIP] 引擎缺失：detect-secrets 不可导入 ⇒ 诊断不成立（**不是**「不会命中」）"]
    targets, skipped, missing = scan_targets(root)
    if len(targets) < MIN_SCANNED:
        return 1, ["判红：扫描面只有 %d 个文件（下限 %d）⇒ 覆盖面塌，诊断不可信"
                   % (len(targets), MIN_SCANNED)]
    try:
        found = scan(root, py, targets, plugins=())
    except ScanFailure as exc:
        return 1, ["判红：全插件扫描取数失败 ⇒ 不读成「没有命中」：%s" % exc]
    st = summarize_hits(found)
    lines = ["  扫描面 %d（另剔生成物 %d）‖ 全插件命中 %d" % (len(targets), skipped, st["total"])]
    if st["by_type"]:
        lines.append("  按类型：%s" % "、".join(
            "%s=%d" % kv for kv in sorted(st["by_type"].items(), key=lambda kv: -kv[1])))
    lines.append("  命中文件 Top：")
    for f, n in st["top_files"]:
        lines.append("    %4d  %s" % (n, f))
    if st["dominant"]:
        f, n = st["dominant"]
        lines.append("  ⚠ 单文件占 %d/%d ⇒ **不适合直放**：该文件若按轮重生成，基线会常红/常改；"
                     "先做「按文件指纹分桶」（OPT-7 原文前提）再放开。" % (n, st["total"]))
    else:
        lines.append("  ✓ 命中未集中在单一文件 ⇒ 具备「逐条审计后放开」的形态"
                     "（仍需逐条确认是常量/示例而非凭据）。")
    return 0, lines


def main(argv: list[str] | None = None) -> int:
    """命令行入口：默认校验，`--selftest` 注入实证，`--write-baseline` 重生成基线。"""
    ap = argparse.ArgumentParser(description="密钥基线守卫（W3-6 · §213）")
    ap.add_argument("--selftest", action="store_true", help="注入实证（临时目录，不动真仓）")
    ap.add_argument("--write-baseline", action="store_true",
                    help="用同一实现重生成 %s（生成与校验不许各写一份口径）" % BASELINE_REL)
    ap.add_argument("--root", default=_ROOT, help="仓库根（默认本文件所在目录的上一级）")
    ap.add_argument("--audit-plugins", action="store_true",
                    help="只读诊断：放开全部插件会命中什么（OPT-7 决策用；不判红、不写盘）")
    args = ap.parse_args(argv)

    if args.audit_plugins:
        rc, lines_out = audit_plugins(args.root)
        print("===== _verify_secret_baseline --audit-plugins（诊断，不是判据）=====")
        for l in lines_out:
            print(l)
        print("----- 结果：%s -----" % {0: "诊断完成", 1: "FAIL", 2: "SKIP"}[rc])
        return rc
    if args.selftest:
        return _selftest()
    if args.write_baseline:
        rc, lines = write_baseline(args.root)
        for l in lines:
            print(l)
        return rc
    try:
        rc, lines, _stats = check(args.root)
    except (ScanFailure, json.JSONDecodeError) as exc:
        print("===== _verify_secret_baseline =====")
        print("判红：取数失败 ⇒ 不读成「没有密钥」（判据 2）：%s" % exc)
        return 1
    print("===== _verify_secret_baseline =====")
    for l in lines:
        print(l)
    print("----- 结果：%s -----" % {
        0: "PASS（无未审计的新密钥）", 1: "FAIL",
        2: "SKIP（引擎缺失 ⇒ 不是通过）"}[rc])
    return rc


if __name__ == "__main__":
    sys.exit(main())
