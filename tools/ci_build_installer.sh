#!/usr/bin/env bash
# A-37 · WP-08：自 ci.yml 内联步骤下沉（行为逐字等价；原步骤保留调用）。
set -eo pipefail
cd "$GITHUB_WORKSPACE/repo"
PYEXE="$GITHUB_WORKSPACE/repo/web/backend/.venv/Scripts/python.exe"
# 构建号**复用守卫的同一个读取函数**，避免正则两处漂移
# （注意：本行必须是单行 —— YAML 块标量内用 `\` 续行且下一行顶格会破坏缩进）
FULL=$("$PYEXE" -c "import sys; sys.path.insert(0, 'tools'); import _verify_dist_hygiene as h; print(h._read_build_info_full('.') or '')")
if [ -z "$FULL" ]; then
  echo "::error::读不到 build/version_info.txt 的构建号 —— exe 构建可能未完成"
  exit 1
fi
ISCC_BIN=""
# 优先用 workflow 级声明的那一条（机器特定路径单源；换机只改顶部一处）。
#   为什么不能只靠"自己找"：act_runner 以 **SYSTEM** 身份跑 ⇒ LOCALAPPDATA 指向
#   systemprofile，按用户装的 Inno Setup 就"装在机器上但 runner 看不见"（run 1743 实测）。
if [ -n "${ISCC_EXE:-}" ] && [ -x "$ISCC_EXE" ]; then
  ISCC_BIN="$ISCC_EXE"
  echo "ISCC 取自 workflow 级声明 ISCC_EXE"
elif command -v ISCC >/dev/null 2>&1; then
  ISCC_BIN="ISCC"
else
  for c in \
    "$(cygpath -u "${LOCALAPPDATA:-}" 2>/dev/null)/Programs/Inno Setup 6/ISCC.exe" \
    "/c/Program Files (x86)/Inno Setup 6/ISCC.exe" \
    "/c/Program Files/Inno Setup 6/ISCC.exe"; do
    if [ -x "$c" ]; then ISCC_BIN="$c"; break; fi
  done
fi
if [ -z "$ISCC_BIN" ]; then
  # 报错必须把"查过哪些"打出来（A18 形状：空串会让报错指向错误的根因）。
  #   ISCC_EXE 为空 ⇒ 一眼看出是**声明缺失**，不是"本机没装"。
  echo "::error::未找到 ISCC —— 发版门禁需要 Inno Setup 6（见 packaging/installer.iss 头注释）；"
  echo "::error::已查过：ISCC_EXE=[$ISCC_EXE]（空=workflow 级声明缺失/vars 未设，非未安装）" \
       "LOCALAPPDATA=[$LOCALAPPDATA]（SYSTEM 身份跑时指向 systemprofile）"
  echo "::error::修法：设 vars.GITEA_RUNNER_ISCC_EXE 指向 ISCC.exe，或把 Inno Setup 装到 Program Files；"
  echo "::error::或改用 release/README.md 的手工发版流程（本步骤**不得静默跳过**）"
  exit 1
fi
# 【run 1746 + run 1748 两次实测】把 ISCC 的输入/输出**搬出 workspace 那条
#   `C:\WINDOWS\system32\config\systemprofile\…` 路径**再编译。
#   两次都证明：ISCC 能被启动（打印了版权横幅），却在**任何编译动作之前**报
#   `系统找不到指定的路径。`（exit 2）—— run 1746 传相对脚本路径、run 1748 传
#   `cygpath -w` 的绝对脚本路径，**结果逐字相同** ⇒ 参数写法不是根因；
#   同一条命令在本机用户目录下（本地 `dev.py build` 一直这么跑）永远成功
#   ⇒ 剩下的唯一差别就是**工作树所在的那条路径本身**（ISCC.exe 实测是 **32 位**，
#   `machine=0x014C`；服务语境下 System32 路径受 WOW64 重定向 / ACL 影响，
#   非管理员探针分不清到底是哪一条 ⇒ 不赌根因）。
#   ⇒ 赌一个**可证的动作**：`packaging/` 与 `dist/` 成对复制到 SYSTEM 恒可写、
#     且不在 System32\config 下的短路径编译（保持 `..\dist` 的相对布局），
#     产物复制回 `dist/`；**搬运前后各算一次 exe 的 sha256** ⇒ 证明没改变交付字节。
# 【run 1765 实测】暂存目录**每次新建、由当前身份拥有**，不许用固定名再去 rm：
#   上一班 runner 以 SYSTEM 身份跑 ⇒ 那个固定目录归 SYSTEM；本轮换成交互式 ZCX 之后
#   `rm -rf` 同一路径直接 `Permission denied` ⇒ 同一条流水线**只因为换了身份**就红在建目录。
#   这是 A19 的第四张脸：「这台机上那条路径存在」本身就是**身份相关**的资源。
#   ⇒ 改 mktemp：唯一目录、谁建谁可删；起点就失败则响亮判红（不得静默换回固定名）。
#   根目录取当前身份的临时目录（`TMPDIR`/`TEMP` 经 cygpath 归一），都取不到才退 /tmp；
#   ⚠ 不能直接写死 /tmp —— Git Bash 的 /tmp 可能落在只读的安装目录里，那又是一张身份脸。
STAGE_ROOT="$(cygpath -u "${TMPDIR:-${TEMP:-/tmp}}" 2>/dev/null || echo /tmp)"
STAGE="$(mktemp -d "$STAGE_ROOT/monitor_iscc_stage_XXXXXX")" || {
  echo "::error::mktemp 建不了 ISCC 暂存目录（STAGE_ROOT=[$STAGE_ROOT] TMPDIR=[$TMPDIR] TEMP=[$TEMP]）"
  exit 1; }
cp -r packaging dist "$STAGE/" || {
  echo "::error::复制到暂存失败（packaging/ 或 dist/ 不在场）"; exit 1; }
EXE_SHA_BEFORE=$(sha256sum "dist/监测数据自动添加工具.exe" | cut -d" " -f1)
ISS_W="$(cygpath -w "$STAGE/packaging/installer.iss")"
[ -f "$STAGE/packaging/installer.iss" ] || {
  echo "::error::暂存里没有 installer.iss：$ISS_W"; exit 1; }
echo "ISCC_STAGE=$STAGE"
echo "ISCC_SCRIPT=$ISS_W"
# MSYS_NO_PATHCONV=1：Git Bash 会把 /DAppVersion=... 当路径转换（见 iss 头注释）
MSYS_NO_PATHCONV=1 "$ISCC_BIN" "/DAppVersion=$FULL" "$ISS_W"
cp -f "$STAGE"/dist/*_安装器_*.exe dist/ || {
  echo "::error::暂存里没有安装器产物 ⇒ ISCC 没按预期把包装进 ..\\dist"; exit 1; }
EXE_SHA_AFTER=$(sha256sum "dist/监测数据自动添加工具.exe" | cut -d" " -f1)
[ -n "$EXE_SHA_BEFORE" ] && [ "$EXE_SHA_BEFORE" = "$EXE_SHA_AFTER" ] || {
  echo "::error::搬运前后 exe 字节不一致 before=[$EXE_SHA_BEFORE] after=[$EXE_SHA_AFTER]"; exit 1; }
ls -1 dist/*_安装器_*.exe >/dev/null 2>&1 || {
  echo "::error::ISCC 返回成功但 dist 下没有安装器产物"; exit 1; }
echo "INSTALLER_BUILD=EXECUTED version=$FULL exe_sha256_unchanged=$EXE_SHA_BEFORE"
# 暂存只是中间物：产物已搬回 dist/ ⇒ 清理失败**留痕但不判红**（不为它把发版门禁变红，
# 也不留"下次换身份又被它挡一下"的雷 —— 名字带随机后缀，下一班不会复用）。
rm -rf "$STAGE" 2>/dev/null || echo "ISCC_STAGE_LEFT=$STAGE"
