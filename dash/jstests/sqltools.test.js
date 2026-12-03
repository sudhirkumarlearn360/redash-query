// Run: node dash/jstests/sqltools.test.js
const assert = require("assert");
const {statements, statementAt, toggleComment} = require("../static/dash/sqltools.js");
let n = 0; const t = (name, fn) => { fn(); n++; console.log("ok -", name); };
const at = s => { const i = s.indexOf("|"); const sql = s.replace("|", ""); const r = statementAt(sql, i); return r && r.text; };

t("splits on ; outside quotes and comments", () => {
  const s = statements("SELECT ';' AS a; -- x; y\nSELECT 2 # z;\n; SELECT `a;b` FROM t");
  assert.deepStrictEqual(s.map(x => x.text), ["SELECT ';' AS a", "-- x; y\nSELECT 2 # z;", "SELECT `a;b` FROM t"]);
});
t("comment-only and empty parts are skipped", () => {
  assert.deepStrictEqual(statements("-- old;\n# older;\n;;SELECT 1;").map(x => x.text), ["SELECT 1"]);
  assert.strictEqual(statements("-- nothing here").length, 0);
});
t("block comments with ; don't split", () => {
  assert.strictEqual(statements("SELECT 1 /* a; b */ FROM t").length, 1);
});
t("cursor at end runs the last statement", () => {
  assert.strictEqual(at("SELECT 1;\nSELECT 2;\nSELECT 3|"), "SELECT 3");
  assert.strictEqual(at("SELECT 1;\nSELECT 2;|"), "SELECT 2");
  assert.strictEqual(at("SELECT 1;\nSELECT 2;\n\n|"), "SELECT 2");
});
t("cursor inside a statement runs that one", () => {
  assert.strictEqual(at("SELECT 1;\nSELECT |2;\nSELECT 3"), "SELECT 2");
  assert.strictEqual(at("SEL|ECT 1;\nSELECT 2"), "SELECT 1");
});
t("cursor on a commented-out line picks the statement before it", () => {
  assert.strictEqual(at("SELECT 1;\n-- SELECT |2;\n"), "SELECT 1");
});
t("cursor before everything picks the first", () => assert.strictEqual(at("|\n\nSELECT 1; SELECT 2"), "SELECT 1"));
t("ranges point at the statement text", () => {
  const sql = "  SELECT 1 ;  SELECT 2  ";
  for (const s of statements(sql)) assert.strictEqual(sql.slice(s.from, s.to), s.text);
});
t("toggle comment adds -- at common indent", () => {
  assert.deepStrictEqual(toggleComment(["  SELECT a", "    FROM t", ""]), ["  -- SELECT a", "  --   FROM t", ""]);
});
t("toggle comment removes -- and # when all lines are commented", () => {
  assert.deepStrictEqual(toggleComment(["-- SELECT a", "  # FROM t", "--x"]), ["SELECT a", "  FROM t", "x"]);
});
t("mixed lines get commented (not uncommented)", () => {
  assert.deepStrictEqual(toggleComment(["-- a", "b"]), ["-- -- a", "-- b"]);
});
const {lineBlocks} = require("../static/dash/sqltools.js");
const P = (line, ch) => ({line, ch});
t("cursor only -> its own line", () => assert.deepStrictEqual(lineBlocks([{from: P(3, 4), to: P(3, 4)}]), [[3, 3]]));
t("multi-line selection, either direction", () => {
  assert.deepStrictEqual(lineBlocks([{from: P(1, 2), to: P(4, 1)}]), [[1, 4]]);
  assert.deepStrictEqual(lineBlocks([{from: P(4, 1), to: P(1, 2)}]), [[1, 4]]);
});
t("selection ending at column 0 excludes that line", () => {
  assert.deepStrictEqual(lineBlocks([{from: P(1, 0), to: P(3, 0)}]), [[1, 2]]);
});
t("several cursors/selections merge when touching", () => {
  assert.deepStrictEqual(lineBlocks([{from: P(5, 0), to: P(5, 0)}, {from: P(1, 0), to: P(2, 3)}, {from: P(3, 1), to: P(3, 1)}]),
    [[1, 3], [5, 5]]);
});
t("toggle twice restores the original lines", () => {
  const lines = ["SELECT a,", "  b", "", "FROM t -- note"];
  assert.deepStrictEqual(toggleComment(toggleComment(lines)), lines);
});
console.log(`\n${n} passed`);
