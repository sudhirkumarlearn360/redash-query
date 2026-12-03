// Lucide icons everywhere (no emoji left), icons render, every button/link has a name, keyboard sorting.
module.exports = async ({BASE, as, check, sample, openEditor, runSql}) => {
  const p = await as("e2e_admin");
  const {query: qid, board: bid} = sample();
  const EMOJI = /[ℹ←-⇿⌀-⏿☀-➿⬀-⯿\u{1F000}-\u{1FAFF}＋▲-◀⠀-⣿]/u;
  const problems = [];
  for (const path of ["/", "/queries/", "/query/new/", `/query/${qid}/`, `/dashboards/${bid}/`, `/dashboards/${bid}/?edit=1`,
                      "/history/", "/history/downloads/", "/approvals/"]) {
    await p.goto(BASE + path);
    await p.waitForLoadState("networkidle");
    const found = await p.evaluate(src => {
      const re = new RegExp(src, "u"), out = [];
      const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      while (walk.nextNode()) {
        const n = walk.currentNode;
        if (n.parentElement.closest("script,style,.CodeMirror,kbd,#keys,th")) continue;   // ⌘ key hints / sort arrows are fine
        if (re.test(n.textContent)) out.push(n.textContent.trim().slice(0, 40));
      }
      const unnamed = [...document.querySelectorAll("button, a[href], summary")].filter(el => {
        if (el.closest("[hidden]") || !el.getClientRects().length) return false;
        return !(el.getAttribute("aria-label") || el.title || el.textContent.trim());
      }).map(el => el.outerHTML.slice(0, 60));
      const icons = [...document.querySelectorAll("svg.ic")].filter(s => s.getClientRects().length);
      const broken = icons.filter(s => { const r = s.getBoundingClientRect(); return r.width < 8 || r.height < 8; }).length;
      return {emoji: out, unnamed, icons: icons.length, broken};
    }, EMOJI.source);
    if (found.emoji.length) problems.push(`${path}: emoji ${JSON.stringify(found.emoji)}`);
    if (found.unnamed.length) problems.push(`${path}: unnamed ${JSON.stringify(found.unnamed)}`);
    if (found.broken) problems.push(`${path}: ${found.broken} icons with no size`);
    if (!found.icons) problems.push(`${path}: no icons at all`);
  }
  check("every page uses Lucide icons, no emoji, every control named: " + problems.join(" | "), problems.length === 0);
  const sprite = await p.evaluate(async () => (await fetch(document.querySelector("meta[name=icons]").content)).status);
  check("icon sprite is served", sprite === 200);
  await p.click("#themeBtn");
  check("theme button shows an icon and a label", (await p.$$("#themeBtn svg.ic")).length === 1 && /Light|Dark|Auto/.test(await p.textContent("#themeBtn")));

  await openEditor(p);
  await runSql(p, "SELECT id FROM dummy_100k ORDER BY id LIMIT 30");
  await p.focus("#out th[data-c='0']");
  await p.keyboard.press("Enter");
  await p.keyboard.press("Enter");
  check("table headers sort with the keyboard", (await p.textContent("#out tbody tr:first-child td")) === "30"
        && (await p.getAttribute("#out th[data-c='0']", "aria-sort")) === "descending");
  await p.context().close();
};
