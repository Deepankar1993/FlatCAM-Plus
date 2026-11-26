"""Headless unit tests for appPlugins/xtool_core/job.py.

    python tests/test_xtool_job.py
"""
import os
import re
import sys
import xml.etree.ElementTree as ET
from contextlib import contextmanager

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from shapely.geometry import Point, LineString, box

from xtool_core import XToolSettings, Registration, Mark
from xtool_core.job import (BoardInput, build_job, alignment_preamble, sanitise_name,
                            job_files_for, stale_files, board_bounds)

REG = Registration((-3, -3), (73, 53), 'eye', 'lr')

_FLASH = {'solid': Point(10, 10).buffer(0.8), 'follow': Point(10, 10)}
_LS = LineString([(15, 10), (50, 10)])
_TRACE = {'solid': _LS.buffer(0.15), 'follow': _LS}
COPPER = {'10': {'type': 'C', 'geometry': [_FLASH]}, '11': {'type': 'C', 'geometry': [_TRACE]}}
OUTLINE = box(0, 0, 70, 50).exterior
LEGEND = box(20, 20, 30, 22)


def _inp(**kw):
    d = dict(name='demo', top_copper=COPPER, bottom_copper=None, top_legend=None,
             bottom_legend=None, outline=OUTLINE, drills=[])
    d.update(kw)
    return BoardInput(**d)


INPUT_TOP_ONLY = _inp()
INPUT_DOUBLE = _inp(bottom_copper=COPPER)
INPUT_DOUBLE_WITH_LEGENDS = _inp(bottom_copper=COPPER, top_legend=LEGEND, bottom_legend=LEGEND)
INPUT_EMPTY = _inp(top_copper={}, outline=None)
INPUT_NO_OUTLINE = _inp(outline=None)
INPUT_DRILL_OUTSIDE = _inp(drills=[(0.8, [Mark(100, 100)])])


@contextmanager
def pytest_raises(exc):
    try:
        yield
    except exc:
        return
    raise AssertionError('did not raise %s' % exc.__name__)


def svg_has_mark_at(svg, board_xy, frame, tol=0.01):
    minx, miny, maxx, maxy = frame
    ex, ey = board_xy[0] - minx, maxy - board_xy[1]
    root = ET.fromstring(svg)
    for g in root.iter('{http://www.w3.org/2000/svg}g'):
        if g.get('id') != 'op-mark-ring':
            continue
        d = g[0].get('d')
        for sub in d.split('M')[1:]:
            nums = [float(v) for v in re.findall(r'-?\d+\.\d+', sub)]
            xs, ys = nums[0::2], nums[1::2]
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            if abs(cx - ex) < tol and abs(cy - ey) < tol:
                return True
    return False


def test_single_sided_file_set():
    r = build_job(INPUT_TOP_ONLY, XToolSettings(), REG, '8.998.13')
    assert set(r.files) == {'demo_top_laser.svg', 'demo_job.txt'}


def test_double_sided_bottom_is_mirrored_with_marks():
    r = build_job(INPUT_DOUBLE, XToolSettings(), REG, 'v')
    assert 'demo_bottom_laser.svg' in r.files
    assert svg_has_mark_at(r.files['demo_bottom_laser.svg'], board_xy=(73, -3),
                           frame=r.stats['bottom_frame'])
    assert svg_has_mark_at(r.files['demo_top_laser.svg'], board_xy=(-3, -3),
                           frame=r.stats['top_frame'])


def test_every_svg_has_mark_and_outline_layers():
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    n_svg = 0
    for n, c in r.files.items():
        if n.endswith('.svg'):
            n_svg += 1
            assert 'id="op-mark-ring"' in c and 'id="op-mark-cross"' in c and 'id="op-outline"' in c
    assert n_svg == 4


def test_legend_has_no_copper_layers():
    c = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v').files['demo_top_legend.svg']
    assert 'id="op-legend"' in c and 'op-pad' not in c and 'op-trace' not in c


def test_top_svgs_share_frame():
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    vb = lambda n: ET.fromstring(r.files[n]).get('viewBox')
    assert vb('demo_top_laser.svg') == vb('demo_top_legend.svg')
    assert vb('demo_bottom_laser.svg') == vb('demo_bottom_legend.svg')


def test_job_notes_content():
    t = build_job(INPUT_DOUBLE, XToolSettings(), REG, 'v').files['demo_job.txt']
    for s in ('Drill marks only', 'Flip', 'Etch', 'flip back to top up', 'ringed',
              'scored instead of ringed', 'switch off', '#FF00FF', 'Mark B', '6 trace lines'):
        assert s.lower() in t.lower(), s


def test_alignment_preamble():
    p = alignment_preamble(REG)
    assert p.count('M0') == 2 and 'X76.0000 Y56.0000' in p and '{SAFE_Z}' in p


def test_empty_copper_rejected():
    with pytest_raises(ValueError):
        build_job(INPUT_EMPTY, XToolSettings(), REG, 'v')


def test_build_job_without_outline():
    r = build_job(INPUT_NO_OUTLINE, XToolSettings(), REG, 'v')
    assert 'id="op-outline"' not in r.files['demo_top_laser.svg']
    assert 'op-mark-ring' in r.files['demo_top_laser.svg']


def test_drill_outside_outline_warns():
    assert any('outside' in w for w in
               build_job(INPUT_DRILL_OUTSIDE, XToolSettings(), REG, 'v').warnings)


def test_board_name_sanitised():
    assert sanitise_name('My Board: v2/rev') == 'My_Board__v2_rev'
    assert sanitise_name('::') == '__' and sanitise_name('') == 'board'


def test_board_name_never_dot_or_hidden():
    assert sanitise_name('.') == 'board' and sanitise_name('..') == 'board'
    assert sanitise_name('...') == 'board'
    assert sanitise_name('.hidden') == 'hidden'
    assert sanitise_name('a.b') == 'a.b'


def test_stale_files_listed_for_removal():
    exp = job_files_for('demo', double_sided=False, has_top_legend=False, has_bottom_legend=False)
    assert stale_files(['demo_bottom_laser.svg', 'demo_top_laser.svg', 'other.txt'],
                       'demo', exp) == ['demo_bottom_laser.svg']


def test_stats_per_side_counts_and_bounds():
    r = build_job(INPUT_DOUBLE, XToolSettings(), REG, 'v')
    assert r.stats['top']['n_flash_pads'] == 1 and r.stats['bottom']['n_flash_pads'] == 1
    assert board_bounds(INPUT_TOP_ONLY) == (0, 0, 70, 50)
    assert 'bottom' not in build_job(INPUT_TOP_ONLY, XToolSettings(), REG, 'v').stats


def test_empty_copper_with_outline_rejected():
    with pytest_raises(ValueError):
        build_job(_inp(top_copper={}), XToolSettings(), REG, 'v')


def test_bottom_legend_single_sided_documents_bottom_marks():
    r = build_job(_inp(bottom_legend=LEGEND), XToolSettings(), REG, 'v')
    assert 'demo_bottom_legend.svg' in r.files and 'demo_bottom_laser.svg' not in r.files
    t = r.files['demo_job.txt']
    assert 'Bottom legend file' in t and 'mirrored board (73.0000, -3.0000)' in t
    assert 'Laser bottom' not in t


def test_bottom_table_column_label():
    t = build_job(INPUT_DOUBLE, XToolSettings(), REG, 'v').files['demo_job.txt']
    assert 'mirrored board (73.0000, -3.0000)' in t


def test_bottom_marks_all_modes():
    cases = [('eye', 'lr', (-3, -3), (73, 53)), ('eye', 'tb', (-3, -3), (73, 53)),
             ('pin', 'lr', (35, -3), (35, 53)), ('pin', 'tb', (-3, 25), (73, 25))]
    for method, d, a, b in cases:
        reg = Registration(a, b, method, d)
        r = build_job(INPUT_DOUBLE, XToolSettings(), reg, 'v')
        for m in (a, b):
            if d == 'lr':
                v = a[0] if method == 'pin' else (a[0] + b[0]) / 2.0
                exp = (2 * v - m[0], m[1])
            else:
                v = a[1] if method == 'pin' else (a[1] + b[1]) / 2.0
                exp = (m[0], 2 * v - m[1])
            assert svg_has_mark_at(r.files['demo_bottom_laser.svg'], exp,
                                   r.stats['bottom_frame']), (method, d, m)


def test_empty_bottom_copper_rejected():
    with pytest_raises(ValueError):
        build_job(_inp(bottom_copper={}), XToolSettings(), REG, 'v')
    empty_ap = {'10': {'type': 'C', 'geometry': [{'solid': Point(5, 5).buffer(0.5).difference(
        Point(5, 5).buffer(0.6)), 'follow': Point(5, 5)}]}}
    with pytest_raises(ValueError):
        build_job(_inp(bottom_copper=empty_ap), XToolSettings(), REG, 'v')


def test_mark_disc_over_board_rejected():
    reg = Registration((-1, -1), (73, 53), 'eye', 'lr')      # centre outside, 3.175 disc is not
    with pytest_raises(ValueError):
        build_job(INPUT_TOP_ONLY, XToolSettings(), reg, 'v')
    build_job(INPUT_TOP_ONLY, XToolSettings(mark_dia=0.8), reg, 'v')   # small disc is fine


def test_mark_near_copper_warns():
    pad = {'solid': Point(0.5, 0.5).buffer(0.8), 'follow': Point(0.5, 0.5)}
    near = {'10': {'type': 'C', 'geometry': [pad]}}
    reg = Registration((-1.5, -1.5), (73, 53), 'eye', 'lr')  # disc clears the board, +1 mm does not
    w = build_job(_inp(top_copper=COPPER, bottom_copper=near), XToolSettings(), reg, 'v').warnings
    assert any('Mark A' in m and 'bottom copper' in m for m in w), w
    assert not any('top copper' in m for m in w), w
    assert not any('copper' in m for m in build_job(INPUT_TOP_ONLY, XToolSettings(), REG, 'v').warnings)


def test_mark_crosshair_over_copper_warns():
    ls = LineString([(20, 0.5), (50, 0.5)])
    trace = {'10': {'type': 'C', 'geometry': [{'solid': ls.buffer(0.15), 'follow': ls}]}}
    reg = Registration((35, -3), (35, 53), 'pin', 'lr')       # vertical arm reaches y = 1.5875
    w = build_job(_inp(top_copper=trace), XToolSettings(), reg, 'v').warnings
    assert any('crosshair of mark A crosses the top copper' in m for m in w), w
    assert any('crosshair of mark A crosses the board' in m for m in w), w


def test_simplified_isolation_within_tolerance():
    from xtool_core.isolation import classify_copper, pad_rings, trace_lines
    from xtool_core.job import simplified_rings, simplified_lines, SIMPLIFY_TOL
    geoms = []
    for i in range(6):
        c = Point(5 + 4 * i, 5)
        geoms.append({'solid': c.buffer(0.9), 'follow': c})
    ls = LineString([(5, 5), (13, 9), (25, 9), (25, 5)])
    tools = {'10': {'type': 'C', 'geometry': geoms},
             '11': {'type': 'C', 'geometry': [{'solid': ls.buffer(0.2), 'follow': ls}]}}
    parts = classify_copper(tools)
    s = XToolSettings()
    raw_r, simp_r = pad_rings(parts, s), simplified_rings(parts, s)
    raw_l, simp_l = trace_lines(parts, s), simplified_lines(parts, s)
    assert raw_r.hausdorff_distance(simp_r) <= SIMPLIFY_TOL + 1e-9
    assert raw_l.hausdorff_distance(simp_l) <= SIMPLIFY_TOL + 1e-9
    n = lambda g: sum(len(p.exterior.coords) + sum(len(i.coords) for i in p.interiors)
                      for p in getattr(g, 'geoms', [g])) if g.geom_type.endswith('Polygon') else         sum(len(x.coords) for x in getattr(g, 'geoms', [g]))
    assert n(simp_r) < n(raw_r) and n(simp_l) < n(raw_l), (n(simp_r), n(raw_r), n(simp_l), n(raw_l))
    # the rings still do not cut into copper (at most a sliver of the tolerance width)
    assert simp_r.intersection(parts.copper).area < 1e-3, simp_r.intersection(parts.copper).area
    assert simp_r.is_valid


def test_job_notes_without_outline():
    t = build_job(INPUT_NO_OUTLINE, XToolSettings(), REG, 'v').files['demo_job.txt']
    assert 'outline G-code was not generated' in t and 'CNC demo_outline.nc' not in t
    t = build_job(INPUT_TOP_ONLY, XToolSettings(), REG, 'v').files['demo_job.txt']
    assert 'CNC demo_outline.nc' in t and 'mark-A coordinates' in t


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
