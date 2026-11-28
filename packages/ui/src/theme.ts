import type { CSSProperties } from "react";

export type ThemePreference = "light" | "dark" | "system";

const STORAGE_KEY = "relay.theme";

/** Apply a theme to <html>. "system" removes the override and follows the OS. */
export function applyTheme(pref: ThemePreference, root: HTMLElement = document.documentElement) {
  if (pref === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", pref);
  try {
    localStorage.setItem(STORAGE_KEY, pref);
  } catch {
    /* storage may be unavailable (private mode); the theme still applies */
  }
}

export function storedTheme(): ThemePreference {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    if (value === "light" || value === "dark" || value === "system") return value;
  } catch {
    /* ignore */
  }
  return "system";
}

function parseHex(hex: string): [number, number, number] | null {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m || !m[1]) return null;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/** WCAG 2.x relative luminance of a #rrggbb colour. */
export function luminance(hex: string): number {
  const rgb = parseHex(hex);
  if (!rgb) throw new Error(`Invalid colour: ${hex}`);
  const [r, g, b] = rgb.map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

function shade(hex: string, factor: number): string {
  const rgb = parseHex(hex);
  if (!rgb) return hex;
  return `#${rgb
    .map((c) => Math.max(0, Math.min(255, Math.round(c * factor))))
    .map((c) => c.toString(16).padStart(2, "0"))
    .join("")}`;
}

/**
 * CSS variables for a tenant brand colour. The text colour on the brand surface is
 * whichever of near-black or white has the higher contrast, so buttons stay legible
 * whatever colour a tenant picks.
 */
export function brandStyle(brandColor: string | null | undefined): CSSProperties {
  if (!brandColor || !parseHex(brandColor)) return {};
  const onDark = "#ffffff";
  const onLight = "#0c1213";
  const contrast =
    contrastRatio(brandColor, onDark) >= contrastRatio(brandColor, onLight) ? onDark : onLight;
  return {
    "--brand": brandColor,
    "--brand-hover": shade(brandColor, contrast === onDark ? 0.85 : 1.1),
    "--brand-contrast": contrast,
  } as CSSProperties;
}
