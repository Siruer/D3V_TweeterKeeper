// 从 index.html 抽取 computeEffective，按共享用例表输出结果，供 pytest 做一致性对比。
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url));
const casesFile = JSON.parse(fs.readFileSync(path.join(dir, "link_cases.json"), "utf8"));
const html = fs.readFileSync(path.join(dir, "..", "src", "ui", "index.html"), "utf8");

const marker = "function computeEffective()";
const start = html.indexOf(marker);
if (start < 0) {
  console.error("computeEffective not found");
  process.exit(2);
}
let i = html.indexOf("{", start);
let depth = 0;
let end = -1;
for (let j = i; j < html.length; j++) {
  if (html[j] === "{") depth++;
  else if (html[j] === "}") {
    depth--;
    if (depth === 0) { end = j; break; }
  }
}
if (end < 0) {
  console.error("computeEffective braces unbalanced");
  process.exit(3);
}
const source = html.slice(start, end + 1);

const prelude = `
let S = { manual_muted: false, link_enabled: true, manual_volume: 0, system_volume: 0,
          link_points: [], link_mute_above: 80, link_mode: "step" };
function sortedPoints() { return [...S.link_points].sort((a, b) => a.x - b.x); }
`;
const runner = `
return function runCase(c) {
  S.manual_muted = false;
  S.link_enabled = true;
  S.manual_volume = c.fallback;
  S.link_points = c.points.map((p) => ({ ...p }));
  S.link_mute_above = c.mute_above;
  S.link_mode = c.mode;
  S.system_volume = c.system_volume;
  const eff = computeEffective();
  return { vol: Math.round(eff.vol * 1e6) / 1e6, auto_muted: !!eff.autoMuted };
};`;
const runCase = new Function(prelude + source + runner)();

const out = casesFile.cases.map((c) => runCase({ ...c, points: casesFile[c.points] }));
console.log(JSON.stringify(out));
