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

/* ---- Read the selected clip: timeline first (so we can grab the track item
 * for applying an effect AND its used in/out segment), then the bin (path only). */
async function getSelected() {
  const project = await ppro.Project.getActiveProject();
  if (!project) throw new Error("No project is open.");

  const seq = await project.getActiveSequence();
  let noFile = false;            // a timeline clip is selected, but it has no media file
  if (seq) {
    const tsel = await seq.getSelection();
    const clips = tsel ? await tsel.getTrackItems() : [];
    for (const c of clips) {
      // Skip AUDIO track items of linked clips when the API can tell us — applying
      // a video effect to an audio component chain fails cryptically. When the
      // media-type API is unavailable, fall back to the old duck-typing unchanged.
      try {
        if (typeof c.getMediaType === "function" && ppro.Constants && ppro.Constants.MediaType
            && ppro.Constants.MediaType.AUDIO !== undefined) {
          const mt = await c.getMediaType();
          if (String(mt) === String(ppro.Constants.MediaType.AUDIO)) continue;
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
          // The segment actually used in the edit (source-media seconds). Long
          // source files hold many scenes — sampling only this range is what
          // makes the match reflect the shot you're grading.
          let inS = null, outS = null, atS = null;
          try {
            const ti = await c.getInPoint();
            const to = await c.getOutPoint();
            if (ti && typeof ti.seconds === "number" && isFinite(ti.seconds)) inS = ti.seconds;
            if (to && typeof to.seconds === "number" && isFinite(to.seconds)) outS = to.seconds;
            if (inS != null && outS != null && outS - inS < 0.04) { inS = null; outS = null; }
          } catch (e) {}
          // "Take the colour from the frame I am showing": if the playhead sits
          // on this clip, capture the exact SOURCE time under it.
          try {
            const pos = await seq.getPlayerPosition();
            const posS = pos && typeof pos.seconds === "number" ? pos.seconds
                        : (typeof pos === "number" ? pos / 254016000000 : null);
            const ts = await c.getStartTime();
            const te = await c.getEndTime();
            const startS = ts && typeof ts.seconds === "number" ? ts.seconds : null;
            const endS = te && typeof te.seconds === "number" ? te.seconds : null;
            if (posS != null && startS != null && endS != null &&
                posS >= startS && posS < endS && inS != null) {
              // SEQUENCE seconds x clip speed = SOURCE seconds. A 119.54% clip
              // sampled without this reads a frame ~20% earlier than the one on
              // screen (field case) - the whole match then describes the wrong
              // moment. Speed unavailable or remapped/reversed -> drop the
              // playhead capture entirely and let the in/out range sampling
              // (which is speed-agnostic) take over.
              let speed = 1.0;
              try {
                if (typeof c.getSpeed === "function") {
                  const sp = await c.getSpeed();
                  const v = (sp && typeof sp.value === "number") ? sp.value
                          : (typeof sp === "number" ? sp : null);
                  if (v != null && isFinite(v)) speed = v;
                }
              } catch (e) {}
              if (speed > 0) {
                atS = inS + (posS - startS) * speed;
                // Clamp inside the used segment: a slowed clip's sequence
                // offset can otherwise run past the out-point into leader /
                // the next scene of the source file.
                if (outS != null && atS > outS - 0.02) atS = Math.max(inS, outS - 0.02);
              }
              // speed <= 0 (reversed) -> atS stays null: range sampling instead.
            }
          } catch (e) {}
          return { path: p, trackItem: c, inS, outS, atS };
        }
      }
    }
  }
  // Never fall through to whatever is highlighted in the Project panel: that is
  // another clip, and only the small picture would show it.
  if (noFile) return { path: null, title: "Can't use this.", message: "This item has no media file: nested sequences, titles and adjustment layers can't be read. Select a normal clip." };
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

async function ensureEffect(project, trackItem) {
  const chain = await trackItem.getComponentChain();
  let fx = await findEffect(project, chain);
  if (fx) return fx;
  const names = await ppro.VideoFilterFactory.getMatchNames();
  const mn = names.find((n) => CM_RE.test(n));
  if (!mn) throw new Error("colourMatik effect not installed — restart Premiere once after installing it.");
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
 * hangs holds the next one up for 5 s at most. */
let _applying = Promise.resolve();
function applyEffect(trackItem, slot, intensityPct) {
  const run = _applying.then(() => _applyEffect(trackItem, slot, intensityPct));
  _applying = Promise.race([run.catch(() => {}), _sleep(5000)]);
  return run;
}
async function _applyEffect(trackItem, slot, intensityPct) {
  const project = await ppro.Project.getActiveProject();
  const fx = await ensureEffect(project, trackItem);
  if (!fx) throw new Error("couldn't add the colourMatik effect");
  const values = { "Match Slot": slot, "Intensity": intensityPct };
  if (!setEffectParams(project, fx, values)) throw new Error("couldn't set effect params");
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
        let inS = null, outS = null;
        try {
          const a = await c.getInPoint(); const b = await c.getOutPoint();
          if (a && isFinite(a.seconds)) inS = a.seconds;
          if (b && isFinite(b.seconds)) outS = b.seconds;
        } catch (e) {}
        clips.push({ id: clips.length, path: p, inS, outS, trackItem: c });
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
  name: "Premiere Pro", item: "clip",
  startHint: _isWindows() ? "Click \"colourMatik Engine\" in the Start menu. This panel notices by itself." : "",
  async pick() {
    const s = await getSelected();
    return s.path ? { path: s.path, at: typeof s.atS === "number" ? s.atS : null, start: s.inS, end: s.outS, item: s.trackItem }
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

