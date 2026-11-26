"""Headless unit tests for xtool_core test patterns."""
import os
import re
import sys
import xml.etree.ElementTree as ET

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from xtool_core import XToolSettings, build_test_patterns, COL_OUTLINE


def _group(svg, gid):
    for g in ET.fromstring(svg):
        if g.get('id') == gid:
            return g
    return None


def _segments(d):
    """Yield ((x1,y1),(x2,y2)) for each L step in a path."""
    nums = re.findall(r'([MLZ])([-\d.]+) ([-\d.]+)', d)
    prev = None
    for c, x, y in nums:
        p = (float(x), float(y))
        if c == 'L' and prev is not None:
            yield prev, p
        prev = p


def longest_horizontal_segment(svg):
    g = _group(svg, 'op-scale')
    best = 0.0
    for a, b in _segments(g[0].get('d')):
        if abs(a[1] - b[1]) < 1e-9:
            best = max(best, abs(a[0] - b[0]))
    return best


def test_scale_line_is_exactly_100mm():
    svg = build_test_patterns(XToolSettings())['scale_check_100mm.svg']
    assert abs(longest_horizontal_segment(svg) - 100.0) < 1e-6
    assert _group(svg, 'op-scale').get('stroke') == COL_OUTLINE
    assert _group(svg, 'op-label') is not None


def test_trace_gap_grid_values():
    f = build_test_patterns(XToolSettings())
    notes = f['test_notes.txt']
    for v in ('0.10', '0.15', '0.20', '0.25', '0.30', '0.35', '0.40'):
        assert v in notes
    svg = f['trace_gap_test.svg']
    assert 'id="op-pad"' in svg and 'id="op-trace"' in svg and 'id="op-label"' in svg
    assert '<text' not in svg


def test_patterns_have_marks():
    out = build_test_patterns(XToolSettings())
    assert sorted(out) == ['scale_check_100mm.svg', 'test_notes.txt', 'trace_gap_test.svg']
    for n, c in out.items():
        if n.endswith('.svg'):
            assert 'op-mark-ring' in c and 'op-mark-cross' in c
            ET.fromstring(c)


def test_trace_gap_svg_is_small():
    svg = build_test_patterns(XToolSettings())['trace_gap_test.svg']
    assert len(ET.fromstring(svg)) <= 8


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
