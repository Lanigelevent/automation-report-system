import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import tseslint from 'typescript-eslint'

/**
 * ESLint 9+ flat config（2026-10-03 工程化轮引入）。
 *
 * 规则集选择（多角度论证见提交记录）：
 *  - `js.configs.recommended` + `tseslint.configs.recommended`：社区事实标准基线，
 *    不开 type-checked（需 project service，全量扫描慢一个量级；tsc strict 已在
 *    `npm run build` 里兜住类型层，lint 专注类型之外的 correctness）。
 *  - `react-hooks` 两条规则是本配置的存在理由：`rules-of-hooks`（本项目实测踩过
 *    Hook 放在提前 return 之后 → 详情页整页白屏）与 `exhaustive-deps`（闭包陈旧
 *    值类 bug）；tsc 抓不到这两类。
 *  - 刻意不加 stylistic/格式类规则与 Prettier：全量重排产生千行级无关 diff，
 *    纯观感收益不抵 churn（跨行一致性已由 .editorconfig + 团队约定覆盖）。
 */
export default tseslint.config(
  {
    ignores: [
      'dist/**',
      'node_modules/**',
      // vite 产物目录（构建落 ../backend/app/static），不参加 lint
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: { 'react-hooks': reactHooks },
    rules: {
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'warn',
    },
  },
)
