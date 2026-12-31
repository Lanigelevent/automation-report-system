# -*- coding: utf-8 -*-
"""发布产物签名器（W1-1 · 内部 CA）的行为守卫。

## 为什么这条套件必须存在

签名链路的失败形态**几乎全是假绿**：签了 0 个文件也 rc=0、密码没接上就
"跳过"、`signtool verify` 不通过却当成功、用错证书签出一包"看起来已签"的
产物。W1-1 之前在 ci.yml 里就同时存在前两种（见 ``tools/sign_dist.py`` 模块
docstring 与 ``docs/签名与根证书部署.md`` §四）。

本套件按 ADR-6 用**行为判据**（真实调用 + 报告读回 + 真实签一个 PE 再看结构/
篡改后是否判红），不读源码做字面断言。分两层：

1. **注入层**（快、确定性）：替身 ``_run_signtool`` / ``_authenticode``，
   钉住「参数形态、失败聚合、信任门槛、指纹比对、退出码」；
2. **真实层**（E2E）：现场生成一次性内部 CA（``tools/make_signing_cert.py``）
   → 签一份真实 PE（venv 的 python.exe 副本）→ 结构读回 → 改一个字节后
   验签必须失败 → 未部署根证书时严格验签必须判红。
   环境缺失（openssl / signtool / PE 文件）⇒ **显式 SKIP**，绝不当通过。

## 本套件自己的判别力

真实层不是"跑通就算"：``test_real_tamper_is_detected`` 与
``test_real_strict_verify_fails_without_root`` 是对抗路径。变异实证（忽略
verify 结果 / 去掉指纹比对 ⇒ 本套件判红）见 ``docs/开发日志.md`` §148。

运行： py -3 tests/test_signing.py
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_TOOLS = os.path.join(_ROOT, "tools")
_SRC = os.path.join(_ROOT, "src")
for _p in (_ROOT, _TOOLS, _SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import make_signing_cert as MC  # noqa: E402  （tools/ 先入 sys.path 才可导入）
import sign_dist as S  # noqa: E402

# 共享判据（W1-2：sign_dist 与更新侧**同一实现**）—— 这里直接测那个模块本身，
# 而不是仅经由 sign_dist 的再导出，否则「再导出被删」与「实现变坏」会混在一起。
from monitor_tool.utils import authenticode as A  # noqa: E402

#: 本套件在**仓库外**建的一次性目录（抛掷 CA / 被签名的 PE 副本），模块结束统一清理。
#: 为什么要自己管而不用 `tmp_path_factory`：见 `_scratch_dir` 的 docstring（CI 的 basetemp 在仓内）。
_SCRATCH: list[str] = []

#: 测试素材的证书主体：**必须**与生产 DN 不同名（§161 轮实测踩出的坑）。
#: 生产根证书一旦装进本机 `LocalMachine\Root`（签名运维三步的第三步），CryptoAPI 按
#: **主体名**挑下级 CA 的候选 ⇒ 一次性测试 CA 的叶证书会去撞那条**同名但不同密钥**的正式根 ⇒
#: 链建不起来 ⇒ `signtool` 直接拒绝签发：`The signer's certificate is not valid for signing`
#: （而 `openssl verify -CAfile` 依旧 `OK` —— 纯 openssl 口径看不出任何异常）。
#: ⇒ 只要「开发机 = 签名机 = runner」同机（本仓现状），复用生产 DN 的测试素材就会**整批假红**，
#:   且红得像是签名器坏了。测试素材从此带 `TEST` 字样，顺带也根治了
#:   「把测试 CA 那一轮当成正式签名件」这类误判（`docs/签名与根证书部署.md` §九 常见误判 2）。
TEST_CA_SUBJECT = "/CN=MonitorTool TEST Root CA/O=MonitorTool TEST"
TEST_LEAF_SUBJECT = "/CN=MonitorTool TEST Code Signing/O=MonitorTool TEST"
TEST_LEAF_CN = "MonitorTool TEST Code Signing"


# ---------------------------------------------------------------------------
# 替身：signtool 与 PowerShell 读回
# ---------------------------------------------------------------------------
class FakeRunner:
    """可编程的 signtool 替身：按 mode 返回不同 rc/输出，并完整记录 argv。"""

    def __init__(self, *, sign_rc: int = 0, verify_rc: int = 0,
                 sign_output: str = "Done", verify_output: str = "Successfully verified"):
        self.sign_rc = sign_rc
        self.verify_rc = verify_rc
        self.sign_output = sign_output
        self.verify_output = verify_output
        self.calls: list[list[str]] = []

    def __call__(self, signtool: str, args: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(list(args))
        if args and args[0] == "sign":
            return subprocess.CompletedProcess(args, self.sign_rc, stdout=self.sign_output)
        return subprocess.CompletedProcess(args, self.verify_rc, stdout=self.verify_output)

    def modes(self) -> list[str]:
        return [c[0] for c in self.calls]


def _fake_info(*, present: bool = True, subject: str = "CN=MonitorTool Internal Code Signing",
               thumbprint: str = "AB" * 20) -> dict:
    return {"Present": present, "Subject": subject,
            "Thumbprint": thumbprint, "Status": "UnknownError"}


@pytest.fixture()
def wiring(monkeypatch, tmp_path):
    """把两个外部依赖换成替身；返回 (runner, infos, set_infos, files)。"""
    files = []
    for name in ("a.exe", "b.exe"):
        path = tmp_path / name
        path.write_bytes(b"MZ-fake-%s" % name.encode())
        files.append(str(path))
    runner = FakeRunner()
    infos: dict[str, dict] = {}
    monkeypatch.setattr(S, "_run_signtool", runner)
    monkeypatch.setattr(S, "_authenticode", lambda path: infos.get(os.path.basename(path)))
    # 【§179 A-8】库里探针必须是**确定的**：不换成替身的话，`process()` 默认会去查
    # 当前身份的证书库 ⇒ 同一份测试在"装过签名证书的机器"与"干净的 CI"上走不同分支，
    # 断言就成了环境的函数（本仓反复栽过这一类：把"本机有"当成"判据说有"）。
    # 默认按"库里没有"= 降级形态跑，库里分支由专门用例显式测。
    monkeypatch.setattr(S, "_cert_in_store", lambda tp: False)
    return runner, infos, files


def _default_infos(infos: dict, files: list[str]) -> None:
    for path in files:
        infos[os.path.basename(path)] = _fake_info()


# ---------------------------------------------------------------------------
# 纯函数：指纹归一化 / 产物展开 / base64 解码
# ---------------------------------------------------------------------------
class TestPureHelpers:
    def test_normalize_thumbprint(self):
        assert S.normalize_thumbprint("ab:cd ef-12") == "ABCDEF12"
        assert S.normalize_thumbprint("") == ""

    def test_resolve_files_relative_to_root_dedupes_and_rejects_non_exe(self, tmp_path):
        (tmp_path / "x.exe").write_bytes(b"MZ")
        (tmp_path / "y.EXE").write_bytes(b"MZ")
        (tmp_path / "notes.txt").write_text("n/a", encoding="utf-8")
        exes, rejected = S.resolve_files(
            ["x.exe", "*.exe", "*.EXE", "notes.txt"], root=str(tmp_path))
        assert [os.path.basename(p) for p in exes] == ["x.exe", "y.EXE"]
        assert [os.path.basename(p) for p in rejected] == ["notes.txt"]

    def test_resolve_files_missing_pattern_is_empty_not_error(self, tmp_path):
        assert S.resolve_files(["nope/*.exe"], root=str(tmp_path)) == ([], [])

    def test_decode_cert_b64_writes_der_with_leading_0x30(self, tmp_path):
        payload = b"\x30\x82\x01\x00fake-pfx"
        path = S.decode_cert_b64(base64.b64encode(payload).decode("ascii"), str(tmp_path))
        assert os.path.isfile(path)
        assert open(path, "rb").read() == payload

    @pytest.mark.parametrize("value,needle", [
        ("", "为空"),
        ("!!!not-base64!!!", "无法解码"),
        (base64.b64encode(b"\x01\x02").decode("ascii"), "不是 DER/PFX"),
    ])
    def test_decode_cert_b64_rejects_bad_input(self, tmp_path, value, needle):
        with pytest.raises(S.SignError, match=needle):
            S.decode_cert_b64(value, str(tmp_path))


# ---------------------------------------------------------------------------
# 共享 Authenticode 判据（W1-2：更新侧与签名器**同一实现**）
# ---------------------------------------------------------------------------
def _sig(*, present: bool = True, status: str = "Valid",
         thumbprint: str = "AB" * 20, subject: str = "CN=MonitorTool") -> dict:
    return {"Present": present, "Status": status,
            "Thumbprint": thumbprint if present else "",
            "Subject": subject}


class TestAuthenticodeShared:
    """``evaluate_signature`` 的三条判据各自**单独**缺失都必须判不通过。

    这三条是「SHA256 + 签名双验」里的**真实性**那一半（完整性由调用方的 SHA256
    负责）。任何一条退化成恒过 ⇒ 「谁都能换掉安装包」⇒ 必须逐条钉住。
    """

    def test_normalize_is_accepted_in_any_common_shape(self):
        assert A.normalize_thumbprint("ab:cd ef-12") == "ABCDEF12"
        assert A.normalize_thumbprint("  ") == ""

    @pytest.mark.parametrize("info,expected,needle", [
        # ① 读不到 ⇒ 无法判定（**不是**「没签名」，也绝不放行）
        (None, "AB" * 20, "无法读取"),
        # ② 没签名
        (_sig(present=False, status="NotSigned"), "AB" * 20, "没有数字签名"),
        # ③ 有签名但本机信任链不认（未装内部 CA 根证书的典型形态）
        (_sig(status="UnknownError"), "AB" * 20, "不受信任"),
        (_sig(status="HashMismatch"), "AB" * 20, "不受信任"),
        # ④ 本地没配信任锚 ⇒ 「清单说它是谁」不足以证明「它就是谁」
        (_sig(), "", "未配置"),
        # ⑤ 签名人不是我们那个
        (_sig(thumbprint="CD" * 20), "AB" * 20, "指纹不符"),
    ], ids=["unreadable", "unsigned", "untrusted-unknown", "untrusted-hash",
            "no-pin", "wrong-thumb"])
    def test_each_missing_condition_rejects(self, info, expected, needle):
        ok, why = A.evaluate_signature(info, expected)
        assert ok is False, "判据给了绿灯：%s" % why
        assert needle in why

    def test_all_conditions_met_passes_and_normalizes(self):
        # 用户抄来的指纹可能带冒号/空格/连字符/小写 —— 归一化后一致就必须通过。
        ok, why = A.evaluate_signature(_sig(thumbprint="ab:ab ab-ab" + "ab" * 16),
                                       "AB" * 20)
        assert ok is True, why

    def test_read_signature_returns_none_when_powershell_missing(self, monkeypatch):
        def boom(*_a, **_k):
            raise OSError("powershell 不存在")
        monkeypatch.setattr(A.subprocess, "run", boom)
        assert A.read_signature("whatever.exe") is None

    def test_read_signature_returns_none_on_timeout(self, monkeypatch):
        def slow(*_a, **_k):
            raise subprocess.TimeoutExpired(cmd="powershell", timeout=1)
        monkeypatch.setattr(A.subprocess, "run", slow)
        assert A.read_signature("whatever.exe", timeout=0.01) is None

    @pytest.mark.parametrize("stdout,rc", [
        ("not json at all", 0),
        ("", 0),
        ('{"Present": true}', 1),
        ("[1,2,3]", 0),
        ('"just a string"', 0),
    ], ids=["garbage", "empty", "rc-fail", "array", "scalar"])
    def test_read_signature_rejects_unparseable_output(self, monkeypatch, stdout, rc):
        class CP:
            returncode = rc
            stdout = None
        cp = CP()
        cp.stdout = stdout
        monkeypatch.setattr(A.subprocess, "run", lambda *_a, **_k: cp)
        assert A.read_signature("whatever.exe") is None

    def test_read_signature_passes_path_via_env_not_argv(self, monkeypatch, tmp_path):
        """路径必须走环境变量：拼进 PowerShell 命令行 = 引号/注入面。"""
        target = tmp_path / "has space & quote'.exe"
        target.write_bytes(b"MZ")
        seen: dict = {}

        class CP:
            returncode = 0
            stdout = '{"Present": false, "Subject": "", "Thumbprint": "", "Status": "NotSigned"}'

        def fake_run(argv, **kwargs):
            seen["argv"] = list(argv)
            seen["env"] = dict(kwargs["env"])
            return CP()

        monkeypatch.setattr(A.subprocess, "run", fake_run)
        info = A.read_signature(str(target))
        assert info is not None and info["Status"] == "NotSigned"
        joined = " ".join(seen["argv"])
        assert str(target) not in joined and target.name not in joined
        assert seen["env"][A.CHECK_PATH_ENV] == os.path.abspath(str(target))

    def test_powershell_is_invoked_via_absolute_system32_path(self, monkeypatch):
        """SEC-03：PowerShell 必须走 System32 绝对路径（防当前目录同名 exe 劫持）。"""
        seen: dict = {}

        class CP:
            returncode = 1
            stdout = ""

        def fake_run(argv, **kwargs):
            seen["argv"] = list(argv)
            return CP()

        monkeypatch.setattr(A.subprocess, "run", fake_run)
        assert A.read_signature("whatever.exe") is None
        exe = seen["argv"][0]
        assert os.path.isabs(exe), "必须是绝对路径：%r" % exe
        assert "system32" in exe.lower() and exe.lower().endswith("powershell.exe"), exe
        assert os.path.isfile(exe), "路径必须真实存在（不是 System32 根目录的臆测路径）：%r" % exe

    def test_system32_exe_prefers_systemroot_when_windir_absent(self, monkeypatch):
        """SEC-03：SystemRoot 存在而 WINDIR 缺失时仍取 SystemRoot（or 链两臂都成立）。"""
        monkeypatch.setenv("SystemRoot", r"D:\FakeWin")
        monkeypatch.delenv("WINDIR", raising=False)
        got = A._system32_exe("powershell.exe").lower()
        assert got == r"d:\fakewin\system32\windowspowershell\v1.0\powershell.exe", got


# ---------------------------------------------------------------------------
# process()：参数形态 / 失败聚合 / 信任门槛 / 指纹比对 / 报告
# ---------------------------------------------------------------------------
class TestProcessInjected:
    def test_sign_argv_and_report(self, wiring, tmp_path):
        runner, infos, files = wiring
        _default_infos(infos, files)
        report = tmp_path / "report.json"
        rc = S.process(files, signtool="signtool.exe", cert="C:/k/signing.pfx",
                       password="pw", timestamp_url="http://ts.example",
                       verify_only=False,
                       # 故意用「带分隔符 + 小写」的形态：证明归一化真的在生效
                       expect_thumbprint="-".join(["ab"] * 20),
                       allow_untrusted=False, report_path=str(report))
        assert rc == 0
        sign_call = runner.calls[0]
        assert sign_call[:5] == ["sign", "/f", "C:/k/signing.pfx", "/p", "pw"]
        assert "/fd" in sign_call and "SHA256" in sign_call
        assert "/tr" in sign_call and "http://ts.example" in sign_call
        assert "/td" in sign_call
        assert sign_call[-1] == files[0]
        assert runner.modes().count("verify") == len(files)
        assert runner.calls[1] == ["verify", "/pa", "/v", files[0]]

        data = json.loads(report.read_text(encoding="utf-8"))
        assert data["mode"] == "sign"
        assert data["trustVerified"] is True
        assert data["signer"]["thumbprint"] == "AB" * 20
        rec = data["files"][0]
        assert rec["ok"] is True and rec["signerThumbprint"] == "AB" * 20
        assert rec["sha256"] == hashlib.sha256(open(files[0], "rb").read()).hexdigest()

    def test_sign_failure_is_aggregated_across_files(self, wiring, tmp_path):
        runner, infos, files = wiring
        runner.sign_rc = 1
        runner.sign_output = "SignTool Error: Access is denied"
        _default_infos(infos, files)
        rc = S.process(files, signtool="signtool.exe", cert="c.pfx", password="pw",
                       timestamp_url=None, verify_only=False, expect_thumbprint="",
                       allow_untrusted=False, report_path=str(tmp_path / "r.json"))
        assert rc == 1
        assert runner.modes() == ["sign", "sign"]  # 两个都尝试了，不是首个失败就中止
        data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
        failed = [r for r in data["files"] if not r["ok"]]
        assert len(failed) == 2
        assert all("Access is denied" in r["error"] for r in failed)

    def test_verify_failure_is_fatal_with_remediation(self, wiring, tmp_path, capsys):
        runner, infos, files = wiring
        runner.verify_rc = 1
        runner.verify_output = "0x800B010A: A certificate chain could not be built"
        _default_infos(infos, files)
        rc = S.process(files[:1], signtool="signtool.exe", cert="c.pfx", password="pw",
                       timestamp_url=None, verify_only=False, expect_thumbprint="",
                       allow_untrusted=False, report_path=str(tmp_path / "r.json"))
        assert rc == 1
        err = capsys.readouterr().err
        assert "0x800B010A" in err
        assert "install_internal_ca.ps1" in err  # 必须给出可执行补救，而不是只说失败
        data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
        assert data["trustVerified"] is False

    def test_allow_untrusted_relaxes_trust_but_still_reads_structure(self, wiring, tmp_path):
        runner, infos, files = wiring
        runner.verify_rc = 1
        _default_infos(infos, files)
        rc = S.process(files, signtool="signtool.exe", cert="c.pfx", password="pw",
                       timestamp_url=None, verify_only=False, expect_thumbprint="",
                       allow_untrusted=True, report_path=str(tmp_path / "r.json"))
        assert rc == 0
        data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
        assert data["trustVerified"] is False
        assert data["allowUntrustedRoot"] is True

    def test_allow_untrusted_does_not_skip_structure_check(self, wiring, tmp_path):
        runner, infos, files = wiring
        runner.verify_rc = 1
        infos[os.path.basename(files[0])] = None  # 结构读不到 ⇒ 无法判定
        rc = S.process(files[:1], signtool="signtool.exe", cert="c.pfx", password="pw",
                       timestamp_url=None, verify_only=False, expect_thumbprint="",
                       allow_untrusted=True, report_path=str(tmp_path / "r.json"))
        assert rc == 1  # 「没验」不能当「验过」

    def test_unsigned_file_fails_even_with_allow_untrusted(self, wiring, tmp_path):
        runner, infos, files = wiring
        runner.verify_rc = 1
        infos[os.path.basename(files[0])] = _fake_info(present=False)
        rc = S.process(files[:1], signtool="signtool.exe", cert="c.pfx", password="pw",
                       timestamp_url=None, verify_only=False, expect_thumbprint="",
                       allow_untrusted=True, report_path=str(tmp_path / "r.json"))
        assert rc == 1

    def test_expected_thumbprint_mismatch_fails(self, wiring, tmp_path, capsys):
        runner, infos, files = wiring
        infos[os.path.basename(files[0])] = _fake_info(thumbprint="CD" * 20)
        rc = S.process(files[:1], signtool="signtool.exe", cert="c.pfx", password="pw",
                       timestamp_url=None, verify_only=False, expect_thumbprint="ab" * 20,
                       allow_untrusted=False, report_path=str(tmp_path / "r.json"))
        assert rc == 1
        assert "签名指纹不符" in capsys.readouterr().err

    def test_verify_only_skips_signing_and_needs_no_cert(self, wiring, tmp_path):
        runner, infos, files = wiring
        _default_infos(infos, files)
        rc = S.process(files[:1], signtool="signtool.exe", cert=None, password=None,
                       timestamp_url=None, verify_only=True, expect_thumbprint="",
                       allow_untrusted=False, report_path=str(tmp_path / "r.json"))
        assert rc == 0
        assert runner.modes() == ["verify"]
        data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
        assert data["mode"] == "verify-only"

    def test_no_timestamp_omits_tr_and_td(self, wiring, tmp_path):
        runner, infos, files = wiring
        _default_infos(infos, files)
        S.process(files[:1], signtool="signtool.exe", cert="c.pfx", password="pw",
                  timestamp_url=None, verify_only=False, expect_thumbprint="",
                  allow_untrusted=False, report_path=None)
        assert "/tr" not in runner.calls[0] and "/td" not in runner.calls[0]


# ---------------------------------------------------------------------------
# main()：fail-closed 前置（这些分支以前正是"静默成功"的来源）
# ---------------------------------------------------------------------------
class TestMainFailClosed:
    def test_no_artifacts_is_rc2_not_zero(self, tmp_path, capsys):
        rc = S.main(["--files", str(tmp_path / "nope" / "*.exe")])
        assert rc == 2  # 显式 SKIP，不是通过
        assert "SKIPPED" in capsys.readouterr().err

    def test_dry_run_lists_without_sign_or_report(self, tmp_path, capsys):
        exe = tmp_path / "a.exe"
        exe.write_bytes(b"MZ")
        report = tmp_path / "r.json"
        rc = S.main(["--dry-run", "--files", str(exe), "--report", str(report)])
        assert rc == 0
        assert not report.exists()
        assert "产物" in capsys.readouterr().out

    def test_non_exe_is_rejected(self, tmp_path):
        txt = tmp_path / "notes.txt"
        txt.write_text("x", encoding="utf-8")
        assert S.main(["--files", str(txt)]) == 1

    def test_empty_cert_b64_env_is_fatal(self, tmp_path, monkeypatch):
        exe = tmp_path / "a.exe"
        exe.write_bytes(b"MZ")
        monkeypatch.delenv("W11_TEST_B64_ABSENT", raising=False)
        rc = S.main(["--files", str(exe), "--signtool", sys.executable,
                     "--cert-b64-env", "W11_TEST_B64_ABSENT",
                     "--password-env", "W11_TEST_PW",
                     "--report", str(tmp_path / "r.json")])
        assert rc == 1

    def test_empty_password_env_is_fatal(self, tmp_path, monkeypatch):
        exe = tmp_path / "a.exe"
        exe.write_bytes(b"MZ")
        pfx = tmp_path / "signing.pfx"
        pfx.write_bytes(b"\x30fake")
        monkeypatch.delenv("W11_TEST_PW_ABSENT", raising=False)
        rc = S.main(["--files", str(exe), "--cert", str(pfx),
                     "--signtool", sys.executable,
                     "--password-env", "W11_TEST_PW_ABSENT",
                     "--report", str(tmp_path / "r.json")])
        assert rc == 1

    def test_missing_cert_file_is_fatal(self, tmp_path):
        exe = tmp_path / "a.exe"
        exe.write_bytes(b"MZ")
        rc = S.main(["--files", str(exe), "--cert", str(tmp_path / "absent.pfx"),
                     "--signtool", sys.executable,
                     "--report", str(tmp_path / "r.json")])
        assert rc == 1

    def test_verify_only_passes_no_cert_or_password_to_process(self, tmp_path, monkeypatch):
        exe = tmp_path / "a.exe"
        exe.write_bytes(b"MZ")
        seen = {}

        def fake_process(files, **kwargs):
            seen.update(kwargs)
            return 0

        monkeypatch.setattr(S, "process", fake_process)
        rc = S.main(["--verify-only", "--files", str(exe),
                     "--signtool", sys.executable, "--report", str(tmp_path / "r.json")])
        assert rc == 0
        assert seen["cert"] is None and seen["password"] is None
        assert seen["verify_only"] is True


# ---------------------------------------------------------------------------
# dev.py：sign 是纯透传，退出码原样透传（不许被 argparse 吃掉）
# ---------------------------------------------------------------------------
class TestDevPassthrough:
    def test_sign_subcommand_reaches_sign_dist(self, tmp_path):
        import dev  # tools/ 已在 sys.path

        exe = tmp_path / "a.exe"
        exe.write_bytes(b"MZ")
        assert dev.main(["sign", "--dry-run", "--files", str(exe),
                         "--report", str(tmp_path / "r.json")]) == 0

    def test_sign_subcommand_propagates_skip_rc(self, tmp_path):
        import dev

        assert dev.main(["sign", "--files", str(tmp_path / "nope" / "*.exe"),
                         "--report", str(tmp_path / "r.json")]) == 2

    def test_sign_is_listed(self, capsys):
        import dev

        assert dev.main(["list"]) == 0
        assert "sign" in capsys.readouterr().out


@pytest.fixture(scope="module", autouse=True)
def _scratch_cleanup():
    """模块结束把所有仓外一次性目录清掉（即使断言失败也走 yield 之后那段）。"""
    yield
    for d in list(_SCRATCH):
        shutil.rmtree(d, ignore_errors=True)
    _SCRATCH.clear()


def _scratch_dir(kind: str) -> str:
    """在**仓库之外**建一次性目录（放抛掷 CA / 被签名的 PE 副本）。

    ⚠ 为什么不能用 `tmp_path_factory`（CI run 1716 的 gate-test 就是这么炸的，6 个 error）：
    CI 里 pytest 的 `--basetemp` 被显式指到**仓内** `$GITHUB_WORKSPACE/repo/.pytest-tmp/main`
    （R0-1 修复：不指定就会踩 Windows 收尾期 `cleanup_dead_symlinks` 的 `PermissionError`
    ⇒ 摘要不打印 ⇒ 覆盖率棘轮被静默跳过）⇒ `tmp_path_factory.mktemp()` 落在仓库里 ⇒
    `make_signing_cert.generate()` 的红线「私钥绝不入库」当场拒绝。
    ⇒ 两条规矩各自都成立，撞在一起必须由"测试素材"这侧让路：**签名材料一律出仓**。
    ⚠ 这里直接拿生成器自己那个 `_inside_repo` 做断言（同一个谓词，不另写一份判断）——
    它哪天变了，本套件会立刻以断言失败的方式暴露，而不是悄悄又生成进仓库里。
    """
    d = tempfile.mkdtemp(prefix="monitor_w11_%s_" % kind)
    assert not MC._inside_repo(d), "抛掷签名素材落进了仓库内：%s" % d
    _SCRATCH.append(d)
    return d


# ---------------------------------------------------------------------------
# 真实层：一次性 CA → 签真实 PE → 结构读回 / 篡改判红 / 未受信严格判红
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def real_materials(tmp_path_factory):
    """现场生成一次性内部 CA，并准备一份真实 PE 副本；缺工具则显式 SKIP。"""
    openssl = MC.find_openssl()
    signtool = S.discover_signtool()
    if not openssl:
        pytest.skip("本机找不到 openssl（Git for Windows 常见位置也没有）—— 真实签名 E2E 显式 SKIP，非通过")
    if not signtool:
        pytest.skip("本机找不到 signtool.exe（需 Windows SDK）—— 真实签名 E2E 显式 SKIP，非通过")
    pe_src = os.path.join(_ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
    if not os.path.isfile(pe_src):
        pytest.skip("venv 解释器不存在，无法取真实 PE 样本 —— 真实签名 E2E 显式 SKIP，非通过")

    out = _scratch_dir("ca")
    password = "e2e-pass"
    # ⚠ 用**测试专用 DN**（理由见 TEST_CA_SUBJECT 上方注释：与生产 DN 同名会在
    #   CryptoAPI 里撞上本机已装的正式根 ⇒ signtool 拒绝签发，整批假红）。
    material = MC.generate(str(out), password, openssl=openssl,
                           ca_subject=TEST_CA_SUBJECT, leaf_subject=TEST_LEAF_SUBJECT)
    work = _scratch_dir("pe")
    exe = os.path.join(work, "monitor_tool.exe")
    shutil.copy2(pe_src, exe)
    return {"openssl": openssl, "signtool": signtool, "password": password,
            "pfx": material["paths"]["leaf_pfx"], "exe": exe, "work": str(work)}


def _sign_real(m, exe=None, **overrides):
    """用真实 signtool 签一份 PE（不开时间戳：避免网络依赖），返回 rc 与报告。"""
    exe = exe or m["exe"]
    report = os.path.join(m["work"], "sign_report.json")
    kwargs = dict(files=[exe], signtool=m["signtool"], cert=m["pfx"],
                  password=m["password"], timestamp_url=None, verify_only=False,
                  expect_thumbprint="", allow_untrusted=True, report_path=report)
    kwargs.update(overrides)
    report = kwargs["report_path"]
    rc = S.process(**kwargs)
    data = json.loads(open(report, encoding="utf-8").read()) if os.path.isfile(report) else {}
    return rc, data


def test_test_materials_dn_differs_from_production():
    """钉住「测试素材的证书主体 ≠ 生产主体」这条不变量。

    为什么要有这一条（而不是靠注释）：生产根证书一旦装进本机 `LocalMachine\\Root`
    （签名运维三步的第三步，2026-11-01 落地），**同名**的一次性测试 CA 就会被 CryptoAPI
    拿正式根去建链 ⇒ 叶证书判"不能用于签名" ⇒ 本套件真实层 5 个用例整批红，
    而 `openssl verify` 一侧完全正常 —— 红因与代码无关，只与"这台机装过根"有关。
    把 DN 分离之后，必须防住"顺手改回生产 DN"的复发，所以用断言钉住而不是写说明。
    """
    assert TEST_CA_SUBJECT != MC.DEFAULT_CA_SUBJECT, "测试 CA 不得复用生产根 DN（同主题会串味）"
    assert TEST_LEAF_SUBJECT != MC.DEFAULT_LEAF_SUBJECT, "测试叶不得复用生产叶 DN"
    assert "TEST" in TEST_CA_SUBJECT and "TEST" in TEST_LEAF_SUBJECT, \
        "测试素材的 DN 必须带 TEST 字样，免得事后无法区分测试签名件与正式签名件"


class TestRealSigning:
    def test_sign_real_pe_and_read_back_structure(self, real_materials):
        m = real_materials
        before = S.sha256_file(m["exe"])
        rc, data = _sign_real(m)
        assert rc == 0, data
        rec = data["files"][0]
        assert rec["ok"] is True
        assert S.sha256_file(m["exe"]) != before  # 签名真的写进了文件
        assert rec["sha256"] == S.sha256_file(m["exe"])  # 报告指纹与产物一致
        assert TEST_LEAF_CN in rec["signerSubject"]
        assert len(rec["signerThumbprint"]) == 40 and all(
            c in "0123456789ABCDEF" for c in rec["signerThumbprint"])
        # 未装根证书的机器上 /pa 必不过 ⇒ trustVerified=false（不是"通过"）
        assert data["trustVerified"] is False

    def test_tamper_after_signing_is_detected(self, real_materials):
        m = real_materials
        rc, data = _sign_real(m)
        assert rc == 0, data
        tampered = os.path.join(m["work"], "tampered.exe")
        shutil.copy2(m["exe"], tampered)
        with open(tampered, "r+b") as fh:
            fh.seek(0x200)
            old = fh.read(1)
            fh.seek(0x200)
            fh.write(bytes([old[0] ^ 0xFF]))
        ok, tail = S._verify_one(m["signtool"], tampered)
        assert ok is False, "签名后的文件被改动，验签必须失败；tail=%s" % tail

    def test_strict_verify_matches_real_trust_state(self, real_materials):
        """严格验签的 rc 必须与**真实信任状态**一致：没装根 ⇒ 必红；装了根 ⇒ 必绿。

        ⚠ 不能用 ``rc == 0 ⇒ 本机已装根证书`` 来判 skip —— 那会把
        「验签被改坏成恒过」误判成「本机受信」而静默跳过（变异实证 A 就踩到这条）。
        先用 ``_verify_one``（signtool 原话）取真实信任状态，再与 ``process`` 对拍。
        """
        m = real_materials
        rc0, data0 = _sign_real(m)
        assert rc0 == 0, data0
        trusted, tail = S._verify_one(m["signtool"], m["exe"])
        rc = S.process([m["exe"]], signtool=m["signtool"], cert=None, password=None,
                       timestamp_url=None, verify_only=True, expect_thumbprint="",
                       allow_untrusted=False, report_path=None)
        if trusted:
            assert rc == 0, "真实链受信，严格验签却判红 —— 判据过严/tail=%s" % tail
            pytest.skip("本机已部署内部 CA 根证书 ⇒「未受信必判红」的具体分支"
                        "由注入层覆盖；此处已断言受信 ⇔ rc0 的一致性")
        assert rc == 1, "真实链**未**受信（tail=%s），严格验签却给了绿灯 —— 假绿" % tail

    def test_real_wrong_expected_thumbprint_fails(self, real_materials, tmp_path):
        m = real_materials
        rc, data = _sign_real(m, expect_thumbprint="00" * 20,
                              report_path=str(tmp_path / "wrong.json"))
        assert rc == 1
        assert any("签名指纹不符" in (r.get("error") or "") for r in data["files"])

    def test_real_read_signature_matches_signer_and_trust_state(self, real_materials):
        """真实签名的**读回**必须与签名报告一致；判据必须跟随**真实信任状态**。

        这是更新侧要用的同一条链路（PowerShell 读回 → ``evaluate_signature``）：
          · 读回 None / Present=False / 指纹对不上 ⇒ 直接判红（链路断了）；
          · Status=Valid（本机装了根）⇒ 必须通过；否则 ⇒ 必须拒绝（fail-closed）。
        ⚠ 「未受信却给绿灯」= 谁都能换掉更新包 ⇒ 这里与 ``test_strict_verify_*``
          一样对拍真实状态，而不是只看固定返回。
        """
        m = real_materials
        rc, data = _sign_real(m)
        assert rc == 0, data
        rec = data["files"][0]

        info = A.read_signature(m["exe"])
        assert info is not None, "已签名的 PE 读不回签名信息 —— PowerShell 读回链路断了"
        assert info.get("Present") is True
        assert A.normalize_thumbprint(info.get("Thumbprint") or "") == rec["signerThumbprint"]
        assert TEST_LEAF_CN in (info.get("Subject") or "")

        # 指纹给错必须拒（本机未装根时先被「不受信任」拦下 —— 短路顺序不影响结论）。
        ok, why = A.evaluate_signature(info, "00" * 20)
        assert ok is False
        assert ("指纹不符" in why) or ("不受信任" in why), why

        ok, why = A.evaluate_signature(info, rec["signerThumbprint"])
        if info.get("Status") == "Valid":
            assert ok is True, why
        else:
            assert ok is False and "不受信任" in why, \
                "未受信签名被判通过 —— 假绿：%s" % why

    def test_real_unsigned_copy_is_rejected(self, real_materials):
        """未签名（或别人的签名）的文件必须被拒 —— 两条路径任一都必须判红。"""
        m = real_materials
        pe_src = os.path.join(_ROOT, "web", "backend", ".venv", "Scripts", "python.exe")
        target = os.path.join(m["work"], "not-ours.exe")
        shutil.copy2(pe_src, target)

        info = A.read_signature(target)
        assert info is not None, "连未签名文件都读不回 ⇒ 读回链路断了"
        ok, why = A.evaluate_signature(info, "AB" * 20)
        assert ok is False
        assert ("没有数字签名" in why) or ("指纹不符" in why) or ("不受信任" in why), why


# ---------------------------------------------------------------------------
# §179 A-8：凭据形态 —— 库里有证书时 argv **不得**出现口令（把旧的正向断言翻成负向守卫）
#
# 为什么必须翻：审查抓到 `sign_dist._sign_one` 把 PFX 口令拼进 signtool 的 argv，
# 而旧断言写的正是 `["sign","/f",...,"/p","pw"]` ⇒ **测试成了泄漏的担保人**，
# 谁改好实现谁就要先改测试，于是没人改。现在两个分支各有一条判据：
#   * 库里形态 ⇒ argv 只有 `/sha1`，既无 `/p` 也无口令明文
#     （变异：把 `_sign_one` 改回一律 `/f + /p` ⇒ 这条立刻判红）；
#   * 降级形态 ⇒ 允许旧形状，但 stdout 与报告里**必须**留下 `SIGN_CRED_FORM=ARGV`
#     （悄悄退回旧形态 = 和没有守卫同一件事；CI runner 以另一身份跑时走的就是这条）。
# ---------------------------------------------------------------------------
class TestCredentialForm:
    TP = "AB" * 20
    PW = "sup3rs3cr3t"

    def _run(self, wiring, monkeypatch, *, keystore, report_path=None):
        runner, infos, files = wiring
        _default_infos(infos, files)
        monkeypatch.setattr(S, "_cert_in_store", lambda tp: keystore)
        rc = S.process(files, signtool="signtool.exe", cert="C:/k/signing.pfx",
                       password=self.PW, timestamp_url=None, verify_only=False,
                       expect_thumbprint=self.TP, allow_untrusted=False,
                       report_path=report_path)
        assert rc == 0
        return runner, files

    def test_keystore_branch_keeps_password_out_of_argv(self, wiring, monkeypatch):
        """库里有这枚证书 ⇒ argv 只有 `/sha1`，**没有 `/p`、没有口令明文**。"""
        runner, _f = self._run(wiring, monkeypatch, keystore=True)
        argv = runner.calls[0]
        assert argv[:4] == ["sign", "/sha1", self.TP, "/fd"], argv
        assert "/p" not in argv, "库里形态不该再带 /p：%r" % (argv,)
        assert self.PW not in " ".join(argv), "口令出现在 argv 里 = 本机任意进程可读回来"

    def test_fallback_branch_still_works_but_is_loud(self, wiring, monkeypatch, capsys):
        """库里没有 ⇒ 可以退回旧形态，但**必须可见**（降级不是静默的备选）。"""
        runner, _f = self._run(wiring, monkeypatch, keystore=False)
        argv = runner.calls[0]
        assert argv[:5] == ["sign", "/f", "C:/k/signing.pfx", "/p", self.PW], argv
        assert "SIGN_CRED_FORM=ARGV" in capsys.readouterr().out, \
            "降级没留痕 ⇒ 下一次没人会记得这里还欠一笔（TODO A-8）"

    def test_auto_detection_uses_the_store(self, wiring, monkeypatch):
        """不显式传 keystore ⇒ 由 `_cert_in_store` 决定（生产路径就是这么走的）。"""
        runner, infos, files = wiring
        _default_infos(infos, files)
        seen: list[str] = []

        def probe(tp: str) -> bool:
            seen.append(tp)
            return True

        monkeypatch.setattr(S, "_cert_in_store", probe)
        assert S.process(files, signtool="signtool.exe", cert="C:/k/signing.pfx",
                         password=self.PW, timestamp_url=None, verify_only=False,
                         expect_thumbprint=self.TP.lower(), allow_untrusted=False,
                         report_path=None) == 0
        assert seen and "/sha1" in runner.calls[0] and "/p" not in runner.calls[0]

    def test_report_records_credential_form(self, wiring, monkeypatch, tmp_path):
        """报告里留 `credForm` ⇒ 事后审计能区分"这一版到底是怎么签的"。"""
        rep = tmp_path / "rep.json"
        self._run(wiring, monkeypatch, keystore=True, report_path=str(rep))
        assert json.loads(rep.read_text(encoding="utf-8"))["credForm"] == "KEYSTORE"

    def test_bad_thumbprint_never_reaches_the_shell(self, monkeypatch):
        """探针自身也得 fail-closed：非法指纹**直接 False**，不拼进 PowerShell 命令。

        ⚠ 两头都要有牙齿（§179 变异实证：只写"非法不打电话"这一半时，M3 那刀
        「把校验删掉」照样存活——因为 `_cert_in_store` 里那句 `except Exception`
        会把测试抛的 AssertionError 吞成 False）。所以：
        ① 抛的是 **BaseException 子类**（不会被 `except Exception` 吞）；
        ② 同时断言"合法指纹必须真的走到探针"⇒ 有人把探针整段短路时，这条也会红。
        """
        class Boom(BaseException):
            pass

        seen: list[list[str]] = []

        def fake_run(cmd, **kw):
            seen.append(cmd)
            raise Boom

        monkeypatch.setattr(S.subprocess, "run", fake_run)
        assert S._cert_in_store('nope"; Remove-Item \\') is False, "非法指纹必须直接判 False"
        assert not seen, "非法指纹不该拼出 PowerShell 命令（那等于把参数递给外部壳）"
        try:
            S._cert_in_store(self.TP)
        except Boom:
            pass
        else:
            raise AssertionError("合法指纹没走到探针 ⇒ 本判据是恒真的（什么都没验）")
        assert seen, "合法指纹应当走到一次只读探针，否则这条测试没有对象"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片（删掉 = 本套件在门禁里静默失效）
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# ---------------------------------------------------------------------------
# §192 · A-8 第三格：私钥已在库里时，入口不该再要求口令（实测缺口，非推测）
#
# 起因（本轮现量两次）：证书已导入 `CurrentUser\My`（脚本自己就写明"通常不需要管理员"），
#   带 `SIGN_CERT_PASSWORD` ⇒ `SIGN_CRED_FORM=KEYSTORE` + argv 只有 `/sha1` + 验签 PASS；
#   **不带**那个环境变量 ⇒ 同一份代码报「环境变量 SIGN_CERT_PASSWORD 为空」rc=1。
# ⇒ `/sha1` 形态压根不需要口令，却被"口令非空"这道无条件前置挡在门外 ⇒ 每次本地签名
#   都得先把口令读进进程环境（多一次暴露）。修法 = 前置**先问库**，库里没有才要求口令。
# 判别力（两头变异）：把 `and not keystore_preflight` 去掉 ⇒ 第一条判红（回到旧行为）；
#   把整条前置删掉 ⇒ 第二条判红（库里没有证书时空密码被放行 = 假绿）。
# ---------------------------------------------------------------------------
class TestKeystoreNeedsNoPassword:
    TP = "CD" * 20

    def _run_main(self, monkeypatch, tmp_path, *, keystore: bool, with_password: bool):
        seen: dict = {}

        def fake_process(files, **kw):
            seen["kw"] = kw
            seen["files"] = list(files)
            return 0

        exe = tmp_path / "probe.exe"
        exe.write_bytes(b"MZ")
        pfx = tmp_path / "signing.pfx"
        pfx.write_bytes(b"PK\x03\x04")   # 入口只查"文件在场"（真验在 process 层，本用例把它 stub 掉）
        monkeypatch.setattr(S, "process", fake_process)
        monkeypatch.setattr(S, "discover_signtool", lambda _p: "signtool.exe")
        monkeypatch.setattr(S, "_cert_in_store", lambda tp: keystore)
        monkeypatch.delenv("SIGN_CERT_PASSWORD", raising=False)
        if with_password:
            monkeypatch.setenv("SIGN_CERT_PASSWORD", "pw-from-env")
        rc = S.main(["--files", str(exe), "--cert", str(pfx),
                     "--expect-thumbprint", self.TP, "--report", ""])
        return rc, seen

    def test_store_form_is_reachable_without_the_password_env(self, monkeypatch, tmp_path):
        """库里有这枚证书 ⇒ 不设口令环境变量也必须走到签名（argv 里本来就没有口令）。"""
        rc, seen = self._run_main(monkeypatch, tmp_path, keystore=True, with_password=False)
        assert rc == 0, "私钥在库里却被口令前置挡住 ⇒ 每次本地签名都要先把口令读进环境"
        assert seen["kw"].get("keystore") is True, seen["kw"]
        assert seen["kw"].get("password") is None, "库里形态不该再拿口令去签名"

    def test_empty_password_is_still_fatal_when_cert_absent_from_store(self, monkeypatch, tmp_path,
                                                                      capsys):
        """反向对照：库里**没有**这枚证书 ⇒「拒用空密码签名」那格语义不许被顺手放宽。"""
        rc, seen = self._run_main(monkeypatch, tmp_path, keystore=False, with_password=False)
        assert rc == 1, "放宽了这道前置 = 放行空密码签名（假绿）"
        assert not seen, "库里没有证书又没有口令时，不该走到 process()"
        assert "拒绝用空密码签名" in capsys.readouterr().err

    def test_password_path_still_preferred_when_store_missing(self, monkeypatch, tmp_path):
        """旧形态（runner 以另一身份跑）照旧可用：口令在场 ⇒ keystore=False 传下去。"""
        rc, seen = self._run_main(monkeypatch, tmp_path, keystore=False, with_password=True)
        assert rc == 0
        assert seen["kw"].get("keystore") is False and seen["kw"].get("password") == "pw-from-env"


class TestAuthenticodeMessages:
    """签名判据的**文案**也是契约：缺字段时要说清"缺的是哪个"。

    ⚠ 两处 `X or "占位"` 写成 `and` ⇒ 占位不被用上，消息里出现
      `Status=`（空）或 `实际 （空）` 之外的空字符串 —— 现场拿到的是一句
      没有信息量的诊断，而这条消息正是"为什么不让装"的唯一解释。
    """

    def test_untrusted_message_names_unknown_status(self):
        ok, why = A.evaluate_signature(_sig(status=""), "AB" * 20)
        assert ok is False
        assert "未知" in why, "Status 缺失时必须写「未知」而不是留空：%r" % (why,)

    def test_thumbprint_mismatch_message_marks_empty_actual(self):
        ok, why = A.evaluate_signature(_sig(thumbprint=""), "AB" * 20)
        assert ok is False
        assert "（空）" in why, "实际指纹为空时必须写「（空）」：%r" % (why,)
