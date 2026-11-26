# xTool Job Export — Design

Date: 2026-11-26
Branch: `Beta_8.998`
Status: Approved with review changes (mark diameter setting, pre-etch mark drilling order,
alignment pauses in all G-code, separate mark/outline colour layers, region-pad count)

## Intent

The user has an **xTool M2** diode laser. It is driven by **xTool Studio**, which imports
SVG/DXF/images, not G-code — so the existing Laser plugin (`ToolLaser`, GRBL G-code for
LaserGRBL) cannot feed it.

The PCB process stays the same as before, split across two machines:

- **xTool M2 (laser):** FR4 copper board coated with matte black spray paint. The laser
  burns the paint away wherever copper must be etched off. The board is then etched.
- **CNC 3018 (drilling + outline):** drills holes and scores/cuts the outline so the board
  snaps out.

Rollout is staged by the user: (1) isolation + etching tests, (2) pad power tests,
(3) outline scoring (laser scores, then CNC scores so the board can be broken out).

Goal: **one panel and one button** that turns a board's Gerber/Excellon files into a
folder of files that open directly in xTool Studio (laser) and on the CNC (G-code), all
sharing **one origin defined by two registration marks**, so the two machines — and the
two sides of a double-sided board — line up.

## The user's seven requirements (verbatim intent)

1. **xTool job export.** One button writes a folder per board: laser SVG, legend SVG, drill
   file and outline G-code, all from one shared origin.
2. **SVG rules.** Millimetre units with a matching viewBox, Y axis flipped, no background
   rectangle, text as paths, bottom layers mirrored.
3. **Colour per operation.** One pure colour each for pad clearance, trace isolation,
   outline and fiducials — eight colours at most.
4. **Hybrid isolation.** Flashed pads become filled rings (engrave). Traces become stroked
   offset lines (score). Never merged into one shape.
5. **Laser tool settings.** Default width 0.05 mm, step 0.04 mm, target gap 0.2–0.3 mm,
   all editable.
6. **Fiducials.** Two tooling holes in opposite corners, added to both the SVG and the
   drill file. *(Revised in review: diameter is a setting tied to a bit the user owns,
   default 3.175 mm, not a fixed 2 mm.)*
7. **Test patterns.** A 100 mm scale check and a trace-and-gap test from 0.1 to 0.4 mm.

Added in conversation:

8. **Guided registration.** Export must walk the user through placing the two marks. They
   are where the CNC is aligned, and where the board is re-aligned after flipping a
   double-sided board. The marks (holes/targets and their lines) must be in **every** file.
9. **Both flip methods.** "Align by eye" (default; diagonal opposite corners) **and**
   "pin jig" (marks placed on the flip axis so the holes drop back onto the same pins).

## Goals

- New plugin, laser-vocabulary only, separate from `ToolLaser` (which stays unchanged).
- Output that imports into xTool Studio with correct physical size and no clean-up.
- Single-sided and double-sided boards.
- Geometry logic in a GUI-free core with headless tests.

## Non-goals (v1)

- Writing xTool Studio's native project format, or driving the machine directly.
- Laser power/speed inside the SVG (Studio sets these per layer/colour; we only record
  recommended values in the job notes).
- Full copper clearing / raster fill of large areas — isolation only (copper stays
  everywhere except the gaps).
- Solder-mask or pad-opening workflow (stage 2 pad tests use the pad-clearance colour and
  the test patterns; a dedicated mask process is future work).
- Tcl command / Job Automation step (planned follow-up on top of the core; see Approaches).
- DXF output.

## Anti-goals (fails even if it "works")

- SVG that imports at the wrong size, upside down, or with travel moves drawn as cuts
  (the defect in the earlier generic-export test file).
- Pad rings and trace lines merged into one shape — the user must be able to give them
  different power/passes in Studio.
- Any file missing the two registration marks, or files whose marks don't coincide.
- A bottom side that doesn't line up with the drilled holes after flipping.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | New dedicated plugin `ToolXTool` + pure core module `xtool_core.py`; drill/outline G-code produced through FlatCAM's existing CNCJob/drilling machinery with the user's normal CNC preprocessor. | Clean, testable, leaves LaserGRBL tool untouched. Cost: a second laser entry in the Plugins menu. |
| B | Add an "xTool M2" mode to `ToolLaser`. | One entry point, but `ToolLaser` is built around one object → one G-code file; the xTool job is multi-layer, multi-file, shared origin. Would muddle both. |
| C | Tcl command + Job Automation step only. | Scriptable, but no panel to iterate width/step/gap during testing. Better as a later layer on A. |

User picked **A**.

## User-facing design

### Entry point

`appPlugins/ToolXTool.py`, class `ToolXTool(AppTool)`, `pluginName = "xTool Job"`.
Registered like every plugin: instantiated in `App.__init__`, exported from
`appPlugins/__init__.py`, menu action via `install()`. Shortcut: pick an unused
`Ctrl+Alt+<key>` after auditing existing shortcuts (Alt+J collision history).

### Panel

```
┌─ xTool Job ─────────────────────────────────────┐
 Board name     [ SmartPowerMonitor        ]
 ── Layers ──
 Top copper     [ ...-F_Cu.gbr        ▼ ]
 Bottom copper  [ (none)              ▼ ]   ← set = double-sided
 Top legend     [ ...-F_Silkscreen    ▼ ]   (optional)
 Bottom legend  [ (none)              ▼ ]   (optional)
 Outline        [ ...-Edge_Cuts.gbr   ▼ ]
 Drills         [ ...-PTH.drl         ▼ ]   (optional, multi-select later)

 ── Laser (xTool) ──
 Line width     [ 0.050 ] mm
 Step           [ 0.040 ] mm
 Isolation gap  [ 0.250 ] mm   (recommended 0.20–0.30)

 ── Registration marks ──  ① Step 1 of export
 Flip method    (•) Align by eye   ( ) Pin jig
 Flip direction (•) Left–right     ( ) Top–bottom
 Mark A   X [  -3.00 ]  Y [  -3.00 ]  [ Pick on canvas ]
 Mark B   X [  77.40 ]  Y [  56.90 ]  [ Pick on canvas ]
 Margin   [ 3.0 ] mm   Mark dia [ 3.175 ▼ ] mm   [ Suggest marks ]
 ✓ Marks set — flip line x = 37.20

 ── CNC (drill + outline) ──
 Preprocessor   [ GRBL_11 ▼ ]
 Drill  Z cut [-1.8]  Feed [100]  Spindle [10000]
 Outline Z score [-0.5]  Depth/pass [0.25]  Feed [150]  Tool dia [0.8]

 Output folder  [ N:\...\xtool_jobs     ] [ … ]
 [ Export xTool Job ]          (disabled until marks set)
 [ Export Test Patterns ]
└─────────────────────────────────────────────────┘
```

### Guided registration flow

1. When the plugin opens (or Top copper/Outline changes), it **suggests** two marks and
   draws them on the canvas (both graphics backends, via the app's tool-shape layer):
   - **Align by eye:** diagonal opposite corners of the board bounds, offset outward by
     `margin` (bottom-left and top-right). This matches requirement 6.
   - **Pin jig:** both marks on the flip axis — for left–right flip, on the vertical line
     through the board's centre, one `margin` below and one `margin` above the board; for
     top–bottom flip, on the horizontal centre line, left and right of the board.
2. User accepts, edits coordinates, or clicks **Pick on canvas** and clicks a spot
   (same mouse-release hook pattern as `ToolDblSided.on_pick_hole`).
3. Validation (blocks export with a clear message):
   - both marks set; distance between them ≥ 20 mm;
   - neither mark inside the board outline (warn if within 1 mm of copper);
   - Pin jig: both marks lie on the flip axis (within 0.01 mm) — editing one mark in
     this mode constrains it to the axis.
4. The status line shows the computed flip line.

### Flip axis and mirroring (double-sided)

- **Align by eye:** flip line = the line midway between the marks, perpendicular to the
  flip direction (left–right ⇒ vertical line `x = (xA + xB)/2`). Bottom files are mirrored
  about it; their marks are drawn at the mirrored positions — exactly where the physical
  holes end up after the user flips the board about that same direction. The user then
  re-aligns on the two holes (position + rotation).
- **Pin jig:** the flip line passes through both marks, so mirroring maps each mark onto
  itself; the holes drop back onto the same pins.
- All bottom-side SVGs (bottom copper, bottom legend) are mirrored. Top-side SVGs and all
  G-code are not.

### Output folder

`<output>/<board>/`:

| File | Content |
|---|---|
| `<board>_top_laser.svg` | Top copper isolation (pad rings + trace lines) + outline + marks |
| `<board>_bottom_laser.svg` | Same for bottom copper, mirrored (double-sided only) |
| `<board>_top_legend.svg` | Legend layer + outline + marks, each on its own colour (if legend given) |
| `<board>_bottom_legend.svg` | Bottom legend, **mirrored like the bottom copper**, same layers (if given) |
| `<board>_marks_drill.nc` | CNC G-code: alignment pause at A and B, then drill **only** the two mark holes |
| `<board>_drill.nc` | CNC G-code: alignment pause at A and B, mark holes, then all board drills |
| `<board>_drill.drl` | Excellon copy of the drills (marks as their own tool at the mark diameter) |
| `<board>_outline.nc` | CNC G-code: alignment check at both marks, then outline score |
| `<board>_job.txt` | Human notes (see below) |

Why a separate marks-only drill file: the bottom side has no marks of its own, so it can
only be aligned on the **drilled** mark holes. Those holes must therefore be drilled
**before etching**, right after the top laser pass. Sequence written into `job.txt`
(double-sided):

1. **Laser top** (copper SVG; marks show as bare-copper rings in the paint).
2. **Drill marks only** — CNC, top up: zero on mark A (centre of the ring), the program
   pauses over A and B to confirm, then drills the two mark holes (`_marks_drill.nc`).
3. **Flip**, align the laser on the two drilled holes.
4. **Laser bottom** (mirrored copper SVG).
5. **Etch.**
6. **Full drill** — flip back to top up, zero on mark A, confirm at A and B, run
   `_drill.nc` (the mark holes re-drill harmlessly).
7. **Outline** — laser outline (stage 3) and/or CNC `_outline.nc`.
8. *(Optional)* Fresh coat, then legend SVG(s), aligned on the holes. Switch off the mark
   and outline layers in Studio before burning.

Single-sided: steps 1, 2, 5, 6, 7, 8 (marks still drilled before etching so step order and
alignment are the same for every board).

**CNC side (decided by user):** the board is **always top side up on the CNC**. Drill and
outline G-code are never mirrored, and the operator always zeros on mark A.

**Legend timing (decided by user):** the legend is a separate laser pass **after etching**,
on a fresh coat. It is exported without clipping or polarity inversion. The marks and outline
are included **on their own colour layers** so the user can align on them in xTool Studio
and then switch those layers off, so they are not burned into the legend. The bottom legend
is mirrored exactly like the bottom copper.

### Shared origin

- One board coordinate system (the Gerber coordinates) is the source of truth.
- **G-code files:** translated so **mark A = (0, 0)**. The operator zeros the CNC on mark
  A and jogs to mark B to confirm rotation. Mark B's coordinates are printed in `job.txt`
  and as a G-code comment header.
- **SVG files:** every SVG uses the **same** viewBox — the bounding box of
  (board outline ∪ both marks ∪ their crosshairs) for the top side, and its mirror for the
  bottom side — so all layers of a side overlay exactly when imported at the same position.
  `job.txt` lists each mark's position in SVG (top-left-origin) coordinates.

### `job.txt`

Board name, date, FlatCAM version; flip method/direction and flip line; mark A/B in board,
G-code and SVG coordinates; laser settings used (width, step, gap, number of trace lines);
colour legend (colour → operation → suggested Studio mode: engrave/score); recommended
starting power/speed placeholders to be filled from test results; the step sequence above;
**per side, the number of pads detected as flashes (ringed) and the number of region pads
scored instead of ringed**, so the user knows which pads to watch for heat; a reminder to
switch off the mark/outline layers for the legend pass.

## SVG rules (requirement 2)

- Root: `width="{W}mm" height="{H}mm" viewBox="0 0 {W} {H}"`, 1 user unit = 1 mm.
- **Y flip baked into coordinates** (`y_svg = maxY − y`), no `transform` attributes
  anywhere (Studio/Inkscape plain-SVG friendly).
- **No background rectangle**, no `<text>`, no `<image>`, no CSS classes/`<style>` — only
  `<g>`, `<path>`, `<circle>`-free (circles emitted as paths for consistency).
- **Text as paths:** Gerber legend is already geometry. Test-pattern labels are rendered
  with a stroke/outline font to paths (builder's choice of FlatCAM's font parser or a
  minimal built-in stroke font).
- **No travel moves:** only real geometry is emitted; open paths for scored lines, closed
  paths (with holes via `fill-rule="evenodd"`) for engrave fills.
- One `<g id="op-…">` per operation, carrying the operation's colour.
- Bottom-side files mirrored as described above.
- Numbers formatted to 4 decimals, no exponent notation.

## Colours (requirement 3)

Pure colours, one per operation, max 8:

| Operation | Colour | Style in SVG | Intended Studio mode |
|---|---|---|---|
| Pad clearance | `#FF0000` red | fill, no stroke | Engrave (fill) |
| Trace isolation | `#0000FF` blue | stroke, width = line width, no fill | Score (line) |
| Outline | `#00FF00` green | stroke, no fill | Score / cut (stage 3) |
| Mark rings | `#FF00FF` magenta | fill, no stroke | Engrave |
| Mark crosshairs | `#FFFF00` yellow | stroke, no fill | Score |
| Legend | `#000000` black | fill | Engrave (legend file) |
| Test labels | `#00FFFF` cyan | fill | Engrave (test files) |

Seven colours, one spare. Marks are split into ring and crosshair because a Studio layer
carries one processing mode. **Every SVG, the legend included, keeps outline, mark rings and
mark crosshairs on these separate colour layers**, so they can be used for alignment and
then switched off independently. Colour values are constants in the core, overridable later.

## Hybrid isolation (requirement 4)

Input: a copper Gerber object's per-aperture geometry (`obj.tools[ap]['geometry']`, each
element a dict with `'solid'` and `'follow'`).

- **Flashed pads:** elements whose `'follow'` is a `Point` (flash). `pads = union(solids)`.
  *(Builder-check call)* v1 uses flashes only. Pads that KiCad exports as regions
  (custom/chamfered shapes) are treated as copper and get trace lines. They are still
  isolated correctly, just scored instead of ring-engraved. Reading X2 pad attributes is
  future work.
- **All copper:** `copper = union(all solids)` (pads, traces, regions/pours).
- **Pad clearance rings (engrave, red):**
  `ring = pad.buffer(gap) − copper`, per pad, then unioned per colour group for output.
  Subtracting all copper keeps the ring from cutting through traces that connect to the pad.
- **Trace isolation lines (score, blue):** concentric offsets of the copper boundary:
  - number of lines `n = max(1, ceil((gap − width) / step) + 1)`;
  - line *i* (0-based) at offset `d_i = width/2 + i·step` outward from `copper`;
  - each line = exterior/interior rings of `copper.buffer(d_i)`, emitted as open/closed
    stroked paths;
  - clipped to exclude `pads.buffer(gap)` so lines and pad rings don't double-burn;
  - with defaults (0.05 / 0.04 / 0.25): `n = 6`, outermost line edge at
    `0.025 + 5·0.04 + 0.025 = 0.25 mm` from copper.
- Rings and lines are emitted in **separate groups** and never unioned with each other.
- Gap validation: warn (not block) outside 0.20–0.30 mm; block if `gap < width`.

## Fiducials / registration marks (requirement 6 + 8)

Each mark, in every file:

**Mark diameter `D`** is a setting (`tools_xtool_mark_dia`), chosen from the user's drill
bits: an editable combo pre-filled with 0.8, 1.0, 1.2, 3.175 mm, default **3.175 mm**
(broken carbide bit shanks then work as jig pins). All mark geometry scales with `D`.

- **SVG, ring (magenta, engrave):** an annulus from ØD to Ø(D + 1.0) mm. On the painted
  board this leaves a painted ØD centre inside a bare-copper ring — a visible drill target
  **before etching**, which is when the marks are drilled (step 2 of the sequence).
- **SVG, crosshair (yellow, score):** two lines through the centre, length `D + 6` mm,
  broken inside the Ø(D + 1) circle.
- **Drill G-code / Excellon:** a ØD hole at each mark (own tool, drilled before board holes).
- **Alignment pauses:** `_marks_drill.nc`, `_drill.nc` and `_outline.nc` all start the same
  way: rapid at safe Z to mark A, pause (`M0`), rapid to mark B, pause, then the first hole
  or cut. A rotated board ruins every hole, so the check comes before anything is drilled.
  If the chosen preprocessor has no pause, a comment plus a long dwell is used and the
  panel warns.
- **Legend SVGs and test-pattern SVGs** include the marks too.

## Laser settings (requirement 5)

Panel fields with factory defaults (keys in `defaults.py` → `factory_defaults`, plus a
Preferences group under Plugins):

| Key | Default |
|---|---|
| `tools_xtool_line_width` | 0.05 mm |
| `tools_xtool_step` | 0.04 mm |
| `tools_xtool_gap` | 0.25 mm (recommended range 0.20–0.30) |
| `tools_xtool_margin` | 3.0 mm |
| `tools_xtool_mark_dia` | 3.175 mm (combo: 0.8 / 1.0 / 1.2 / 3.175, editable) |
| `tools_xtool_flip_method` | `eye` / `pin` |
| `tools_xtool_flip_dir` | `lr` / `tb` |
| `tools_xtool_out_dir` | user's last folder |
| CNC drill/outline params + preprocessor | from existing drilling/milling defaults |

## Test patterns (requirement 7)

Button **Export Test Patterns** writes `<output>/xtool_tests/`:

- `scale_check_100mm.svg` — 100 mm horizontal and vertical scored lines with 10 mm ticks
  and a 100 × 100 mm square, labelled, plus the two marks. Measure with calipers to verify
  Studio import scale.
- `trace_gap_test.svg` — a grid of copper trace pairs: rows = trace width 0.10, 0.15, …
  0.40 mm (7 values); columns = **copper-to-copper spacing** between the pair, 0.10 … 0.40 mm
  (7 values). Each cell is 20 mm long. The grid is processed through the **same hybrid
  isolation** with the current panel settings. Where spacing < 2 × gap, the space between
  the traces is fully burned, which is exactly what this test checks: whether that spacing
  clears without eating the traces. *(Builder-check call: "gap" means copper spacing, not
  the isolation-gap setting.)* The file also has plus a row of round pads (Ø1.0, 1.5, 2.0)
  for stage-2 pad tests. Labels as paths. Plus marks.
- `test_notes.txt` — what each row/column is.

## Architecture

- `appPlugins/xtool_core.py` — pure Python + Shapely, no Qt:
  - `XToolSettings` (dataclass), `Mark`, `Registration` (suggest, validate, flip axis,
    mirror transform),
  - `classify_copper(tools_dict) → (pads, copper)`,
  - `pad_rings(...)`, `trace_lines(...)`,
  - `mark_geometry(...)`,
  - `SvgWriter` (ops → SVG string with the rules above),
  - `test_patterns(...)`,
  - `job_notes(...)`.
- `appPlugins/ToolXTool.py` — `AppTool` + `XToolUI` (FlatCAM `GUIElements` widgets);
  canvas marker drawing and picking; orchestrates export in a worker via
  `app.worker_task`; writes files; reports via the status bar.
- **CNC files:** build temporary in-memory Excellon (board drills + ØD marks, translated
  so mark A = origin) and Geometry (outline) objects and generate CNCJob G-code through the
  same code path the existing Drilling / Milling / `drillcncjob` Tcl command use, with the
  selected preprocessor. Temporary objects are not added to the project tree (or are
  removed after export). Excellon written via the existing exporter.
- Outline geometry: the outline Gerber's `follow` geometry (centre line of Edge_Cuts),
  offset outward by tool radius for the CNC score.

### Origin sanity check *(builder-check call)*

The design assumes Gerber and Excellon share KiCad's default origin. Export **warns** if any
drill falls outside the outline (likely "use drill file origin" in KiCad). There is no
offset field in v1.

## Testing

- `tests/test_xtool_core.py` (headless, same style as `tests/test_job_*.py`):
  SVG root attributes and viewBox; no `transform`/`<text>`/`<rect>`; Y-flip correctness;
  mirroring maps mark A/B correctly in both flip methods; pin-jig marks map to themselves;
  pad rings don't intersect copper; trace line count/offsets for defaults; rings and lines
  in separate groups; colour count ≤ 8; test-pattern geometry dimensions (100 mm exact).
- `tests/xtool_smoke.py` — real-App harness (like `etch_test.py`): load sample Gerbers,
  run export to a temp folder, assert all files exist and contain both marks.
- Manual: import SVGs into xTool Studio, check size with the scale test.

## Docs / housekeeping

CHANGELOG entry, FEATURES.md section, version bump, shortcut audit, translatable strings
wrapped in `_()`.

## Left to the builder

- Exact widget layout/tooltips; stroke-font implementation for labels.
- How temporary CNC objects are created/cleaned (must not pollute the project tree).
- Arc approximation resolution for SVG paths (keep path count reasonable — Studio import
  complexity scales with curve count).
