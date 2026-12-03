// Parameters ({{ }} bound safely), a second data source, and Stop for a running query.
module.exports = async ({BASE, as, check, shell, openEditor, runSql, setSql}) => {
  const p = await as("e2e_analyst");
  await openEditor(p);
  await setSql(p, "SELECT status, COUNT(*) AS n FROM queue_student WHERE status = {{ status }} GROUP BY status");
  await p.waitForSelector("#params:not([hidden]) #pv-status");
  check("parameter input appears for {{ status }}", true);
  await p.fill("#pv-status", "waiting");
  await p.click("#run");
  await p.waitForSelector("#out table");
  const cells = await p.$$eval("#out tbody td:first-child", tds => tds.map(t => t.textContent));
  check("the value filters the result", cells.length === 1 && cells[0] === "waiting");
  await p.fill("#pv-status", "x' OR 1=1 --");
  await runSql(p, "SELECT status, COUNT(*) AS n FROM queue_student WHERE status = {{ status }} GROUP BY status");
  check("an injection attempt is just a value (no rows)", /0 rows/.test(await p.textContent("#out")));

  // the author turns it into a dropdown with a default, saves, and a viewer gets the dropdown
  await p.click("#params details summary");
  await p.selectOption("#params select[data-k=type]", "dropdown");
  await p.fill("#params textarea[data-k=options]", "waiting\ndone");
  await p.dispatchEvent("#params textarea[data-k=options]", "change");
  await p.fill("#params input[data-k=default]", "done");
  await p.fill("#id_name", "E2E by status");
  await Promise.all([p.waitForURL(/\/query\/\d+\/$/), p.click("#qform button[type=submit]")]);
  const url = p.url();
  const saved = JSON.parse(shell("from dash.models import Query; import json; print(json.dumps(Query.objects.get(name='E2E by status').params))"));
  check("parameter definition is saved", saved[0].type === "dropdown" && saved[0].default === "done");
  const v = await as("e2e_viewer");
  await v.goto(url);
  await v.waitForSelector("#pv-status");
  await v.selectOption("#pv-status", "waiting");
  await v.click("#run");
  await v.waitForSelector("#out table");
  check("a viewer picks a value and runs the saved query", (await v.textContent("#out tbody td")) === "waiting");
  await v.context().close();

  // date range with a preset
  await openEditor(p);
  await setSql(p, "SELECT COUNT(*) AS n FROM dummy_100k WHERE created_at >= {{ period.start }} AND created_at < {{ period.end }} + INTERVAL 1 DAY");
  await p.waitForSelector("#pv-period");
  await p.selectOption("#pv-period", "last_30_days");
  await p.click("#run");
  await p.waitForSelector("#out table");
  check("date range preset runs", /^\d+$/.test((await p.textContent("#out tbody td")).trim()));
  await p.context().close();

  // a second data source (the same local MySQL, added in the admin)
  const o = await as("e2e_admin");
  await o.goto(`${BASE}/admin/dash/datasource/add/`);
  await o.fill("#id_name", "Local copy"); await o.fill("#id_host", "127.0.0.1"); await o.fill("#id_user", "root");
  await Promise.all([o.waitForLoadState(), o.click("input[name=_save]")]);
  check("data source added in the admin", (await o.textContent("#result_list")).includes("Local copy"));
  await o.goto(`${BASE}/query/new/`);
  await o.waitForSelector("#sourceRow:not([hidden])");
  await o.selectOption("#source", {label: "Local copy"});
  await o.waitForFunction(() => [...document.querySelectorAll("#db option")].some(x => x.value === "counselqueue"));
  await o.selectOption("#db", "counselqueue");
  await o.waitForSelector("#tables .tbl");
  await runSql(o, "SELECT COUNT(*) AS n FROM queue_student");
  const loc = shell("from dash.models import QueryRun; print(QueryRun.objects.order_by('-id').first().database)");
  check("the run used the chosen source (location " + loc + ")", /^s\d+::counselqueue$/.test(loc));

  // Stop: an approver runs a slow heavy query anyway, then stops it
  await o.selectOption("#source", {label: "Default"});
  await o.waitForFunction(() => [...document.querySelectorAll("#db option")].some(x => x.value === "counselqueue"));
  await o.selectOption("#db", "counselqueue");
  await setSql(o, "SELECT a.id, COUNT(b.id) AS n FROM dummy_100k a JOIN dummy_100k b ON b.created_at BETWEEN a.created_at AND a.created_at + INTERVAL 1 MINUTE AND b.id <> a.id GROUP BY a.id ORDER BY n DESC LIMIT 20");
  await o.click("#run");
  await o.waitForSelector("#runAnyway");
  await o.click("#runAnyway");
  await o.waitForSelector("#stop:not([hidden])");
  await o.waitForTimeout(1500);
  const t0 = Date.now();
  await o.click("#stop");
  await o.waitForFunction(() => /cancelled/i.test(document.getElementById("out").textContent), null, {timeout: 20000});
  check(`Stop cancels the running query (${Date.now() - t0} ms)`, Date.now() - t0 < 15000);
  check("Run is usable again after stopping", await o.isEnabled("#run") && await o.isHidden("#stop"));
  await o.context().close();
};
