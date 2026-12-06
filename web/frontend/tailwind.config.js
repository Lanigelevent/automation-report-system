/** @type {import('tailwindcss').Config} */
// 颜色/阴影全部走 CSS 变量（见 src/index.css 的 :root 与 .dark），
// 因此同一套工具类在亮色与暗色下都成立，不会出现「两套类名各写一遍」的漂移。
export default {
  darkMode: 'class',
  // 【2026-10-06 前端测试基建】排除测试文件。
  // 为什么必须排除：Tailwind 按 content 扫描源文件里出现过的类名并生成 CSS。
  // 测试文件里为了定位元素会写 `getByRole('button', { name: /…/ })`、也会出现
  // 各种 className 片段；一旦被扫进去，**测试专用的类名会进到随 exe 发布的
  // app/static 里**。实测后果：产物 CSS 从 51900 涨到 52198 字节（+298B），
  // 且**每次新增测试都会再改一次产物** —— 那意味着"只加测试"也会让发版产物
  // 漂移，破坏 exe 的可复现构建（requirements 明确钉版就是为了这个）。
  // 故 content 显式排除 *.test.tsx 与 src/test/。
  content: [
    './index.html',
    './src/**/*.{ts,tsx}',
    '!./src/**/*.test.{ts,tsx}',
    '!./src/test/**',
  ],
  // 断点与设计稿对齐：520 小屏手机 / 834 手机↔桌面分界 / 1068 小桌面 / 1440 内容锁宽
  screens: { sm: '520px', md: '834px', lg: '1068px', xl: '1440px', '2xl': '1600px' },
  theme: {
    extend: {
      colors: {
        canvas: 'rgb(var(--c-canvas) / <alpha-value>)',
        surface: 'rgb(var(--c-surface) / <alpha-value>)',
        surface2: 'rgb(var(--c-surface-2) / <alpha-value>)',
        surface3: 'rgb(var(--c-surface-3) / <alpha-value>)',
        line: 'rgb(var(--c-line) / <alpha-value>)',
        linesoft: 'rgb(var(--c-line-soft) / <alpha-value>)',
        ink: 'rgb(var(--c-ink) / <alpha-value>)',
        ink2: 'rgb(var(--c-ink-2) / <alpha-value>)',
        muted: 'rgb(var(--c-muted) / <alpha-value>)',
        muted2: 'rgb(var(--c-muted-2) / <alpha-value>)',
        tile: 'rgb(var(--c-tile) / <alpha-value>)',
        tileline: 'rgb(var(--c-tile-line) / <alpha-value>)',
        ondark: 'rgb(var(--c-on-dark) / <alpha-value>)',
        ondarkmuted: 'rgb(var(--c-on-dark-muted) / <alpha-value>)',
        blue: {
          DEFAULT: 'rgb(var(--c-blue) / <alpha-value>)',
          // 按角色拆出来的三项（2026-09-17 审计整改，详见 index.css 的注释）：
          //   accent = 深色底上的强调蓝（两主题同值）；solid* = 实心按钮底，够深才压得住白字
          accent: 'rgb(var(--c-blue-accent) / <alpha-value>)',
          accenthover: 'rgb(var(--c-blue-accent-hover) / <alpha-value>)',
          solid: 'rgb(var(--c-blue-solid) / <alpha-value>)',
          solidhover: 'rgb(var(--c-blue-solid-hover) / <alpha-value>)',
          solidpress: 'rgb(var(--c-blue-solid-press) / <alpha-value>)',
          hover: 'rgb(var(--c-blue-hover) / <alpha-value>)',
          press: 'rgb(var(--c-blue-press) / <alpha-value>)',
          soft: 'rgb(var(--c-blue-soft) / <alpha-value>)',
        },
        ok: { DEFAULT: 'rgb(var(--c-ok) / <alpha-value>)', soft: 'rgb(var(--c-ok-soft) / <alpha-value>)' },
        warn: { DEFAULT: 'rgb(var(--c-warn) / <alpha-value>)', soft: 'rgb(var(--c-warn-soft) / <alpha-value>)' },
        danger: { DEFAULT: 'rgb(var(--c-danger) / <alpha-value>)', soft: 'rgb(var(--c-danger-soft) / <alpha-value>)' },
      },
      borderRadius: { 1: '12px', 2: '18px', 3: '22px', 4: '26px' },
      boxShadow: {
        0: 'var(--sh-0)',
        1: 'var(--sh-1)',
        2: 'var(--sh-2)',
        blue: 'var(--sh-blue)',
        dark: 'var(--sh-dark)',
      },
      transitionTimingFunction: {
        rise: 'cubic-bezier(.22,1,.36,1)',
        std: 'cubic-bezier(.4,0,.2,1)',
        spring: 'cubic-bezier(.34,1.4,.64,1)',
      },
      transitionDuration: {
        fast: '140ms',
        base: '220ms',
        slow: '320ms',
        enter: '420ms',
        progress: '900ms',
      },
      fontFamily: {
        cjk: ['-apple-system', 'BlinkMacSystemFont', 'SF Pro Text', 'PingFang SC', 'Microsoft YaHei UI', 'Microsoft YaHei', 'Noto Sans SC', 'system-ui', 'sans-serif'],
        latin: ['-apple-system', 'BlinkMacSystemFont', 'SF Pro Text', 'Inter', 'Segoe UI', 'system-ui', 'sans-serif'],
      },
      keyframes: {
        itemIn: { from: { opacity: '0', transform: 'translateY(10px)' }, to: { opacity: '1', transform: 'none' } },
        itemInX: { from: { opacity: '0', transform: 'translateX(-10px)' }, to: { opacity: '1', transform: 'none' } },
        pageIn: { from: { opacity: '0', transform: 'translateY(8px)' }, to: { opacity: '1', transform: 'none' } },
        pulseRing: {
          '0%': { transform: 'scale(.6)', opacity: '.7' },
          '70%': { transform: 'scale(1.5)', opacity: '0' },
          '100%': { opacity: '0' },
        },
        shimmer: {
          '0%': { backgroundPosition: '100% 0' },
          '100%': { backgroundPosition: '0 0' },
        },
        toastIn: { from: { opacity: '0', transform: 'translate(-50%,20px)' }, to: { opacity: '1', transform: 'translate(-50%,0)' } },
      },
      animation: {
        itemIn: 'itemIn 420ms cubic-bezier(.22,1,.36,1) both',
        itemInX: 'itemInX 420ms cubic-bezier(.22,1,.36,1) both',
        pageIn: 'pageIn 420ms cubic-bezier(.22,1,.36,1) both',
        pulseRing: 'pulseRing 1.8s cubic-bezier(.22,1,.36,1) infinite',
        shimmer: 'shimmer 1.4s ease-in-out infinite',
        toastIn: 'toastIn 320ms cubic-bezier(.34,1.4,.64,1) both',
      },
    },
  },
  plugins: [],
}
