// Scheduled refresh with the real scheduler service, stored results on a dashboard, an alert, doctor.
const {spawn} = require("child_process");
const path = require("path");
module.exports = async ({BASE, ROOT, ENV, as, check, shell, manage, openEditor, setSql}) => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const p = await as("e2e_analyst");
  await openEditor(p);
  await setSql(p, "SELECT COUNT(*) AS n FROM queue_student");
  await p.fill("#id_name", "E2E scheduled");
  await Promise.all([p.waitForURL(/\/query\/\d+\/$/), p.click("#qform button[type=submit]")]);
  const id = p.url().match(/query\/(\d+)/)[1];
  await p.selectOption("#schedSel", "15m");
  await Promise.all([p.waitForLoadState(), p.click("#scheduleForm button")]);
  check("schedule saved with a next run", (await p.textContent("#scheduleCard")).includes("next run"));

  // an alert that triggers (count is above 1)
  await p.goto(`${BASE}/alerts/?query=${id}`);
  await p.fill("#id_name", "E2E many students");
  await p.fill("#id_column", "n"); await p.selectOption("#id_op", "gt"); await p.fill("#id_value", "1");
  await p.fill("#id_emails", "ops@careers360.com");
  await Promise.all([p.waitForLoadState(), p.click("button[name=action][value=save]")]);
  check("alert saved", (await p.textContent("main")).includes("E2E many students"));

  // make it due now, and start the real scheduler service (tick every 2 s)
  shell(`from dash.models import Query; from django.utils import timezone; Query.objects.filter(pk=${id}).update(next_run_at=timezone.now())`);
  const sched = spawn(path.join(ROOT, ".venv/bin/python"), ["manage.py", "run_scheduler"], {cwd: ROOT,
    env: {...ENV, SCHEDULER_TICK_SECONDS: "2", PYTHONUNBUFFERED: "1"}, stdio: ["ignore", "pipe", "pipe"]});
  let out = "";
  sched.stdout.on("data", d => { out += d; }); sched.stderr.on("data", d => { out += d; });
  try {
    let stored = "0";
    for (let i = 0; i < 40 && stored === "0"; i++) {
      await wait(500);
      stored = shell(`from dash.models import QueryResult; print(QueryResult.objects.filter(query_id=${id}).count())`);
    }
    check("the scheduler ran the query and stored the result", stored === "1");
    check("the run is logged as a scheduler run",
          shell(`from dash.models import QueryRun; print(QueryRun.objects.filter(query_id=${id}, source='scheduler').count())`) === "1");
    let state = "";
    for (let i = 0; i < 20 && state !== "triggered"; i++) {
      await wait(300);
      state = shell(`from dash.models import Alert; print(Alert.objects.get(name='E2E many students').state)`);
    }
    check("the alert triggered after the run", state === "triggered");
    for (let i = 0; i < 20 && !/To: ops@careers360\.com/.test(out); i++) await wait(250);
    check("the alert email was sent (console backend in development)", /To: ops@careers360\.com/.test(out));
    const doctor = (() => { try { return manage(["doctor"]); } catch (e) { return String(e.stdout || ""); } })();
    check("doctor: scheduler running", /✓ scheduler/.test(doctor));
  } finally {
    sched.kill("SIGTERM");
  }

  // the dashboard shows the stored result without running anything
  await p.goto(p.url().replace(/alerts.*$/, `query/${id}/`));
  await p.selectOption("#boardPick", "new");
  await p.fill("#newBoardName", "E2E scheduled board");
  await Promise.all([p.waitForLoadState(), p.click(".addboard button")]);
  const runsBefore = shell(`from dash.models import QueryRun; print(QueryRun.objects.filter(query_id=${id}).count())`);
  await p.goto(`${BASE}/`);
  await Promise.all([p.waitForLoadState(), p.click("text=E2E scheduled board")]);
  await p.waitForSelector(".widget table, .widget canvas");
  const runsAfter = shell(`from dash.models import QueryRun; print(QueryRun.objects.filter(query_id=${id}).count())`);
  check("dashboard used the stored result (no new run)", runsBefore === runsAfter);
  await p.context().close();
};
