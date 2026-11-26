# xTool Job Export Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new "xTool Job" FlatCAM plugin that writes, per board, xTool-Studio-ready SVGs (copper isolation, legend) plus CNC drill/outline G-code, all registered to two user-placed marks, and a set of laser test-pattern SVGs.

**Architecture:** All geometry, SVG, registration and notes logic lives in a GUI-free package `appPlugins/xtool_core/` (Shapely only), unit-tested headlessly. `appPlugins/ToolXTool.py` is a thin `AppTool` panel: it feeds Gerber/Excellon objects to the core, draws and picks the marks on the canvas, writes files, and produces CNC G-code through FlatCAM's own objects and Tcl commands (`drillcncjob`, `cncjob`, `offset`) with an alignment preamble passed to `CNCJobObject.export_gcode(preamble=...)`.

**Tech Stack:** Python 3.11, PyQt6, Shapely ≥ 2.0, FlatCAM Tcl command layer. Run everything with `.venv-build\Scripts\python.exe` from the repo root.

**Spec:** `docs/superpowers/specs/2026-11-26-xtool-job-export-design.md` (read it first — the plan argues from it).

## Global Constraints

- Branch `Beta_8.998`. `appPlugins/ToolLaser.py` must not change.
- Core package imports nothing from PyQt6 / appMain / appGUI.
- All internal geometry is in **millimetres**, board coordinates (Y up). Convert inch projects ×25.4 at the plugin boundary.
- SVG: `width="{W}mm" height="{H}mm" viewBox="0 0 {W} {H}"`; Y flip baked into coordinates; no `transform`, `<text>`, `<rect>`, `<image>`, `<style>`, `<circle>`; numbers with 4 decimals and no exponent notation; one `<g id="op-…">` per operation.
- Colours (exact): pad clearance `#FF0000` fill · trace isolation `#0000FF` stroke · outline `#00FF00` stroke · mark rings `#FF00FF` fill · mark crosshairs `#FFFF00` stroke · legend `#000000` fill · test labels `#00FFFF` fill. ≤ 8 total.
- Laser defaults: line width 0.05 mm, step 0.04 mm, gap 0.25 mm (warn outside 0.20–0.30, block if gap < width). Margin 3.0 mm. Mark diameter 3.175 mm (combo 0.8 / 1.0 / 1.2 / 3.175, editable).
- Marks appear in **every** output file (SVGs, legend, test patterns, all G-code).
- G-code: board always top side up, never mirrored, translated so mark A = (0, 0). Every G-code file starts with the alignment preamble (A, pause, B, pause).
- User-facing strings wrapped in `_()`. Use `appGUI.GUIElements` widgets.
- Commits: conventional messages, **no attribution/“Generated with” lines**.

## Review Focus

1. **Project in inches** — SVGs must still be true millimetres and G-code coordinates consistent with the CNC preprocessor units. Test: Task 8 `test_inch_project_converts_to_mm` (plugin helper `to_mm_factor`).
2. **Copper Gerber with no flashes, or empty** — no crash. No flashes: lines only, pad count 0. Empty copper: export blocked with a message. Tests: Task 2 `test_no_flashes_gives_zero_pads`, Task 4 `test_empty_copper_rejected`.
3. **No outline layer selected** — board bounds fall back to the copper bounds. Marks are still suggested and the outline groups are just omitted. Test: Task 4 `test_build_job_without_outline`.
4. **Re-export into a folder from an earlier double-sided run that is now single-sided** — stale `<board>_bottom_*` files must not survive. Test: Task 4 `test_stale_files_listed_for_removal`.
5. **Board name with spaces, slashes or colons** — the folder and file names get sanitised. Test: Task 4 `test_board_name_sanitised`.

---

## File Structure

| File | Responsibility |
|---|---|
| `appPlugins/xtool_core/__init__.py` | Re-exports public API |
| `appPlugins/xtool_core/settings.py` | `XToolSettings`, colour constants, validation |
| `appPlugins/xtool_core/registration.py` | `Mark`, `Registration`: suggest, validate, flip axis, mirror |
| `appPlugins/xtool_core/isolation.py` | Pad/copper classification, pad rings, trace lines |
| `appPlugins/xtool_core/marks.py` | Mark ring + crosshair geometry |
| `appPlugins/xtool_core/svg_writer.py` | Shapely ops → SVG string |
| `appPlugins/xtool_core/stroke_font.py` | Minimal stroke font → polygons (labels as paths) |
| `appPlugins/xtool_core/job.py` | `build_job()` → file name → content map, job notes, alignment preamble, sanitising, stale files |
| `appPlugins/xtool_core/test_patterns.py` | Scale check + trace/gap test SVGs and notes |
| `appPlugins/ToolXTool.py` | AppTool + `XToolUI`, canvas marks, export orchestration, CNC G-code |
| `tests/test_xtool_*.py` | Headless core tests (`_run_all()` style, registered in `tests/run_all.py`) |
| `tests/xtool_smoke.py` | Real-App harness (style of `tests/etch_test.py`) |
| Modify: `defaults.py`, `appGUI/preferences/` (plugins group), `appPlugins/__init__.py`, `appMain.py`, `CHANGELOG.md`, `FEATURES.md`, `installer_windows.iss` |

Test style for every headless test file: copy the header (repo root on `sys.path`) and the `_run_all()` / `__main__` block from `tests/test_job_model.py`, and add the module name to `MODULES` in `tests/run_all.py`. Run a single file with `.venv-build\Scripts\python.exe tests\test_xtool_<x>.py`. Expected output on success: `N passed, 0 failed`.

---

### Task 1: Settings and registration

**Files:**
- Create: `appPlugins/xtool_core/__init__.py`, `settings.py`, `registration.py`
- Test: `tests/test_xtool_registration.py`

**Interfaces — Produces:**
- `settings.py`: constants `COL_PAD='#FF0000'`, `COL_TRACE='#0000FF'`, `COL_OUTLINE='#00FF00'`, `COL_MARK_RING='#FF00FF'`, `COL_MARK_CROSS='#FFFF00'`, `COL_LEGEND='#000000'`, `COL_LABEL='#00FFFF'`, `MARK_DIA_CHOICES=(0.8, 1.0, 1.2, 3.175)`.
- `@dataclass XToolSettings(line_width=0.05, step=0.04, gap=0.25, margin=3.0, mark_dia=3.175, flip_method='eye', flip_dir='lr')`, plus `n_trace_lines() -> int` and `validate() -> list[tuple[str, str]]` returning `(severity, message)` where severity is `'error'` or `'warning'`.
- `registration.py`: `Mark = namedtuple('Mark', 'x y')`, and `Registration(a: Mark, b: Mark, method: str, direction: str)` with:
  - `@staticmethod suggest(bounds, margin, method, direction) -> Registration`
  - `flip_axis() -> tuple[str, float]`: `('x', value)` for a vertical line (direction `'lr'`), `('y', value)` for `'tb'`
  - `mirror_geom(geom) -> BaseGeometry`
  - `mirror_point(p: Mark) -> Mark`
  - `validate(board_poly) -> list[tuple[str, str]]`
  - `constrain(mark: Mark) -> Mark` (pin mode: project onto the flip axis)

- [ ] **Step 1: Write failing tests**

```python
def test_trace_line_count_defaults():
    assert XToolSettings().n_trace_lines() == 6          # ceil((0.25-0.05)/0.04)+1

def test_settings_validate():
    assert any(s == 'warning' for s, _ in XToolSettings(gap=0.35).validate())
    assert any(s == 'error' for s, _ in XToolSettings(gap=0.04).validate())   # gap < width
    assert XToolSettings().validate() == []

def test_suggest_eye_diagonal():
    r = Registration.suggest((0, 0, 70, 50), 3.0, 'eye', 'lr')
    assert (r.a, r.b) == (Mark(-3, -3), Mark(73, 53))
    assert r.flip_axis() == ('x', 35.0)

def test_eye_mirror_moves_marks_to_flipped_positions():
    r = Registration.suggest((0, 0, 70, 50), 3.0, 'eye', 'lr')
    assert r.mirror_point(r.a) == Mark(73, -3)

def test_suggest_pin_on_axis_maps_to_itself():
    r = Registration.suggest((0, 0, 70, 50), 3.0, 'pin', 'lr')
    assert (r.a, r.b) == (Mark(35, -3), Mark(35, 53))
    assert r.mirror_point(r.a) == r.a and r.mirror_point(r.b) == r.b

def test_suggest_pin_top_bottom():
    r = Registration.suggest((0, 0, 70, 50), 3.0, 'pin', 'tb')
    assert (r.a, r.b) == (Mark(-3, 25), Mark(73, 25)) and r.flip_axis() == ('y', 25.0)

def test_validate_rejects_close_or_inside_marks():
    board = box(0, 0, 70, 50)
    assert any(s == 'error' for s, _ in Registration(Mark(-3, -3), Mark(10, -3), 'eye', 'lr').validate(board))  # < 20 mm apart
    assert any(s == 'error' for s, _ in Registration(Mark(5, 5), Mark(73, 53), 'eye', 'lr').validate(board))    # inside board
    assert any(s == 'error' for s, _ in Registration(Mark(30, -3), Mark(35, 53), 'pin', 'lr').validate(board))  # pin marks off a common axis

def test_constrain_pin_projects_to_axis():
    r = Registration.suggest((0, 0, 70, 50), 3.0, 'pin', 'lr')
    assert r.constrain(Mark(40, -8)) == Mark(35, -8)
```

- [ ] **Step 2: Run** `.venv-build\Scripts\python.exe tests\test_xtool_registration.py`. Expected: ImportError / FAIL.
- [ ] **Step 3: Implement** `settings.py` and `registration.py` against the interfaces above.
  - Eye-mode flip axis = midpoint between the marks, perpendicular to the direction.
  - Pin-mode axis = the marks' shared coordinate. In `validate`, pin mode allows 0.01 mm tolerance.
  - `mirror_geom` uses `shapely.affinity.scale(geom, -1, 1, origin=(axis, 0))` for `'lr'` (swap the axes for `'tb'`).
- [ ] **Step 4: Run tests.** Expected: `8 passed, 0 failed`.
- [ ] **Step 5: Commit** `feat(xtool): settings and registration core`.

### Task 2: Hybrid isolation

**Files:** Create `appPlugins/xtool_core/isolation.py`. Test: `tests/test_xtool_isolation.py`.

**Interfaces:**
- Consumes: `XToolSettings` (Task 1).
- Produces:
  - `classify_copper(tools: dict) -> CopperParts`, where `CopperParts(pads: BaseGeometry, copper: BaseGeometry, n_flash_pads: int, n_region_pads: int)` is a namedtuple. `tools` has the shape of `GerberObject.tools`: `{ap: {'type': str, 'geometry': [{'solid':…, 'follow':…}, …]}}`. A pad is an element whose `follow` is a `Point`. `n_region_pads` counts region elements (`follow` is a Polygon/LinearRing) whose aperture `'type'` is `'REG'` and whose solid area is < 25 mm² (a v1 heuristic for "pad-like region").
  - `pad_rings(parts, s) -> MultiPolygon`: `pad.buffer(s.gap) − parts.copper` for each pad, unioned.
  - `trace_lines(parts, s) -> MultiLineString`: n concentric boundaries of `copper.buffer(width/2 + i·step)`, minus `pads.buffer(gap)`.

- [ ] **Step 1: Write failing tests** (build `tools` dicts by hand: a flash `{'solid': Point(0,0).buffer(0.8), 'follow': Point(0,0)}` and a trace `{'solid': LineString([(0,0),(10,0)]).buffer(0.15), 'follow': LineString(...)}`).

```python
def test_classify_counts_flashes():
    p = classify_copper(TOOLS_PAD_AND_TRACE); assert p.n_flash_pads == 1

def test_no_flashes_gives_zero_pads():
    p = classify_copper(TOOLS_TRACE_ONLY); assert p.n_flash_pads == 0 and p.pads.is_empty

def test_pad_ring_never_touches_copper():
    p = classify_copper(TOOLS_PAD_AND_TRACE); r = pad_rings(p, XToolSettings())
    assert r.intersection(p.copper).area < 1e-9 and r.area > 0

def test_pad_ring_width_equals_gap():
    p = classify_copper(TOOLS_PAD_ONLY); r = pad_rings(p, XToolSettings())
    assert abs(r.area - (math.pi*(0.8+0.25)**2 - math.pi*0.8**2)) < 0.01

def test_trace_lines_count_and_offsets():
    p = classify_copper(TOOLS_TRACE_ONLY); s = XToolSettings(); L = trace_lines(p, s)
    d = sorted({round(p.copper.distance(Point(g.coords[0])), 3) for g in L.geoms})
    assert d == [0.025, 0.065, 0.105, 0.145, 0.185, 0.225]

def test_trace_lines_clipped_out_of_pad_zone():
    p = classify_copper(TOOLS_PAD_AND_TRACE); L = trace_lines(p, XToolSettings())
    assert L.intersection(p.pads.buffer(0.25 - 1e-6)).length < 1e-6

def test_rings_and_lines_are_separate_types():
    p = classify_copper(TOOLS_PAD_AND_TRACE); s = XToolSettings()
    assert pad_rings(p, s).geom_type in ('Polygon', 'MultiPolygon')
    assert trace_lines(p, s).geom_type in ('LineString', 'MultiLineString')
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Use `shapely.ops.unary_union`. For lines, take `.exterior` and every `.interiors` ring of each polygon in each offset buffer, then `difference(pads.buffer(gap))`. Normalise the result to a `MultiLineString`. `n` comes from `s.n_trace_lines()`.
- [ ] **Step 4: Run.** Expected: `7 passed`.
- [ ] **Step 5: Commit** `feat(xtool): hybrid isolation (pad rings + trace lines)`.

### Task 3: Marks, SVG writer, stroke font

**Files:** Create `marks.py`, `svg_writer.py`, `stroke_font.py`. Test: `tests/test_xtool_svg.py`.

**Interfaces:**
- Produces:
  - `mark_ring(m: Mark, dia: float) -> Polygon`: annulus from ØD to Ø(D + 1.0).
  - `mark_cross(m: Mark, dia: float) -> MultiLineString`: two lines of length `D + 6`, removed inside the Ø(D + 1) circle.
  - `mark_extent(m, dia) -> float`: half-size `(D + 6) / 2`, used for frame bounds.
  - `SvgOp(id: str, colour: str, geom, mode: 'fill'|'stroke', stroke_width: float = 0.0)`, a dataclass.
  - `write_svg(ops: list[SvgOp], frame: tuple[float, float, float, float]) -> str`, where `frame = (minx, miny, maxx, maxy)` in board mm. Empty ops are skipped and no group is written.
  - `text_to_polygons(text: str, height: float, origin: tuple[float, float]) -> MultiPolygon`. It supports `0-9 . W G S D m x - : /` and space. Glyphs are stroke segments on a 4×6 grid, buffered by `height * 0.06`.

- [ ] **Step 1: Write failing tests**

```python
def test_svg_root_and_viewbox():
    svg = write_svg([SvgOp('op-outline', COL_OUTLINE, box(0,0,70,50).exterior, 'stroke', 0.05)], (-5,-5,75,55))
    root = ET.fromstring(svg)
    assert root.get('width') == '80.0000mm' and root.get('height') == '60.0000mm'
    assert root.get('viewBox') == '0 0 80.0000 60.0000'

def test_svg_forbidden_elements_absent():
    svg = write_svg(SAMPLE_OPS, FRAME)
    for bad in ('transform', '<text', '<rect', '<circle', '<style', '<image', 'e-0', 'e+0'):
        assert bad not in svg

def test_y_flip_in_coordinates():
    svg = write_svg([SvgOp('op-trace', COL_TRACE, LineString([(0,0),(0,10)]), 'stroke', 0.05)], (0,0,10,10))
    assert 'M0.0000 10.0000' in svg and 'L0.0000 0.0000' in svg

def test_fill_op_uses_evenodd_and_no_stroke():
    svg = write_svg([SvgOp('op-pad', COL_PAD, mark_ring(Mark(5,5), 3.175), 'fill')], (0,0,10,10))
    assert 'fill-rule="evenodd"' in svg and 'fill="#FF0000"' in svg and 'stroke="none"' in svg

def test_mark_ring_dimensions():
    r = mark_ring(Mark(0,0), 3.175)
    assert abs(r.area - math.pi*((4.175/2)**2 - (3.175/2)**2)) < 0.02

def test_mark_cross_gap_in_centre():
    c = mark_cross(Mark(0,0), 3.175)
    assert c.intersection(Point(0,0).buffer(4.175/2 - 1e-6)).length < 1e-9
    assert abs(c.length - 2*((3.175+6) - 4.175)) < 0.01

def test_text_is_polygons():
    t = text_to_polygons('W0.10', 2.0, (0,0)); assert t.area > 0 and t.geom_type in ('Polygon','MultiPolygon')
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** The path writer: `x' = x − minx`, `y' = maxy − y`, with `'%.4f'` formatting. Polygons are written as `M…L…Z` per ring inside a single `<path>` with `fill-rule="evenodd"`. Lines are written as open `M…L…` paths (closed rings end with `Z`). Each group is `<g id=… fill=… stroke=… stroke-width=…>`. The root has only the `xmlns`, `version`, `width`, `height` and `viewBox` attributes.
- [ ] **Step 4: Run.** Expected: `7 passed`.
- [ ] **Step 5: Commit** `feat(xtool): mark geometry, plain SVG writer, stroke font`.

### Task 4: Job assembly (files, notes, preamble)

**Files:** Create `appPlugins/xtool_core/job.py`. Test: `tests/test_xtool_job.py`.

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces:
  - `@dataclass BoardInput(name, top_copper: dict|None, bottom_copper: dict|None, top_legend: BaseGeometry|None, bottom_legend: BaseGeometry|None, outline: BaseGeometry|None, drills: list[tuple[float, list[Mark]]])`. Copper is in the `GerberObject.tools` shape. The outline is the Edge_Cuts follow geometry. Drills are `(dia, points)`.
  - `sanitise_name(name) -> str`: replaces `[^A-Za-z0-9_.-]` with `_` and falls back to `'board'` if the result is empty.
  - `board_bounds(inp) -> tuple`: the outline bounds, else the union of copper bounds. Raises `ValueError('empty board')` if both are empty.
  - `build_job(inp, s: XToolSettings, reg: Registration, version: str) -> JobResult`, where `JobResult(files: dict[str, str], warnings: list[str], stats: dict)`. The keys are the SVG file names and `<board>_job.txt` from spec §Output folder. G-code is not produced here.
  - `alignment_preamble(reg) -> str`: G-code in mark-A-origin coordinates:
    `(xTool job: alignment check)` / `G0 Z{safe}` placeholder token `{SAFE_Z}` / `G0 X0.0000 Y0.0000` / `M0 (Check spindle over mark A)` / `G0 X{bx} Y{by}` / `M0 (Check spindle over mark B)` / `G0 X0.0000 Y0.0000`.
  - `job_files_for(board, double_sided, has_top_legend, has_bottom_legend) -> set[str]`: every file name this export will write, including the `.nc`/`.drl` names.
  - `stale_files(existing: list[str], board, expected: set[str]) -> list[str]`: existing files that start with `board + '_'`, are in the known-suffix list, and are not in `expected`.

- [ ] **Step 1: Write failing tests**

```python
def test_single_sided_file_set():
    r = build_job(INPUT_TOP_ONLY, XToolSettings(), REG, '8.998.13')
    assert set(r.files) == {'demo_top_laser.svg', 'demo_job.txt'}

def test_double_sided_bottom_is_mirrored_with_marks():
    r = build_job(INPUT_DOUBLE, XToolSettings(), REG, 'v')
    assert 'demo_bottom_laser.svg' in r.files
    # mark A mirrored about x=35 -> appears at x=73 in board coords
    assert svg_has_mark_at(r.files['demo_bottom_laser.svg'], board_xy=(73, -3), frame=r.stats['bottom_frame'])

def test_every_svg_has_mark_and_outline_layers():
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    for n, c in r.files.items():
        if n.endswith('.svg'):
            assert 'id="op-mark-ring"' in c and 'id="op-mark-cross"' in c and 'id="op-outline"' in c

def test_legend_has_no_copper_layers():
    c = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v').files['demo_top_legend.svg']
    assert 'id="op-legend"' in c and 'op-pad' not in c and 'op-trace' not in c

def test_top_svgs_share_frame():
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    vb = lambda n: ET.fromstring(r.files[n]).get('viewBox')
    assert vb('demo_top_laser.svg') == vb('demo_top_legend.svg')

def test_job_notes_content():
    t = build_job(INPUT_DOUBLE, XToolSettings(), REG, 'v').files['demo_job.txt']
    for s in ('Drill marks only', 'Flip', 'Etch', 'flip back to top up', 'ringed', 'scored instead of ringed',
              'switch off', '#FF00FF', 'Mark B', '6 trace lines'):
        assert s.lower() in t.lower()

def test_alignment_preamble():
    p = alignment_preamble(REG)            # REG: A(-3,-3), B(73,53)
    assert p.count('M0') == 2 and 'X76.0000 Y56.0000' in p and '{SAFE_Z}' in p

def test_empty_copper_rejected():
    with pytest_raises(ValueError): build_job(INPUT_EMPTY, XToolSettings(), REG, 'v')

def test_build_job_without_outline():
    r = build_job(INPUT_NO_OUTLINE, XToolSettings(), REG, 'v')
    assert 'id="op-outline"' not in r.files['demo_top_laser.svg'] and 'op-mark-ring' in r.files['demo_top_laser.svg']

def test_drill_outside_outline_warns():
    assert any('outside' in w for w in build_job(INPUT_DRILL_OUTSIDE, XToolSettings(), REG, 'v').warnings)

def test_board_name_sanitised():
    assert sanitise_name('My Board: v2/rev') == 'My_Board__v2_rev' and sanitise_name('::') == '__'

def test_stale_files_listed_for_removal():
    exp = job_files_for('demo', double_sided=False, has_top_legend=False, has_bottom_legend=False)
    assert stale_files(['demo_bottom_laser.svg', 'demo_top_laser.svg', 'other.txt'], 'demo', exp) == ['demo_bottom_laser.svg']
```

(`pytest_raises` is a tiny local context-manager helper. `svg_has_mark_at` parses the `op-mark-ring` path and checks that its centroid matches `(x − minx, maxy − y)`.)

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement `build_job`.**
  - **Frame:** the top frame is the board bounds ∪ each mark ± `mark_extent`. The bottom frame is the top frame mirrored.
  - **Top laser ops**, in order: `op-pad`, `op-trace` (stroke width = `line_width`), `op-outline`, `op-mark-ring`, `op-mark-cross`. The outline and cross stroke widths are `line_width`.
  - **Bottom:** the same ops built from `bottom_copper`. Every geometry, marks included, goes through `reg.mirror_geom` / `reg.mirror_point`.
  - **Legend files:** `op-legend`, then outline, then marks. The bottom legend is mirrored.
  - **Stats:** `n_flash_pads`, `n_region_pads` per side, `top_frame`, `bottom_frame`.
  - **Notes:** follow spec §`job.txt` and the 8-step sequence verbatim from the spec (single-sided variant when there's no bottom copper). Mark coordinates are given three ways: board, G-code (relative to A) and SVG (`x − minx`, `maxy − y`).
- [ ] **Step 4: Run.** Expected: `12 passed`.
- [ ] **Step 5: Commit** `feat(xtool): job assembly, notes, alignment preamble`.

### Task 5: Test patterns

**Files:** Create `appPlugins/xtool_core/test_patterns.py`. Test: `tests/test_xtool_patterns.py`.

**Interfaces — Produces:** `build_test_patterns(s: XToolSettings) -> dict[str, str]` with keys `scale_check_100mm.svg`, `trace_gap_test.svg`, `test_notes.txt`. Each SVG includes two marks, eye mode, placed with `Registration.suggest(content_bounds, s.margin, 'eye', 'lr')`.

- [ ] **Step 1: Write failing tests**

```python
def test_scale_line_is_exactly_100mm():
    svg = build_test_patterns(XToolSettings())['scale_check_100mm.svg']
    assert abs(longest_horizontal_segment(svg) - 100.0) < 1e-6   # parse op-scale path

def test_trace_gap_grid_values():
    f = build_test_patterns(XToolSettings())
    notes = f['test_notes.txt']
    for v in ('0.10', '0.15', '0.20', '0.25', '0.30', '0.35', '0.40'):
        assert v in notes
    svg = f['trace_gap_test.svg']
    assert 'id="op-pad"' in svg and 'id="op-trace"' in svg and 'id="op-label"' in svg and '<text' not in svg

def test_patterns_have_marks():
    for n, c in build_test_patterns(XToolSettings()).items():
        if n.endswith('.svg'): assert 'op-mark-ring' in c and 'op-mark-cross' in c
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
  - **Scale file:** 100 mm horizontal and vertical lines, 10 mm ticks (2 mm long) and a 100×100 square. These all go in `op-scale` (colour `COL_OUTLINE`, stroke) plus a `100mm` label in `op-label`.
  - **Grid:** 7×7 cells, each 20 mm long. Rows are trace width 0.10…0.40 mm and columns are copper spacing 0.10…0.40 mm. Each cell has two parallel traces, given as buffered `LineString`s wrapped as a `tools` dict, and goes through `classify_copper` / `pad_rings` / `trace_lines` with `s`.
  - **Pad row:** flashed round pads Ø1.0, Ø1.5, Ø2.0.
  - **Labels:** `W0.10`-style row labels and `S0.10`-style column labels via `text_to_polygons`.
- [ ] **Step 4: Run.** Expected: `3 passed`.
- [ ] **Step 5: Commit** `feat(xtool): laser test patterns`.

### Task 6: Defaults and preferences

**Files:**
- Modify: `defaults.py` (`factory_defaults`)
- Modify: the Plugins preferences group under `appGUI/preferences/` (follow how `tools_laser_*` keys are wired; grep `tools_laser_` to find every touch point)
- Test: `tests/test_xtool_defaults.py`

**Interfaces — Produces:** keys `tools_xtool_line_width` 0.05, `tools_xtool_step` 0.04, `tools_xtool_gap` 0.25, `tools_xtool_margin` 3.0, `tools_xtool_mark_dia` 3.175, `tools_xtool_flip_method` `'eye'`, `tools_xtool_flip_dir` `'lr'`, `tools_xtool_out_dir` `''`, `tools_xtool_drill_z` -1.8, `tools_xtool_drill_feed` 100.0, `tools_xtool_spindle` 10000, `tools_xtool_outline_z` -0.5, `tools_xtool_outline_dpp` 0.25, `tools_xtool_outline_feed` 150.0, `tools_xtool_outline_tooldia` 0.8, `tools_xtool_safe_z` 2.0, `tools_xtool_pp` `'GRBL_11'`.

- [ ] **Step 1: Write a failing test**: import `defaults`, then assert each key is present in `factory_defaults` with the value above (the test file asserts the full dict).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Add the keys and the preferences widgets** (laser settings, mark diameter combo, flip method/direction, CNC params).
- [ ] **Step 4: Run** the test, and also `.venv-build\Scripts\python.exe flatcam.py`. Open Preferences → Plugins: the xTool group shows without errors and `log.txt` gets no new traceback.
- [ ] **Step 5: Commit** `feat(xtool): factory defaults and preferences`.

### Task 7: Plugin panel and guided registration

**Files:**
- Create: `appPlugins/ToolXTool.py`
- Modify: `appPlugins/__init__.py`, `appMain.py` (instantiate next to `self.laser_tool`, install like the others)

**Interfaces:**
- Consumes: `XToolSettings`, `Registration`, `Mark`, `board_bounds`.
- Produces:
  - `ToolXTool(AppTool)` with `pluginName = _("xTool Job")`.
  - `settings_from_ui() -> XToolSettings`
  - `registration_from_ui() -> Registration`
  - `on_suggest_marks()`
  - `on_pick_mark(which: str)`, where `which` is `'a'` or `'b'`
  - `draw_marks()`
  - `update_export_enabled()`
  - Shortcut `Ctrl+Alt+X`. Grep `appMain.py`, `appGUI/MainGUI.py` and `appPlugins/*.py` for `Ctrl+Alt+X` / `'X'` with the Ctrl+Alt modifiers. If it's taken, pick another free one and record it in `FEATURES.md`.

- [ ] **Step 1: Build the UI** from the spec §Panel sketch.
  - **Object combos:** FCComboBox over the collection, Gerber roots for copper/legend/outline and Excellon for drills (pattern: `ToolLaser.on_type_obj_index_changed`). "(none)" is allowed for the bottom layers, legends and drills.
  - **Mark diameter:** an editable FCComboBox with `MARK_DIA_CHOICES`.
  - **Defaults:** load from `app.options['tools_xtool_*']` in `set_tool_ui()`.
- [ ] **Step 2: Guided registration.**
  - **Suggest:** `on_suggest_marks()` runs on open, and whenever the outline/top copper/method/direction/margin changes.
  - **Picking:** `on_pick_mark` copies `ToolDblSided.on_pick_hole` / `on_mouse_click_release`: connect `mouse_release`, convert the event position with `self.app.plotcanvas.translate_coords`, snap if grid snap is on, and restore the app handler afterwards. In pin mode, apply `reg.constrain`.
  - **Drawing:** `draw_marks()` draws ring + cross for both marks and the flip line on `self.app.tool_shapes`. Clear, add, then `redraw()`. That works on both backends; check how `ToolDblSided` draws its axis.
  - **Validation:** `update_export_enabled()` runs `settings.validate()` + `registration.validate(board_poly)`. Errors disable "Export xTool Job" and show in a red status label. Warnings show in amber and don't block.
- [ ] **Step 3: Manual check:**
  1. Run the app and load `N:\Projects\kiCad-PCB\SmartPowerMonitor` Gerbers (`B_Cu`, `Edge_Cuts`).
  2. Open xTool Job: the suggested marks show at the corners and the flip line is drawn.
  3. Pick mark B on the canvas: the fields update.
  4. Switch to pin: the marks move onto the centre line.
  5. Drag mark A to 5 mm apart: export is disabled with a message.
  6. Check `log.txt` has no tracebacks.
- [ ] **Step 4: Commit** `feat(xtool): plugin panel with guided registration marks`.

### Task 8: Export orchestration and CNC G-code

**Files:**
- Modify: `appPlugins/ToolXTool.py`
- Test: `tests/test_xtool_export_helpers.py` (pure helpers), `tests/xtool_smoke.py` (real App)

**Interfaces:**
- Consumes: `build_job`, `alignment_preamble`, `job_files_for`, `stale_files`, `sanitise_name`, `build_test_patterns`.
- Produces, as module-level pure helpers in `ToolXTool.py` (no Qt in their bodies, so they can be imported for tests):
  - `to_mm_factor(units: str) -> float`: `'IN'` → 25.4, `'MM'` → 1.0
  - `scale_tools_dict(tools, f) -> dict`
  - `marks_excellon_tools(reg, dia, board_drills, offset) -> dict`: builds an Excellon `tools` dict where tool 1 is the marks (`{'tooldia': dia, 'drills': [Point…], 'slots': [], 'solid_geometry': []}`), followed by the board drills. Every point is translated by `offset = (-a.x, -a.y)`. A `marks_only=True` variant exists.
  - `ToolXTool.on_export()`, `ToolXTool.on_export_tests()`

- [ ] **Step 1: Write failing helper tests**

```python
def test_inch_project_converts_to_mm():
    assert to_mm_factor('IN') == 25.4 and to_mm_factor('MM') == 1.0

def test_marks_excellon_translated_to_mark_a():
    t = marks_excellon_tools(REG, 3.175, [(1.0, [Mark(10, 10)])], (3, 3))
    assert t[1]['tooldia'] == 3.175 and [ (p.x, p.y) for p in t[1]['drills'] ] == [(0, 0), (76, 56)]
    assert [(p.x, p.y) for p in t[2]['drills']] == [(13, 13)]

def test_marks_only_variant():
    t = marks_excellon_tools(REG, 3.175, [(1.0, [Mark(10, 10)])], (3, 3), marks_only=True)
    assert list(t) == [1]
```

- [ ] **Step 2: Run.** Expected: FAIL. Then implement the helpers and run again. Expected: `3 passed`.
- [ ] **Step 3: Implement `on_export()`.** It runs in `app.worker_task` and reports via `app.inform`.
  1. Read the objects and multiply by `to_mm_factor(app.app_units)`. Build the `BoardInput`: legend and outline are `unary_union` of the Gerber's `solid_geometry` / `follow_geometry`. Drills come from the Excellon `tools[*]['drills']`.
  2. Run `build_job`, then write `files` into `<out>/<sanitised board>/`. Create the folder if it's missing, and remove `stale_files(...)` first.
  3. CNC, in mm, in the app units (assume the CNC runs mm). Use temp objects named `_xtool_tmp_<board>_*`, created with `app.app_obj.new_object(..., plot=False)`:
     - an Excellon from `marks_excellon_tools(..., marks_only=True)`, then `drillcncjob` → `_marks_drill.nc`
     - an Excellon from the full `marks_excellon_tools`, then `drillcncjob` → `_drill.nc`, plus the existing `export_excellon` → `_drill.drl`
     - a geometry built from the outline follow geometry offset outward by `tooldia/2` and translated by `-A`, then `cncjob` with `z_cut`, `dpp`, `feedrate`, `tooldia`, `pp` → `_outline.nc`
     - run each Tcl command with `self.app.shell.tcl.eval` (see `appAutomation/job_runner.py`) and `-pp` set to `tools_xtool_pp`
     - export each with `cnc_obj.export_gcode(path, preamble=alignment_preamble(reg).replace('{SAFE_Z}', fmt(safe_z)), to_file=True)`
     - put a mark A/B comment header in the preamble text
     - delete every temp object with `self.app.collection.delete_by_name` in a `finally`
  4. If the preprocessor name contains "laser" or "Marlin", warn that `M0` may not pause (spec: comment + dwell fallback). Swap `M0` for `G4 P30` in the preamble when the user picked a preprocessor known to lack `M0`. v1 list: names containing `Roland`, `hpgl`.
  5. Finish with a status message naming the folder and the warnings (`JobResult.warnings` + validation warnings).
- [ ] **Step 4: Implement `on_export_tests()`.** It writes `build_test_patterns(settings)` into `<out>/xtool_tests/`.
- [ ] **Step 5: Write `tests/xtool_smoke.py`.** Model it on `tests/etch_test.py`: start the App, open `tests_laser/square.gbr` as top copper and as outline, set the marks via `on_suggest_marks()`, point the out dir at a temp folder, and call the export synchronously (expose `_export_sync()`, which `on_export` wraps in the worker). Then assert that:
  - the `_top_laser.svg`, `_job.txt`, `_marks_drill.nc`, `_drill.nc`, `_drill.drl` and `_outline.nc` files all exist
  - each `.nc` contains `M0` twice before its first `G1`
  - `_drill.drl` contains the 3.175 tool
  - no object named `_xtool_tmp_` is left in the collection

  Print `XTOOL SMOKE: PASS=n FAIL=n` and exit via `os._exit`.
- [ ] **Step 6: Run** `.venv-build\Scripts\python.exe tests\xtool_smoke.py`. Expected: `FAIL=0`. Then run `.venv-build\Scripts\python.exe tests\run_all.py`. Expected: `ALL SUITES: PASS`.
- [ ] **Step 7: Manual check.**
  1. Export the SmartPowerMonitor board.
  2. Open `_top_laser.svg` in a browser or Inkscape: true size, upright, separate colours, marks present.
  3. Open `_outline.nc`: the alignment preamble comes after the header.
- [ ] **Step 8: Commit** `feat(xtool): job export with CNC drill/outline G-code and test patterns`.

### Task 9: Docs, version, build

**Files:** Modify `CHANGELOG.md`, `FEATURES.md`, `appMain.py` (version), `installer_windows.iss`, `tests/README.md` (smoke harness), `CLAUDE.md` (the `tests/` folder now exists — fix the "no test suite" line).

- [ ] **Step 1:** Add a CHANGELOG entry dated 2026-11-26 for version 8.998.13: "xTool Job export plugin". Add a FEATURES.md section with the shortcut, the outputs and the step sequence. Bump the version in both places.
- [ ] **Step 2:** Run `.venv-build\Scripts\python.exe tests\run_all.py` and `tests\xtool_smoke.py`. Expected: all pass. Run `.\build_windows.ps1` and launch `dist\FlatCAM_Plus\FlatCAM_Plus.exe`: the plugin opens from the Plugins menu, and `log.txt` gets no new traceback. If it fails because `appPlugins.xtool_core` is missing in the frozen build, add `appPlugins.xtool_core` to `hiddenimports` in `flatcam.spec`.
- [ ] **Step 3: Commit** `docs(xtool): changelog, features, version 8.998.13`.
