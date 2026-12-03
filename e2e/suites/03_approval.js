// Heavy query: the analyst is blocked, saves + requests approval, an approver approves, then it runs.
module.exports = async ({BASE, as, check, openEditor, runSql}) => {
  const heavy = "SELECT COUNT(*) AS pairs FROM dummy_100k a JOIN dummy_100k b ON a.dummy_status = b.dummy_status WHERE a.id <= 100";
  const p = await as("e2e_analyst");
  await openEditor(p);
  await runSql(p, heavy);
  check("heavy query is not run for an analyst", (await p.textContent("#health")).includes("needs an approver"));
  await p.fill("#id_name", "E2E heavy");
  await Promise.all([p.waitForURL(/\/query\/\d+\/$/), p.click("#gateSave")]);
  const url = p.url();
  await p.click("#run");
  await p.waitForSelector("#gateRequest");
  await Promise.all([p.waitForLoadState(), p.click("#gateRequest")]);
  check("approval requested from the gate panel", (await p.textContent("body")).includes("Approval requested"));
  const a = await as("e2e_approver");
  await a.goto(`${BASE}/approvals/`);
  check("approver sees the pending query", (await a.textContent("main")).includes("E2E heavy"));
  a.on("dialog", d => d.accept());
  await Promise.all([a.waitForLoadState(), a.click("button[name=action][value=approve]")]);
  check("approved", (await a.textContent("body")).includes("approved"));
  await p.goto(url);
  await p.click("#run");
  await p.waitForSelector("#out table", {timeout: 60000});
  check("the approved heavy query now runs", (await p.textContent("#out")).includes("pairs"));
  await a.context().close();
  await p.context().close();
};
