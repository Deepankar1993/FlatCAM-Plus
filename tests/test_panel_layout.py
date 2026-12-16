"""Headless tests for appAutomation.panel_layout (packing boards on a blank)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shapely.affinity import affine_transform
from shapely.geometry import box

from appAutomation import panel_layout as pl


def _overlap(a, b, spacing):
    return not (a.x + a.w + spacing <= b.x + 1e-9 or b.x + b.w + spacing <= a.x + 1e-9 or
                a.y + a.h + spacing <= b.y + 1e-9 or b.y + b.h + spacing <= a.y + 1e-9)


def _check_valid(placed, blank_w, blank_h, spacing, margin):
    for p in placed:
        assert p.x >= margin - 1e-9 and p.y >= margin - 1e-9
        assert p.x + p.w <= blank_w - margin + 1e-9 and p.y + p.h <= blank_h - margin + 1e-9
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            assert not _overlap(a, b, spacing), (a, b)


def test_grid_of_one_board():
    placed, missed = pl.pack([("A", 30, 20, 6)], 100, 80, spacing=2, margin=5, rotate=False)
    assert len(placed) == 6 and not missed
    _check_valid(placed, 100, 80, 2, 5)
    assert sorted({p.x for p in placed}) == [5, 37]         # 2 a row (3 need 94 > 90): 5, 5+30+2


def test_too_many_reports_the_rest():
    placed, missed = pl.pack([("A", 30, 20, 20)], 100, 80, spacing=2, margin=5, rotate=False)
    assert len(placed) == 6 and missed == {"A": 14}         # 2 x 3 fit in 90 x 70
    _check_valid(placed, 100, 80, 2, 5)


def test_rotation_makes_a_board_fit():
    # 60 x 20 board on a 40 x 80 blank: fits only turned
    placed, missed = pl.pack([("A", 60, 20, 1)], 40, 80, spacing=2, margin=5, rotate=True)
    assert not missed and placed[0].rotated and (placed[0].w, placed[0].h) == (20, 60)
    assert pl.pack([("A", 60, 20, 1)], 40, 80, rotate=False)[1] == {"A": 1}


def test_turned_row_fits_more():
    # 73 x 51.5 boards on 200 x 150: flat rows fit 4; a turned row (3) plus a flat row (2) fit 5
    placed, missed = pl.pack([("A", 73, 51.5, 6)], 200, 150, spacing=3, margin=5, rotate=True)
    assert len(placed) == 5 and missed == {"A": 1}
    _check_valid(placed, 200, 150, 3, 5)


def test_mixed_boards_valid_and_counted():
    boards = [("A", 30, 20, 3), ("B", 15, 15, 5), ("C", 50, 10, 2)]
    placed, missed = pl.pack(boards, 120, 90, spacing=3, margin=4, rotate=True)
    assert not missed and len(placed) == 10
    _check_valid(placed, 120, 90, 3, 4)
    for key, _w, _h, n in boards:
        assert sorted(p.copy for p in placed if p.key == key) == list(range(n))
    assert 0 < pl.used_share(placed, 120, 90) < 1


def test_mixed_sizes_fill_the_space_beside_a_big_board():
    # a 60 x 60 board and eight 40 x 20 boards tile a 100 x 100 blank exactly; rows (shelves)
    # leave the space above the small boards beside the big one empty and fit only 7 of them
    boards = [("big", 60, 60, 1), ("small", 40, 20, 8)]
    shelf = max(len(pl._shelf_pack(boards, 100, 100, 0, 0, True, t)[0]) for t in (False, True))
    assert shelf < 9
    placed, missed = pl.pack(boards, 100, 100, spacing=0, margin=0, rotate=True)
    assert not missed and len(placed) == 9
    _check_valid(placed, 100, 100, 0, 0)


def test_random_layouts_stay_valid():
    import random
    rnd = random.Random(7)
    for _ in range(300):
        boards = [(k, rnd.uniform(5, 60), rnd.uniform(5, 60), rnd.randint(1, 6)) for k in "ABC"[:rnd.randint(1, 3)]]
        bw, bh, sp, mg, rot = rnd.uniform(40, 220), rnd.uniform(40, 220), rnd.uniform(0, 4), rnd.uniform(0, 8), rnd.random() < .7
        placed, missed = pl.pack(boards, bw, bh, spacing=sp, margin=mg, rotate=rot)
        _check_valid(placed, bw, bh, sp, mg)
        for key, w, h, n in boards:
            got = [p for p in placed if p.key == key]
            assert len(got) + missed.get(key, 0) == n
            assert all(rot or not p.rotated for p in got)
            assert all(sorted((p.w, p.h)) == sorted((w, h)) for p in got)


def test_placement_matrix_lands_the_board_on_its_box():
    board = box(100, 50, 130, 70)                           # 30 x 20, somewhere off origin
    for rotated in (False, True):
        p = pl.Placement("A", 0, 10, 20, 20 if rotated else 30, 30 if rotated else 20, rotated)
        moved = affine_transform(board, pl.placement_matrix(board.bounds, p))
        assert tuple(round(v, 9) for v in moved.bounds) == (p.x, p.y, p.x + p.w, p.y + p.h)


def test_rotation_turns_counter_clockwise():
    # a mark at the board's lower-right goes to the lower... upper-right after a CCW turn
    p = pl.Placement("A", 0, 0, 0, 20, 30, True)
    m = pl.placement_matrix((0, 0, 30, 20), p)
    from shapely.geometry import Point
    q = affine_transform(Point(30, 0), m)
    assert (round(q.x, 9), round(q.y, 9)) == (20, 30)


def test_layer_roles_merge_like_layers_across_boards():
    a = pl.layer_roles(["brd-F_Cu.gbr", "brd-Edge_Cuts.gbr", "brd-F_Mask.gbr"], ["brd-PTH.drl"])
    b = pl.layer_roles(["other.GTL", "other.GKO", "other.GTS"], ["other.TXT"])
    assert a["brd-F_Cu.gbr"] == b["other.GTL"] == "top_copper"
    assert a["brd-Edge_Cuts.gbr"] == "outline" and a["brd-PTH.drl"] == b["other.TXT"] == "drills"
    assert a["brd-F_Mask.gbr"] == b["other.GTS"] == "top_mask"
    odd = pl.layer_roles(["x-F_Cu.gbr", "x-User_Eco1.gbr"], ["x-NPTH.drl", "x-PTH.drl"])
    assert odd["x-User_Eco1.gbr"] == "User_Eco1" and odd["x-NPTH.drl"] == "NPTH" and odd["x-PTH.drl"] == "drills"
    assert pl.panel_name("top_copper") == "panel-F_Cu" and pl.panel_name("NPTH") == "panel-NPTH"
    assert pl.common_prefix(["brd-F_Cu.gbr", "brd-Edge_Cuts.gbr"]) == "brd"


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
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
