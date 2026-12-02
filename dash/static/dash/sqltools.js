/* Editor helpers: split a script into statements (aware of quotes and comments),
   pick the statement under the cursor, and toggle line comments. */
(function (root) {
  // Same-length copy of sql with comment text and string contents blanked out
  // (quote characters kept), so positions line up with the original.
  function mask(sql) {
    const out = sql.split("");
    const blank = (a, b) => { for (let k = a; k < b; k++) if (out[k] !== "\n") out[k] = " "; };
    let i = 0;
    const n = sql.length;
    while (i < n) {
      const c = sql[i], d = sql[i + 1];
      if (c === "'" || c === '"' || c === "`") {
        const start = i++;
        while (i < n) {
          if (sql[i] === c) { if (sql[i + 1] === c) { i += 2; continue; } break; }
          if (sql[i] === "\\" && c !== "`") { i += 2; continue; }
          i++;
        }
        blank(start + 1, Math.min(i, n));
        i++;
      } else if ((c === "-" && d === "-" && (i + 2 >= n || /\s/.test(sql[i + 2]))) || c === "#") {
        const start = i;
        while (i < n && sql[i] !== "\n") i++;
        blank(start, i);
      } else if (c === "/" && d === "*") {
        const end = sql.indexOf("*/", i + 2);
        const stop = end < 0 ? n : end + 2;
        blank(i, stop);
        i = stop;
      } else i++;
    }
    return out.join("");
  }

  // [{from, to, text}] for every statement that contains code (comment-only parts are skipped).
  function statements(sql) {
    const m = mask(sql), out = [];
    let start = 0;
    const push = end => {
      const code = m.slice(start, end);
      if (code.trim()) {
        const lead = sql.slice(start, end).length - sql.slice(start, end).trimStart().length;
        const raw = sql.slice(start + lead, end).trimEnd();
        out.push({from: start + lead, to: start + lead + raw.length, text: raw});
      }
    };
    for (let i = 0; i < m.length; i++) if (m[i] === ";") { push(i); start = i + 1; }
    push(sql.length);
    return out;
  }

  // Statement under the cursor; between statements, the one just before it.
  function statementAt(sql, offset) {
    const all = statements(sql);
    if (!all.length) return null;
    let pick = null;
    for (const s of all) {
      if (offset >= s.from && offset <= s.to + 1) return s;   // +1: cursor right after ';'
      if (s.to < offset) pick = s;
    }
    return pick || all[0];
  }

  const COMMENTED = /^(\s*)(--\s?|#\s?)/;

  // Toggle "-- " on a block of lines: uncomment if every non-blank line is commented.
  function toggleComment(lines) {
    const code = lines.filter(l => l.trim());
    if (!code.length) return lines;
    if (code.every(l => COMMENTED.test(l))) return lines.map(l => l.replace(COMMENTED, "$1"));
    const indent = Math.min(...code.map(l => l.match(/^\s*/)[0].length));
    return lines.map(l => (l.trim() ? l.slice(0, indent) + "-- " + l.slice(indent) : l));
  }

  // Editor selections -> merged [firstLine, lastLine] blocks. A selection that ends at
  // column 0 of a line does not include that line (like every code editor).
  function lineBlocks(ranges) {
    const spans = ranges.map(({from, to}) => {
      const [a, b] = (from.line < to.line || (from.line === to.line && from.ch <= to.ch)) ? [from, to] : [to, from];
      return [a.line, b.ch === 0 && b.line > a.line ? b.line - 1 : b.line];
    }).sort((x, y) => x[0] - y[0]);
    const out = [];
    for (const s of spans) {
      const last = out[out.length - 1];
      if (last && s[0] <= last[1] + 1) last[1] = Math.max(last[1], s[1]); else out.push([...s]);
    }
    return out;
  }

  const api = {mask, statements, statementAt, toggleComment, lineBlocks};
  if (typeof module !== "undefined") module.exports = api; else root.SQLTools = api;
})(this);
