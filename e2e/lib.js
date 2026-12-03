// Shared helpers for the browser tests. Each run gets its OWN new folder e2e/artifacts/run-<time>/ with a
// fresh database file, cache folder, downloads and failure screenshots, so your real data, audit log and
// running dev server are never touched. Old run folders can be deleted by hand whenever you like.
const {chromium} = require("playwright-core");
const {execFileSync, spawn} = require("child_process");
const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
const ART = path.join(__dirname, "artifacts", "run-" + new Date().toISOString().replace(/[:.]/g, "-"));
const PY = path.join(ROOT, ".venv", "bin", "python");
const PORT = +(process.env.E2E_PORT || 8002);
const BASE = `http://127.0.0.1:${PORT}`;
const ENV = {
  ...process.env, ENVIRONMENT: "development", DEBUG: "1",
  APP_DB_FILE: path.join(ART, "e2e.sqlite3"), CACHE_DIR: path.join(ART, "cache"), REDIS_URL: "",
  APP_DB_NAME: "", APP_DB_USER: "", SITE_URL: BASE, HEALTH_WARN_ROWS: "1000000", HEALTH_DANGER_ROWS: "20000000",
  APPROVAL_LEVEL: "slow", DOWNLOAD_RATE_PER_HOUR: "1000", AI_DAILY_LIMIT: "50",
  EMBED_ALLOWED_ORIGINS: `http://127.0.0.1:${PORT + 1}`,              // the embed suite's host page
};

const manage = (args, input) => execFileSync(PY, ["manage.py", ...args], {cwd: ROOT, env: ENV, input,
  stdio: ["pipe", "pipe", "pipe"]}).toString().trim();
const shell = code => manage(["shell", "-c", code]).split("\n").filter(l => !/objects imported automatically/.test(l)).pop() || "";

function freshDatabase() {
  fs.mkdirSync(path.join(ART, "cache"), {recursive: true});      // a new, empty folder for this run
  manage(["migrate", "--noinput"]);
  manage(["shell"], fs.readFileSync(path.join(__dirname, "seed.py")));
}

let server;
async function startServer() {
  server = spawn(PY, ["manage.py", "runserver", `127.0.0.1:${PORT}`, "--noreload"], {cwd: ROOT, env: ENV, stdio: "ignore"});
  for (let i = 0; i < 60; i++) {
    try { const r = await fetch(`${BASE}/healthz`); if (r.ok) return; } catch (e) {}
    await new Promise(r => setTimeout(r, 250));
  }
  throw new Error("test server did not start");
}
function stopServer() { if (server) server.kill(); }

let browser;
const errors = [];
// bypassCSP: Playwright's waitForFunction helper uses eval, which our CSP blocks. The CSP itself is
// tested with real enforcement in suites/90_csp.js.
async function newPage(scheme = "light", {enforceCsp = false} = {}) {
  browser = browser || await chromium.launch({channel: "chrome", headless: !process.env.HEADED});
  const ctx = await browser.newContext({colorScheme: scheme, acceptDownloads: true, bypassCSP: !enforceCsp,
                                        viewport: {width: 1300, height: 950}});
  const page = await ctx.newPage();
  page.on("pageerror", e => errors.push(`${page.url()}: ${e}`));
  current.page = page;
  return page;
}
const current = {page: null};

const email = user => user.replace("e2e_", "e2e.") + "@careers360.com";
async function login(page, user) {
  const url = manage(["sso_login_link", email(user)]).replace(/^http:\/\/[^/]+/, BASE);
  await page.goto(url);
  await Promise.all([page.waitForURL(u => new URL(u).pathname === "/"), page.click("#useLink")]);
  return page;
}
async function as(user, scheme) { return login(await newPage(scheme), user); }

const passed = [];
function check(name, cond) { assert.ok(cond, name); passed.push(name); }

async function setSql(page, sql) {
  await page.evaluate(q => { const cm = document.querySelector(".CodeMirror").CodeMirror; cm.setValue(q); cm.focus(); cm.setCursor(cm.lastLine(), 999); }, sql);
}
async function openEditor(page, db = "counselqueue") {
  await page.goto(`${BASE}/query/new/`);
  await page.evaluate(() => { try { localStorage.setItem("sd-limit", "0"); } catch (e) {} });
  await page.reload();
  await page.selectOption("#db", db);
  await page.waitForSelector("#tables .tbl");
}
async function runSql(page, sql) {
  await setSql(page, sql);
  await page.evaluate(() => { document.getElementById("out").innerHTML = ""; });
  await page.click("#run");
  await page.waitForFunction(() => {
    const t = document.getElementById("out").textContent;
    return t && !/Running…/.test(t);
  }, null, {timeout: 60000});
}

// A saved light query on a published dashboard (created once, so any suite can run on its own).
function sample() {
  const out = shell(`
from django.contrib.auth.models import User
from dash.models import Query, Dashboard, Widget
owner = User.objects.get(username="e2e_analyst")
q, _ = Query.objects.get_or_create(name="E2E sample", defaults={"owner": owner, "database": "counselqueue",
    "sql": "SELECT status, COUNT(*) AS n FROM queue_student GROUP BY status", "chart": "bar", "x_col": "status", "y_col": "n"})
b, _ = Dashboard.objects.get_or_create(name="E2E sample board", defaults={"owner": owner, "published": True})
Widget.objects.get_or_create(dashboard=b, query=q, defaults={"width": 3})
print(q.pk, b.pk)`);
  const [query, board] = out.split(" ").map(Number);
  return {query, board};
}

module.exports = {sample, ROOT, ART, BASE, ENV, manage, shell, freshDatabase, startServer, stopServer, newPage, login, as,
                  check, passed, errors, current, setSql, openEditor, runSql, email, closeBrowser: () => browser && browser.close()};
