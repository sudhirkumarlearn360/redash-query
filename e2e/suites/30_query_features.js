// Format SQL, snippets (Tab), tags, favorites, version history + restore, fork, archive/restore, Ctrl+K search.
module.exports = async ({BASE, as, check, openEditor, setSql, shell}) => {
  const p = await as("e2e_analyst");
  const names = page => page.$$eval("table.list td a b", bs => bs.map(x => x.textContent.trim()));
  const cmValue = () => p.evaluate(() => document.querySelector(".CodeMirror").CodeMirror.getValue());

  // snippets
  await p.goto(`${BASE}/snippets/`);
  await p.fill("#id_trigger", "e2e_recent");
  await p.fill("#id_description", "last 7 days");
  await p.fill("#id_sql", "created_at >= CURDATE() - INTERVAL 7 DAY");
  await Promise.all([p.waitForLoadState(), p.click("form button:has-text('Save snippet')")]);
  check("snippet saved", (await p.textContent("main")).includes("e2e_recent"));

  await openEditor(p);
  await setSql(p, "select id ,dummy_status from dummy_100k where e2e_recent");
  await p.waitForFunction(() => document.querySelectorAll("#snipList button").length > 0);
  await p.keyboard.press("Tab");
  check("Tab expands a snippet name", (await cmValue()).includes("CURDATE() - INTERVAL 7 DAY"));
  await p.click("#formatBtn");
  await p.waitForFunction(() => /^SELECT/.test(document.querySelector(".CodeMirror").CodeMirror.getValue()));
  check("Format SQL upper-cases and re-indents", /^SELECT id,\s*\n\s*dummy_status\s*\nFROM dummy_100k\s*\nWHERE/.test(await cmValue()));

  // save with tags, star it, edit -> version 2, restore version 1
  await setSql(p, "SELECT COUNT(*) AS n FROM queue_student");
  await p.fill("#id_name", "E2E versioned");
  await p.fill("#id_tags", "funnel, Weekly");
  await Promise.all([p.waitForURL(/\/query\/\d+\/$/), p.click("#qform button[type=submit]")]);
  const url = p.url(), id = url.match(/query\/(\d+)/)[1];
  check("tags shown on the query", (await p.textContent(".qtools")).includes("funnel") && (await p.textContent(".qtools")).includes("weekly"));
  await p.click(".qtools button.fav");
  await p.waitForFunction(() => document.querySelector(".qtools button.fav").classList.contains("on"));
  check("star marks it a favorite", (await p.getAttribute(".qtools button.fav", "aria-pressed")) === "true");
  await setSql(p, "SELECT status, COUNT(*) AS n FROM queue_student GROUP BY status");
  await Promise.all([p.waitForURL(url), p.click("#qform button[type=submit]")]);
  check("saving a change makes version 2", (await p.textContent(".qtools")).includes("Version 2"));
  await p.click(".qtools a:has-text('Version 2')");
  await p.waitForSelector("#diff");
  check("version page shows the SQL difference", (await p.$$("#diff .add")).length > 0 && (await p.$$("#diff .del")).length > 0);
  p.on("dialog", d => d.accept());
  await p.selectOption("select[name=b]", "1");
  await Promise.all([p.waitForLoadState(), p.click("button:has-text('Compare')")]);
  await Promise.all([p.waitForURL(url), p.click("button:has-text('Restore v1')")]);
  check("restoring version 1 brings its SQL back as version 3",
        (await cmValue()) === "SELECT COUNT(*) AS n FROM queue_student" && (await p.textContent(".qtools")).includes("Version 3"));

  // favorites and tag filters on the list
  await p.goto(`${BASE}/queries/?scope=fav`);
  check("Favorites tab lists it", (await p.textContent("main")).includes("E2E versioned"));
  await p.goto(`${BASE}/queries/?tag=funnel`);
  check("tag filter lists it", (await p.textContent("main")).includes("E2E versioned"));

  // fork by someone else
  const b = await as("e2e_analyst2");
  await b.goto(url);
  await Promise.all([b.waitForURL(u => !u.toString().endsWith(`/query/${id}/`)), b.click(".qtools button:has-text('Fork')")]);
  check("fork opens 'Copy of …' owned by the forker", (await b.inputValue("#id_name")) === "Copy of E2E versioned"
        && shell(`from dash.models import Query; print(Query.objects.get(name="Copy of E2E versioned").owner.username)`) === "e2e_analyst2");
  await b.context().close();

  // archive and restore
  await p.goto(url);
  await Promise.all([p.waitForURL(/\/queries\/$/), p.click("button:has-text('Archive')")]);
  check("archived: gone from the list", !(await names(p)).includes("E2E versioned"));
  await p.goto(`${BASE}/queries/?scope=archived`);
  check("Archived tab lists it", (await names(p)).includes("E2E versioned"));
  await p.goto(url);
  check("archived query says so", await p.isVisible("#archivedNote"));
  await Promise.all([p.waitForURL(url), p.click(".qtools button:has-text('Restore')")]);
  check("restored", !(await p.$("#archivedNote")));

  // Ctrl/Cmd+K search
  await p.goto(`${BASE}/`);
  await p.keyboard.press("Control+k");
  await p.waitForSelector("#palInput");
  await p.fill("#palInput", "E2E versioned");
  await p.waitForSelector(".palitem");
  check("search finds the query", (await p.textContent("#palList")).includes("E2E versioned"));
  await Promise.all([p.waitForURL(url), p.keyboard.press("Enter")]);
  check("Enter opens it", p.url() === url);
  await p.context().close();
};
