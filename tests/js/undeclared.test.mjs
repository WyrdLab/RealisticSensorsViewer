// The guard for the bug that shipped on 2026-09-01: renderInspector referenced
// `floatSections`, a variable renamed to `levelsSections` when its template was
// replaced. `node --check` parses that happily — a ReferenceError is a RUNTIME
// event — and every other test here reads source text or exercises pure
// modules, so nothing ever evaluated the template. The inspector threw on every
// render with a stream selected, which took out the pixel readout, the probe
// panel, the histogram, the colormap section, playback and loading at once.
//
// Deliberately NARROW: it checks the identifiers used inside template
// interpolations, which is where this class of edit lands. It is not a scope
// analyzer, and it is not a substitute for running the app.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";

const ROOT = new URL("../../src/rsviewer/frontend/js/", import.meta.url);

const GLOBALS = new Set([
  "document", "window", "console", "Math", "JSON", "Object", "Array", "String",
  "Number", "Boolean", "Set", "Map", "Date", "Promise", "Image", "URL", "CSS",
  "localStorage", "fetch", "setTimeout", "clearTimeout", "performance",
  "ResizeObserver", "getComputedStyle", "isFinite", "isNaN", "parseFloat",
  "parseInt", "encodeURI", "URLSearchParams", "Infinity", "NaN", "undefined",
  "Error", "true", "false", "null", "this", "typeof", "new", "return", "if",
  "else", "const", "let", "var", "function", "await", "async", "of", "in",
  "for", "instanceof", "void", "delete",
]);

// Every name the file makes available to itself. Over-collecting is safe: this
// hunts for MISSING declarations, so a loose reading only makes it quieter.
function declared(src) {
  const out = new Set();
  const add = (re) => {
    for (const m of src.matchAll(re))
      for (const part of m[1].split(","))
        out.add(part.trim().split(" as ").pop().trim()
          .replace(/[{}[\]()]/g, "").split(/[:=]/)[0].trim());
  };
  add(/import\s*\{([^}]*)\}\s*from/g);
  add(/import\s+([A-Za-z_$][\w$]*)\s+from/g);
  add(/(?:const|let|var)\s+([A-Za-z_$][\w$]*)/g);
  add(/(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)/g);
  add(/\(([^)]*)\)\s*=>/g);                    // arrow params
  add(/([A-Za-z_$][\w$]*)\s*=>/g);             // single-param arrow
  add(/function\s*[\w$]*\s*\(([^)]*)\)/g);     // function params
  add(/(?:const|let|var)\s*\{([^}]*)\}\s*=/g); // object destructuring
  add(/(?:const|let|var)\s*\[([^\]]*)\]\s*=/g);
  add(/for\s*\(\s*(?:const|let|var)\s*\[?([^\]);]*)\]?\s+of/g);
  add(/catch\s*\(\s*([A-Za-z_$][\w$]*)/g);
  add(/\[([^\]]*)\]\s*\)?\s*=>/g);            // destructured arrow params
  add(/\.forEach\s*\(\s*\(?([^)=]*)/g);
  // multi-declarator statements: `let a = 0, b = 1, c;`
  for (const m of src.matchAll(/(?:const|let|var)\s+([^;\n]+)/g))
    for (const part of m[1].split(","))
      out.add(part.trim().split(/[=:)]/)[0].trim().replace(/[{}[\]()]/g, ""));
  out.delete("");
  return out;
}

// Identifiers referenced inside ${ ... } interpolations.
//
// The bodies nest: `${cond ? `<div>${inner}</div>` : ""}`. A non-greedy regex
// stops at the first "}" and hands back HTML, which is how the first attempt at
// this test reported `div` and `span` as undeclared variables. Scan with
// balanced braces, ignoring braces inside nested backticks, then strip nested
// template segments, string literals, property accesses and object keys —
// none of those are variable references. Inner interpolations are found on
// their own pass, because the outer walk keeps going.
function interpolated(src) {
  const out = new Set();
  for (let i = 0; i < src.length - 1; i++) {
    if (src[i] !== "$" || src[i + 1] !== "{") continue;
    let depth = 0, tick = 0, j = i + 1;
    for (; j < src.length; j++) {
      const c = src[j];
      if (c === "`") { tick ^= 1; continue; }
      if (tick) continue;
      if (c === "{") depth++;
      else if (c === "}" && --depth === 0) break;
    }
    const raw = src.slice(i + 2, j);
    // A body containing markup means the balanced scan swept through a nested
    // template. Skip it rather than read HTML tag names as variables — the
    // nested interpolations are visited on their own passes anyway.
    if (raw.includes("<")) continue;
    const body = raw
      .replace(/\/\*[\s\S]*?\*\//g, " ")        // comments inside a body
      .replace(/\/\/[^\n]*/g, " ")
      .replace(/`[\s\S]*?`/g, " ")
      .replace(/"[^"]*"|'[^']*'/g, " ")
      .replace(/\??\.\s*[A-Za-z_$][\w$]*/g, " ")
      .replace(/[A-Za-z_$][\w$]*\s*:/g, " ")
      .replace(/\b\d[\d._]*(?:e[+-]?\d+)?\b/gi, " ")   // 1e6 is not `e6`
      // A body that still holds a backtick has a nested template whose markup
      // would read as identifiers. Only the part before it is expression text;
      // the nested one is visited on its own pass. Conservative on purpose —
      // this test exists to catch a missing name, not to be exhaustive.
      .split("`")[0];
    for (const m of body.matchAll(/[A-Za-z_$][\w$]*/g))
      if (!GLOBALS.has(m[0]) && m[0] !== "$") out.add(m[0]);
  }
  return out;
}

const files = readdirSync(new URL("ui/", ROOT))
  .filter((f) => f.endsWith(".js")).map((f) => `ui/${f}`)
  .concat(readdirSync(ROOT).filter((f) => f.endsWith(".js")));

for (const f of files) {
  test(`${f}: every name used in a template is declared`, () => {
    const src = readFileSync(new URL(f, ROOT), "utf8");
    const have = declared(src);
    const missing = [...interpolated(src)].filter((n) => !have.has(n));
    assert.deepEqual(missing, [], `${f} references undeclared: ${missing}`);
  });
}
