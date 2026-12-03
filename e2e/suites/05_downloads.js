// Downloads from the editor: CSV with a BOM and all rows.
const fs = require("fs");
module.exports = async ({ART, as, check, openEditor, runSql}) => {
  const p = await as("e2e_analyst");
  await openEditor(p);
  await runSql(p, "SELECT id FROM dummy_100k ORDER BY id LIMIT 300");
  await p.waitForSelector("#dlWrap summary");
  const [dl] = await Promise.all([p.waitForEvent("download", {timeout: 60000}),
    p.click("#dlWrap summary").then(() => p.click("#dlWrap button[data-fmt='csv']"))]);
  const file = `${ART}/${dl.suggestedFilename()}`;
  await dl.saveAs(file);
  const text = fs.readFileSync(file, "utf8");
  check("CSV has a BOM and exactly 300 data rows", text.charCodeAt(0) === 0xfeff && text.trim().split(/\r?\n/).length === 301);
  await p.context().close();
};
