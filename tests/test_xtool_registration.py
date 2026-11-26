"""Headless unit tests for appPlugins/xtool_core settings + registration.

    python tests/test_xtool_registration.py

NOTE: importing the ``appPlugins`` package pulls in Qt plugins and fails
headlessly, so tests put the ``appPlugins`` directory itself on sys.path and
import ``xtool_core`` as a top-level package. Later xtool tests do the same.
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from shapely.geometry import box

from xtool_core import XToolSettings, Registration, Mark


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


def test_valid_registration_has_no_problems():
    board = box(0, 0, 70, 50)
    r = Registration.suggest((0, 0, 70, 50), 3.0, 'eye', 'lr')
    assert r.validate(board) == []
    p = Registration.suggest((0, 0, 70, 50), 3.0, 'pin', 'tb')
    assert p.validate(board) == []


def test_mirror_geom_flips_about_axis():
    r = Registration.suggest((0, 0, 70, 50), 3.0, 'eye', 'lr')
    g = r.mirror_geom(box(0, 0, 10, 10))
    assert g.bounds == (60.0, 0.0, 70.0, 10.0)
    t = Registration.suggest((0, 0, 70, 50), 3.0, 'eye', 'tb')
    assert t.mirror_geom(box(0, 0, 10, 10)).bounds == (0.0, 40.0, 10.0, 50.0)


def _run_all():
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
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
