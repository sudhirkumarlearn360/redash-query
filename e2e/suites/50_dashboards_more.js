// More chart types, group by, pivot, text boxes, dashboard filters (shareable URL), embed in another site.
const http = require("http");
module.exports = async ({BASE, as, check, shell, openEditor, setSql}) => {
  const p = await as("e2e_analyst");
  const save = async (name, sql, chart, x, y, group) => {
    await openEditor(p);
    await setSql(p, sql);
    await p.fill("#id_name", name);
    await p.selectOption("#id_chart", chart);
    await p.fill("#id_x_col", x); await p.fill("#id_y_col", y); await p.fill("#id_group_col", group || "");
    if (sql.includes("{{ status }}")) {              // the status parameter: a dropdown with a default
      await p.waitForSelector("#pv-status");
      await p.click("#params details summary");
      await p.selectOption("#params select[data-k=type]", "dropdown");
      await p.fill("#params textarea[data-k=options]", "waiting\ndone\nno_show");
      await p.dispatchEvent("#params textarea[data-k=options]", "change");
      await p.fill("#params input[data-k=default]", "waiting");
    }
    await Promise.all([p.waitForURL(/\/query\/\d+\/$/), p.click("#qform button[type=submit]")]);
    return p.url().match(/query\/(\d+)/)[1];
  };
  const filtered = await save("E2E filtered", "SELECT status, COUNT(*) AS n FROM queue_student WHERE status = {{ status }} GROUP BY status",
                              "table", "status", "n");
  const stacked = await save("E2E stacked", "SELECT dummy_status AS s, COUNT(*) AS n, SUM(id) / 1000 AS total FROM dummy_100k GROUP BY dummy_status",
                             "stacked", "s", "n, total");
  const piv = await save("E2E pivot", "SELECT status, IF(id % 2 = 0, 'even', 'odd') AS parity, COUNT(*) AS n FROM queue_student GROUP BY status, parity",
                         "pivot", "status", "n", "parity");

  // one dashboard with the three widgets + a text box
  await p.goto(`${BASE}/`);
  await p.fill("form.newboard input[name=name]", "E2E more");
  await Promise.all([p.waitForURL(/\/dashboards\/\d+\//), p.click("form.newboard button")]);
  const board = p.url().split("?")[0].replace(/\/$/, "").split("/").pop();
  await p.goto(`${BASE}/dashboards/${board}/?edit=1`);
  for (const id of [filtered, stacked, piv]) {
    await p.selectOption(".editbar select[name=query]", id);
    await Promise.all([p.waitForLoadState(), p.click(".editbar button:has-text('Add widget')")]);
  }
  await p.click(".editbar summary:has-text('Add a text box')");
  await p.fill("#newText", "## About\nCounts are **live**. <script>window.hacked=1</script>");
  await Promise.all([p.waitForLoadState(), p.click("button:has-text('Add text box')")]);
  check("text box shows Markdown, without the script", (await p.textContent(".textw .md h2")) === "About"
        && !(await p.evaluate(() => window.hacked)));
  // turn the status parameter into a dashboard filter
  await p.check("input[name=filter_status]");
  await p.fill("input[name=filter_label_status]", "Status");
  await Promise.all([p.waitForLoadState(), p.click("button:has-text('Save settings')")]);
  await p.goto(`${BASE}/dashboards/${board}/`);
  p.on("dialog", d => d.accept());
  await p.waitForSelector("#filterBar");
  check("filter bar shows the Status filter", (await p.textContent("#filterBar")).includes("Status"));
  await p.waitForFunction(() => document.querySelectorAll(".widget canvas, .widget table").length >= 3);
  const datasets = await p.evaluate(() => {
    const c = [...document.querySelectorAll(".widget canvas")][0];
    return c ? Chart.getChart(c).data.datasets.length : 0;
  });
  check("stacked bar draws one series per Y column", datasets === 2);
  check("pivot table has a Total row and the group columns", await p.evaluate(() => {
    const t = [...document.querySelectorAll(".widget table")].find(x => /parity|even|odd/.test(x.textContent) || /Total/.test(x.textContent));
    return !!t && /Total/.test(t.textContent) && /even/.test(t.textContent) && /odd/.test(t.textContent);
  }));
  const cellFor = () => p.evaluate(id => {
    const w = [...document.querySelectorAll(".widget")].find(x => x.querySelector(`.out[data-url$="/api/query/${id}/"]`));
    return w ? (w.querySelector("tbody td") || {}).textContent : null;
  }, filtered);
  check("filtered widget uses the parameter's default (waiting)", (await cellFor()) === "waiting");
  await p.selectOption("#fv-status", "done");
  await p.click("#filterBar button");
  await p.waitForFunction(id => {
    const w = [...document.querySelectorAll(".widget")].find(x => x.querySelector(`.out[data-url$="/api/query/${id}/"]`));
    return w && (w.querySelector("tbody td") || {}).textContent === "done";
  }, filtered);
  check("changing the filter reloads the widget", true);
  check("the filter is in the URL (shareable)", decodeURIComponent(p.url()).includes('"status":"done"'));
  const v = await as("e2e_viewer");
  await v.goto(p.url());
  // the viewer can't see the draft dashboard: publish first
  await p.goto(`${BASE}/dashboards/${board}/?edit=1`);
  await Promise.all([p.waitForLoadState(), p.click("button[name=published][value='1']")]);
  await v.goto(`${BASE}/dashboards/${board}/?f=${encodeURIComponent(JSON.stringify({status: "done"}))}`);
  await v.waitForFunction(id => {
    const w = [...document.querySelectorAll(".widget")].find(x => x.querySelector(`.out[data-url$="/api/query/${id}/"]`));
    return w && (w.querySelector("tbody td") || {}).textContent === "done";
  }, filtered);
  check("a shared filtered link opens with the same filter", (await v.inputValue("#fv-status")) === "done");

  // embed: a page on another origin frames one widget
  const wid = shell(`from dash.models import Widget; print(Widget.objects.get(query_id=${stacked}).pk)`);
  const port = +new URL(BASE).port + 1;
  const host = http.createServer((req, res) => {
    res.writeHead(200, {"Content-Type": "text/html"});
    res.end(`<!doctype html><h1>Intranet</h1><iframe id="f" src="${BASE}/embed/w/${wid}/" width="600" height="400"></iframe>`);
  }).listen(port, "127.0.0.1");
  try {
    await v.goto(`http://127.0.0.1:${port}/`);
    const frame = await (await v.waitForSelector("#f")).contentFrame();
    await frame.waitForSelector("#out canvas", {timeout: 30000});
    check("the widget renders inside another site's iframe (signed-in viewer)", true);
    check("embed page has no app navigation", !(await frame.$("nav")));
  } finally {
    host.close();
  }
  await v.context().close();
  await p.context().close();
};
