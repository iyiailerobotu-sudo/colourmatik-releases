# colourMatik 🎨

**Match the colours of one clip to another — accurately, and fully on your own machine.**

colourMatik recolours a **target** clip so its look matches a **reference** clip, and applies the
result as a real, named **`colourMatik`** effect inside Premiere Pro / After Effects — with a
built-in **Intensity** slider. Nothing is uploaded; every frame stays on your computer.

It recognises what is in both shots - the same wall, face, jacket, lamp - and gives those things the
same colour. The result is a smooth grade (exposure, white balance, black level, contrast,
saturation), so it cannot tear or blotch the picture.

> by **Sevki Bugra Ozbek** · [catheadai.com](https://catheadai.com)

---

## How it matches

| The two clips | What happens |
|---------------|--------------|
| Show the same place from different angles or distances | **Objects**: a vision model (DINOv2) finds the same things in both shots, and ten colourist controls are solved so that they match. |
| Are the very same frame (a clip and its graded copy) | Recognised automatically and matched pixel by pixel. |
| Have little in common | A careful, rough match, and the panel says so. When the engine cannot be sure at all, it leaves the clip as it is rather than spoil it. **Overall look** copies the mood of the reference instead. |

Nobody has to choose a mode. After a match the panel shows After / Before / Reference, says how sure it
is, and has sliders for strength, exposure, temperature, tint, contrast and saturation.

## How accurate?

The exam (`tests/eval_scene.py`): two shots of one set that a colourist has already matched. One of them is
given a wrong grade; the engine must bring it back. The number is the colour error that is left
(Oklab x100, mean of 52 pairs x 6 grades).

| | Error left |
|---|---|
| Doing nothing | 4.09 |
| Statistics matching (colourMatik 1.x; the usual "transfer the colour distribution" method) | 3.81 |
| **Scene matching (2.0)** | **1.81** |

---

## Install (macOS, Apple Silicon)

**Easiest — one file, double-click (notarized, no warnings):**
1. Download **[colourMatik-mac.zip](https://releases.catheadai.com/colourmatik/colourMatik-mac.zip)** (catheadai.com).
2. It unzips itself on download — double-click **colourMatik Installer**.
3. Enter your Mac password once. It installs in about a minute and says when it is ready.
   Then **restart Premiere Pro**.

It's signed and **notarized by Apple**, so it opens with no "unidentified developer" warning. Everything is in
that one file, the engine's own Python included: nothing else is downloaded. The engine starts by itself.

**Manual (from source):**

```bash
git clone https://github.com/iyiailerobotu-sudo/colourmatik-releases.git colourMatik
cd colourMatik
./setup.sh            # Python environment + packages (needs Python 3.11)
./install-panel.sh    # installs the Premiere UXP panel
./install-effect.sh   # installs the native colourMatik effect
```

Then **restart Premiere Pro**. The engine runs automatically after install; start it manually any time
with `./colourmatik-app`.

**Updating:** the panel updates itself in one click (it checks at most once a day). By hand: double-click
**`update.command`** (in the installed `~/colourMatik` folder) — it downloads the newest installer (one file,
from releases.catheadai.com), takes the program out of it and reinstalls. **Removing:** double-click **`uninstall.command`**.

## Install (Windows 10/11, x64)

**Easiest — one file, double-click (like the Mac installer):**
1. Download **[colourMatik-windows-setup.exe](https://releases.catheadai.com/colourmatik/colourMatik-windows-setup.exe)** (catheadai.com).
2. Double-click it. (If SmartScreen warns: *More info ▸ Run anyway* — the effect itself is
   CI-built from this repo.) The whole program is inside the Setup, the engine's own Python and
   ffmpeg included — nothing else is downloaded. It installs the engine, the Premiere and After
   Effects panels, the native effect, and engine autostart. Approve the one admin prompt
   (Premiere's shared plug-ins folder).
3. **Restart Premiere Pro** → *Window ▸ UXP Plugins ▸ colourMatik*.

**Updating:** the panel updates itself in one click (it checks at most once a day); by hand:
`windows\update-windows.cmd` — it downloads the newest Setup (one file, from releases.catheadai.com) and
installs the program inside it; every step logs to `%APPDATA%\colourMatik\update.log`. · **Removing:** `windows\uninstall-windows.cmd` ·
**Engine console (debug):** `windows\colourmatik-app.cmd`

*Building the installers:* Windows — `windows\setup\build-setup.ps1` (NSIS 3; packs the committed tree
into `colourMatik-windows-setup.exe`). macOS — `./mac/app/build-app.sh sign` on the Mac (packs it into
the notarized installer app as `payload.zip`).

*Publishing:* downloads and updates come from our Cloudflare R2 bucket, served at
`https://releases.catheadai.com/colourmatik/`: the installers under fixed names
(`colourMatik-windows-setup.exe`, `colourMatik-mac.zip`), then — last — `latest.json`
(`{version, mac: {url, size, sha256, version}, windows: {…}}`), which the website and the engines'
once-a-day update check read. How to upload: `tools/r2-upload/README.md` in the website repo. The GitHub
releases (`windows-latest` / `win-vX.Y.Z`, `darwin-latest` / `mac-vX.Y.Z`) are only a backup that lets
installs older than 1.8.3 — which still look there — find their way to an R2 version.

*Building the Windows effect yourself:* the `.aex` is compiled by the
[`windows-effect`](.github/workflows/windows-effect.yml) GitHub Action — run it manually and
paste a download URL for Adobe's **Windows** After Effects SDK zip (Adobe's license doesn't
allow us to bundle the SDK). The action reuses the SDK's own sample project, so Adobe's
official PiPL build steps apply unmodified.

## Use it

1. Open **Window ▸ UXP Plugins ▸ colourMatik**.
2. Select the **reference** clip on the timeline and click *Reference*; select the clip to change and click *Target*.
3. Click **Match**. The `colourMatik` effect is added to the target clip. Fine-tune it with the sliders.

**Match every clip on the timeline** does the same for all clips against one reference.

**Log footage:** choose the camera's format under *Camera format*. The reference may be log too, or a finished picture:
then the clip comes out finished as well, and needs no log conversion after the effect.

**Moving a project to another computer:** the effect on a clip holds only the number of its look. The looks
themselves are the `slot_*.cube` files in `~/Library/Application Support/colourMatik` (Mac) or
`%APPDATA%\colourMatik` (Windows). Copy them along with the project, before you match anything there
(looks made on the other computer can have the same numbers), or match again.

There's also a headless CLI: `./colourmatik-cli target.mp4 reference.mp4 -o match.cube`.

---

## How it works

- **Engine** (`colourmatik/`) — a local FastAPI server that does the matching and bakes a
  33³/65³ `.cube` LUT. Runs on `http://127.0.0.1:8765`; the `.cube` also works in DaVinci Resolve / FCP.
- **Panels** (`panel/`) — one source for Premiere (UXP) and After Effects (CEP); `python3 panel/build.py` writes
  `colourmatik-uxp/` and `colourmatik-cep/` and stamps the version from `version.json`.
- **Native effect** (`colourmatik-fx/`) — a real After Effects–SDK effect that applies the LUT with a
  built-in Intensity slider (C++ source + the pre-built Mac and Windows effects).

Run the tests with `PYTHONPATH=. ./.venv/bin/python tests/run_tests.py`.

## Credits & third-party

- **DINOv2** ViT-S/14 (Meta, Apache-2.0) — the vision model; ships with the engine (`colourmatik/models/LICENSE-dinov2`).
- The matching network (`colourmatik/models/shotmatch.npz`) was trained for colourMatik on photos of the public COCO
  data set. No user footage was used.
- **YuNet** (OpenCV Zoo, MIT) — face detection.
- Classical transport after Reinhard (2001) and Pitié & Kokaram (Monge–Kantorovich / IDT).

Personal tool by **Sevki Bugra Ozbek** — [catheadai.com](https://catheadai.com).
