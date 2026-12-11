// CSV out of a table of cells. DOM-free (tests/js).
//
// Small, but the part that can be silently wrong: a probe cell may be an rgb
// triple like `82,89,43`, which without quoting turns one column into three
// and shifts every column after it. A reader would not notice — the file still
// parses, it just describes the wrong stream.

const needsQuote = (s) => /[",\r\n]/.test(s);

export const csvCell = (v) => {
  const s = v === null || v === undefined ? "" : String(v);
  return needsQuote(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

// CRLF line endings: RFC 4180, and it is what spreadsheet software on this
// platform expects. A trailing newline so the last row is a row, not a fragment.
export const toCsv = (rows) =>
  rows.map((r) => r.map(csvCell).join(",")).join("\r\n") + "\r\n";
