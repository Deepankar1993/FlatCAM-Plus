"""Headless tests for appAutomation.board_job - one-click board to job planning."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from appAutomation import board_job as bj
from appAutomation import recipes as rc
from appAutomation import job_model as jm
from appAutomation import job_compiler as jc

KICAD = ["brd-F_Cu.gbr", "brd-B_Cu.gbr", "brd-F_Silkscreen.gbr", "brd-Edge_Cuts.gbr"]


def test_find_layers_kicad_names():
    got = bj.find_layers(KICAD, ["brd-NPTH.drl", "brd-PTH.drl"])
    assert got == {"top_copper": "brd-F_Cu.gbr", "bottom_copper": "brd-B_Cu.gbr",
                   "outline": "brd-Edge_Cuts.gbr", "drills": "brd-PTH.drl"}


def test_problems_per_machine():
    no_outline = {"top_copper": "t", "bottom_copper": None, "outline": None, "drills": None}
    assert bj.problems(bj.MILL, no_outline) == []
    assert len(bj.problems(bj.LASER, no_outline)) == 1
    assert len(bj.problems(bj.MILL, dict(no_outline, top_copper=None))) == 1


def test_mill_plan_full_board_with_recipe():
    layers = bj.find_layers(KICAD, ["brd-PTH.drl"])
    job = bj.mill_plan(layers, "out", rc.get_builtin(rc.KIND_MILL), "MM")
    types = [s.type for s in job.steps]
    assert types.count(jm.EXPORT_GCODE) == 3
    assert types.index(jm.DRILLCNCJOB) < types.index(jm.CUTOUT)
    iso = job.steps[types.index(jm.ISOLATE)]
    assert iso.params["name"] == "brd-F_Cu.gbr" and iso.params["dia"] == 0.2
    assert iso.params["combine"] is True                      # schema default filled in
    job.external_objects = [v for v in layers.values() if v]
    assert jm.ERROR not in [s for s, _ in job.validate()]
    assert len(jc.compile_job_lines(job)) == len(job.steps)


def test_mill_plan_top_only_inches():
    layers = {"top_copper": "top.gtl", "bottom_copper": None, "outline": None, "drills": None}
    job = bj.mill_plan(layers, "out", rc.get_builtin(rc.KIND_MILL), "IN")
    assert [s.type for s in job.steps] == [jm.ISOLATE, jm.CNCJOB, jm.EXPORT_GCODE]
    assert abs(job.steps[0].params["dia"] - 0.2 / 25.4) < 1e-6
    assert any("drill" in n for n in bj.notes(bj.MILL, layers))


def test_mill_loads_only_the_layers_it_uses():
    g = [os.path.join("f", n) for n in KICAD]
    d = [os.path.join("f", "brd-PTH.drl"), os.path.join("f", "brd-NPTH.drl")]
    mg, md = bj.files_needed(bj.MILL, g, d)
    assert [os.path.basename(p) for p in mg] == ["brd-F_Cu.gbr", "brd-Edge_Cuts.gbr"]
    assert [os.path.basename(p) for p in md] == ["brd-PTH.drl"]
    assert bj.files_needed(bj.LASER, g, d) == (g, d)


def test_default_out_dir():
    assert bj.default_out_dir(os.path.join("a", "b")) == os.path.join("a", "b", "job")
    assert bj.default_out_dir("", os.path.join("p", "x.FlatPrj")) == os.path.join("p", "job")
    assert bj.default_out_dir("", None) == ""


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("PASS", fn.__name__)
        except Exception as e:  # noqa
            failed += 1
            print("FAIL", fn.__name__, "->", repr(e))
    print("\n%d passed, %d failed, %d total" % (len(fns) - failed, failed, len(fns)))
    return failed


if __name__ == "__main__":
    sys.exit(1 if _run_all() else 0)
