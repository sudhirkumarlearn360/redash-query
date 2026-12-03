// Every main page with the Content Security Policy ENFORCED: no violations (inline handlers, eval, CDN).
module.exports = async ({BASE, newPage, login, check, shell}) => {
  const p = await newPage("light", {enforceCsp: true});
  const violations = [];
  p.on("console", m => { if (/Content Security Policy|Refused to/i.test(m.text())) violations.push(`${p.url()}: ${m.text()}`); });
  await login(p, "e2e_admin");
  const qid = shell("from dash.models import Query; print(Query.objects.order_by('id').first().pk)");
  const bid = shell("from dash.models import Dashboard; print(Dashboard.objects.order_by('id').first().pk)");
  for (const path of ["/", "/queries/", "/query/new/", `/query/${qid}/`, `/dashboards/${bid}/`, `/dashboards/${bid}/?edit=1`,
                      "/history/", "/history/downloads/", "/approvals/", "/admin/", "/admin/auth/user/"]) {
    await p.goto(BASE + path);
    await p.waitForLoadState("networkidle");
  }
  await p.goto(`${BASE}/query/${qid}/`);
  await p.click("#run");
  await p.waitForSelector("#out table, #out canvas, #out .err", {timeout: 60000});
  check("no CSP violations on any page: " + violations.join(" | "), violations.length === 0);
  await p.context().close();
};
