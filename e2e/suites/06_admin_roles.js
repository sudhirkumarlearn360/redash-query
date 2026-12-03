// Admin panel via SSO: the Owner adds an Admin; an Admin can't give the Admin role; the audit log lists it.
module.exports = async ({BASE, as, check, shell}) => {
  const o = await as("e2e_admin");
  await o.goto(`${BASE}/admin/auth/user/add/`);
  const opts = await o.$$eval("#id_role option", os => os.map(x => x.value).filter(Boolean));
  check("Owner can give Admin, Approver, Analyst, Viewer", opts.join() === "admin,approver,analyst,viewer");
  await o.fill("#id_email", "e2e.newadmin@careers360.com");
  await o.selectOption("#id_role", "admin");
  await Promise.all([o.waitForLoadState(), o.click("input[name=_save]")]);
  check("new Admin created", shell("from django.contrib.auth.models import User; from dash import roles; "
        + "print(roles.role_of(User.objects.get(email='e2e.newadmin@careers360.com')))") === "admin");
  const l = await as("e2e_lead");
  await l.goto(`${BASE}/admin/auth/user/add/`);
  const lopts = await l.$$eval("#id_role option", os => os.map(x => x.value).filter(Boolean));
  check("an Admin can't give the Admin role", lopts.join() === "approver,analyst,viewer");
  await o.goto(`${BASE}/admin/dash/auditlog/`);
  const log = await o.textContent("#result_list");
  check("audit log records the new Admin", log.includes("user.role") && log.includes("e2e.admin@careers360.com"));
  check("audit log has no delete action", !(await o.$("select[name=action] option[value=delete_selected]")));
  await o.context().close();
  await l.context().close();
};
