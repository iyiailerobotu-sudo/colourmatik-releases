/* colourMatik - After Effects (CEP) panel.
 * BUILT by panel/build.py from panel/aftereffects.js + panel/core.js: edit those.
 * Talks to the local engine at 127.0.0.1:8765 through Node http (no CORS) and
 * drives the native "colourMatik" effect through jsx/host.jsx. */
"use strict";
var cs = new CSInterface();
// host.jsx is loaded again on every panel open, so its updates need no restart.
try {
  var _jsxPath = cs.getSystemPath(SystemPath.EXTENSION).replace(/\\/g, "/") + "/jsx/host.jsx";
  cs.evalScript('$.evalFile("' + _jsxPath + '")');
} catch (e) {}
var LOCAL_VERSION = "2.0.2";
var _req = (typeof require !== "undefined") ? require : (typeof cep_node !== "undefined" ? cep_node.require : null);
var _Buffer = (typeof Buffer !== "undefined") ? Buffer : (typeof cep_node !== "undefined" ? cep_node.Buffer : null);
var _http = _req ? _req("http") : null;

/* ---- transport --------------------------------------------------------------- */
function httpJSON(method, path, payload, ms) {
  return new Promise(function (resolve, reject) {
    if (!_http) return reject(new Error("This panel needs After Effects' Node support."));
    var body = payload != null ? JSON.stringify(payload) : null, headers = {}, late = false;
    if (body != null) { headers["Content-Type"] = "application/json"; headers["Content-Length"] = _Buffer.byteLength(body); }
    var r = _http.request({ host: "127.0.0.1", port: 8765, path: path, method: method, headers: headers }, function (res) {
      var buf = ""; res.setEncoding("utf8");
      res.on("data", function (d) { buf += d; });
      res.on("aborted", function () { reject(new Error("The engine stopped while it was answering. Try again.")); });
      res.on("end", function () {
        _engineLink(true);
        var j = null; try { j = JSON.parse(buf); } catch (e) {}
        if (res.statusCode < 300 || (j && j.error)) resolve(j || {});
        else reject(new Error("The engine answered with an error (" + res.statusCode + ")."));
      });
    });
    r.on("error", function () {
      if (late) return reject(new Error("The engine is taking too long to answer. Try again in a moment."));
      _engineLink(false);
      reject(new Error("The colourMatik engine is not running. Click \"Start engine\" below."));
    });
    r.setTimeout(ms || 30000, function () { late = true; r.destroy(new Error("timeout")); });
    if (body != null) r.write(body);
    r.end();
  });
}
function postJSON(path, payload, ms) { return httpJSON("POST", path, payload, ms); }
function getJSON(path, ms) { return httpJSON("GET", path, null, ms); }

/* single-quote a value for embedding inside an evalScript() source string */
function jsArg(s) {
  return "'" + String(s == null ? "" : s)
    .replace(/\\/g, "\\\\")
    .replace(/'/g, "\\'")
    .replace(/[\u0000-\u001F\u2028\u2029]/g, function (ch) {
      return "\\u" + ("000" + ch.charCodeAt(0).toString(16)).slice(-4);
    }) + "'";
}

/* ---- ExtendScript bridge -------------------------------------------------- */
function evalHost(call) {
  return new Promise(function (resolve) {
    cs.evalScript(call, function (raw) {
      if (raw === "EvalScript error." || raw == null) { resolve({ ok: false, message: "After Effects script error." }); return; }
      var j = null; try { j = JSON.parse(raw); } catch (e) {}
      resolve(j || { ok: false, message: "Bad response from After Effects." });
    });
  });
}


var HOST = {
  name: "After Effects", item: "layer", startHint: "", allClips: null,
  pick: async function (side) {
    var s = await evalHost("cm_getSelectedSourcePath(" + (side === "src") + ")");
    if (!s.ok) return { path: null, message: s.message };
    return { path: s.path, name: s.layerName || null, at: (typeof s.curT === "number" && s.curT >= 0) ? s.curT : null, start: null, end: null,
             layer: s.layerIndex || 0, comp: s.compId || 0, layerName: s.layerName || null, layerId: s.layerId || 0,
             many: s.many || 1, effects: s.effects || 0, matched: !!s.matched, exact: !!s.exact };
  },
  home: async function () { return _req("os").homedir(); },
  canApply: function (clip) { return !!(clip && clip.layer); },
  apply: async function (clip, slot, strength) {
    var r = await evalHost("cm_apply(" + parseInt(slot, 10) + ", " + (parseInt(strength, 10) || 0) + ", " + clip.layer + ", " + clip.comp + ", " + jsArg(clip.layerName) + ", " + (clip.layerId || 0) + ")");
    if (!r.ok) throw new Error(r.message || "After Effects did not accept the effect.");
  },
  openUrl: function (u) { cs.openURLInDefaultBrowser(u); },
  startEngine: async function () {
    try {
      var cp = _req("child_process"), os = _req("os"), home = os.homedir();
      if (os.platform() === "win32") {
        var root = home + "\\colourMatik\\", py = root + ".venv\\Scripts\\pythonw.exe";
        if (!_req("fs").existsSync(py)) return "The engine's Python is missing";
        cp.spawn(py, ["-I", root + "windows\\keeper.py"], { cwd: root, detached: true, stdio: "ignore" }).unref();
      }
      else cp.spawn("/usr/bin/open", [home + "/colourMatik/mac/colourMatik Engine.app"], { detached: true, stdio: "ignore" }).unref();
      return "";
    } catch (e) { return _err(e); }
  },
  /* After an update the new panel files are already on disk, so reloading the
   * page is the restart - but only once they really carry the new version. */
  reloadInto: function (version) {
    try {
      var js = _req("fs").readFileSync(cs.getSystemPath(SystemPath.EXTENSION).replace(/\\/g, "/") + "/client/main.js", "utf8");
      if (js.indexOf('LOCAL_VERSION = "' + version + '"') < 0) return false;
      setStatus("Updated to version " + version + ".", "Reloading the panel.", "done");
      setTimeout(function () { window.location.reload(); }, 1500);
      return true;
    } catch (e) { return false; }
  }
};

/* ==== colourMatik panel: everything both hosts share ========================
 * Built by panel/build.py into colourmatik-uxp/main.js (Premiere Pro) and
 * colourmatik-cep/client/main.js (After Effects). Edit it in panel/, never in
 * the built files. The host file above provides HOST, getJSON and postJSON.
 *
 * What the user does: pick a reference, pick a target, Match. The engine finds
 * out by itself whether the two shots share a frame, a place or nothing at all;
 * the panel shows the result, says how sure it is, and offers corrections. */
const $ = (id) => document.getElementById(id);
const SITE_URL = "https://catheadai.com";
const TRIMS = ["exposure", "temperature", "tint", "contrast", "saturation"];
const state = { ref: null, target: null, rid: null, slot: null, matchTarget: null, views: null, tab: "after", look: null, looks: [] };
let _runGen = 0;            // a newer match invalidates everything an older one still wants to do
let _bakeTimer = null, _bakeGen = 0;
let _lookRev = 0, _lookDone = 0;    // changes the user made to the look / the last one that was written for the clip
let _busy = "";             // "pick" | "match" | "all" | "update" | "engine": one job at a time
const _sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const _err = (e) => String((e && e.message) || e);
const _baseName = (p) => (p ? String(p).split(/[\\/]/).pop() : "");
const _show = (id, on) => { $(id).className = String($(id).className || "").replace(/\s*\bhidden\b/g, "") + (on ? "" : " hidden"); };

function setStatus(label, msg, kind) {
  $("status-state").textContent = label;
  $("status-msg").textContent = msg;
  $("status").className = kind || "idle";
}
const _off = {};
function refreshRun() {
  _off.run = !(state.ref && state.target) || !!_busy;
  _off.all = !state.ref || !!_busy;
  $("run").className = "btn" + (_busy === "match" || _busy === "update" ? " loading" : _off.run ? " off" : "");
  $("run-all").className = "btn" + (_off.all ? " off" : "") + (HOST.allClips ? "" : " hidden");
}

/* ---- progress --------------------------------------------------------------
 * The bar is a picture the engine draws (/bardata): Premiere mis-renders
 * layered layouts, but a data-URL image at its natural size is always right. */
const CHAM_FRAMES = 18;
let _barTimer = null, _barBusy = false, _barFrame = 0, _barPct = 0, _jobTimer = null;
async function _barStep() {
  if (_barBusy) return;
  _barBusy = true;
  _barFrame = (_barFrame + 1) % CHAM_FRAMES;
  try {
    const j = await getJSON("/bardata?pct=" + _barPct.toFixed(2) + "&f=" + _barFrame, 2500);
    if (j && j.img) { $("prog-img").src = j.img; if (_barTimer) $("prog-img").style.display = "block"; }
  } catch (e) {} finally { _barBusy = false; }
}
function _barStart() { _barPct = 0; if (!_barTimer) _barTimer = setInterval(_barStep, 140); }
function _barStop() {
  if (_barTimer) clearInterval(_barTimer);
  if (_jobTimer) clearInterval(_jobTimer);
  _barTimer = _jobTimer = null;
  $("prog-img").style.display = "none";
  $("run-label").textContent = "Match";
}
function _barFollow(jobId) {
  _barStart();
  $("run-label").textContent = "Reading the clips";
  let polling = false;
  _jobTimer = setInterval(async () => {
    _barPct = Math.min(0.97, _barPct + 0.008);          // never looks frozen inside a stage
    if (polling) return;
    polling = true;
    try {
      const j = await getJSON("/progress/" + jobId, 4000);
      if (j && typeof j.pct === "number" && _jobTimer) { _barPct = Math.max(_barPct, j.pct); if (j.msg) $("run-label").textContent = j.msg; }
    } catch (e) {} finally { polling = false; }
  }, 220);
}

/* ---- the two shots --------------------------------------------------------- */
function _sizeCards() {
  if (state.rid) _sizeBig(state.tab);
  for (const id of ["refPic", "srcPic"]) {
    const w = $(id).clientWidth || $(id).offsetWidth || 0;
    if (w > 40) $(id).style.height = Math.round((w - 2) * 9 / 16) + 2 + "px";
  }
}
const NO_PREVIEW = "No preview for this clip";
async function _fillCard(side, clip) {
  $(side + "Name").textContent = clip.name || _baseName(clip.path);
  $(side + "Btn").className = "shot set" + (side === "ref" ? " left" : "");
  $(side + "Ask").textContent = "Loading the frame";
  _show(side + "Img", false); _show(side + "Ask", true);
  let j = null;
  try { j = await postJSON("/frame", { path: clip.path, at: clip.at, start: clip.start, end: clip.end }, 45000); } catch (e) { j = { error: _err(e) }; }
  if ((side === "ref" ? state.ref : state.target) !== clip) return;      // another clip was picked meanwhile
  if (j && j.img) { $(side + "Img").src = j.img; _show(side + "Ask", false); _show(side + "Img", true); }
  else {
    $(side + "Ask").textContent = NO_PREVIEW;
    if (j && j.error && _engineUp && !_busy) setStatus("Can't read this " + HOST.item + ".", j.error, "error");   // why, before Match is clicked
  }
}
const _oneFrame = (c) => typeof c.at === "number" || c.exact === true;
async function _pick(side) {
  if (_busy === "update") return setStatus("Updating colourMatik.", "Matching is paused until the update is done.", "busy");
  if (_busy) return;
  const word = side === "ref" ? "reference" : "target";
  _busy = "pick"; refreshRun();                       // Match must not start with the clip this replaces
  const slow = setTimeout(() => setStatus("Reading the " + HOST.item + ".", "", "busy"), 400);
  try {
    let clip = null;
    try { clip = await Promise.race([HOST.pick(side), _sleep(60000).then(() => { throw new Error(HOST.name + " did not answer. Try again."); })]); }
    finally { clearTimeout(slow); _busy = ""; refreshRun(); }
    if (!clip || !clip.path) return setStatus((clip && clip.title) || "Nothing selected.", (clip && clip.message) || "Select the " + word + " " + HOST.item + ", then click the " + word + " card.", "error");
    if (side === "ref") { state.ref = clip; _show("lib-save", true); $("lib-save").textContent = "Save"; }
    else { state.target = clip; _closeResult(); }
    refreshRun();
    if (side === "src" && !HOST.canApply(clip)) setStatus("Target set.", "It is not on the timeline, so the match can be shown but not applied. Select it on the timeline to apply it.", "idle");
    else if (_note(side, clip)) setStatus(state.ref && state.target ? "Ready." : "Note.", _note(side, clip), "idle");
    else if (state.ref && state.target) setStatus("Ready.", _oneFrame(state.ref) && _oneFrame(state.target) ? "The frame under the playhead is the one that is matched." : "The playhead is not on both clips, so several moments of each are used.", "idle");
    else setStatus("", side === "ref" ? "Now select the " + HOST.item + " to change and click Target." : "Now select the " + HOST.item + " with the look you want and click Reference.", "idle");
    await _fillCard(side, clip);
  } catch (e) { setStatus("Error.", _err(e), "error"); }
}
/* What the user could not guess from the picture. The hosts say how many clips are
 * selected, and whether the clip has effects: colourMatik reads the clip's own file. */
function _note(side, clip) {
  if (clip.many > 1) return clip.many + " " + HOST.item + "s are selected. Only " + (clip.name || _baseName(clip.path)) + " is used.";
  if (side === "ref" && (clip.effects || clip.matched)) return "This " + HOST.item + " has effects. Its original colours are used, without them. To copy the finished look, export it and use that file.";
  if (side === "src" && clip.effects) return "This " + HOST.item + " already has effects. They stay on and change the result: switch them off for an exact match.";
  return "";
}
const captureRef = () => _pick("ref");
const captureSrc = () => _pick("src");

/* ---- saved references ------------------------------------------------------ */
async function loadLibrary() {
  try {
    const j = await getJSON("/library_list", 8000);
    const box = $("library");
    box.innerHTML = "";
    if (!j || !j.ok || !j.items || !j.items.length) { box.className = "hidden"; return; }
    for (const it of j.items) {
      const d = document.createElement("div"), img = document.createElement("img"), x = document.createElement("div");
      d.className = "lib-item"; d.title = it.name; img.src = it.thumb; x.className = "lib-x"; x.textContent = "\u00d7"; x.title = "Remove";
      d.appendChild(img); d.appendChild(x);
      d.addEventListener("click", () => {
        if (_busy) return;
        state.ref = { path: it.path, name: it.name, at: typeof it.at === "number" ? it.at : null, start: null, end: null };
        _show("lib-save", false);
        refreshRun();
        setStatus(state.target ? "Ready." : "", state.target ? "Reference set from your saved looks." : "Now select the " + HOST.item + " to change and click Target.", "idle");
        _fillCard("ref", state.ref);
      });
      x.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        try {
          const r = await postJSON("/library_del", { id: it.id }, 8000);
          if (r && r.error) setStatus("Not removed.", r.error, "error");
        } catch (e) {}
        loadLibrary();
      });
      box.appendChild(d);
    }
    box.className = "";
  } catch (e) {}
}
/* The second the card shows: the playhead, or the middle of the part in use. */
const _cardTime = (c) => typeof c.at === "number" ? c.at : (typeof c.start === "number" && c.end > c.start) ? (c.start + c.end) / 2 : null;
async function saveRefToLibrary(ev) {
  if (ev && ev.stopPropagation) ev.stopPropagation();                    // the card behind it picks a clip
  const ref = state.ref, say = (t) => { if (state.ref === ref) $("lib-save").textContent = t; };
  if (!ref || $("lib-save").textContent !== "Save") return;
  say("Saving");
  try {
    const j = await postJSON("/library_add", { path: ref.path, t: _cardTime(ref) }, 20000);
    if (!j || !j.ok) throw new Error((j && j.error) || "the engine did not answer");
    say("Saved");
    loadLibrary();
  } catch (e) { say("Save"); setStatus("Not saved.", _err(e), "error"); }
}

/* ---- the result ------------------------------------------------------------ */
function _closeResult() { _lookDone = _lookRev; if (_bakeTimer) { clearTimeout(_bakeTimer); _bakeTimer = null; } state.rid = null; state.looks = []; state.slot = null; state.views = null; state.matchTarget = null; _show("result", false); _reviewHide(); }
function _tab(name) {
  state.tab = name;
  for (const t of ["after", "before", "reference"]) $("tab-" + t).className = "tab" + (t === name ? " on" : "");
  if (state.views && state.views[name]) $("big").src = state.views[name];
  _sizeBig(name);
}
/* A tall picture would push the sliders off the panel: no taller than wide. */
function _sizeBig(name) {
  const box = $("result").clientWidth || $("result").offsetWidth || 0, v = state.views || {};
  const ar = (name === "reference" ? v.reference_ratio : v.ratio) || 16 / 9;
  if (box > 40) $("big").style.width = Math.round(Math.min(box, box * 0.8 * ar)) + "px";
}
const _TRUST = { high: "Strong match", medium: "Good match", low: "Check this one" };
function _openResult(j) {
  const info = j.info || {}, looks = (j.looks || []).map((l) => l.key);
  state.rid = j.rid; state.views = j.views || {}; state.look = j.method; state.looks = looks;
  $("trust").textContent = _untouched(info) ? (_already(info) ? "Already alike" : "Left as it was") : _TRUST[info.confidence] || "";
  $("trust").className = info.confidence || "";
  _show("looks", looks.indexOf("scene") >= 0 && looks.indexOf("grade") >= 0);
  _markLook(j.method);
  _resetAdjust();
  _show("result", true);
  _tab("after");
  _reviewShow();
}
/* The engine leaves a clip alone when it already matches, and when the two shots
 * share too little to be sure. "Matched" over an unchanged picture explains nothing. */
const _untouched = (info) => info.kind === "scene" && typeof info.changed === "number" && info.changed < 0.7;
const _already = (info) => info.alike === true && info.sure === 1;
function _story(info) {
  if (!info || !info.kind) return "";
  if (info.notice) return info.notice;
  if (info.kind === "same frame") return "Both clips show the same frame, so it was matched pixel by pixel.";
  if (_untouched(info)) return _already(info) ? "These shots already have the same colours, so almost nothing was changed."
    : "These shots share too little to match them safely, so the clip was left almost as it was. Try Overall look, or another moment of either clip.";
  if (info.sure < 1) return "The shots only agree on a part of the colours, so the match was held back. Another moment of either clip may give more.";
  if (info.alike === false) return "These shots have little in common, so this is a rough match. Overall look may suit them better.";
  return info.confidence === "low" ? "The shots differ a lot. Compare After with Reference and fine-tune it below."
                                   : "The same things in both shots now have the same colour.";
}

/* Puts a look on a clip. Premiere can answer late although the look is on, so
 * the panel waits six seconds at most - and still hears what came of it: a late
 * failure is said (onFail), and an old call that lands after a newer one is
 * followed by the newest look again. */
async function _put(target, slot, pct, onFail) {
  let late = false;
  const going = HOST.apply(target, slot, pct);
  going.then(() => {
    const now = _num("strength");
    if (late && target === state.matchTarget && (state.slot !== slot || now !== pct)) HOST.apply(target, state.slot, now).catch(onFail);
  }, (e) => { if (late) onFail(e); });
  await Promise.race([going, _sleep(6000).then(() => { late = true; })]);
}

/* ---- Match ----------------------------------------------------------------- */
async function _matchClips(target, ref, jobId) {
  const j = await postJSON("/match_paths", {
    source_path: target.path, reference_path: ref.path, mode: "auto", tf: $("tf").value || "sRGB", frames: 5,
    source_in: target.start, source_out: target.end, source_at: target.at,
    reference_in: ref.start, reference_out: ref.end, reference_at: ref.at, job_id: jobId || null, preview: false,
  }, 300000);
  if (!j || !j.ok) throw new Error((j && j.error) || "the engine did not answer");
  return j;
}
async function run() {
  if (_busy || !state.ref || !state.target) return;
  const gen = ++_runGen, target = state.target, ref = state.ref;         // this match belongs to these clips
  const jobId = Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  _busy = "match"; _closeResult(); refreshRun();
  setStatus("", "", "busy");
  _barFollow(jobId);
  try {
    const j = await _matchClips(target, ref, jobId);
    if (gen !== _runGen) return;
    const slot = await postJSON("/effect_lut", { rid: j.rid }, 30000);
    if (gen !== _runGen) return;
    if (!slot || !slot.ok) throw new Error((slot && slot.error) || "the look could not be written");
    const old = !j.views;                                                // a 1.x engine that has not restarted into the update
    if (!old) _openResult(j);
    state.slot = slot.slot; state.matchTarget = target;
    if (HOST.canApply(target)) {
      const lost = (e) => { if (gen === _runGen) setStatus("Not applied.", _err(e), "error"); };
      try { await _put(target, slot.slot, 100, lost); } catch (e) { return lost(e); }
      if (gen !== _runGen) return;
      setStatus("Matched.", old ? "The engine is still the old version, so the result cannot be shown or corrected here. Click Restart engine, then match again." : _story(j.info), "done");
    } else setStatus("Matched, not applied.", "Select the target on the timeline, click Target and match again to put it on the clip.", "done");
  } catch (e) {
    if (gen === _runGen) setStatus("Not matched.", _err(e), "error");
  } finally {
    if (gen === _runGen) { _busy = ""; _barStop(); refreshRun(); }
  }
}

/* ---- corrections -----------------------------------------------------------
 * While a slider moves, the picture follows (a dry run in the engine, no file
 * written); when it rests, the look is written and the clip gets it. Strength
 * is the effect's own Intensity, so it needs no new look at all. */
let _seeBusy = false, _seeAgain = false;
const _num = (id) => { const v = parseInt($(id).value, 10); return isFinite(v) ? v : (id === "strength" ? 100 : 0); };
function _trims() { const t = {}; for (const k of TRIMS) if (_num(k)) t[k] = _num(k); return t; }
function _labels() {
  $("val-strength").textContent = _num("strength") + "%";
  for (const k of TRIMS) $("val-" + k).textContent = (_num(k) > 0 ? "+" : "") + _num(k);
}
function _resetAdjust() { $("strength").value = 100; for (const k of TRIMS) $(k).value = 0; _labels(); }
async function _see() {
  if (!state.rid) return;
  if (_seeBusy) { _seeAgain = true; return; }
  _seeBusy = true;
  const rid = state.rid;
  try {
    const j = await postJSON("/effect_lut", { rid: rid, trims: _trims(), strength: _num("strength") / 100, dry: true }, 8000);
    if (j && j.after && rid === state.rid) { state.views.after = j.after; if (state.tab === "after") $("big").src = j.after; }
  } catch (e) {} finally { _seeBusy = false; if (_seeAgain) { _seeAgain = false; _see(); } }
}
function onAdjust(which) {
  _labels();
  if (state.tab !== "after") _tab("after");
  _see();
  if (which !== "strength") _lookRev++;
  if (_bakeTimer) clearTimeout(_bakeTimer);
  _bakeTimer = setTimeout(() => _bake(), which === "strength" ? 120 : 300);
}
/* Brings the clip up to date: true when it is, false when that failed (and was
 * said), null when something newer took over. The look is written only when it
 * changed since the last write; a change made while one is being written counts
 * as a change, so it cannot be lost. */
async function _bake() {
  if (!state.rid || !state.matchTarget) return null;
  if (_bakeTimer) { clearTimeout(_bakeTimer); _bakeTimer = null; }
  const gen = ++_bakeGen, rev = _lookRev, rid = state.rid, target = state.matchTarget;
  try {
    if (rev !== _lookDone) {
      const body = { rid: rid, trims: _trims(), strength: _num("strength") / 100 };
      if (state.looks.indexOf(state.look) >= 0) body.variant = state.look;
      const j = await postJSON("/effect_lut", body, 30000);
      if (rid !== state.rid || gen !== _bakeGen) return null;            // a newer correction or match owns the clip
      if (!j || !j.ok) throw new Error(j && /unknown rid/.test(j.error) ? "This match is no longer open in the engine. Click Match again." : (j && j.error) || "the engine did not answer");
      _lookDone = rev;
      state.slot = j.slot; state.views.after = j.after;
      if (state.tab === "after") $("big").src = j.after;
    }
    if (HOST.canApply(target)) await _put(target, state.slot, _num("strength"), (e) => { if (rid === state.rid) setStatus("Not applied.", _err(e), "error"); });
    return true;
  } catch (e) {
    if (rid !== state.rid || gen !== _bakeGen) return null;
    setStatus("Not applied.", _err(e), "error");
    return false;
  }
}
function _resetOne(id) { $(id).value = id === "strength" ? 100 : 0; onAdjust(id); }
function _markLook(key) {
  state.look = key;
  $("look-scene").className = "pick first" + (key === "scene" ? " on" : "");
  $("look-grade").className = "pick last" + (key === "grade" ? " on" : "");
}
async function switchLook(key) {
  if (!state.rid || state.look === key) return;
  const before = state.look;
  _markLook(key); _tab("after");
  _lookRev++;
  const ok = await _bake();
  if (ok === false && state.look === key) _markLook(before);             // still the old look: the button must work again
  if (ok) setStatus("Matched.", key === "scene" ? "Matched by the things both shots show." : "Only the overall look was copied.", "done");
}

/* ---- every clip on the timeline (Premiere) ---------------------------------
 * Shots that look alike share one look, so nothing jumps at the cuts. */
async function matchAll() {
  if (_busy || !state.ref || !HOST.allClips) return;
  const ref = state.ref;
  _busy = "all"; _closeResult(); refreshRun();
  const label = $("run-all-label");
  try {
    label.textContent = "Reading the timeline";
    const all = await HOST.allClips(), same = (a, b) => a === b || Math.abs(a - b) < 0.001;
    if (!all.length) throw new Error("There are no video clips on this timeline.");
    // The reference has its look already: it must not change under the user.
    const clips = all.filter((c) => !(ref.item && c.path === ref.path && (ref.start == null || (same(c.start, ref.start) && same(c.end, ref.end)))));
    if (!clips.length) throw new Error("The reference is the only clip on this timeline.");
    let applied = 0, unsure = 0, told = false, why = "";
    const groups = [];
    for (let k = 0; k < clips.length; k += 60) {                           // the engine sorts 60 at a time
      label.textContent = "Sorting " + clips.length + " clips";
      const g = await postJSON("/group_shots", { items: clips.slice(k, k + 60).map((c, i) => ({ id: k + i, path: c.path, "in": c.start, out: c.end })) }, 120000);
      if (!g || !g.ok) throw new Error((g && g.error) || "the clips could not be read");
      if (g.failed && g.failed.length) why = "the file could not be read (is its drive connected?)";
      for (const one of g.groups) groups.push(one);
    }
    const say = () => {
      const missed = clips.length - applied;
      setStatus(applied ? "Matched " + applied + " of " + clips.length + " clips." : "Not matched.", (unsure ? unsure + " of them share little with the reference: check those. " : "") +
        (missed ? (applied ? missed + (missed > 1 ? " were" : " was") + " left as before: " : "") + (why || "the host did not accept the change") : ""), applied ? "done" : "error");
    };
    for (let k = 0; k < groups.length; k++) {
      label.textContent = "Matching " + (k + 1) + " of " + groups.length;
      const members = groups[k].map((i) => clips[i]).filter(Boolean);
      const lead = members.reduce((a, b) => ((b.end || 0) - (b.start || 0) > (a.end || 0) - (a.start || 0) ? b : a), members[0]);
      try {
        const j = await _matchClips({ path: lead.path, start: lead.start, end: lead.end, at: null }, ref);
        const s = await postJSON("/effect_lut", { rid: j.rid }, 30000);
        if (!s || !s.ok) throw new Error((s && s.error) || "the look could not be written");
        if (j.info && j.info.confidence === "low") unsure += members.length;
        for (const m of members) { try { await _put(m, s.slot, 100, (e) => { applied--; why = _err(e); if (told && !_busy && !state.rid) say(); }); applied++; } catch (e) { why = _err(e); } }
      } catch (e) { why = _err(e); }
    }
    told = true; say();
  } catch (e) { setStatus("Not matched.", _err(e), "error"); }
  finally { _busy = ""; label.textContent = "Match every clip on the timeline"; refreshRun(); }
}

/* ---- "Report this match" ----------------------------------------------------
 * A match that came out wrong is the most useful thing a user can hand over:
 * the engine keeps the pictures, the look and every number it decided by in a
 * folder on this computer. Nothing is sent anywhere. */
let _reviewFolder = "";
function _reviewHide() { _show("review-link", false); _show("review-show", false); $("review-link").textContent = "Report this match"; _reviewFolder = ""; }
function _reviewShow() { _reviewHide(); _show("review-link", true); }
async function saveForReview() {
  if (!state.rid || $("review-link").textContent !== "Report this match") return;
  $("review-link").textContent = "Saving";
  try {
    const j = await postJSON("/report_bad", { rid: state.rid }, 60000);
    if (!j || !j.ok) throw new Error((j && j.error) || "the engine did not answer");
    _reviewFolder = j.folder;
    $("review-link").textContent = "Saved";
    _show("review-show", true);
    setStatus("Saved on this computer.", "The pictures, the look and the engine's numbers are in one folder. Nothing was sent anywhere.", "done");
  } catch (e) { $("review-link").textContent = "Report this match"; setStatus("Not saved.", _err(e), "error"); }
}
async function showReviewFolder() { try { await postJSON("/reveal", { path: _reviewFolder }, 10000); } catch (e) {} }

/* ---- updates ----------------------------------------------------------------
 * The engine knows the newest release (it asks once a day) and runs the
 * updater; this panel only starts it and follows its progress. */
let updateReady = false, _updateLater = null;
function semverGt(a, b) {
  const x = String(a).split("."), y = String(b).split(".");
  for (let i = 0; i < 3; i++) { const p = +x[i] || 0, q = +y[i] || 0; if (p !== q) return p > q; }
  return false;
}
async function _version(ms) {
  try { const j = await getJSON("/version", ms || 2500); return j && j.version ? j : null; } catch (e) { return null; }
}
/* Two people logged in on one computer: only the first one's engine runs, and it
 * writes the looks into that person's folder, where this one's effect never looks. */
async function _foreignEngine(v) {
  let me = "";
  try { me = await HOST.home(); } catch (e) {}
  const plain = (p) => String(p).replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  if (!v || !v.home || !me || plain(v.home) === plain(me)) return false;
  setStatus("Another user's colourMatik is running.", "Matches would not show on your clips. Log " + _baseName(v.home) + " out of this computer, then click \"Start engine\".", "error");
  return true;
}
async function _engineVersion() { const v = await _version(3000); return v ? v.version : LOCAL_VERSION; }
/* A newer release always wins: a panel that once failed to reinstall used to ask
 * for a restart for ever, and never looked for the next version. */
async function _latestRelease(force) {
  const j = await getJSON("/update_check" + (force ? "?force=1" : ""), 20000);
  if (!j || !j.ok) throw new Error((j && j.error) || "no answer");
  return j;
}
function _sayRestart(v) {
  $("update-link").textContent = "Restart " + HOST.name;
  setStatus("Version " + v + " is installed.", "Quit " + HOST.name + " and open it again to load the new panel. If this message stays, run the colourMatik installer again.", "done");
}
/* What there is to do: { from, to } to update, { restart } when the engine is newer
 * than this panel (installed, but the host still runs the old one from memory). */
async function _updateNeed(force) {
  const have = await _engineVersion();
  let j = null, bad = null;
  try { j = await _latestRelease(force); } catch (e) { bad = e; }
  if (j && j.version && semverGt(j.version, have)) return { from: have, to: j.version };
  if (semverGt(have, LOCAL_VERSION)) return { restart: have };
  if (bad) throw bad;
  return {};
}
async function runSelfUpdate(fromVersion) {
  if (_busy === "update") return;
  if (_busy) {                                                           // never restart the engine mid-match
    $("update-link").textContent = "Update waits for the match";
    if (_updateLater) clearTimeout(_updateLater);
    _updateLater = setTimeout(() => runSelfUpdate(fromVersion), 5000);
    return;
  }
  _updateLater = null;
  _busy = "update"; refreshRun(); _barStart();
  const el = $("update-link");
  let label = "Updating";
  try {
    const r = await postJSON("/update_now", {}, 8000);
    if (!r || !r.ok) throw new Error((r && r.error) || "the engine could not start the update");
    setStatus("Updating colourMatik.", "You can keep editing. Matching is paused until it is done. On Windows, approve the admin prompt.", "busy");
    const t0 = Date.now();
    let pct = 0.02, msg = "Starting";
    while (Date.now() - t0 < 15 * 60 * 1000) {
      await _sleep(900);
      let failed = null;
      try {
        const p = await getJSON("/update_progress", 2500);
        if (p && p.failed) failed = p.msg || "the updater reported a failure";
        else if (p && typeof p.pct === "number") { pct = Math.max(pct, p.pct); if (p.msg) msg = p.msg; }
      } catch (e) {}                                                     // the engine is restarting
      if (failed) { const fe = new Error(failed); fe.fromUpdater = true; throw fe; }
      _barPct = pct;
      $("run-label").textContent = "Updating " + Math.round(pct * 100) + "%: " + msg;
      el.textContent = "Updating " + Math.round(pct * 100) + "%";
      const v = await _version(2500);
      if (v && v.version !== fromVersion) {
        _barPct = 1; label = "Updated";
        el.textContent = "Updated to v" + v.version;
        if (!HOST.reloadInto(v.version))
          setStatus("Updated to version " + v.version + ".", "The new engine is running. Restart " + HOST.name + " to load the new panel.", "done");
        return;
      }
    }
    throw new Error("timed out");
  } catch (e) {
    setStatus("Update couldn't finish.", _err(e) + (e.fromUpdater ? "" : ". It may still be running: check again in a minute."), "error");
    el.textContent = "Update failed, try again";
    label = "Match"; updateReady = true;
  } finally {
    $("run-label").textContent = label;
    setTimeout(() => { _busy = ""; _barStop(); refreshRun(); }, 1500);
  }
}
async function checkForUpdates() {
  const el = $("update-link");
  if (_busy === "update") return;
  if (updateReady) { updateReady = false; runSelfUpdate(await _engineVersion()); return; }
  el.textContent = "Checking";
  try {
    const need = await _updateNeed(true);
    if (need.restart) return _sayRestart(need.restart);
    if (need.to) { el.textContent = "Installing v" + need.to; runSelfUpdate(need.from); }   // one click installs
    else el.textContent = "Up to date";
  } catch (e) { el.textContent = "Check failed"; }
}
/* Once per panel open, when the engine answers. An update that failed (or whose
 * admin prompt was declined) waits for a click instead of asking at every open. */
let _autoChecked = false;
async function autoUpdateCheck() {
  _autoChecked = true;
  try {
    const need = await _updateNeed(false);
    if (need.restart) return _sayRestart(need.restart);
    if (!need.to) return;
    let last = null;
    try { last = await getJSON("/update_progress", 2500); } catch (e) {}
    if (last && last.failed) { updateReady = true; $("update-link").textContent = "Update to v" + need.to; return; }
    runSelfUpdate(need.from);
  } catch (e) {}
}

/* ---- the engine ------------------------------------------------------------- */
let _engineUp = null;       // every answer and every refused connection sets it, so the header is never out of date
function _engineLink(up) {
  if (up === _engineUp || (!up && _busy === "update")) return;             // an update restarts it: that is not "off"
  const back = up && _engineUp === false;
  _engineUp = up;
  $("engine-link").textContent = up ? "Restart engine" : "Start engine";
  $("engine-link").className = "link" + (up ? "" : " down");
  $("engine-dot").className = up ? "up" : "down";
  $("engine-state").textContent = up ? "Ready" : "Engine is off";
  if (!back) return;                                                     // it came back: fetch what was missed
  loadLibrary();
  if (state.ref && $("refAsk").textContent === NO_PREVIEW) _fillCard("ref", state.ref);
  if (state.target && $("srcAsk").textContent === NO_PREVIEW) _fillCard("src", state.target);
  if (!_autoChecked) autoUpdateCheck();
}
async function engineControl() {
  if (_busy) return;
  _busy = "engine"; refreshRun();
  try {
    if (await _version(2500)) {
      setStatus("Restarting the engine.", "", "busy");
      let r = null;
      try { r = await postJSON("/restart", {}, 20000); } catch (e) { r = { error: _err(e) }; }
      if (!r || !r.ok) return setStatus("The engine could not restart.", (r && r.error) || "It did not answer.", "error");
      await _sleep(2500);                                                 // let the old engine go first
    } else {
      setStatus("Starting the engine.", HOST.startHint || "", "busy");
      const err = await HOST.startEngine();
      if (err) return setStatus("The engine could not start.", err + ". Run the colourMatik installer again, or restart the computer.", "error");
    }
    for (let i = 0; i < 90; i++) {
      if (await _version(2000)) { _engineLink(true); setStatus("The engine is running.", "", "done"); loadLibrary(); return; }
      await _sleep(1000);
    }
    _engineLink(false);
    setStatus("The engine did not start.", "Run the colourMatik installer again, or restart the computer.", "error");
  } finally { _busy = ""; refreshRun(); }
}

/* ---- start ------------------------------------------------------------------- */
$("refAsk").textContent = "Select a " + HOST.item + ", then click here";
$("srcAsk").textContent = "Select a " + HOST.item + ", then click here";
$("srcName").textContent = "The " + HOST.item + " to change";
$("version").textContent = "Version " + LOCAL_VERSION;
const _on = (id, ev, f) => $(id).addEventListener(ev, f);
_on("refBtn", "click", captureRef);
_on("srcBtn", "click", captureSrc);
_on("lib-save", "click", saveRefToLibrary);
_on("run", "click", run);
_on("run-all", "click", matchAll);
for (const t of ["after", "before", "reference"]) _on("tab-" + t, "click", () => _tab(t));
for (const k of ["strength"].concat(TRIMS)) { _on(k, "input", () => onAdjust(k)); _on("lab-" + k, "dblclick", () => _resetOne(k)); }
_on("reset", "click", () => { _resetAdjust(); onAdjust("exposure"); });
_on("look-scene", "click", () => switchLook("scene"));
_on("look-grade", "click", () => switchLook("grade"));
_on("update-link", "click", checkForUpdates);
_on("engine-link", "click", engineControl);
_on("review-link", "click", saveForReview);
_on("review-show", "click", showReviewFolder);
_on("site-link", "click", () => HOST.openUrl(SITE_URL));
try { if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("resize", _sizeCards); } catch (e) {}
_sizeCards();
refreshRun();
setStatus("", "Pick the look you want, then the " + HOST.item + " to change.", "idle");

/* The engine needs a moment after login, an install or an update. */
(async function engineWait() {
  for (let i = 0; ; i++) {
    const v = await _version(2500);
    if (v) {
      _engineLink(true); _sizeCards(); loadLibrary();
      if (!(await _foreignEngine(v)) && i > 0 && !_busy) setStatus("Ready.", "Pick the look you want, then the " + HOST.item + " to change.", "idle");
      if (!_autoChecked) autoUpdateCheck();
      return;
    }
    if (i === 0) { $("engine-state").textContent = "Starting"; setStatus("The engine is starting.", "This takes up to half a minute after login or an update.", "busy"); }
    if (i === 40) {
      _engineUp = null; _engineLink(false);                               // the header still says "Starting"
      setStatus("The engine is off.", "Click \"Start engine\" below. If that does not help, run the colourMatik installer again.", "error");
    }
    await _sleep(i < 40 ? 3000 : 10000);                                  // started later (Windows: from the Start menu): noticed too
  }
})();
