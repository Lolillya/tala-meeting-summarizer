// Builds every token output from design-system/tokens.json (the single source of truth).
//   node design-system/scripts/build-tokens.mjs
// Writes:
//   frontend/src/styles/tokens.css           CSS custom properties (+ shadcn/ui aliases)
//   design-system/colors.md                  colour, contrast and distinctness tables (between the tokens markers)
//   design-system/scripts/pen-variables.json payload for pen.dev SetVariables (pen.dev only accepts hex)
// Fails (exit 1) if any required WCAG AA pairing drops below its minimum.
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const at = (p) => resolve(ROOT, p);
const { tokens: T } = JSON.parse(readFileSync(at("design-system/tokens.json"), "utf8"));
const keys = Object.keys(T);
const colorKeys = keys.filter((k) => T[k].type === "color");

// ---------- colour maths ----------
const parseHsl = (s) => {
  const m = s.match(/^hsl\(([\d.]+) ([\d.]+)% ([\d.]+)%(?: \/ ([\d.]+))?\)$/);
  if (!m) throw new Error(`Not an hsl() value: ${s}`);
  return { h: +m[1], s: +m[2], l: +m[3], a: m[4] === undefined ? null : +m[4] };
};
const hex = (str) => {
  const { h, s, l, a } = parseHsl(str);
  const S = s / 100, L = l / 100, k = (n) => (n + h / 30) % 12, A = S * Math.min(L, 1 - L);
  const f = (n) => L - A * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
  const to2 = (v) => Math.round(v * 255).toString(16).padStart(2, "0");
  return ("#" + [0, 8, 4].map((n) => to2(f(n))).join("") + (a === null ? "" : to2(a))).toUpperCase();
};
const lum = (h) => {
  const c = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((x) => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
};
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
const lab = (h) => {
  let [r, g, b] = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  let x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 0.95047, y = r * 0.2126 + g * 0.7152 + b * 0.0722, z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 1.08883;
  const f = (t) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116); [x, y, z] = [x, y, z].map(f);
  return [116 * y - 16, 500 * (x - y), 200 * (y - z)];
};
const deltaE = (h1, h2) => { // CIEDE2000
  const [L1, a1, b1] = lab(h1), [L2, a2, b2] = lab(h2), R = Math.PI / 180;
  const C1 = Math.hypot(a1, b1), C2 = Math.hypot(a2, b2), Cb = (C1 + C2) / 2, G = 0.5 * (1 - Math.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7)));
  const a1p = a1 * (1 + G), a2p = a2 * (1 + G), C1p = Math.hypot(a1p, b1), C2p = Math.hypot(a2p, b2);
  const hh = (b, a) => { const t = Math.atan2(b, a) / R; return t < 0 ? t + 360 : t; }, h1p = hh(b1, a1p), h2p = hh(b2, a2p);
  const dL = L2 - L1, dC = C2p - C1p; let dh = h2p - h1p; if (C1p * C2p === 0) dh = 0; else if (dh > 180) dh -= 360; else if (dh < -180) dh += 360;
  const dH = 2 * Math.sqrt(C1p * C2p) * Math.sin((dh * R) / 2), Lb = (L1 + L2) / 2, Cbp = (C1p + C2p) / 2;
  let hb = h1p + h2p; if (C1p * C2p !== 0) hb = Math.abs(h1p - h2p) > 180 ? (h1p + h2p + (h1p + h2p < 360 ? 360 : -360)) / 2 : (h1p + h2p) / 2;
  const Tt = 1 - 0.17 * Math.cos((hb - 30) * R) + 0.24 * Math.cos(2 * hb * R) + 0.32 * Math.cos((3 * hb + 6) * R) - 0.2 * Math.cos((4 * hb - 63) * R);
  const SL = 1 + (0.015 * (Lb - 50) ** 2) / Math.sqrt(20 + (Lb - 50) ** 2), SC = 1 + 0.045 * Cbp, SH = 1 + 0.015 * Cbp * Tt;
  const RT = -2 * Math.sqrt(Cbp ** 7 / (Cbp ** 7 + 25 ** 7)) * Math.sin(60 * Math.exp(-(((hb - 275) / 25) ** 2)) * R);
  return Math.sqrt((dL / SL) ** 2 + (dC / SC) ** 2 + (dH / SH) ** 2 + RT * (dC / SC) * (dH / SH));
};
const HEX = Object.fromEntries(colorKeys.map((k) => [k, [hex(T[k].light), hex(T[k].dark)]]));
const c = (k, m) => HEX["color/" + k][m];

// ---------- checks ----------
const B = ["bg/app", "bg/surface", "bg/subtle"];
const pairs = [];
for (const t of ["text/primary", "text/secondary", "text/muted", "accent/text", "record/text", "success/text", "warning/text", "danger/text", "info/text", "speaker/me", "speaker/others"]) for (const b of B) pairs.push([t, b, 4.5]);
for (const t of ["accent/default", "record/default", "success/default", "warning/default", "danger/default", "info/default", "border/input", "border/focus"]) for (const b of B) pairs.push([t, b, 3]);
for (const f of ["accent/default", "accent/hover", "accent/pressed", "record/default", "record/hover", "danger/default", "danger/hover", "danger/pressed"]) pairs.push(["text/on-accent", f, 4.5]);
for (const f of ["default", "hover", "pressed"]) pairs.push(["text/on-primary", "primary/" + f, 4.5]);
for (const s of ["accent", "record", "success", "warning", "danger", "info"]) pairs.push([`${s}/text`, `${s}/subtle-bg`, 4.5]);
pairs.push(["text/primary", "bg/surface-raised", 4.5], ["text/muted", "bg/surface-raised", 4.5], ["text/muted", "bg/hover", 4.5], ["text/secondary", "bg/pressed", 4.5]);
const fails = [];
for (const [a, b, min] of pairs) for (const m of [0, 1]) { const r = ratio(c(a, m), c(b, m)); if (r < min) fails.push(`${a} on ${b} (${m ? "dark" : "light"}): ${r.toFixed(2)} < ${min}`); }
const distinct = [["danger/default", "record/default"], ["danger/text", "record/text"], ["danger/hover", "record/hover"], ["danger/text", "speaker/others"], ["speaker/me", "accent/text"], ["speaker/me", "success/text"], ["info/subtle-bg", "accent/subtle-bg"]];

// ---------- tokens.css ----------
const css = (k) => "--" + k.replaceAll("/", "-");
const value = (k) => {
  const t = T[k];
  if (t.type === "string") {
    if (t.value.startsWith("$font/")) return `var(${css(t.value.slice(1))}-stack)`;
    if (k === "font/ui" || k === "font/mono") return `"${t.value}"`;
    return t.value;
  }
  if (/line-height$|weight$/.test(k)) return String(t.value);
  if (/^motion\/duration/.test(k)) return `${t.value}ms`;
  return t.value === 0 ? "0" : `${t.value}px`;
};
const groups = [["Colour", "color/"], ["Fonts", "font/"], ["Type", "type/"], ["Space", "space/"], ["Radius", "radius/"], ["Elevation", "shadow/"], ["Size", "size/"], ["Focus", "focus/"], ["Motion", "motion/"]];
let out = `/*
 * Tala design tokens. GENERATED from design-system/tokens.json: do not edit by hand.
 * Change tokens.json, then run: node design-system/scripts/build-tokens.mjs
 * Names: "color/bg/app" -> --color-bg-app. Colours are HSL.
 * Light values on :root, dark values on [data-theme="dark"] (set it on <html>).
 */

:root {
`;
for (const [title, pre] of groups) {
  out += `  /* ${title} */\n`;
  for (const k of keys.filter((k) => k.startsWith(pre))) out += `  ${css(k)}: ${T[k].type === "color" ? T[k].light : value(k)};\n`;
  if (title === "Elevation") for (const s of ["sm", "md", "lg"]) out += `  --shadow-${s}: 0 var(--shadow-${s}-y) var(--shadow-${s}-blur) var(--shadow-${s}-color);\n`;
  out += "\n";
}
out = out.trimEnd() + '\n}\n\n[data-theme="dark"] {\n';
for (const k of colorKeys) out += `  ${css(k)}: ${T[k].dark};\n`;
out += "}\n";
const shad = {
  background: "color/bg/app", foreground: "color/text/primary", card: "color/bg/surface", "card-foreground": "color/text/primary",
  popover: "color/bg/surface-raised", "popover-foreground": "color/text/primary", primary: "color/primary/default", "primary-foreground": "color/text/on-primary",
  secondary: "color/bg/subtle", "secondary-foreground": "color/text/primary", muted: "color/bg/subtle", "muted-foreground": "color/text/muted",
  accent: "color/bg/hover", "accent-foreground": "color/text/primary", destructive: "color/danger/default", "destructive-foreground": "color/text/on-accent",
  border: "color/border/default", input: "color/border/input", ring: "color/border/focus",
  "chart-1": "color/accent/default", "chart-2": "color/speaker/me", "chart-3": "color/speaker/others", "chart-4": "color/success/default", "chart-5": "color/warning/default",
  sidebar: "color/bg/app", "sidebar-foreground": "color/text/secondary", "sidebar-primary": "color/primary/default", "sidebar-primary-foreground": "color/text/on-primary",
  "sidebar-accent": "color/bg/pressed", "sidebar-accent-foreground": "color/text/primary", "sidebar-border": "color/border/default", "sidebar-ring": "color/border/focus",
};
out += `
/*
 * shadcn/ui aliases. shadcn's --accent is the hover surface, NOT Tala's brand indigo
 * (use --color-accent-* for that). Declared on both selectors so dark mode follows.
 * Tailwind v4 (globals.css):
 *   @custom-variant dark (&:where([data-theme=dark], [data-theme=dark] *));
 *   @theme inline { --color-background: var(--background); ... --radius-md: var(--radius); }
 * Focus: outline: var(--focus-width) solid var(--color-border-focus); outline-offset: var(--focus-offset);
 */
:root,
[data-theme="dark"] {
`;
for (const [k, t] of Object.entries(shad)) { if (!T[t]) throw new Error(`shadcn alias points at missing token ${t}`); out += `  --${k}: var(${css(t)});\n`; }
out += "  --radius: var(--radius-md);\n}\n";

// ---------- colors.md tables ----------
const sections = [["Neutrals", "bg"], ["Text", "text"], ["Borders", "border"], ["Primary action (ink)", "primary"], ["Accent: Tala indigo", "accent"], ["Recording", "record"], ["Status", null], ["Speakers", "speaker"]];
let md = "";
for (const [title, g] of sections) {
  const ks = g ? colorKeys.filter((k) => k.startsWith(`color/${g}/`)) : colorKeys.filter((k) => /^color\/(success|warning|danger|info)\//.test(k));
  md += `### ${title}\n\n| Token | Light | Dark | Use |\n|---|---|---|---|\n` + ks.map((k) => `| \`${k}\` | \`${T[k].light}\` | \`${T[k].dark}\` | ${T[k].use} |`).join("\n") + "\n\n";
}
const low = (k, m) => Math.min(...B.map((b) => ratio(c(k, m), c(b, m)))).toFixed(1);
md += "## Contrast check (WCAG 2.1)\n\nEach figure is the lowest ratio against `bg/app`, `bg/surface` and `bg/subtle`, computed by the build script.\n\n| Token | Light | Dark | Needs |\n|---|---|---|---|\n";
for (const k of ["text/primary", "text/secondary", "text/muted", "accent/text", "record/text", "success/text", "warning/text", "danger/text", "info/text", "speaker/me", "speaker/others"]) md += `| \`${k}\` | ${low(k, 0)}:1 | ${low(k, 1)}:1 | 4.5 |\n`;
for (const k of ["accent/default", "record/default", "success/default", "warning/default", "danger/default", "info/default", "border/input", "border/focus"]) md += `| \`${k}\` | ${low(k, 0)}:1 | ${low(k, 1)}:1 | 3.0 |\n`;
md += "\nText on fills (needs 4.5):\n\n| Label | Fill | Light | Dark |\n|---|---|---|---|\n";
for (const f of ["accent/default", "record/default", "danger/default", "danger/hover", "danger/pressed"]) md += `| \`text/on-accent\` | \`${f}\` | ${ratio(c("text/on-accent", 0), c(f, 0)).toFixed(1)}:1 | ${ratio(c("text/on-accent", 1), c(f, 1)).toFixed(1)}:1 |\n`;
md += `| \`text/on-primary\` | \`primary/default\` | ${ratio(c("text/on-primary", 0), c("primary/default", 0)).toFixed(1)}:1 | ${ratio(c("text/on-primary", 1), c("primary/default", 1)).toFixed(1)}:1 |\n`;
md += "\n### Distinct, not just readable\n\nPerceptual difference (CIEDE2000 ΔE; about 10 or more reads as clearly different). Pale badge backgrounds sit close together by nature; their text, icon and words tell them apart.\n\n| Pair | Light ΔE | Dark ΔE |\n|---|---|---|\n";
for (const [a, b] of distinct) md += `| \`${a}\` vs \`${b}\` | ${deltaE(c(a, 0), c(b, 0)).toFixed(1)} | ${deltaE(c(a, 1), c(b, 1)).toFixed(1)} |\n`;
const doc = readFileSync(at("design-system/colors.md"), "utf8");
const START = "<!-- tokens:start (generated by build-tokens.mjs) -->", END = "<!-- tokens:end -->";
if (!doc.includes(START) || !doc.includes(END)) throw new Error("colors.md is missing the tokens markers");
const newDoc = doc.slice(0, doc.indexOf(START) + START.length) + "\n\n" + md.trimEnd() + "\n\n" + doc.slice(doc.indexOf(END));

// ---------- pen.dev payload ----------
const pen = {};
for (const k of keys) pen[k] = T[k].type === "color"
  ? { type: "color", value: [{ value: hex(T[k].light), theme: { mode: "light" } }, { value: hex(T[k].dark), theme: { mode: "dark" } }] }
  : { type: T[k].type, value: T[k].value };

// ---------- write ----------
if (fails.length) { console.error("WCAG AA failures:\n  " + fails.join("\n  ")); process.exit(1); }
mkdirSync(at("frontend/src/styles"), { recursive: true });
writeFileSync(at("frontend/src/styles/tokens.css"), out);
writeFileSync(at("design-system/colors.md"), newDoc);
writeFileSync(at("design-system/scripts/pen-variables.json"), JSON.stringify(pen) + "\n");
console.assert(!/#[0-9A-Fa-f]{6}/.test(out), "hex left in tokens.css");
console.log(`OK: ${keys.length} tokens (${colorKeys.length} colours), ${pairs.length * 2} contrast checks passed, ${Object.keys(shad).length + 1} shadcn aliases`);
