#!/usr/bin/env bash
# A-37 · WP-08：自 ci.yml 内联步骤下沉（行为逐字等价；原步骤保留调用）。
set -eo pipefail
cd "$GITHUB_WORKSPACE/repo/web/frontend"
# 【R1-4 修复 2026-10-19】**runner 自带的 node 优先**；只有 PATH 上没有 node 时
# 才回落到便携目录。原写法把硬编码路径放在**前面** ⇒ runner 上装了别的
# node 版本也用不上（便携目录反而优先）⇒ 换机/换版本即行为漂移。
if ! command -v node >/dev/null 2>&1; then
  if [ -d "${NODE_DIR:-}" ] && [ -x "${NODE_DIR}/node.exe" ]; then
    export PATH="$NODE_DIR:$PATH"
  fi
fi
if ! command -v node >/dev/null 2>&1; then
  echo "::error::runner 缺少 Node.js —— 前端（20+ 文件）从未被类型检查/构建，"
  echo "  这不是'跳过'而是'门禁缺失'。请给 runner 装 Node ^20.19.0 或 >=22.12.0，或设 vars.GITEA_RUNNER_NODE_DIR"
  exit 1
fi
echo "FRONTEND_TSC_BUILD=EXECUTED node=$(node -v)"
npm ci --prefer-offline --no-audit
npx tsc --noEmit
# 【2026-10-11 E7】ESLint 纳入前端门禁：此前 tsc/build/vitest
# 均已入 CI，唯独 lint（eslint src）只在本地跑——hooks/exhaustive-deps 这类
# 逻辑性回归静态类型抓不到。与 tsc 同属静态检查，共用这一次 npm ci。
npm run lint
npm run build
