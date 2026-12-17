#!/usr/bin/env python3
"""
legacy_dxf_smoke.py -- real-App checks for the paths the speed work made lazy (matplotlib for the legacy
2D engine, ezdxf for DXF) and for loading through the helper processes, on either graphics engine.

  * the app starts on the requested engine (FC_TEST_LEGACY=1 forces the 2D matplotlib engine)
  * a Gerber and an Excellon load and plot; Move to Origin puts them at the origin
  * every Plugins-menu panel opens
  * a Geometry exports to DXF and imports back, as Geometry and as Gerber, with the same outline
  * a project survives a save -> open round trip
  * no exception is raised on the way

    .venv-build\\Scripts\\python.exe tests\\legacy_dxf_smoke.py                          (3D engine)
    set FC_TEST_LEGACY=1 && .venv-build\\Scripts\\python.exe tests\\legacy_dxf_smoke.py   (2D engine)

Your saved settings are not changed (the engine is forced in memory only). Exits via os._exit.
"""

import os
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

# an env var, not a flag: the app parses sys.argv itself and rejects unknown options
LEGACY = os.environ.get("FC_TEST_LEGACY") == "1"
RESULTS = []
ERRORS = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok))
    print("[%-4s] %-40s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)


def settle(app_qt, rounds=4):
    for _ in range(rounds):
        flag = [False]
        QTimer.singleShot(0, lambda: flag.__setitem__(0, True))
        while not flag[0]:
            app_qt.processEvents()


def wait_for(app_qt, cond, timeout=30):
    t = time.time()
    while time.time() - t < timeout and not cond():
        settle(app_qt)
    settle(app_qt, 10)
    return cond()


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


def force_engine():
    """Answer '2D' for the engine setting, in memory only."""
    import defaults
    for cls in (defaults.AppDefaults, defaults.AppOptions):
        orig = cls.__getitem__

        def getitem(self, item, _orig=orig):
            return '2D' if item == "global_graphic_engine" else _orig(self, item)
        cls.__getitem__ = getitem


def bounds_of(fc, names):
    objs = [fc.collection.get_by_name(n) for n in names]
    b = [o.bounds() for o in objs]
    return min(x[0] for x in b), min(x[1] for x in b)


def run_tests(app_qt, fc, tmp):
    want = "PlotCanvasLegacy" if LEGACY else "PlotCanvas"
    record("engine", (not fc.use_3d_engine) == LEGACY and type(fc.plotcanvas).__name__ == want,
           type(fc.plotcanvas).__name__)

    gbr, drl = os.path.join(tmp, "sq.gbr"), os.path.join(tmp, "dr.drl")
    open(gbr, "w").write(SQUARE_GBR)
    open(drl, "w").write(DRILLS)
    fc.f_handlers.open_gerber(gbr, outname="sq")
    fc.f_handlers.open_excellon(drl, outname="dr")
    ok = wait_for(app_qt, lambda: len(fc.collection.get_names()) >= 2)
    record("gerber_excellon_load", ok and sorted(fc.collection.get_names()) == ["dr", "sq"],
           str(fc.collection.get_names()))

    fc.collection.set_all_active()
    settle(app_qt)
    fc.on_move2origin(use_thread=False)
    settle(app_qt, 10)
    x, y = bounds_of(fc, ["sq", "dr"])
    record("move_to_origin", abs(x) < 1e-6 and abs(y) < 1e-6, "%.6f %.6f" % (x, y))

    bad = []
    for act in [a for a in fc.ui.menu_plugins.actions() if getattr(a.parent(), 'open_only', False)]:
        n = len(ERRORS)
        act.trigger()
        settle(app_qt)
        if len(ERRORS) != n or fc.ui.plugin_scroll_area.widget() is not act.parent():
            bad.append(act.parent().pluginName)
    record("plugins_open", not bad, ", ".join(bad))

    # DXF out and back in
    from shapely import box
    import shapely

    def geo_init(geo_obj, app_obj):
        geo_obj.solid_geometry = [box(5, 5, 25, 15).exterior]
        geo_obj.multigeo = False
    fc.app_obj.new_object("geometry", "dxf_src", geo_init, plot=True)
    wait_for(app_qt, lambda: "dxf_src" in fc.collection.get_names())
    dxf = os.path.join(tmp, "out.dxf")
    fc.f_handlers.export_dxf("dxf_src", dxf, use_thread=False)
    record("dxf_export", os.path.exists(dxf) and os.path.getsize(dxf) > 0, dxf)

    for kind, name in (("geometry", "dxf_geo"), ("gerber", "dxf_grb")):
        fc.f_handlers.import_dxf(dxf, geo_type=kind, outname=name)
        ok = wait_for(app_qt, lambda: name in fc.collection.get_names())
        o = fc.collection.get_by_name(name) if ok else None
        b = [round(v, 3) for v in o.bounds()] if o else None
        # the Gerber import buffers the outline by its line width, so only its centre is compared
        if kind == "geometry":
            good = b == [5.0, 5.0, 25.0, 15.0]
        else:
            good = b is not None and abs((b[0] + b[2]) / 2 - 15) < 0.01 and abs((b[1] + b[3]) / 2 - 10) < 0.01
        record("dxf_import_as_" + kind, good, str(b))

    prj = os.path.join(tmp, "p.FlatPrj")
    before = sorted(fc.collection.get_names())
    fc.f_handlers.save_project(prj, silent=True)
    fc.f_handlers.on_file_new_project()
    settle(app_qt)
    fc.f_handlers.open_project(prj, from_tcl=True)
    wait_for(app_qt, lambda: len(fc.collection.get_names()) >= len(before))
    record("project_round_trip", sorted(fc.collection.get_names()) == before, str(fc.collection.get_names()))
    record("no_exceptions", not ERRORS, "; ".join(ERRORS[:3]))


def main():
    if LEGACY:
        force_engine()
    VisPyPatches.apply_patches()
    app_qt = QtWidgets.QApplication(sys.argv)
    from appMain import App
    fc = App(qapp=app_qt)
    tmp = tempfile.mkdtemp(prefix="legacy_dxf_smoke_")

    def hook(etype, value, tb):
        ERRORS.append("%s: %s" % (etype.__name__, value))
        traceback.print_exception(etype, value, tb)

    keepalive = QTimer()
    keepalive.timeout.connect(lambda: None)
    keepalive.start(100)

    def _go():
        sys.excepthook = hook
        try:
            run_tests(app_qt, fc, tmp)
        except Exception:
            traceback.print_exc()
            record("harness", False, "exception")
        finally:
            n_fail = sum(1 for _, ok in RESULTS if not ok)
            print("\nLEGACY/DXF SMOKE (%s): PASS=%d FAIL=%d" % ("2D" if LEGACY else "3D", len(RESULTS) - n_fail,
                                                              n_fail), flush=True)
            os._exit(1 if n_fail else 0)

    QTimer.singleShot(2500, _go)
    QTimer.singleShot(240000, lambda: (print("[FAIL] harness hung", flush=True), os._exit(2)))
    app_qt.exec()
    os._exit(0)


if __name__ == "__main__":
    main()
