/* colourMatik - Premiere Pro (UXP) panel.
 * BUILT by panel/build.py from panel/premiere.js + panel/core.js: edit those.
 * Engine: the local colourMatik service at http://127.0.0.1:8765. */
const ppro = require("premierepro");
const uxp = require("uxp");
const SERVER = "http://127.0.0.1:8765";
const LOCAL_VERSION = "@VERSION@";

/* ---- transport: a stuck engine must never freeze the panel ------------------ */
async function _ask(method, path, payload, ms) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), ms || 30000);
  const opts = { method: method, cache: "no-cache", signal: ctrl.signal };
  if (payload != null) { opts.headers = { "Content-Type": "application/json" }; opts.body = JSON.stringify(payload); }
  let res;
  try { res = await fetch(SERVER + path, opts); }
  catch (e) {
    if (e && e.name === "AbortError") throw new Error("The engine is taking too long to answer. Try again in a moment.");
    _engineLink(false);
    throw new Error("The colourMatik engine is not running. Click \"Start engine\" below.");
  } finally { clearTimeout(t); }
  _engineLink(true);
  const j = await res.json().catch(() => null);
  if (!res.ok && !(j && j.error)) throw new Error("The engine answered with an error (" + res.status + ").");
  return j;
}
function getJSON(path, ms) { return _ask("GET", path, null, ms); }
function postJSON(path, payload, ms) { return _ask("POST", path, payload, ms); }

/* The part of its file a timeline clip shows, in the file's own seconds: long source
 * files hold many scenes, and only this one is being graded. speed: file seconds per
 * sequence second, -1 when reversed. Premiere has been seen to give the in and out
 * points of a retimed clip divided by its speed: then they are as far apart as the
 * clip is long on the timeline, and are put back. */
async function usedPart(c) {
  const sec = async (f) => { try { const t = await c[f](); return t && isFinite(t.seconds) ? t.seconds : null; } catch (e) { return null; } };
  let inS = await sec("getInPoint"), outS = await sec("getOutPoint"), speed = 1;
  const start = await sec("getStartTime"), end = await sec("getEndTime");
  try {
    const sp = await c.getSpeed(), v = sp && typeof sp.value === "number" ? sp.value : sp;
    if (typeof v === "number" && isFinite(v) && v) speed = v;
  } catch (e) {}
  if (inS != null && outS != null && start != null && end > start && Math.abs(Math.abs(speed) - 1) > 0.01) {
    const long = (outS - inS) / (end - start), v = Math.abs(speed);
    if (Math.abs(long - 1) < Math.abs(long - v) * 0.2) { inS *= v; outS *= v; }
  }
  try { if (Number(await c.isSpeedReversed())) speed = -1; } catch (e) {}
  if (inS != null && outS != null && outS - inS < 0.04) inS = outS = null;
  return { inS, outS, start, end, speed };
}

/* ---- Read the selected clip: timeline first (so we can grab the track item
 * for applying an effect AND its used in/out segment), then the bin (path only). */
async function getSelected() {
  const project = await ppro.Project.getActiveProject();
  if (!project) throw new Error("No project is open.");

  const seq = await project.getActiveSequence();
  let noFile = false, sound = false;   // selected on the timeline: something without a media file / a sound clip
  if (seq) {
    const tsel = await seq.getSelection();
    const clips = tsel ? await tsel.getTrackItems() : [];
    const found = [];
    for (const c of clips) {
      // Skip AUDIO track items of linked clips when the API can tell us — applying
      // a video effect to an audio component chain fails cryptically. When the
      // media-type API is unavailable, fall back to the old duck-typing unchanged.
      try {
        if (typeof c.getMediaType === "function" && ppro.Constants && ppro.Constants.MediaType
            && ppro.Constants.MediaType.AUDIO !== undefined) {
          const mt = await c.getMediaType();
          if (String(mt) === String(ppro.Constants.MediaType.AUDIO)) { sound = true; continue; }
        }
      } catch (e) {}
      if (typeof c.getComponentChain === "function") {      // video clip on the timeline
        let p = null;
        try {
          const clip = ppro.ClipProjectItem.cast(await c.getProjectItem());
          p = clip ? await clip.getMediaFilePath() : null;
        } catch (e) {}
        if (!p) noFile = true;
        if (p) {
          const u = await usedPart(c);
          // "Take the colour from the frame I am showing": if the playhead sits
          // on this clip, the exact SOURCE second under it. Reversed: the range.
          let atS = null;
          try {
            const pos = await seq.getPlayerPosition();
            const posS = pos && typeof pos.seconds === "number" ? pos.seconds
                        : (typeof pos === "number" ? pos / 254016000000 : null);
            if (posS != null && u.start != null && u.end != null && posS >= u.start && posS < u.end && u.inS != null && u.speed > 0) {
              atS = u.inS + (posS - u.start) * u.speed;
              // Clamp inside the used segment: a slowed clip's sequence offset can
              // otherwise run past the out-point into the next scene of the file.
              if (u.outS != null && atS > u.outS - 0.02) atS = Math.max(u.inS, u.outS - 0.02);
            }
          } catch (e) {}
          found.push({ path: p, trackItem: c, inS: u.inS, outS: u.outS, atS });
        }
      }
    }
    if (found.length) return Object.assign(found[0], { many: found.length }, await effectsOn(project, found[0].trackItem));
  }
  // Never fall through to whatever is highlighted in the Project panel: that is
  // another clip, and only the small picture would show it.
  if (noFile) return { path: null, title: "Can't use this.", message: "This item has no media file: nested sequences, titles and adjustment layers can't be read. Select a normal clip." };
  if (sound) return { path: null, title: "Can't use this.", message: "Only sound is selected. Select the video clip." };
  const sel = await ppro.ProjectUtils.getSelection(project);
  const items = sel ? await sel.getItems() : [];
  for (const it of items) {
    const clip = ppro.ClipProjectItem.cast(it);
    if (clip) { const p = await clip.getMediaFilePath(); if (p) return { path: p, trackItem: null, inS: null, outS: null }; }
  }
  return { path: null, trackItem: null, inS: null, outS: null };
}

/* ---- Auto-apply the match as our native "colourMatik" effect --------------
 * The engine bakes the accurate 33^3 LUT into a slot file (/effect_lut); we add
 * the colourMatik effect to the target clip and point its "Match Slot" param at
 * that slot. The effect's own Intensity param dials strength live (0..200%), so
 * intensity changes never touch the engine — instant, and inside the effect. -
 * API notes: getComponentCount/getComponentAtIndex/getParamCount/getParam/
 * displayName are SYNC (inside lockedAccess); getMatchName is ASYNC (await
 * OUTSIDE the lock); writes go createKeyframe(raw)->createSetValueAction(kf,true). */
const CM_RE = /colourMatik/i;   // Premiere exposes it as "AE.catheadai colourMatik"

async function findEffect(project, chain) {
  const comps = [];
  project.lockedAccess(() => { const n = chain.getComponentCount(); for (let i = 0; i < n; i++) comps.push(chain.getComponentAtIndex(i)); });
  for (const c of comps) { let mn = ""; try { mn = await c.getMatchName(); } catch (e) {} if (CM_RE.test(mn)) return c; }
  return null;
}

/* Does the clip carry effects besides the two every clip has, and is ours on it? */
async function effectsOn(project, trackItem) {
  const r = { effects: 0, matched: false };
  try {
    const chain = await trackItem.getComponentChain(), comps = [];
    project.lockedAccess(() => { const n = chain.getComponentCount(); for (let i = 0; i < n; i++) comps.push(chain.getComponentAtIndex(i)); });
    for (const c of comps) {
      const mn = String(await c.getMatchName() || "");
      if (CM_RE.test(mn)) r.matched = true;
      else if (mn && !/ADBE (Vector )?(Motion|Opacity|Geometry)/i.test(mn)) r.effects++;
    }
  } catch (e) {}
  return r;
}

async function ensureEffect(project, trackItem) {
  const chain = await trackItem.getComponentChain();
  let fx = await findEffect(project, chain);
  if (fx) return fx;
  const names = await ppro.VideoFilterFactory.getMatchNames();
  const mn = names.find((n) => CM_RE.test(n));
  if (!mn) throw new Error("Premiere has not loaded the colourMatik effect yet. Quit Premiere and open it again.");
  const comp = await ppro.VideoFilterFactory.createComponent(mn);
  project.lockedAccess(() => { project.executeTransaction((ca) => ca.addAction(chain.createAppendComponentAction(comp)), "colourMatik: add effect"); });
  return await findEffect(project, chain);
}

function setEffectParams(project, fx, values) {
  let ok = false;
  project.lockedAccess(() => {
    const pmap = {};
    const pc = fx.getParamCount();
    for (let i = 0; i < pc; i++) { const p = fx.getParam(i); const dn = (p && p.displayName) || ""; if (dn && !(dn in pmap)) pmap[dn] = p; }
    ok = project.executeTransaction((ca) => {
      for (const [name, raw] of Object.entries(values)) { const p = pmap[name]; if (!p) continue; ca.addAction(p.createSetValueAction(p.createKeyframe(raw), true)); }
    }, "colourMatik: set params");
  });
  return ok;
}

/* One at a time: two overlapping calls both found no effect on the clip and both
 * added one (moving Strength while Premiere was still adding it). A call that
 * hangs holds the next one up for 20 s at most. */
let _applying = Promise.resolve();
function applyEffect(trackItem, slot, intensityPct) {
  const run = _applying.then(() => _applyEffect(trackItem, slot, intensityPct));
  _applying = Promise.race([run.catch(() => {}), _sleep(20000)]);
  return run;
}
async function _applyEffect(trackItem, slot, intensityPct) {
  const project = await ppro.Project.getActiveProject();
  if (!project) throw new Error("No project is open.");
  const fx = await ensureEffect(project, trackItem);
  if (!fx) throw new Error("Premiere did not add the colourMatik effect.");
  const values = { "Match Slot": slot, "Intensity": intensityPct };
  if (!setEffectParams(project, fx, values)) throw new Error("Premiere did not accept the effect's settings.");
  return true;
}

async function getAllVideoClips() {
  const project = await ppro.Project.getActiveProject();
  if (!project) throw new Error("No project is open.");
  const seq = await project.getActiveSequence();
  if (!seq) throw new Error("Open a sequence first.");
  const clips = [];
  let trackCount = 0;
  try { trackCount = await seq.getVideoTrackCount(); } catch (e) { trackCount = 0; }
  for (let ti = 0; ti < trackCount; ti++) {
    let track = null;
    try { track = await seq.getVideoTrack(ti); } catch (e) { continue; }
    if (!track) continue;
    let items = [];
    try {
      if (typeof track.getTrackItems === "function") {
        // 1 = CLIP track items; second arg: include empty
        items = await track.getTrackItems(1, false);
      }
    } catch (e) { items = []; }
    for (const c of items || []) {
      try {
        if (typeof c.getComponentChain !== "function") continue;   // not a video clip
        const pi = await c.getProjectItem();
        const clip = ppro.ClipProjectItem.cast(pi);
        const p = clip ? await clip.getMediaFilePath() : null;
        if (!p) continue;
        const u = await usedPart(c);
        clips.push({ id: clips.length, path: p, inS: u.inS, outS: u.outS, trackItem: c });
      } catch (e) {}
    }
  }
  return clips;
}
async function _homeDir() {
  try { const os = require("os"); if (os.homedir && os.homedir()) return os.homedir(); } catch (e) {}
  try {   // fallback: the plugin's data folder lives under the user's home
    const p = (await uxp.storage.localFileSystem.getDataFolder()).nativePath || "";
    const m = p.match(/^(.*?)[\\/](Library|AppData)[\\/]/);
    if (m) return m[1];
  } catch (e) {}
  return "";
}
function _isWindows() {
  try { return /^win/i.test(require("os").platform()); } catch (e) { return false; }
}

const HOST = {
  name: "Premiere Pro", item: "clip", home: _homeDir,
  startHint: _isWindows() ? "Click \"colourMatik Engine\" in the Start menu. This panel notices by itself." : "",
  async pick() {
    const s = await getSelected();
    return s.path ? { path: s.path, at: typeof s.atS === "number" ? s.atS : null, start: s.inS, end: s.outS, item: s.trackItem, many: s.many, effects: s.effects, matched: s.matched }
      : (s.message ? { title: s.title, message: s.message } : null);
  },
  canApply: (clip) => !!(clip && clip.item),
  apply: (clip, slot, strength) => applyEffect(clip.item, slot, strength),
  async allClips() { return (await getAllVideoClips()).map((c) => ({ path: c.path, start: c.inS, end: c.outS, item: c.trackItem })); },
  async openUrl(u) { try { await uxp.shell.openExternal(u); } catch (e) {} },
  /* This panel cannot run commands. On the Mac it opens the small starter app
   * from the program folder. On Windows it cannot even do that - Premiere hides
   * a panel whose manifest asks to launch programs (tests/test_manifest.py) -
   * so it points at the Start menu entry Setup adds. */
  async startEngine() {
    if (_isWindows()) return "";
    const home = await _homeDir();
    if (!home) return "The program folder was not found";
    try { return (await uxp.shell.openPath(home + "/colourMatik/mac/colourMatik Engine.app", "Starts colourMatik's colour engine on this Mac.")) || ""; }
    catch (e) { return _err(e); }
  },
  reloadInto: () => false,          // Premiere loads panels when it starts
};

