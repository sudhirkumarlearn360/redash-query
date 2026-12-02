/* Context-aware SQL suggestions: understands where the cursor is in the query.
   suggest(before, full, schema) -> {word, items:[{text, display, kind, cursorBack?}]}
   before = text up to the cursor, full = whole query, schema = {table: [columns]} */
(function (root) {
  const RESERVED = new Set(("SELECT FROM WHERE JOIN LEFT RIGHT INNER OUTER CROSS ON AND OR NOT GROUP ORDER BY " +
    "HAVING LIMIT OFFSET AS UNION ALL WITH SET IN IS NULL LIKE BETWEEN ASC DESC DISTINCT CASE WHEN THEN ELSE END").split(" "));
  const KW = {
    start: ["SELECT", "WITH", "SHOW TABLES", "DESCRIBE", "EXPLAIN"],
    select: ["FROM", "AS", "DISTINCT"],
    table: ["WHERE", "JOIN", "LEFT JOIN", "INNER JOIN", "ON", "AS", "GROUP BY", "ORDER BY", "LIMIT"],
    cond: ["AND", "OR", "IS NULL", "IS NOT NULL", "IN ()", "LIKE", "BETWEEN", "GROUP BY", "ORDER BY", "LIMIT"],
    group: ["HAVING", "ORDER BY", "LIMIT"],
    order: ["ASC", "DESC", "LIMIT"],
  };
  const FUNCS = ["COUNT", "SUM", "AVG", "MIN", "MAX", "COALESCE", "IFNULL", "CONCAT", "ROUND", "DATE",
    "DATE_FORMAT", "DATE_SUB", "NOW", "CURDATE", "YEAR", "MONTH", "LOWER", "UPPER", "TRIM", "LENGTH", "CAST"];

  const strip = s => s.replace(/'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|--[^\n]*|\/\*[\s\S]*?\*\//g, m => " ".repeat(m.length));

  // Tables used anywhere in the query, plus alias -> table map.
  function tablesIn(full, schema) {
    const used = [], alias = {};
    const re = /\b(?:from|join)\s+`?([\w$]+)`?(?:\s*\.\s*`?([\w$]+)`?)?(?:\s+(?:as\s+)?`?([\w$]+)`?)?/gi;
    let m;
    const sql = strip(full);
    while ((m = re.exec(sql))) {
      const t = m[2] || m[1];
      if (!schema[t]) continue;
      if (!used.includes(t)) used.push(t);
      alias[t.toLowerCase()] = t;
      if (m[3] && !RESERVED.has(m[3].toUpperCase())) alias[m[3].toLowerCase()] = t;
    }
    return {used, alias};
  }

  // 0 = starts with, 1 = a word part starts with (created_AT), 2 = contains, -1 = no match
  function score(name, w) {
    if (!w) return 1;
    const n = name.toLowerCase();
    if (n.startsWith(w)) return 0;
    if (n.split(/[_\s]/).some(p => p.startsWith(w))) return 1;
    return n.includes(w) ? 2 : -1;
  }

  function context(before) {
    const toks = strip(before).match(/[A-Za-z_][\w$]*|\d+|[(),.*=<>!]+/g) || [];
    if (/[\w$]$/.test(before)) toks.pop();               // drop the word being typed
    const prev = toks[toks.length - 1] || "";
    let clause = "";
    for (let i = toks.length - 1; i >= 0; i--) {
      const t = toks[i].toUpperCase();
      if (t === "BY") { clause = (toks[i - 1] || "").toUpperCase() + " BY"; break; }
      if (["SELECT", "FROM", "JOIN", "WHERE", "ON", "HAVING", "LIMIT"].includes(t)) { clause = t; break; }
    }
    const lastKw = [...toks].reverse().find(x => RESERVED.has(x.toUpperCase())) || "";
    return {prev, PREV: prev.toUpperCase(), clause, lastKw};
  }

  function suggest(before, full, schema) {
    const dotted = before.match(/`?([\w$]+)`?\.([\w$]*)$/);
    const word = dotted ? dotted[2] : (before.match(/[\w$]*$/) || [""])[0];
    const w = word.toLowerCase();
    const {used, alias} = tablesIn(full, schema);
    const out = [];
    const add = (text, kind, extra) => {
      const s = score(text, w);
      if (s >= 0) out.push(Object.assign({text, display: text, kind, s}, extra));
    };

    if (/'[^']*$/.test(strip(before).replace(/ +/g, " ")) && (before.split("'").length % 2 === 0)) return {word, items: []};

    // alias.col or table.col
    if (dotted) {
      const t = alias[dotted[1].toLowerCase()] || (schema[dotted[1]] && dotted[1]);
      if (t) schema[t].forEach(c => add(c, "col", {display: `${c}  · ${t}`}));
      return finish(out, word);
    }

    const {prev, PREV, clause, lastKw} = context(before);
    // Match the user's keyword style: what they're typing now, else their last SQL keyword.
    const lower = word ? word === word.toLowerCase() : (lastKw !== "" && lastKw === lastKw.toLowerCase());
    const kw = list => list.forEach(k => add(lower ? k.toLowerCase() : k, "kw", k.endsWith("()") ? {cursorBack: 1} : {}));
    const cols = (rank) => {
      const src = used.length ? used : (w.length >= 2 ? Object.keys(schema) : []);
      src.forEach(t => schema[t].forEach(c => add(c, "col", {display: `${c}  · ${t}`, s2: rank})));
    };
    const funcs = () => FUNCS.forEach(f => add(lower ? f.toLowerCase() + "()" : f + "()", "fn", {cursorBack: 1}));
    const tables = () => Object.keys(schema).forEach(t => add(t, "tbl", {display: `${t}  · table`}));
    const afterValue = /^([A-Za-z_][\w$]*|\d+|\)|\*)$/.test(prev) && !RESERVED.has(PREV);

    if (!clause) kw(KW.start);
    else if (PREV === "AS" || clause === "LIMIT") return {word, items: []};       // naming an alias / a number
    else if (["FROM", "JOIN"].includes(PREV) || (["FROM", "JOIN"].includes(clause) && prev === ",")) tables();
    else if (["FROM", "JOIN"].includes(clause)) { kw(KW.table); }
    else if (afterValue) {
      // just finished a column/value: likely a keyword next, but still allow columns
      kw(clause === "SELECT" ? KW.select : clause === "ORDER BY" ? KW.order : clause === "GROUP BY" ? KW.group : KW.cond);
      cols(1);
    } else { cols(0); funcs(); if (clause === "SELECT") add("*", "kw"); }

    return finish(out, word);
  }

  function finish(out, word) {
    const order = {col: 0, tbl: 0, kw: 1, fn: 2};
    out.sort((a, b) => a.s - b.s || (a.s2 || 0) - (b.s2 || 0) || order[a.kind] - order[b.kind] || a.text.localeCompare(b.text));
    const seen = new Set(), items = [];
    for (const i of out) if (!seen.has(i.text + i.display) && items.length < 60) { seen.add(i.text + i.display); items.push(i); }
    // Don't nag when the word is already complete and is the only option.
    if (items.length === 1 && items[0].text.toLowerCase() === word.toLowerCase()) return {word, items: []};
    return {word, items};
  }

  const api = {suggest, tablesIn, context};
  if (typeof module !== "undefined") module.exports = api; else root.SQLComplete = api;
})(this);
