#!/usr/bin/env python3
"""
xtool_smoke.py -- Functional smoke test for the xTool Job export (real App, PyQt6).

Loads tests_laser/square.gbr as top copper and as outline, suggests the marks, exports to
a temp folder through ToolXTool._export_sync() and checks:

  * the SVG, job.txt, both drill .nc files, the .drl and the outline .nc exist
  * every .nc has both alignment M0 pauses before the first cutting/drilling move that
    follows the preamble (and the preamble comes after the header / start code)
  * the .drl carries the 3.175 mm mark tool
  * no _xtool_tmp_ object is left in the project
  * the test-pattern export writes its files

    .venv-build\\Scripts\\python.exe tests\\xtool_smoke.py

Exits via os._exit so no "Save changes?" dialog appears.
"""

import os
import shutil
import sys
import tempfile
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.chdir(ROOT)

from PyQt6 import QtWidgets
from PyQt6.QtCore import QTimer

from appGUI import VisPyPatches

RESULTS = []


def record(name, ok, detail=""):
    status = "PASS" if ok else "FAIL"
    RESULTS.append((name, status, detail))
    print("[%-4s] %-44s %s" % (status, name, detail), flush=True)


def _pump(app_qt, n=8):
    for _ in range(n):
        app_qt.processEvents()


def _load(app_qt, fc, path, outname):
    fc.f_handlers.open_gerber(path, outname=outname, plot=False)
    for _ in range(200):
        _pump(app_qt, 4)
        if outname in fc.collection.get_names():
            return True
    return False


def _pauses_before_first_cut(text):
    """(M0 count after the preamble start and before the first G1 that follows it,
    index of the preamble start)."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.startswith('(xTool job: alignment check)')), None)
    if start is None:
        return 0, None
    n = 0
    for ln in lines[start:]:
        s = ln.strip()
        if s.startswith('G1') or s.startswith('G01'):
            break
        if s.startswith('M0') and not s.startswith('M05') and not s.startswith('M03'):
            n += 1
    return n, start


def run_tests(app_qt, fc, out_dir):
    sample = os.path.join(ROOT, "tests_laser", "square.gbr")
    ok = _load(app_qt, fc, sample, "sq_top") and _load(app_qt, fc, sample, "sq_edge")
    record("load_gerbers", ok, str(sorted(fc.collection.get_names())))
    if not ok:
        return

    tool = fc.xtool_tool
    tool.run(toggle=False)
    _pump(app_qt)
    tool.refresh_layer_combos()
    tool.ui.top_copper_combo.set_value("sq_top")
    tool.ui.outline_combo.set_value("sq_edge")
    tool.ui.name_entry.set_value("smoke board")
    # square.gbr is an 8 mm square: a wide margin keeps the marks >= 20 mm apart
    tool.ui.margin_entry.set_value(8.0)
    tool.on_suggest_marks()
    tool.ui.out_dir_entry.set_value(out_dir)
    _pump(app_qt)
    reg = tool.registration_from_ui()
    record("marks_suggested", reg is not None, repr(reg))
    record("export_enabled", tool.ui.export_button.isEnabled(), tool.ui.status_label.text()[:80])

    summary = tool._export_sync()
    _pump(app_qt, 20)
    record("export_returned_summary", summary is not None, str(summary and summary['warnings']))
    folder = os.path.join(out_dir, "smoke_board")
    for sfx in ("top_laser.svg", "job.txt", "marks_drill.nc", "drill.nc", "drill.drl", "outline.nc"):
        p = os.path.join(folder, "smoke_board_" + sfx)
        record("exists_" + sfx, os.path.isfile(p) and os.path.getsize(p) > 0, p)

    for sfx in ("marks_drill.nc", "drill.nc", "outline.nc"):
        p = os.path.join(folder, "smoke_board_" + sfx)
        if not os.path.isfile(p):
            record("m0_" + sfx, False, "missing")
            continue
        text = open(p, encoding="utf-8").read()
        n, start = _pauses_before_first_cut(text)
        record("m0_twice_before_first_cut_" + sfx, n >= 2, "M0 before first G1: %d" % n)
        record("preamble_after_header_" + sfx, bool(start) and start > 0, "preamble line %s" % start)
        record("gcode_mm_" + sfx, "G21" in text, "")
        b = "X%.4f Y%.4f" % (reg.b.x - reg.a.x, reg.b.y - reg.a.y)
        record("preamble_has_mark_B_" + sfx, b in text, b)

    p = os.path.join(folder, "smoke_board_drill.drl")
    drl = open(p, encoding="utf-8").read() if os.path.isfile(p) else ""
    record("drl_has_3.175_tool", "C3.1750" in drl, [ln for ln in drl.splitlines() if "C" in ln and ln.startswith("T")])

    left = [n for n in fc.collection.get_names() if n.startswith("_xtool_tmp_")]
    record("no_temp_objects_left", not left, str(left))

    tests_folder = tool.on_export_tests()
    record("test_patterns_written", bool(tests_folder) and len(os.listdir(tests_folder)) == 3,
           str(tests_folder and os.listdir(tests_folder)))

    # stale files: an old outline.nc is removed when the outline is set to (none)
    tool.ui.outline_combo.set_value("(none)")
    _pump(app_qt)
    tool.on_suggest_marks()
    tool._export_sync()
    _pump(app_qt, 10)
    record("stale_outline_removed",
           not os.path.isfile(os.path.join(folder, "smoke_board_outline.nc")), "")
    left = [n for n in fc.collection.get_names() if n.startswith("_xtool_tmp_")]
    record("no_temp_objects_left_2", not left, str(left))

    # the real button path: worker thread for the SVGs, CNC phase back on the GUI thread
    tool.ui.outline_combo.set_value("sq_edge")
    tool.ui.name_entry.set_value("smoke async")
    tool.on_suggest_marks()
    _pump(app_qt)
    tool.on_export()
    target = os.path.join(out_dir, "smoke_async", "smoke_async_outline.nc")
    for _ in range(600):
        _pump(app_qt, 4)
        if os.path.isfile(target):
            break
        time.sleep(0.05)
    _pump(app_qt, 20)
    record("async_export_outline_written", os.path.isfile(target), target)
    left = [n for n in fc.collection.get_names() if n.startswith("_xtool_tmp_")]
    record("no_temp_objects_left_async", not left, str(left))


def main():
    VisPyPatches.apply_patches()
    app_qt = QtWidgets.QApplication(sys.argv)
    from appMain import App
    fc = App(qapp=app_qt)
    out_dir = tempfile.mkdtemp(prefix="xtool_smoke_")

    keepalive = QTimer()
    keepalive.timeout.connect(lambda: None)
    keepalive.start(100)

    def _go():
        try:
            run_tests(app_qt, fc, out_dir)
        except Exception:
            traceback.print_exc()
            record("harness", False, "exception")
        finally:
            n_pass = sum(1 for _, s, _ in RESULTS if s == "PASS")
            n_fail = sum(1 for _, s, _ in RESULTS if s == "FAIL")
            print("\n" + "=" * 64, flush=True)
            print("output: %s" % out_dir)
            print("XTOOL SMOKE: PASS=%d FAIL=%d" % (n_pass, n_fail), flush=True)
            print("=" * 64, flush=True)
            if not os.environ.get("XTOOL_SMOKE_KEEP"):
                shutil.rmtree(out_dir, ignore_errors=True)
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(1 if n_fail else 0)

    QTimer.singleShot(2500, _go)

    def _hard_kill():
        print("[FAIL] hard-kill fallback fired -- harness hung", flush=True)
        os._exit(2)

    QTimer.singleShot(180000, _hard_kill)
    app_qt.exec()
    os._exit(0)


if __name__ == "__main__":
    main()
