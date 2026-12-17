"""Headless tests for appAutomation.recipes - saved machine/material recipes."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from appAutomation import recipes as rc
from appAutomation import presets as pr
from appAutomation import job_model as jm
from appAutomation import job_compiler as jc


def _tmp(name="recipes.json"):
    return os.path.join(tempfile.mkdtemp(prefix="recipes_"), name)


def _full_job(units="MM"):
    job = pr.build_from_objects("iso_drill_cutout",
                                {pr.TOP_COPPER: "top.gbr", pr.DRILLS: "d.drl", pr.OUTLINE: "edge.gbr"},
                                "out", None)
    job.units = units
    return job


def _mill():
    return rc.get_builtin(rc.KIND_MILL)


def test_builtins_listed_by_kind():
    s = rc.RecipeStore(_tmp())
    assert [r.kind for r in s.all(rc.KIND_MILL)] == [rc.KIND_MILL]
    assert [r.kind for r in s.all(rc.KIND_LASER)] == [rc.KIND_LASER]
    assert all(r.builtin for r in s.all())


def test_save_reload_round_trip():
    path = _tmp()
    s = rc.RecipeStore(path)
    r = rc.Recipe.from_laser_values("M2 · anodised Al", {"score_speed": 250, "score_power_min": 60,
                                                         "score_power_max": 70, "bogus": 1},
                                    machine="xTool M2", material="Al")
    s.put(r)
    s2 = rc.RecipeStore(path)
    got = s2.get("M2 · anodised Al")
    assert got is not None and not got.builtin
    assert got.settings == {"score_speed": 250.0, "score_power_min": 60.0, "score_power_max": 70.0}
    assert got.machine == "xTool M2" and got.material == "Al"
    assert not os.path.exists(path + ".tmp")


def test_user_recipe_replaces_builtin_and_delete():
    path = _tmp()
    s = rc.RecipeStore(path)
    b = _mill()
    mine = rc.Recipe(b.name, rc.KIND_MILL, settings={jm.ISOLATE: {"dia": 0.3}})
    s.put(mine)
    assert s.get(b.name).settings == {jm.ISOLATE: {"dia": 0.3}}
    assert len([r for r in s.all() if r.name == b.name]) == 1
    assert s.delete(b.name)                 # deleting the user copy shows the built-in again
    assert s.get(b.name).builtin
    assert not s.delete(b.name)             # built-ins cannot be deleted


def test_bad_file_and_bad_entries_are_skipped():
    path = _tmp()
    open(path, "w").write("{not json")
    s = rc.RecipeStore(path)
    assert s.problems and s.all()           # built-ins still there
    json.dump({"recipes": [{"name": "ok", "kind": "laser", "settings": {"gap": 0.2}},
                           {"name": "", "kind": "laser", "settings": {}},
                           {"name": "x", "kind": "plasma", "settings": {}},
                           {"name": "y", "kind": "mill", "settings": []}]}, open(path, "w"))
    s.reload()
    assert [r.name for r in s.user] == ["ok"] and len(s.problems) == 3


def test_apply_mill_recipe_mm():
    job = _mill().apply_to_job(_full_job())
    by = {}
    for st in job.steps:
        by.setdefault(st.type, []).append(st)
    assert by[jm.ISOLATE][0].params["dia"] == 0.2 and by[jm.ISOLATE][0].params["passes"] == 2
    iso_cnc, cut_cnc = by[jm.CNCJOB]
    assert iso_cnc.params["z_cut"] == -0.07 and iso_cnc.params["pp"] == "GRBL_11"
    assert cut_cnc.params["z_cut"] == -1.7          # the cutout cuts through the board
    assert "cut_z" not in by[jm.CUTOUT][0].params
    assert by[jm.DRILLCNCJOB][0].params["drillz"] == -1.8
    lines = jc.compile_job_lines(job)
    assert any("-spindlespeed 10000" in ln for ln in lines if ln.startswith("cncjob"))


def test_apply_mill_recipe_converts_to_inches():
    job = _mill().apply_to_job(_full_job("IN"))
    iso = [s for s in job.steps if s.type == jm.ISOLATE][0]
    cncs = [s for s in job.steps if s.type == jm.CNCJOB]
    assert abs(iso.params["dia"] - 0.2 / 25.4) < 1e-6
    assert iso.params["passes"] == 2                         # counts are not lengths
    assert abs(cncs[0].params["feedrate"] - 150 / 25.4) < 1e-6
    assert abs(cncs[1].params["z_cut"] - (-1.7 / 25.4)) < 1e-6
    assert cncs[0].params["spindlespeed"] == 10000


def test_from_job_round_trip_in_inches():
    job = _mill().apply_to_job(_full_job("IN"))
    back = rc.Recipe.from_job("mine", job)
    want = _mill().settings
    for st, vals in want.items():
        if st == jm.NCC:                                   # no copper-clear step in this plan
            assert st not in back.settings
            continue
        for k, v in vals.items():
            got = back.settings[st][k]
            assert (abs(got - v) < 1e-4) if isinstance(v, float) else got == v, (st, k, got, v)


def test_ncc_tool_list_converted():
    assert rc._scale("tooldia", "0.8, 1.6", 1 / 25.4) == "%g,%g" % (round(0.8 / 25.4, 6), round(1.6 / 25.4, 6))


def test_laser_recipe_refused_for_job():
    laser = rc.get_builtin(rc.KIND_LASER)
    try:
        laser.apply_to_job(_full_job())
    except ValueError:
        return
    assert False


def test_import_export():
    src = rc.RecipeStore(_tmp())
    src.put(rc.Recipe.from_laser_values("a", {"gap": 0.22}))
    out = _tmp("share.json")
    src.export(out, names=["a"])
    dst = rc.RecipeStore(_tmp())
    assert dst.import_file(out) == 1 and dst.get("a").settings == {"gap": 0.22}
    assert rc.RecipeStore(dst.path).get("a") is not None


def test_two_stores_do_not_overwrite_each_other():
    path = _tmp()
    a, b = rc.RecipeStore(path), rc.RecipeStore(path)     # two panels, each read the file once
    a.put(rc.Recipe.from_laser_values("laser one", {"gap": 0.2}))
    b.put(rc.Recipe("mill one", rc.KIND_MILL, settings={jm.ISOLATE: {"dia": 0.3}}))
    names = {r.name for r in rc.RecipeStore(path).user}
    assert names == {"laser one", "mill one"}, names


def test_unreadable_file_kept_as_backup():
    path = _tmp()
    open(path, "w").write("{broken")
    s = rc.RecipeStore(path)
    s.put(rc.Recipe.from_laser_values("new", {"gap": 0.2}))
    assert open(path + ".bak").read() == "{broken"
    assert [r.name for r in rc.RecipeStore(path).user] == ["new"]


def test_unreadable_entries_written_back():
    path = _tmp()
    odd = {"name": "future", "kind": "plasma", "settings": {"amps": 40}}
    json.dump({"recipes": [odd, 5]}, open(path, "w"))
    s = rc.RecipeStore(path)
    s.put(rc.Recipe.from_laser_values("new", {"gap": 0.2}))
    raw = json.load(open(path))["recipes"]
    assert odd in raw and 5 in raw and any(d.get("name") == "new" for d in raw if isinstance(d, dict))


def test_bad_shapes_do_not_raise():
    path = _tmp()
    json.dump({"recipes": 5}, open(path, "w"))
    assert rc.RecipeStore(path).user == []
    json.dump({"recipes": [{"name": 5, "kind": "laser", "settings": {}}]}, open(path, "w"))
    s = rc.RecipeStore(path)
    assert s.user == [] and s.problems


def test_recipe_without_cut_z_keeps_cutout_depth():
    job = _full_job()
    cut_cnc = [s for s in job.steps if s.type == jm.CNCJOB][1]
    plan_depth = cut_cnc.params["z_cut"]
    r = rc.Recipe("no cut", rc.KIND_MILL, settings={jm.CNCJOB: {"z_cut": -0.05}})
    r.apply_to_job(job)
    cncs = [s for s in job.steps if s.type == jm.CNCJOB]
    assert cncs[0].params["z_cut"] == -0.05 and cncs[1].params["z_cut"] == plan_depth


def test_imported_values_with_tcl_specials_are_refused():
    from appAutomation import job_model as jm
    base = rc.get_builtin(rc.KIND_MILL).to_dict()
    for bad in ("GRBL_11; exit", "x[exit]", "$env(PATH)", "a}b", "x\\y", ["list"]):
        try:
            rc.Recipe.from_dict(dict(base, settings={jm.CNCJOB: {"pp": bad}}))
        except ValueError:
            continue
        raise AssertionError("accepted %r" % (bad,))
    ok = rc.Recipe.from_dict(dict(base, settings={jm.CNCJOB: {"pp": "GRBL_11", "z_cut": -0.1},
                                                  jm.NCC: {"tooldia": "1.0, 0.5"}}))
    assert ok.settings[jm.CNCJOB]["pp"] == "GRBL_11"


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
