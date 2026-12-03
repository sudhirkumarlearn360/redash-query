// Browser tests:  cd e2e && npm install && node run.js            (HEADED=1 to watch, ONLY=editor to run one suite)
// Needs: the project's .venv, Google Chrome, and the local MySQL with the counselqueue database.
const fs = require("fs");
const path = require("path");
const lib = require("./lib");

(async () => {
  const only = process.env.ONLY;
  const suites = fs.readdirSync(path.join(__dirname, "suites")).filter(f => f.endsWith(".js")).sort()
    .filter(f => !only || f.includes(only));
  console.log("Preparing a fresh test database…");
  lib.freshDatabase();
  await lib.startServer();
  let failed = null;
  for (const f of suites) {
    const start = lib.passed.length;
    try {
      await require(path.join(__dirname, "suites", f))(lib);
      console.log(`✓ ${f}: ${lib.passed.length - start} checks`);
    } catch (e) {
      failed = `${f}: ${e.message.split("\n")[0]}`;
      console.log(lib.passed.slice(start).map(n => "    ok - " + n).join("\n"));
      console.log(`✗ ${failed}`);
      try { await lib.current.page.screenshot({path: path.join(lib.ART, `fail-${f}.png`), fullPage: true}); } catch (x) {}
      break;
    }
  }
  if (!failed && lib.errors.length) failed = "JavaScript errors: " + lib.errors.join(" | ");
  await lib.closeBrowser();
  lib.stopServer();
  console.log(failed ? `\nFAILED - ${failed}` : `\nAll ${lib.passed.length} checks passed.`);
  process.exit(failed ? 1 : 0);
})().catch(e => { console.error(e); lib.stopServer(); process.exit(1); });
