"""Builds both panels from the one source in this folder.

    python3 panel/build.py            write the panels and colourMatik.ccx
    python3 panel/build.py --check    exit 1 if a built file is out of date

Premiere Pro : colourmatik-uxp/{index.html, main.js} and colourMatik.ccx (flat zip)
After Effects: colourmatik-cep/client/{index.html, main.js}
The version comes from version.json and is stamped into every other place that
carries it (both manifests, both panels, the engine).
"""
import io, json, re, sys, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
UXP, CEP = ROOT / "colourmatik-uxp", ROOT / "colourmatik-cep" / "client"


def outputs() -> dict:
    rd = lambda n: (HERE / n).read_text(encoding="utf-8")
    version = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))["version"]
    page, core = rd("index.html"), rd("core.js")

    def stamped(path, *patterns):
        t = path.read_text(encoding="utf-8")
        for pat in patterns:
            t, n = re.subn(pat, lambda m: m.group(1) + version + m.group(2), t, count=1)
            assert n == 1, f"no version stamp in {path}"
        return t
    xml = ROOT / "colourmatik-cep" / "CSXS" / "manifest.xml"
    return {UXP / "manifest.json": stamped(UXP / "manifest.json", r'("version": ")[^"]+(")'),
            xml: stamped(xml, r'(ExtensionBundleVersion=")[^"]+(")', r'(\.panel" Version=")[^"]+(")'),
            ROOT / "colourmatik" / "__init__.py": stamped(ROOT / "colourmatik" / "__init__.py", r'(__version__ = ")[^"]+(")'),
            UXP / "index.html": page.replace("  <!--HOST-->\n", ""),
            UXP / "main.js": rd("premiere.js").replace("@VERSION@", version) + core,
            CEP / "index.html": page.replace("<!--HOST-->", '<script src="CSInterface.js"></script>'),
            CEP / "main.js": rd("aftereffects.js").replace("@VERSION@", version) + core}


def ccx(files: dict) -> dict:
    d = {"manifest.json": files[UXP / "manifest.json"].encode(),
         "index.html": files[UXP / "index.html"].encode(), "main.js": files[UXP / "main.js"].encode()}
    d.update({f"cham{i:02d}.png": (UXP / f"cham{i:02d}.png").read_bytes() for i in range(18)})
    return d


def main() -> int:
    files = outputs()
    pack, want = UXP / "colourMatik.ccx", ccx(files)
    try:
        with zipfile.ZipFile(pack) as z:
            have = {n: z.read(n) for n in z.namelist()}
    except Exception:
        have = {}
    stale = [str(p.relative_to(ROOT)) for p, t in files.items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    if have != want:
        stale.append(str(pack.relative_to(ROOT)))
    if "--check" in sys.argv:
        print("out of date: " + ", ".join(stale) if stale else "panels are up to date")
        return 1 if stale else 0
    for p, t in files.items():
        p.write_text(t, encoding="utf-8", newline="\n")
    if have != want:
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
            for n, b in want.items():
                z.writestr(zipfile.ZipInfo(n, (2026, 1, 1, 0, 0, 0)), b, zipfile.ZIP_DEFLATED)
        pack.write_bytes(bio.getvalue())
    print("built: " + (", ".join(stale) or "nothing changed"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
