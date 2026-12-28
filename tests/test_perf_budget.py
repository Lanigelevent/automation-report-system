# -*- coding: utf-8 -*-
"""性能预算基线（2026-10-17 P1-1）—— **纯 stdlib 层**。

为什么需要
----------
本项目所有性能结论此前都是**一次性实测**、散落在注释里（如「只读 24.5s vs 非只读 0.45s」）。
那个 24.5s 是真实的平方级塌方，靠人肉测量才发现的 —— **下一次同样的退化不会有任何信号**。
没有基线，「变慢」这件事在项目里就不存在。

为什么拆成两个文件
------------------
主套件跑在系统 python（纯 CPU、无第三方依赖），而 `app.store` 需要后端依赖
（实测 `py -3` 下四个用例全部 ModuleNotFoundError）。硬塞进来的话只有两条路：
用 venv 跑（破坏主套件"零依赖秒级"的定位），或者 `importorskip`（等于永久 skip = 没有基线）。
所以：**纯 stdlib 的留在本文件**，Store 的真实基线在
`web/backend/tests/test_perf_store.py`（venv 口径）。

为什么是"宽阈值 + 超线性"，而不是微基准
--------------------------------------
`pytest-benchmark` 那类微基准在 CI/开发机上会因 CPU 频率、杀软、负载抖动而假红；
**噪音守卫的下场是被加豁免、进而整体失效**。所以只做两种判据：

  ① **绝对上限，留数十倍余量** —— 只抓**数量级**退化；
  ② **超线性检查** —— 数据量 10 倍时耗时不得超过 30 倍（含常数项）。
     慢机器上大小样本同比例变慢，**比值不变** ⇒ 既不假红，也不会掩盖 O(n²)。

刻意不做：单函数微秒级基准、内存峰值、GC 次数 —— 噪声比信号大。
"""
import ast
import json
import sys
import tempfile
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src", _ROOT / "tools", _ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

# 体积预算的**单一事实源**（§129 轮 · 台账 N9）。下面那条产物体积用例**只读**它，
# 不写任何体积数字 —— `tools/_verify_bundle_budget.py` 的 C 通道（AST）就是盯这一点：
# 本文件里那条用例的比较运算一旦出现数值字面量、或这行 import 被摘掉，守卫当场判红。
import _verify_bundle_budget as _bb  # noqa: E402
import pytest  # noqa: E402

from monitor_tool.utils import perf_switches  # noqa: E402

# --------------------------------------------------------------------------- #
# 夹具：合成大库文本（零外部依赖 —— 不依赖 data/ 夹具，CI 与开发机一致）
# 结构与 store.json 一致：加载它的主要开销就是这层 JSON 解析。
# --------------------------------------------------------------------------- #

def _store_text(tasks: int) -> str:
    return json.dumps({
        "meta": {"schema": 2, "createdAt": "2026-10-17T00:00:00",
                 "updatedAt": "2026-10-17T00:00:00"},
        "settings": {"theme": "light"},
        "projects": [{"id": "p%d" % i, "name": "工程%d" % i} for i in range(20)],
        "datasets": [{"id": "d%d" % i, "name": "批次%d" % i, "projectId": "p0",
                      "status": "validated", "createdAt": "2026-10-01T00:00:00"}
                     for i in range(200)],
        "tasks": [{"id": "t%d" % i, "title": "任务%d" % i, "projectId": "p0",
                   "status": "succeeded", "progress": 100, "engine": "simulated",
                   "simulated": True, "createdAt": "2026-10-01T00:00:00",
                   "startedAt": "2026-10-01T00:00:01", "finishedAt": "2026-10-01T00:00:05"}
                  for i in range(tasks)],
        "reports": [{"id": "r%d" % i, "taskId": "t0", "name": "报表%d" % i,
                     "createdAt": "2026-10-01T00:00:00"} for i in range(100)],
        "events": {},
    }, ensure_ascii=False)


def _parse_ms(text: str) -> float:
    t0 = time.monotonic()
    json.loads(text)
    return (time.monotonic() - t0) * 1000


# --------------------------------------------------------------------------- #
# ① 绝对上限
# --------------------------------------------------------------------------- #

def test_store_json_parse_2000_tasks_under_budget():
    """2000 任务库的 JSON 解析 < 1500 ms（实测约 10 ms，余量约 150 倍）。

    这条护的是「加载一个正常大小的数据目录」这条最常走的路 —— 它曾在真实场景里
    从亚秒级退化到 24 秒（只读加载的平方级塌方），而当时**没有任何信号**。
    """
    text = _store_text(2000)
    ms = _parse_ms(text)
    assert ms < 1500, "解析 2000 任务耗时 %.1f ms，超出预算 1500 ms" % ms


def test_run_params_coerce_2000_rounds_under_budget():
    """参数归一 2000 次 < 200 ms（纯函数，实测约 10 ms）。"""
    from monitor_tool.core import run_params as rp
    t0 = time.monotonic()
    for i in range(2000):
        rp.coerce_rounds(i % 50)
        rp.coerce_pdf_mode("dialog" if i % 2 else "com")
        rp.coerce_bool(i % 2 == 0)
    ms = (time.monotonic() - t0) * 1000
    assert ms < 200, "参数归一 2000 次耗时 %.1f ms，超出预算 200 ms" % ms


# --------------------------------------------------------------------------- #
# ② 超线性检查
# --------------------------------------------------------------------------- #

# 判据常量 —— **模块内字面量**。禁止写成 `d["实测"] - 1` 之类由本次运行推导出来的
# 形式：那样判据会退化成"用自己解释自己"，pytest/解释器升级当天永远绿。
_RATIO_LIMIT = 30.0        # 数据量 10 倍时允许的耗时倍数上限
_SLACK_MS = 100.0          # 常数项宽容（小样本只有几毫秒，固定开销占比大）
_ROUNDS = 5                # 交替测量轮数（取各轮最小值）


def _parse_ms_best(text: str, repeat: int) -> float:
    """`repeat` 次解析里取**最小**耗时（ms）。

    为什么取 min 而不是均值/中位数：耗时测量的噪声是**单向**的 ——
    被别的进程抢占、GC、缺页中断只会让某一次**变大**，不会让某一次变小。
    所以 min 是"最干净的那一次"的一致估计；均值/中位数会把抢占尖峰算进判据，
    而尖峰正是本条用例假红的来源（2026-10-18 实测：全量跑批并发时，
    2000 任务样本被调度抖动拉到 200 ms 以上，而单独跑稳定在 10 ms 量级）。
    """
    best = float("inf")
    for _ in range(repeat):
        t0 = time.monotonic()
        json.loads(text)
        dt = (time.monotonic() - t0) * 1000
        if dt < best:
            best = dt
    return best


def _measure_pair(small: str, big: str) -> tuple:
    """**交替**测量小/大样本，各取多轮最小，返回 `(t_small, t_big)`。

    为什么交替（而不先连测小样本、再连测大样本）：负载漂移若只覆盖其中一段
    （先跑小样本时机器闲、后跑大样本时忙），比值会被单边拉大。
    交替让同一轮内的两次测量共享同一段机器状态 —— 慢机器上两边同比例变慢，
    **比值不变**：既不假红，也不会掩盖平方级退化（平方级会让比值从 ~10 跳到 ~100）。
    """
    t_small = float("inf")
    t_big = float("inf")
    for _ in range(_ROUNDS):
        s = _parse_ms_best(small, 1)
        b = _parse_ms_best(big, 1)
        t_small = min(t_small, s)
        t_big = min(t_big, b)
    return t_small, t_big


def _scales_ok(t_small: float, t_big: float) -> bool:
    """超线性判据（抽成纯函数 —— 便于对**判据本身**做判别力自检）。

    抽出来是因为：抗噪改造（取 min / 交替 / 加宽容）每一步都在**放宽**判据，
    而放宽过的判据有没有把 O(n²) 一起放走，必须能被另一条用例证明，不能靠推理。
    """
    return t_big <= max(t_small, 1.0) * _RATIO_LIMIT + _SLACK_MS


def test_store_json_parse_scales_sublinearly():
    """数据量 10 倍时耗时不得超过 30 倍 —— 这一条专抓 O(n²)。

    为什么用比值：慢机器上两个样本同比例变慢，**比值不变**。
    为什么取 min + 交替：见 `_parse_ms_best` / `_measure_pair` —— 抗的是
    "单边调度抖动"，不是"平方级退化"；后者会让比值从 ~10 跳到 ~100，二者不混淆。
    """
    small = _store_text(200)
    big = _store_text(2000)
    _parse_ms(small)                     # warm-up（首次解析要建 intern 表）
    t_small, t_big = _measure_pair(small, big)
    assert _scales_ok(t_small, t_big), (
        "10 倍数据耗时从 %.1f ms 涨到 %.1f ms（%.1f 倍，上限 %.1f 倍 + %.0f ms）—— 疑似超线性"
        % (t_small, t_big, t_big / max(t_small, 1.0), _RATIO_LIMIT, _SLACK_MS))


def test_sublinear_guard_still_catches_quadratic():
    """判别力自检（T14e）：抗噪改造之后，判据**仍必须**抓得住 O(n²)。

    这是本条用例被放宽之后的反证 —— 放宽与失效长得一模一样（都是"不红"），
    唯一能区分它们的是"喂一个已知的平方级样本，看它还红不红"。
    纯函数、零耗时，不依赖机器负载。
    """
    # 线性：10 倍数据 → 10 倍耗时，必须放行
    assert _scales_ok(2.0, 20.0), "线性增长被误判为超线性（判据过严）"
    # 阈值边界内（恰好等于上限）必须放行 —— 钉住边界方向，防 `<` / `<=` 写反
    assert _scales_ok(2.0, 2.0 * _RATIO_LIMIT + _SLACK_MS - 0.001)
    # 平方级：10 倍数据 → 100 倍耗时，必须判红
    assert not _scales_ok(2.0, 200.0), "平方级退化被抗噪改造放走了（判据失效）"
    # 最坏情况：小样本被钳到 1.0 ms 下限（此时常数项宽容占比最大），仍须判红
    assert not _scales_ok(0.5, 200.0), "小样本钳位后平方级退化被放走"


# --------------------------------------------------------------------------- #
# ③ 前端产物体积预算（静态，无构建时显式 skip）
# --------------------------------------------------------------------------- #

def test_frontend_bundle_within_budget():
    """主 JS 产物体积 ≤ **单源预算**（§129 轮 · 台账 N9：数字只许写在一处）。

    阈值、登记基线、余量上限、口径（磁盘原始字节 / KiB=字节÷1024）全部来自
    ``tools/_verify_bundle_budget.py`` —— 本用例**不写任何体积字面量**，那是 N9
    的病根（此处曾写死一个比源码声明宽 25% 的数，三处各说各话）；守卫的 C 通道
    用 AST 盯这条用例，出现数值字面量当场判红。
    核账本身也走单源的判据函数（``size_verdict`` / ``gzip_verdict``）⇒ 判据不会
    在测试里被另抄一份而分叉（本仓反复在治的形态）。
    """
    problems, skip_reason = _bb.artifact_problems(str(_ROOT))
    if skip_reason:
        # 四要素内联（A-37 · WP-05）：CI runner 没构建前端 ⇒ 部分跳过须自带凭据（本地通道
        # 只认内联四要素与文案前缀）；日期是字符串，不触发守卫 C 通道的数值字面量判据。
        pytest.skip(skip_reason + "（跳过不等于通过）"
                    " | 四要素：原因=本机尚未构建前端产物（web/backend/app/static/assets 缺失；"
                    "CI runner 常态）；责任人=维护者；"
                    "补跑=构建前端后单跑本文件（dev.py build 或 web/frontend 下 npm run build）；"
                    "复核=2027-06-30")
    assert not problems, "；".join(problems)


# --------------------------------------------------------------------------- #
# ④ 真机宏阶段墙钟预算（W2-4 · P-2）
# 判据本体与阈值在 `tests/_e2e_budget.py`（真机 E2E `verify_rounds_e2e.py` 调用它），
# 本处只做**判据判别力**（纯函数、零耗时、不依赖机器负载）。
# --------------------------------------------------------------------------- #

def test_macro_wall_budget_judge_discriminates():
    """预算内放行 / 恰好等于预算放行 / 超出一点点即判红（钉住 `<=` 的方向）。"""
    import _e2e_budget as eb
    budget = eb.macro_run_budget_s(3)
    assert budget > 0
    assert eb.judge_macro_wall(budget, 3)[0] is True, "恰好等于预算必须放行"
    assert eb.judge_macro_wall(budget + 0.1, 3)[0] is False, "超出 0.1s 必须判红"
    assert eb.judge_macro_wall(budget - 0.1, 3)[0] is True
    ok, msg = eb.judge_macro_wall(budget + 60.0, 3)
    assert not ok and "超出预算" in msg and "k=3" in msg, msg
    # 负数/零耗时（时钟假值）不得判红 —— 判红只对"更慢"有意义
    assert eb.judge_macro_wall(0.0, 3)[0] is True


def test_macro_wall_budget_scales_with_rounds():
    """预算随轮数线性增长（固定开销 + 每轮成本），且 k=3 的预算留在 E2E 套件超时之内。"""
    import _e2e_budget as eb
    assert eb.macro_run_budget_s(0) == eb.FIXED_OVERHEAD_S
    assert eb.macro_run_budget_s(1) - eb.macro_run_budget_s(0) == eb.PER_ROUND_S
    assert eb.macro_run_budget_s(4) - eb.macro_run_budget_s(3) == eb.PER_ROUND_S
    # 负轮数按 0 处理（参数入口不做隐式契约）
    assert eb.macro_run_budget_s(-3) == eb.FIXED_OVERHEAD_S
    # 与 E2E 套件超时（tests/run_all_tests.py 里 verify_rounds_e2e 的 900s）留出余量：
    # 预算若超过套件超时，判据永远来不及判红，只会表现为"超时"，定位价值归零。
    assert eb.macro_run_budget_s(3) < 900, "k=3 的宏墙钟预算必须小于 E2E 套件超时 900s"


# --------------------------------------------------------------------------- #
# §300 A 档：旁路性能探针的行为判据（默认关 / 落盘 / 零点对齐 / 注入自检 / 缺 tag）
# --------------------------------------------------------------------------- #

def _fresh_probe(monkeypatch, tmp_path):
    """每个用例都从「未启用」状态开始，避免进程级单例互相污染。"""
    from monitor_tool.utils import perf_probe
    monkeypatch.delenv(perf_probe.ENV_SINK, raising=False)
    monkeypatch.delenv(perf_probe.ENV_INJECT, raising=False)
    perf_probe.close()
    return perf_probe, tmp_path


def test_perf_probe_is_off_by_default(monkeypatch, tmp_path):
    """没 init 时 mark 必须零 I/O：既不启用，也不能在目录里造文件。"""
    p, d = _fresh_probe(monkeypatch, tmp_path)
    assert p.enabled() is False
    p.mark("anything")
    assert list(d.glob("*.jsonl")) == [], "默认关 ⇒ 不许落盘"

    path = p.init(str(d))
    assert p.enabled() is True
    p.mark("a")
    p.mark("b", n=1)
    p.close()
    rows = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    assert [r["tag"] for r in rows] == ["a", "b"]
    assert rows[1]["n"] == 1
    p.close()   # 幂等


def test_perf_probe_adopt_changes_the_origin(monkeypatch, tmp_path):
    """adopt 把零点对齐到模块导入前：t_ms 必须随之变大（这是解压段的量法）。"""
    import time
    p, d = _fresh_probe(monkeypatch, tmp_path)
    path = p.init(str(d))
    p.adopt(time.monotonic() - 1.0)
    p.mark("x")
    p.close()
    row = json.loads(Path(path).read_text(encoding="utf-8").strip())
    assert row["t_ms"] >= 990.0, "adopt 后零点前移 1s ⇒ 首个打点应约 1000ms"


def test_perf_probe_injection_slows_only_the_target(monkeypatch, tmp_path):
    """判别力：注入 +20ms 只让目标 tag 变慢，其余 tag 不受影响。"""
    from monitor_tool.utils import perf_probe
    monkeypatch.delenv(perf_probe.ENV_SINK, raising=False)
    perf_probe.close()
    # 注入在 init 时解析，故先设环境变量再 init。
    monkeypatch.setenv(perf_probe.ENV_INJECT, "post.t2=+20ms")
    path = perf_probe.init(str(tmp_path))
    perf_probe.mark("post.p1")
    perf_probe.mark("post.t2")
    perf_probe.close()
    a, b = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    assert b["t_ms"] - a["t_ms"] >= 18.0, "注入的 20ms 必须落在 post.p1→post.t2 这一段"


def test_measure_perf_detects_injection_and_missing_tag(tmp_path):
    """测量工具的判别力自检必须真跑：注入判红能力 + 缺 tag 判红，两条都要过。"""
    import _measure_perf as mp
    assert mp.selftest() == 0, "测量工具的合成注入自检必须通过"
    clean = tmp_path / "clean"
    mp._synth(clean, 3)
    broken = tmp_path / "broken"
    mp._synth(broken, 3)
    f = sorted(broken.glob("*.jsonl"))[0]
    f.write_text("\n".join(l for l in f.read_text(encoding="utf-8").splitlines()
                           if "shell.health_ok" not in l) + "\n", encoding="utf-8")
    assert mp.summarize(broken, mp.STARTUP_TAGS)["missing"], "缺必需 tag 必须报出来"
    assert not mp.summarize(clean, mp.STARTUP_TAGS)["missing"], "正例不得误报"


# --------------------------------------------------------------------------- #
# 性能开关「登记 ⇄ 接线」对账（§303 续）
#
# 为什么放在本文件：它是性能域的同族判据，**并入既有套件**而不是新立一个
# 套件 —— 新立会让全仓 10+ 处「131 套件」的当前声明一起过期（纯计数churn），
# 而判据强度与"独立文件"完全等价。
#
# 为什么需要：§303 实测发现 `perf_switches.KEYS` 里的 `b3`/`b5` **全仓零调用点**
# ⇒ 把 `MONITOR_PERF_OPTS=b3` 设上也不会有任何效果，而册子看起来像"可用开关"。
# 判据（AST 可达性，不是读源码字面量断言）：① 生产调用点 ⊆ KEYS（拼错即红）；
# ② KEYS 的未接线项必须在 DOCUMENTED_UNWIRED 里逐条写"不做理由"；③ 一旦接线，
# 必须从该名单移除（防"已实现却还写着不做"）；④ 对账函数自带四形态判别力。
# --------------------------------------------------------------------------- #
#: 登记在 KEYS 里、但**刻意未接线**的开关 → 不做的理由（缺失即判红）。
DOCUMENTED_UNWIRED: dict[str, str] = {
    "b3": "收尾两次 openpyxl 载入参数不同（data_only=False 取公式文本 / True 取缓存值），合并即改语义",
    "b5": "COM/openpyxl 双适配器；收益 0.3~0.9s 低于本机轮间噪声，预登记 A/B 判据下不可证",
}


def scan_switch_keys(source: str) -> set[str]:
    """从一段源码里抽出 `perf_switches.on("<key>")` 的字面 key（AST，不做文本匹配）。"""
    keys: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "on":
            continue
        owner = node.func.value
        name = owner.id if isinstance(owner, ast.Name) else (
            owner.attr if isinstance(owner, ast.Attribute) else "")
        if name != "perf_switches":
            continue
        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            keys.add(node.args[0].value)
    return keys


def production_switch_keys(root: Path | None = None) -> set[str]:
    """扫描生产树，返回所有开关调用点用到的 key（调用点为空本身就要判红）。"""
    base = root or (_ROOT / "src" / "monitor_tool")
    found: set[str] = set()
    for path in base.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        found |= scan_switch_keys(path.read_text(encoding="utf-8", errors="replace"))
    return found


def wiring_findings(keys: set[str], sites: set[str],
                    documented: dict[str, str]) -> list[str]:
    """纯函数：返回「登记 ⇄ 接线」对账的问题列表（空 = 一致）。"""
    problems: list[str] = []
    unknown = sites - keys
    if unknown:
        problems.append("调用了未登记的开关：%s（on() 对未登记名恒 False，等于静默无效）"
                        % ", ".join(sorted(unknown)))
    missing = keys - sites - set(documented)
    if missing:
        problems.append("登记但未接线、且没写「不做理由」：%s" % ", ".join(sorted(missing)))
    stale = set(documented) - (keys - sites)
    if stale:
        problems.append("DOCUMENTED_UNWIRED 里的键已接线或已不在 KEYS：%s"
                        "（接线了就删掉这条记录，免得『已实现』被写成『不做』）"
                        % ", ".join(sorted(stale)))
    for key, reason in documented.items():
        if not str(reason or "").strip():
            problems.append("DOCUMENTED_UNWIRED[%r] 没有理由 —— 显式登记债不能是空白" % key)
    return problems


def test_production_switch_calls_are_registered_and_wired() -> None:
    """真实生产树：调用点 ⊆ KEYS；KEYS 的未接线项必须有理由。"""
    sites = production_switch_keys()
    assert sites, "生产树里一个 `perf_switches.on(...)` 都没扫到 ⇒ 判据已失效（不是通过）"
    problems = wiring_findings(set(perf_switches.KEYS), sites, DOCUMENTED_UNWIRED)
    assert not problems, "性能开关登记与接线不一致：\n  - " + "\n  - ".join(problems)


def test_scan_switch_keys_discriminates_live_dead_and_foreign_namespace() -> None:
    """判别力：本仓命名空间的 live/dead 要抽到，他人命名空间不得误收。"""
    assert scan_switch_keys('perf_switches.on("c1")\n') == {"c1"}
    assert scan_switch_keys('perf_switches.on("c9")\n') == {"c9"}
    assert scan_switch_keys('other.on("c9")\n') == set()


def test_wiring_findings_discriminates_four_failure_shapes() -> None:
    """判别力：干净 / 新死开关 / 未登记调用 / 已接线却仍标未接线，四种形态分得开。"""
    assert wiring_findings({"a"}, {"a"}, {}) == []
    assert wiring_findings({"a", "b"}, {"a"}, {})
    assert wiring_findings({"a"}, {"a", "x"}, {})
    assert wiring_findings({"a"}, {"a"}, {"a": "还在做"})
    assert wiring_findings({"a"}, {"a"}, {"b": "理由"})
    assert wiring_findings({"a"}, {"a"}, {"a": "  "})



# --------------------------------------------------------------------------- #
# 新增工具的判别力自检（§310）：「工具自己的 --selftest 会不会发现它被改坏」
# --------------------------------------------------------------------------- #
# 为什么需要这一格：§309 的守卫判别力普查只覆盖**生产源码**里的被守行为；
# 本轮新增的三个工具（`_probe_switch_ab` / `_probe_c2_equivalence` /
# `_ci_lock_census`）各自带 `--selftest`，但**没人验过那些 selftest 有判别力** ——
# 一个恒真的 selftest 会让工具的判据悄悄失效，而工具正是用来判别人对错的。
#
# 手法：**进程内** exec 一份（可能注入缺陷的）源码副本，再调它的 `main(["--selftest"])`。
#
# ⚠ 为什么**不**用「复制到临时目录再跑子进程」：本轮实测那样做**单次约 4s**
#   （4 次 ≈ 17s，直接顶爆 `test_perf_budget.py` 的 60s 预算）。原因很可能是
#   **杀软实时扫描新文件** —— 这与 §303 那个「偶发一轮『追加』从 ~4s 跳到 27s」的
#   离群轮**同族**（同一台机、同样表现为「新建的副本一执行就慢几秒」）。
#   ⇒ 判别力自检改成进程内 exec：**不产生新文件**（⇒ 不触发扫描，也就不会把
#   「环境抖动」混进「判据有没有判别力」的结论），耗时 < 0.1s。
#
# 进程内 exec 的等价性：`__name__` 不取 `"__main__"` ⇒ 模块底部的 `sys.exit(main())`
# 不自动执行；本函数显式调用 `main(["--selftest"])`，走的是与命令行**同一条**代码路径。
def _run_tool_selftest(tool_rel: str, mutate=None) -> tuple[int, str]:
    """就地注入缺陷后跑工具的 `--selftest`，返回 `(退出码, 输出)`；**结束时按字节还原**。

    ⚠ 为什么**就地改**而不是「复制到临时目录再跑」：实测「复制成新文件再执行」单次约 **4s**
      （疑似杀软实时扫描新副本 —— 与 §303 那个「偶发一轮从 ~4s 跳到 27s」的离群轮**同族**），
      4 次就把 `test_perf_budget.py` 的 60s 预算顶爆；就地改**不产生新文件** ⇒ 不触发扫描，
      实测单次 0.2~0.4s。
    ⚠ 为什么用**子进程**而不是进程内 `import`/`exec`：仓库守卫 `_verify_no_shell_exec.py`
      **明令禁止** `exec`/`eval` 执行读入的文件内容（S16/S17）—— 那条禁令是对的，
      不该用 noqa 绕过去。
    ⚠ 还原是**按字节**的：读原字节 → 写回原字节 → 再读一次比对 ⇒ 「还原没成功」当场判红，
      不会把带缺陷的工具留给下一条用例。
    """
    import os
    import subprocess

    src = Path(_ROOT) / tool_rel
    original = src.read_bytes()
    try:
        if mutate is not None:
            code = original.decode("utf-8")
            src.write_bytes(mutate(code).encode("utf-8"))
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join([str(Path(_ROOT) / "src"), str(Path(_ROOT) / "tools")])
        env["PYTHONIOENCODING"] = "utf-8"
        env.pop("MONITOR_PERF_OPTS", None)
        proc = subprocess.run([sys.executable, "-X", "utf8", str(src), "--selftest"],
                              cwd=str(_ROOT), env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180, check=False)
        return proc.returncode, ((proc.stdout or "") + (proc.stderr or ""))
    finally:
        src.write_bytes(original)
        assert src.read_bytes() == original, "工具文件未能按字节还原：%s" % tool_rel


def _mutate_once(code: str, old: str, new: str) -> str:
    """按片段替换**唯一**一处；**对行尾不敏感**（本机检出是 LF，CI 检出是 CRLF）。

    ⚠ 本轮在 CI 上真红过一次：锚点写死 `\n` ⇒ CRLF 检出上**命中 0 次** ⇒ 注入根本没发生，
      用例以「锚点命中 0 次」判红。⇒ 锚点一律用**单行片段**；万一不得不含换行，这里做
      `\n` ↔ `\r\n` 两种形态各试一次，仍不唯一就报错（**绝不**静默跳过）。
    """
    variants = [(old, new)]
    if "\n" in old:
        variants.append((old.replace("\n", "\r\n"), new.replace("\n", "\r\n")))
    for o, nw in variants:
        if code.count(o) == 1:
            return code.replace(o, nw, 1)
    raise AssertionError("注入锚点命中 %d / %d 次（LF 与 CRLF 两种形态都试过）：%r"
                         % (code.count(old), code.count(variants[1][0]) if len(variants) > 1 else 0,
                            old[:50]))


def test_perf_tools_selftest_discriminates_injected_defects():
    """两个性能工具的 `--selftest` 必须能发现各自的判据被改坏（否则判据恒真）。

    注入的两处都是**曾经真实踩过的坑**，不是随便捏的：
    ① `_probe_switch_ab.py` 把「批内极差」改回两侧合并口径 —— 那样降幅越大极差越大，
       判据永远不成立（§303 自检抓到过，已修）；
    ② `_probe_c2_equivalence.py` 让稳定集不再排除 volatile 格 —— 那样「基线之间
       本就不同的格」会被当成稳定格，等价性判据会把随机漂移读成差异。
    """
    rc, out = _run_tool_selftest("tools/_probe_switch_ab.py")
    assert rc == 0, "未改动的工具自检本该通过，实际 rc=%d：%s" % (rc, out[-300:])
    rc_bad, out_bad = _run_tool_selftest(
        "tools/_probe_switch_ab.py",
        lambda c: _mutate_once(
            c,
            "batch_range = max(max(v) - min(v) for v in arms)",
            "batch_range = max(max(v) for v in arms) - min(min(v) for v in arms)"))
    assert rc_bad != 0, "极差口径被改坏后自检仍通过 ⇒ 该 selftest 恒真，失去判别力"

    rc2, out2 = _run_tool_selftest("tools/_probe_c2_equivalence.py")
    assert rc2 == 0, "未改动的工具自检本该通过，实际 rc=%d：%s" % (rc2, out2[-300:])
    rc2_bad, out2_bad = _run_tool_selftest(
        "tools/_probe_c2_equivalence.py",
        lambda c: _mutate_once(c, "if len(vals) == 1:", "if True:"))
    assert rc2_bad != 0, "稳定集口径被改坏后自检仍通过 ⇒ 该 selftest 恒真，失去判别力"

if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))


def test_mark_does_not_sleep_without_injection(monkeypatch, tmp_path):
    """没有注入时 `mark` **不得**调用 `time.sleep`（连 `sleep(0)` 都不行）。

    ⚠ `if delay > 0:` 写成 `>=` ⇒ 默认 `delay = 0.0` 命中 ⇒ 每条打点都走一次
      `time.sleep(0)`。单次代价极小，但 `mark` 在热路径上按几十次/轮调用，
      而性能探针的**存在意义就是测量**——给自己塞进无谓的 syscall 会污染被测区间。
    """
    p, d = _fresh_probe(monkeypatch, tmp_path)
    calls: list = []
    # 只替身 sleep（`init`/`mark` 还要用真实的 monotonic，整体替换会让 init 走不下去）
    monkeypatch.setattr(p.time, "sleep", lambda s: calls.append(s))
    p.init(str(d))
    assert p.enabled() is True, "构造前提：探针必须真的启用（否则 mark 早退，判据是空的）"
    p.mark("a")
    p.mark("b", n=1)
    p.close()
    assert calls == [], "未注入时不得 sleep（实际 %r）" % (calls,)


def test_switches_all_flag_is_exact_match(monkeypatch):
    """`MONITOR_PERF=1` 才全开；其它值（`0`/`true`/空）一律不开。

    ⚠ `os.environ.get(ENV_ALL) == "1"` 写成 `!=` ⇒ 只要**不等于** "1" 就全开
      ⇒ 用户设 `MONITOR_PERF=0` 想关掉，反而把所有优化打开（与语义完全相反）。
    """
    from monitor_tool.utils import perf_switches as ps

    monkeypatch.setenv(ps.ENV_ALL, "1")
    monkeypatch.delenv(ps.ENV_OPTS, raising=False)
    assert all(ps.on(k) for k in ps.KEYS)

    monkeypatch.setenv(ps.ENV_ALL, "0")
    assert not any(ps.on(k) for k in ps.KEYS), "MONITOR_PERF=0 表示关，不是开"

    monkeypatch.delenv(ps.ENV_ALL, raising=False)
    assert not any(ps.on(k) for k in ps.KEYS)


def test_switches_options_are_whitelisted_by_name(monkeypatch):
    """`MONITOR_PERF_OPTS` 只打开**列出的**那些，且未登记的名字恒 False。

    ⚠ `key in {...}` 写成 `not in` ⇒ 列出 c1 反而把 c1 关掉、把其余全开（方向反转）；
      未登记名的兜底判据（`if key not in KEYS: return False`）保证手误拼写不会误开。
    """
    from monitor_tool.utils import perf_switches as ps

    monkeypatch.delenv(ps.ENV_ALL, raising=False)
    monkeypatch.setenv(ps.ENV_OPTS, "c1, c3")
    assert ps.on("c1") is True
    assert ps.on("c3") is True
    assert ps.on("c2") is False, "未列出的开关不得打开"
    assert ps.on("c9") is False, "未登记的名字恒 False（防拼错）"
    assert ps.active() == ("c1", "c3"), ps.active()


def test_default_sink_prefers_localappdata(monkeypatch, tmp_path):
    """默认落点优先 `%LOCALAPPDATA%`，取不到才退临时目录。

    ⚠ `os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()` 的 `or` 写成 `and`
      ⇒ 两边都非空时返回**右边**（临时目录）⇒ 性能采样落进 `%TEMP%`：
      清理工具会连采样一起删、多用户机器上还会和别人的采样混在同一层，
      `_measure_perf` 事后按目录汇总时读到别人的数据。
    """
    p, _d = _fresh_probe(monkeypatch, tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    got = p._default_sink()
    assert got.startswith(str(tmp_path / "Local")), "必须落在 LOCALAPPDATA 下（实际 %r）" % (got,)

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert p._default_sink().startswith(tempfile.gettempdir()), "无 LOCALAPPDATA 才退临时目录"
