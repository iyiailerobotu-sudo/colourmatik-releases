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
var LOCAL_VERSION = "@VERSION@";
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

