// The REAL built panels against a stand-in Premiere, After Effects and engine: the
// wrong clip, the wrong moment, several clips, an engine that comes and goes.
//   node tests/panel_host_test.js      (exit code 1 on failure)
const vm = require("vm"), fs = require("fs"), http = require("http"), ROOT = require("path").resolve(__dirname, "..");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let fails = 0;
const check = (name, ok, detail) => { console.log(`  [${ok ? "PASS" : "FAIL"}] ${name}   ${ok ? "" : detail === undefined ? "" : typeof detail === "string" ? detail : JSON.stringify(detail)}`); if (!ok) fails++; };

function premiere(opt) {                       // the built Premiere panel; opt.speed: its clock runs faster
  const k = opt.speed || 1, els = {}, log = [], pr = opt.pr || {};
  const mk = (id) => ({ id, textContent: "", className: "", value: "0", src: "", innerHTML: "", style: {}, clientWidth: 300, on: {},
    addEventListener(e, f) { (this.on[e] = this.on[e] || []).push(f); }, appendChild() {}, setAttribute() {} });
  const el = (id) => els[id] || (els[id] = mk(id));
  const eng = Object.assign({ up: true, version: "0.0.1", latest: "0.0.1" }, opt.engine);
  let slot = 10;
  const answer = (path, body) => {
    const own = eng.handle && eng.handle(path, body);
    if (own) return own;
    if (path === "/version") return { name: "colourMatik", version: eng.version, home: eng.home };
    if (path === "/update_check") return { ok: true, version: eng.latest };
    if (path === "/match_paths") return { ok: true, rid: "r" + log.length, method: "scene", info: { kind: "scene", confidence: "high" }, looks: [], views: { after: "data:a" } };
    if (path === "/effect_lut") return { ok: true, slot: ++slot, after: "data:w" };
    if (path === "/group_shots") return { ok: true, groups: [body.items.slice(0, 60).map((i) => i.id)], failed: [] };
    return { ok: true, items: [], img: "data:x" };
  };
  const fetch = async (url, o) => {
    const path = String(url).replace("http://127.0.0.1:8765", "").split("?")[0], body = JSON.parse((o && o.body) || "{}");
    if (!eng.up) throw new TypeError("Network request failed");
    log.push([path, body]);
    const j = await answer(path, body);
    if (!eng.up) throw new TypeError("Network request failed");
    return { ok: true, status: 200, json: async () => j };
  };
  const project = { lockedAccess: (f) => f(), executeTransaction: (f) => { f({ addAction: (a) => a() }); return true; },
    getActiveSequence: async () => ({ getSelection: async () => ({ getTrackItems: async () => pr.timeline || [] }), getPlayerPosition: async () => ({ seconds: pr.playhead || 0 }),
      getVideoTrackCount: async () => 1, getVideoTrack: async () => ({ getTrackItems: () => pr.track || [] }) }) };
  pr.active = project;
  const ppro = { Constants: { MediaType: { AUDIO: "aud", VIDEO: "vid" } }, Project: { getActiveProject: async () => pr.active }, ClipProjectItem: { cast: (x) => x },
    ProjectUtils: { getSelection: async () => ({ getItems: async () => pr.bin || [] }) },
    VideoFilterFactory: { getMatchNames: async () => (pr.noEffect ? ["AE.ADBE Lumetri"] : ["AE.catheadai colourMatik"]), createComponent: async () => { await wait(pr.addDelay || 0); return { v: {} }; } } };
  const ctx = vm.createContext({ console, fetch, AbortController, window: {}, navigator: {}, document: { getElementById: el, createElement: mk },
    setTimeout: (f, ms, ...a) => setTimeout(f, (ms || 0) / k, ...a), clearTimeout, setInterval: (f, ms, ...a) => setInterval(f, Math.max(1, (ms || 0) / k), ...a), clearInterval,
    require: (m) => (m === "premierepro" ? ppro : m === "uxp" ? { shell: { openPath: async () => "" }, storage: { localFileSystem: {} } } : { platform: () => "darwin", homedir: () => "/Users/x" }) });
  vm.runInContext(fs.readFileSync(ROOT + "/colourmatik-uxp/main.js", "utf8").replace(/LOCAL_VERSION = "[^"]*"/, 'LOCAL_VERSION = "0.0.1"'), ctx, { filename: "uxp/main.js" });
  return { el, log, eng, pr, run: (c) => vm.runInContext(c, ctx), click: (id) => Promise.all((el(id).on.click || []).map((f) => f({ stopPropagation() {} }))),
    status: () => (el("status-state").textContent + " " + el("status-msg").textContent).trim(), calls: (p) => log.filter((l) => l[0] === p).map((l) => l[1]) };
}
function clip(o) {                              // a clip on the stand-in timeline
  const fx = o.fx || [], s = (x) => async () => ({ seconds: x });
  const chain = { getComponentCount: () => fx.length, createAppendComponentAction: (c) => () => fx.push(c),
    getComponentAtIndex: (i) => ({ getMatchName: async () => fx[i].name || "AE.catheadai colourMatik", getParamCount: () => 2,
      getParam: (q) => { const n = ["Match Slot", "Intensity"][q]; return { displayName: n, createKeyframe: (v) => v, createSetValueAction: (v) => () => { fx[i].v[n] = v; } }; } }) };
  return { fx, getMediaType: async () => (o.audio ? "aud" : "vid"), getComponentChain: async () => chain, getProjectItem: async () => ({ getMediaFilePath: async () => o.path }),
    getInPoint: s(o.in || 0), getOutPoint: s(o.out == null ? 10 : o.out), getStartTime: s(o.start || 0), getEndTime: s(o.end == null ? 10 : o.end),
    getSpeed: async () => (o.speed == null ? 1 : o.speed), isSpeedReversed: async () => (o.reversed ? 1 : 0) };
}
const ours = (c) => c.fx.filter((f) => f.v).length;
const PLAIN = () => [{ name: "AE.ADBE Opacity" }, { name: "AE.ADBE Motion" }];

function afterEffects() {                       // the real host.jsx in a stand-in After Effects
  class CompItem {} class AVLayer {} class FileSource {} class SolidSource {}
  const shots = [], files = {};
  const comp = Object.assign(new CompItem(), { id: 7, name: "Comp 1", time: 0, duration: 60, frameDuration: 0.04, layers: [], selectedLayers: [],
    layer(i) { return this.layers[i - 1]; }, openInViewer() { return { setActive() {} }; },
    saveFrameToPng(t, f) { shots.push({ t, on: this.layers.some((l) => l.fx.some((e) => e.enabled)) }); files[f.fsName] = 100; } });
  Object.defineProperty(comp, "numLayers", { get() { return this.layers.length; } });
  const disk = { "/m/render_0201.png": 1 };
  class File { constructor(p) { this.fsName = String(p); } get exists() { return this.fsName in disk; } open() { return this.fsName in files; } close() {} get length() { return files[this.fsName] || 0; } }
  class Folder { constructor(p) { this.fsName = p; this.exists = true; } getFiles() { return []; } create() {} }
  Folder.userData = { fsName: "/U" };
  const app = { project: { activeItem: comp, itemByID: (i) => (i === 7 ? comp : null), numItems: 1, item: () => comp, selection: [] }, activeViewer: null, beginUndoGroup() {}, endUndoGroup() {} };
  const ctx = vm.createContext({ app, $: { global: {}, sleep() {} }, CompItem, AVLayer, FileSource, File, Folder, ViewerType: { VIEWER_COMPOSITION: 1 } });
  vm.runInContext(fs.readFileSync(ROOT + "/colourmatik-cep/jsx/host.jsx", "utf8"), ctx);
  let ids = 100;
  const layer = (o) => {
    const L = Object.assign(new AVLayer(), { id: ++ids, name: "clip.mov", startTime: 0, inPoint: 0, outPoint: 10, stretch: 100, timeRemapEnabled: false, fx: [] }, o);
    const P = (nm, v) => ({ name: nm, numKeys: 0, value: v, setValue(x) { this.value = x; } });
    const par = { get numProperties() { return L.fx.length; }, property: (i) => L.fx[i - 1], canAddProperty: (n) => n === "catheadaiAEcolorMatik",
      addProperty(n) { const e = { name: "colourMatik", matchName: n, enabled: true, propertyIndex: L.fx.length + 1, slot: P("Match Slot", 0), int: P("Intensity", 100), property(q) { return q === "Match Slot" ? this.slot : this.int; } }; L.fx.push(e); return e; } };
    L.property = (n) => (n === "ADBE Effect Parade" ? par : null);
    comp.layers.push(L); comp.layers.forEach((l, i) => (l.index = i + 1)); return L;
  };
  const footage = (o) => ({ duration: 20, frameRate: 25, mainSource: Object.assign(new FileSource(), { file: { fsName: "/m/clip.mov" }, isStill: false, conformFrameRate: 0, nativeFrameRate: 25, displayFrameRate: 25 }, o) });
  return { comp, layer, footage, solid: () => ({ duration: 0, mainSource: new SolidSource() }), shots, call: (c) => vm.runInContext(c, ctx), pick: (t) => JSON.parse(vm.runInContext(`cm_getSelectedSourcePath(${!!t})`, ctx)) };
}

const T = {
  async everyClip() {
    const A = clip({ path: "/ref.mov" }), B = clip({ path: "/b.mov", out: 30 }), p = premiere({ pr: { timeline: [A], track: [A, B], playhead: 2 } });
    await wait(50); await p.click("refBtn"); await p.click("run-all");
    check("every clip: the reference itself is not changed", ours(A) === 0 && ours(B) === 1 && /Matched 1 of 1/.test(p.status()), p.status());
    const many = Array.from({ length: 140 }, (_, i) => clip({ path: "/c" + i + ".mov" })), q = premiere({ pr: { timeline: [many[0]], track: many } });
    await wait(50); await q.click("refBtn"); await q.click("run-all");
    check("every clip: also when there are more than 60", many.filter(ours).length === 139, q.status());
    const two = () => [clip({ path: "/a.mov" }), clip({ path: "/b.mov" }), clip({ path: "/c.mov" })];
    let cs = two(); const n = premiere({ pr: { timeline: [cs[0]], track: cs, noEffect: true } });
    await wait(50); await n.click("refBtn"); await n.click("run-all");
    check("every clip: the effect is not loaded yet - said so", /^Not matched\. .*has not loaded the colourMatik effect/.test(n.status()), n.status());
    cs = two(); const d = premiere({ pr: { timeline: [cs[0]], track: cs }, engine: { handle(path) { if (path === "/match_paths") d.eng.up = false; } } });
    await wait(50); await d.click("refBtn"); await d.click("run-all");
    check("every clip: the engine dies half way - said so", /^Not matched\. .*engine is not running/.test(d.status()), d.status());
  },
  async whichClip() {
    const c = clip({ path: "/a.mov", fx: PLAIN() }), p = premiere({ pr: { timeline: [c], noEffect: true } });
    await wait(50); await p.click("refBtn"); await p.click("srcBtn");
    check("a plain clip under the playhead: no warning", /^Ready\. The frame under the playhead/.test(p.status()), p.status());
    await p.click("run");
    check("a match that could not be put on the clip is not called unmatched", /^Not applied\./.test(p.status()) && !/hidden/.test(p.el("result").className), p.status());
    const g = premiere({ pr: { timeline: [clip({ path: "/a.mov", fx: [...PLAIN(), { name: "AE.ADBE Lumetri" }] })] } });
    await wait(50); await g.click("refBtn"); const said = g.status(); await g.click("srcBtn");
    check("a graded reference or target: said that the file's own colours are used", /original colours are used/.test(said) && /already has effects/.test(g.status()), said + " / " + g.status());
    const m = premiere({ pr: { timeline: [1, 2, 3].map((i) => clip({ path: "/c" + i + ".mov" })) } });
    await wait(50); await m.click("srcBtn");
    check("several clips selected: said that one is used", /3 clips are selected\. Only c1\.mov/.test(m.status()), m.status());
    const a = premiere({ pr: { timeline: [clip({ path: "/a.wav", audio: true })], bin: [{ getMediaFilePath: async () => "/other.mov" }] } });
    await wait(50); await a.click("srcBtn");
    check("only sound selected: refused, not swapped for another clip", a.run("state.target") === null && /Only sound/.test(a.status()), a.status());
    p.pr.noEffect = false; p.pr.active = null; await p.click("run");
    check("the project was closed: said so", /No project is open/.test(p.status()), p.status());
  },
  async whichMoment() {
    const at = async (o, playhead) => { const p = premiere({ pr: { timeline: [clip(Object.assign({ path: "/a.mov" }, o))], playhead } }); await wait(50); await p.click("srcBtn"); return p.run("[state.target.at, state.target.start, state.target.end]"); };
    const near = (a, b) => a.length === b.length && a.every((v, i) => v === b[i] || (v != null && b[i] != null && Math.abs(v - b[i]) < 1e-6));
    let r = await at({ in: 100, out: 110, start: 50, end: 60 }, 52); check("the second under the playhead", near(r, [102, 100, 110]), r);
    r = await at({ in: 100, out: 110, start: 50, end: 60 }, 2); check("the playhead is elsewhere: the whole part in use", near(r, [null, 100, 110]), r);
    r = await at({ in: 100, out: 110, reversed: true }, 1); check("a reversed clip: the whole part in use", near(r, [null, 100, 110]), r);
    r = await at({ in: 2, out: 6, start: 0, end: 2, speed: 2 }, 1); check("a 200% clip, in and out in file seconds", near(r, [4, 2, 6]), r);
    r = await at({ in: 1, out: 3, start: 0, end: 2, speed: 2 }, 1); check("a 200% clip, in and out divided by its speed", near(r, [4, 2, 6]), r);
    r = await at({ in: 8, out: 12, start: 0, end: 4, speed: 0.5 }, 2); check("a 50% clip, in and out divided by its speed", near(r, [5, 4, 6]), r);
  },
  async slowPremiere() {
    const c = clip({ path: "/a.mov" }), p = premiere({ speed: 20, pr: { timeline: [c], addDelay: 325 } });      // 6.5 s on the panel's clock
    await wait(50); await p.click("srcBtn"); await p.click("refBtn"); await p.click("run");
    p.run(`$("strength").value = "60"; onAdjust("strength");`); await wait(1500);
    check("Strength moved while Premiere still adds the effect: one effect", ours(c) === 1 && c.fx[0].v.Intensity === 60, c.fx);
  },
  async save() {
    const c = clip({ path: "/a.mov" }), p = premiere({ pr: { timeline: [c] }, engine: { handle(path) { if (path === "/library_add") return wait(100).then(() => ({ ok: true })); } } });
    await wait(50); await p.click("refBtn"); await Promise.all([p.click("lib-save"), p.click("lib-save")]);
    check("Save clicked twice saves once", p.calls("/library_add").length === 1 && p.el("lib-save").textContent === "Saved");
    await p.click("refBtn"); const s = p.click("lib-save"); p.pr.timeline = [clip({ path: "/b.mov" })]; await p.click("refBtn"); await s;
    check("a late answer does not mark another reference as saved", p.el("lib-save").textContent === "Save", p.el("lib-save").textContent);
  },
  async updates() {
    const e = { version: "0.0.2", latest: "0.0.3" }, a = premiere({ speed: 20, engine: e }); await wait(120);
    check("a panel that once failed to reinstall still gets the next update", a.calls("/update_now").length === 1);
    const b = premiere({ speed: 20, engine: { version: "0.0.2", latest: "0.0.2" } }); await wait(120);
    check("nothing newer: it asks for a restart, and says what to do if that does not help", /Version 0\.0\.2 is installed\..*installer again/.test(b.status()) && !b.calls("/update_now").length, b.status());
    const c = premiere({ speed: 20, engine: { latest: "0.0.2", handle: (path) => path === "/update_progress" && { ok: true, failed: true, msg: "declined" } } }); await wait(150);
    const before = c.calls("/update_now").length; await c.click("update-link"); await wait(60);
    check("a declined update waits for a click, and the click starts it", before === 0 && c.calls("/update_now").length === 1, [before, c.calls("/update_now").length, c.el("update-link").textContent]);
    const d = premiere({ speed: 20, pr: { timeline: [clip({ path: "/a.mov" })] }, engine: { latest: "0.0.1", handle: (path) => path === "/match_paths" && wait(400).then(() => ({ ok: true, rid: "r", views: {}, info: {} })) } });
    await wait(80); await d.click("refBtn"); await d.click("srcBtn"); const m = d.click("run"); await wait(30); d.eng.latest = "0.0.2"; await d.click("update-link");
    const during = d.calls("/update_now").length; await m; await wait(700);
    check("an update asked for during a match starts after it, once", during === 0 && d.calls("/update_now").length === 1, [during, d.calls("/update_now").length]);
    await d.click("refBtn");
    check("clicks during an update are answered", /Matching is paused until the update/.test(d.status()), d.status());
    d.eng.up = false; await wait(200);
    check("the engine restarting for an update is not shown as off", d.el("engine-state").textContent === "Ready", d.el("engine-state").textContent);
  },
  async lateEngine() {
    const p = premiere({ speed: 50, pr: { timeline: [clip({ path: "/a.mov" })] }, engine: { up: false } });
    await wait(60); await p.click("refBtn"); const none = p.el("refAsk").textContent;
    for (let i = 0; i < 100 && !/engine is off/i.test(p.status()); i++) await wait(50);
    const off = p.status(); p.eng.up = true; await wait(500);
    check("an engine started after the panel gave up is noticed: header, picture, saved looks, updates", /engine is off/i.test(off) && none === "No preview for this clip" && p.el("engine-state").textContent === "Ready" &&
      p.el("refImg").src === "data:x" && p.calls("/library_list").length > 0 && p.calls("/update_check").length === 1, [off, none, p.el("engine-state").textContent, p.log.map((l) => l[0])]);
  },
  async stories() {
    const say = async (info) => { const p = premiere({ pr: { timeline: [clip({ path: "/a.mov" })] }, engine: { handle: (path) => path === "/match_paths" && { ok: true, rid: "r", slot: 1, method: "scene", looks: [], views: {}, info } } });
      await wait(60); return [p.run("_story(" + JSON.stringify(info) + ")"), p.run("_untouched(" + JSON.stringify(info) + ")")]; };
    const a = await say({ kind: "scene", alike: true, sure: 1, changed: 0.2, confidence: "high" }), b = await say({ kind: "scene", alike: true, sure: 0, changed: 0.01, confidence: "low" }),
      c = await say({ kind: "scene", alike: true, sure: 1, changed: 8, confidence: "medium" }), d = await say({ kind: "scene", alike: true, sure: 0.5, changed: 5, confidence: "low" }), e = await say({ kind: "scene", alike: true, confidence: "high" });
    check("an unchanged picture is explained: already alike, or too different", /already have the same/.test(a[0]) && /left almost as it was/.test(b[0]) && a[1] && b[1] && !c[1] && /now have the same colour/.test(c[0]) && /held back/.test(d[0]) && /now have/.test(e[0]), [a, b, c, d, e]);
  },
  async offline() {
    const p = premiere({ engine: { handle: (path) => path === "/update_check" && { ok: false, version: "0.0.1", cached: true, error: "OSError: offline" } } });
    await wait(60); await p.click("update-link"); await wait(120);
    check("\"Check for updates\" without a connection does not say Up to date", !/up to date/i.test(p.el("update-link").textContent + p.status()), [p.el("update-link").textContent, p.status()]);
  },
  async messages() {
    const p = premiere({ pr: { timeline: [clip({ path: "/a.mov" })] }, engine: { home: "/Users/x/", handle: (path) => path === "/frame" && { ok: false, error: "'a.mov' was not found. Is its drive connected?" } } });
    await wait(80); const calm = p.status(); await p.click("srcBtn"); await wait(30);
    check("a clip that cannot be read is said when it is picked", /Can't read this clip\. 'a\.mov' was not found/.test(p.status()), p.status());
    const q = premiere({ engine: { home: "/Users/anna" } }); await wait(80);
    check("another user's engine on this computer is said, one's own is not", /Another user's colourMatik.*Log anna out/.test(q.status()) && !/Another/.test(calm), [calm, q.status()]);
  },
  async ae() {
    let a = afterEffects(), L = a.layer({ source: a.footage(), startTime: 3, inPoint: 15, outPoint: 20 }); a.comp.selectedLayers = [L];
    a.comp.time = 16; const on = a.pick().curT; a.comp.time = 2; const early = a.pick().curT; a.comp.time = 50; const late = a.pick().curT;
    check("After Effects: the playhead off the layer takes the middle of the part in use", on === 13 && early === 14.5 && late === 14.5, [on, early, late]);
    a = afterEffects(); L = a.layer({ source: Object.assign(a.footage({ conformFrameRate: 24, nativeFrameRate: 120 }), { duration: 50 }), outPoint: 50 }); a.comp.time = 20; a.comp.selectedLayers = [L];
    check("After Effects: a frame rate set in Interpret Footage", Math.abs(a.pick().curT - 4) < 1e-9, a.pick());
    a = afterEffects(); L = a.layer({ source: a.footage({ file: { fsName: "/m/render_0001.png" } }) }); a.comp.time = 8; a.comp.selectedLayers = [L];
    let r = a.pick(); check("After Effects: the right picture of an image sequence", r.path === "/m/render_0201.png" && r.curT === -1, r);
    a = afterEffects(); const adj = a.layer({ name: "Adjustment Layer 1", source: a.solid(), outPoint: 60 }); a.comp.selectedLayers = [adj];
    a.pick(true); a.call("cm_apply(41, 100, 1, 7, 'Adjustment Layer 1', " + adj.id + ")"); r = a.pick(true);
    check("After Effects: a second match of an adjustment layer is made without the first", a.shots.length === 2 && !a.shots[1].on && adj.fx[0].enabled && adj.fx[0].slot.value === 41 && r.matched && r.effects === 0, [a.shots, r]);
    a = afterEffects(); L = a.layer({ name: "first\u0003second", source: a.footage() }); a.comp.selectedLayers = [L, a.layer({ source: a.footage() })];
    r = a.pick(); check("After Effects: a soft line break in a layer's name, and two layers selected", r.layerName === "first\u0003second" && r.many === 2, r);
    a = afterEffects(); const one = a.layer({ source: a.footage() }); a.layer({ source: a.footage() }); a.comp.selectedLayers = [one]; const p = a.pick(true);
    a.layer({ source: a.footage() }); a.comp.layers.unshift(a.comp.layers.pop()); a.comp.layers.forEach((l, i) => (l.index = i + 1));
    a.call(`cm_apply(5, 100, ${p.layerIndex}, 7, 'clip.mov', ${p.layerId})`);
    check("After Effects: of layers with the same name the picked one is graded", a.comp.layers.map((l) => l.fx.length).join() === "0,1,0", a.comp.layers.map((l) => l.fx.length));
  },
  async cut() {
    const srv = http.createServer((q, s) => { s.writeHead(200, { "Content-Length": 5000 }); s.write('{"ok":true,'); setTimeout(() => s.socket.destroy(), 50); });
    await new Promise((r) => srv.listen(0, "127.0.0.1", r));
    const src = fs.readFileSync(ROOT + "/colourmatik-cep/client/main.js", "utf8"), body = src.slice(src.indexOf("function httpJSON"), src.indexOf("function postJSON"));
    const ctx = vm.createContext({ _http: { request: (o, f) => http.request(Object.assign({}, o, { port: srv.address().port }), f) }, _Buffer: Buffer, _engineLink() {} });
    vm.runInContext(body, ctx);
    const got = await Promise.race([vm.runInContext('httpJSON("GET","/x",null,1000)', ctx).then(() => "resolved", (e) => e.message), wait(3000).then(() => "still waiting")]);
    check("After Effects: a connection cut in the middle of an answer ends the wait", /stopped while it was answering/.test(got), got);
  },
};
(async () => {
  await Promise.all(Object.values(T).map((t) => t().catch((e) => check(t.name, false, e.stack))));
  console.log(fails ? `FAILED: ${fails}` : "ALL HOST CHECKS PASSED");
  process.exit(fails ? 1 : 0);
})();
