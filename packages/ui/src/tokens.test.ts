import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { brandStyle, contrastRatio } from "./theme";

// Vitest's CSS pipeline blanks `?raw` CSS imports, so read the file directly.
const css = readFileSync(resolve(__dirname, "tokens.css"), "utf8");

function block(selectorPattern: RegExp): Record<string, string> {
  const match = selectorPattern.exec(css);
  if (!match || match.index === undefined) throw new Error(`block not found: ${selectorPattern}`);
  const start = css.indexOf("{", match.index) + 1;
  let depth = 1;
  let i = start;
  while (depth > 0 && i < css.length) {
    if (css[i] === "{") depth++;
    if (css[i] === "}") depth--;
    i++;
  }
  const body = css.slice(start, i - 1);
  const vars: Record<string, string> = {};
  for (const m of body.matchAll(/(--color-[a-z0-9-]+):\s*(#[0-9a-f]{6})\s*;/gi)) {
    vars[m[1]!] = m[2]!.toLowerCase();
  }
  return vars;
}

const light = block(/^:root\s*\{/m);
const darkMedia = block(/:root:not\(\[data-theme="light"\]\)\s*\{/);
const darkExplicit = block(/^:root\[data-theme="dark"\]\s*\{/m);

// [foreground, background, minimum ratio]. 4.5 = AA body text, 3 = AA UI components.
const PAIRS: Array<[string, string, number]> = [
  ["--color-text", "--color-bg", 4.5],
  ["--color-text", "--color-surface", 4.5],
  ["--color-text", "--color-surface-2", 4.5],
  ["--color-text-muted", "--color-bg", 4.5],
  ["--color-text-muted", "--color-surface", 4.5],
  ["--color-text-muted", "--color-surface-2", 4.5],
  ["--color-accent", "--color-surface", 4.5],
  ["--color-accent", "--color-bg", 4.5],
  ["--color-accent-contrast", "--color-accent", 4.5],
  ["--color-accent-contrast", "--color-accent-hover", 4.5],
  ["--color-accent-strong", "--color-accent-subtle", 4.5],
  ["--color-text", "--color-accent-subtle", 4.5],
  ["--color-good-strong", "--color-good-subtle", 4.5],
  ["--color-warn-strong", "--color-warn-subtle", 4.5],
  ["--color-crit-strong", "--color-crit-subtle", 4.5],
  ["--color-crit", "--color-surface", 4.5],
  ["--color-crit-contrast", "--color-crit", 4.5],
  ["--color-border-strong", "--color-surface", 3],
  ["--color-focus", "--color-surface", 3],
  ["--color-focus", "--color-bg", 3],
  ["--color-good", "--color-surface", 3],
  ["--color-warn", "--color-surface", 3],
];

describe("design tokens", () => {
  it("defines the prototype accent colours", () => {
    expect(light["--color-accent"]).toBe("#0f766e");
    expect(darkExplicit["--color-accent"]).toBe("#3cc3b3");
  });

  it("keeps the two dark-theme blocks identical", () => {
    expect(darkMedia).toEqual(darkExplicit);
  });

  it("defines every light token in dark too", () => {
    expect(Object.keys(darkExplicit).sort()).toEqual(Object.keys(light).sort());
  });

  for (const [theme, vars] of [
    ["light", light],
    ["dark", darkExplicit],
  ] as const) {
    it.each(PAIRS)(`${theme}: %s on %s meets %d:1`, (fg, bg, min) => {
      const ratio = contrastRatio(vars[fg]!, vars[bg]!);
      expect(
        ratio,
        `${fg} ${vars[fg]} on ${bg} ${vars[bg]} = ${ratio.toFixed(2)}`,
      ).toBeGreaterThanOrEqual(min);
    });
  }
});

describe("brandStyle", () => {
  it.each(["#0f766e", "#ffd400", "#1d4ed8", "#f472b6", "#111111", "#ffffff"])(
    "picks AA text colour for brand %s",
    (brand) => {
      const style = brandStyle(brand) as Record<string, string>;
      expect(style["--brand"]).toBe(brand);
      expect(contrastRatio(style["--brand-contrast"]!, brand)).toBeGreaterThanOrEqual(4.5);
    },
  );

  it("ignores invalid colours", () => {
    expect(brandStyle("teal")).toEqual({});
    expect(brandStyle(null)).toEqual({});
  });
});

describe("brand text colours", () => {
  it.each(["#7c3aed", "#ea580c", "#facc15", "#0f766e", "#111111", "#ffffff"])(
    "brand %s gives AA text on light and dark surfaces",
    (brand) => {
      const style = brandStyle(brand) as Record<string, string>;
      for (const bg of ["#ffffff", "#f6f8f8", "#eef2f2"]) {
        expect(contrastRatio(style["--brand-text-light"]!, bg)).toBeGreaterThanOrEqual(4.5);
      }
      for (const bg of ["#141c1d", "#0c1213", "#1b2526"]) {
        expect(contrastRatio(style["--brand-text-dark"]!, bg)).toBeGreaterThanOrEqual(4.5);
      }
    },
  );
});
