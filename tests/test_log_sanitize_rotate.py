# -*- coding: utf-8 -*-
"""运行日志守卫：脱敏 + 按大小轮转（2026-09-02 全检 P1）。

背景：
  1) 运行日志逐条记录绝对路径（`C:\\Users\\<用户名>\\Desktop\\…`）。该日志随程序分发、
     也会被用户回传排障，**用户名属个人身份信息**，落盘副本必须脱敏；
     GUI 文本框仍显示完整路径（本机排查需要），故脱敏只作用于 `_disk_log`。
  2) 原实现只追加不轮转，长期运行会无限增长（本机实测单文件已 >26 KB 且持续累积）。

本测试钉死两件事：脱敏**生效**且**不过度**（保留主目录之后的目录结构，否则排障价值归零）；
轮转**会触发**且**不超保留份数**。每类都带正向生效断言，防止「什么都没写所以什么都对」的假绿。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 8 条 base 全部保留为 assert msg；PASS 文案保留在 docstring 里，
  **刻意不写成 `assert True, ...`**（恒真断言）。
* `test_rotation_triggers_and_caps` 原是「若…elif…else」串联的**多分支检查**
  （未生成 .1 / 份数超限 / 都正常），迁移为**三条独立 assert**：原来是链式，
  第一条不过就短路在第一分支，第二条永不检查 —— 拆开是**有意加强**。
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src"),
           os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

# 自建主目录样本 —— **不要**用 `os.path.expanduser("~")`。
# 2026-10-18 CI 实测（本仓 CI 第一次真正跑到测试步）：runner 以 **SYSTEM** 账户运行，
# 其主目录是 `C:\WINDOWS\system32\config\systemprofile`，**不在 `Users\` 下**，
# 于是 `sanitize_path` 的兜底分支 `(?i:[A-Za-z]:[\\/]Users[\\/][^\\/\r\n]+)` 不命中，
# 用它构造样本的用例在 CI 恒红（当日 12 failed 之一）。
# 脱敏的契约本身是「`<盘>:/Users/<用户名>/` → `~`」，**与当前账户无关**，
# 故按该形态自建占位样本 —— 同时让三条用例在任何账户下都判定同一件事。
# （占位名不是真实账号，不触发 PII 守卫；`test_settings_pii` 查的是落盘 settings。）
_SAMPLE_HOME = "C:/Users/样例用户"


def test_sanitize_hides_home():
    """主目录段必须被替换成 ~，且不得残留用户名。

    ⚠ 为什么加 `out.startswith("~")`：原断言只检查「输出里没有用户名」，那是
    **必要不充分**的 —— 脱敏器若只把用户名换成别的占位、或只换用户名而留下
    `C:/Users/` 段，原断言照样通过。补上 `startswith` 才把「替换成了什么」钉住。
    """
    from monitor_tool.utils.log import sanitize_path
    user = os.path.basename(_SAMPLE_HOME)
    raw = _SAMPLE_HOME + "/Desktop/汇总表.xlsm"
    out = sanitize_path(raw)
    assert out.startswith("~"), "主目录段应被替换成 ~（原文未脱敏也会通过'不含用户名'，故必须单独断言）"
    assert user not in out, "脱敏后不含用户名"                # 局部 raw/out/user


def test_sanitize_keeps_tail():
    """脱敏不得过度：主目录之后的目录结构必须保留，否则日志失去排障价值。

    PASS 文案（迁移前 `_ok` 记录）：脱敏保留主目录之后的结构
    """
    from monitor_tool.utils.log import sanitize_path
    out = sanitize_path(_SAMPLE_HOME + "/Desktop/backups/a.xlsm")
    assert out.startswith("~"), "应替换主目录段"
    ok = "Desktop" in out and "backups" in out and "a.xlsm" in out
    assert ok, "脱敏保留主目录之后的结构"                      # 局部 out


def test_sanitize_forward_slash():
    """正斜杠写法（部分日志来自 COM/宏侧）同样要命中。

    PASS 文案（迁移前 `_ok` 记录）：正斜杠路径同样脱敏
    """
    from monitor_tool.utils.log import sanitize_path
    out = sanitize_path(_SAMPLE_HOME + "/Desktop/x.xlsm")
    assert out.startswith("~") and "Desktop/x.xlsm" in out, "正斜杠路径同样脱敏"


def test_sanitize_leaves_plain_text():
    """非路径文本不得被误伤（防止正则写宽把正常日志改坏）。

    PASS 文案（迁移前 `_ok` 记录）：普通日志文本不被误伤
    """
    from monitor_tool.utils.log import sanitize_path
    s = "===== 开始运行（宏：一键合并执行）=====\n"
    assert sanitize_path(s) == s, "普通日志文本不被误伤"


# ---------------------------------------------------------------------------
# 凭证脱敏（2026-10-30 · 评审 P3 收口）
# ---------------------------------------------------------------------------
_API_TOK = "LONG_SECRET_TOKEN_VALUE_1234567890"
_BT_TOK = "BOOTSTRAP_SECRET_0987654321"


@pytest.mark.parametrize("raw, secret, why", [
    ("界面入口：http://127.0.0.1:8770/?bt=" + _BT_TOK + "（打开一次即记住）",
     _BT_TOK, "一次性 bt 链接会出现在启动横幅/兜底提示里"),
    ("请求：GET /api/x?token=" + _API_TOK + "&a=1",
     _API_TOK, "查询串 token（历史遗留形态）"),
    ("请求：GET /api/x?a=1&token=" + _API_TOK,
     _API_TOK, "非首个查询参数同样要命中"),
    ("请求头：X-Api-Token: " + _API_TOK,
     _API_TOK, "头形态"),
    ("环境 MONITOR_API_TOKEN=" + _API_TOK,
     _API_TOK, "环境变量原样打印（诊断快照）"),
    ("环境 MONITOR_BOOTSTRAP_TOKEN=" + _BT_TOK,
     _BT_TOK, "bootstrap 环境变量"),
    ("Cookie: monitor_token=" + _API_TOK + "; Path=/; HttpOnly",
     _API_TOK, "cookie 罐"),
    ("自由文本里的裸值：" + _API_TOK,
     _API_TOK, "兜底网：值本身出现在任何位置都要抹掉"),
    # ⚠ 下面四例的凭证值**不在**当前环境里（日志可能是上一次会话的）——
    # 它们只能靠**样式规则**命中，用于把「样式规则」与「精确值兜底网」分开钉住。
    ("回看昨天的日志：GET /api/x?token=FOREIGN_SECRET_ABCDEF123&a=1",
     "FOREIGN_SECRET_ABCDEF123", "样式规则：非当前进程的 token 也要抹"),
    ("回看：X-Api-Token: FOREIGN_SECRET_ABCDEF123",
     "FOREIGN_SECRET_ABCDEF123", "样式规则：头形态"),
    ("回看：MONITOR_API_TOKEN=FOREIGN_SECRET_ABCDEF123",
     "FOREIGN_SECRET_ABCDEF123", "样式规则：环境变量形态"),
    ("回看：Cookie: monitor_token=FOREIGN_SECRET_ABCDEF123; Path=/",
     "FOREIGN_SECRET_ABCDEF123", "样式规则：cookie 形态"),
])
def test_sanitize_redacts_credential_forms(monkeypatch, raw, secret, why):
    """凭证的**每一种已知形态**都必须脱敏（落盘副本会随程序分发/回传）。

    ⚠ 判别力：删掉 `_SECRET_FORM_RES` 里任意一条规则（或兜底的精确值替换），
    对应参数就会红 —— 这是"改坏它必红"的变异点。
    """
    from monitor_tool.utils.log import sanitize_path
    monkeypatch.setenv("MONITOR_API_TOKEN", _API_TOK)
    monkeypatch.setenv("MONITOR_BOOTSTRAP_TOKEN", _BT_TOK)
    out = sanitize_path(raw)
    assert secret not in out, "%s：凭证原样落盘（%r）" % (why, out)
    assert "***" in out, "应当以 *** 占位（%r）" % out


def test_sanitize_credential_redaction_is_idempotent(monkeypatch):
    """重复脱敏不得再次改写（日志上游可能已经脱敏过一次）。"""
    from monitor_tool.utils.log import sanitize_path
    monkeypatch.setenv("MONITOR_API_TOKEN", _API_TOK)
    monkeypatch.setenv("MONITOR_BOOTSTRAP_TOKEN", _BT_TOK)
    raw = "http://127.0.0.1:8770/?bt=" + _BT_TOK
    once = sanitize_path(raw)
    assert sanitize_path(once) == once, (once, sanitize_path(once))


def test_sanitize_does_not_redact_short_secret_substrings(monkeypatch):
    """短 token（<8 字符）**不做**精确值全局替换 —— 否则会把正常日志改废。"""
    from monitor_tool.utils.log import sanitize_path
    monkeypatch.setenv("MONITOR_API_TOKEN", "abc")
    monkeypatch.delenv("MONITOR_BOOTSTRAP_TOKEN", raising=False)
    text = "abc 是普通文本里的三个字母，不能被全局抹掉"
    assert sanitize_path(text) == text, sanitize_path(text)


def test_sanitize_non_str_passthrough():
    """None / 空串安全穿透（原实现整体包在 try 里，抛异常也算一条 FAIL）。

    PASS 文案（迁移前 `_ok` 记录）：非字符串输入安全穿透
    """
    from monitor_tool.utils.log import sanitize_path
    # 原 try/except 的作用：抛异常 → 记 FAIL。pytest 下直接让异常冒泡即可，
    # 且描述挂在 assert 上（原来异常路径的 _bad 描述与正常路径同名）。
    assert sanitize_path(None) is None and sanitize_path("") == "", "非字符串输入安全穿透"


def test_disk_log_writes_sanitized():
    """端到端：_disk_log 落到磁盘的内容必须是脱敏后的（这是唯一落盘口）。

    PASS 文案（迁移前 `_ok` 记录）：_disk_log 落盘脱敏
    """
    from monitor_tool.utils import log as _log
    tmp = tempfile.mkdtemp(prefix="_logtest_")
    p = os.path.join(tmp, "run.log")
    old = os.environ.get("WB_RUN_LOG")
    os.environ["WB_RUN_LOG"] = p
    try:
        home = os.path.expanduser("~")
        user = os.path.basename(home.rstrip("\\/"))
        _log._disk_log("写前自动备份：%s\n" % os.path.join(home, "Desktop", "b.xlsm"))
        with open(p, encoding="utf-8") as fh:
            content = fh.read()
        # 原为 if/elif/else 串联（第一条不过就短路），拆三条 assert = 有意加强
        assert "b.xlsm" in content, "_disk_log 落盘脱敏"       # 内容必须落盘，防「没写所以全对」
        assert not (user and user in content), "_disk_log 落盘脱敏"
        assert "~" in content, "_disk_log 落盘脱敏"             # 防「未发生替换」的假绿
    finally:
        if old is None:
            os.environ.pop("WB_RUN_LOG", None)
        else:
            os.environ["WB_RUN_LOG"] = old
        shutil.rmtree(tmp, ignore_errors=True)


def test_rotation_triggers_and_caps():
    """超过阈值必须轮转，且历史分片不超过 MAX_LOG_BACKUPS。

    PASS 文案（迁移前 `_ok` 记录）：超阈值触发轮转且份数封顶（run.log.1, run.log.2）
    """
    from monitor_tool.utils import log as _log
    tmp = tempfile.mkdtemp(prefix="_logrot_")
    p = os.path.join(tmp, "run.log")
    old = os.environ.get("WB_RUN_LOG")
    os.environ["WB_RUN_LOG"] = p
    saved_max, saved_bk, saved_every = (
        _log.MAX_LOG_BYTES, _log.MAX_LOG_BACKUPS, _log._ROTATE_CHECK_EVERY)
    try:
        _log.MAX_LOG_BYTES = 100          # 阈值压到 100B，让轮转在几行内触发
        _log.MAX_LOG_BACKUPS = 2
        _log._ROTATE_CHECK_EVERY = 1

        # 触发 4 次轮转，验证保留份数被正确封顶
        for i in range(4):
            with open(p, "a", encoding="utf-8") as fh:
                fh.write("X" * 120)
            _log._rotate_if_needed(p)

        shards = sorted(f for f in os.listdir(tmp) if f.startswith("run.log."))
        # 原为 if/elif/else 链：第一条不过就短路，第二条永不检查 —— 拆开是有意加强
        assert "run.log.1" in shards, "超阈值触发轮转"            # 局部带 shards
        assert len(shards) <= 2, "轮转份数封顶"
    finally:
        _log.MAX_LOG_BYTES, _log.MAX_LOG_BACKUPS, _log._ROTATE_CHECK_EVERY = (
            saved_max, saved_bk, saved_every)
        if old is None:
            os.environ.pop("WB_RUN_LOG", None)
        else:
            os.environ["WB_RUN_LOG"] = old
        shutil.rmtree(tmp, ignore_errors=True)


def test_rotation_keeps_newest():
    """轮转后主文件必须是新的（内容不残留旧数据），且 .1 是紧邻的上一代。

    PASS 文案（迁移前 `_ok` 记录）：轮转后主文件重置且上一代保留
    """
    from monitor_tool.utils import log as _log
    tmp = tempfile.mkdtemp(prefix="_logrot2_")
    p = os.path.join(tmp, "run.log")
    saved_max, saved_every = _log.MAX_LOG_BYTES, _log._ROTATE_CHECK_EVERY
    try:
        _log.MAX_LOG_BYTES = 50
        _log._ROTATE_CHECK_EVERY = 1
        with Path(p).open("w", encoding="utf-8") as fh:
            fh.write("OLD" * 30)
        _log._rotate_if_needed(p)
        with open(p + ".1", encoding="utf-8") as fh:
            old_content = fh.read()
        # 原为 if/elif/else 链（第一条不过则第二条不检查）—— 拆开是有意加强
        assert "OLD" in old_content, "轮转保留上一代内容"          # 局部带 old_content
        assert not (os.path.exists(p) and os.path.getsize(p) > 0), "轮转后主文件重置"
    finally:
        _log.MAX_LOG_BYTES, _log._ROTATE_CHECK_EVERY = saved_max, saved_every
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# --------------------------------------------------------------------------- #
# 判据补齐（§470）：主目录闸门 / 凭证长度闸门 / 轮转边界 / 限频计数 / 回退链
#
# 为什么这一批必须补：这些判据的错法**都不会让日志少写一行**，只会让某一类
# 日志写错地方或写错分类 —— 正是"事故时才发现没证据"的那一族。
# --------------------------------------------------------------------------- #
@pytest.fixture()
def log_env(monkeypatch, tmp_path):
    """把落点搬进 tmp，并复位模块级可变状态（轮转计数 / 告警标志）。"""
    from monitor_tool.utils import log as _log

    p = tmp_path / "run.log"
    monkeypatch.setenv("WB_RUN_LOG", str(p))
    monkeypatch.setattr(_log, "_ROTATE_COUNTER", 0)
    monkeypatch.setattr(_log, "_DISK_LOG_WARNED", False)
    return _log, p


def test_home_pattern_only_whitelists_home_longer_than_three(monkeypatch):
    """主目录精确匹配的闸门是 `len(home) > 3`：3 字符以下只靠兜底正则。

    ⚠ 三个方向各有后果：
      · `>` 写成 `>=` ⇒ 3 字符的"主目录"（如 `C://`）被 `re.escape` 进精确分支，
        脱敏会把**盘符**当账号名抹掉（`C://Users//张三` → `~sr\张三`，反而暴露结构）；
      · `>` 写成 `<` ⇒ 正常长度的主目录**永远不参与精确匹配**，只剩 `Users\\` 兜底
        ⇒ 主目录不在 `Users\\` 下的机器（CI 以 SYSTEM 账户跑就是这个形态）整段不脱敏；
      · `and` 写成 `or` ⇒ 上一条同样的后果（非空 home 直接进精确分支）。
    """
    from monitor_tool.utils import log as _log

    # 用纯字母样本（不含反斜杠/盘符），避免本用例自己被路径转义问题绊住
    monkeypatch.setattr(_log.os.path, "expanduser", lambda *a, **k: "HOME")   # 4 字符
    assert "HOME" in _log._build_home_pattern().pattern, "正常长度主目录必须进精确分支"

    monkeypatch.setattr(_log.os.path, "expanduser", lambda *a, **k: "HOM")    # 3 字符
    pat3 = _log._build_home_pattern()
    assert "HOM" not in pat3.pattern, "3 字符不得进精确分支（否则盘符会被当账号抹掉）"
    assert pat3.search("D:/Users/someone/x") is not None, "兜底正则必须仍在"


def test_exact_secret_pattern_min_length_is_inclusive(monkeypatch):
    """凭证值兜底替换的长度闸门是 `>= 8`：**恰好 8 字符**的值必须参与。

    ⚠ `>=` 写成 `>` ⇒ 8 字符的令牌（真实令牌常见长度）不被抹掉 ⇒ 它照原样落盘，
      而样式化规则（`token=` 前缀）对"裸值"无效。
    """
    from monitor_tool.utils import log as _log

    monkeypatch.setattr(_log, "_EXACT_SECRET_CACHE", {})
    monkeypatch.setenv("MONITOR_API_TOKEN", "A" * 8)
    assert _log._exact_secret_pattern().search("A" * 8) is not None, "恰好 8 字符必须生效"

    monkeypatch.setenv("MONITOR_API_TOKEN", "B" * 7)
    assert _log._exact_secret_pattern() is None, "7 字符不参与（短值全局替换会毁掉正文）"


def test_exact_secret_cache_hits_and_is_bounded(monkeypatch):
    """缓存必须**命中**（同值返回同一对象）且**有界**（满 8 条先清再插）。

    ⚠ 两个方向各自丢掉一样东西：
      · `len(cache) >= 8` 写成 `<= 8` ⇒ 每次插入前都清空 ⇒ 缓存恒只有 1 条，
        令牌在 A/B 之间来回切换时每行都重新编译正则（日志热路径）；
      · 写成 `> 8` ⇒ 要到第 10 条才清 ⇒ 缓存能涨到 9 条，"有界"这句话不再成立。
    判据取**精确条数**而不是 `<= 8`：后者对两种错法都成立（末端长度都是个位数）。
    """
    from monitor_tool.utils import log as _log

    monkeypatch.setattr(_log, "_EXACT_SECRET_CACHE", {})
    monkeypatch.setenv("MONITOR_API_TOKEN", "tok-aaaaaaaa")
    first = _log._exact_secret_pattern()
    monkeypatch.setenv("MONITOR_API_TOKEN", "tok-bbbbbbbb")
    _log._exact_secret_pattern()
    monkeypatch.setenv("MONITOR_API_TOKEN", "tok-aaaaaaaa")
    assert _log._exact_secret_pattern() is first, "已缓存的值必须命中（不得每次清空）"
    assert len(_log._EXACT_SECRET_CACHE) == 2, "两个不同值必须能共存（清空不得每次发生）"

    # 满 8 条时插入第 9 条：必须先清空 ⇒ 只剩新的一条
    monkeypatch.setattr(_log, "_EXACT_SECRET_CACHE", {})
    for i in range(9):
        monkeypatch.setenv("MONITOR_API_TOKEN", "unique-%06d" % i)
        _log._exact_secret_pattern()
    assert len(_log._EXACT_SECRET_CACHE) == 1, \
        "满 8 条后插入第 9 条必须先清空（实际 %d 条）" % len(_log._EXACT_SECRET_CACHE)


def test_rotate_threshold_is_strictly_greater(tmp_path):
    """恰好等于 `MAX_LOG_BYTES` **要**轮转（判据是 `<` 不是 `<=`）。

    ⚠ `os.path.getsize(p) < MAX_LOG_BYTES` 的 `<` 写成 `<=` ⇒ 恰好卡在阈值上的文件
      永不轮转 —— 它已经到上限，之后每次写入都在把它继续撑大（上限形同不存在）。
    """
    from monitor_tool.utils import log as _log

    saved = _log.MAX_LOG_BYTES
    try:
        _log.MAX_LOG_BYTES = 64
        p = tmp_path / "exact.log"
        p.write_bytes(b"X" * 64)                        # 恰好等于阈值
        _log._rotate_if_needed(str(p))
        assert (tmp_path / "exact.log.1").exists(), "恰好到阈值必须轮转"

        q = tmp_path / "under.log"
        q.write_bytes(b"X" * 63)                        # 差 1 字节
        _log._rotate_if_needed(str(q))
        assert not (tmp_path / "under.log.1").exists(), "未到阈值不得轮转"
    finally:
        _log.MAX_LOG_BYTES = saved


def test_rotation_drops_the_oldest_beyond_backup_count(tmp_path):
    """超出保留份数的分片必须被**删除**（`i >= MAX_LOG_BACKUPS` 是 `>=`）。

    ⚠ `>=` 写成 `<=` ⇒ 三个分片全被 `os.remove` 掉（只留 `.1`），历史日志直接丢两份；
      写成 `>` ⇒ 最老的那份（`.3`）不被删，被 `os.replace` 覆盖前先撞名 ⇒ 分片链错位。
    """
    from monitor_tool.utils import log as _log

    saved_bk, saved_max = _log.MAX_LOG_BACKUPS, _log.MAX_LOG_BYTES
    try:
        _log.MAX_LOG_BACKUPS = 3
        _log.MAX_LOG_BYTES = 8
        p = tmp_path / "rot.log"
        p.write_bytes(b"NEW-CONTENT")
        (tmp_path / "rot.log.1").write_bytes(b"gen1")
        (tmp_path / "rot.log.2").write_bytes(b"gen2")
        (tmp_path / "rot.log.3").write_bytes(b"gen3")

        _log._rotate_if_needed(str(p))

        assert (tmp_path / "rot.log.1").read_bytes() == b"NEW-CONTENT", "主文件进 .1"
        assert (tmp_path / "rot.log.2").read_bytes() == b"gen1", ".1 进 .2"
        assert (tmp_path / "rot.log.3").read_bytes() == b"gen2", ".2 进 .3"
        assert not (tmp_path / "rot.log.4").exists(), "不得产生第 4 份（超出即丢弃）"
    finally:
        _log.MAX_LOG_BACKUPS, _log.MAX_LOG_BYTES = saved_bk, saved_max


def test_rotate_checked_on_first_write(log_env, monkeypatch):
    """**首写必须检查一次**（全新环境下 logs/ 可能是空的，也可能是上轮残留的超大文件）。

    ⚠ `_ROTATE_COUNTER == 1` 写成 `!= 1` ⇒ 首写不检查、其余每次都检查 —— 完全反过来：
      全新环境里那个 8MB+ 的残留日志要等到第 2 行才被整理，且此后每行 stat 一次。
    """
    _log, _p = log_env
    calls: list = []
    monkeypatch.setattr(_log, "_rotate_if_needed", lambda path: calls.append(path))
    monkeypatch.setattr(_log, "_ROTATE_CHECK_EVERY", 64)
    monkeypatch.setattr(_log, "_ROTATE_COUNTER", 0)

    _log._disk_log("x\n")
    assert len(calls) == 1, "首写必须检查一次轮转（实际 %d 次）" % len(calls)


def test_rotate_check_threshold_direction_via_state_injection(log_env, monkeypatch):
    """轮转检查的比较方向（`counter >= N`）：注入计数器把两个方向钉住。

    ⚠ `>=` 写成 `>` ⇒ 恰好第 N 次不检查（阈值边缘漏一轮）；
      `>=` 写成 `<=` ⇒ 第 N+6 次仍然检查（"每 N 次一次"退化成"每次都查"）。

    【诚实边界】当前实现把计数器在**触发时就清零**（`_ROTATE_COUNTER = 0` 在 if 内），
    而 `== 1` 在每次清零后的下一次写入都成立 ⇒ 生产路径上计数器恒为 1，
    "每 64 次一次"这条分支**实际不可达**（等价于每次写都 stat）。
    本用例通过**直接注入计数器**把比较的方向钉住：一旦有人把清零挪出 if（修掉那处
    性能缺陷），这两条断言立刻变成真实判据，而不是让变异体继续"看起来等价"。
    该缺陷已登记在 `docs/TODO.md`（需随下次 `src/**` 改动一起重建）。
    """
    _log, _p = log_env
    calls: list = []
    monkeypatch.setattr(_log, "_rotate_if_needed", lambda path: calls.append(path))
    monkeypatch.setattr(_log, "_ROTATE_CHECK_EVERY", 64)

    monkeypatch.setattr(_log, "_ROTATE_COUNTER", 63)     # 下一次写入恰好到 64
    _log._disk_log("x\n")
    assert len(calls) == 1, "恰好到 N 必须检查（`>=` 不是 `>`）"

    calls.clear()
    monkeypatch.setattr(_log, "_ROTATE_COUNTER", 2)      # 下一次写入到 3（远未到检查点）
    _log._disk_log("x\n")
    assert calls == [], "未到检查点不得 stat（`>=` 不是 `<=`）"


def test_run_log_path_ignores_empty_and_directory(monkeypatch, tmp_path):
    """`WB_RUN_LOG` 为空/空白/指向目录都回退默认路径（**文件**路径语义，P2-1）。

    ⚠ `if p and not os.path.isdir(p)` 的 `and` 写成 `or` ⇒ 空串也满足 `or` 的右半边
      ⇒ 返回 `""`，`_disk_log` 会对着空路径写（每行落盘失败）。
    """
    from monitor_tool.utils import log as _log

    monkeypatch.delenv("WB_RUN_LOG", raising=False)
    assert _log.run_log_path() == _log._default_run_log_path(), "未设置 ⇒ 默认"

    monkeypatch.setenv("WB_RUN_LOG", "   ")
    assert _log.run_log_path() == _log._default_run_log_path(), "纯空白 ⇒ 默认"

    monkeypatch.setenv("WB_RUN_LOG", str(tmp_path))
    assert _log.run_log_path() == _log._default_run_log_path(), "指向目录 ⇒ 无效配置 ⇒ 默认"

    monkeypatch.setenv("WB_RUN_LOG", str(tmp_path / "x.log"))
    assert _log.run_log_path() == str(tmp_path / "x.log"), "有效文件路径必须原样采用"


def test_disk_log_skips_makedirs_when_dir_exists(log_env, monkeypatch):
    """logs 目录已存在时**不得**再 `makedirs`（每行一次的多余系统调用）。

    ⚠ `if d and not os.path.isdir(d)` 的 `and` 写成 `or`、或 `not` 被删 ⇒ 每行都补建
      目录；`not` 被删时更糟：目录**不存在**反而不建 ⇒ 首次写入直接失败。
    """
    _log, p = log_env
    p.parent.mkdir(parents=True, exist_ok=True)
    calls: list = []
    real = _log.os.makedirs
    monkeypatch.setattr(_log.os, "makedirs",
                        lambda *a, **k: calls.append(a) or real(*a, **k))
    _log._disk_log("x\n")
    assert calls == [], "目录已存在时不得再 makedirs（实际 %r）" % (calls,)


def test_default_path_failure_never_retries_fallback(log_env, monkeypatch, tmp_path):
    """默认路径自己写失败时**绝不**再走"降级到默认路径"（那是自我递归）。

    ⚠ 三处判据任一反向都会走进降级：`use_default = (p == default)` 写成 `!=`、
      `if not use_default and ...` 的 `and` 写成 `or`、或 `not` 被删。
      后果是多一次注定失败的写入 + 一条"已降级到默认路径"的**假**告警。
    """
    _log, _p = log_env
    monkeypatch.delenv("WB_RUN_LOG", raising=False)
    as_dir = tmp_path / "logs"
    as_dir.mkdir()
    # 默认路径指向一个**目录** ⇒ open 必然抛 IsADirectoryError
    monkeypatch.setattr(_log, "_default_run_log_path", lambda: str(as_dir))
    calls: list = []
    monkeypatch.setattr(_log, "_write_default_fallback",
                        lambda s, e: calls.append(s) or True)
    _log._disk_log("x\n")
    assert calls == [], "默认路径失败不得再降级（会自我递归）"


def test_disk_log_failure_warns_exactly_once(log_env, monkeypatch, tmp_path, capsys):
    """落盘失败**首次必须告警**，后续不刷屏。

    ⚠ `if not _DISK_LOG_WARNED:` 的 `not` 被删 ⇒ 首次静默、第二次起才响
      ⇒ "日志写不进去"这件事在最关键的第一条上无声无息（旧实现就是静默吞掉）。
    """
    _log, _p = log_env
    blocker = tmp_path / "blocker"
    blocker.write_text("我是文件，不是目录", encoding="utf-8")
    monkeypatch.setenv("WB_RUN_LOG", str(blocker / "run.log"))
    monkeypatch.setattr(_log, "_write_default_fallback", lambda s, e: False)

    _log._disk_log("一\n")
    first = capsys.readouterr().out
    _log._disk_log("二\n")
    second = capsys.readouterr().out
    assert "落盘失败" in first, "首次失败必须告警（静默失效正是要消灭的形态）"
    assert "落盘失败" not in second, "后续不得刷屏（实际：%r）" % (second,)


def test_write_default_fallback_creates_dir_and_handles_bare_name(
        monkeypatch, tmp_path, capsys):
    """降级写默认路径：目录缺失要补建、无目录段不得 `makedirs("")`、告警只一次。

    ⚠ `if d2 and not os.path.isdir(d2)`：`and`→`or` ⇒ 无目录段时去 `makedirs("")`
      （抛错后被 `except` 吞掉 ⇒ **降级永久失败**，日志整条流无盘可落）。
    """
    from monitor_tool.utils import log as _log

    nested = tmp_path / "a" / "b" / "run.log"
    monkeypatch.setattr(_log, "_default_run_log_path", lambda: str(nested))
    monkeypatch.setattr(_log, "_DISK_LOG_WARNED", False)
    monkeypatch.setenv("WB_RUN_LOG", "whatever.log")
    assert _log._write_default_fallback("hello\n", OSError("ro")) is True
    assert nested.parent.is_dir(), "默认目录不存在必须补建"
    assert "WB_RUN_LOG" not in os.environ, "降级成功后必须摘掉环境变量"
    assert "降级到默认路径" in capsys.readouterr().out, "降级必须留痕"

    os.environ["WB_RUN_LOG"] = "whatever.log"
    _log._write_default_fallback("again\n", OSError("ro"))
    assert "降级到默认路径" not in capsys.readouterr().out, "同一进程内只告警一次"

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_log, "_default_run_log_path", lambda: "bare.log")
    monkeypatch.setattr(_log, "_DISK_LOG_WARNED", False)
    assert _log._write_default_fallback("x\n", OSError("ro")) is True, \
        "无目录段时不得去 makedirs('')"


def test_log_tag_three_families_and_non_string():
    """标签推断：err / warn / ok 三族各认各的关键字，非字符串返回 None。

    ⚠ `any(k in s for k in (...))` 的 `in` 写成 `not in` ⇒ 任何"不含该族全部关键字"的
      文本都被判成 err（实际是**几乎所有文本**）⇒ 界面上一切日志变红；
      `if not isinstance(s, str)` 的 `not` 被删 ⇒ 字符串一律返回 None（不染色），
      而非字符串会去 `k in 123` 抛 TypeError。
    """
    from monitor_tool.utils import log as _log

    assert _log._log_tag("打开失败") == "err"
    assert _log._log_tag("注意：文件较大") == "warn"
    assert _log._log_tag("已完成") == "ok"
    assert _log._log_tag("普通一行") is None, "无关键字不得染色"
    assert _log._log_tag(123) is None, "非字符串必须安静返回 None（不许抛）"
