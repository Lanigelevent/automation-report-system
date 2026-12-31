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
  echo "::error::runner 缺少 Node.js —— 前端组件测试未执行；这不是'跳过'而是门禁缺失"
  exit 1
fi
echo "FRONTEND_VITEST=EXECUTED node=$(node -v)"
# npm ci 已在本 job 首个前端步骤执行；同 job 内 node_modules 复用，避免重复安装
# 【2026-12-29】限制并发 worker：默认 forks 按 CPU 数启动，在自托管 runner 上
# 曾出现 20 个 worker 启动超时（「Timeout waiting for worker to respond」）⇒
# 23/43 文件跑过即报错。4 个并发对 944 例耗时影响可接受，且显著降低启动压力。
npm test -- --maxWorkers=4
