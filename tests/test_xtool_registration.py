"""Headless unit tests for appPlugins/xtool_core settings + registration (four marks).

    python tests/test_xtool_registration.py

NOTE: importing the ``appPlugins`` package pulls in Qt plugins and fails
headlessly, so tests put the ``appPlugins`` directory itself on sys.path and
import ``xtool_core`` as a top-level package. Later xtool tests do the same.
"""
import math
import os
import re
import sys
import xml.etree.ElementTree as ET

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from xtool_core import XToolSettings, Registration, Mark, MarkSize
from xtool_core.job import BoardInput, build_job
from xtool_core.registration import symmetry_tolerance

SIZE = MarkSize(0.8, 0.3, 0.5)          # the defaults: 1.4 mm ring, 2.4 mm with keep-out
BOARD = box(0, 0, 70, 50)


def _errors(problems):
    return [m for s, m in problems if s == 'error']


def _warnings(problems):
    return [m for s, m in problems if s == 'warning']


# ------------------------------------------------------------------ settings
def test_trace_line_count_defaults():
    assert XToolSettings().n_trace_lines() == 6          # ceil((0.25-0.05)/0.04)+1


def test_settings_validate():
    assert any(s == 'warning' for s, _ in XToolSettings(gap=0.35).validate())
    assert any(s == 'error' for s, _ in XToolSettings(gap=0.04).validate())   # gap < width
    assert XToolSettings().validate() == []


def test_mark_size_defaults_and_warnings():
    s = XToolSettings()
    assert (s.mark_dia, s.mark_ring, s.mark_keepout) == (0.8, 0.3, 0.5)
    assert s.mark_size_problems() == []
    w = XToolSettings(mark_ring=0.2).mark_size_problems()
    assert w and w[0][0] == 'warning' and 'etching' in w[0][1]
    w = XToolSettings(mark_dia=0.5).mark_size_problems()
    assert w and w[0][0] == 'warning' and 'pins' in w[0][1]
    # no fixed limits: tiny and big sizes are allowed (big 3 mm pin mark: no problem at all)
    assert XToolSettings(mark_dia=3.0, mark_ring=0.6, mark_keepout=1.0).mark_size_problems() == []
    assert all(sev == 'warning' for sev, _ in
               XToolSettings(mark_dia=0.2, mark_ring=0.05, mark_keepout=0.05).mark_size_problems())
    assert _errors(XToolSettings(mark_dia=0).mark_size_problems())
    assert _errors(XToolSettings(mark_ring=0).mark_size_problems())
    assert _errors(XToolSettings(mark_keepout=-0.1).mark_size_problems())


# ------------------------------------------------------------------ flip and symmetry
def test_flip_line_is_board_outline_centre():
    reg = Registration([(5, 5), (65, 45), (5, 45), (65, 20)], 'eye', 'lr', centre=(40, 25))
    assert reg.flip_axis() == ('x', 40.0)
    assert reg.mirror_point(Mark(5, 5)) == Mark(75, 5)
    reg = Registration(reg.marks, 'eye', 'tb', centre=(40, 25))
    assert reg.flip_axis() == ('y', 25.0)
    assert reg.mirror_point(Mark(5, 5)) == Mark(5, 45)


def test_symmetric_patterns_are_detected():
    c = (35, 25)
    corners = Registration([(5, 5), (65, 45), (5, 45), (65, 5)], 'eye', 'lr', c)
    assert set(corners.symmetry(2.4)) == {'mirror', 'rotation'}
    lop = Registration([(5, 5), (65, 45), (5, 45), (65, 20)], 'eye', 'lr', c)
    assert lop.symmetry(2.4) == []
    diag = Registration([(5, 5), (65, 45), (20, 45), (50, 5)], 'eye', 'lr', c)   # 180 deg only
    assert diag.symmetry(2.4) == ['rotation']


def test_validate_four_lopsided_marks_clean():
    reg = Registration([(5, 5), (65, 45), (5, 45), (65, 20)], 'eye', 'lr', (35, 25))
    assert reg.validate(BOARD, SIZE) == []


def test_validate_warns_symmetric_and_fewer_than_three():
    sym = Registration([(5, 5), (65, 45), (5, 45), (65, 5)], 'eye', 'lr', (35, 25))
    w = _warnings(sym.validate(BOARD, SIZE))
    assert any('lopsided' in m for m in w) and not _errors(sym.validate(BOARD, SIZE))
    two = Registration([(5, 5), (65, 45)], 'eye', 'lr', (35, 25))
    assert any('at least 3' in m for m in _warnings(two.validate(BOARD, SIZE)))
    one = Registration([(5, 5)], 'eye', 'lr', (35, 25))
    assert _errors(one.validate(BOARD, SIZE))


def test_validate_edge_copper_hole_and_overlap():
    c = (35, 25)
    # keep-out (radius 1.2) needs 1 mm to the edge: centre 2.2 mm in at least
    assert _errors(Registration([(2.0, 5), (65, 45), (5, 45)], 'eye', 'lr', c).validate(BOARD, SIZE))
    assert not _errors(Registration([(2.3, 5), (65, 45), (5, 45)], 'eye', 'lr', c).validate(BOARD, SIZE))
    # copper: keep-out + gap (1.2 + 0.25) clear, on either side
    pad = Point(5, 7).buffer(0.5)                                 # edge 1.5 from mark A
    reg = Registration([(5, 5), (65, 45), (5, 45)], 'eye', 'lr', c)
    assert not _errors(reg.validate(BOARD, SIZE, copper=[('bottom', pad)], gap=0.25))
    assert _errors(reg.validate(BOARD, SIZE, copper=[('bottom', pad)], gap=0.4))
    # drill hole inside the keep-out
    assert _errors(reg.validate(BOARD, SIZE, holes=Point(5, 6).buffer(0.4)))
    # two marks whose keep-outs overlap
    assert any('overlap' in m for m in _errors(
        Registration([(5, 5), (65, 45), (6, 6)], 'eye', 'lr', c).validate(BOARD, SIZE)))


def test_validate_outside_requires_marks_off_the_board():
    reg = Registration([(35, -5), (35, 55), (-5, 55), (75, 12)], 'pin', 'lr', (35, 25))
    assert reg.validate(BOARD, SIZE, require_inside=False) == []
    assert _errors(reg.validate(BOARD, SIZE, require_inside=True))
    near = Registration([(35, -1.5), (35, 55), (-5, 55)], 'pin', 'lr', (35, 25))
    assert _errors(near.validate(BOARD, SIZE, require_inside=False))


def test_pin_marks_a_b_on_the_flip_line():
    ok = Registration([(35, 5), (35, 45), (5, 45), (65, 20)], 'pin', 'lr', (35, 25))
    assert not _errors(ok.validate(BOARD, SIZE))
    off = Registration([(36, 5), (35, 45), (5, 45), (65, 20)], 'pin', 'lr', (35, 25))
    assert any('flip line' in m for m in _errors(off.validate(BOARD, SIZE)))


def test_pour_counts_as_room_but_not_its_edge():
    pour = box(0.5, 0.5, 69.5, 49.5)
    reg = Registration([(5, 5), (65, 45), (5, 45)], 'eye', 'lr', (35, 25))
    assert not _errors(reg.validate(BOARD, SIZE, pours=[('top', pour)], gap=0.25))
    edge = box(0.5, 0.5, 5.5, 49.5)                               # pour edge through mark A
    assert any('pour' in m for m in _errors(reg.validate(BOARD, SIZE, pours=[('top', edge)])))


# ------------------------------------------------------------------ outside placement
def test_suggest_outside_small_board():
    small = box(0, 0, 10, 8)
    for method in ('eye', 'pin'):
        for d in ('lr', 'tb'):
            reg = Registration.suggest(small.bounds, 3.0, method, d, SIZE)
            assert len(reg.marks) == 4
            assert reg.validate(small, SIZE, require_inside=False) == [], (method, d)
            kind, v = reg.flip_axis()
            assert abs(v - (5 if kind == 'x' else 4)) < 1e-9
            k = 0 if kind == 'x' else 1
            assert abs(reg.a[k] - v) < 1e-9 and abs(reg.b[k] - v) < 1e-9    # A, B on the line
            # every mark at least the margin off the board
            for m in reg.marks:
                assert Point(m).buffer(SIZE.outer).distance(small) >= 3.0 - 1e-9


# ------------------------------------------------------------------ inside automatic
def _crowded_board(pockets, w=150.0, h=100.0, pocket_r=4.0):
    """A board like v17 (15 x 10 cm, nearly all copper): a 4 mm pad grid on top, 3 mm
    traces on the bottom, free only in the round ``pockets``."""
    holes = unary_union([Point(p).buffer(pocket_r) for p in pockets]) if pockets else None
    pads = []
    for i in range(int(w / 4)):
        for j in range(int(h / 4)):
            c = Point(2 + 4 * i, 2 + 4 * j)
            if holes is None or c.distance(holes) > 0.8:
                pads.append(c.buffer(0.8, 8))
    top = unary_union(pads)
    lines = unary_union([LineString([(0.5, y), (w - 0.5, y)]).buffer(0.2)
                         for y in [1.5 + 3 * k for k in range(int(h / 3))]])
    bottom = lines.difference(holes) if holes is not None else lines
    return box(0, 0, w, h), [('top', top), ('bottom', bottom)]


V17_POCKETS = [(12, 88), (140, 10), (135, 85), (20, 14), (75, 52)]


def test_suggest_inside_automatic_on_crowded_board():
    board, copper = _crowded_board(V17_POCKETS)
    for method, d in (('eye', 'lr'), ('eye', 'tb')):
        reg, warnings = Registration.suggest_inside(board, method, d, SIZE, copper=copper,
                                                    gap=0.25)
        assert len(reg.marks) == 4 and not warnings, (reg, warnings)
        assert reg.validate(board, SIZE, copper=copper, gap=0.25) == [], \
            reg.validate(board, SIZE, copper=copper, gap=0.25)
        assert reg.symmetry(symmetry_tolerance(SIZE)) == []
        # every mark sits in one of the pockets; A and B in the two farthest apart
        for m in reg.marks:
            assert min(math.hypot(m.x - p[0], m.y - p[1]) for p in V17_POCKETS) < 5.0
        assert math.hypot(reg.a.x - reg.b.x, reg.a.y - reg.b.y) > 130


def test_suggest_inside_stops_below_three_marks():
    # solid copper with two small holes: room for one mark in each, two in all
    board = box(0, 0, 150, 100)
    solid = board.buffer(-0.5).difference(Point(12, 88).buffer(1.8)).difference(
        Point(140, 10).buffer(1.8))
    copper = [('top', solid)]
    try:
        Registration.suggest_inside(board, 'eye', 'lr', SIZE, copper=copper, gap=0.25)
    except ValueError as e:
        assert 'at least 3' in str(e) and 'room for only 2 marks' in str(e), str(e)
    else:
        raise AssertionError('expected ValueError')


def test_suggest_inside_too_big_suggests_largest_size():
    board, copper = _crowded_board(V17_POCKETS, pocket_r=3.0)
    big = MarkSize(3.0, 0.6, 1.0)                              # a 3 mm pin: radius 4.6
    try:
        Registration.suggest_inside(board, 'eye', 'lr', big, copper=copper, gap=0.25)
    except ValueError as e:
        msg = str(e)
    else:
        raise AssertionError('expected ValueError')
    assert 'largest size that fits 3 marks' in msg, msg
    nums = [float(v) for v in re.findall(r'drill ([\d.]+) mm, ring ([\d.]+) mm, keep-out ([\d.]+) mm',
                                         msg.split('largest size')[1])[0]]
    reg, _w = Registration.suggest_inside(board, 'eye', 'lr', MarkSize(*nums), copper=copper,
                                          gap=0.25)
    assert len(reg.marks) >= 3                                 # the suggested size does fit


def test_suggest_inside_pin_uses_flip_line():
    board, copper = _crowded_board([(75, 8), (75, 92), (20, 70), (130, 30)])
    reg, _w = Registration.suggest_inside(board, 'pin', 'lr', SIZE, copper=copper, gap=0.25)
    assert abs(reg.a.x - 75) < 1e-9 and abs(reg.b.x - 75) < 1e-9
    assert len(reg.marks) == 4 and reg.validate(board, SIZE, copper=copper, gap=0.25) == []


def test_footprint_outline_blocks_whole_footprint():
    from xtool_core.registration import footprint_nogo
    outline = box(20, 10, 50, 40).exterior.buffer(0.075)       # a silkscreen rectangle
    nogo = footprint_nogo(outline)
    assert nogo.contains(Point(35, 25))                         # inside counts, not just the line
    assert footprint_nogo(None) is None
    board = box(0, 0, 70, 50)
    reg, _w = Registration.suggest_inside(board, 'eye', 'lr', SIZE, nogo=nogo)
    for m in reg.marks:
        assert Point(m).buffer(SIZE.outer).disjoint(nogo), m
    # a mark placed on it by hand is flagged
    man = Registration([(35, 25), (65, 45), (5, 45)], 'eye', 'lr', (35, 25))
    assert any('footprint' in w for w in _warnings(man.validate(board, SIZE, nogo=nogo)))


def test_inside_marks_one_per_quarter_near_the_corners():
    board = box(0, 0, 100, 60)
    reg, _w = Registration.suggest_inside(board, 'eye', 'lr', SIZE)
    a, b, c, d = reg.marks
    edge = SIZE.outer + 1.0                                     # nearest a mark may come
    assert a.x < 50 and a.y < 30 and b.x > 50 and b.y > 30      # A lower-left, B upper-right
    assert c.x < 50 and c.y > 30 and d.x > 50 and d.y < 30      # C upper-left, D lower-right
    for m, (cx, cy) in zip((a, b, c), ((0, 0), (100, 60), (0, 60))):
        assert math.hypot(m.x - cx, m.y - cy) < edge * math.sqrt(2) + 0.2, m   # in its corner
    assert reg.symmetry(symmetry_tolerance(SIZE)) == []          # D moved just enough
    sp = reg.min_spacing()
    assert sp[0] >= 30 and not any('apart' in w for w in _warnings(reg.validate(board, SIZE)))


def test_close_marks_warn_with_smallest_spacing():
    reg = Registration([(5, 5), (65, 45), (12, 9)], 'eye', 'lr', (35, 25))
    w = [m for m in _warnings(reg.validate(BOARD, SIZE)) if 'apart' in m]
    # 70 x 50 board: shorter side 50 mm -> 42 % of it = 20.8 mm
    assert w and 'A and C' in w[0] and '8.1 mm' in w[0] and '20.8 mm' in w[0], w
    assert abs(reg.min_spacing()[0] - math.hypot(7, 4)) < 1e-9


def test_spacing_rule_relaxed_on_small_boards():
    from xtool_core.registration import min_mark_spread
    assert min_mark_spread(100) == (50.0, 0.5)               # big board: half the side
    assert min_mark_spread(60) == (30.0, 0.5)
    assert min_mark_spread(30) == (7.5, 0.25)                # small board: a quarter
    assert min_mark_spread(20) == (5.0, 0.25)
    want, frac = min_mark_spread(36.5)
    assert 10.5 < want < 11.2 and 0.25 < frac < 0.5
    # the M2-Tests v3 case: a 38.6 x 36.5 mm board, closest marks 13.9 mm apart -> no warning
    small = box(0, 0, 38.6, 36.5)
    reg = Registration([(36.72 - 16.44, 2.22), (16.05 - 14, 34.38), (36.72 - 2.5, 34.38),
                        (35.8 - 2.5, 20.47)], 'eye', 'lr', (19.3, 18.25))
    assert reg.min_spacing()[0] > 13.5
    assert not any('apart' in w for w in _warnings(reg.validate(small, SIZE)))
    # two marks squeezed together still warn
    tight = Registration([(5, 5), (33, 31), (9, 6)], 'eye', 'lr', (19.3, 18.25))
    assert any('apart' in w for w in _warnings(tight.validate(small, SIZE)))


# ------------------------------------------------------------------ alignment through the SVGs
_FLASH = {'solid': Point(30, 25).buffer(0.8), 'follow': Point(30, 25)}
_LS = LineString([(30, 25), (45, 30)])
_COPPER = {'10': {'type': 'C', 'geometry': [_FLASH]},
           '11': {'type': 'C', 'geometry': [{'solid': _LS.buffer(0.15), 'follow': _LS}]}}


def _mark_centres(svg, frame):
    """Board coordinates of the mark centres drawn in an SVG (the hole discs)."""
    minx, miny, maxx, maxy = frame
    root = ET.fromstring(svg)
    out = []
    for g in root.iter('{http://www.w3.org/2000/svg}g'):
        if g.get('id') != 'op-mark-ring':
            continue
        for sub in g[0].get('d').split('M')[1:]:
            nums = [float(v) for v in re.findall(r'-?\d+(?:\.\d+)?', sub)]
            xs, ys = nums[0::2], nums[1::2]
            if max(xs) - min(xs) > SIZE.drill + 0.01:              # keep-out circles
                continue
            out.append(((min(xs) + max(xs)) / 2 + minx, maxy - (min(ys) + max(ys)) / 2))
    return out


def _matches(p, q, tol=0.05):
    return len(p) == len(q) and all(min(math.hypot(a[0] - b[0], a[1] - b[1]) for b in q) <= tol
                                    for a in p)


def _check_alignment(inp, reg, s):
    r = build_job(inp, s, reg, 'v')
    top = _mark_centres(r.files['demo_F_Cu_laser.svg'], r.stats['top_frame'])
    bot = _mark_centres(r.files['demo_B_Cu_laser.svg'], r.stats['bottom_frame'])
    assert len(top) == len(reg.marks) and len(bot) == len(reg.marks), (top, bot)
    bb = inp.outline.bounds
    cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
    if reg.direction == 'lr':
        back = [(2 * cx - x, y) for x, y in bot]
    else:
        back = [(x, 2 * cy - y) for x, y in bot]
    assert _matches(top, back), (top, back)                   # flipped right: all line up
    turned = [(2 * cx - x, 2 * cy - y) for x, y in bot]       # board turned 180 instead
    assert not _matches(top, turned), (top, turned)
    return r


def test_alignment_outside_placement_small_board():
    outline = box(0, 0, 12, 9)
    pad = {'10': {'type': 'C', 'geometry': [
        {'solid': Point(6, 4.5).buffer(0.8), 'follow': Point(6, 4.5)}]}}
    inp = BoardInput(name='demo', top_copper=pad, bottom_copper=pad, outline=outline.exterior)
    s = XToolSettings(mark_place='outside')
    for d in ('lr', 'tb'):
        reg = Registration.suggest(outline.bounds, s.margin, 'eye', d, SIZE)
        r = _check_alignment(inp, reg, s)
        t = r.files['demo_job.txt']
        assert 'Placement: outside the board outline' in t and 'Mark D' in t


def test_alignment_inside_automatic_crowded_board():
    board, copper = _crowded_board(V17_POCKETS)
    tools = {}
    for i, (side, g) in enumerate(copper):
        tools[side] = {'R%d' % i: {'type': 'C', 'geometry': [{'solid': p, 'follow': p.exterior}
                                                              for p in getattr(g, 'geoms', [g])]}}
    inp = BoardInput(name='demo', top_copper=tools['top'], bottom_copper=tools['bottom'],
                     outline=board.exterior)
    s = XToolSettings(mark_place='inside')
    reg, _w = Registration.suggest_inside(board, 'eye', 'lr', SIZE, copper=copper, gap=s.gap)
    r = _check_alignment(inp, reg, s)
    t = r.files['demo_job.txt']
    assert 'Placement: inside the board, automatic' in t
    assert 'drill 0.8 mm, copper ring 0.3 mm (1.4 mm across), keep-out 0.5 mm' in t
    assert t.count('Mark A:') == 2 and t.count('Mark D:') == 2            # top and bottom


def test_alignment_inside_manual_four_positions():
    inp = BoardInput(name='demo', top_copper=_COPPER, bottom_copper=_COPPER,
                     outline=BOARD.exterior)
    s = XToolSettings(mark_place='manual')
    for d in ('lr', 'tb'):
        reg = Registration([(4, 4), (66, 46), (6, 44), (64, 18)], 'eye', d)
        r = _check_alignment(inp, reg, s)
        assert not r.warnings, r.warnings
    # a symmetric manual pattern exports, with a warning
    sym = Registration([(4, 4), (66, 46), (4, 46), (66, 4)], 'eye', 'lr')
    assert any('lopsided' in w for w in build_job(inp, s, sym, 'v').warnings)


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
