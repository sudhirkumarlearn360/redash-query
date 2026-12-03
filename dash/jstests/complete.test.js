// Run: node dash/jstests/complete.test.js
const assert = require("assert");
const {suggest} = require("../static/dash/complete.js");
const schema = {
  queue_student: ["id", "token", "status", "name", "created_at", "created_by"],
  queue_note: ["id", "student_id", "text", "created"],
  centres_centre: ["id", "name"],
};
const at = (q) => { const i = q.indexOf("|"); const full = q.replace("|", ""); return suggest(q.slice(0, i), full, schema); };
const texts = r => r.items.map(i => i.text);
let n = 0; const t = (name, fn) => { fn(); n++; console.log("ok -", name); };

t("GROUP BY cre -> columns of used table", () => {
  const r = at("SELECT status, COUNT(*) AS total FROM queue_student GROUP BY cre|");
  assert.deepStrictEqual(texts(r).slice(0, 2), ["created_at", "created_by"]);
});
t("after FROM -> tables", () => {
  const r = at("SELECT * FROM qu|");
  assert.deepStrictEqual(texts(r), ["queue_note", "queue_student"]);
  assert.ok(r.items.every(i => i.kind === "tbl"));
});
t("after FROM with space, no word -> all tables", () => {
  assert.strictEqual(at("select * from |").items.length, 3);
});
t("after JOIN -> tables", () => assert.ok(texts(at("SELECT * FROM queue_student s JOIN |")).includes("queue_note")));
t("alias dot -> that table's columns", () => {
  const r = at("SELECT n.|  FROM queue_student s JOIN queue_note n ON n.student_id = s.id");
  assert.deepStrictEqual(texts(r).sort(), ["created", "id", "student_id", "text"]);
});
t("SELECT list before FROM written -> uses FROM later in query", () => {
  assert.ok(texts(at("SELECT sta| FROM queue_student")).includes("status"));
});
t("SELECT with no table yet -> all matching columns (2+ chars)", () => {
  const r = at("SELECT stu|");
  assert.ok(texts(r).includes("student_id"));
});
t("after table in FROM -> clause keywords", () => {
  const r = at("SELECT * FROM queue_student |");
  ["WHERE", "GROUP BY", "ORDER BY", "LIMIT", "JOIN"].forEach(k => assert.ok(texts(r).includes(k), k));
});
t("lowercase typing -> lowercase keywords", () => {
  assert.ok(texts(at("select * from queue_student wh|")).includes("where"));
});
t("after column in WHERE -> operators", () => {
  const r = at("SELECT * FROM queue_student WHERE status |");
  ["AND", "IS NULL", "LIKE"].forEach(k => assert.ok(texts(r).includes(k), k));
});
t("ORDER BY col -> ASC/DESC", () => {
  const r = at("SELECT * FROM queue_student ORDER BY id |");
  assert.ok(texts(r).includes("DESC"));
});
t("functions offered with cursor inside ()", () => {
  const f = at("SELECT COU| FROM queue_student").items.find(i => i.kind === "fn");
  assert.strictEqual(f.text, "COUNT()"); assert.strictEqual(f.cursorBack, 1);
  assert.strictEqual(at("select cou| from queue_student").items.find(i => i.kind === "fn").text, "count()");
});
t("no suggestions after AS / LIMIT / inside string", () => {
  assert.strictEqual(at("SELECT COUNT(*) AS |").items.length, 0);
  assert.strictEqual(at("SELECT * FROM queue_student LIMIT |").items.length, 0);
  assert.strictEqual(at("SELECT * FROM queue_student WHERE name = 'cre|").items.length, 0);
});
t("complete word alone -> no popup", () => {
  assert.strictEqual(at("SELECT * FROM queue_student WHERE status|").items.length, 0);
});
t("db.table in FROM is understood", () => {
  assert.ok(texts(at("SELECT tok| FROM counselqueue.queue_student")).includes("token"));
});
t("start of query -> statement keywords", () => assert.ok(texts(at("sel|")).includes("select")));
console.log(`\n${n} passed`);
