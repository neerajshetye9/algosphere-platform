/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: 'class',
  content: [
    './app/**/*.{js,ts,jsx,tsx,mdx}',
    './components/**/*.{js,ts,jsx,tsx,mdx}',
  ],
  theme: {
    extend: {
      colors: {
        brand: {
          dark: '#0B0E14',
          surface: '#151922',
          surfaceHover: '#1E2430',
          border: '#2A3040',
          accent: '#2563EB',
          accentHover: '#1D4ED8',
          success: '#10B981',
          danger: '#EF4444',
          warning: '#F59E0B',
          textMuted: '#94A3B8'
        }
      }
    },
  },
  plugins: [],
}
