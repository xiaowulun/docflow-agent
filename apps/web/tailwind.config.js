/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./src/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ["Manrope", "Noto Serif SC", "sans-serif"],
        mono: ["DM Mono", "ui-monospace", "monospace"],
      },
      colors: {
        workspace: {
          canvas: "#eef0f0",
          panel: "#f8f9f9",
          ink: "#202328",
          line: "#d9dddd",
          blue: "#315bd7",
        },
      },
    },
  },
  plugins: [],
}
