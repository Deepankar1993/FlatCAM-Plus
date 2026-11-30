"""Headless test for the xTool Job factory defaults.

    python tests/test_xtool_defaults.py

`defaults` imports camlib/shapely but no Qt, so it imports headlessly.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import defaults

EXPECTED = {
    "tools_xtool_line_width": 0.05,
    "tools_xtool_step": 0.04,
    "tools_xtool_gap": 0.25,
    "tools_xtool_kerf": 0.02,
    "tools_xtool_engrave_speed": 600.0,
    "tools_xtool_engrave_power": 90.0,
    "tools_xtool_score_speed": 590.0,
    "tools_xtool_score_power_min": 85.0,
    "tools_xtool_score_power_max": 90.0,
    "tools_xtool_margin": 3.0,
    "tools_xtool_mark_dia": 0.8,
    "tools_xtool_mark_ring": 0.3,
    "tools_xtool_mark_keepout": 0.5,
    "tools_xtool_flip_method": 'eye',
    "tools_xtool_flip_dir": 'lr',
    "tools_xtool_mark_place": 'inside',
    "tools_xtool_out_dir": '',
    "tools_xtool_drill_z": -1.8,
    "tools_xtool_drill_feed": 100.0,
    "tools_xtool_spindle": 10000,
    "tools_xtool_outline_z": -0.5,
    "tools_xtool_outline_dpp": 0.25,
    "tools_xtool_outline_feed": 150.0,
    "tools_xtool_outline_tooldia": 0.8,
    "tools_xtool_safe_z": 2.0,
    "tools_xtool_pp": 'GRBL_11',
}


def _fd():
    return defaults.AppDefaults.factory_defaults


def test_xtool_keys_present_with_values():
    fd = _fd()
    for k, v in EXPECTED.items():
        assert k in fd, k
        assert fd[k] == v and type(fd[k]) is type(v), (k, fd[k], v)


def test_no_unexpected_xtool_keys():
    fd = _fd()
    got = {k for k in fd if k.startswith("tools_xtool_")}
    assert got == set(EXPECTED), got ^ set(EXPECTED)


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
