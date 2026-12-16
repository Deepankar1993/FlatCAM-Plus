#!/usr/bin/env python3
"""
ui_speed_smoke.py -- real-App checks for the UI speed work (no click may close a plugin, panels are
built once, Move to Origin moves what is drawn instead of re-plotting and re-exporting).

  * translate_many() gives the same geometry as shapely's affinity.translate
  * every Plugins-menu panel opens from its menu entry; a second click keeps it open; opening it
    again after another plugin reuses the panel (same widgets) and connects no handler twice;
    its Reset button (if any) still works; no exception is raised on the way
  * Move to Origin: the geometry, the drawn shapes and the embedded source all end at the origin;
    the source is rebuilt only when read
  * loading: a closed plugin's object list still shows the newest object; Gerber/Excellon parsed in a
    helper process match the in-thread parse and keep the object's save list; a project survives a
    save -> open round trip; a helper wait gives up when New Project replaces the pool

    .venv-build\\Scripts\\python.exe tests\\ui_speed_smoke.py

Exits via os._exit so no "Save changes?" dialog appears.
"""

import os
import re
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
ERRORS = []


def record(name, ok, detail=""):
    RESULTS.append((name, "PASS" if ok else "FAIL", detail))
    print("[%-4s] %-46s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)


def settle(app_qt, rounds=4):
    for _ in range(rounds):
        flag = [False]
        QTimer.singleShot(0, lambda: flag.__setitem__(0, True))
        while not flag[0]:
            app_qt.processEvents()


# 40 mm square (10..50 mm) and two drills: something to move to the origin
SQUARE_GBR = """%FSLAX26Y26*%
%MOMM*%
%ADD10C,0.200000*%
D10*
X10000000Y12000000D02*
X50000000Y12000000D01*
X50000000Y52000000D01*
X10000000Y52000000D01*
X10000000Y12000000D01*
M02*
"""

DRILLS = """M48
METRIC,TZ
T1C0.800
%
T1
X20.000Y20.000
X30.000Y40.000
M30
"""


def check_translate_many():
    from camlib import translate_many
    from shapely import box, Point
    import shapely.affinity as aff
    geos = [box(0, 0, 1, 1), [Point(2, 3), [box(4, 4, 6, 5)]], None]
    moved = translate_many([geos, (Point(1, 1), Point(2, 2))], 7.5, -2, seqs=(list, tuple))
    flat_in = [geos[0], geos[1][0], geos[1][1][0]]
    flat_out = [moved[0][0], moved[0][1][0], moved[0][1][1][0]]
    ok = all(a.equals(aff.translate(b, 7.5, -2)) for a, b in zip(flat_out, flat_in))
    ok = ok and moved[0][2] is None and isinstance(moved[1], tuple) and moved[1][1].equals(Point(9.5, 0))
    record("translate_many_matches_affinity", ok)


def load(app_qt, fc, tmp):
    gbr = os.path.join(tmp, "speed_square.gbr")
    drl = os.path.join(tmp, "speed_drills.drl")
    open(gbr, "w").write(SQUARE_GBR)
    open(drl, "w").write(DRILLS)
    fc.f_handlers.open_gerber(gbr, outname="speed_square")
    fc.f_handlers.open_excellon(drl, outname="speed_drills")
    t = time.time()
    while time.time() - t < 30 and len(fc.collection.get_names()) < 2:
        settle(app_qt)
    time.sleep(0.5)
    settle(app_qt, 10)
    record("board_loaded", sorted(fc.collection.get_names()) == ["speed_drills", "speed_square"],
           str(fc.collection.get_names()))


def receivers(tool):
    btn = getattr(getattr(tool, 'ui', None), 'reset_button', None)
    return None if btn is None else btn.receivers(btn.clicked)


def check_plugins(app_qt, fc):
    acts = [a for a in fc.ui.menu_plugins.actions() if not a.isSeparator() and a.menu() is None and a.text()]
    tools = [(a, a.parent()) for a in acts if getattr(a.parent(), 'open_only', False)]
    record("panel_plugins_found", len(tools) >= 20, "%d" % len(tools))
    area = fc.ui.plugin_scroll_area
    bad_open, bad_reclick, bad_reuse, bad_twice, bad_reset = [], [], [], [], []
    first_ui, first_recv = {}, {}

    for a, tool in tools:
        a.trigger()
        settle(app_qt)
        if fc.ui.plugin_scroll_area.widget() is not tool:
            bad_open.append(tool.pluginName)
            continue
        first_ui[tool] = tool.ui
        first_recv[tool] = receivers(tool)
        a.trigger()                     # the "did it open?" second click
        settle(app_qt)
        if not tool.is_open():
            bad_reclick.append(tool.pluginName)

    for a, tool in tools:               # again, each after another plugin was shown
        if tool not in first_ui:
            continue
        a.trigger()
        settle(app_qt)
        if tool.ui is not first_ui[tool]:
            bad_reuse.append(tool.pluginName)
        if receivers(tool) != first_recv[tool]:
            bad_twice.append("%s %s->%s" % (tool.pluginName, first_recv[tool], receivers(tool)))
        btn = getattr(tool.ui, 'reset_button', None)
        if btn is not None and btn.isEnabled():
            n_err = len(ERRORS)
            btn.click()
            settle(app_qt)
            if len(ERRORS) != n_err or tool.ui is not first_ui[tool]:
                bad_reset.append(tool.pluginName)

    record("plugins_open_from_menu", not bad_open, ", ".join(bad_open))
    record("second_click_keeps_plugin_open", not bad_reclick, ", ".join(bad_reclick))
    record("panel_reused_on_reopen", not bad_reuse, ", ".join(bad_reuse))
    record("no_handler_connected_twice", not bad_twice, "; ".join(bad_twice))
    record("reset_buttons_work", not bad_reset, ", ".join(bad_reset))


def check_move_to_origin(app_qt, fc):
    objs = fc.collection.get_list()
    fc.collection.set_all_active()
    settle(app_qt)
    old_src = {o.obj_options['name']: o.source_file for o in objs}
    fc.on_move2origin(use_thread=False)
    settle(app_qt, 10)

    xmin = min(o.bounds()[0] for o in objs)
    ymin = min(o.bounds()[1] for o in objs)
    record("geometry_at_origin", abs(xmin) < 1e-6 and abs(ymin) < 1e-6, "%.6f %.6f" % (xmin, ymin))

    grb = fc.collection.get_by_name("speed_square")
    coll = grb.shapes._collection
    pts = [p for i in grb.shapes._indexes for p in coll.data[i].get('line_pts', [])]
    if pts:
        dx = min(p[0] for p in pts) - grb.bounds()[0]
        dy = min(p[1] for p in pts) - grb.bounds()[1]
        record("drawn_shapes_moved_with_geometry", abs(dx) < 0.01 and abs(dy) < 0.01, "%.4f %.4f" % (dx, dy))
    else:
        record("drawn_shapes_moved_with_geometry", False, "no drawn line points")

    pending = all(o.__dict__.get('_source_regen') is not None for o in objs)
    record("source_rebuilt_only_when_read", pending, "")
    src = grb.source_file
    coords = [(int(x), int(y)) for x, y in re.findall(r'X(-?\d+)Y(-?\d+)', src)]
    ok = src != old_src["speed_square"] and coords and min(c[0] for c in coords) < min(c[1] for c in coords) + 1
    record("source_reflects_the_move", bool(ok) and grb.__dict__.get('_source_regen') is None,
           "%d coordinates" % len(coords))
    record("project_dict_has_new_source", grb.to_dict().get('source_file') == src, "")


def check_closed_plugin_combos(fc):
    """objects were loaded with every plugin closed: their 'newest object' lists were not touched then,
    but must show the newest object as soon as they are read"""
    from appGUI.GUIElements import FCComboBox
    bad, n = [], 0
    for tool in {a.parent() for a in fc.ui.menu_plugins.actions() if getattr(a.parent(), 'open_only', False)}:
        for cb in tool.findChildren(FCComboBox):
            if not cb.is_last or cb.model() is not fc.collection:
                continue
            want = {'gerber': 'speed_square', 'excellon': 'speed_drills'}.get(str(cb.obj_type).lower())
            if want is None or cb.rootModelIndex().data() != cb.obj_type:
                continue
            n += 1
            if cb.currentText() != want:
                bad.append("%s:%s" % (tool.pluginName, cb.currentText()))
    record("closed_plugin_lists_show_newest_object", n > 0 and not bad, "%d lists %s" % (n, ", ".join(bad[:4])))


def check_helper_parse(fc, tmp):
    from appParsers import parse_worker
    from appObjects.GerberObject import GerberObject
    gbr = os.path.join(tmp, "speed_square.gbr")
    a, b = GerberObject("a"), GerberObject("b")
    a.units = b.units = fc.options["units"]
    parse_worker.parse_file(a, 'gerber', gbr, fc)
    b.parse_file(gbr)
    from shapely.ops import unary_union
    same_geo = unary_union(a.solid_geometry).equals(unary_union(b.solid_geometry))
    record("helper_parse_matches_in_thread", same_geo and
           sorted(a.tools) == sorted(b.tools) and a.units == b.units, "")
    record("helper_parse_keeps_save_list", 'obj_options' in a.ser_attrs and a.ser_attrs == b.ser_attrs, "")
    # only parsed data may cross over: a bare parser's 0.0 drawing tolerance once made every outline
    # draw at full resolution (8x the points, seconds slower to redraw and delete)
    record("helper_parse_keeps_object_settings", a.drawing_tolerance == b.drawing_tolerance > 0,
           "%s %s" % (a.drawing_tolerance, b.drawing_tolerance))

    import threading
    out = []

    def wait():
        try:
            parse_worker._run_in_helper(fc, time.sleep, (5,))
            out.append("finished")
        except parse_worker._HelperGone:
            out.append("gave up")
    th = threading.Thread(target=wait)
    th.start()
    time.sleep(0.5)
    t = time.time()
    fc.clear_pool()                                     # what New Project does
    th.join(5)
    record("helper_wait_survives_pool_replacement", out == ["gave up"] and time.time() - t < 2,
           "%s %.1fs" % (out, time.time() - t))


def check_project_round_trip(app_qt, fc, tmp):
    prj = os.path.join(tmp, "speed.FlatPrj")
    before = {o.obj_options['name']: [round(v, 4) for v in o.bounds()] for o in fc.collection.get_list()}
    fc.f_handlers.save_project(prj, silent=True)
    fc.f_handlers.on_file_new_project()
    settle(app_qt)
    fc.f_handlers.open_project(prj, from_tcl=True)
    t = time.time()
    while time.time() - t < 30 and len(fc.collection.get_names()) < len(before):
        settle(app_qt)
    settle(app_qt, 10)
    after = {o.obj_options['name']: [round(v, 4) for v in o.bounds()] for o in fc.collection.get_list()}
    record("project_round_trip", after == before, "%s vs %s" % (sorted(after), sorted(before)))


def run_tests(app_qt, fc, tmp):
    check_translate_many()
    load(app_qt, fc, tmp)
    check_closed_plugin_combos(fc)
    check_helper_parse(fc, tmp)
    check_plugins(app_qt, fc)
    check_move_to_origin(app_qt, fc)
    check_project_round_trip(app_qt, fc, tmp)
    record("no_exceptions", not ERRORS, "; ".join(ERRORS[:3]))


def main():
    VisPyPatches.apply_patches()
    app_qt = QtWidgets.QApplication(sys.argv)
    from appMain import App
    fc = App(qapp=app_qt)
    tmp = tempfile.mkdtemp(prefix="ui_speed_smoke_")

    def hook(etype, value, tb):
        ERRORS.append("%s: %s" % (etype.__name__, value))
        traceback.print_exception(etype, value, tb)

    keepalive = QTimer()
    keepalive.timeout.connect(lambda: None)
    keepalive.start(100)

    def _go():
        sys.excepthook = hook       # exceptions raised inside Qt slots land here
        try:
            run_tests(app_qt, fc, tmp)
        except Exception:
            traceback.print_exc()
            record("harness", False, "exception")
        finally:
            n_pass = sum(1 for _, s, _ in RESULTS if s == "PASS")
            n_fail = sum(1 for _, s, _ in RESULTS if s == "FAIL")
            print("\nUI SPEED SMOKE: PASS=%d FAIL=%d" % (n_pass, n_fail), flush=True)
            os._exit(1 if n_fail else 0)

    QTimer.singleShot(2500, _go)
    QTimer.singleShot(180000, lambda: (print("[FAIL] harness hung", flush=True), os._exit(2)))
    app_qt.exec()
    os._exit(0)


if __name__ == "__main__":
    main()
