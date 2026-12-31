#!/usr/bin/env bash
# A-37 · WP-08：自 ci.yml 内联步骤下沉（行为逐字等价；原步骤保留调用）。
# 调用方传：$1=事件名(github.event_name)  $2=探针脚本路径（默认 tools/_verify_wps_idle.py）
EVENT="${1:-}"
PROBE_SCRIPT="${2:-tools/_verify_wps_idle.py}"
set -eo pipefail
cd "$GITHUB_WORKSPACE/repo"
PYEXE="$GITHUB_WORKSPACE/repo/web/backend/.venv/Scripts/python.exe"
set +e
# 【D 项】把探针的**输出**也接住：它现在回答两问（占用 / 可驱动性），
#   两种红的修法完全不同 ⇒ 不能都糊成「探针自身失败」。
PROBE_OUT="$("$PYEXE" "$PROBE_SCRIPT" 2>&1)"
RC=$?
set -e
echo "$PROBE_OUT"
if [ "$RC" -eq 1 ] && printf "%s" "$PROBE_OUT" | grep -q "WPS_IDLE=NOT_DRIVEABLE"; then
  # 结构性跑不了：不是探针坏了，也不是有人占着 —— 是这个身份看不见 WPS 的 ProgID。
  echo "::error::当前 runner 身份解析不到 WPS 表格 ProgID ⇒ 真机 E2E 在这个会话里结构性跑不了。"
  echo "::error::修法不在代码里：让 runner 以能看见这些注册的身份跑（交互式用户会话），"
  echo "::error::或按 W2-7 换一台装了 WPS 且以交互身份跑的 runner。见 records/archive-2026-12-03-doc-restructure/签名与根证书部署.md §3.3b。"
  echo "WPS_PROBE=NOT_DRIVEABLE"
  exit 1
fi
if [ "$RC" -eq 0 ]; then
  echo "WPS_PROBE=EXECUTED (idle)"
  echo "skip=false" >> "$GITHUB_OUTPUT"
  echo "args=--with-e2e --with-pack" >> "$GITHUB_OUTPUT"
elif [ "$RC" -eq 2 ]; then
  if [ "$EVENT" = "workflow_dispatch" ]; then
    echo "::error::真机 E2E 需要独占 WPS，但检测到 WPS 正在运行（人工占用）——"
    echo "::error::请关闭 WPS（含其残留进程）后重新手动触发本工作流"
    exit 1
  fi
  echo "::warning::检测到 WPS 正在运行（人工占用）—— 本轮真机 E2E **显式 SKIP**。"
  echo "::warning::本次 run **没有**产出真机 E2E 证据；绝不可把这次 SKIP 读成「E2E 通过」。"
  echo "E2E_GATE=SKIPPED (WPS in use)"
  echo "skip=true" >> "$GITHUB_OUTPUT"
  # 【R1-3 补齐 2026-10-19】WPS 被占用时**只跳 E2E，不跳 PACK** ——
  # PACK 校验的是**本 job 刚构建出来的 exe**，它与 WPS 无关；若一并跳过，
  # 就等于"构建了却没验"，等于把一个发版级产物的校验押在"下次有人手跑"上。
  # 故此处仍跑 PACK（--with-pack），只把 --with-e2e 摘掉。
  echo "args=--with-pack" >> "$GITHUB_OUTPUT"
else
  echo "::error::WPS 探针自身失败（退出码 $RC）—— 探针失效不得静默放行"
  echo "::error::注意区分：「解析不到 ProgID」已在上面单独判红并点名修法；这里是探针运行不了。"
  exit 1
fi
