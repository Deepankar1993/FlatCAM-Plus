"""Headless tests for the xTool export helpers in appPlugins/xtool_core/cnc.py (no Qt)."""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "appPlugins"))

from xtool_core import Mark, Registration
from xtool_core.cnc import (to_mm_factor, scale_tools_dict, marks_excellon_tools, pause_preamble,
                            pp_pause_kind, outline_cut_path)
from shapely.geometry import MultiLineString, box

REG = Registration([Mark(-3, -3), Mark(73, 53)], 'eye', 'lr')


def test_inch_project_converts_to_mm():
    assert to_mm_factor('IN') == 25.4 and to_mm_factor('MM') == 1.0
    assert to_mm_factor('in') == 25.4


def test_marks_excellon_translated_to_mark_a():
    t = marks_excellon_tools(REG, 3.175, [(1.0, [Mark(10, 10)])], (3, 3))
    assert t[1]['tooldia'] == 3.175 and [(p.x, p.y) for p in t[1]['drills']] == [(0, 0), (76, 56)]
    assert [(p.x, p.y) for p in t[2]['drills']] == [(13, 13)]
    assert t[2]['tooldia'] == 1.0 and t[2]['slots'] == [] and t[2]['solid_geometry'] == []


def test_marks_only_variant():
    t = marks_excellon_tools(REG, 3.175, [(1.0, [Mark(10, 10)])], (3, 3), marks_only=True)
    assert list(t) == [1]


def test_scale_tools_dict():
    t = marks_excellon_tools(REG, 1.0, [(0.04, [Mark(1, 2)])], (0, 0))
    s = scale_tools_dict(t, 25.4)
    assert abs(s[2]['tooldia'] - 1.016) < 1e-9
    assert abs(s[2]['drills'][0].x - 25.4) < 1e-9 and abs(s[2]['drills'][0].y - 50.8) < 1e-9
    assert t[2]['tooldia'] == 0.04          # original untouched
    assert scale_tools_dict(t, 1.0)[2]['drills'][0].x == 1


def test_pause_preamble_substitutes_safe_z_and_header():
    p = pause_preamble(REG, 5.0, 'GRBL_11')
    assert '{SAFE_Z}' not in p and 'G0 Z5.0000' in p
    assert p.count('M0') == 2 and 'X76.0000 Y56.0000' in p
    assert 'Mark A' in p and 'Mark B' in p


def test_pause_fallback_for_roland_and_hpgl():
    assert pp_pause_kind('Roland_MDX_20') == 'dwell'
    assert pp_pause_kind('hpgl') == 'dwell'
    assert pp_pause_kind('GRBL_laser') == 'warn'
    assert pp_pause_kind('Marlin') == 'warn'
    assert pp_pause_kind('default') == 'm0'
    p = pause_preamble(REG, 5.0, 'Roland_MDX_20')
    assert p.count('G4 P30') == 2
    assert all(not ln.startswith('M0') for ln in p.splitlines())


def test_outline_cut_path_offsets_outward_and_translates():
    outline = box(0, 0, 10, 10).exterior
    lines, warn = outline_cut_path(outline, 2.0, (3, 3))
    assert warn is None and len(lines) == 1
    minx, miny, maxx, maxy = lines[0].bounds
    assert abs(minx - 2) < 1e-6 and abs(miny - 2) < 1e-6
    assert abs(maxx - 14) < 1e-6 and abs(maxy - 14) < 1e-6


def test_outline_cut_path_open_outline_warns():
    lines, warn = outline_cut_path(MultiLineString([[(0, 0), (10, 0)]]), 2.0, (0, 0))
    assert warn and len(lines) == 1 and lines[0].length == 10
    assert outline_cut_path(None, 1.0, (0, 0)) == ([], None)


def test_resolve_out_dir():
    import os
    from xtool_core.job import resolve_out_dir
    proj = os.path.join(os.path.abspath(os.sep), 'boards', 'M2', 'M2-Tests.FlatPrj')
    base = os.path.dirname(proj)
    assert resolve_out_dir('xtool-out', proj) == os.path.join(base, 'xtool-out')
    assert resolve_out_dir('  out/sub  ', proj) == os.path.normpath(os.path.join(base, 'out', 'sub'))
    assert resolve_out_dir('../shared', proj) == os.path.normpath(os.path.join(base, '..', 'shared'))
    absolute = os.path.join(os.path.abspath(os.sep), 'elsewhere', 'jobs')
    assert resolve_out_dir(absolute, proj) == absolute
    assert resolve_out_dir(absolute, None) == absolute
    for text, pf in (('', proj), ('   ', proj), ('xtool-out', None), ('xtool-out', '')):
        try:
            resolve_out_dir(text, pf)
        except ValueError:
            continue
        raise AssertionError((text, pf))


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
