#!/usr/bin/env bash
# A-37 · WP-08：自 ci.yml 内联步骤下沉（行为逐字等价；原步骤保留调用）。
set -eo pipefail
cd "$GITHUB_WORKSPACE/repo"
# 【P1-8 修复】Node 来源改为「runner PATH 优先，其次可移植目录」。
# 原先是唯一写死 `NODE_DIR: /c/Users/ZCX/AppData/Local/node-portable/...`
# —— 只有维护者本机有该目录，换任何 runner 前端三项门禁全部静默 SKIP。
# 【R1-4 修复 2026-10-19】**runner 自带的 node 优先**；只有 PATH 上没有 node 时
# 才回落到便携目录。原写法把硬编码路径放在**前面** ⇒ runner 上装了别的
# node 版本也用不上（便携目录反而优先）⇒ 换机/换版本即行为漂移。
if ! command -v node >/dev/null 2>&1; then
  if [ -d "${NODE_DIR:-}" ] && [ -x "${NODE_DIR}/node.exe" ]; then
    export PATH="$NODE_DIR:$PATH"
  fi
fi
if ! command -v node >/dev/null 2>&1; then
  echo "::error::runner 缺少 Node.js —— WebView 壳的前端产物无法构建，exe 必然构建失败"
  exit 1
fi
cd web/frontend
npm ci --prefer-offline --no-audit
npm run lint
npm test
npm run build
cd "$GITHUB_WORKSPACE/repo"
test -s web/backend/app/static/index.html \
  || { echo "::error::前端产物 static/index.html 缺失或为空"; exit 1; }
echo "FRONTEND_BUILD=EXECUTED node=$(node -v)"
