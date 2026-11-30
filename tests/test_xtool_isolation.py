"""Headless unit tests for appPlugins/xtool_core/isolation.py.

    python tests/test_xtool_isolation.py
"""
import math
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from shapely.geometry import Point, LineString, MultiLineString, Polygon, box

from xtool_core import XToolSettings
from xtool_core.isolation import (classify_copper, pad_rings, trace_lines, drop_close_lines,
                                  edge_band, MIN_SCORE_SPACING)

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
    # kerf 0.02 + width/2 + i * step
    expected = [0.045, 0.085, 0.125, 0.165, 0.205, 0.245]
    assert len(d) == len(expected) and all(abs(a - b) < 1e-3 for a, b in zip(d, expected)), d


def test_kerf_moves_score_lines_away_from_copper():
    p = classify_copper(TOOLS_TRACE_ONLY)
    for kerf in (0.0, 0.02, 0.05):
        L = trace_lines(p, XToolSettings(kerf=kerf))
        nearest = min(p.copper.distance(Point(c)) for g in L.geoms for c in g.coords)
        assert abs(nearest - (kerf + 0.025)) < 1e-3, (kerf, nearest)


def test_offset_passes_use_round_joins():
    """A square pad: every point of every offset pass is exactly its offset from the copper
    (a mitred corner would sit farther out, at offset * sqrt(2))."""
    sq = box(0, 0, 2, 2)
    tools = {'R': {'type': 'REG', 'geometry': [{'solid': sq, 'follow': sq.exterior}]}}
    p = classify_copper(tools)
    s = XToolSettings()
    L = trace_lines(p, s)
    for g in L.geoms:
        ds = [p.copper.distance(Point(c)) for c in g.coords]
        assert max(ds) - min(ds) < 1e-3, (min(ds), max(ds))
    tools = {'10': {'type': 'C', 'geometry': [{'solid': sq, 'follow': Point(1, 1)}]}}
    p = classify_copper(tools)
    ring = pad_rings(p, s)
    far = max(p.copper.distance(Point(c)) for c in ring.geoms[0].exterior.coords)
    assert abs(far - s.gap) < 1e-3, far


def test_drop_close_lines():
    a = LineString([(0, 0), (10, 0)])
    near = LineString([(0, 0.01), (10, 0.01)])          # 0.01 mm from a: dropped
    ok = LineString([(0, 0.04), (10, 0.04)])            # 0.04 mm: kept
    partly = LineString([(0, 0.01), (5, 0.01), (5, 1), (10, 1)])   # only its first leg is close
    out = drop_close_lines(MultiLineString([a, near, ok, partly]), MIN_SCORE_SPACING)
    assert abs(out.length - (10 + 10 + 0.94 + 5)) < 0.05, out.length
    parts = list(out.geoms)
    for i, g in enumerate(parts):
        for h in parts[i + 1:]:
            assert g.distance(h) >= MIN_SCORE_SPACING - 1e-9


def test_edge_band_clears_pour_edge_to_outline():
    board = box(0, 0, 30, 20)
    pour = box(0.5, 0.5, 29.5, 19.5).difference(box(10, 8, 20, 12))   # pour with a pocket
    trace = box(12, 9.8, 18, 10.2)                                    # copper in the pocket
    s = XToolSettings()
    band = edge_band(board, pour, trace, s, keep_out=Point(3, 3).buffer(3.0875))
    start = s.kerf + s.gap - s.line_width / 2
    # the band reaches the outline, starts 'start' off the pour and the trace, skips the mark
    assert band.buffer(1e-6).contains(Point(0.01, 10)) and band.contains(Point(29.99, 10))
    assert abs(band.distance(pour) - start) < 5e-3
    assert abs(band.distance(trace) - start) < 5e-3
    assert not band.intersects(Point(3, 3).buffer(3.0))
    # the bare pocket inside the pour (around the trace) is cleared too: no floating copper
    for pt in ((11, 9), (19, 11), (15, 8.5), (15, 11.5)):
        assert band.contains(Point(pt)), pt
    for pt in ((0.25, 10), (15, 0.25), (29.75, 19.75), (15, 19.99)):    # the whole strip
        assert band.contains(Point(pt)), pt
    assert edge_band(board, None, trace, s).is_empty                  # no pour, no band


def test_edge_band_clears_void_between_traces_inside_pour():
    # two traces run through a hole in the pour; the hole is wider than the score lines
    # reach, so the copper left between them must be cleared (as KiCad shows it: bare)
    board = box(0, 0, 40, 30)
    pour = box(0.5, 0.5, 39.5, 29.5).difference(box(5, 10, 35, 20))
    t1, t2 = box(6, 11, 34, 11.3), box(6, 18.7, 34, 19)
    s = XToolSettings()
    band = edge_band(board, pour, t1.union(t2), s)
    start = s.kerf + s.gap - s.line_width / 2
    assert band.contains(Point(20, 15))                        # the middle of the void
    assert abs(band.distance(t1) - start) < 5e-3 and abs(band.distance(t2) - start) < 5e-3
    assert not band.intersects(t1.buffer(start - 0.01))
    # a narrow clearance (fully covered by the score lines) leaves nothing to clear
    narrow = box(0.5, 0.5, 39.5, 29.5).difference(box(10, 14.6, 30, 15.4))
    trace = box(10.1, 14.95, 29.9, 15.05)
    band = edge_band(board, narrow, trace, s)
    assert not band.intersects(box(10.5, 14.6, 29.5, 15.4))


def _teardrop(pad, angle_deg, pad_r=0.8, length=2.5, track_w=0.3):
    """KiCad-style teardrop region: from almost the pad width at the pad centre down to the
    track width ``length`` along the track."""
    a = math.radians(angle_deg)
    ux, uy = math.cos(a), math.sin(a)
    nx, ny = -uy, ux
    w0, w1 = pad_r * 0.875, track_w / 2
    x, y = pad
    return Polygon([(x + nx * w0, y + ny * w0),
                    (x + ux * length + nx * w1, y + uy * length + ny * w1),
                    (x + ux * length - nx * w1, y + uy * length - ny * w1),
                    (x - nx * w0, y - ny * w0)])


def test_teardrops_merge_with_pad_and_track():
    # three pads with tracks leaving at 0, 45 and 120 degrees, each with a teardrop region
    # (G36/G37: aperture type 'REG', as FlatCAM's Gerber parser stores KiCad teardrops)
    pads, tracks, drops = [], [], []
    for (x, y), ang in (((10, 10), 0), ((20, 20), 45), ((40, 12), 120)):
        c = Point(x, y)
        pads.append({'solid': c.buffer(0.8), 'follow': c})
        a = math.radians(ang)
        ls = LineString([(x, y), (x + 8 * math.cos(a), y + 8 * math.sin(a))])
        tracks.append({'solid': ls.buffer(0.15), 'follow': ls})
        td = _teardrop((x, y), ang)
        drops.append({'solid': td, 'follow': td.exterior})
    tools = {'10': {'type': 'C', 'geometry': pads}, '11': {'type': 'C', 'geometry': tracks},
             '0': {'type': 'REG', 'geometry': drops}}
    parts = classify_copper(tools)
    s = XToolSettings()
    for d in drops:                                    # the teardrops are part of the copper
        assert parts.copper.contains(d['solid'].buffer(-1e-6))
    burned = pad_rings(parts, s).union(trace_lines(parts, s).buffer(s.line_width / 2))
    # no pad ring or score line cuts into the copper (teardrops included) ...
    assert burned.intersection(parts.copper.buffer(-1e-3)).area < 1e-9
    # ... so across the neck the copper is never narrower than the track
    for (x, y), ang in (((10, 10), 0), ((20, 20), 45), ((40, 12), 120)):
        a = math.radians(ang)
        ux, uy, nx, ny = math.cos(a), math.sin(a), -math.sin(a), math.cos(a)
        for t in (0.9, 1.2, 1.6, 2.0, 2.4, 2.8, 4.0):
            px, py = x + ux * t, y + uy * t
            cut = LineString([(px - 2 * nx, py - 2 * ny), (px + 2 * nx, py + 2 * ny)])
            w = cut.intersection(parts.copper).difference(burned).length
            assert w >= 0.3 - 1e-6, ((x, y), ang, t, w)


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
