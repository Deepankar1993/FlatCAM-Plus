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


def test_kerf_and_laser_defaults():
    s = XToolSettings()
    assert s.kerf == 0.02
    assert (s.engrave_speed, s.engrave_power) == (600.0, 90.0)
    assert (s.score_speed, s.score_power_min, s.score_power_max) == (590.0, 85.0, 90.0)
    assert any(sev == 'error' and 'Kerf' in m for sev, m in XToolSettings(kerf=-0.01).validate())
    assert any(sev == 'error' and 'Kerf' in m for sev, m in XToolSettings(kerf=0.3).validate())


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
    assert any(s == 'error' for s, _ in Registration(Mark(0.5, 5), Mark(73, 53), 'eye', 'lr').validate(board))  # on the edge
    assert any(s == 'error' for s, _ in Registration(Mark(30, -3), Mark(35, 53), 'pin', 'lr').validate(board))  # pin marks off a common axis


# --------------------------------------------------------------------------- inside marks
def _copper_block():
    # copper in the middle of a 70 x 50 board, leaving free borders
    return [('top', box(15, 12, 55, 38))]


def test_inside_marks_in_free_space_are_valid():
    board = box(0, 0, 70, 50)
    r = Registration(Mark(5, 5), Mark(65, 45), 'eye', 'lr')
    assert r.validate(board, 3.175, copper=_copper_block()) == []


def test_inside_mark_straddling_edge_is_error():
    board = box(0, 0, 70, 50)
    r = Registration(Mark(1.5, 5), Mark(65, 45), 'eye', 'lr')   # disc reaches x = -0.09
    errs = [m for s, m in r.validate(board, 3.175) if s == 'error']
    assert errs and 'Mark A' in errs[0] and 'edge' in errs[0], errs


def test_inside_mark_on_copper_or_drill_is_error():
    from shapely.geometry import Point
    board = box(0, 0, 70, 50)
    r = Registration(Mark(20, 20), Mark(65, 45), 'eye', 'lr')
    errs = [m for s, m in r.validate(board, 3.175, copper=_copper_block()) if s == 'error']
    assert any('Mark A' in m and 'top copper' in m for m in errs), errs
    holes = Point(65, 47).buffer(0.5)
    errs = [m for s, m in Registration(Mark(5, 5), Mark(65, 45), 'eye', 'lr')
            .validate(board, 3.175, holes=holes) if s == 'error']
    assert any('Mark B' in m and 'drill hole' in m for m in errs), errs


def test_no_crosshair_keepout_any_more():
    board = box(0, 0, 70, 50)
    # ring edge (r = 2.0875) is 1.91 mm from the copper at x = 15: fine without a crosshair
    r = Registration(Mark(11, 25), Mark(65, 45), 'eye', 'lr')
    assert r.validate(board, 3.175, copper=_copper_block()) == []


def test_keepout_is_1mm_from_the_ring():
    """3.175 mm dot + 0.5 mm ring: ring radius 2.0875; 1.0 mm keep-out to edge and copper."""
    board = box(0, 0, 70, 50)
    ok = Registration(Mark(3.0875, 3.0875), Mark(66.9125, 46.9125), 'eye', 'lr')
    assert ok.validate(board, 3.175) == [], ok.validate(board, 3.175)
    near_edge = Registration(Mark(2.95, 10), Mark(66.9125, 46.9125), 'eye', 'lr')
    errs = [m for s, m in near_edge.validate(board, 3.175) if s == 'error']
    assert errs and 'Mark A' in errs[0] and 'edge' in errs[0], errs
    copper = [('top', box(18.0875 + 0.02, 0, 30, 50))]       # 3.0875 - 0.02 from mark A
    r = Registration(Mark(15, 25), Mark(66.9125, 46.9125), 'eye', 'lr')
    assert r.validate(board, 3.175, copper=copper) == []      # within KEEPOUT_TOL
    copper = [('top', box(17.9, 0, 30, 50))]                  # 2.9 mm: too close
    errs = [m for s, m in r.validate(board, 3.175, copper=copper) if s == 'error']
    assert any('Mark A' in m and 'top copper' in m for m in errs), errs


def test_outside_mark_is_error():
    board = box(0, 0, 70, 50)
    r = Registration(Mark(-3, -3), Mark(66, 46), 'eye', 'lr')
    errs = [m for s, m in r.validate(board, 3.175) if s == 'error']
    assert errs and 'Mark A is outside the board' in errs[0], errs
    # no outline layer: outside marks are allowed while their ring stays off the board
    assert r.validate(board, 3.175, require_inside=False) == []
    r = Registration(Mark(-1, -1), Mark(66, 46), 'eye', 'lr')
    errs = [m for s, m in r.validate(board, 3.175, require_inside=False) if s == 'error']
    assert errs and 'Mark A' in errs[0] and 'overlaps the board edge' in errs[0], errs


def test_suggest_inside_eye_finds_valid_corner_spots():
    board = box(0, 0, 70, 50)
    for direction in ('lr', 'tb'):
        r = Registration.suggest_inside(board, 'eye', direction, 3.175, copper=_copper_block())
        assert r is not None
        assert r.validate(board, 3.175, copper=_copper_block()) == [], r.validate(board, 3.175, copper=_copper_block())
        assert board.contains(Point_(r.a)) and board.contains(Point_(r.b))
        assert r.a.x < 10 and r.a.y < 10 and r.b.x > 60 and r.b.y > 40, r


def test_suggest_inside_eye_as_far_apart_as_possible():
    board = box(0, 0, 70, 50)
    r = Registration.suggest_inside(board, 'eye', 'lr', 3.175)
    # clear board: the extreme corners of the free area (ring + 1 mm from the edges)
    assert abs(r.a.x - 3.0875) < 0.1 and abs(r.a.y - 3.0875) < 0.1, r
    assert abs(r.b.x - 66.9125) < 0.1 and abs(r.b.y - 46.9125) < 0.1, r
    assert r.validate(board, 3.175) == []
    # lower-left corner blocked: the other diagonal is used (A = the smaller x + y)
    copper = [('top', box(0, 0, 12, 12))]
    r = Registration.suggest_inside(board, 'eye', 'lr', 3.175, copper=copper)
    assert r.validate(board, 3.175, copper=copper) == [], r
    assert r.a.x < 5 and r.a.y > 45 and r.b.x > 60 and r.b.y < 5, r


def test_suggest_inside_finds_kicad_keepout_circles_in_a_pour():
    """KiCad REG_MARK_A/B keep-out circles of exactly 6.175 mm in a full-board ground pour."""
    from shapely.geometry import Point
    board = box(0, 0, 70, 50)
    spots = [(3.1, 3.1), (66.9, 46.9)]
    pour = box(0.5, 0.5, 69.5, 49.5)
    for c in spots:
        pour = pour.difference(Point(c).buffer(6.175 / 2, 16))
    r = Registration.suggest_inside(board, 'eye', 'lr', 3.175, pours=[('top', pour)])
    assert r is not None
    assert Point_(r.a).distance(Point(spots[0])) < 0.05, r
    assert Point_(r.b).distance(Point(spots[1])) < 0.05, r
    assert r.validate(board, 3.175, pours=[('top', pour)]) == []


def test_suggest_inside_pin_on_one_axis():
    board = box(0, 0, 70, 50)
    for direction in ('lr', 'tb'):
        r = Registration.suggest_inside(board, 'pin', direction, 3.175, copper=_copper_block())
        assert r is not None, direction
        assert r.validate(board, 3.175, copper=_copper_block()) == [], (direction, r)
        assert r.mirror_point(r.a) == r.a and r.mirror_point(r.b) == r.b


def test_suggest_inside_pin_moves_axis_off_blocked_centre():
    board = box(0, 0, 70, 50)
    # a full-height copper strip on the centre line x = 35 blocks the centre axis
    copper = [('top', box(30, 0, 40, 50).intersection(box(30, 4, 40, 46)))]
    r = Registration.suggest_inside(board, 'pin', 'lr', 3.175, copper=copper)
    assert r is not None and abs(r.a.x - 35) > 5, r
    assert r.validate(board, 3.175, copper=copper) == [], r


def test_suggest_inside_returns_none_without_room():
    board = box(0, 0, 70, 50)
    full = [('top', box(1, 1, 69, 49))]
    for method in ('eye', 'pin'):
        assert Registration.suggest_inside(board, method, 'lr', 3.175, copper=full) is None
    assert Registration.suggest_inside(box(0, 0, 8, 8), 'eye', 'lr', 3.175) is None   # too small


# --------------------------------------------------------------------------- copper pours
def _pour_board():
    # ground pour over the whole 70 x 50 board with a 4 mm clearance pocket around a pad
    board = box(0, 0, 70, 50)
    pad = box(33, 23, 37, 27)
    pour = box(0.5, 0.5, 69.5, 49.5).difference(pad.buffer(1.0))
    return board, [('top', pad)], [('top', pour)]


def test_mark_inside_pour_is_valid():
    board, copper, pours = _pour_board()
    r = Registration(Mark(10, 10), Mark(60, 40), 'eye', 'lr')
    assert r.validate(board, 1.0, copper=copper, pours=pours) == []


def test_mark_on_pour_edge_is_error():
    board, copper, pours = _pour_board()
    r = Registration(Mark(31, 25), Mark(60, 40), 'eye', 'lr')    # zone reaches into the pocket
    errs = [m for s, m in r.validate(board, 1.0, copper=copper, pours=pours) if s == 'error']
    assert any('Mark A' in m and 'pour' in m for m in errs), errs


def test_pour_still_counts_as_copper_when_not_split():
    board, copper, pours = _pour_board()
    r = Registration(Mark(10, 10), Mark(60, 40), 'eye', 'lr')
    errs = [m for s, m in r.validate(board, 1.0, copper=pours) if s == 'error']
    assert len(errs) == 2, errs


def test_suggest_inside_uses_pour():
    board, copper, pours = _pour_board()
    for method in ('eye', 'pin'):
        for d in ('lr', 'tb'):
            r = Registration.suggest_inside(board, method, d, 1.0, copper=copper, pours=pours)
            assert r is not None, (method, d)
            assert r.validate(board, 1.0, copper=copper, pours=pours) == [], (method, d, r)


def test_split_pours():
    from xtool_core.isolation import split_pours
    from shapely.geometry import Point
    big = box(0, 0, 30, 30)
    small = box(40, 40, 42, 42)
    tools = {'REG': {'type': 'REG', 'geometry': [{'solid': big, 'follow': big.exterior},
                                                 {'solid': small, 'follow': small.exterior}]},
             '10': {'type': 'C', 'geometry': [{'solid': Point(50, 50).buffer(1), 'follow': Point(50, 50)}]}}
    pour, other = split_pours(tools)
    assert abs(pour.area - 900) < 1e-6
    assert other.contains(Point(41, 41)) and other.contains(Point(50, 50))


def Point_(m):
    from shapely.geometry import Point
    return Point(m.x, m.y)


def test_constrain_pin_projects_to_axis():
    r = Registration.suggest((0, 0, 70, 50), 3.0, 'pin', 'lr')
    assert r.constrain(Mark(40, -8)) == Mark(35, -8)


def test_valid_registration_has_no_problems():
    board = box(0, 0, 70, 50)
    r = Registration(Mark(5, 5), Mark(65, 45), 'eye', 'lr')
    assert r.validate(board) == [] and r.validate(board, 3.175) == []
    p = Registration(Mark(5, 25), Mark(65, 25), 'pin', 'tb')
    assert p.validate(board) == [] and p.validate(board, 3.175) == []


def test_mirror_geom_flips_about_axis():
    r = Registration.suggest((0, 0, 70, 50), 3.0, 'eye', 'lr')
    g = r.mirror_geom(box(0, 0, 10, 10))
    assert g.bounds == (60.0, 0.0, 70.0, 10.0)
    t = Registration.suggest((0, 0, 70, 50), 3.0, 'eye', 'tb')
    assert t.mirror_geom(box(0, 0, 10, 10)).bounds == (0.0, 40.0, 10.0, 50.0)


def test_validate_mark_ring_overlapping_board_edge_is_error():
    board = box(0, 0, 70, 50)
    r = Registration(Mark(1, 1), Mark(65, 45), 'eye', 'lr')   # centre inside, ring crosses the edge
    errs = [m for s, m in r.validate(board, 3.175) if s == 'error']
    assert errs and 'Mark A' in errs[0] and 'edge' in errs[0], errs
    assert not any(s == 'error' for s, _ in
                   Registration(Mark(2.5, 2.5), Mark(65, 45), 'eye', 'lr').validate(board, 0.8))


def test_min_margin():
    assert abs(Registration.min_margin('pin', 3.175) - (3.175 / 2 + 0.5 + 1)) < 1e-9
    assert abs(Registration.min_margin('eye', 3.175) - (3.175 / 2 + 0.5 + 1) / 2 ** 0.5) < 1e-9
    assert Registration.min_margin('pin', None) == 0.0


def test_suggest_with_mark_dia_keeps_mark_rings_off_board():
    """Outside suggestions (fallback / test patterns): the ring clears the board by 1 mm,
    and a board job rejects them (the SVG frame is the board outline)."""
    from shapely.geometry import Point
    bounds = (0, 0, 70, 50)
    board = box(*bounds)
    for dia in (0.8, 1.0, 1.2, 3.175):
        for method, d in (('pin', 'lr'), ('pin', 'tb'), ('eye', 'lr'), ('eye', 'tb')):
            for margin in (0.0, 0.5, 3.0):
                r = Registration.suggest(bounds, margin, method, d, mark_dia=dia)
                errs = [m for s, m in r.validate(board, dia)]
                assert len(errs) == 2 and all('outside the board' in m for m in errs), errs
                for m in (r.a, r.b):
                    clear = board.distance(Point(m).buffer(dia / 2 + 0.5))
                    assert clear >= 1.0 - 1e-9, (dia, method, d, margin, clear)
    # the user's margin wins when it is already larger
    r = Registration.suggest(bounds, 10.0, 'pin', 'lr', mark_dia=3.175)
    assert (r.a, r.b) == (Mark(35, -10), Mark(35, 60))
    # pin jig default: 3 mm margin raised to D / 2 + 0.5 + 1 for the 3.175 mm mark
    r = Registration.suggest(bounds, 3.0, 'pin', 'lr', mark_dia=3.175)
    assert abs(r.a.y + 3.0875) < 1e-9 and abs(r.b.y - 53.0875) < 1e-9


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
