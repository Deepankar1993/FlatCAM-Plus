"""Headless tests for appPlugins/xtool_core/adapter.py."""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from shapely.geometry import Point, box

from xtool_core.adapter import guess_layers, geom_to_mm, tools_to_mm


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
