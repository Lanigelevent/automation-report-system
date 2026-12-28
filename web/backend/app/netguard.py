# -*- coding: utf-8 -*-
"""本仓 HTTP 出口的统一收口（SSRF guard · 2026-10-27 §125 轮新增）。

为什么需要
----------
本产品是**本地单用户桌面应用**（PyInstaller + WebView2 外壳 + 本机 Flask 后端），
全部 HTTP 请求只有两类合法目的地：

  ① 本工具自己拉起的后端（``127.0.0.1`` 随机端口，桌面外壳健康探针 / 验收脚本）；
  ② 维护者本机的 Gitea（LAN 地址，``tools/_gitea_ci_status.py`` 只读 commit status）。

不存在「用户可控 URL 打向任意主机」的合法场景 ⇒ 在**出口处**统一校验
scheme + host 白名单，把「动态 URL 直接进 ``urlopen``」这一形状从源头堵死
（Mimosa ssrf 规则的正式处置；威胁模型见 ``.mimosa/security-policy.json``
与 ``docs/开发日志.md`` §125）。

已知边界（如实登记，不是"全覆盖"）
----------------------------------
* 首跳与每一个重定向目标都校验 scheme/host；白名单主机即使返回 302 也不能
  把请求带到名单外（逐跳校验由 ``_GuardedRedirect`` 统一执行）。
* 不做 DNS rebinding 防护：目的地是字面 IP / ``localhost`` / 维护者自己的 LAN
  主机，不存在"攻击者控制的域名"。
* 白名单按调用方传入（``allow_hosts``）：默认只放本机回环；Gitea 工具显式
  传入自己的主机。默认**拒绝私网段**语义由白名单本身承载（不在名单 = 拒绝）。
* 出口前做 **IRI → URI 转义**（``encode_iri``，§175）：中文目录/中文安装包名的地址
  不转义就发不出去（``http.client`` 用 ascii 编请求行 ⇒ ``UnicodeEncodeError``），
  转义放在这里而不是各调用点，是为了让"守卫校验的那串"和"真正发出去的那串"
  是**同一串字节**。
"""
from __future__ import annotations

import urllib.request
from urllib.parse import quote, urlsplit

#: 允许的 scheme（本机后端是 http；Gitea 走 http/https）。
_ALLOWED_SCHEMES = ("http", "https")

#: 默认放行的主机：本机回环（桌面外壳 ⇄ 自起后端 / 各验收探针）。
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")

#: IRI → URI 转义时**保持原样**的字符：RFC 3986 的保留字 + 已转义用的 ``%``。
#: ``%`` 必须在安全集里 —— 清单里可能给出**已经转义好**的地址，再转一次就变成
#: ``%25E7`` ⇒ 404。钉住它的是 ``test_netguard.py::test_half_escaped_url_keeps_its_existing_escapes``：
#: §175 变异实证（M2）先发现「全已编码」那种地址本身是纯 ASCII、在 ``encode_iri`` 入口就短路
#: 返回 ⇒ 那条用例**证不到这里**（删掉 ``%`` 照样绿）。只有「半转义 + 中文混排」才会真的
#: 走到 ``quote``，才把「不二次编码」变成有判别力的判据。
_IRI_SAFE = "!#$%&'()*+,/:;=?@[]~"


def encode_iri(url: str) -> str:
    """把含非 ASCII 的地址（中文目录、中文安装包文件名）转成真正能上线的 URI。

    为什么必须有这一条（2026-11-02 §175 实测）：交付的安装包**文件名本身是中文**
    （``监测数据自动添加工具_安装器_<版本>.exe``），清单里照抄进 ``installer.url`` ⇒
    ``http.client`` 在写请求行时用 **ascii** 编码 ⇒ ``UnicodeEncodeError`` ⇒
    「退出时安装」验收的第一步（下载）502，而本地契约测试把 ``open_guarded``
    整个换成替身 ⇒ 这条路在测试里**永远不会红**。

    口径：
    * **纯 ASCII 地址原样返回** ⇒ 现有调用点（本机健康探针 / 维护者 Gitea）
      发出去的字节零变化，本修复不可能把已经在跑的路径带偏；
    * 非 ASCII 字符按 UTF-8 百分号编码，RFC 3986 里非法的字面字符（空格、
      ``"`` ``<`` ``>`` ``\\`` ``{`` ``|`` ``}``）一并转掉；
    * 已有的 ``%XX`` 不动（幂等，见上面 ``_IRI_SAFE``）；
    * **主机名不在范围**：中文域名要走 IDNA/punycode，而本产品目的地只有字面 IP 与
      LAN 主机名 ⇒ 真遇到会落到白名单那步**显式拒绝**（fail-closed），不静默改写。
    """
    if not url or not isinstance(url, str) or url.isascii():
        return url
    return quote(url, encoding="utf-8", safe=_IRI_SAFE)


def _validate(url: str, allow_hosts) -> None:
    """scheme + host 白名单校验（**唯一一处定义**：首跳与每一跳重定向都用它）。

    :raises ValueError: scheme 不在 ``_ALLOWED_SCHEMES`` 或 host 不在白名单。
    """
    parts = urlsplit(url)
    if parts.scheme not in _ALLOWED_SCHEMES:
        raise ValueError("netguard: 不允许的 scheme %r（url=%r）" % (parts.scheme, url))
    host = (parts.hostname or "").lower()
    if host not in {h.lower() for h in allow_hosts}:
        raise ValueError("netguard: 目标主机 %r 不在白名单 %s（url=%r）"
                         % (host, allow_hosts, url))


class _GuardedRedirect(urllib.request.HTTPRedirectHandler):
    """跟随重定向前先过白名单；任一跳越界 ⇒ ``ValueError``（与首跳同一异常语义）。

    为什么不用 ``allow_redirects=False``：urllib 没有这个参数，且"干脆不跟随"会改变
    既有调用方的行为（Gitea 的 301 尾斜杠是常见形态）。逐跳校验既不改语义，又堵住缝。
    """

    def __init__(self, allow_hosts: tuple[str, ...]) -> None:
        super().__init__()
        self._allow_hosts = allow_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802 - 覆写 urllib 接口
        _validate(newurl, self._allow_hosts)
        # 不跟随 https → http 降级：初始地址已是 HTTPS 的调用方（如自动更新清单）被 302
        # 引到同主机的明文地址 ⇒ 中间人可改写清单内容（签名指纹只护安装包本体）。
        if urlsplit(req.full_url).scheme == "https" and urlsplit(newurl).scheme == "http":
            raise ValueError("netguard: 拒绝 https → http 降级重定向（url=%r）" % (newurl,))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_guarded(req, *, timeout: float, allow_hosts=tuple(LOCAL_HOSTS)):
    """校验目标 scheme/host 后放行 ``urlopen``（本仓一切 HTTP 出口的唯一入口）。

    ``req`` 可以是 :class:`urllib.request.Request`，也可以直接给 URL 字符串。
    校验失败 ⇒ ``ValueError`` —— 调用方本就把 ``urlopen`` 包在 ``try/except``
    里（探针语义：连不上就重试/报失败），故异常语义不变、无需调用方改错误处理。

    入口先做 :func:`encode_iri`，并把转义结果**回写**（``Request`` 形态回写进对象本身）：
    先转义再校验 ⇒ 白名单看到的与线上发的是同一串字节（校验用的地址和真正请求的地址
    分两套，本身就是一类判据裂缝）。回写只可能发生在"原本含非 ASCII"的地址上，而那种
    地址在本次修复前**必然抛**，所以对既有路径是纯增益。

    ⚠ ``req`` 有两种形态（:class:`urllib.request.Request` 或裸字符串），**两种都要转**：
    只对 Request 回写会让字符串形态绕过修复（§175 写这层时先漏在这一处，是"真起一台
    回环服务器"的那条用例把它抓出来的 —— 替身网络层永远抓不到）。
    """
    url = req.full_url if isinstance(req, urllib.request.Request) else req
    encoded = encode_iri(url)
    if encoded != url:
        # Request.full_url 的 setter 会保留 headers / unredirected headers /
        # method（实测见 §175）⇒ 回写不会把调用方加的请求头弄丢。
        if isinstance(req, urllib.request.Request):
            req.full_url = encoded
        else:
            req = encoded
        url = encoded
    _validate(url, allow_hosts)
    # B310（bandit：`urlopen` 可打开任意 scheme）在这一行是**已被本函数收口**的那个形状：
    # 上面两道检查已经把 scheme 限进 `_ALLOWED_SCHEMES`、host 限进调用方传入的白名单，
    # 而 netguard **就是**全仓 HTTP 出口的单源守门（AGENTS「安全」段）。
    # ⇒ 用**行级** `# nosec B310` 精确豁免这一行，而不是全局 `--skip B310`
    #   （那会把"新起的裸 urlopen"一起放掉），也不是把出口换成 requests（另起一套判据）。
    #   背景：CI run 1716 的 bandit 步就是在这里判红（§125 的代码从没在 CI 上跑过 ⇒ 积压到今天）。
    # 【§514】换 urllib.request.urlopen（等价于 build_opener().open）为**带逐跳校验**的
    # opener：默认实现会无条件跟随 301/302，白名单只保护了**第一跳** ⇒ 白名单主机
    # 302 到任意外部地址就是一条现成的 SSRF 缝（§513 审查 P2-2）。这里每一跳都重跑
    # `_validate`，与非重定向路径同一把尺子（不是另写一套判据）。
    opener = urllib.request.build_opener(_GuardedRedirect(tuple(allow_hosts)))
    return opener.open(req, timeout=timeout)  # nosec B310 - scheme/host 双白名单（含每跳重校验）
