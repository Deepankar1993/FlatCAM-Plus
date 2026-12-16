# ##########################################################
# FlatCAM Evo: Board Panel - fit copies of one or more      #
# boards on one blank. Pure Python. NO Qt.                  #
# MIT Licence                                              #
# ##########################################################
"""
Packs board rectangles on a blank and gives the transform that moves each copy into place.

A board is its bounding box (w, h). ``pack`` places ``count`` copies of each, keeping
``spacing`` between copies and ``margin`` from the blank's edges, optionally turning a copy
90 degrees when that fits better. Coordinates are the blank's: (0, 0) is its lower-left corner.
"""
import os

from appPlugins.xtool_core.adapter import guess_layers


class Placement:
    __slots__ = ("key", "copy", "x", "y", "w", "h", "rotated")

    def __init__(self, key, copy, x, y, w, h, rotated):
        self.key, self.copy = key, copy
        self.x, self.y, self.w, self.h = x, y, w, h       # the copy's box on the blank, as placed
        self.rotated = rotated

    def __repr__(self):
        return "Placement(%r #%d at %.3f,%.3f %s)" % (self.key, self.copy, self.x, self.y,
                                                       "rot" if self.rotated else "")


def pack(boards, blank_w, blank_h, spacing=2.0, margin=5.0, rotate=True):
    """``boards``: [(key, w, h, count)]. Returns (placements, not_placed {key: count}).

    Tries shelf packing (rows, laid flat and turned) and max-rects packing (each copy into the
    free space it fits best, in several orders), and keeps the layout that places the most
    copies, then the one using the least blank height, then width."""
    tries = [_shelf_pack(boards, blank_w, blank_h, spacing, margin, rotate, tall)
             for tall in ((False, True) if rotate else (False,))]
    for order in _ORDERS:
        for rule in ("short_side", "bottom_left"):
            tries.append(_maxrects_pack(boards, blank_w, blank_h, spacing, margin, rotate, order, rule))

    def score(t):
        pl = t[0]
        return (len(pl), -max([p.y + p.h for p in pl] or [0]), -max([p.x + p.w for p in pl] or [0]))
    return max(tries, key=score)


_ORDERS = (lambda w, h: -w * h, lambda w, h: -max(w, h), lambda w, h: -h, lambda w, h: -w)


def _maxrects_pack(boards, blank_w, blank_h, spacing, margin, rotate, order, rule):
    """Max-rects packing. Spacing is kept by growing every copy and the free area by ``spacing``
    on the right and top, so copies never come closer than ``spacing`` and the margin holds."""
    eps = 1e-9
    free = [(0.0, 0.0, blank_w - 2 * margin + spacing, blank_h - 2 * margin + spacing)]  # x, y, w, h
    if free[0][2] <= 0 or free[0][3] <= 0:
        free = []
    copies = [(key, c, float(w), float(h)) for key, w, h, count in boards for c in range(int(count))]
    copies.sort(key=lambda b: order(b[2], b[3]))
    placed, missed = [], {}
    for key, c, w, h in copies:
        best = None
        for ow, oh, rot in [(w, h, False)] + ([(h, w, True)] if rotate and w != h else []):
            gw, gh = ow + spacing, oh + spacing
            for fx, fy, fw, fh in free:
                if gw <= fw + eps and gh <= fh + eps:
                    s = (min(fw - gw, fh - gh), max(fw - gw, fh - gh)) if rule == "short_side" \
                        else (fy + gh, fx)
                    if best is None or s < best[0]:
                        best = (s, fx, fy, ow, oh, rot)
        if best is None:
            missed[key] = missed.get(key, 0) + 1
            continue
        _s, x, y, ow, oh, rot = best
        placed.append(Placement(key, c, margin + x, margin + y, ow, oh, rot))
        free = _split_free(free, (x, y, ow + spacing, oh + spacing))
    return placed, missed


def _split_free(free, used):
    ux, uy, uw, uh = used
    out = []
    for fx, fy, fw, fh in free:
        if ux >= fx + fw or ux + uw <= fx or uy >= fy + fh or uy + uh <= fy:
            out.append((fx, fy, fw, fh))
            continue
        if ux > fx:
            out.append((fx, fy, ux - fx, fh))
        if ux + uw < fx + fw:
            out.append((ux + uw, fy, fx + fw - ux - uw, fh))
        if uy > fy:
            out.append((fx, fy, fw, uy - fy))
        if uy + uh < fy + fh:
            out.append((fx, uy + uh, fw, fy + fh - uy - uh))
    # drop free rectangles that lie inside another one
    return [a for i, a in enumerate(out)
            if not any(j != i and _inside(a, b) and (a != b or j < i) for j, b in enumerate(out))]


def _inside(a, b):
    return a[0] >= b[0] and a[1] >= b[1] and a[0] + a[2] <= b[0] + b[2] and a[1] + a[3] <= b[1] + b[3]


def _shelf_pack(boards, blank_w, blank_h, spacing, margin, rotate, tall_rows):
    free_w, free_h = blank_w - 2 * margin, blank_h - 2 * margin
    copies = []
    for key, w, h, count in boards:
        for c in range(int(count)):
            copies.append((key, c, float(w), float(h)))
    # tallest (by the longer side when turning is allowed) first: shelves fill evenly
    copies.sort(key=lambda b: -(max(b[2], b[3]) if rotate else b[3]))

    placed, missed = [], {}
    shelves = []            # [y, height, x used so far]
    top = 0.0               # height used by the shelves so far
    for key, c, w, h in copies:
        options = [(w, h, False)] + ([(h, w, True)] if rotate and w != h else [])
        spot = None
        # 1. an existing shelf with room (the orientation wasting least shelf height)
        for shelf in shelves:
            for ow, oh, rot in options:
                x = shelf[2] + (spacing if shelf[2] > 0 else 0.0)
                if oh <= shelf[1] + 1e-9 and x + ow <= free_w + 1e-9:
                    waste = shelf[1] - oh
                    if spot is None or waste < spot[0]:
                        spot = (waste, shelf, x, ow, oh, rot)
        if spot is not None:
            _w, shelf, x, ow, oh, rot = spot
            shelf[2] = x + ow
            placed.append(Placement(key, c, margin + x, margin + shelf[0], ow, oh, rot))
            continue
        # 2. a new shelf: the orientation with the lower height that fits
        y = top + (spacing if shelves else 0.0)
        fits = [(oh, ow, rot) for ow, oh, rot in options if ow <= free_w + 1e-9 and y + oh <= free_h + 1e-9]
        if not fits:
            missed[key] = missed.get(key, 0) + 1
            continue
        # a new row: the flat orientation, or the tall one (more copies side by side) when tall_rows
        oh, ow, rot = max(fits) if tall_rows else min(fits)
        shelves.append([y, oh, ow])
        top = y + oh
        placed.append(Placement(key, c, margin, margin + y, ow, oh, rot))
    return placed, missed


def placement_matrix(bounds, p):
    """Shapely affine_transform matrix [a, b, d, e, xoff, yoff] that moves a board whose
    bounding box is ``bounds`` (minx, miny, maxx, maxy) onto placement ``p``
    (turned 90 degrees counter-clockwise when ``p.rotated``)."""
    minx, miny, maxx, maxy = bounds
    if p.rotated:
        # (x, y) -> (-y, x): the box becomes x in [-maxy, -miny], y in [minx, maxx]
        return [0, -1, 1, 0, p.x + maxy, p.y - minx]
    return [1, 0, 0, 1, p.x - minx, p.y - miny]


def used_share(placements, blank_w, blank_h):
    area = sum(p.w * p.h for p in placements)
    return area / (blank_w * blank_h) if blank_w > 0 and blank_h > 0 else 0.0


# ------------------------------------------------------------------ boards and their layers
def common_prefix(names):
    """'brd' for ['brd-F_Cu.gbr', 'brd-Edge_Cuts.gbr']: cut back to a separator, never mid-word."""
    stems = [os.path.splitext(n)[0] for n in names]
    if len(stems) < 2:
        return stems[0] if stems else ""
    pre = os.path.commonprefix(stems)
    i = max(pre.rfind(s) for s in "-_. ")
    return (pre[:i] if i > 0 else pre).rstrip("-_. ")


# KiCad-style names, so Board to Job and xTool Job find the panel's layers by themselves
PANEL_NAMES = {'top_copper': 'F_Cu', 'bottom_copper': 'B_Cu', 'outline': 'Edge_Cuts', 'drills': 'PTH',
               'top_legend': 'F_Silkscreen', 'bottom_legend': 'B_Silkscreen', 'top_mask': 'F_Mask',
               'bottom_mask': 'B_Mask', 'top_paste': 'F_Paste', 'bottom_paste': 'B_Paste'}


def panel_name(role):
    return 'panel-' + PANEL_NAMES.get(role, role)


def layer_roles(gerbers, excellons):
    """{object name: role} for one board. Known layers get a fixed role (top_copper, outline, drills,
    top_mask ...), so they merge across boards from different CAD tools; the others are named
    by what follows the board's name ('brd-F_Mask.gbr' -> 'F_Mask'), so like layers still merge."""
    layers = guess_layers(list(gerbers), list(excellons))
    roles = {name: role for role, name in layers.items() if name}
    if not layers.get("drills") and len(excellons) == 1:
        roles[excellons[0]] = "drills"         # a board's only drill file, whatever its name
    prefix = common_prefix(list(gerbers) + list(excellons))
    for name in list(gerbers) + list(excellons):
        if name in roles:
            continue
        stem, ext = os.path.splitext(name)
        rest = stem[len(prefix):].strip("-_. ") if prefix and stem.startswith(prefix) else stem
        roles[name] = rest or ext.lstrip(".").upper() or stem      # 'other.GTS' -> 'GTS'
    return roles
