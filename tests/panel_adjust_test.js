// The corrections under a match, in the REAL built Premiere panel with a fake
// engine: every change must reach the clip, whatever is moved right after it.
//   node tests/panel_adjust_test.js      (exit code 1 on failure)
const vm = require("vm"), fs = require("fs"), ROOT = require("path").resolve(__dirname, "..");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const els = {};
const el = (id) => els[id] || (els[id] = { id, textContent: "", className: "", value: "0", src: "", style: {}, clientWidth: 300,
  addEventListener() {}, appendChild() {}, setAttribute() {} });
let slot = 10, baked = [], gone = false, slow = 0;
const answer = (path, body) => {
  if (path === "/version") return { name: "colourMatik", version: "0" };
  if (path !== "/effect_lut") return { ok: true, items: [] };
  if (body.dry) return { ok: true, after: "data:dry" };
  if (gone) return { ok: false, error: "unknown rid" };
  baked.push(body);
  return { ok: true, slot: ++slot, after: "data:wet" };
};
const fetch = async (url, o) => {
  const path = String(url).replace("http://127.0.0.1:8765", "").split("?")[0], j = answer(path, JSON.parse((o && o.body) || "{}"));
  if (path === "/effect_lut") await wait(slow);
  return { ok: true, status: 200, json: async () => j };
};
const stub = new Proxy(function () {}, { get: (t, p) => (p === "then" ? undefined : stub), apply: () => stub });
const ctx = vm.createContext({ console, fetch, AbortController, setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {}, window: {}, navigator: {}, Image: function () {},
  document: { getElementById: el, querySelectorAll: () => [], querySelector: el, createElement: el, body: el("body"), addEventListener() {} },
  require: (m) => (m === "uxp" ? { shell: { openExternal: async () => {} } } : stub) });
vm.runInContext(fs.readFileSync(ROOT + "/colourmatik-uxp/main.js", "utf8"), ctx, { filename: "uxp/main.js" });
const run = (code) => vm.runInContext(code, ctx);
let fails = 0;
const check = (name, ok, detail) => { console.log(`  [${ok ? "PASS" : "FAIL"}] ${name}   ${ok ? "" : detail || ""}`); if (!ok) fails++; };

(async () => {
  await wait(50);
  run(`var CLIP = []; HOST.canApply = () => true; HOST.apply = async (t, s, i) => { CLIP.push([s, i]); };
       state.rid = "r"; state.slot = 10; state.matchTarget = {}; state.views = {}; state.look = "scene"; _resetAdjust();`);
  const move = (id, v) => run(`$("${id}").value = "${v}"; onAdjust("${id}");`), clip = () => run("CLIP[CLIP.length - 1] || []");
  move("strength", 60); await wait(400);
  check("Strength alone needs no new look", baked.length === 0 && clip()[0] === 10 && clip()[1] === 60, JSON.stringify([baked, clip()]));
  move("exposure", 30); await wait(40); move("strength", 80); await wait(500);
  check("Strength moved right after Exposure: the clip gets both", baked.length === 1 && baked[0].trims.exposure === 30 && clip()[0] === 11 && clip()[1] === 80, JSON.stringify([baked, clip()]));
  slow = 300; move("tint", -20); await wait(400); move("strength", 90); await wait(900);
  check("Strength moved while a look is being written: the clip gets both", baked[baked.length - 1].trims.tint === -20 && clip()[0] === slot && clip()[1] === 90, JSON.stringify([slot, clip()]));
  slow = 0; await run(`switchLook("grade")`); await wait(50);
  check("another look is written with the corrections kept", baked[baked.length - 1].variant === "grade" && baked[baked.length - 1].trims.exposure === 30 && clip()[0] === slot);
  gone = true; move("contrast", 10); await wait(450);
  check("a match the engine no longer knows is explained in words", /Click Match again/.test(el("status-msg").textContent), el("status-msg").textContent);
  console.log(fails ? `FAILED: ${fails}` : "ALL ADJUST CHECKS PASSED");
  process.exit(fails ? 1 : 0);
})();
