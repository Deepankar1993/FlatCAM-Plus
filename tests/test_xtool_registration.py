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


def test_validate_mark_disc_overlapping_board_is_error():
    board = box(0, 0, 70, 50)
    r = Registration(Mark(-1, -1), Mark(73, 53), 'eye', 'lr')   # centre outside, disc r=1.5875 not
    assert not any(s == 'error' for s, _ in r.validate(board))   # centre-only check (compatible)
    errs = [m for s, m in r.validate(board, 3.175) if s == 'error']
    assert errs and 'Mark A' in errs[0] and 'overlaps' in errs[0], errs
    assert not any(s == 'error' for s, _ in r.validate(board, 0.8))   # small disc clears it


def test_validate_crosshair_over_board_is_warning():
    board = box(0, 0, 70, 50)
    r = Registration(Mark(35, -3), Mark(35, 53), 'pin', 'lr')   # arm half-length 4.5875 > 3
    probs = r.validate(board, 3.175)
    assert not any(s == 'error' for s, _ in probs)
    assert any(s == 'warning' and 'crosshair of mark A' in m for s, m in probs), probs


def test_min_margin():
    assert abs(Registration.min_margin('pin', 3.175) - ((3.175 + 6) / 2 + 1)) < 1e-9
    assert abs(Registration.min_margin('eye', 3.175) - (3.175 / 2 + 1) / 2 ** 0.5) < 1e-9
    assert Registration.min_margin('eye', 0.8) == 1.0      # arms run 'margin' from the edges
    assert Registration.min_margin('pin', None) == 0.0


def test_suggest_with_mark_dia_keeps_marks_and_crosshairs_off_board():
    from xtool_core.marks import mark_cross
    from shapely.geometry import Point
    bounds = (0, 0, 70, 50)
    board = box(*bounds)
    for dia in (0.8, 1.0, 1.2, 3.175):
        for method, d in (('pin', 'lr'), ('pin', 'tb'), ('eye', 'lr'), ('eye', 'tb')):
            for margin in (0.0, 0.5, 3.0):
                r = Registration.suggest(bounds, margin, method, d, mark_dia=dia)
                assert r.validate(board, dia) == [], (dia, method, d, margin, r.validate(board, dia))
                for m in (r.a, r.b):
                    clear = board.distance(mark_cross(m, dia).union(Point(m).buffer(dia / 2)))
                    assert clear >= 1.0 - 1e-9, (dia, method, d, margin, clear)
    # the user's margin wins when it is already larger
    r = Registration.suggest(bounds, 10.0, 'pin', 'lr', mark_dia=3.175)
    assert (r.a, r.b) == (Mark(35, -10), Mark(35, 60))
    # pin jig default: 3 mm margin raised to (D + 6) / 2 + 1 for the 3.175 mm mark
    r = Registration.suggest(bounds, 3.0, 'pin', 'lr', mark_dia=3.175)
    assert abs(r.a.y + 5.5875) < 1e-9 and abs(r.b.y - 55.5875) < 1e-9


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
