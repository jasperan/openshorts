/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        // One charcoal ramp. The footage carries the colour.
        background: '#0b0b0d',
        surface: '#131315',
        raised: '#1a1a1d',
        line: '#26262a',
        ink: '#f2f2f0',
        ink2: '#a9a9ad',
        ink3: '#85858b',
        positive: '#4cc38a',
        negative: '#ff6b62',
        // China-marker red, kept for what is selected.
        marker: '#d9352c',
      },
      fontFamily: {
        sans: ['"Inter Tight"', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'Menlo', 'monospace'],
      },
      keyframes: { rise: { from: { opacity: '0', transform: 'translateY(6px)' }, to: { opacity: '1', transform: 'none' } } },
      animation: { rise: 'rise 200ms cubic-bezier(0.22, 1, 0.36, 1) both' },
    },
  },
  plugins: [],
}
