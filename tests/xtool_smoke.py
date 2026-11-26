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
    record("buttons_reenabled_after_async", tool.ui.export_button.isEnabled(), "")

    # a failing CNC phase must not leave old G-code next to the new SVGs
    async_dir = os.path.join(out_dir, "smoke_async")
    cnc_files = ["smoke_async_" + s for s in ("marks_drill.nc", "drill.nc", "drill.drl", "outline.nc")]
    had_old = all(os.path.isfile(os.path.join(async_dir, f)) for f in cnc_files)

    def _boom(cmd):
        raise RuntimeError("simulated Tcl failure")

    tool._tcl = _boom
    try:
        summary = tool._export_sync()
    finally:
        del tool._tcl
    _pump(app_qt, 10)
    left_cnc = [f for f in cnc_files if os.path.isfile(os.path.join(async_dir, f))]
    record("cnc_failure_reported", bool(summary and summary.get('cnc_error')), str(summary and summary.get('cnc_error')))
    record("cnc_failure_removes_old_gcode", had_old and not left_cnc, "had_old=%s left=%s" % (had_old, left_cnc))
    record("cnc_failure_keeps_svg", os.path.isfile(os.path.join(async_dir, "smoke_async_top_laser.svg")), "")
    left = [n for n in fc.collection.get_names() if n.startswith("_xtool_tmp_")]
    record("no_temp_objects_left_failure", not left, str(left))
    record("buttons_reenabled_after_failure", tool.ui.export_button.isEnabled(), "")

    # the user's cncjob_prepend snippet follows the alignment preamble
    opts = getattr(fc.options, 'options', fc.options)
    prev_prepend = opts.get('cncjob_prepend', '')
    dict.__setitem__(opts, 'cncjob_prepend', '(USER PREPEND)')
    try:
        tool.ui.name_entry.set_value("smoke prepend")
        tool._export_sync()
        _pump(app_qt, 10)
        txt = open(os.path.join(out_dir, "smoke_prepend", "smoke_prepend_outline.nc"), encoding="utf-8").read()
        i_b, i_p = txt.find("over mark B"), txt.find("(USER PREPEND)")
        record("user_prepend_after_preamble", 0 < i_b < i_p, "B at %d, prepend at %d" % (i_b, i_p))
    finally:
        dict.__setitem__(opts, 'cncjob_prepend', prev_prepend)

    # inch project: the same 8 mm-number square is now 8 inch; the CNC files must still be mm
    opts = getattr(fc.options, 'options', fc.options)
    prev_units, prev_app, prev_io = opts['units'], fc.app_units, fc.f_handlers.app_units
    dict.__setitem__(opts, 'units', 'IN')
    fc.app_units = 'IN'
    fc.f_handlers.app_units = 'IN'
    try:
        tool._board_cache.clear()
        tool.ui.name_entry.set_value("smoke inch")
        tool.on_suggest_marks()
        _pump(app_qt)
        reg_in = tool.registration_from_ui()
        pre_rapid = opts['tools_drill_feedrate_rapid']
        summary = tool._export_sync()
        _pump(app_qt, 10)
        record("inch_units_restored", fc.app_units == 'IN' and opts['units'] == 'IN'
               and fc.f_handlers.app_units == 'IN'
               and opts['tools_drill_feedrate_rapid'] == pre_rapid, "")
        inch_dir = os.path.join(out_dir, "smoke_inch")
        drill = open(os.path.join(inch_dir, "smoke_inch_drill.nc"), encoding="utf-8").read()
        outl = open(os.path.join(inch_dir, "smoke_inch_outline.nc"), encoding="utf-8").read()
        b = "X%.4f Y%.4f" % (reg_in.b.x - reg_in.a.x, reg_in.b.y - reg_in.a.y)
        # outline 1..9 in -> 25.4..228.6 mm; margin 8 mm -> A = 17.4, B = 236.6 -> B - A = 219.2
        record("inch_mark_B_in_mm", b == "X219.2000 Y219.2000" and b in drill and b in outl, b)
        record("inch_gcode_G21", "G21" in drill and "G21" in outl and "G20" not in drill + outl, "")
        record("inch_drill_feed_mm", "F100.00" in drill and "Z-1.8000" in drill, "")
        record("inch_drill_single_plunge", drill.count("G01 Z-") == drill.count("G01 Z-1.8000"), "")
        record("inch_toolchange_z_mm", "(Z Toolchange: 381" in drill, "15 in -> 381 mm")
        record("inch_outline_feeds_mm", "F150.00" in outl and "F100.00" in outl and "Z-0.2500" in outl
               and "Z-0.5000" in outl, "feed 150, plunge 100 (drill feed), dpp 0.25 mm")
        # outline 25.4..228.6 mm, minus A (17.4), offset 0.4 mm outward -> 7.6 .. 211.6
        record("inch_outline_coords_mm", "X7.6000" in outl and "X211.6000" in outl, "")
        left = [n for n in fc.collection.get_names() if n.startswith("_xtool_tmp_")]
        record("no_temp_objects_left_inch", not left, str(left))
    except Exception as e:
        record("inch_case", False, repr(e))
        traceback.print_exc()
    finally:
        dict.__setitem__(opts, 'units', prev_units)
        fc.app_units = prev_app
        fc.f_handlers.app_units = prev_io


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
