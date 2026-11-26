"""Headless unit tests for appPlugins/xtool_core/isolation.py.

    python tests/test_xtool_isolation.py
"""
import math
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from shapely.geometry import Point, LineString, Polygon

from xtool_core import XToolSettings
from xtool_core.isolation import classify_copper, pad_rings, trace_lines

_FLASH = {'solid': Point(0, 0).buffer(0.8), 'follow': Point(0, 0)}
_TRACE_LS = LineString([(0, 0), (10, 0)])
_TRACE = {'solid': _TRACE_LS.buffer(0.15), 'follow': _TRACE_LS}
_FAR_LS = LineString([(3, 0), (10, 0)])
_FAR_TRACE = {'solid': _FAR_LS.buffer(0.15), 'follow': _FAR_LS}

TOOLS_PAD_ONLY = {'10': {'type': 'C', 'geometry': [_FLASH]}}
TOOLS_TRACE_ONLY = {'11': {'type': 'C', 'geometry': [_TRACE]}}
_FROM_PAD_LS = LineString([(0, 0), (10, 0)])
_FROM_PAD = {'solid': _FROM_PAD_LS.buffer(0.15), 'follow': _FROM_PAD_LS}
TOOLS_PAD_ON_TRACE = {'10': {'type': 'C', 'geometry': [_FLASH]},
                      '11': {'type': 'C', 'geometry': [_FROM_PAD]}}
TOOLS_PAD_AND_TRACE = {'10': {'type': 'C', 'geometry': [_FLASH]},
                       '11': {'type': 'C', 'geometry': [_FAR_TRACE]}}


def test_classify_counts_flashes():
    p = classify_copper(TOOLS_PAD_AND_TRACE)
    assert p.n_flash_pads == 1


def test_no_flashes_gives_zero_pads():
    p = classify_copper(TOOLS_TRACE_ONLY)
    assert p.n_flash_pads == 0 and p.pads.is_empty


def test_pad_ring_never_touches_copper():
    p = classify_copper(TOOLS_PAD_AND_TRACE)
    r = pad_rings(p, XToolSettings())
    assert r.intersection(p.copper).area < 1e-9 and r.area > 0


def test_pad_ring_width_equals_gap():
    p = classify_copper(TOOLS_PAD_ONLY)
    r = pad_rings(p, XToolSettings())
    assert abs(r.area - (math.pi * (0.8 + 0.25) ** 2 - math.pi * 0.8 ** 2)) < 0.01


def test_trace_lines_count_and_offsets():
    p = classify_copper(TOOLS_TRACE_ONLY)
    s = XToolSettings()
    L = trace_lines(p, s)
    d = sorted({round(p.copper.distance(Point(g.coords[0])), 3) for g in L.geoms})
    expected = [0.025, 0.065, 0.105, 0.145, 0.185, 0.225]
    assert len(d) == len(expected) and all(abs(a - b) < 1e-3 for a, b in zip(d, expected)), d


def test_pad_ring_subtracts_overlapping_trace():
    p = classify_copper(TOOLS_PAD_ON_TRACE)
    r = pad_rings(p, XToolSettings())
    full = math.pi * (0.8 + 0.25) ** 2 - math.pi * 0.8 ** 2
    assert r.intersection(p.copper).area < 1e-9 and 0 < r.area < full - 1e-3


def test_trace_lines_clipped_with_trace_from_pad_centre():
    p = classify_copper(TOOLS_PAD_ON_TRACE)
    L = trace_lines(p, XToolSettings())
    assert L.length > 0
    assert L.intersection(p.pads.buffer(0.25 - 1e-6)).length < 1e-6


def test_trace_lines_clipped_out_of_pad_zone():
    p = classify_copper(TOOLS_PAD_AND_TRACE)
    L = trace_lines(p, XToolSettings())
    assert L.intersection(p.pads.buffer(0.25 - 1e-6)).length < 1e-6


def test_rings_and_lines_are_separate_types():
    p = classify_copper(TOOLS_PAD_AND_TRACE)
    s = XToolSettings()
    assert pad_rings(p, s).geom_type in ('Polygon', 'MultiPolygon')
    assert trace_lines(p, s).geom_type in ('LineString', 'MultiLineString')


def test_region_pads_counted():
    small = Polygon([(0, 0), (2, 0), (2, 2), (0, 2)])
    big = Polygon([(10, 10), (20, 10), (20, 20), (10, 20)])
    tools = {'0': {'type': 'REG', 'geometry': [
        {'solid': small, 'follow': small.exterior},
        {'solid': big, 'follow': big.exterior}]}}
    p = classify_copper(tools)
    assert p.n_region_pads == 1 and p.n_flash_pads == 0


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
