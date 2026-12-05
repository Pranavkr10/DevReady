/** @type {import('tailwindcss').Config} */
import animate from "tailwindcss-animate";

const c = (v) => `hsl(var(--${v}) / <alpha-value>)`;

export default {
  darkMode: ["class"],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    container: { center: true, padding: "1.25rem", screens: { "2xl": "1200px" } },
    extend: {
      colors: {
        // Visual contract
        sunken: c("sunken"),
        canvas: c("canvas"),
        surface: c("surface"),
        "surface-2": c("surface-2"),
        "surface-3": c("surface-3"),
        track: c("track"),
        signal: c("signal"),
        "warn-fg": c("warn-fg"),
        hairline: c("hairline"),
        "hairline-strong": c("hairline-strong"),
        subtle: c("subtle-fg"),
        positive: c("positive"),
        warn: c("warn"),
        danger: c("danger"),
        // shadcn aliases
        border: c("border"),
        input: c("input"),
        ring: c("ring"),
        background: c("background"),
        foreground: c("foreground"),
        primary: { DEFAULT: c("primary"), foreground: c("primary-foreground") },
        secondary: { DEFAULT: c("secondary"), foreground: c("secondary-foreground") },
        destructive: { DEFAULT: c("destructive"), foreground: c("canvas") },
        success: { DEFAULT: c("success"), foreground: c("canvas") },
        warning: { DEFAULT: c("warning"), foreground: c("canvas") },
        muted: { DEFAULT: c("muted"), foreground: c("muted-foreground") },
        accent: { DEFAULT: c("accent"), foreground: c("accent-foreground") },
        card: { DEFAULT: c("card"), foreground: c("card-foreground") },
        elevated: c("elevated"),
      },
      fontSize: {
        "display-lg": ["36px", { lineHeight: "40px", letterSpacing: "-0.75px", fontWeight: "600" }],
        "headline-md": ["18px", { lineHeight: "24px", letterSpacing: "-0.15px", fontWeight: "600" }],
        "title-md": ["15px", { lineHeight: "20px", fontWeight: "600" }],
        "body-md": ["14px", { lineHeight: "20px" }],
        "body-sm": ["13px", { lineHeight: "18px" }],
        "mono-md": ["13px", { lineHeight: "18px", fontWeight: "500" }],
        "mono-sm": ["11px", { lineHeight: "16px", letterSpacing: "0.2px", fontWeight: "500" }],
      },
      borderRadius: {
        lg: "var(--radius)",
        md: "calc(var(--radius) - 2px)",
        sm: "calc(var(--radius) - 4px)",
      },
    },
  },
  plugins: [animate],
};
