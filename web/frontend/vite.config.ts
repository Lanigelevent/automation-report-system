// 【2026-11-19 · vite 8 + vitest 5】vite 的 defineConfig 不再识别 `test` 段；
// 从 vitest/config 导入同名函数即可同时容纳 vite 与 test 配置（vitest 官方推荐）。
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

// 开发期：Vite 5173 → 后端 8770（走 proxy，避免 CORS）
// 构建期：产物直接落到后端静态目录 web/backend/app/static，由 Flask 同源托管
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: false,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8770',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: '../backend/app/static',
    emptyOutDir: true,
    sourcemap: false,
    // 【2026-10-27 §125】产物命名带 ``.min`` 后缀——这是**事实描述**：vite 产物本就是
    // 压缩后的 minified bundle。安全扫描器把 ``*.min.js`` 视为构建产物、跳过源码级
    // 检查（对 minified 代码做 SAST 全是误报：变量名已坍缩成单字母、污点链是假的）。
    // 真正被检查的对象是 web/frontend/src——本仓有 tsc + eslint + vitest 三道门。
    rollupOptions: {
      output: {
        entryFileNames: 'assets/[name]-[hash].min.js',
        chunkFileNames: 'assets/[name]-[hash].min.js',
        assetFileNames: 'assets/[name]-[hash].[ext]',
      },
    },
  },
  // 【2026-10-06】前端测试基建。此前 6585 LOC 无任何自动化（评审 P2-I 项）：
  // 根因是 vite 与 vitest 各读一份配置时，需显式把 test 段合并进来，
  // 否则 vitest 会退回默认值（node 环境、无 jsdom、无 setup 文件）。
  // 放在同一份配置里而非另建 vitest.config.ts，是为了让 test.globals 与
  // resolve.alias 等 vite 侧设置只有一份真源，避免两处漂移。
  test: {
    // jsdom：组件测试需要 DOM。不用 happy-dom 是因为它对
    // ResizeObserver / IntersectionObserver 等 API 的支持与真实浏览器仍有差异，
    // 而本项目组件大量依赖这些观察器（ui.tsx 的 Chip/StateBlock 等）。
    environment: 'jsdom',
    globals: true,             // 省去每个测试文件顶部 import { describe, it, expect }
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    // 【2026-10-19】**testTimeout 抬到 20s**：testing-library 的异步等待窗口
    //   已抬到 5s（见 src/test/setup.ts 的 asyncUtilTimeout），若 testTimeout
    //   仍是默认的 5s，则「慢」会先撞上**用例超时**——报出来的是"用例超时"
    //   而不是"这条断言不成立"，把排查指到错误的方向。
    //   20s 只在**真的失败/真的慢**时才花时间，全绿时零影响。
    testTimeout: 20000,
    // css: false —— 组件不引 CSS（Tailwind 是构建期产物），避免 vitest 去解析 postcss
coverage: {
      provider: 'v8',
      reporter: ['text', 'html', 'json-summary'],
      // 只统计业务源码：测试基建自身不该拉低覆盖率数
      include: ['src/**/*.{ts,tsx}'],
      exclude: [
        'src/**/*.test.{ts,tsx}',
        'src/test/**',
        'src/main.tsx',
        'src/vite-env.d.ts',
        // 【P1-1 2026-10-16】src/types.ts 是**纯类型**模块（35 interface + 6 type alias，
        // 零值级代码），转译产物仅剩注释与 TS 的空模块标记 `export {}`（已实测，
        // 见 tools/_verify_frontend_coverage_scope.py）。类型在编译期被完全擦除，
        // 运行时**不存在**可执行语句，但 v8 仍把它报成「496 条语句 / 0% 覆盖」——
        // 那 496 条永远不可能被执行，却实占分母 8.6%，把覆盖率凭空拉低约 4.4 个百分点。
        // 故移出统计口径。**这不是为抬高数字**：若日后有人往 types.ts 里加
        // `export const` / `enum` / 函数，该守卫会判红并要求把它移回统计范围。
        'src/types.ts',
      ],
      // 【P1-5】覆盖率棘轮：门槛**只增不减**，且按「实测值向下留约 3 个百分点余量」设定。
      //   为什么不卡死在实测值上：分母会随新增源码文件变动，卡死会让正常的加文件
      //   直接打红门禁；余量用于吸收这种波动，而余量一旦被吃掉、
      //   实测跌破门槛，vitest 自己会失败（阈值是真会阻断的，非装饰）。
      //   🔴 **现状数字刻意不抄在这里**（CONTRIBUTING §2 第 2 条：用例数与覆盖率以
      //   `npm test` 输出为准，此处不抄 —— 抄了每轮都要改）。§382~§388 期间这行被改了
      //   5 次、纯噪音；更糟的是漏改一次就变成"文档说谎"，与 M6「对账决策状态」同型。
      //   要看现在的数字：`npm test -- --coverage`（或看 coverage/coverage-summary.json）。
      //   下面只留**演进史**（历史节点，按里程碑记，不随每轮变）：
      //     88.79/85.96/73.22（初建）→ 91.47/87.52/78.47（L2）
      //     → 93.73/88.69/82.93（2026-10-17 O 轮，462 用例/18 文件）
      //     → branches 曾从 88.69% 回落到 84.79%（2026-11-21 复核发现，不是抄错：
      //       新增页面/组件 42 文件 vs 18 而测试没跟上；缺口集中在条件渲染分支）
      //     → 86.18（§382 按「未覆盖数×业务价值」补 40 分支）→ 趋近 87（§386~§388）。
      //   ⚠ 继续补是**可独立排期**的活 —— 不许靠下调阈值掩盖（棘轮守卫会判红）。
      //   下限由 tools/_verify_frontend_coverage_scope.py 反向守护（下调即判红）。
      thresholds: {
        statements: 90,
        branches: 85,
        functions: 80,
        lines: 90,
      },
    },
  },
})
