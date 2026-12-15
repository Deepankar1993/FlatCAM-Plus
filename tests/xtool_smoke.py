#!/usr/bin/env python3
"""
xtool_smoke.py -- Functional smoke test for the xTool Job export (real App, PyQt6).

Loads a 40 mm square (written to the temp folder) as top copper and as outline, suggests
inside marks (the SVG frame is the board outline), exports to a temp folder through ToolXTool._export_sync() and checks:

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
import re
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


# 40 mm square outline (1..41 mm), used as top copper and as outline: room for inside marks
BIG_SQUARE_GBR = """%FSLAX26Y26*%
%MOMM*%
%ADD10C,0.200000*%
D10*
X1000000Y1000000D02*
X41000000Y1000000D01*
X41000000Y41000000D01*
X1000000Y41000000D01*
X1000000Y1000000D01*
M02*
"""

SAMPLE_DRL = """M48
METRIC,TZ
T1C0.800
T2C1.000
%
T1
X3.000Y3.000
X7.000Y7.000
T2
X5.000Y3.000
M30
"""

# tools NOT in ascending diameter order (T1 is the bigger bit)
SAMPLE_DRL_DESC = """M48
METRIC,TZ
T1C1.200
T2C0.800
%
T1
X3.000Y3.000
X7.000Y7.000
T2
X5.000Y3.000
M30
"""


def _load_excellon(app_qt, fc, path, outname):
    fc.f_handlers.open_excellon(path, outname=outname, plot=False)
    for _ in range(200):
        _pump(app_qt, 4)
        if outname in fc.collection.get_names():
            return True
    return False


def _drill_tool_order(text):
    """Tool diameters in the order they are drilled (from the 'Tool Diameter' comments that
    follow each tool change), and the line index of the preamble / first drilling move."""
    import re
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.startswith('(xTool job: alignment check)')), -1)
    order = []
    for ln in lines[start + 1:]:
        m = re.search(r'Tool Dia(?:meter)?[^0-9]*([0-9.]+)', ln, re.IGNORECASE) or \
            re.match(r'^T\d+.*?C([0-9.]+)', ln)
        if m:
            d = round(float(m.group(1)), 3)
            if not order or order[-1] != d:
                order.append(d)
    return order


def run_tests(app_qt, fc, out_dir):
    sample = os.path.join(ROOT, "tests_laser", "square.gbr")       # 8 mm square
    big = os.path.join(out_dir, "big_square.gbr")
    with open(big, "w") as fh:
        fh.write(BIG_SQUARE_GBR)
    ok = (_load(app_qt, fc, sample, "sq_small") and _load(app_qt, fc, big, "sq_top")
          and _load(app_qt, fc, big, "sq_edge"))
    record("load_gerbers", ok, str(sorted(fc.collection.get_names())))
    if not ok:
        return

    tool = fc.xtool_tool
    tool.run(toggle=False)
    _pump(app_qt)
    tool.refresh_layer_combos()
    # pin the mark size: the expectations below must not depend on the user's saved prefs
    tool._set_mark_dia(3.175)
    tool.ui.mark_ring_entry.set_value(0.3)
    tool.ui.mark_keepout_entry.set_value(0.5)
    tool.ui.top_copper_combo.set_value("sq_small")
    tool.ui.outline_combo.set_value("sq_small")
    tool.ui.name_entry.set_value("smoke board")
    # square.gbr is an 8 mm square: a wide margin keeps the marks >= 20 mm apart
    tool.ui.margin_entry.set_value(8.0)
    # no room inside an 8 mm board: inside placement stops and says so (no fallback)
    tool.ui.mark_place_radio.set_value('inside')
    for key in 'abcd':
        tool._write_mark(key, None)
    tool.on_suggest_marks()
    _pump(app_qt)
    status = tool.ui.status_label.text()
    record("inside_small_board_refused", tool.registration_from_ui() is None
           and 'at least 3' in status and not tool.ui.export_button.isEnabled(), status[:160])
    # outside placement on the small board: four lopsided marks beyond the outline, exportable
    tool.ui.mark_place_radio.set_value('outside')
    tool.on_suggest_marks()
    _pump(app_qt)
    r_out = tool.registration_from_ui()
    bx = tool._board_info()[0]
    record("outside_four_marks_off_board", r_out is not None and len(r_out.marks) == 4
           and all(not (bx[0] < m.x < bx[2] and bx[1] < m.y < bx[3]) for m in r_out.marks), str(r_out))
    record("outside_marks_export_enabled", tool.ui.export_button.isEnabled(),
           tool.ui.status_label.text()[:160])
    tool.ui.mark_place_radio.set_value('inside')
    # the 40 mm board: inside marks, as far apart as the board allows
    tool.ui.top_copper_combo.set_value("sq_top")
    tool.ui.outline_combo.set_value("sq_edge")
    tool.on_suggest_marks()
    # a relative output folder is taken from the saved project's folder
    prev_proj = fc.project_filename
    tool.ui.out_dir_entry.set_value("xtool-out")
    fc.project_filename = None
    try:
        tool._out_root()
        unsaved_refused = False
    except ValueError:
        unsaved_refused = True
    record("relative_out_dir_needs_saved_project", unsaved_refused, "")
    fc.project_filename = os.path.join(out_dir, "proj", "board.FlatPrj")
    got = tool._out_root()
    record("relative_out_dir_in_project_folder",
           got == os.path.join(out_dir, "proj", "xtool-out"), got)
    fc.project_filename = prev_proj
    tool.ui.out_dir_entry.set_value(out_dir)
    _pump(app_qt)
    reg = tool.registration_from_ui()
    record("marks_suggested", reg is not None, repr(reg))
    # copper ring inner edge at 1.1 mm: ring + 1 mm keep-out puts A near (4.16, 4.16)
    record("marks_inside_diagonal", reg is not None and 4.0 < reg.a.x < 4.4 and 4.0 < reg.a.y < 4.4
           and 37.6 < reg.b.x < 38.0 and 37.6 < reg.b.y < 38.0, repr(reg))
    record("export_enabled", tool.ui.export_button.isEnabled(), tool.ui.status_label.text()[:80])

    # board moved after the marks were placed (Move to Origin): the export re-places them
    def _shift(d):
        for n in ("sq_top", "sq_edge"):
            fc.collection.get_by_name(n).offset((d, d))
    try:
        _shift(100.0)
        tool.collect_export_job()
        moved = tool.registration_from_ui()
        record("marks_follow_moved_board", moved is not None and reg is not None
               and abs(moved.a.x - reg.a.x - 100.0) < 0.05 and abs(moved.a.y - reg.a.y - 100.0) < 0.05,
               repr(moved))
    except Exception as e:
        record("marks_follow_moved_board", False, repr(e))
    finally:
        _shift(-100.0)
        tool.collect_export_job()
        _pump(app_qt)

    summary = tool._export_sync()
    _pump(app_qt, 20)
    record("export_returned_summary", summary is not None, str(summary and summary['warnings']))
    folder = os.path.join(out_dir, "smoke_board")
    for sfx in ("F_Cu_laser.svg", "job.txt", "marks_drill.nc", "drill.nc", "drill.drl", "outline.nc"):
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
    coords = [ln for ln in drl.splitlines() if ln.startswith("X")]
    record("drl_metric_decimal_coords", bool(coords) and all("." in ln for ln in coords) and "METRIC" in drl,
           str(coords[:2]))

    left = [n for n in fc.collection.get_names() if n.startswith("_xtool_tmp_")]
    record("no_temp_objects_left", not left, str(left))

    # board drills: the mark tool (3.175, the largest) must be drilled FIRST in _drill.nc
    drl_path = os.path.join(out_dir, "sample_drills.drl")
    with open(drl_path, "w") as fh:
        fh.write(SAMPLE_DRL)
    ok = _load_excellon(app_qt, fc, drl_path, "sq_drills")
    record("load_excellon", ok, "")
    tool.refresh_layer_combos()
    tool.ui.drills_combo.set_value("sq_drills")
    tool.ui.name_entry.set_value("smoke drills")
    _pump(app_qt)
    summary = tool._export_sync()
    _pump(app_qt, 20)
    p = os.path.join(out_dir, "smoke_drills", "smoke_drills_drill.nc")
    dtext = open(p, encoding="utf-8").read() if os.path.isfile(p) else ""
    order = _drill_tool_order(dtext)
    record("drill_mark_tool_first", bool(order) and order[0] == 3.175, "tool order %s" % order)
    record("drill_all_tools_present", sorted(order) == [0.8, 1.0, 3.175], "tool order %s" % order)
    body = dtext.splitlines()
    pre = next((i for i, ln in enumerate(body) if ln.startswith('(xTool job: alignment check)')), 0)
    body = [ln.strip() for ln in body[pre:]]
    stops = [i for i, ln in enumerate(body) if ln == 'M05']
    plunges = [i for i, ln in enumerate(body) if ln.startswith('G01 Z-')]
    record("drill_end_code_once_at_end", len(stops) == 1 and bool(plunges) and stops[0] > plunges[-1],
           "M05 at %s, last plunge at %s" % (stops, plunges[-1:] if plunges else None))
    if os.environ.get("XTOOL_SMOKE_DUMP"):
        print(dtext)

    # drillcncjob -order: only fwd / none (alias no); a bad value is a visible Tcl error
    from appAutomation.job_runner import is_failure_result

    def _tcl_try(cmd):
        try:
            res = fc.shell.tcl.eval(cmd)
            return not is_failure_result(res), str(res)
        except Exception as e:
            return False, repr(e)

    ok_rev, msg_rev = _tcl_try("drillcncjob sq_drills -drillz -1 -toolchangez 15 -order rev -outname _ord_rev")
    # raise_tcl_error() shows the message in the Tcl shell; the command returns 'fail', no object
    record("order_rev_rejected", not ok_rev and "_ord_rev" not in fc.collection.get_names(), msg_rev[:100])
    ok_no, msg_no = _tcl_try("drillcncjob sq_drills -drillz -1 -toolchangez 15 -order no -outname _ord_no")
    record("order_no_alias_accepted", ok_no and "_ord_no" in fc.collection.get_names(), msg_no[:100])
    # upstream drillcncjob: a NON-ascending Excellon (T1 bigger than T2) with the default -order fwd
    # must still end with exactly one spindle stop after the last plunge, and the first tool change
    # must not happen below -toolchangez even when -startz is lower
    desc_path = os.path.join(out_dir, "desc_drills.drl")
    with open(desc_path, "w") as fh:
        fh.write(SAMPLE_DRL_DESC)
    record("load_desc_excellon", _load_excellon(app_qt, fc, desc_path, "desc_drills"), "")
    ok_fwd, msg_fwd = _tcl_try("drillcncjob desc_drills -drillz -1 -toolchangez 15 -startz 2 -endz 15 "
                               "-pp GRBL_11 -outname _ord_fwd")
    fwd_text = ""
    fwd_obj = fc.collection.get_by_name("_ord_fwd")
    if ok_fwd and fwd_obj is not None:
        fwd_path = os.path.join(out_dir, "desc_fwd.nc")
        fwd_obj.export_gcode(fwd_path, to_file=True)
        fwd_text = open(fwd_path, encoding="utf-8").read() if os.path.isfile(fwd_path) else ""
    fl = [ln.strip() for ln in fwd_text.splitlines()]
    f_stops = [i for i, ln in enumerate(fl) if ln == 'M05']
    f_plunges = [i for i, ln in enumerate(fl) if ln.startswith('G01 Z-')]
    record("fwd_desc_end_code_at_end", len(f_stops) == 1 and bool(f_plunges) and f_stops[0] > f_plunges[-1],
           "%s M05 at %s, last plunge at %s" % (msg_fwd[:60], f_stops, f_plunges[-1:]))
    first_m6 = next((i for i, ln in enumerate(fl) if ln == 'M6'), None)
    tc_z = None
    if first_m6 is not None:
        for ln in reversed(fl[:first_m6]):
            if ln.startswith('G00 Z'):
                tc_z = float(ln[5:])
                break
    record("first_toolchange_not_below_toolchangez", tc_z is not None and tc_z >= 15.0, "Z=%s" % tc_z)

    for n in ("_ord_rev", "_ord_no", "_ord_fwd"):
        if fc.collection.get_by_name(n) is not None:
            fc.collection.delete_by_name(n, select_project=False)
    _pump(app_qt)
    tool.ui.drills_combo.set_value("(none)")
    tool.ui.name_entry.set_value("smoke board")
    _pump(app_qt)

    tests_folder = tool.on_export_tests()
    record("test_patterns_written", bool(tests_folder) and len(os.listdir(tests_folder)) == 4,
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
    record("cnc_failure_keeps_svg", os.path.isfile(os.path.join(async_dir, "smoke_async_F_Cu_laser.svg")), "")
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

    # an SVG-phase failure part way must not leave old G-code (for old marks) or a mix of files
    pre_dir = os.path.join(out_dir, "smoke_prepend")
    before = sorted(os.listdir(pre_dir))
    calls = {"n": 0}
    real_write = tool._write_text

    def _fail_second(path, text):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("simulated disk full")
        real_write(path, text)

    tool._write_text = _fail_second
    try:
        summary = tool._export_sync()
    finally:
        del tool._write_text
    _pump(app_qt, 10)
    after = sorted(os.listdir(pre_dir))
    record("svg_failure_reported", summary is None, "")
    record("svg_failure_had_full_set", any(f.endswith(".nc") for f in before), str(before))
    record("svg_failure_leaves_no_job_files", after == [], "before=%s after=%s" % (before, after))
    record("buttons_reenabled_after_svg_failure", tool.ui.export_button.isEnabled(), "")

    # busy gating: while an export runs, no edit re-enables Export and on_export refuses to start
    tool._set_busy(True)
    tool.ui.name_entry.set_value("smoke busy")       # textChanged -> update_export_enabled
    tool.on_mark_edited('a')
    tool.update_export_enabled()
    _pump(app_qt)
    record("busy_keeps_export_disabled", not tool.ui.export_button.isEnabled()
           and not tool.ui.export_tests_button.isEnabled(), "")
    started = {"n": 0}
    real_collect = tool.collect_export_job

    def _count_collect():
        started["n"] += 1
        return real_collect()

    tool.collect_export_job = _count_collect
    try:
        tool.on_export()
        res = tool.on_export_tests()
    finally:
        del tool.collect_export_job
    _pump(app_qt, 10)
    record("busy_on_export_refused", started["n"] == 0 and res is None,
           "collect calls=%d tests=%s" % (started["n"], res))
    tool._set_busy(False)
    _pump(app_qt)
    record("not_busy_export_enabled_again", tool.ui.export_button.isEnabled()
           and tool.ui.export_tests_button.isEnabled(), "")

    # test patterns need no board: no top copper, no marks, no name -> Export off, tests on
    tool.ui.top_copper_combo.clear()
    tool.ui.name_entry.set_value("")
    tool.ui.ax_entry.setText("")
    tool.update_export_enabled()
    _pump(app_qt)
    record("no_board_export_disabled", not tool.ui.export_button.isEnabled(), "")
    record("no_board_tests_enabled", tool.ui.export_tests_button.isEnabled(), tool.ui.status_label.text()[:120])
    shutil.rmtree(os.path.join(out_dir, "xtool_tests"), ignore_errors=True)
    tests_folder = tool.on_export_tests()
    record("no_board_tests_written", bool(tests_folder) and len(os.listdir(tests_folder)) == 4, str(tests_folder))
    # invalid settings disable (and block) the test patterns too
    tool.ui.gap_entry.set_value(0.01)                # gap < line width -> error
    _pump(app_qt)
    record("bad_settings_tests_disabled", not tool.ui.export_tests_button.isEnabled(), "")
    record("bad_settings_tests_refused", tool.on_export_tests() is None, "")
    tool.ui.gap_entry.set_value(0.25)
    tool.refresh_layer_combos()
    tool.ui.top_copper_combo.set_value("sq_top")
    tool.ui.outline_combo.set_value("sq_edge")
    tool.ui.name_entry.set_value("smoke prepend")
    tool.on_suggest_marks()
    _pump(app_qt)
    record("board_restored_export_enabled", tool.ui.export_button.isEnabled(), tool.ui.status_label.text()[:120])

    # inch project: the same 40 mm-number square is now 40 inch; the CNC files must still be mm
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
        # outline 1..41 in -> 25.4..1041.4 mm, copper ring 0.2 in (5.08 mm) wide on it; inside
        # marks keep the mark + keep-out (radius 1.2) plus the 0.25 mm gap (less 0.05 slack) off
        # the copper: A = 25.4 + 5.08 + 1.4 + 0.02 inset, rounded -> 30.55 ... B - A = 1005.7
        record("inch_mark_B_in_mm", b == "X1005.7000 Y1005.7000" and b in drill and b in outl, b)
        record("inch_gcode_G21", "G21" in drill and "G21" in outl and "G20" not in drill + outl, "")
        record("inch_drill_feed_mm", "F100.00" in drill and "Z-1.8000" in drill, "")
        record("inch_drill_single_plunge", drill.count("G01 Z-") == drill.count("G01 Z-1.8000"), "")
        record("inch_toolchange_z_mm", "(Z Toolchange: 381" in drill, "15 in -> 381 mm")
        record("inch_outline_feeds_mm", "F150.00" in outl and "F100.00" in outl and "Z-0.2500" in outl
               and "Z-0.5000" in outl, "feed 150, plunge 100 (drill feed), dpp 0.25 mm")
        # outline 25.4..1041.4 mm, minus A (30.55), offset 0.4 mm outward -> -5.55 .. 1011.25
        record("inch_outline_coords_mm", "X-5.5500" in outl and "X1011.2500" in outl,
               ' '.join(sorted(set(re.findall(r'X-?[\d.]+', outl)))[:6]))
        left = [n for n in fc.collection.get_names() if n.startswith("_xtool_tmp_")]
        record("no_temp_objects_left_inch", not left, str(left))
        # the 40 inch board has free space: 'Inside if room' puts both marks inside, clear to export
        tool.on_suggest_marks()
        _pump(app_qt)
        r_in = tool.registration_from_ui()
        bx = tool._board_info()[0]
        inside = r_in is not None and all(bx[0] < m.x < bx[2] and bx[1] < m.y < bx[3] for m in (r_in.a, r_in.b))
        record("inside_marks_on_large_board", inside and tool.ui.export_button.isEnabled(),
               "%s %s" % (r_in, tool.ui.status_label.text()[:120]))
    except Exception as e:
        record("inch_case", False, repr(e))
        traceback.print_exc()
    finally:
        dict.__setitem__(opts, 'units', prev_units)
        fc.app_units = prev_app
        fc.f_handlers.app_units = prev_io

    # keyboard shortcuts: Ctrl+Alt+J (Job Automation) and Ctrl+Alt+T (xTool Job) on the main window
    from PyQt6.QtTest import QTest
    from PyQt6.QtCore import Qt
    mods = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier

    def _shown():
        w = fc.ui.plugin_scroll_area.widget()
        return w.objectName() if w is not None else None

    fc.call_source = 'app'
    QTest.keyClick(fc.ui, Qt.Key.Key_J, mods)
    _pump(app_qt, 10)
    record("shortcut_ctrl_alt_j", _shown() == fc.job_automation_tool.pluginName, str(_shown()))
    QTest.keyClick(fc.ui, Qt.Key.Key_T, mods)
    _pump(app_qt, 10)
    record("shortcut_ctrl_alt_t", _shown() == tool.pluginName, str(_shown()))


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
