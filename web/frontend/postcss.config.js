export default {
  plugins: {
    // 【2026-11-19 · Tailwind 4 升级】v4 把 postcss 插件独立成包
    // `@tailwindcss/postcss`（原 `tailwindcss` 不再兼作 postcss 插件）。
    '@tailwindcss/postcss': {},
    autoprefixer: {},
  },
}
