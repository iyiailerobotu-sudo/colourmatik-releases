// The corrections under a match, in the REAL built Premiere panel with a fake
// engine: every change must reach the clip, whatever is moved right after it.
//   node tests/panel_adjust_test.js      (exit code 1 on failure)
const vm = require("vm"), fs = require("fs"), ROOT = require("path").resolve(__dirname, "..");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const els = {};
const el = (id) => els[id] || (els[id] = { id, textContent: "", className: "", value: "0", src: "", style: {}, clientWidth: 300,
  addEventListener() {}, appendChild() {}, setAttribute() {} });
let slot = 10, baked = [], gone = false, slow = 0, oldEngine = false;
const answer = (path, body) => {
  if (path === "/version") return { name: "colourMatik", version: "0" };
  if (path === "/match_paths") return Object.assign({ ok: true, rid: "n", method: "scene", info: { kind: "scene", confidence: "high" }, looks: [] }, oldEngine ? {} : { views: { after: "data:a" } });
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
// a Premiere whose timeline selection and Project panel can be set
const premiere = { timeline: [], bin: [] }, comps = [];
const project = { lockedAccess: (f) => f(), executeTransaction: (f) => { f({ addAction: (a) => a() }); return true; },
  getActiveSequence: async () => ({ getSelection: async () => ({ getTrackItems: async () => premiere.timeline }) }) };
const ppro = { Project: { getActiveProject: async () => project }, ClipProjectItem: { cast: (x) => x }, ProjectUtils: { getSelection: async () => ({ getItems: async () => premiere.bin }) },
  VideoFilterFactory: { getMatchNames: async () => ["AE.catheadai colourMatik"], createComponent: async () => { await wait(300); return { v: {} }; } } };
const chain = { getComponentCount: () => comps.length, createAppendComponentAction: (c) => () => comps.push(c),
  getComponentAtIndex: (i) => ({ getMatchName: async () => "AE.catheadai colourMatik", getParamCount: () => 2,
    getParam: (k) => { const n = ["Match Slot", "Intensity"][k]; return { displayName: n, createKeyframe: (v) => v, createSetValueAction: (v) => () => { comps[i].v[n] = v; } }; } }) };
const ctx = vm.createContext({ console, fetch, AbortController, setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {}, window: {}, navigator: {}, Image: function () {},
  document: { getElementById: el, querySelectorAll: () => [], querySelector: el, createElement: el, body: el("body"), addEventListener() {} },
  require: (m) => (m === "premierepro" ? ppro : m === "uxp" ? { shell: { openExternal: async () => {} } } : stub) });
vm.runInContext(fs.readFileSync(ROOT + "/colourmatik-uxp/main.js", "utf8"), ctx, { filename: "uxp/main.js" });
const run = (code) => vm.runInContext(code, ctx);
let fails = 0;
const check = (name, ok, detail) => { console.log(`  [${ok ? "PASS" : "FAIL"}] ${name}   ${ok ? "" : detail || ""}`); if (!ok) fails++; };

(async () => {
  await wait(50);
  const file = (p) => ({ getMediaFilePath: async () => p });
  premiere.bin = [file("/other.mov")]; premiere.timeline = [{ getComponentChain: async () => chain, getProjectItem: async () => file("") }];
  await run("captureRef()");
  check("a nested sequence is refused, never swapped for a clip highlighted in the Project panel", run("state.ref") === null && /no media file/.test(el("status-msg").textContent), run("state.ref && state.ref.path") + " " + el("status-msg").textContent);
  premiere.timeline = []; await run("captureRef()");
  check("with nothing selected on the timeline the Project panel's clip is taken", run("state.ref && state.ref.path") === "/other.mov");
  ctx.item = premiere.item = { getComponentChain: async () => chain };
  await Promise.all([run("applyEffect(item, 5, 100)"), run("applyEffect(item, 5, 60)")]);
  check("two quick changes while Premiere adds the effect: one effect, the last value", comps.length === 1 && comps[0].v["Match Slot"] === 5 && comps[0].v.Intensity === 60, JSON.stringify(comps));
  run(`var CLIP = []; HOST.canApply = () => true; HOST.apply = async (t, s, i) => { CLIP.push([s, i]); };
       state.rid = "r"; state.slot = 10; state.matchTarget = {}; state.views = {}; state.look = "scene"; state.looks = ["scene", "grade"]; _resetAdjust();`);
  const move = (id, v) => run(`$("${id}").value = "${v}"; onAdjust("${id}");`), clip = () => run("CLIP[CLIP.length - 1] || []");
  move("strength", 60); await wait(400);
  check("Strength alone needs no new look", baked.length === 0 && clip()[0] === 10 && clip()[1] === 60, JSON.stringify([baked, clip()]));
  move("exposure", 30); await wait(40); move("strength", 80); await wait(500);
  check("Strength moved right after Exposure: the clip gets both", baked.length === 1 && baked[0].trims.exposure === 30 && clip()[0] === 11 && clip()[1] === 80, JSON.stringify([baked, clip()]));
  slow = 300; move("tint", -20); await wait(400); move("strength", 90); await wait(900);
  check("Strength moved while a look is being written: the clip gets both", baked[baked.length - 1].trims.tint === -20 && clip()[0] === slot && clip()[1] === 90, JSON.stringify([slot, clip()]));
  slow = 0; await run(`switchLook("grade")`); await wait(50);
  check("another look is written with the corrections kept", baked[baked.length - 1].variant === "grade" && baked[baked.length - 1].trims.exposure === 30 && clip()[0] === slot);
  slow = 300; move("exposure", 10); await wait(400); move("temperature", 50); await wait(1100); slow = 0;
  const last = baked[baked.length - 1].trims;
  check("a second colour slider moved while a look is being written is not lost", last.exposure === 10 && last.temperature === 50 && clip()[0] === slot, JSON.stringify([last, slot, clip()]));
  slow = 300; move("saturation", 25); await wait(400); run(`_resetAdjust(); onAdjust("exposure");`); await wait(1100); slow = 0;
  check("Reset while a look is being written reaches the clip", Object.values(baked[baked.length - 1].trims).every((v) => !v) && clip()[0] === slot, JSON.stringify([baked[baked.length - 1].trims, clip()]));
  gone = true; await run(`switchLook("scene")`);
  check("a look that could not be written is not called Matched, and its button works again", el("status-state").textContent === "Not applied." && run("state.look") === "grade", el("status-state").textContent + " " + run("state.look"));
  gone = false; await run(`switchLook("scene")`);
  check("the same button works on the second try", el("status-state").textContent === "Matched." && baked[baked.length - 1].variant === "scene", el("status-state").textContent);
  // Premiere answers after the panel stopped waiting
  run(`var quick = HOST.apply; var newest = state.slot; HOST.apply = (t, s, i) => new Promise((ok, no) => setTimeout(() => no(new Error("the clip is gone")), 6400));`);
  const waiting = run(`_put(state.matchTarget, state.slot, 100, (e) => setStatus("Not applied.", _err(e), "error"))`);
  run(`HOST.apply = (t, s, i) => new Promise((ok) => setTimeout(() => { CLIP.push([s, i]); ok(); }, 6400));`);
  const old = run(`_put(state.matchTarget, 3, 100, () => {})`);
  run(`HOST.apply = quick;`);
  await waiting; await old;
  setTimeout(() => {}, 0); await wait(700);
  check("a late failure from Premiere is said", el("status-state").textContent === "Not applied." && /the clip is gone/.test(el("status-msg").textContent), el("status-state").textContent);
  check("an old look that lands late is followed by the newest one", clip()[0] === run("newest"), JSON.stringify(run("CLIP.slice(-3)")));
  // picking a clip
  run(`HOST.pick = () => new Promise((ok) => setTimeout(() => ok({ path: "/B.mov", name: "B", at: 1, start: null, end: null, item: {} }), 200)); state.ref = { path: "/R.mov", at: 1 }; state.target = { path: "/A.mov", at: 1 }; refreshRun();`);
  const picking = run("captureSrc()"); await wait(20);
  const offNow = / off/.test(el("run").className);
  await picking;
  check("Match cannot start with the old clip while a new one is being read", offNow && run("state.target.path") === "/B.mov" && !/ off/.test(el("run").className), el("run").className);
  // saving a reference: the second on its card
  check("the saved frame is the one on the card", run("_cardTime({ at: 4, start: 1, end: 9 })") === 4 && run("_cardTime({ at: null, start: 10, end: 20 })") === 15 && run("_cardTime({ at: null, start: null, end: null })") === null);
  // the header
  run("_engineLink(false)"); const offline = el("engine-state").textContent;
  await run(`getJSON("/version")`);
  check("the header says Ready as soon as the engine answers again", offline === "Engine is off" && el("engine-state").textContent === "Ready", offline + " / " + el("engine-state").textContent);
  // the panel was updated, the engine has not restarted yet
  oldEngine = true; await run("run()");
  check("a new panel on an old engine says so instead of showing dead sliders", el("status-state").textContent === "Matched." && /Restart engine/.test(el("status-msg").textContent) && run("state.rid") === null, el("status-msg").textContent);
  oldEngine = false; await run("run()");
  check("with the new engine the result opens", el("status-state").textContent === "Matched." && run("state.rid") === "n" && !/Restart engine/.test(el("status-msg").textContent), el("status-msg").textContent);
  run(`state.rid = "r"; state.matchTarget = {}; state.views = {};`);
  gone = true; move("contrast", 10); await wait(450);
  check("a match the engine no longer knows is explained in words", /Click Match again/.test(el("status-msg").textContent), el("status-msg").textContent);
  console.log(fails ? `FAILED: ${fails}` : "ALL ADJUST CHECKS PASSED");
  process.exit(fails ? 1 : 0);
})();
