"""Registration marks (A, B and optionally C, D) and the flip (mirror) geometry for
two-sided xTool jobs.

The bottom layer is mirrored about the board outline's centre line on the flip axis
('lr': the vertical line x = board centre x, 'tb': the horizontal line y = board centre y).
The marks are drilled through the board, so they line up after the flip wherever they are.
Their pattern should be lopsided - neither mirror symmetric about the flip line nor
symmetric under a 180 degree turn about the board centre - so a wrong flip or a turned
board shows up as marks that do not line up.
"""
import math
from collections import namedtuple

import numpy as np
import shapely
from shapely.affinity import scale
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

from .marks import (DEFAULT_MARK_DRILL, DEFAULT_MARK_KEEPOUT, DEFAULT_MARK_RING,
                    mark_outer_radius)

Mark = namedtuple('Mark', 'x y')

MARK_NAMES = ('A', 'B', 'C', 'D')
MIN_MARK_DISTANCE = 20.0   # mm, between A and B (the rotation reference)
PIN_TOLERANCE = 0.01       # mm
BOARD_CLEARANCE = 1.0      # mm between the board edge and the outer edge of a mark (keep-out)
# kept for callers that still import it: the keep-out is now the mark's own setting
MARK_COPPER_CLEARANCE = 0.0
# Slack (mm) on the keep-outs, so a KiCad keep-out circle of exactly the mark size (whose
# polygon edges sit slightly inside the true circle) still counts as room for a mark.
KEEPOUT_TOL = 0.05
_INSIDE_INSET = 0.02       # mm, keeps a suggested inside mark strictly within its free area
_MAX_GRID_POINTS = 40000   # candidate spots scanned for an inside suggestion
_FIT_STEPS = 10            # bisection steps for the "largest mark that fits" suggestion


class MarkSize(namedtuple('MarkSize', 'drill ring keepout')):
    """Mark drill diameter, copper ring width and keep-out width, mm."""
    __slots__ = ()

    @property
    def outer(self):
        return mark_outer_radius(self.drill, self.ring, self.keepout)

    def scaled(self, f):
        return MarkSize(self.drill * f, self.ring * f, self.keepout * f)

    def text(self):
        return 'drill %g mm, ring %g mm, keep-out %g mm' % (
            round(self.drill, 3), round(self.ring, 3), round(self.keepout, 3))


DEFAULT_SIZE = MarkSize(DEFAULT_MARK_DRILL, DEFAULT_MARK_RING, DEFAULT_MARK_KEEPOUT)


def as_size(size):
    """MarkSize from a MarkSize, a (drill, ring, keepout) tuple or a bare drill diameter
    (default ring and keep-out)."""
    if isinstance(size, MarkSize):
        return size
    if isinstance(size, (tuple, list)):
        return MarkSize(*[float(v) for v in size])
    return MarkSize(float(size or 0.0), DEFAULT_MARK_RING, DEFAULT_MARK_KEEPOUT)


def symmetry_tolerance(size):
    """Two mark patterns closer than this (mm) count as the same: a mark moved by less than
    its own size would not show a wrong flip clearly."""
    return max(1.0, 2.0 * as_size(size).outer)


class Registration:
    """``marks``: 2 to 4 Mark-like points, named A, B, C, D in order. ``centre``: (x, y) of
    the board outline's centre; the flip line goes through it. Without a centre the old
    two-mark rule is used (align by eye: midway between A and B; pin jig: through A)."""

    def __init__(self, marks, method='eye', direction='lr', centre=None):
        self.marks = [Mark(*m) for m in marks]
        self.method = method
        self.direction = direction
        self.centre = None if centre is None else (float(centre[0]), float(centre[1]))

    @classmethod
    def pair(cls, a, b, method='eye', direction='lr', centre=None):
        return cls([a, b], method, direction, centre)

    def with_centre(self, centre):
        return Registration(self.marks, self.method, self.direction, centre)

    def __repr__(self):
        return 'Registration(%r, %r, %r, centre=%r)' % (self.marks, self.method,
                                                        self.direction, self.centre)

    @property
    def a(self):
        return self.marks[0]

    @property
    def b(self):
        return self.marks[1]

    def named(self):
        return list(zip(MARK_NAMES, self.marks))

    # ------------------------------------------------------------------ flip
    def flip_axis(self):
        """('x', value) for a vertical flip line (direction 'lr'), ('y', value) for 'tb'."""
        lr = self.direction == 'lr'
        if self.centre is not None:
            return ('x', self.centre[0]) if lr else ('y', self.centre[1])
        if lr:
            value = self.a.x if self.method == 'pin' else (self.a.x + self.b.x) / 2.0
            return 'x', float(value)
        value = self.a.y if self.method == 'pin' else (self.a.y + self.b.y) / 2.0
        return 'y', float(value)

    def rotation_centre(self):
        if self.centre is not None:
            return self.centre
        xs, ys = [m.x for m in self.marks], [m.y for m in self.marks]
        return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0

    def mirror_geom(self, geom):
        kind, v = self.flip_axis()
        if kind == 'x':
            return scale(geom, -1, 1, origin=(v, 0))
        return scale(geom, 1, -1, origin=(0, v))

    def mirror_point(self, p):
        kind, v = self.flip_axis()
        if kind == 'x':
            return Mark(2 * v - p.x, p.y)
        return Mark(p.x, 2 * v - p.y)

    def constrain(self, mark):
        """Pin jig: marks A and B sit on the flip line. Here: project ``mark`` onto it."""
        if self.method != 'pin':
            return Mark(*mark)
        kind, v = self.flip_axis()
        return Mark(v, mark.y) if kind == 'x' else Mark(mark.x, v)

    # -------------------------------------------------------------- symmetry
    def symmetry(self, tol=1.0):
        """Names of the symmetries of the mark pattern: 'mirror' when mirroring about the
        flip line maps it onto itself, 'rotation' when a 180 degree turn about the board
        centre does (each within ``tol`` mm)."""
        out = []
        if _same_pattern(self.marks, [self.mirror_point(m) for m in self.marks], tol):
            out.append('mirror')
        cx, cy = self.rotation_centre()
        if _same_pattern(self.marks, [Mark(2 * cx - m.x, 2 * cy - m.y) for m in self.marks], tol):
            out.append('rotation')
        return out

    # ------------------------------------------------------------ validation
    def validate(self, board_poly, size=DEFAULT_SIZE, copper=None, holes=None, pours=None,
                 require_inside=True, gap=0.0):
        """(severity, message) problems.

        ``size``: MarkSize (or a bare drill diameter). Each mark (keep-out included, radius
        D / 2 + R + K) must be BOARD_CLEARANCE inside the board, or with ``require_inside``
        False (outside placement) BOARD_CLEARANCE clear of it (errors); None accepts either,
        mark by mark.

        ``copper``: [(side name, geometry)] in board coordinates, bottom copper unmirrored (the
        mark hole goes straight through). The keep-out plus ``gap`` (the isolation width, so
        no score line enters the keep-out) must be clear of copper on every side, and the
        keep-out clear of drill holes (errors). ``pours``: [(side, geometry)] copper pours; a
        mark may sit in a pour (its keep-out is burned bare, isolating the ring), but the
        keep-out plus ``gap`` must be fully inside the pour or fully clear of it.

        Fewer than 3 marks, or a symmetric pattern, is a warning; fewer than 2 an error."""
        size = as_size(size)
        problems = []
        n = len(self.marks)
        if n < 2:
            return [('error', 'At least two registration marks (A and B) are needed.')]
        if n < 3:
            problems.append(('warning', 'Only %d registration marks: use at least 3 so a wrong '
                             'flip or a board turned 180 degrees shows up.' % n))
        if math.hypot(self.a.x - self.b.x, self.a.y - self.b.y) < MIN_MARK_DISTANCE:
            problems.append(('error', 'Marks A and B must be at least %g mm apart.'
                             % MIN_MARK_DISTANCE))
        r = size.outer if size.drill > 0 else 0.0
        named = self.named()
        for i, (n1, m1) in enumerate(named):
            for n2, m2 in named[i + 1:]:
                if r > 0 and math.hypot(m1.x - m2.x, m1.y - m2.y) < 2 * r:
                    problems.append(('error', 'Marks %s and %s overlap.' % (n1, n2)))
        if n >= 3:
            sym = self.symmetry(symmetry_tolerance(size))
            if sym:
                problems.append(('warning', 'The mark pattern is %s: a wrong flip or a turned '
                                 'board would not show. Move one mark so the pattern is '
                                 'lopsided.' % ' and '.join(
                                     {'mirror': 'mirror symmetric about the flip line',
                                      'rotation': 'symmetric under a 180 degree turn'}[k]
                                     for k in sym)))
        inner = board_poly.buffer(-(BOARD_CLEARANCE - KEEPOUT_TOL))
        for name, m in named:
            centre = Point(m.x, m.y)
            disc = centre.buffer(r, 64) if r > 0 else centre
            inside = require_inside
            if inside is None:              # either way (a job without an outline layer)
                inside = board_poly.intersects(centre)
            if inside:
                if not board_poly.intersects(centre):
                    problems.append(('error', 'Mark %s is outside the board; this placement '
                                     'needs the marks inside the board outline.' % name))
                elif not inner.contains(disc):
                    problems.append(('error', 'Mark %s is too close to the board edge: keep '
                                     'the mark and its keep-out at least %g mm inside the board.'
                                     % (name, BOARD_CLEARANCE)))
            elif disc.buffer(BOARD_CLEARANCE - KEEPOUT_TOL).intersects(board_poly):
                problems.append(('error', 'Mark %s is not clear of the board: an outside mark '
                                 'and its keep-out must be at least %g mm off the board.'
                                 % (name, BOARD_CLEARANCE)))
            if r > 0:
                problems += _keepout_problems(name, m, size, copper, holes, pours, gap)
        if self.method == 'pin':
            kind, v = self.flip_axis()
            k = 0 if kind == 'x' else 1
            for name, m in named[:2]:
                if abs(m[k] - v) > PIN_TOLERANCE:
                    problems.append(('error', 'Pin jig: mark %s must lie on the flip line '
                                     '(%s = %g).' % (name, kind, round(v, 4))))
        return problems

    # ------------------------------------------------------------- placement
    @staticmethod
    def suggest(bounds, margin, method, direction, size=None, centre=None):
        """Four outside marks around ``bounds``. A and B sit on the board centre line along
        the flip axis, one beyond each end; C and D near two opposite far corners at
        different offsets, so the pattern is lopsided. Every mark (keep-out included) stays
        at least ``margin`` and at least BOARD_CLEARANCE off the board."""
        size = as_size(size if size is not None else DEFAULT_SIZE)
        minx, miny, maxx, maxy = bounds
        if centre is None:
            centre = ((minx + maxx) / 2.0, (miny + maxy) / 2.0)
        r = size.outer if size.drill > 0 else 0.0
        o = r + max(float(margin), BOARD_CLEARANCE)       # board edge -> mark centre
        tol = symmetry_tolerance(size)
        lr = direction == 'lr'
        # build the 'lr' pattern; for 'tb' swap x and y (a reflection keeps every property)
        if not lr:
            minx, miny, maxx, maxy = miny, minx, maxy, maxx
            centre = (centre[1], centre[0])
        cx = centre[0]
        h = maxy - miny
        k = max(2.0 * tol, 0.25 * h)
        # A and B at least MIN_MARK_DISTANCE apart, even beyond a small board
        o_ab = max(o, (MIN_MARK_DISTANCE - h) / 2.0 + 0.01)
        pts = [(cx, miny - o_ab), (cx, maxy + o_ab),         # A, B on the flip line
               (minx - o, maxy + o),                         # C: the far top-left corner
               (maxx + o, miny + k)]                         # D: right side, off the corner
        if not lr:
            pts = [(y, x) for x, y in pts]
            centre = (centre[1], centre[0])
        return Registration(pts, method, direction, centre)

    @staticmethod
    def free_area(board_poly, size, copper=None, holes=None, pours=None, gap=0.0):
        """Region where an inside mark CENTRE may go: the mark with its keep-out stays
        BOARD_CLEARANCE inside the board, the keep-out plus ``gap`` clear of copper (both
        sides) and pour edges, the keep-out clear of drill holes. May be empty."""
        size = as_size(size)
        r = size.outer
        area = board_poly.buffer(-(r + BOARD_CLEARANCE - KEEPOUT_TOL))
        cu = unary_union([g for _side, g in (copper or ()) if _nonempty(g)])
        if _nonempty(cu):
            area = area.difference(cu.buffer(r + gap - KEEPOUT_TOL, 32))
        if _nonempty(holes):
            area = area.difference(holes.buffer(r - KEEPOUT_TOL, 32))
        pour = unary_union([g for _side, g in (pours or ()) if _nonempty(g)])
        if _nonempty(pour):
            area = area.difference(pour.boundary.buffer(r + gap - KEEPOUT_TOL, 32))
        return area.buffer(-_INSIDE_INSET)

    @staticmethod
    def suggest_inside(board_poly, method, direction, size, copper=None, holes=None,
                       pours=None, gap=0.0, centre=None):
        """Marks inside the board in free space (see ``free_area``), at the given size.

        Returns ``(Registration, warnings)``. A and B: align by eye, the two free spots
        farthest apart; pin jig, the lowest and highest free spots on the flip line. C and
        D: the free spots farthest from the marks already placed, each picked so the
        pattern stays lopsided. Raises ValueError (with the largest mark size that would fit
        at least 3 marks) when fewer than 3 marks fit."""
        size = as_size(size)
        if size.drill <= 0:
            raise ValueError('Mark drill must be greater than zero.')
        if centre is None:
            b = board_poly.bounds
            centre = ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)
        reg = _place_inside(board_poly, method, direction, size, copper, holes, pours, gap,
                            centre)
        if reg is not None and len(reg.marks) >= 3:
            warnings = []
            if len(reg.marks) == 3:
                warnings.append('Only 3 registration marks fit inside the board at %s.'
                                % size.text())
            return reg, warnings
        found = 0 if reg is None else len(reg.marks)
        lo, hi = 0.0, 1.0
        for _ in range(_FIT_STEPS):
            mid = (lo + hi) / 2.0
            r = _place_inside(board_poly, method, direction, size.scaled(mid), copper, holes,
                              pours, gap, centre)
            if r is not None and len(r.marks) >= 3:
                lo = mid
            else:
                hi = mid
        what = ('no free spot for a mark' if found == 0 else
                'room for only %d mark%s' % (found, '' if found == 1 else 's'))
        if method == 'pin':
            what += ' (pin jig: A and B must sit on the flip line)'
        msg = 'Inside placement: %s at %s; at least 3 are needed.' % (what, size.text())
        if lo > 0.05:
            msg += (' The largest size that fits 3 marks is about %s (same proportions).'
                    % _round_down(size.scaled(lo)).text())
        else:
            msg += ' There is no free space for 3 marks even at a much smaller size.'
        raise ValueError(msg)


def _round_down(size):
    return MarkSize(*[math.floor(v * 100.0) / 100.0 for v in size])


def _place_inside(board_poly, method, direction, size, copper, holes, pours, gap, centre):
    """Registration with 0 (None), 2, 3 or 4 inside marks; None when A and B do not fit."""
    area = Registration.free_area(board_poly, size, copper, holes, pours, gap)
    if area.is_empty:
        return None
    lr = direction == 'lr'
    if method == 'pin':
        minx, miny, maxx, maxy = board_poly.bounds
        v = centre[0] if lr else centre[1]
        line = LineString([(v, miny - 1), (v, maxy + 1)] if lr else [(minx - 1, v), (maxx + 1, v)])
        ts = [c[1] if lr else c[0] for c in _coords(area.intersection(line))]
        if not ts or max(ts) - min(ts) < MIN_MARK_DISTANCE:
            return None
        a, b = ((Mark(v, min(ts)), Mark(v, max(ts))) if lr else
                (Mark(min(ts), v), Mark(max(ts), v)))
    else:
        pair = _farthest_pair(area)
        if pair is None or pair[0].distance(pair[1]) < MIN_MARK_DISTANCE:
            return None
        a, b = (_tidy(p, area) for p in pair)
    marks = [a, b]
    pts = _candidates(area)
    sep = 2.0 * size.outer + 0.1
    tol = symmetry_tolerance(size)
    for _ in range(2):                                     # C, then D
        pick = _next_mark(pts, marks, sep, tol, method, direction, centre)
        if pick is None:
            break
        marks.append(_tidy(Point(pick), area))
    return Registration(marks, method, direction, centre)


def _next_mark(pts, marks, sep, tol, method, direction, centre):
    """The candidate farthest from ``marks`` (at least ``sep`` away) that keeps the pattern
    lopsided, or None."""
    if len(pts) == 0:
        return None
    m = np.asarray([(p.x, p.y) for p in marks])
    d = np.sqrt(((pts[:, None, :] - m[None, :, :]) ** 2).sum(-1)).min(axis=1)
    order = np.argsort(-d)
    for i in order:
        if d[i] < sep:
            return None
        trial = Registration(marks + [Mark(*pts[i])], method, direction, centre)
        if not trial.symmetry(tol):
            return tuple(pts[i])
    return None


def _candidates(area):
    """Points of ``area``: a grid of at most _MAX_GRID_POINTS plus the area's vertices (its
    corners, where the marks spread farthest)."""
    minx, miny, maxx, maxy = area.bounds
    w, h = max(maxx - minx, 1e-6), max(maxy - miny, 1e-6)
    step = max(0.25, math.sqrt(w * h / _MAX_GRID_POINTS))
    xs = np.arange(minx, maxx + step / 2, step)
    ys = np.arange(miny, maxy + step / 2, step)
    gx, gy = np.meshgrid(xs, ys)
    gx, gy = gx.ravel(), gy.ravel()
    inside = shapely.contains_xy(area, gx, gy)
    grid = np.column_stack([gx[inside], gy[inside]])
    verts = np.asarray([c[:2] for c in _coords(area)], dtype=float).reshape(-1, 2)
    if len(verts):
        keep = shapely.contains_xy(area.buffer(1e-9), verts[:, 0], verts[:, 1])
        verts = verts[keep]
    return np.vstack([verts, grid]) if len(grid) else verts


def _same_pattern(p, q, tol):
    """True when every point of ``q`` is within ``tol`` of a distinct point of ``p``."""
    if len(p) != len(q):
        return False
    left = list(p)
    for b in q:
        best = None
        for i, a in enumerate(left):
            dd = math.hypot(a.x - b.x, a.y - b.y)
            if dd <= tol and (best is None or dd < best[0]):
                best = (dd, i)
        if best is None:
            return False
        left.pop(best[1])
    return True


def _farthest_pair(area):
    """(a, b) Points of ``area`` farthest apart (a = the lower-left one), or None. The
    farthest pair of a region is a pair of vertices of its convex hull."""
    hull = area.convex_hull
    pts = list(_coords(hull.exterior if hull.geom_type == 'Polygon' else hull))
    if len(pts) < 2:
        return None
    p = np.asarray(pts, dtype=float)[:, :2]
    d = p[:, None, :] - p[None, :, :]
    # on a tie prefer the lower-left / upper-right diagonal (dx * dy > 0)
    d2 = (d ** 2).sum(-1) + np.where(d[..., 0] * d[..., 1] > 0, 1e-6, 0.0)
    i, j = np.unravel_index(int(np.argmax(d2)), d2.shape)
    a, b = Point(p[i]), Point(p[j])
    if (b.x + b.y, b.y) < (a.x + a.y, a.y):
        a, b = b, a
    return a, b


def _keepout_problems(name, m, size, copper, holes, pours=None, gap=0.0):
    out = []
    r = size.outer
    c = Point(m.x, m.y)
    zone = c.buffer(r + gap - KEEPOUT_TOL, 64)
    for side, geom in copper or ():
        if _nonempty(geom) and zone.intersects(geom):
            out.append(('error', 'Mark %s: its keep-out (plus the %g mm isolation gap) is not '
                        'clear of the %s copper.' % (name, gap, side)))
    if _nonempty(holes) and c.buffer(r - KEEPOUT_TOL, 64).intersects(holes):
        out.append(('error', 'Mark %s: its keep-out overlaps a drill hole.' % name))
    for side, geom in pours or ():
        if _nonempty(geom) and zone.intersects(geom) and not geom.contains(zone):
            out.append(('error', 'Mark %s is on the edge of the %s copper pour: keep the mark '
                        'and its keep-out fully inside the pour or fully clear of it.'
                        % (name, side)))
    return out


def _nonempty(g):
    return g is not None and not g.is_empty


def _coords(g):
    if hasattr(g, 'geoms'):
        for part in g.geoms:
            yield from _coords(part)
    elif hasattr(g, 'exterior'):
        yield from g.exterior.coords
        for i in g.interiors:
            yield from i.coords
    elif hasattr(g, 'coords'):
        yield from g.coords


def _tidy(p, area):
    """Mark at ``p``, rounded to 0.01 mm when the rounded spot is still free."""
    q = Point(round(p.x, 2), round(p.y, 2))
    return Mark(q.x, q.y) if area.buffer(_INSIDE_INSET).contains(q) else Mark(p.x, p.y)
