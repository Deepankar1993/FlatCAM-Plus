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

# four lopsided marks inside the 70 x 50 board; flip line x = 35 (the outline centre)
REG = Registration([(5, 5), (65, 45), (5, 45), (65, 20)], 'eye', 'lr')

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
    assert set(r.files) == {'demo_F_Cu_laser.svg', 'demo_job.txt', 'demo_laser_sheet.pdf'}


def test_double_sided_bottom_is_mirrored_with_marks():
    r = build_job(INPUT_DOUBLE, XToolSettings(), REG, 'v')
    assert 'demo_B_Cu_laser.svg' in r.files
    assert svg_has_mark_at(r.files['demo_B_Cu_laser.svg'], board_xy=(65, 5),
                           frame=r.stats['bottom_frame'])
    assert svg_has_mark_at(r.files['demo_F_Cu_laser.svg'], board_xy=(5, 5),
                           frame=r.stats['top_frame'])


def test_every_svg_has_mark_and_outline_layers():
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    n_svg = 0
    for n, c in r.files.items():
        if n.endswith('.svg'):
            n_svg += 1
            assert 'id="op-mark-ring"' in c and 'id="op-outline"' in c
            assert 'op-mark-cross' not in c and '#FFFF00' not in c        # rings only
    assert n_svg == 4


def test_legend_has_no_copper_layers():
    c = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v').files['demo_F_Silkscreen_legend.svg']
    assert 'id="op-legend"' in c and 'op-pad' not in c and 'op-trace' not in c


def test_top_svgs_share_frame():
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    vb = lambda n: ET.fromstring(r.files[n]).get('viewBox')
    assert vb('demo_F_Cu_laser.svg') == vb('demo_F_Silkscreen_legend.svg')
    assert vb('demo_B_Cu_laser.svg') == vb('demo_B_Silkscreen_legend.svg')


def test_svg_frame_is_board_outline():
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    assert r.stats['top_frame'] == (0, 0, 70, 50) and r.stats['bottom_frame'] == (0, 0, 70, 50)
    for n, c in r.files.items():
        if n.endswith('.svg'):
            root = ET.fromstring(c)
            assert root.get('viewBox') == '0 0 70.0000 50.0000', n
            assert root.get('width') == '70.0000mm' and root.get('height') == '50.0000mm', n


def test_files_named_by_kicad_layer_with_mirror_state_in_notes():
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    assert set(r.files) == {'demo_F_Cu_laser.svg', 'demo_B_Cu_laser.svg', 'demo_job.txt',
                            'demo_F_Silkscreen_legend.svg', 'demo_B_Silkscreen_legend.svg',
                            'demo_laser_sheet.pdf'}
    t = r.files['demo_job.txt']
    assert 'demo_F_Cu_laser.svg: layer F_Cu, not mirrored' in t
    assert 'demo_B_Cu_laser.svg: layer B_Cu, MIRRORED' in t
    assert 'demo_F_Silkscreen_legend.svg: layer F_Silkscreen, not mirrored' in t
    assert 'demo_B_Silkscreen_legend.svg: layer B_Silkscreen, MIRRORED' in t


def test_notes_laser_settings_and_colours():
    t = build_job(INPUT_TOP_ONLY, XToolSettings(), REG, 'v').files['demo_job.txt']
    assert '____' not in t and '#FFFF00' not in t and 'crosshair' not in t.lower()
    assert 'Engrave (fill): speed 600 mm/s, power 90 %' in t
    assert 'Score (line): speed 300 mm/s, power 85-90 %' in t
    assert 'legend -> Print with the inkjet module' in t
    assert 'Minimum power: test 40 / 50 / 60 %' in t and 'corner' in t
    assert 'outline -> ignore' in t and 'cut guide' in t
    assert 'Kerf offset: 0.02 mm' in t
    assert 'layers (#00FF00, #FF00FF)' in build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(),
                                                    REG, 'v').files['demo_job.txt']
    s = XToolSettings(engrave_speed=500, engrave_power=80, score_speed=400, score_power_min=88,
                      score_power_max=88)
    t = build_job(INPUT_TOP_ONLY, s, REG, 'v').files['demo_job.txt']
    assert 'speed 500 mm/s, power 80 %' in t and 'speed 400 mm/s, power 88 %' in t


def test_laser_sheet_pdf():
    import zlib
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    pdf = r.files['demo_laser_sheet.pdf']
    assert isinstance(pdf, bytes) and pdf.startswith(b'%PDF-1.4') and pdf.rstrip().endswith(b'%%EOF')
    # the cross-reference table points at every object
    xref = int(pdf.rsplit(b'startxref', 1)[1].split()[0])
    assert pdf[xref:xref + 4] == b'xref'
    text = b''.join(zlib.decompress(s.split(b'stream\n', 1)[1].rsplit(b'\nendstream', 1)[0])
                    for s in pdf.split(b' obj\n')[1:] if b'/FlateDecode' in s[:80])
    for needle in (b'demo - xTool M2 laser sheet', b'Score \\(line\\)', b'300 mm/s',
                   b'600 mm/s', b'Print \\(inkjet', b'#FF8000', b'G-code \\(from A\\)', b'Order of work',
                   b'demo_B_Cu_laser.svg', b'already mirrored'):
        assert needle in text, needle
    assert 'demo_laser_sheet.pdf' in job_files_for('demo', True, True, True)
    # an older, too fast score speed is flagged
    assert any('300 mm/s' in w for w in build_job(INPUT_TOP_ONLY, XToolSettings(score_speed=590),
                                                   REG, 'v').warnings)


def svg_has_circle_near(svg, x_svg, op='op-mask-open', r=0.9, tol=0.02):
    """True when ``op`` has a closed path whose x extent is x_svg +- r."""
    root = ET.fromstring(svg)
    for g in root.iter('{http://www.w3.org/2000/svg}g'):
        if g.get('id') != op:
            continue
        for p in g.iter('{http://www.w3.org/2000/svg}path'):
            for sub in p.get('d').split('M')[1:]:
                xs = [float(pair.split()[0]) for pair in sub.rstrip('Z').split('L')]
                if abs(min(xs) - (x_svg - r)) < tol and abs(max(xs) - (x_svg + r)) < tol:
                    return True
    return False


def test_mask_removal_svgs_engrave_pad_openings():
    pad = Point(10, 10).buffer(0.9)
    smd = box(40, 30, 42, 31)
    r = build_job(_inp(top_mask=pad.union(smd), top_paste=smd, bottom_mask=pad),
                  XToolSettings(), REG, 'v')
    for name in ('demo_F_Mask_mask_removal.svg', 'demo_F_Paste_mask_removal.svg',
                 'demo_B_Mask_mask_removal.svg'):
        root = ET.fromstring(r.files[name])
        g = [e for e in root.iter('{http://www.w3.org/2000/svg}g') if e.get('id') == 'op-mask-open']
        assert g and g[0].get('fill') == '#FF8000', name
        assert 'op-mark-ring' in r.files[name], name                    # aligned on the marks
    assert 'demo_B_Paste_mask_removal.svg' not in r.files               # no geometry, no file
    notes = r.files['demo_job.txt']
    assert 'demo_B_Mask_mask_removal.svg: layer B_Mask, MIRRORED' in notes
    assert 'demo_F_Paste_mask_removal.svg: layer F_Paste, not mirrored' in notes
    assert 'Solder mask' in notes and '#FF8000' in notes
    # the bottom mask file is mirrored about the flip line (x = 35): pad x = 10 -> x = 60
    assert r.stats['bottom_frame'] is not None
    assert svg_has_circle_near(r.files['demo_B_Mask_mask_removal.svg'], 60 - r.stats['bottom_frame'][0])
    exp = job_files_for('demo', False, False, False,
                        mask_layers=('top_mask', 'top_paste', 'bottom_mask'))
    assert {'demo_F_Mask_mask_removal.svg', 'demo_F_Paste_mask_removal.svg',
            'demo_B_Mask_mask_removal.svg'} <= exp
    assert set(r.files) - {'demo_job.txt'} <= exp


def test_drill_centre_dots_svg():
    r = build_job(_inp(drills=[(0.8, [Mark(20, 30), Mark(25, 30)]), (0.5, [Mark(40, 40)])]),
                  XToolSettings(), REG, 'v')
    svg = r.files['demo_Drill_centres.svg']
    root = ET.fromstring(svg)
    g = [e for e in root.iter('{http://www.w3.org/2000/svg}g') if e.get('id') == 'op-drill-centre']
    assert g and g[0].get('fill') == '#8000FF'
    d = g[0].find('{http://www.w3.org/2000/svg}path').get('d')
    assert d.count('M') == 3                                    # one dot per hole
    frame = r.stats['top_frame']
    # 0.4 mm dot on the 0.8 mm holes, 0.25 mm (half the hole) on the 0.5 mm hole
    assert svg_has_circle_near(svg, 20 - frame[0], op='op-drill-centre', r=0.2)
    assert svg_has_circle_near(svg, 40 - frame[0], op='op-drill-centre', r=0.125)
    assert 'op-mark-ring' in svg
    assert 'Drill guides' in r.files['demo_job.txt']
    assert 'demo_Drill_centres.svg' in job_files_for('demo', False, False, False, has_drills=True)
    assert 'demo_Drill_centres.svg' not in build_job(INPUT_TOP_ONLY, XToolSettings(), REG, 'v').files


def test_edge_band_from_pour_to_outline():
    from shapely.geometry import Polygon
    pour = box(0.5, 0.5, 69.5, 49.5).difference(box(8, 7, 52, 13))      # ground fill
    for c in ((5, 5), (65, 45)):                                       # mark keep-outs
        pour = pour.difference(Point(c).buffer(3.0875 + 0.3, 32))
    tools = dict(COPPER)
    tools['R'] = {'type': 'REG', 'geometry': [{'solid': pour, 'follow': pour.exterior}]}
    r = build_job(_inp(top_copper=tools, bottom_copper=tools), XToolSettings(), REG, 'v')
    for name in ('demo_F_Cu_laser.svg', 'demo_B_Cu_laser.svg'):
        root = ET.fromstring(r.files[name])
        g = [e for e in root.iter('{http://www.w3.org/2000/svg}g') if e.get('id') == 'op-edge-band']
        assert g and g[0].get('fill') == '#FF0000', name
    assert r.stats['top']['edge_band'] and 'Top yes, Bottom yes' in r.files['demo_job.txt']
    # no pour: no band
    r = build_job(INPUT_TOP_ONLY, XToolSettings(), REG, 'v')
    assert 'op-edge-band' not in r.files['demo_F_Cu_laser.svg']
    assert 'Top no (no copper pour)' in r.files['demo_job.txt']


def test_svg_paths_have_no_repeated_points():
    r = build_job(INPUT_DOUBLE_WITH_LEGENDS, XToolSettings(), REG, 'v')
    for n, c in r.files.items():
        if not n.endswith('.svg'):
            continue
        for e in ET.fromstring(c).iter('{http://www.w3.org/2000/svg}path'):
            for sub in e.get('d').split('M')[1:]:
                pts = [q for q in sub.replace('Z', '').split('L') if q]
                assert all(a != b for a, b in zip(pts, pts[1:])), n


def test_score_lines_kept_apart():
    from xtool_core.isolation import MIN_SCORE_SPACING, classify_copper
    from xtool_core.job import simplified_lines
    # two traces 0.3 mm apart: their isolation lines meet in the gap
    a, b = LineString([(0, 0), (10, 0)]), LineString([(0, 0.7), (10, 0.7)])
    tools = {'11': {'type': 'C', 'geometry': [{'solid': a.buffer(0.2), 'follow': a},
                                              {'solid': b.buffer(0.2), 'follow': b}]}}
    lines = list(simplified_lines(classify_copper(tools), XToolSettings()).geoms)
    assert lines
    for i, g in enumerate(lines):
        for h in lines[i + 1:]:
            assert g.distance(h) >= MIN_SCORE_SPACING - 1e-9


def test_job_notes_content():
    t = build_job(INPUT_DOUBLE, XToolSettings(), REG, 'v').files['demo_job.txt']
    for s in ('Drill marks only', 'Flip', 'Etch', 'flip back to top up', 'ringed',
              'merged into the copper and scored', 'switch off', '#FF00FF', 'Mark B', '6 trace lines'):
        assert s.lower() in t.lower(), s


def test_alignment_preamble():
    p = alignment_preamble(REG)
    assert p.count('M0') == 4 and 'X60.0000 Y40.0000' in p and '{SAFE_Z}' in p
    assert 'mark D' in p and 'X60.0000 Y15.0000' in p


def test_empty_copper_rejected():
    with pytest_raises(ValueError):
        build_job(INPUT_EMPTY, XToolSettings(), REG, 'v')


def test_build_job_without_outline():
    reg = Registration([(-3, -3), (73, 53)], 'eye', 'lr')   # no outline: marks outside are fine
    r = build_job(INPUT_NO_OUTLINE, XToolSettings(), reg, 'v')
    e = 0.4 + 0.3 + 0.5                                       # frame = copper bounds + marks
    assert r.stats['top_frame'] == (-3 - e, -3 - e, 73 + e, 53 + e), r.stats['top_frame']
    assert 'id="op-outline"' not in r.files['demo_F_Cu_laser.svg']
    assert 'op-mark-ring' in r.files['demo_F_Cu_laser.svg']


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
    assert stale_files(['demo_B_Cu_laser.svg', 'demo_F_Cu_laser.svg', 'other.txt'],
                       'demo', exp) == ['demo_B_Cu_laser.svg']
    # files named the old way (before the KiCad layer names) are stale too
    assert stale_files(['demo_top_laser.svg', 'demo_bottom_legend.svg'], 'demo', exp) == \
        ['demo_top_laser.svg', 'demo_bottom_legend.svg']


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
    assert 'demo_B_Silkscreen_legend.svg' in r.files and 'demo_B_Cu_laser.svg' not in r.files
    t = r.files['demo_job.txt']
    assert 'Bottom files (mirrored positions)' in t and 'mirrored board (65.0000, 5.0000)' in t
    assert 'Laser bottom' not in t


def test_bottom_table_column_label():
    t = build_job(INPUT_DOUBLE, XToolSettings(), REG, 'v').files['demo_job.txt']
    assert 'mirrored board (65.0000, 5.0000)' in t


def test_bottom_marks_all_modes():
    # the bottom side is mirrored about the outline centre (35, 25) on the flip axis
    cases = [('eye', 'lr', [(5, 5), (65, 45), (5, 45), (65, 20)]),
             ('eye', 'tb', [(5, 5), (65, 45), (5, 45), (65, 20)]),
             ('pin', 'lr', [(35, 5), (35, 45), (5, 45), (65, 20)]),
             ('pin', 'tb', [(5, 25), (65, 25), (25, 46), (50, 4)])]
    for method, d, pts in cases:
        reg = Registration(pts, method, d)
        r = build_job(INPUT_DOUBLE, XToolSettings(), reg, 'v')
        assert not [w for w in r.warnings if 'Mark' in w or 'mark' in w], (method, d, r.warnings)
        for m in pts:
            exp = (70 - m[0], m[1]) if d == 'lr' else (m[0], 50 - m[1])
            assert svg_has_mark_at(r.files['demo_B_Cu_laser.svg'], exp,
                                   r.stats['bottom_frame']), (method, d, m)


def test_empty_bottom_copper_rejected():
    with pytest_raises(ValueError):
        build_job(_inp(bottom_copper={}), XToolSettings(), REG, 'v')
    empty_ap = {'10': {'type': 'C', 'geometry': [{'solid': Point(5, 5).buffer(0.5).difference(
        Point(5, 5).buffer(0.6)), 'follow': Point(5, 5)}]}}
    with pytest_raises(ValueError):
        build_job(_inp(bottom_copper=empty_ap), XToolSettings(), REG, 'v')


def test_mark_outside_or_on_board_edge_rejected():
    for reg in (Registration([(-3, -3), (73, 53), (5, 45)], 'eye', 'lr'),   # outside, inside placement
                Registration([(2, 2), (65, 45), (5, 45)], 'eye', 'lr')):    # keep-out within 1 mm of the edge
        with pytest_raises(ValueError):
            build_job(INPUT_TOP_ONLY, XToolSettings(), reg, 'v')
    build_job(INPUT_TOP_ONLY, XToolSettings(mark_dia=0.4, mark_ring=0.2, mark_keepout=0.2),
              Registration([(2, 2), (65, 45), (5, 45)], 'eye', 'lr'), 'v')    # small mark fits


def _raises(inp, reg, needle):
    try:
        build_job(inp, XToolSettings(), reg, 'v')
    except ValueError as e:
        assert needle in str(e), str(e)
        return
    raise AssertionError('expected ValueError containing %r' % needle)


def test_mark_near_copper_is_error():
    pad = {'solid': Point(5, 6.6).buffer(0.8), 'follow': Point(5, 6.6)}
    near = {'10': {'type': 'C', 'geometry': [pad]}}
    reg = REG                         # pad edge 0.8 mm from mark A: mark 1.2 + gap 0.25 = 1.45
    _raises(_inp(top_copper=COPPER, bottom_copper=near), reg,
            'Mark A: its keep-out (plus the 0.25 mm isolation gap) is not clear of the bottom copper')
    assert not any('copper' in m for m in build_job(INPUT_TOP_ONLY, XToolSettings(), REG, 'v').warnings)


def test_no_crosshair_keepout():
    ls = LineString([(20, 8.5), (50, 8.5)])
    trace = {'10': {'type': 'C', 'geometry': [{'solid': ls.buffer(0.15), 'follow': ls}]}}
    reg = Registration([(35, 5), (35, 45), (5, 45), (65, 20)], 'pin', 'lr')
    r = build_job(_inp(top_copper=trace), XToolSettings(), reg, 'v')
    assert not r.warnings, r.warnings


def test_inside_marks_in_free_space_export():
    # COPPER spans x 9.2..50.15, y 9.2..10.8 on a 70 x 50 board: corners (5, 40) / (65, 45) are free
    reg = Registration([(5, 40), (65, 45), (5, 5), (65, 20)], 'eye', 'lr')
    res = build_job(INPUT_DOUBLE, XToolSettings(), reg, 'v')
    assert not any('Mark' in m for m in res.warnings), res.warnings
    assert 'demo_F_Cu_laser.svg' in res.files


def test_inside_mark_on_drill_is_error():
    reg = Registration([(5, 40), (65, 45), (5, 5), (65, 20)], 'eye', 'lr')
    _raises(_inp(drills=[(0.8, [Mark(5, 41.5)])]), reg, 'Mark A: its keep-out overlaps a drill hole')


def test_inside_mark_on_copper_is_error():
    reg = Registration([(30, 10), (65, 45), (5, 45)], 'eye', 'lr')       # right on the trace
    _raises(INPUT_TOP_ONLY, reg, 'Mark A: its keep-out (plus the 0.25 mm isolation gap) is not '
                                 'clear of the top copper')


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
    reg = Registration([(-3, -3), (73, 53)], 'eye', 'lr')
    t = build_job(INPUT_NO_OUTLINE, XToolSettings(), reg, 'v').files['demo_job.txt']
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
