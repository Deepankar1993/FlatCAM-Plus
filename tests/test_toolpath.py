"""Headless tests for appAutomation.toolpath (G-code time/animation) and track_check."""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shapely.geometry import box, LineString, Point

from appAutomation import toolpath as tpm
from appAutomation import track_check as tc

SQUARE = """(a 10 mm square at 100 mm/min, 1 mm deep)
G21
G90
G00 Z2.0
G00 X0 Y0
G01 Z-1.0 F60
G01 X10 Y0 F100
G01 X10 Y10
X0 Y10
X0 Y0
G04 P1.5
G00 Z2.0
M05
"""


def test_square_time_and_lengths():
    tp = tpm.parse_gcode(SQUARE)
    est = tp.estimate(rapid_mm_min=600)
    assert abs(est['cut_mm'] - 43.0) < 1e-9          # 40 mm around + the 3 mm plunge from Z2 to Z-1
    assert abs(est['rapid_mm'] - 5.0) < 1e-9         # up 2 at the start, up 3 at the end
    assert est['plunges'] == 1 and est['dwell_s'] == 1.5
    want = 60 * 40 / 100 + 60 * 3 / 60 + 60 * 5 / 600 + 1.5
    assert abs(est['total_s'] - want) < 1e-9
    assert abs(tp.duration(600) - want) < 1e-9


def test_position_at_moves_along_the_path():
    tp = tpm.parse_gcode(SQUARE)
    t = tp.timeline(600)
    first_cut = next(i for i, m in enumerate(tp.moves) if not m.rapid and m.x1 == 10 and m.y1 == 0)
    mid = (t[first_cut - 1] + t[first_cut]) / 2
    x, y, z, i = tp.position_at(mid, 600)
    assert i == first_cut and abs(x - 5) < 1e-9 and y == 0 and z == -1
    assert tp.position_at(1e9, 600)[:2] == (0.0, 0.0)


def test_inch_feeds_and_rapid():
    tp = tpm.parse_gcode("G20\nG90\nG01 X1 F10\nG00 X0\n")
    est = tp.estimate(rapid_mm_min=254)               # 10 in/min rapid
    assert tp.inch and abs(est['cut_s'] - 6.0) < 1e-9 and abs(est['rapid_s'] - 6.0) < 1e-9
    assert abs(est['cut_mm'] - 25.4) < 1e-9


def test_arcs_ij_and_r_have_arc_length():
    half = tpm.parse_gcode("G21 G90\nG00 X0 Y0\nG02 X10 Y0 I5 J0 F100\n")
    est = half.estimate(600)
    assert abs(est['cut_mm'] - math.pi * 5) < 0.2    # chords of a half circle, radius 5
    r = tpm.parse_gcode("G21 G90\nG00 X0 Y0\nG03 X10 Y0 R5 F100\n").estimate(600)
    assert abs(r['cut_mm'] - math.pi * 5) < 0.2


def test_relative_and_missing_feed():
    tp = tpm.parse_gcode("G91\nG01 X1\nG01 X1 F60\n")
    assert tp.no_feed == 1 and tp.moves[-1].x1 == 2.0


def test_format_duration():
    assert tpm.format_duration(65) == "1 min 05 s"
    assert tpm.format_duration(3725) == "1 h 02 min 05 s"


# ---------------------------------------------------------------- track check
def _pads(gap):
    return [box(0, 0, 1, 1), box(1 + gap, 0, 2 + gap, 1), box(10, 10, 11, 11)]


def test_narrow_gap_found_only_below_the_tool_width():
    spots = tc.narrow_gaps(_pads(0.15), width=0.2)
    assert len(spots) == 1
    x, y, gap = spots[0]
    assert abs(x - 1.075) < 1e-9 and 0 <= y <= 1 and abs(gap - 0.15) < 1e-9
    assert tc.narrow_gaps(_pads(0.25), width=0.2) == []


def test_touching_copper_is_not_a_gap():
    assert tc.narrow_gaps([box(0, 0, 1, 1), box(1, 0, 2, 1)], width=0.2) == []


def test_thin_track_found():
    thin = LineString([(0, 0), (5, 0)]).buffer(0.05, cap_style='flat')     # 0.1 mm track
    wide = LineString([(0, 3), (5, 3)]).buffer(0.25, cap_style='flat')     # 0.5 mm track
    pad = Point(8, 8).buffer(0.8)
    spots = tc.thin_tracks([thin, wide, pad], min_width=0.15)
    assert len(spots) >= 1 and all(abs(s[1]) < 0.1 for s in spots)        # only the thin one


def test_pieces_of_one_net_are_not_a_gap():
    # two track pieces 0.1 apart that both overlap one pad: one copper area, no gap
    pieces = [box(0, 0, 1, 1), box(0.2, 1, 0.4, 3), box(0.5, 1, 0.7, 3), box(0, 0.9, 1, 1.1)]
    assert len(tc.narrow_gaps(tc.polygons(pieces), 0.2)) >= 1      # unmerged: a false gap
    assert tc.narrow_gaps(tc.copper_areas(pieces), 0.2) == []


def test_polygons_flattens_lists_and_multis():
    from shapely.geometry import MultiPolygon
    g = [MultiPolygon([box(0, 0, 1, 1), box(2, 2, 3, 3)]), [box(5, 5, 6, 6)], None]
    assert len(tc.polygons(g)) == 3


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
