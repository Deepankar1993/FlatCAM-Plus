"""Headless tests for appPlugins/xtool_core/adapter.py."""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from shapely.geometry import Point, box

from xtool_core.adapter import (guess_layers, geom_to_mm, tools_to_mm, mark_draw_shapes,
                                kicad_layer_files)
from xtool_core import Mark


def test_guess_kicad_names():
    g = ['Board-B_Cu.gbr', 'Board-F_Cu.gbr', 'Board-Edge_Cuts.gbr',
         'Board-F_Silkscreen.gbr', 'Board-B_Silkscreen.gbr']
    r = guess_layers(g, ['Board-PTH.drl', 'Board-NPTH.drl'])
    assert r['top_copper'] == 'Board-F_Cu.gbr'
    assert r['bottom_copper'] == 'Board-B_Cu.gbr'
    assert r['outline'] == 'Board-Edge_Cuts.gbr'
    assert r['top_legend'] == 'Board-F_Silkscreen.gbr'
    assert r['bottom_legend'] == 'Board-B_Silkscreen.gbr'
    assert r['drills'] == 'Board-PTH.drl'


def test_guess_kicad_mask_paste_and_pth_over_npth():
    g = ['B-B_Mask.gbr', 'B-F_Mask.gbr', 'B-F_Paste.gbr', 'B-B_Paste.gbr', 'B-F_Cu.gbr']
    r = guess_layers(g, ['B-NPTH.drl', 'B-PTH.drl'])        # NPTH listed first
    assert r['top_mask'] == 'B-F_Mask.gbr' and r['bottom_mask'] == 'B-B_Mask.gbr'
    assert r['top_paste'] == 'B-F_Paste.gbr' and r['bottom_paste'] == 'B-B_Paste.gbr'
    assert r['top_copper'] == 'B-F_Cu.gbr'
    assert r['drills'] == 'B-PTH.drl'
    assert guess_layers(['x.gts', 'x.gbp'], [])['top_mask'] == 'x.gts'


def test_kicad_layer_files_skips_empty_layers():
    import tempfile
    d = tempfile.mkdtemp()
    files = {
        'B-F_Cu.gbr': '%FSLAX46Y46*%\n%ADD10C,0.1*%\nD10*\nX0Y0D02*\nX1000000Y0D01*\nM02*\n',
        'B-B_Paste.gbr': '%FSLAX46Y46*%\n%MOMM*%\nG04 empty*\nM02*\n',           # header only
        'B-F_Mask.gbr': '%FSLAX46Y46*%\n%ADD11C,1*%\nD11*\nX0Y0D03*\nM02*\n',
        'B-PTH.drl': 'M48\nT1C0.8\n%\nT1\nX1.0Y2.0\nM30\n',
        'B-NPTH.drl': 'M48\n%\nM30\n',                                           # no holes
        'B-job.gbrjob': '{}', 'notes.txt': 'X1Y1D01*'}
    for n, txt in files.items():
        with open(os.path.join(d, n), 'w') as fh:
            fh.write(txt)
    gerbers, drills = kicad_layer_files(d)
    assert [os.path.basename(p) for p in gerbers] == ['B-F_Cu.gbr', 'B-F_Mask.gbr']
    assert [os.path.basename(p) for p in drills] == ['B-PTH.drl']
    assert kicad_layer_files(os.path.join(d, 'missing')) == ([], [])


def test_guess_protel_and_missing():
    r = guess_layers(['a.gtl', 'a.gbl', 'a.gko'], [])
    assert (r['top_copper'], r['bottom_copper'], r['outline']) == ('a.gtl', 'a.gbl', 'a.gko')
    assert r['top_legend'] is None and r['drills'] is None


def test_geom_to_mm():
    g = box(0, 0, 1, 2)
    assert geom_to_mm(g, 1.0) is g
    assert geom_to_mm(g, 25.4).bounds == (0, 0, 25.4, 50.8)
    assert geom_to_mm(None, 25.4) is None


def test_tools_to_mm():
    tools = {1: {'type': 'C', 'size': 0.1,
                 'geometry': [{'solid': box(0, 0, 1, 1), 'follow': Point(0.5, 0.5)}]}}
    out = tools_to_mm(tools, 25.4)
    el = out[1]['geometry'][0]
    assert el['solid'].bounds == (0, 0, 25.4, 25.4)
    assert (el['follow'].x, el['follow'].y) == (12.7, 12.7)
    assert tools[1]['geometry'][0]['solid'].bounds == (0, 0, 1, 1)   # input untouched
    assert tools_to_mm(tools, 1.0) is tools


def test_mark_label_shapes_beside_the_mark():
    from xtool_core.adapter import mark_label_shapes
    for name in 'ABCD':
        right = mark_label_shapes(name, Mark(60, 10), 1.2, (35, 25), 1.0)   # right half
        left = mark_label_shapes(name, Mark(10, 10), 1.2, (35, 25), 1.0)    # left half
        assert right and all(p.geom_type == 'Polygon' for p in right), name
        assert min(p.bounds[0] for p in right) > 60 + 1.2                    # outside the mark
        assert max(p.bounds[2] for p in left) < 10 - 1.2
        assert all(Point(60, 10).buffer(1.2).disjoint(p) for p in right)
    inch = mark_label_shapes('A', Mark(25.4, 25.4), 1.2, (0, 0), 25.4)    # app units = inch
    assert all(p.bounds[0] > 1.0 for p in inch)


def test_mark_draw_shapes_units():
    # (drill, ring, keep-out) = (0.8, 0.3, 0.5): the burn spans 2.4 mm, the cross 2 mm more each way
    burn, segs = mark_draw_shapes(Mark(10.0, 20.0), (0.8, 0.3, 0.5), 1.0)
    # separate Polygons (the canvas skips multi-geometries): the 0.8 mm hole disc and the
    # 1.4 .. 2.4 mm keep-out annulus
    assert [p.geom_type for p in burn] == ['Polygon', 'Polygon']
    spans = sorted(p.bounds[2] - p.bounds[0] for p in burn)
    assert abs(spans[0] - 0.8) < 1e-2 and abs(spans[1] - 2.4) < 1e-2
    assert any(p.contains(Point(10.0, 20.0)) for p in burn)            # the hole is drawn
    assert all(s.geom_type == 'LineString' for s in segs) and len(segs) >= 2
    # inch project: app units are inches, so sizes shrink by 25.4 and the centre is untouched
    burn_i, segs_i = mark_draw_shapes(Mark(25.4, 50.8), (0.8, 0.3, 0.5), 25.4)
    ring_i = max(burn_i, key=lambda p: p.area)
    assert abs((ring_i.bounds[2] - ring_i.bounds[0]) - 2.4 / 25.4) < 1e-3
    cx = (ring_i.bounds[0] + ring_i.bounds[2]) / 2
    assert abs(cx - 1.0) < 1e-3     # (25.4 mm / 25.4) -- scaled about origin => mark x in inches
    ext = max(max(s.bounds[2] for s in segs_i) - min(s.bounds[0] for s in segs_i),
              max(s.bounds[3] for s in segs_i) - min(s.bounds[1] for s in segs_i))
    assert abs(ext - 6.4 / 25.4) < 1e-2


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
