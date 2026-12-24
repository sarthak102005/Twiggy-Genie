/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["Inter", "system-ui", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "sans-serif"],
      },
      colors: {
        page: "#F3F1ED",
        surface: "#FFFFFF",
        "surface-soft": "#F7F5F2",
        line: "#E6E2DC",
        ink: "#161616",
        muted: "#5C5A55",
        charcoal: "#1B1B1D",
        "charcoal-soft": "#2A2A2E",
        "charcoal-muted": "#B8B5AF",
        action: "#D9521B",
        "action-hover": "#BF4615",
        safe: "#166534",
        "safe-bg": "#ECFDF3",
        allergen: "#8A4B08",
        "allergen-bg": "#FEF3C7",
        blocked: "#991B1B",
        "blocked-bg": "#FEE2E2",
      },
      borderRadius: {
        card: "24px",
        tile: "16px",
      },
      boxShadow: {
        soft: "0 8px 30px -12px rgba(22, 22, 22, 0.08)",
      },
    },
  },
  plugins: [],
};
