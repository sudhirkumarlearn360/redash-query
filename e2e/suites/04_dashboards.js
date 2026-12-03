// Dashboard from the editor, widget loads (lazily), refresh, publish, a viewer sees it.
module.exports = async ({BASE, as, check}) => {
  const p = await as("e2e_analyst");
  await p.goto(`${BASE}/queries/?scope=mine`);
  await p.click("text=E2E status counts");
  await p.selectOption("#boardPick", "new");
  await p.fill("#newBoardName", "E2E board");
  await Promise.all([p.waitForLoadState(), p.click(".addboard button")]);
  await p.goto(`${BASE}/`);
  await Promise.all([p.waitForLoadState(), p.click("text=E2E board")]);
  const board = p.url().split("?")[0];
  await p.waitForSelector(".widget table, .widget canvas");
  check("widget loaded on the dashboard", true);
  await p.click(".widget .refresh");
  await p.waitForFunction(() => /updated/.test(document.querySelector(".widget .age").textContent));
  check("widget refresh shows 'updated …'", true);
  p.on("dialog", d => d.accept());
  await Promise.all([p.waitForLoadState(), p.click("button[name=published][value='1']")]);
  const v = await as("e2e_viewer");
  await v.goto(board);
  await v.waitForSelector(".widget table, .widget canvas");
  check("a viewer sees the published dashboard's widget", true);
  await v.context().close();
  await p.context().close();
};
