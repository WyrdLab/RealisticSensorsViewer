import { test } from "node:test";
import assert from "node:assert/strict";

import { csvCell, toCsv } from "../../src/rsviewer/frontend/js/csv.js";

test("an rgb triple is quoted, or it becomes three columns", () => {
  // the failure that would not look like a failure: the file still parses,
  // it just describes the wrong stream from that column on
  assert.equal(csvCell("82,89,43"), '"82,89,43"');
  assert.equal(toCsv([["offset", "rgb"], [0, "82,89,43"]]),
               'offset,rgb\r\n0,"82,89,43"\r\n');
});

test("quotes are doubled, newlines survive, plain values stay plain", () => {
  assert.equal(csvCell('a "b" c'), '"a ""b"" c"');
  assert.equal(csvCell("line1\nline2"), '"line1\nline2"');
  assert.equal(csvCell("plain"), "plain");
  assert.equal(csvCell(22.56), "22.56");
});

test("empty and missing cells are empty, not the word null", () => {
  assert.equal(csvCell(null), "");
  assert.equal(csvCell(undefined), "");
  assert.equal(csvCell(""), "");
});

test("rows are CRLF-terminated including the last", () => {
  const out = toCsv([["a"], ["b"]]);
  assert.equal(out, "a\r\nb\r\n");
  assert.ok(out.endsWith("\r\n"));
});
