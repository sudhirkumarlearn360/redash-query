// Editor: run, paging, sorting, limit box, too-large hint, health check (incl. errors), read-only viewer.
module.exports = async ({as, check, openEditor, runSql, setSql}) => {
  const p = await as("e2e_analyst", "dark");
  await openEditor(p);
  check("Limit box is off by default", !(await p.isChecked("#limitRows")));
  await runSql(p, "SELECT id, dummy_token FROM dummy_100k ORDER BY id LIMIT 300");
  check("25 rows on page 1, footer counts 300", (await p.$$("#out tbody tr")).length === 25
        && (await p.textContent("#out .pager2")).includes("of 300 rows"));
  await p.click("#out th[data-c='0']");
  await p.click("#out th[data-c='0']");
  check("sorting is numeric (300 first when descending)", (await p.textContent("#out tbody tr:first-child td")) === "300");
  await p.selectOption("#out .psize", "100");
  check("page size 100", (await p.$$("#out tbody tr")).length === 100);

  await runSql(p, "SELECT * FROM dummy_100k");
  check("over-cap result: a hint, nothing cut off", (await p.textContent("#out")).includes("Nothing was cut off"));
  await p.click(".tl-limit");
  await p.waitForFunction(() => /of 1,000 rows/.test(document.getElementById("out").textContent));
  check("'Run with Limit' ticks the box", await p.isChecked("#limitRows"));
  await p.uncheck("#limitRows");

  const checked = () => p.waitForFunction(() => !/Checking/.test(document.getElementById("health").textContent));
  await setSql(p, "SELECT id FROM dummy_100k WHERE id < 50");
  await p.click("#check");
  await checked();
  check("Check health shows a verdict", !(await p.isHidden("#health"))
        && /Fast|Moderate|Slow|Will choke/.test(await p.textContent("#health")));
  await setSql(p, "SELECT nope FROM dummy_100k");
  await p.click("#check");
  await checked();
  check("Check health on bad SQL shows the reason (not hidden)", !(await p.isHidden("#health"))
        && /Can't check|Unknown column/i.test(await p.textContent("#health")));
  check("Check health button is usable again", await p.isEnabled("#check"));

  // a saved light query opened by a Viewer: read-only, no schema sidebar, Run works
  await setSql(p, "SELECT status, COUNT(*) AS n FROM queue_student GROUP BY status");
  await p.fill("#id_name", "E2E status counts");
  await Promise.all([p.waitForURL(/\/query\/\d+\/$/), p.click("#qform button[type=submit]")]);
  const url = p.url();
  const v = await as("e2e_viewer");
  await v.goto(url);
  check("viewer: no schema sidebar (no 'Analyst rights' error)", await v.isHidden("aside.side"));
  check("viewer: Run label is plain", /Run$/.test((await v.textContent("#run")).trim()));
  await v.click("#run");
  await v.waitForSelector("#out table");
  check("viewer can run the saved light query", (await v.$$("#out tbody tr")).length > 0);
  await v.keyboard.press("Meta+s");
  await v.keyboard.press("Control+s");
  await v.waitForTimeout(300);
  check("⌘S does nothing for a viewer", v.url() === url);
  await v.context().close();
  await p.context().close();
};
