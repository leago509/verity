/** Colours are CSS variables defined in src/index.css, so light and dark mode share one set of class names. */
const token = (name) => `rgb(var(--${name}) / <alpha-value>)`;

/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: token('canvas'),
        surface: token('surface'),
        sunken: token('sunken'),
        line: token('line'),
        'line-strong': token('line-strong'),
        ink: token('ink'),
        muted: token('muted'),
        primary: { DEFAULT: token('primary'), hover: token('primary-hover'), on: token('on-primary') },
        mint: token('mint'),
        ok: { DEFAULT: token('ok'), soft: token('ok-soft') },
        warn: { DEFAULT: token('warn'), soft: token('warn-soft'), bar: token('warn-bar') },
        bad: { DEFAULT: token('bad'), soft: token('bad-soft') },
      },
      fontFamily: {
        sans: ['"Source Sans 3 Variable"', 'system-ui', 'sans-serif'],
        display: ['"Montserrat Variable"', 'system-ui', 'sans-serif'],
      },
      boxShadow: {
        pop: '0 12px 32px -8px rgb(12 28 21 / 0.28)',
      },
      keyframes: {
        bar: { '0%, 100%': { transform: 'scaleY(0.35)' }, '50%': { transform: 'scaleY(1)' } },
        rise: { from: { transform: 'scaleY(0.05)' }, to: { transform: 'scaleY(1)' } },
      },
      animation: {
        bar: 'bar 1.1s ease-in-out infinite',
        rise: 'rise 700ms cubic-bezier(0.2, 0.8, 0.2, 1) both',
      },
    },
  },
  plugins: [],
};