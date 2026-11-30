"""Headless unit tests for xtool_core marks, SVG writer, stroke font."""
import math
import os
import sys
import xml.etree.ElementTree as ET

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from shapely.geometry import box, LineString, Point

from xtool_core import (Mark, SvgOp, write_svg, mark_ring, mark_burn, mark_cross, mark_extent,
                        text_to_polygons, COL_OUTLINE, COL_TRACE, COL_PAD,
                        COL_MARK_RING, COL_LABEL)

FRAME = (-5, -5, 75, 55)
SAMPLE_OPS = [
    SvgOp('op-outline', COL_OUTLINE, box(0, 0, 70, 50).exterior, 'stroke', 0.05),
    SvgOp('op-trace', COL_TRACE, LineString([(1, 1), (20, 1.5e-7)]), 'stroke', 0.05),
    SvgOp('op-pad', COL_PAD, mark_ring(Mark(5, 5), 3.175, 0.5), 'fill'),
    SvgOp('op-mark-ring', COL_MARK_RING, mark_ring(Mark(9, 9), 3.175, 0.5), 'fill'),
    SvgOp('op-label', COL_LABEL, text_to_polygons('W0.10', 2.0, (0, 0)), 'fill'),
]


def test_svg_root_and_viewbox():
    svg = write_svg([SvgOp('op-outline', COL_OUTLINE, box(0, 0, 70, 50).exterior, 'stroke', 0.05)],
                    (-5, -5, 75, 55))
    root = ET.fromstring(svg)
    assert root.get('width') == '80.0000mm' and root.get('height') == '60.0000mm'
    assert root.get('viewBox') == '0 0 80.0000 60.0000'


def test_svg_forbidden_elements_absent():
    svg = write_svg(SAMPLE_OPS, FRAME)
    for bad in ('transform', '<text', '<rect', '<circle', '<style', '<image', 'e-0', 'e+0'):
        assert bad not in svg, bad


def test_y_flip_in_coordinates():
    svg = write_svg([SvgOp('op-trace', COL_TRACE, LineString([(0, 0), (0, 10)]), 'stroke', 0.05)],
                    (0, 0, 10, 10))
    assert 'M0.0000 10.0000' in svg and 'L0.0000 0.0000' in svg


def test_fill_op_uses_evenodd_and_no_stroke():
    svg = write_svg([SvgOp('op-pad', COL_PAD, mark_ring(Mark(5, 5), 3.175, 0.5), 'fill')], (0, 0, 10, 10))
    assert 'fill-rule="evenodd"' in svg and 'fill="#FF0000"' in svg and 'stroke="none"' in svg


def test_mark_ring_dimensions():
    # defaults: 0.8 mm drill, 0.3 mm copper ring (1.4 mm across), 0.5 mm keep-out
    r = mark_ring(Mark(0, 0), 0.8)
    assert abs(r.area - math.pi * (0.7 ** 2 - 0.4 ** 2)) < 0.005
    burn = mark_burn(Mark(0, 0), 0.8)
    assert abs(burn.area - math.pi * (0.4 ** 2 + 1.2 ** 2 - 0.7 ** 2)) < 0.01
    assert not burn.intersects(r.buffer(-1e-3))              # the copper ring is never burned
    assert burn.contains(Point(0, 0)) and burn.contains(Point(1.0, 0))
    assert abs(mark_extent(Mark(0, 0), 0.8) - 1.2) < 1e-12
    # any size works (no fixed limits): a 3 mm pin mark
    assert abs(mark_extent(Mark(0, 0), 3.0, 0.5, 1.0) - 3.0) < 1e-12


def test_mark_cross_gap_in_centre():
    c = mark_cross(Mark(0, 0), 0.8)
    assert c.intersection(Point(0, 0).buffer(1.2 - 1e-6)).length < 1e-9
    assert abs(c.length - 4 * 2.0) < 0.01


def test_repeated_points_removed():
    from shapely.geometry import Polygon
    line = LineString([(0, 0), (0, 0), (1, 0), (1, 0.00001), (2, 0), (2, 0)])
    poly = Polygon([(0, 0), (1, 0), (1, 0), (1, 1), (0, 1), (0, 1)])
    svg = write_svg([SvgOp('op-trace', COL_TRACE, line, 'stroke', 0.05),
                     SvgOp('op-pad', COL_PAD, poly, 'fill')], (0, 0, 2, 2))
    for d in (p.get('d') for p in ET.fromstring(svg).iter() if p.tag.endswith('path')):
        pts = [s for s in d.replace('Z', '').replace('M', 'L').split('L') if s]
        assert all(a != b for a, b in zip(pts, pts[1:])), d
    assert 'M0.0000 2.0000L1.0000 2.0000L2.0000 2.0000"' in svg       # 1e-5 rounds away
    # a path that collapses to one point is not written at all
    svg = write_svg([SvgOp('op-trace', COL_TRACE, LineString([(1, 1), (1, 1.00001)]), 'stroke',
                           0.05)], (0, 0, 2, 2))
    assert '<g' not in svg


def test_text_is_polygons():
    t = text_to_polygons('W0.10', 2.0, (0, 0))
    assert t.area > 0 and t.geom_type in ('Polygon', 'MultiPolygon')


def test_empty_ops_skipped_and_ids_emitted():
    svg = write_svg([SvgOp('op-trace', COL_TRACE, LineString(), 'stroke', 0.05)] + SAMPLE_OPS, FRAME)
    root = ET.fromstring(svg)
    ids = [g.get('id') for g in root if g.tag.endswith('g')]
    assert ids == ['op-outline', 'op-trace', 'op-pad', 'op-mark-ring', 'op-label']
    empty = write_svg([SvgOp('op-x', COL_TRACE, LineString(), 'stroke', 0.05)], FRAME)
    assert '<g' not in empty


def test_text_glyph_coverage():
    for ch in '0123456789.WGSDmx-:/ ':
        a = text_to_polygons(ch, 2.0, (0, 0)).area
        assert (a == 0) if ch == ' ' else (a > 0), ch


def test_closed_outline_ends_in_z_and_ids_escaped():
    svg = write_svg([SvgOp('op-outline', COL_OUTLINE, box(0, 0, 10, 10).exterior, 'stroke', 0.05),
                     SvgOp('a"<b', COL_TRACE, LineString([(0, 0), (1, 1)]), 'stroke', 0.05)],
                    (0, 0, 10, 10))
    root = ET.fromstring(svg)
    gs = list(root)
    assert gs[0][0].get('d').endswith('Z')
    assert not gs[1][0].get('d').endswith('Z')
    assert gs[1].get('id') == 'a"<b'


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
