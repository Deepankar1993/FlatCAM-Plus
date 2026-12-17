# tests/

Verification for FlatCAM Plus. Two kinds:

- **Headless suites** (`tests/test_*.py`, including the `test_xtool_*.py` suites for the xTool Job core) need no
  Qt window; run them all with `.venv-build\Scripts\python.exe tests\run_all.py` (prints `ALL SUITES: PASS`).
- **Real-App harnesses** (below) instantiate the real `App` (a Qt window opens briefly), exercise hot paths,
  then self-quit. They are dev tools, not CI.

Run them with the build virtualenv (the one that has PyQt6/shapely/vispy), from the
**repo root**:

```sh
.venv-build\Scripts\python.exe tests\perf_probe.py
.venv-build\Scripts\python.exe tests\etch_test.py
.venv-build\Scripts\python.exe tests\xtool_smoke.py
.venv-build\Scripts\python.exe tests\ui_speed_smoke.py
.venv-build\Scripts\python.exe tests\legacy_dxf_smoke.py
.venv-build\Scripts\python.exe tests\features_smoke.py
set FC_TEST_LEGACY=1 && .venv-build\Scripts\python.exe tests\legacy_dxf_smoke.py
set FC_TEST_LEGACY=1 && .venv-build\Scripts\python.exe tests\features_smoke.py
```

- **perf_probe.py** — loads a sample Gerber and times the interactive hot paths
  (open+parse+plot, a burst of mouse-move events, `info()` status updates, plot-checkbox
  toggle). Prints a PASS/FAIL summary with millisecond timings. Use it to catch
  interactive-performance regressions.
- **etch_test.py** — functional smoke test for the Etch Compensation plugin: a valid
  etch factor creates a `<name>_comp` object; a `0`/negative factor is rejected
  gracefully (no crash). Prints `ETCH TEST: PASS=n FAIL=n`.
- **xtool_smoke.py** — end-to-end test of the xTool Job plugin on the real App: loads sample Gerbers,
  suggests marks, exports a job folder (SVGs, `.nc`, `.drl`, `job.txt`), checks alignment `M0` pauses, `G21`,
  the 3.175 mm mark tool, test patterns, stale-file removal and that no temp objects remain; also drives the
  real `on_export()` worker path. Prints `XTOOL SMOKE: PASS=n FAIL=n`.
- **ui_speed_smoke.py** — checks the UI speed work on the real App: every Plugins-menu panel opens from
  its menu entry, a second click keeps it open, reopening reuses the same panel without connecting a
  handler twice, Reset still works; Move to Origin moves the geometry, the drawn shapes and the
  embedded source, and rebuilds the source only when it is read. Loading: a closed plugin's object list
  still shows the newest object, a Gerber parsed in a helper process matches the in-thread parse (and keeps
  the object's own settings), a project survives save -> open, and a helper wait gives up when New Project
  replaces the pool. Prints `UI SPEED SMOKE: PASS=n FAIL=n`.
- **legacy_dxf_smoke.py** — on the 3D engine, or the legacy 2D (matplotlib) engine with
  `FC_TEST_LEGACY=1` (forced in memory, saved settings untouched): load and plot a Gerber and an
  Excellon, Move to Origin, open every plugin, export a Geometry to DXF and import it back as Geometry
  and as Gerber, and a project round trip. Prints `LEGACY/DXF SMOKE (2D|3D): PASS=n FAIL=n`.
- **features_smoke.py** — the board-to-job features on the real App, with a temporary recipes file:
  a mill recipe fills a Job Automation plan (and the plan runs), the plan saves back as a recipe, a laser
  recipe fills xTool Job and warns above the M2 limits; Board to Job makes the mill and the xTool job
  from a KiCad-style folder with the window never frozen over 1 s; Toolpath Preview estimates a job's
  time, animates it smoothly and finds a too-narrow gap and a too-thin track; Board Panel puts two
  different boards on one blank and the panel isolates and drills; with no folder, Board to Job uses the
  panel's layers, not the original boards' loaded next to it (or the selected objects). `FC_TEST_LEGACY=1`
  runs it all on the 2D engine (there the big-job animation needs 3 frames/s, not 10: each 2D frame
  redraws every loaded object). Prints `FEATURES SMOKE (3D|2D): PASS=n FAIL=n`.

Each script puts the repo root on `sys.path` and `chdir`s to it, so it can be launched
from anywhere, and exits via `os._exit` so no "Save changes?" dialog appears.
