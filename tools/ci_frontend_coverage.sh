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
  echo "::error::runner 缺少 Node.js —— 前端覆盖率门禁未执行；这不是'跳过'而是门禁缺失"
  exit 1
fi
# npm ci 已在本 job 首个前端步骤执行；同 job 内 node_modules 复用，避免重复安装
# 【2026-10-19】失败即自动打印诊断（不阻断、不改判据，只为让下一次失败自带答案）。
# 缘起：本步在 CI 报 All files 0% / 20% / 20% / 0%，而本地用**同一条命令**
# 得 95.57/89.22/84.71/95.57 全过阈值；同一份代码、同一份 lock（已核对
# 7 个关键包版本零漂移）、无 sourcemap 告警。猜过 build 缓存、NODE_ENV、
# 行尾、node 小版本，均排除 —— 于是停止猜，改为让失败现场说话。
# 关键判据：pwd 与 pwd -P 若不同 ⇒ 工作区是别名/链接路径，v8 按 realpath
# 映射而 vite 按链接路径解析，映射必然全丢；以及 summary JSON 本身是不是 0
#（区分「采集没采到」与「汇报/映射错」）。
RC=0
# 【2026-12-29】同 ci_frontend_test.sh：限制 worker 并发，避免自托管 runner 上
# forks 启动超时（与覆盖率采集无关，只降低并发压力）。
node --max-old-space-size=4096 node_modules/vitest/vitest.mjs run --coverage --maxWorkers=4 || RC=$?

# 【2026-10-19】采集失效的**自愈重跑**。
# 现象：本目录下 502 用例全过，但 coverage-summary 里 total.statements.covered=0
#（分母 5081 与本地一致 ⇒ 文件集/instrument 正常，**执行计数全丢**）。
# 本地同 node 二进制 / 同 lock / 同命令 = 95.57%。已排除：依赖版本、node 版本、
# worker 池、路径别名、行尾、NODE_ENV、build 缓存、路径大小写、esbuild sourcemap。
# 剩余唯一结构性差异：工作区在 C:/WINDOWS/system32/config/systemprofile/.cache/act/...
#（SYSTEM 账户 + 深路径）。故：识别为「采集失效」后，搬到**短的非系统路径**重跑一次 ——
# 既是诊断（路径是否为因），也可能是可用的修法。
# 判据严格限定「失败 且 summary.covered==0」，不会把真实的覆盖率下降当成环境问题。
RELOCATED=""
if [ "$RC" -ne 0 ]; then
  ZERO=$(node -e "try{var j=require('./coverage/coverage-summary.json');console.log(j.total.statements.covered===0?1:0)}catch(e){console.log(0)}" 2>/dev/null || echo 0)
  if [ "$ZERO" = "1" ]; then
    echo "::warning::coverage collected ZERO hits in the act workspace -- retrying in a short non-system path"
    RELOCATED="yes"
    ALT="/c/ci-ws/fe-$$"
    rm -rf "$ALT"; mkdir -p "$ALT"
    tar --exclude=./node_modules --exclude=./coverage --exclude=./dist -cf - . | ( cd "$ALT" && tar -xf - )
    echo "relocated to $ALT"
    ( cd "$ALT" && npm ci --prefer-offline --no-audit ) || true
    RC=0
    ( cd "$ALT" && node --max-old-space-size=4096 node_modules/vitest/vitest.mjs run --coverage ) || RC=$?
    echo "relocated run rc=$RC"
    ( cd "$ALT" && node -e "try{var j=require('./coverage/coverage-summary.json');console.log('relocated summary total stmts='+JSON.stringify(j.total.statements))}catch(e){console.log('relocated: no summary '+e.message)}" ) || true
  fi
fi
if [ "$RC" -ne 0 ]; then
  echo "::group::覆盖率失败诊断（自动打印）"
  echo "relocated retry used = ${RELOCATED:-no}"
  echo "pwd           = $(pwd)"
  echo "pwd -P        = $(pwd -P)"
  echo "node          = $(node -v)"
  echo "vitest        = $(node -p "require('./node_modules/vitest/package.json').version" 2>/dev/null)"
  echo "coverage-v8   = $(node -p "require('./node_modules/@vitest/coverage-v8/package.json').version" 2>/dev/null)"
  echo "App.tsx       = $(ls -l src/App.tsx 2>/dev/null || echo MISSING)"
  echo "App.tsx head  = $(head -c 40 src/App.tsx 2>/dev/null | od -c | head -1)"
  echo "coverage dir  = $(ls -d coverage 2>/dev/null || echo NONE)"
  node -e "try{var j=require('./coverage/coverage-summary.json');var k=Object.keys(j).filter(function(x){return x!=='total'}).slice(0,3);k.forEach(function(f){console.log('  summary',f,'stmts='+JSON.stringify(j[f].statements),'lines='+JSON.stringify(j[f].lines))});console.log('  summary total stmts='+JSON.stringify(j.total.statements))}catch(e){console.log('  no coverage-summary.json:',e.message)}" || true
  echo "coverage/.tmp = $(ls coverage/.tmp 2>/dev/null | wc -l) file(s)"
  # 【2026-10-19 第 3 轮诊断】TEMP 可写性。
  # 假设：SYSTEM 的 %TEMP% 不可写 ⇒ esbuild/vite 转译期临时文件失败 ⇒
  # 产物无 sourcemap ⇒ v8 计数映射不回源文件 ⇒ statements/lines 全 0 而
  # branches 有值（正是 CI 观察到的形态）。
  echo "TEMP=[$TEMP] TMP=[$TMP]"
  node -p "'tmpdir=' + require('os').tmpdir()" || true
  node -e "const fs=require('fs'),os=require('os'),p=require('path');var d=p.join(os.tmpdir(),'covprobe-'+process.pid);try{fs.mkdirSync(d,{recursive:true});fs.writeFileSync(p.join(d,'x.json'),'{}');console.log('  tmp write: OK ('+d+')');fs.rmSync(d,{recursive:true,force:true})}catch(e){console.log('  tmp write: FAIL -> '+e.code+' '+e.message)}" || true
  # 同理探一下 workspace 内写盘（esbuild 有时在同级 .cache 落盘）
  node -e "const fs=require('fs');try{fs.writeFileSync('.probe_write.txt','x');fs.unlinkSync('.probe_write.txt');console.log('  cwd write: OK')}catch(e){console.log('  cwd write: FAIL -> '+e.code)}" || true
  # 【2026-10-19 第 2 轮诊断】最小 inspector 探针：**不依赖 vitest**，
  # 只问「本进程里 V8 的 precise coverage 到底能不能采到执行」。
  # 已排除的假设（均有实证）：依赖版本（7 包 lock 零漂移）、node 版本
  #（用 CI 同一份 22.20.0 二进制本地跑 = 95.57%）、worker 池（forks/threads 均 95.6%）、
  # 路径别名（pwd == pwd -P）、行尾、NODE_ENV、build 缓存。
  # 若本探针在此环境返回 FAIL / nodes=0 ⇒ 结论是「SYSTEM 会话下 inspector 不可用」，
  # 属**环境缺陷**，不该用下调阈值来掩盖；若探针正常 ⇒ 问题在 vitest 的采集/合并。
  node -e "try{var S=require('node:inspector').Session;var s=new S();s.connect();s.post('Profiler.enable',function(){s.post('Profiler.start',function(){var a=0;for(var i=0;i<1000;i++)a+=i;setTimeout(function(){s.post('Profiler.stop',function(e,r){console.log('  inspector probe: nodes='+(r&&r.profile?r.profile.nodes.length:'ERR')+' acc='+a)})},30)})})}catch(err){console.log('  inspector probe THREW:',err.message)}" || echo "  inspector probe FAILED (rc=$?)"
  echo "::endgroup::"
fi

exit "$RC"
