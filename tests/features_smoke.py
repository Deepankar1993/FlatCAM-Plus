#!/usr/bin/env python3
"""
features_smoke.py -- real-App checks for the board-to-job features (branch feat/board-to-job).

  Recipes
  * Job Automation: picking the built-in mill recipe before Create Plan gives steps with its values
    (isolation tool, CNC depth/feed/spindle, the cutout's CNC job cutting through the board)
  * the plan's edited values save as a recipe and read back from the file
  * xTool Job: picking a laser recipe fills line width/step/gap/kerf and the job.txt speeds/powers;
    a recipe above the M2 speed limit warns and the export still uses the capped speed

  Board to Job
  * a KiCad-style folder (F_Cu, an empty B_Cu, Edge_Cuts, PTH) is loaded and its layers found
  * Mill + recipe: isolation, drilling and cutout G-code with the recipe's values
  * Laser + recipe: the xTool job (SVGs, job.txt) is written
  * the window keeps responding during each run (longest freeze under 1 s)
  * a missing board folder is refused

The recipes file is a temporary one; your own recipes are not touched.

    .venv-build\\Scripts\\python.exe tests\\features_smoke.py

Exits via os._exit, so no "Save changes?" dialog appears.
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

RESULTS = []
ERRORS = []
MESSAGES = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok))
    print("[%-4s] %-44s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)


def settle(app_qt, rounds=4):
    for _ in range(rounds):
        flag = [False]
        QTimer.singleShot(0, lambda: flag.__setitem__(0, True))
        while not flag[0]:
            app_qt.processEvents()


# FC_TEST_LEGACY=1 runs every check on the 2D (matplotlib) engine; the setting is forced in memory only
LEGACY = os.environ.get("FC_TEST_LEGACY") == "1"


def force_engine():
    import defaults
    for cls in (defaults.AppDefaults, defaults.AppOptions):
        orig = cls.__getitem__

        def getitem(self, item, _orig=orig):
            return '2D' if item == "global_graphic_engine" else _orig(self, item)
        cls.__getitem__ = getitem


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

PAD_GBR = """%FSLAX26Y26*%
%MOMM*%
%ADD11C,1.600000*%
%ADD12R,2.000000X1.200000*%
D11*
X20000000Y20000000D03*
X30000000Y40000000D03*
D12*
X40000000Y25000000D03*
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


def use_temp_recipes(bar, path):
    from appAutomation.recipes import RecipeStore
    bar.store = RecipeStore(path)
    bar.refresh()


def check_recipes(app_qt, fc, tmp):
    from appAutomation import job_model as jm
    from appAutomation import recipes as rc
    path = os.path.join(tmp, "recipes.json")

    # ---- Job Automation -------------------------------------------------------------
    ja = fc.job_automation_tool
    ja.run()
    settle(app_qt)
    ui = ja.ui
    use_temp_recipes(ui.recipe_bar, path)
    mill = rc.get_builtin(rc.KIND_MILL)
    ok = ui.recipe_bar.pick(mill.name)
    ui.top_combo.set_value("pads")
    ui.drills_cb.set_value(True)
    ui.drills_combo.set_value("dr")
    ui.outline_cb.set_value(True)
    ui.outline_combo.set_value("sq")
    ui.units_combo.set_value("MM")
    ui.outdir_entry.set_value(tmp)
    ja.job = jm.Job()               # no plan yet: Create asks nothing
    ja.on_create_from_preset()
    steps = {}
    for s in ja.job.steps:
        steps.setdefault(s.type, []).append(s)
    iso = steps.get(jm.ISOLATE, [None])[0]
    cncs = steps.get(jm.CNCJOB, [])
    drill = steps.get(jm.DRILLCNCJOB, [None])[0]
    good = (ok and iso is not None and iso.params["dia"] == 0.2 and iso.params["passes"] == 2
            and len(cncs) == 2 and cncs[0].params["z_cut"] == -0.07
            and cncs[0].params["spindlespeed"] == 10000 and cncs[1].params["z_cut"] == -1.7
            and drill is not None and drill.params["drillz"] == -1.8)
    record("jobauto_recipe_fills_plan", good,
           "iso %s, cnc z %s" % (iso and iso.params.get("dia"), [c.params.get("z_cut") for c in cncs]))

    ja.on_run()
    wait_for(app_qt, lambda: False, timeout=1)
    gcode = sorted(f for f in os.listdir(tmp) if f.endswith(".gcode"))
    text = open(os.path.join(tmp, gcode[0])).read() if gcode else ""
    record("jobauto_recipe_plan_runs", len(gcode) == 3 and "S10000" in text,
           "%s; %s" % (gcode, ui.status_label.text()))

    iso.params["dia"] = 0.25
    try:
        r = ja.capture_recipe("Mine · FR4", "Mine", "FR4")
        ui.recipe_bar.store.put(r)
        back = rc.RecipeStore(path).get("Mine · FR4")
        good = back is not None and back.settings[jm.ISOLATE]["dia"] == 0.25 \
            and back.settings[jm.CUTOUT]["cut_z"] == -1.7
    except Exception as e:
        good, back = False, e
    record("jobauto_plan_saves_as_recipe", good, str(back and getattr(back, "settings", back))[:90])

    # ---- xTool Job ------------------------------------------------------------------
    xt = fc.xtool_tool
    xt.run()
    settle(app_qt)
    xu = xt.ui
    use_temp_recipes(xu.recipe_bar, path)
    grid = xu.recipe_bar.parentWidget().layout()
    rows = [grid.getItemPosition(grid.indexOf(w))[0] for w in (xu.recipe_bar, xu.line_width_entry)]
    record("xtool_recipe_row_own_line", rows[0] != rows[1], str(rows))
    xu.gap_entry.set_value(0.30)
    fc.options['tools_xtool_score_power_min'] = 10.0
    laser = rc.get_builtin(rc.KIND_LASER)
    xu.recipe_bar.pick(laser.name)
    s = xt.settings_from_ui()
    good = (abs(s.gap - 0.25) < 1e-9 and abs(s.line_width - 0.05) < 1e-9 and abs(s.kerf - 0.02) < 1e-9
            and s.score_power_min == 85.0 and s.score_speed == 300.0)
    record("xtool_recipe_fills_settings", good, "gap %s, score %s @ %s" % (s.gap, s.score_speed,
                                                                         s.score_power_min))

    fast = rc.Recipe.from_laser_values("Fast · test", {"score_speed": 400.0, "gap": 0.22})
    xu.recipe_bar.store.put(fast)
    xu.recipe_bar.refresh()
    n = len(MESSAGES)
    xu.recipe_bar.pick("Fast · test")
    settle(app_qt)
    warned = any("above the M2 maximum" in m for m in MESSAGES[n:])
    s = xt.settings_from_ui()
    record("xtool_recipe_over_limit_warns", warned and s.score_speed == 300.0 and abs(s.gap - 0.22) < 1e-9,
           "warned=%s speed=%s" % (warned, s.score_speed))
    record("recipe_list_by_kind", [xu.recipe_bar.combo.itemData(i) for i in range(1, xu.recipe_bar.combo.count())]
           == [r.name for r in rc.RecipeStore(path).all(rc.KIND_LASER)], "")


class Heartbeat:
    """The longest time the GUI thread went without running a 10 ms timer (window frozen)."""
    def __init__(self):
        self.timer = QTimer()
        self.timer.timeout.connect(self._tick)
        self.last, self.max_gap = None, 0.0

    def _tick(self):
        now = time.perf_counter()
        if self.last is not None:
            self.max_gap = max(self.max_gap, now - self.last)
        self.last = now

    def start(self):
        self.last, self.max_gap = None, 0.0
        self.timer.start(10)

    def stop(self):
        self.timer.stop()
        return self.max_gap * 1000.0


def check_board_to_job(app_qt, fc, tmp):
    from appAutomation import recipes as rc
    board = os.path.join(tmp, "kicad")
    os.makedirs(board)
    for name, text in (("brd-F_Cu.gbr", PAD_GBR), ("brd-Edge_Cuts.gbr", SQUARE_GBR),
                       ("brd-B_Cu.gbr", "%FSLAX26Y26*%\n%MOMM*%\nM02*\n"), ("brd-PTH.drl", DRILLS)):
        open(os.path.join(board, name), "w").write(text)
    bt = fc.board_to_job_tool
    bt.run()
    settle(app_qt)
    ui = bt.ui
    path = os.path.join(tmp, "recipes.json")
    use_temp_recipes(ui.mill_recipes, path)
    use_temp_recipes(ui.laser_recipes, path)
    record("b2j_opens", fc.ui.plugin_scroll_area.widget() is bt, "")

    hb = Heartbeat()
    for machine, recipe in (("mill", rc.get_builtin(rc.KIND_MILL)), ("laser", rc.get_builtin(rc.KIND_LASER))):
        ui.folder_entry.set_value(board)
        ui.out_entry.set_value(os.path.join(tmp, "job_" + machine))
        ui.machine_radio.set_value(machine)
        bt.on_machine_changed()
        (ui.laser_recipes if machine == "laser" else ui.mill_recipes).pick(recipe.name)
        hb.start()
        t0 = time.perf_counter()
        bt.on_go()
        done = wait_for(app_qt, lambda: bt.result is not None, timeout=180)
        gap = hb.stop()
        res = bt.result or {}
        out = os.path.join(tmp, "job_" + machine)
        files = sorted(os.path.relpath(os.path.join(d, f), out).replace(os.sep, "/")
                       for d, _s, fs in os.walk(out) for f in fs)
        if machine == "mill":
            good = done and res.get("ok") and files == ["brd-Edge_Cuts_cutout.gcode", "brd-F_Cu_iso.gcode",
                                                         "brd-PTH_drill.gcode"]
            text = open(os.path.join(out, "brd-F_Cu_iso.gcode")).read() if good else ""
            good = good and "S10000" in text
        else:
            good = done and res.get("ok") and any(f.endswith(".svg") for f in files) \
                and any(f.endswith("job.txt") for f in files)
        record("b2j_%s_job" % machine, bool(good), "%.1f s, %s; %s" % (
            time.perf_counter() - t0, files[:6], res.get("message", "")[:80]))
        record("b2j_%s_window_responsive" % machine, gap < 1000.0, "longest freeze %.0f ms" % gap)
    layers = ui.layers_label.text()
    record("b2j_layers_found", "brd-F_Cu.gbr" in layers and "brd-Edge_Cuts.gbr" in layers
           and "brd-PTH.drl" in layers and "Bottom copper: (none)" in layers, layers.replace("\n", " | "))

    # the same folder again: the loaded files are reused, nothing new is loaded
    names_before = set(fc.collection.get_names())
    ui.machine_radio.set_value("mill")
    bt.on_machine_changed()
    ui.out_entry.set_value(os.path.join(tmp, "job_again"))
    bt.on_go()
    wait_for(app_qt, lambda: bt.result is not None, timeout=120)
    made = sorted(set(fc.collection.get_names()) - names_before)
    record("b2j_same_folder_reuses_files", bt.result.get("ok") and len(made) == 5
           and "brd-F_Cu_iso_1" in made and "brd-F_Cu_iso_cnc_1" in made,
           "new objects: %s" % made)
    # the second run's CNC job was made from its own isolation, not the first run's
    cnc = fc.collection.get_by_name("brd-F_Cu_iso_cnc_1")
    record("b2j_rerun_uses_its_own_objects", cnc is not None and fc.collection.get_by_name("brd-F_Cu_iso_1")
           is not None, "")

    # another board with the same file names: its own files are loaded, not the first board's
    board2 = os.path.join(tmp, "kicad2")
    os.makedirs(board2)
    for name, text in (("brd-F_Cu.gbr", SQUARE_GBR), ("brd-Edge_Cuts.gbr", SQUARE_GBR)):
        open(os.path.join(board2, name), "w").write(text)
    ui.folder_entry.set_value(board2)
    ui.out_entry.set_value(os.path.join(tmp, "job_b2"))
    bt.on_go()
    wait_for(app_qt, lambda: bt.result is not None, timeout=120)
    lay = ui.layers_label.text()
    record("b2j_other_board_same_names", bt.result.get("ok") and "brd-F_Cu_2.gbr" in lay
           and "Drills: (none)" in lay, lay.replace("\n", " | "))

    # an unexpected error ends the run instead of leaving it busy
    from appAutomation import board_job
    real = board_job.mill_plan
    board_job.mill_plan = lambda *a, **k: 1 / 0
    try:
        ui.out_entry.set_value(os.path.join(tmp, "job_err"))
        bt.on_go()
        wait_for(app_qt, lambda: bt.result is not None, timeout=60)
    finally:
        board_job.mill_plan = real
    record("b2j_error_not_stuck", bt.result and not bt.result["ok"] and not bt._busy
           and ui.go_btn.isEnabled(), (bt.result or {}).get("message", ""))

    ui.out_entry.set_value("relative_out")
    fc.project_filename = None
    bt.on_go()
    record("b2j_relative_out_needs_project", not bt._busy and "relative" in ui.status_label.text(),
           ui.status_label.text())

    ui.out_entry.set_value(os.path.join(tmp, "x"))
    ui.folder_entry.set_value(os.path.join(tmp, "nope"))
    bt.on_go()
    record("b2j_bad_folder_refused", not bt._busy and "does not exist" in ui.status_label.text(),
           ui.status_label.text())


# two 1.6 mm pads 0.1 mm apart, and a 0.1 mm track: too close / too thin for a 0.2 mm tool
NEAR_GBR = """%FSLAX26Y26*%
%MOMM*%
%ADD11C,1.600000*%
%ADD13C,0.100000*%
D11*
X10000000Y10000000D03*
X11700000Y10000000D03*
D13*
X10000000Y20000000D02*
X20000000Y20000000D01*
M02*
"""


def check_toolpath_preview(app_qt, fc, tmp):
    p = os.path.join(tmp, "near.gbr")
    open(p, "w").write(NEAR_GBR)
    fc.f_handlers.open_gerber(p, outname="near")
    wait_for(app_qt, lambda: fc.collection.get_by_name("near") is not None)
    tp = fc.toolpath_preview_tool
    tp.run()
    settle(app_qt)
    ui = tp.ui
    record("tp_opens", fc.ui.plugin_scroll_area.widget() is tp, "")

    ui.cnc_combo.setCurrentText("brd-F_Cu_iso_cnc")
    tp.on_cnc_changed()
    wait_for(app_qt, lambda: tp.tp is not None, timeout=30)
    est = tp.tp.estimate(tp._rapid()) if tp.tp else {}
    record("tp_estimate", tp.tp is not None and est.get("total_s", 0) > 0
           and "Estimated run time" in ui.time_label.text(),
           "total %.1f s, cut %.0f mm, rapid %.0f mm, plunges %d" % (
               est.get("total_s", 0), est.get("cut_mm", 0), est.get("rapid_mm", 0), est.get("plunges", 0)))

    hb = Heartbeat()
    hb.start()
    ui.speed_combo.setCurrentIndex(4)       # x500
    tp.on_play()
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 1.5:
        app_qt.processEvents()
    gap = hb.stop()
    moved = tp._t > 0 and ui.slider.value() > 0
    record("tp_animation_runs", moved, "t=%.1f s slider=%d" % (tp._t, ui.slider.value()))
    record("tp_animation_responsive", gap < 300, "longest freeze %.0f ms" % gap)
    if tp._timer.isActive():
        tp.on_play()

    # a big job: 200 separate cutting paths, 50 000 moves; frames must stay cheap
    from appAutomation import toolpath as tpm
    lines = ["G21", "G90"]
    for r in range(200):
        lines += ["G0 Z2", "G0 X0 Y%.2f" % (r * 0.5), "G1 Z-0.1 F60"]
        lines += ["G1 X%.3f Y%.3f F600" % (k * 0.2, r * 0.5 + (k % 2) * 0.1) for k in range(1, 250)]
    big = tpm.parse_gcode("\n".join(lines))
    tp.on_restart()
    tp.tp, tp._runs = big, tpm.cut_runs(big)
    tp._run_ends = [r[1] for r in tp._runs]
    tp._t = 0.0
    hb.start()
    tp.on_play()
    frames0, t0 = 0, time.perf_counter()
    counter = {"n": 0}
    tp._timer.timeout.connect(lambda: counter.__setitem__("n", counter["n"] + 1))
    while time.perf_counter() - t0 < 3.0:
        app_qt.processEvents()
    gap = hb.stop()
    if tp._timer.isActive():
        tp.on_play()
    fps = counter["n"] / 3.0
    # the clock follows real time at any frame rate (x speed), unless the job ended first
    from appPlugins.ToolToolpathPreview import SPEEDS
    want_t = min(SPEEDS[ui.speed_combo.currentIndex()] * 3.0, big.duration(tp._rapid()))
    # the 2D engine redraws the whole figure (every object loaded) each frame: fewer frames there,
    # but the window must stay as responsive
    min_fps = 3 if LEGACY else 10
    record("tp_big_job_smooth", gap < 300 and fps >= min_fps and len(tp._run_keys) > 0 and tp._t >= 0.8 * want_t,
           "%d moves, %d paths: %.0f frames/s, longest freeze %.0f ms, %d paths drawn, clock %.1f of %.1f s" % (
               len(big.moves), len(tp._runs), fps, gap, len(tp._run_keys), tp._t, want_t))
    tp.on_cnc_changed()

    ui.copper_combo.setCurrentText("near")
    ui.tool_radio.set_value("bit")
    ui.width_entry.set_value(0.2)
    ui.min_track_entry.set_value(0.15)
    tp.on_check()
    wait_for(app_qt, lambda: ui.check_btn.isEnabled(), timeout=30)
    kinds = sorted(k for k, _s in tp._spots)
    record("tp_gap_and_thin_found", kinds == ["gap", "thin"] and ui.spot_list.count() == 2,
           "%s | %s" % (kinds, ui.check_label.text()[:160]))
    ui.spot_list.setCurrentRow(0)

    ui.width_entry.set_value(0.05)
    ui.min_track_entry.set_value(0.05)
    tp.on_check()
    wait_for(app_qt, lambda: ui.check_btn.isEnabled(), timeout=30)
    record("tp_clean_with_thin_tool", tp._spots == [] and "No copper" in ui.check_label.text(),
           ui.check_label.text()[:160])

    ui.tool_radio.set_value("beam")
    tp.on_tool_kind()
    record("tp_beam_width_from_xtool", abs(ui.width_entry.get_value()
                                          - float(fc.options["tools_xtool_line_width"])) < 1e-6,
           str(ui.width_entry.get_value()))


REGION_GBR = """%FSLAX26Y26*%
%MOMM*%
G36*
X0Y0D02*
X20000000Y0D01*
X20000000Y10000000D01*
X0Y10000000D01*
X0Y0D01*
G37*
M02*
"""


def check_board_panel(app_qt, fc, tmp):
    bp = fc.board_panel_tool
    bp.run()
    settle(app_qt)
    ui = bp.ui
    record("panel_opens", fc.ui.plugin_scroll_area.widget() is bp, "")
    a = bp.add_board(["brd-F_Cu.gbr", "brd-Edge_Cuts.gbr", "brd-PTH.drl"], copies=2)
    b = bp.add_board(["brd-F_Cu_2.gbr", "brd-Edge_Cuts_2.gbr"], copies=1)
    ok = (a is not None and b is not None and a["roles"]["brd-PTH.drl"] == "drills"
          and b["roles"]["brd-F_Cu_2.gbr"] == "top_copper" and ui.table.rowCount() == 2)
    w = a["bounds"][2] - a["bounds"][0] if a else 0
    record("panel_boards_added", ok and abs(w - 40.2) < 0.01, "board %.2f mm wide, roles %s" % (
        w, a and a["roles"]))

    ui.width_entry.set_value(120)
    ui.height_entry.set_value(100)
    ui.margin_entry.set_value(5)
    ui.spacing_entry.set_value(3)
    before = set(fc.collection.get_names())
    hb = Heartbeat()
    hb.start()
    bp.on_make()
    wait_for(app_qt, lambda: bp.result is not None, timeout=120)
    wait_for(app_qt, lambda: {"panel-F_Cu", "panel-Edge_Cuts", "panel-PTH"} <= set(fc.collection.get_names()),
             timeout=60)
    gap = hb.stop()
    made = sorted(set(fc.collection.get_names()) - before)
    record("panel_made", bp.result and bp.result["ok"] and made == ["panel-Edge_Cuts", "panel-F_Cu", "panel-PTH"],
           "%s | %s" % (made, (bp.result or {}).get("message")))
    drl = fc.collection.get_by_name("panel-PTH")
    n_drills = sum(len(t.get("drills", [])) for t in drl.tools.values()) if drl else -1
    record("panel_drills_copied", n_drills == 4, "%d drills (2 copies x 2)" % n_drills)
    inside = True
    for n in ("panel-F_Cu", "panel-Edge_Cuts", "panel-PTH"):
        o = fc.collection.get_by_name(n)
        bx = o.bounds() if o else (-1, -1, 999, 999)
        inside = inside and bx[0] >= 5 - 1e-6 and bx[1] >= 5 - 1e-6 and bx[2] <= 115 + 1e-6 and bx[3] <= 95 + 1e-6
    outline = fc.collection.get_by_name("panel-Edge_Cuts")
    from shapely.ops import unary_union
    parts = len(getattr(unary_union(outline.solid_geometry), "geoms", [1])) if outline else 0
    record("panel_inside_blank", inside and parts == 3, "3 outlines, all within the margin: %d parts" % parts)

    # Board to Job with no folder, the original boards still loaded: the panel's layers are used
    bt = fc.board_to_job_tool
    bt.run()
    settle(app_qt)
    fc.collection.set_all_inactive()
    settle(app_qt)
    bt.ui.folder_entry.set_value("")
    bt.ui.out_entry.set_value(os.path.join(tmp, "job_panel"))
    bt.ui.machine_radio.set_value("mill")
    bt.on_machine_changed()
    bt.on_go()
    wait_for(app_qt, lambda: bt.result is not None, timeout=180)
    layers = bt.ui.layers_label.text()
    record("b2j_uses_the_panel", (bt.result or {}).get("ok") and "Top copper: panel-F_Cu" in layers
           and "Outline: panel-Edge_Cuts" in layers and "Drills: panel-PTH" in layers, layers.replace("\n", " | "))
    # with objects selected, those are used instead
    fc.collection.set_active("brd-F_Cu.gbr")
    settle(app_qt)
    bt.result = None
    bt.ui.out_entry.set_value(os.path.join(tmp, "job_selected"))
    bt.on_go()
    wait_for(app_qt, lambda: bt.result is not None, timeout=180)
    layers = bt.ui.layers_label.text()
    record("b2j_uses_the_selection", "Top copper: brd-F_Cu.gbr" in layers and "Outline: (none)" in layers,
           layers.replace("\n", " | "))
    fc.collection.set_all_inactive()
    bp.run()
    settle(app_qt)
    record("panel_window_responsive", gap < 1000, "longest freeze %.0f ms" % gap)

    # the panel is a normal board: it isolates and drills
    try:
        fc.shell.tcl.eval("isolate panel-F_Cu -dia 0.2 -outname panel_iso")
        fc.shell.tcl.eval("drillcncjob panel-PTH -drilled_dias all -drillz -1.7 -travelz 2 -feedrate_z 60 "
                          "-spindlespeed 10000 -outname panel_drill_cnc")
    except Exception as e:
        ERRORS.append("panel tcl: %s" % e)
    wait_for(app_qt, lambda: fc.collection.get_by_name("panel_iso") is not None
             and fc.collection.get_by_name("panel_drill_cnc") is not None, timeout=60)
    iso = fc.collection.get_by_name("panel_iso")
    record("panel_isolates_and_drills", iso is not None and fc.collection.get_by_name("panel_drill_cnc") is not None,
           str([n for n in fc.collection.get_names() if n.startswith("panel")]))

    bp._read_copies()
    ui.table.cellWidget(0, 2).setValue(10)
    bp.on_arrange()
    record("panel_too_many_reported", "Do not fit" in ui.status_label.text() and "brd (2)" in ui.status_label.text(),
           ui.status_label.text())

    # a copy count typed in survives adding another board
    ui.table.cellWidget(1, 2).setValue(3)
    rp = os.path.join(tmp, "zone.gbr")
    open(rp, "w").write(REGION_GBR)
    fc.f_handlers.open_gerber(rp, outname="zone-F_Cu.gbr")
    wait_for(app_qt, lambda: fc.collection.get_by_name("zone-F_Cu.gbr") is not None)
    bp.add_board(["zone-F_Cu.gbr"], copies=2)
    one = fc.f_handlers.export_gerber(obj_name="zone-F_Cu.gbr", filename=None,
                                      local_use=fc.collection.get_by_name("zone-F_Cu.gbr"), use_thread=False)
    one = (one if isinstance(one, str) else one.getvalue()).count("G36")
    record("panel_copy_counts_kept", [ui.table.cellWidget(r, 2).value() for r in range(3)] == [10, 3, 2],
           str([ui.table.cellWidget(r, 2).value() for r in range(3)]))

    # copper regions (pours) are kept in the exported panel Gerber
    while len(bp.boards) > 1:
        ui.table.setCurrentCell(0, 0)
        bp.on_remove()
    bp.result = None
    before = set(fc.collection.get_names())
    bp.on_make()
    wait_for(app_qt, lambda: bp.result is not None, timeout=60)
    wait_for(app_qt, lambda: set(fc.collection.get_names()) - before, timeout=60)
    new = [fc.collection.get_by_name(n) for n in set(fc.collection.get_names()) - before]
    src = new[0].source_file if new else ""
    src = src if isinstance(src, str) else src.getvalue()
    record("panel_regions_exported", bp.result and bp.result["ok"] and one > 0 and src.count("G36") == 2 * one,
           "%s, G36 x%d (one board x%d)" % ([o.obj_options["name"] for o in new], src.count("G36"), one))

    # an object deleted after Add: refused with a message, not a half panel
    fc.collection.delete_by_name("zone-F_Cu.gbr")
    settle(app_qt)
    bp.result = None
    bp.on_make()
    record("panel_deleted_object_refused", bp.result is None and not bp._busy
           and "deleted or renamed" in ui.status_label.text(), ui.status_label.text())


def run_tests(app_qt, fc, tmp):
    want = "PlotCanvasLegacy" if LEGACY else "PlotCanvas"
    record("engine", (not fc.use_3d_engine) == LEGACY and type(fc.plotcanvas).__name__ == want,
           type(fc.plotcanvas).__name__)
    for name, text in (("sq.gbr", SQUARE_GBR), ("pads.gbr", PAD_GBR)):
        p = os.path.join(tmp, name)
        open(p, "w").write(text)
        fc.f_handlers.open_gerber(p, outname=name[:-4])
    drl = os.path.join(tmp, "dr.drl")
    open(drl, "w").write(DRILLS)
    fc.f_handlers.open_excellon(drl, outname="dr")
    ok = wait_for(app_qt, lambda: len(fc.collection.get_names()) >= 3)
    record("load", ok, str(fc.collection.get_names()))
    check_recipes(app_qt, fc, tmp)
    check_board_to_job(app_qt, fc, tmp)
    check_toolpath_preview(app_qt, fc, tmp)
    check_board_panel(app_qt, fc, tmp)
    record("no_exceptions", not ERRORS, "; ".join(ERRORS[:3]))


def main():
    VisPyPatches.apply_patches()
    app_qt = QtWidgets.QApplication(sys.argv)
    if LEGACY:
        force_engine()
    from appMain import App
    fc = App(qapp=app_qt)
    tmp = tempfile.mkdtemp(prefix="features_smoke_")
    fc.inform.connect(lambda *a: MESSAGES.append(str(a[0]) if a else ""))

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
            print("\nFEATURES SMOKE (%s): PASS=%d FAIL=%d" % ("2D" if LEGACY else "3D", len(RESULTS) - n_fail, n_fail), flush=True)
            os._exit(1 if n_fail else 0)

    QTimer.singleShot(2500, _go)
    QTimer.singleShot(300000, lambda: (print("[FAIL] harness hung", flush=True), os._exit(2)))
    app_qt.exec()
    os._exit(0)


if __name__ == "__main__":
    main()
