"""Registration marks A/B and the flip (mirror) geometry for two-sided xTool jobs."""
import math
from collections import namedtuple

import numpy as np

from shapely.affinity import scale
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

from .marks import mark_outer_radius

Mark = namedtuple('Mark', 'x y')

MIN_MARK_DISTANCE = 20.0   # mm
PIN_TOLERANCE = 0.01       # mm
BOARD_CLEARANCE = 1.0      # mm, kept between the board edge and the outer edge of a mark ring
# A mark ring closer than this to copper or to a drill hole is an error: the mark hole is drilled
# straight through the board and the laser opens the paint for its ring.
MARK_COPPER_CLEARANCE = 1.0
# Slack (mm) on both keep-outs, so a KiCad keep-out circle of exactly D + 2*0.5 + 2*1.0 (whose
# polygon edges sit slightly inside the true circle) still counts as room for a mark.
KEEPOUT_TOL = 0.05
_INSIDE_INSET = 0.02       # mm, keeps a suggested inside mark strictly within its free area
_PIN_AXIS_STEP = 0.5       # mm, spacing of the flip axes tried for an inside pin-jig suggestion


class Registration:
    def __init__(self, a, b, method, direction):
        self.a = Mark(*a)
        self.b = Mark(*b)
        self.method = method
        self.direction = direction

    def __repr__(self):
        return 'Registration(%r, %r, %r, %r)' % (self.a, self.b, self.method, self.direction)

    @staticmethod
    def min_margin(method, mark_dia):
        """Smallest suggestion margin that keeps a mark of diameter ``mark_dia`` and its ring
        fully off the board bounds, with BOARD_CLEARANCE to spare (outside marks only; a board
        job cannot export them, its SVG frame being the board outline).

        Pin jig: the mark sits on the board's centre line, so the ring (radius D / 2 + 0.5)
        must end BOARD_CLEARANCE before the board edge.
        Align by eye: the mark is offset diagonally from the corner by ``margin`` in X and Y:
        margin >= BOARD_CLEARANCE and margin * sqrt(2) >= ring radius + BOARD_CLEARANCE."""
        if not mark_dia or mark_dia <= 0:
            return 0.0
        if method == 'pin':
            return mark_outer_radius(mark_dia) + BOARD_CLEARANCE
        return max(BOARD_CLEARANCE,
                   (mark_outer_radius(mark_dia) + BOARD_CLEARANCE) / math.sqrt(2.0))

    @staticmethod
    def suggest(bounds, margin, method, direction, mark_dia=None):
        """Marks outside ``bounds`` at ``margin``. With ``mark_dia`` the margin is raised to
        ``min_margin(method, mark_dia)`` when smaller, so the suggested mark rings never touch
        the board. Board jobs need inside marks (see ``suggest_inside``); this is the fallback
        and what the test patterns use."""
        if mark_dia:
            margin = max(float(margin), Registration.min_margin(method, mark_dia))
        minx, miny, maxx, maxy = bounds
        cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0
        if method == 'eye':
            a = Mark(minx - margin, miny - margin)
            b = Mark(maxx + margin, maxy + margin)
        elif direction == 'lr':
            a = Mark(cx, miny - margin)
            b = Mark(cx, maxy + margin)
        else:
            a = Mark(minx - margin, cy)
            b = Mark(maxx + margin, cy)
        return Registration(a, b, method, direction)

    def flip_axis(self):
        """('x', value) for a vertical flip line (direction 'lr'), ('y', value) for 'tb'."""
        if self.direction == 'lr':
            value = self.a.x if self.method == 'pin' else (self.a.x + self.b.x) / 2.0
            return 'x', float(value)
        value = self.a.y if self.method == 'pin' else (self.a.y + self.b.y) / 2.0
        return 'y', float(value)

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
        """Pin mode: project a mark onto the flip axis. Eye mode: unchanged."""
        if self.method != 'pin':
            return Mark(*mark)
        kind, v = self.flip_axis()
        return Mark(v, mark.y) if kind == 'x' else Mark(mark.x, v)

    def validate(self, board_poly, mark_dia=0.0, copper=None, holes=None, pours=None,
                 require_inside=True):
        """(severity, message) problems. Both marks must be inside the board: the SVG frame is
        the board outline, so a mark outside it would not be burned (error). With
        ``require_inside`` False (a job without an outline layer, whose frame grows to take in
        the marks) a mark may also sit fully outside the board, its ring clear of it.

        With ``mark_dia`` > 0 the mark ring (radius D / 2 + 0.5) must lie inside the board with
        BOARD_CLEARANCE to the edge (error otherwise).

        ``copper``: [(side name, geometry)] in board coordinates, bottom copper unmirrored (the
        mark hole goes straight through). A ring within MARK_COPPER_CLEARANCE of copper is an
        error. ``holes``: drill-hole geometry; a ring within MARK_COPPER_CLEARANCE of a hole is
        an error. ``pours``: [(side name, geometry)] copper pours (ground fills), not part of
        ``copper``. A mark may sit in a pour - drilling and etching a small ring in a ground
        fill is harmless - but its ring grown by MARK_COPPER_CLEARANCE must be fully inside the
        pour or fully clear of it. Both keep-outs allow KEEPOUT_TOL of slack."""
        problems = []
        if math.hypot(self.a.x - self.b.x, self.a.y - self.b.y) < MIN_MARK_DISTANCE:
            problems.append(('error', 'Marks must be at least %g mm apart.' % MIN_MARK_DISTANCE))
        r = mark_outer_radius(float(mark_dia)) if mark_dia and mark_dia > 0 else 0.0
        inner = board_poly.buffer(-(BOARD_CLEARANCE - KEEPOUT_TOL))
        for name, m in (('A', self.a), ('B', self.b)):
            centre = Point(m.x, m.y)
            disc = centre.buffer(r, 64) if r > 0 else centre
            if not board_poly.intersects(centre):
                if require_inside:
                    problems.append(('error', 'Mark %s is outside the board: the SVG frame is the '
                                     'board outline, so the marks must be inside it.' % name))
                elif board_poly.intersects(disc):
                    problems.append(('error', 'Mark %s (diameter %g mm) overlaps the board edge: '
                                     'move it inside the board or fully outside.'
                                     % (name, mark_dia or 0.0)))
            elif not inner.contains(disc):
                problems.append(('error', 'Mark %s (diameter %g mm) is too close to the board '
                                 'edge: keep its ring at least %g mm inside the board.'
                                 % (name, mark_dia or 0.0, BOARD_CLEARANCE)))
            if r > 0:
                problems += _keepout_problems(name, m, mark_dia, copper, holes, pours)
        if self.method == 'pin':
            coord = 0 if self.direction == 'lr' else 1
            if abs(self.a[coord] - self.b[coord]) > PIN_TOLERANCE:
                problems.append(('error', 'Pin marks must lie on a common flip axis.'))
        return problems

    @staticmethod
    def free_area(board_poly, mark_dia, copper=None, holes=None, pours=None):
        """Region where an inside mark CENTRE may go: its ring (radius D / 2 + 0.5) stays
        BOARD_CLEARANCE inside the board and MARK_COPPER_CLEARANCE off copper and drill holes.
        Pours are usable space, but the ring + MARK_COPPER_CLEARANCE may not cross a pour edge.
        Both keep-outs allow KEEPOUT_TOL of slack. May be empty."""
        r = mark_outer_radius(mark_dia)
        keep = r + MARK_COPPER_CLEARANCE - KEEPOUT_TOL
        area = board_poly.buffer(-(r + BOARD_CLEARANCE - KEEPOUT_TOL))
        cu = unary_union([g for _side, g in (copper or ()) if _nonempty(g)])
        if _nonempty(cu):
            area = area.difference(cu.buffer(keep, 32))
        if _nonempty(holes):
            area = area.difference(holes.buffer(keep, 32))
        pour = unary_union([g for _side, g in (pours or ()) if _nonempty(g)])
        if _nonempty(pour):
            area = area.difference(pour.boundary.buffer(keep, 32))
        return area.buffer(-_INSIDE_INSET)

    @staticmethod
    def suggest_inside(board_poly, method, direction, mark_dia, copper=None, holes=None,
                       pours=None):
        """Marks inside the board in free space (see ``free_area``), or None when there is no
        room for two marks at least MIN_MARK_DISTANCE apart.

        Align by eye: the two free spots farthest apart (diagonally opposite on a clear board;
        on a tie the lower-left / upper-right diagonal wins); A is the lower-left one.
        Pin jig: the lowest and highest free spots on one flip axis; axes are tried outward
        from the board centre and the one with the widest mark spacing wins."""
        if not mark_dia or mark_dia <= 0:
            return None
        area = Registration.free_area(board_poly, mark_dia, copper, holes, pours)
        if area.is_empty:
            return None
        minx, miny, maxx, maxy = board_poly.bounds
        if method == 'eye':
            pair = _farthest_pair(area)
            if pair is None:
                return None
            a, b = pair
            if a.distance(b) < MIN_MARK_DISTANCE:
                return None
            return Registration(_tidy(a, area), _tidy(b, area), method, direction)

        lr = direction == 'lr'
        lo, hi = (minx, maxx) if lr else (miny, maxy)
        centre = (lo + hi) / 2.0
        best = None
        for i in range(int((hi - lo) / 2.0 / _PIN_AXIS_STEP) + 1):
            for v in ((centre,) if i == 0 else (centre - i * _PIN_AXIS_STEP,
                                                centre + i * _PIN_AXIS_STEP)):
                line = LineString([(v, miny - 1), (v, maxy + 1)] if lr
                                  else [(minx - 1, v), (maxx + 1, v)])
                ts = [c[1] if lr else c[0] for c in _coords(area.intersection(line))]
                if not ts:
                    continue
                span = max(ts) - min(ts)
                if span >= MIN_MARK_DISTANCE and (best is None or span > best[0] + 1e-9):
                    best = (span, v, min(ts), max(ts))
        if best is None:
            return None
        _span, v, t0, t1 = best
        a, b = (Mark(v, t0), Mark(v, t1)) if lr else (Mark(t0, v), Mark(t1, v))
        return Registration(a, b, method, direction)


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


def _keepout_problems(name, m, mark_dia, copper, holes, pours=None):
    out = []
    zone = Point(m.x, m.y).buffer(
        mark_outer_radius(mark_dia) + MARK_COPPER_CLEARANCE - KEEPOUT_TOL, 64)
    for side, geom in copper or ():
        if not _nonempty(geom):
            continue
        if zone.intersects(geom):
            out.append(('error', 'Mark %s is within %g mm of the %s copper.'
                        % (name, MARK_COPPER_CLEARANCE, side)))
    if _nonempty(holes) and zone.intersects(holes):
        out.append(('error', 'Mark %s is within %g mm of a drill hole.'
                    % (name, MARK_COPPER_CLEARANCE)))
    for side, geom in pours or ():
        if _nonempty(geom) and zone.intersects(geom) and not geom.contains(zone):
            out.append(('error', 'Mark %s is on the edge of the %s copper pour: keep it %g mm '
                        'inside the pour or %g mm clear of it.'
                        % (name, side, MARK_COPPER_CLEARANCE, MARK_COPPER_CLEARANCE)))
    return out


def _nonempty(g):
    return g is not None and not g.is_empty


def _coords(g):
    if hasattr(g, 'geoms'):
        for part in g.geoms:
            yield from _coords(part)
    elif hasattr(g, 'coords'):
        yield from g.coords


def _tidy(p, area):
    """Mark at ``p``, rounded to 0.01 mm when the rounded spot is still free."""
    q = Point(round(p.x, 2), round(p.y, 2))
    return Mark(q.x, q.y) if area.buffer(_INSIDE_INSET).contains(q) else Mark(p.x, p.y)

