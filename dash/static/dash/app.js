// Simple Dash shared scripts: theme, CSRF, signed-out banner, result table, charts, downloads.
// CSRF token read at request time: signing in again (in another tab) issues a new one.
Object.defineProperty(window, "CSRF", {get() {
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : ((document.querySelector("meta[name=csrf-token]") || {}).content || "");
}});
// Same for plain forms (Save, Publish…): use the current token when they're sent.
document.addEventListener("submit", e => {
  e.target.querySelectorAll("input[name=csrfmiddlewaretoken]").forEach(i => { i.value = CSRF; });
}, true);
// Signed out mid-work (session ended / access turned off): every API call returns 401 JSON.
(() => {
  const realFetch = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const r = await realFetch(...args);
    if (r.status === 401) r.clone().json().then(d => {
      if (d && d.code === "signed_out") {
        const b = document.getElementById("signedOut");
        if (b) { if (d.login) document.getElementById("signInAgain").href = d.login; b.hidden = false; }
      }
    }).catch(() => {});
    return r;
  };
})();
// ---- theme: Auto (OS) -> Light -> Dark
// Lucide line icon from the sprite (same markup as the {% icon %} template tag).
const ICON_SPRITE = (document.querySelector("meta[name=icons]") || {}).content || "";
function icon(name, label) {
  const a = label ? `role="img" aria-label="${String(label).replace(/"/g, "&quot;")}"` : 'aria-hidden="true"';
  return `<svg class="ic" ${a} focusable="false"><use href="${ICON_SPRITE}#i-${name}"></use></svg>`;
}
const THEMES = {auto: ["monitor", "Auto"], light: ["sun", "Light"], dark: ["moon", "Dark"]};
const themeLabel = t => { const [i, text] = THEMES[t] || THEMES.auto; return icon(i) + `<span>${text}</span>`; };
const cssVar = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
function chartColors() {
  if (!window.Chart) return;
  Chart.defaults.color = cssVar("--muted");
  Chart.defaults.borderColor = cssVar("--border");
  Object.values(Chart.instances).forEach(c => c.update("none"));
}
function setTheme(t) {
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else { delete document.documentElement.dataset.theme; t = "auto"; }
  try { localStorage.setItem("sd-theme", t); } catch (e) {}
  const b = document.getElementById("themeBtn"); if (b) b.innerHTML = themeLabel(t);
  chartColors();
}
(() => {
  let t = "auto"; try { t = localStorage.getItem("sd-theme") || "auto"; } catch (e) {}
  const b = document.getElementById("themeBtn");              // not on every page (e.g. embeds)
  if (b) {
    b.innerHTML = themeLabel(t);
    b.addEventListener("click", () => {
      const order = ["auto", "light", "dark"], cur = document.documentElement.dataset.theme || "auto";
      setTheme(order[(order.indexOf(cur) + 1) % 3]);
    });
  }
  const mq = window.matchMedia && matchMedia("(prefers-color-scheme: dark)");   // OS switch in Auto
  if (mq && mq.addEventListener) mq.addEventListener("change", chartColors);
  chartColors();
})();
function esc(s){return String(s ?? "").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
const LIM = JSON.parse((document.getElementById("sd-limits") || {}).textContent || '{"download": [], "limitRows": 1000, "hintRows": 10000}');
const nf = n => Number(n).toLocaleString();
const isNull = v => v === null || v === undefined;
function cellHtml(v) { return isNull(v) ? '<span class="null">NULL</span>' : esc(v); }
function asNum(v) {
  if (typeof v === "number") return v;
  if (typeof v === "string" && /^\s*-?\d+(\.\d+)?(e[+-]?\d+)?\s*$/i.test(v)) return Number(v);
  return NaN;
}
// Numbers (and numeric strings, incl. big integers sent as strings) sort numerically; text naturally.
function cmpVals(a, b) {
  if (typeof a === "string" && typeof b === "string" && /^-?\d{16,}$/.test(a) && /^-?\d{16,}$/.test(b)) {
    const x = BigInt(a), y = BigInt(b); return x < y ? -1 : x > y ? 1 : 0;
  }
  const x = asNum(a), y = asNum(b);
  if (!isNaN(x) && !isNaN(y)) return x - y;
  if (isNaN(x) !== isNaN(y)) return isNaN(x) ? 1 : -1;          // numbers before text
  return String(a).localeCompare(String(b), undefined, {numeric: true, sensitivity: "base"});
}
// Paged, sortable result table (like Redash). Only the visible page is in the DOM.
function renderTable(box, data, opts) {
  const cols = data.columns, rows = data.rows, sizes = [10, 25, 50, 100, 250];
  const st = {page: 0, size: opts.pageSize || 25, col: -1, dir: 1};
  let order = rows.map((_, i) => i);
  function sortNow() {
    order = rows.map((_, i) => i);
    if (st.col < 0) return;
    const c = st.col, d = st.dir;
    order.sort((i, j) => {
      const a = rows[i][c], b = rows[j][c];
      if (isNull(a) || isNull(b)) return isNull(a) === isNull(b) ? i - j : (isNull(a) ? 1 : -1);  // NULLs last
      return d * cmpVals(a, b) || i - j;                                                         // stable
    });
  }
  function pageButtons(cur, last) {
    const want = new Set([0, last, cur - 2, cur - 1, cur, cur + 1, cur + 2].filter(p => p >= 0 && p <= last));
    const list = [...want].sort((a, b) => a - b), out = [];
    list.forEach((p, k) => { if (k && p - list[k - 1] > 1) out.push('<span class="muted">…</span>');
      out.push(`<button type="button" data-p="${p}" class="${p === cur ? "on" : ""}">${p + 1}</button>`); });
    return out.join("");
  }
  function draw() {
    const total = order.length, last = Math.max(0, Math.ceil(total / st.size) - 1);
    st.page = Math.max(0, Math.min(st.page, last));
    const start = st.page * st.size, end = Math.min(start + st.size, total);
    let h = '<div class="tbl-wrap"><table class="result"><thead><tr>' + cols.map((c, i) =>
      `<th data-c="${i}" tabindex="0" aria-sort="${i === st.col ? (st.dir > 0 ? "ascending" : "descending") : "none"}" class="sort${i === st.col ? (st.dir > 0 ? " asc" : " desc") : ""}" title="Sort by ${esc(c)}">${esc(c)}</th>`
    ).join("") + "</tr></thead><tbody>";
    for (let k = start; k < end; k++) h += "<tr>" + rows[order[k]].map(v => "<td>" + cellHtml(v) + "</td>").join("") + "</tr>";
    h += "</tbody></table></div>";
    h += '<div class="pager2">' + (total
      ? `<span class="muted">${nf(start + 1)}–${nf(end)} of ${nf(total)} row${total === 1 ? "" : "s"}</span>`
      : '<span class="muted">0 rows</span>');
    if (last > 0) h += `<button type="button" data-p="0" title="First page"${st.page ? "" : " disabled"}>«</button>` +
      `<button type="button" data-p="${st.page - 1}" title="Previous"${st.page ? "" : " disabled"}>‹</button>` + pageButtons(st.page, last) +
      `<button type="button" data-p="${st.page + 1}" title="Next"${st.page < last ? "" : " disabled"}>›</button>` +
      `<button type="button" data-p="${last}" title="Last page"${st.page < last ? "" : " disabled"}>»</button>`;
    if (total > sizes[0]) h += `<label class="muted psz">Rows per page <select class="psize">${sizes.map(n =>
      `<option${n === st.size ? " selected" : ""}>${n}</option>`).join("")}</select></label>`;
    box.innerHTML = h + "</div>";
  }
  box.addEventListener("click", e => {
    const th = e.target.closest("th[data-c]");
    if (th) {
      const c = +th.dataset.c;
      if (st.col !== c) { st.col = c; st.dir = 1; } else if (st.dir === 1) st.dir = -1; else st.col = -1;
      const hadFocus = document.activeElement === th;
      sortNow(); st.page = 0; draw();
      if (hadFocus) { const again = box.querySelector(`th[data-c="${c}"]`); if (again) again.focus(); }   // keyboard users stay put
      return;
    }
    const b = e.target.closest("button[data-p]");
    if (b && !b.disabled) { st.page = +b.dataset.p; draw(); }
  });
  box.addEventListener("keydown", e => {            // sort with the keyboard too
    const th = e.target.closest("th[data-c]");
    if (th && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); th.click(); }
  });
  box.addEventListener("change", e => {
    if (!e.target.classList.contains("psize")) return;
    const first = st.page * st.size; st.size = +e.target.value; st.page = Math.floor(first / st.size); draw();
  });
  draw();
}
// ---- downloads: build on the server, fetch, check every byte arrived, then save.
function dlName(h) {
  let m = /filename\*=UTF-8''([^;]+)/i.exec(h || "");
  if (m) { try { return decodeURIComponent(m[1]); } catch (e) {} }
  m = /filename="?([^";]+)"?/i.exec(h || "");
  return m ? m[1] : "download";
}
let toastTimer;
function toast(msg, bad) {
  let t = document.getElementById("toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; t.setAttribute("role", "status"); document.body.appendChild(t); }
  t.textContent = msg; t.className = bad ? "bad" : ""; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, bad ? 9000 : 5000);
}
async function downloadFile(url, body, btn) {
  const label = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "Preparing…"; }
  toast("Preparing your download… large results can take a while.");
  try {
    const r = await fetch(url, {method: "POST", headers: {"X-CSRFToken": CSRF, "Content-Type": "application/json"},
                                body: JSON.stringify(body)});
    if (!r.ok) {
      let m = r.statusText || ("Error " + r.status);
      try { m = (await r.json()).error || m; } catch (e) {}
      toast(m, true); return;
    }
    const blob = await r.blob();                    // rejects if the connection breaks mid-way
    const want = +r.headers.get("Content-Length");
    if (want && blob.size !== want) throw new Error("incomplete");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = dlName(r.headers.get("Content-Disposition"));
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    const rows = r.headers.get("X-Row-Count");
    toast(`Downloaded ${a.download}${rows ? " · " + nf(rows) + " rows" : ""}`);
  } catch (e) {
    toast("The download failed partway, so nothing was saved. Try again.", true);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = label; }
  }
}
// Download menu. onPick(fmt, button) does the request. Empty when the user can't download.
function downloadMenu(holder, onPick) {
  if (!holder || !LIM.download.length) return;
  holder.innerHTML = '<details class="dl"><summary class="withic" title="Download every row">' + icon("download") + ' Download</summary><div class="dl-menu">' +
    LIM.download.map(([k, label]) => `<button type="button" data-fmt="${k}">${esc(label)}</button>`).join("") + "</div></details>";
  holder.onclick = e => {
    const b = e.target.closest("button[data-fmt]"); if (!b) return;
    onPick(b.dataset.fmt, b).finally(() => { const d = holder.querySelector("details"); if (d) d.open = false; });
  };
}
document.addEventListener("click", e => {             // close open menus when clicking elsewhere
  document.querySelectorAll("details.dl[open]").forEach(d => { if (!d.contains(e.target)) d.open = false; });
});
function tooLarge(el, data, opts) {
  el.innerHTML = `<div class="toolarge"><b>${esc(data.error)}</b>
    <div>Nothing was cut off. Choose how to continue:</div><ul>
    <li>Filter it (<code>WHERE</code>) or aggregate it (<code>GROUP BY</code>), so fewer rows come back.</li>
    <li>Add a <code>LIMIT</code>${opts.onLimit ? `, or <button type="button" class="tl-limit">Run with Limit ${nf(data.limit_rows || LIM.limitRows)}</button>` : ""}</li>
    ${opts.downloadHint || ""}</ul></div>`;
  const b = el.querySelector(".tl-limit"); if (b) b.onclick = opts.onLimit;
}
// Chart types: table, bar, stacked, hbar, line, area, scatter, pie, number, counter, pivot.
// y may list several columns ("a, b": one series each); opts.group splits into one series per value
// (and gives the pivot table its columns).
const CHART_TYPE = {bar: "bar", stacked: "bar", hbar: "bar", line: "line", area: "line", scatter: "scatter", pie: "pie"};
function render(el, data, chart, x, y, opts){
  opts = opts || {};
  // free the old chart before drawing again (refreshes would otherwise keep every chart in memory)
  if (window.Chart) el.querySelectorAll("canvas").forEach(c => { const old = Chart.getChart(c); if (old) old.destroy(); });
  el.innerHTML = "";
  if (data.code === "too_large") return tooLarge(el, data, opts);
  if (data.error){ el.innerHTML = '<div class="err">'+esc(data.error)+'</div>'; return; }
  const cols = data.columns || [], rows = data.rows || [];
  if (!cols.length) { el.innerHTML = '<div class="muted">Statement ran. It returned no rows.</div>'; return; }
  const xi = Math.max(cols.indexOf(x), 0);
  let yis = String(y || "").split(",").map(s => cols.indexOf(s.trim())).filter(i => i >= 0);
  if (!yis.length) yis = [cols.length > 1 ? 1 : 0];
  const yi = yis[0], gi = opts.group ? cols.indexOf(opts.group) : -1;
  const notes = [];
  if (data.limited) notes.push(`Showing the first ${nf(LIM.limitRows)} rows because “Limit” is on. Untick it to get every row.`);
  if (rows.length > LIM.hintRows) notes.push(`Large result: ${nf(rows.length)} rows, shown page by page.`);
  if (opts.group && gi < 0) notes.push(`Group by column “${opts.group}” isn't in the result.`);
  const yNumeric = rows.some(r => !isNaN(asNum(r[yi])));
  if (!["table", "number", "counter"].includes(chart) && rows.length && !yNumeric) {
    notes.push(`“${cols[yi]}” has no numbers to chart, so a table is shown. Pick a numeric Y column.`);
    chart = "table";
  }
  if (CHART_TYPE[chart] && chart !== "pie" && rows.length > 5000) notes.push(`Charting ${nf(rows.length)} points is hard to read. Aggregate with GROUP BY.`);
  if (chart === "pie" && rows.length > 50) notes.push(`${nf(rows.length)} slices in a pie is hard to read. Group the small ones together.`);
  if (notes.length) el.insertAdjacentHTML("beforeend", '<div class="notes">' + notes.map(n => '<div class="muted">' + icon("info") + esc(n) + '</div>').join("") + '</div>');
  if (chart === "number") { el.insertAdjacentHTML("beforeend", '<div class="num">'+(rows[0] ? cellHtml(rows[0][yi]) : "—")+'</div>'); return; }
  if (chart === "counter") return counter(el, rows, yi, cols);
  if (chart === "pivot") return pivot(el, cols, rows, xi, gi, yi, opts);
  if (chart === "table" || !rows.length || !CHART_TYPE[chart]) {
    const box = document.createElement("div"); el.appendChild(box); renderTable(box, {columns: cols, rows}, opts); return;
  }
  const c = document.createElement("canvas"); el.appendChild(c);
  // colours are functions, so a theme switch re-reads them on chart.update()
  const muted = () => cssVar("--muted"), line = () => cssVar("--border"), axis = {ticks: {color: muted}, grid: {color: line}, border: {color: line}};
  let labels, datasets;
  if (chart === "scatter") {
    const groups = gi >= 0 ? [...new Set(rows.map(r => String(r[gi])))] : [null];
    datasets = groups.flatMap(g => yis.map(yy => ({label: g !== null ? g : cols[yy],
      data: rows.filter(r => g === null || String(r[gi]) === g).map(r => ({x: asNum(r[xi]), y: asNum(r[yy])}))})));
  } else if (gi >= 0 && chart !== "pie") {
    labels = [...new Set(rows.map(r => r[xi]))];
    const at = new Map(labels.map((l, i) => [l, i]));
    const groups = [...new Set(rows.map(r => String(r[gi])))];
    datasets = groups.map(g => {
      const vals = labels.map(() => null);
      rows.forEach(r => { if (String(r[gi]) === g) { const i = at.get(r[xi]), v = asNum(r[yi]); if (!isNaN(v)) vals[i] = (vals[i] || 0) + v; } });
      return {label: g, data: vals};
    });
  } else {
    labels = rows.map(r => r[xi]);
    datasets = (chart === "pie" ? [yi] : yis).map(yy => ({label: cols[yy], data: rows.map(r => asNum(r[yy]))}));
  }
  if (chart === "area") datasets.forEach(d => { d.fill = true; });
  if (chart === "pie") datasets.forEach(d => { d.borderColor = () => cssVar("--card"); });
  const stacked = chart === "stacked", horizontal = chart === "hbar";
  new Chart(c, {type: CHART_TYPE[chart], data: {labels, datasets},
    options: {responsive: true, indexAxis: horizontal ? "y" : "x",
              scales: chart === "pie" ? {} : {x: {...axis, stacked}, y: {...axis, stacked}},
              plugins: {legend: {display: chart === "pie" || datasets.length > 1, labels: {color: muted}}}}});
}
// Counter: the first row's value, and the change from the second row (e.g. this week vs last).
function counter(el, rows, yi, cols) {
  const now = rows[0] ? rows[0][yi] : null, prev = rows[1] ? rows[1][yi] : null;
  const a = asNum(now), b = asNum(prev);
  let delta = "";
  if (!isNaN(a) && !isNaN(b) && rows.length > 1) {
    const diff = a - b, pct = b ? diff / Math.abs(b) * 100 : null;
    delta = `<div class="delta ${diff > 0 ? "up" : diff < 0 ? "down" : ""}">${icon("chevron-right")}` +
      `${diff > 0 ? "+" : ""}${nf(Math.round(diff * 100) / 100)}${pct !== null ? ` (${diff > 0 ? "+" : ""}${pct.toFixed(1)}%)` : ""} vs previous</div>`;
  }
  el.insertAdjacentHTML("beforeend", `<div class="num">${isNull(now) ? "—" : cellHtml(now)}</div>${delta}` +
    `<div class="muted" style="text-align:center">${esc(cols[yi] || "")}</div>`);
}
// Pivot table: rows = X values, columns = Group by values, cells = sum of Y (with totals).
function pivot(el, cols, rows, xi, gi, yi, opts) {
  const rowKeys = [...new Set(rows.map(r => r[xi]))], colKeys = gi >= 0 ? [...new Set(rows.map(r => r[gi]))] : [cols[yi]];
  const cell = new Map(), add = (k, v) => cell.set(k, (cell.get(k) || 0) + v);
  rows.forEach(r => { const v = asNum(r[yi]); if (isNaN(v)) return; const c = gi >= 0 ? r[gi] : cols[yi];
    add(JSON.stringify([r[xi], c]), v); add(JSON.stringify([r[xi], "__t"]), v); add(JSON.stringify(["__t", c]), v); add('["__t","__t"]', v); });
  const fmt = v => v === undefined ? "" : nf(Math.round(v * 100) / 100);
  const tableRows = rowKeys.map(k => [k, ...colKeys.map(c => fmt(cell.get(JSON.stringify([k, c])))),
                                     fmt(cell.get(JSON.stringify([k, "__t"])))]);
  tableRows.push(["Total", ...colKeys.map(c => fmt(cell.get(JSON.stringify(["__t", c])))), fmt(cell.get('["__t","__t"]'))]);
  const box = document.createElement("div"); el.appendChild(box);
  renderTable(box, {columns: [cols[xi], ...colKeys.map(String), "Total"], rows: tableRows}, opts);
}

// <a data-back>: go back one page (no javascript: URLs, so the CSP can forbid inline script)
document.addEventListener("click", e => {
  const a = e.target.closest && e.target.closest("a[data-back]");
  if (a) { e.preventDefault(); history.back(); }
});

// ---- confirmations, busy buttons, keyboard access (every page)
// <form data-confirm="…"> or <button data-confirm="…">: ask first. Then the clicked button shows it is
// working and can't be pressed twice (re-enabled if the page is shown again from the back button).
document.addEventListener("submit", e => {
  const b = e.submitter, msg = (b && b.dataset.confirm) || e.target.dataset.confirm;
  if (msg && !confirm(msg)) { e.preventDefault(); e.stopImmediatePropagation(); return; }
  const btn = b || e.target.querySelector("button:not([type=button])");
  if (btn && !("noBusy" in e.target.dataset)) setTimeout(() => { btn.disabled = true; btn.classList.add("busy"); }, 0);
});
window.addEventListener("pageshow", () => document.querySelectorAll("button.busy").forEach(b => { b.disabled = false; b.classList.remove("busy"); }));
// Long SQL in lists: click (or Enter) to expand.
document.querySelectorAll(".sql:not(.open)").forEach(el => {
  el.tabIndex = 0; el.setAttribute("role", "button"); el.setAttribute("aria-expanded", "false");
  const toggle = () => el.setAttribute("aria-expanded", String(el.classList.toggle("open")));
  el.addEventListener("click", toggle);
  el.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
});

// ---- favorites: <button class="fav" data-kind="query|dashboard" data-id="…">
document.addEventListener("click", async e => {
  const b = e.target.closest("button.fav[data-kind]");
  if (!b) return;
  e.preventDefault();
  b.disabled = true;
  try {
    const r = await fetch("/api/favorite/", {method: "POST", headers: {"X-CSRFToken": CSRF, "Content-Type": "application/json"},
                                             body: JSON.stringify({kind: b.dataset.kind, id: +b.dataset.id})});
    const d = await r.json();
    if (!r.ok) return toast(d.error || "Couldn't save the favorite.", true);
    b.classList.toggle("on", d.favorite);
    b.setAttribute("aria-pressed", String(d.favorite));
    const label = b.querySelector("span");
    if (label) label.textContent = d.favorite ? "Favorite" : (b.dataset.kind === "query" ? "Add to favorites" : "Favorite");
  } catch (err) { toast("Couldn't reach the server.", true); }
  finally { b.disabled = false; }
});

// ---- search everywhere: Ctrl/Cmd+K (or the Search button)
(() => {
  const btn = document.getElementById("searchBtn");
  if (!btn) return;
  const isMac = /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent);
  const kbd = btn.querySelector("kbd"); if (kbd) kbd.textContent = isMac ? "⌘K" : "Ctrl K";
  let box, input, list, items = [], sel = 0, timer, lastQ = "";
  function where() {
    let db = "", source = "";
    const d = document.getElementById("db"), s = document.getElementById("source");
    if (d && d.value) db = d.value; else { try { db = localStorage.getItem("sd-db") || ""; } catch (e) {} }
    if (s) source = s.value; else { try { source = localStorage.getItem("sd-source") || ""; } catch (e) {} }
    return {db, source};
  }
  function build() {
    box = document.createElement("div");
    box.id = "palette"; box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Search");
    box.innerHTML = `<div class="pal">${icon("search")}<input id="palInput" type="search" placeholder="Search queries, dashboards, snippets, tables…" autocomplete="off" aria-label="Search">
      <div id="palList" role="listbox"></div><div class="palhint muted">↑↓ to move · Enter to open · Esc to close</div></div>`;
    document.body.appendChild(box);
    input = box.querySelector("#palInput"); list = box.querySelector("#palList");
    box.addEventListener("click", e => { if (e.target === box) close(); const a = e.target.closest("[data-href]"); if (a) go(a.dataset.href); });
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(search, 150); });
    input.addEventListener("keydown", e => {
      if (e.key === "Escape") return close();
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); sel = Math.max(0, Math.min(items.length - 1, sel + (e.key === "ArrowDown" ? 1 : -1))); draw(); }
      if (e.key === "Enter" && items[sel]) { e.preventDefault(); go(items[sel].href); }
    });
  }
  function go(href) { close(); location.href = href; }
  function open() { if (!box) build(); box.hidden = false; input.value = lastQ; input.focus(); input.select(); if (lastQ) search(); else draw(); }
  function close() { if (box) box.hidden = true; }
  async function search() {
    const q = input.value.trim(); lastQ = q;
    if (q.length < 2) { items = []; return draw(); }
    const {db, source} = where();
    const r = await fetch(`/api/search/?${new URLSearchParams({q, db, source})}`).then(x => x.json()).catch(() => null);
    if (!r || input.value.trim() !== q) return;
    items = [
      ...r.dashboards.map(d => ({kind: "Dashboard", ic: "layout-dashboard", text: d.name, href: d.url})),
      ...r.queries.map(d => ({kind: "Query", ic: "file-code", text: d.name, sub: d.owner, href: d.url})),
      ...r.snippets.map(d => ({kind: "Snippet", ic: "scissors", text: d.trigger, sub: d.description, href: d.url})),
      ...r.tables.map(d => ({kind: "Table", ic: "table", text: d.name, sub: d.db,
        href: `/query/new/?${new URLSearchParams({sql: "SELECT *\nFROM `" + d.name + "`\nLIMIT 50", db: d.source ? d.source + "::" + d.db : d.db})}`})),
    ];
    sel = 0; draw();
  }
  function draw() {
    if (!items.length) { list.innerHTML = `<div class="muted palempty">${input.value.trim().length < 2 ? "Type at least 2 letters." : "Nothing found."}</div>`; return; }
    list.innerHTML = items.map((it, i) => `<div class="palitem${i === sel ? " on" : ""}" role="option" aria-selected="${i === sel}" data-href="${esc(it.href)}">
      ${icon(it.ic)}<span class="t">${esc(it.text)}</span>${it.sub ? `<span class="muted">${esc(it.sub)}</span>` : ""}<span class="k muted">${it.kind}</span></div>`).join("");
    const on = list.querySelector(".on"); if (on) on.scrollIntoView({block: "nearest"});
  }
  btn.addEventListener("click", open);
  document.addEventListener("keydown", e => {
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); box && !box.hidden ? close() : open(); }
  });
})();
