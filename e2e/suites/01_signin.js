// Sign-in page, one-time link, names in the nav, logout, signed-out API.
module.exports = async ({BASE, newPage, check, manage, email}) => {
  for (const scheme of ["light", "dark"]) {
    const p = await newPage(scheme);
    await p.goto(`${BASE}/queries/`);
    check(`signed-out page redirects to sign-in (${scheme})`, p.url().startsWith(`${BASE}/login/?next=/queries/`));
    check(`sign-in page offers Google or the setup note (${scheme})`,
          (await p.isVisible("#googleBtn")) || (await p.isVisible("#notConfigured")));
    check(`app nav hidden when signed out (${scheme})`, !(await p.$("nav a[href='/queries/']")));
    await p.context().close();
  }
  const p = await newPage();
  const link = manage(["sso_login_link", email("e2e_analyst")]).replace(/^http:\/\/[^/]+/, BASE);
  await p.goto(link);
  check("link page asks before signing in", await p.isVisible("#useLink"));
  await Promise.all([p.waitForURL(u => new URL(u).pathname === "/"), p.click("#useLink")]);
  check("signed in: nav shows the person's name", (await p.textContent("#whoami")).trim() === "Ana E2E");
  const q = await newPage();
  await q.goto(link);
  check("a used link is refused", await q.isVisible("#linkInvalid"));
  const r = await q.evaluate(async () => (await fetch("/api/databases/")).status);
  check("API without sign-in answers 401", r === 401);
  await q.context().close();
  await Promise.all([p.waitForURL(/\/login\/\?signed_out=1/), p.click("nav form button")]);
  check("logout: 'still signed in to Google' note", (await p.textContent("#signedOutNote")).includes("still signed in to Google"));
  await p.context().close();
};
