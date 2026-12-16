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

    shortcut: shelf packing (rows of copies, tallest first), tried with new rows laid flat and
    turned, keeping whichever places more; not optimal for very mixed sizes - upgrade to a
    skyline / max-rects packer if panels of many different boards waste space."""
    tries = [_shelf_pack(boards, blank_w, blank_h, spacing, margin, rotate, tall)
             for tall in ((False, True) if rotate else (False,))]
    return max(tries, key=lambda t: (len(t[0]), -max([p.y + p.h for p in t[0]] or [0])))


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
