"""Registration marks A/B and the flip (mirror) geometry for two-sided xTool jobs."""
import math
from collections import namedtuple

from shapely.affinity import scale
from shapely.geometry import Point

from .marks import mark_cross, mark_extent

Mark = namedtuple('Mark', 'x y')

MIN_MARK_DISTANCE = 20.0   # mm
PIN_TOLERANCE = 0.01       # mm
BOARD_CLEARANCE = 1.0      # mm, kept between the board bounds and a suggested mark/crosshair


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
        """Smallest suggestion margin that keeps a mark of diameter ``mark_dia`` and its
        crosshair fully off the board bounds, with BOARD_CLEARANCE to spare.

        Pin jig: the mark sits on the board's centre line, so the crosshair arm pointing at the
        board (half-length (D + 6) / 2) must end BOARD_CLEARANCE before the board edge.
        Align by eye: the mark is offset diagonally from the corner by ``margin`` in X and Y.
        The crosshair arms run parallel to the board edges at distance ``margin`` (so
        margin >= BOARD_CLEARANCE) and the disc (radius D / 2) must clear the corner:
        margin * sqrt(2) >= D / 2 + BOARD_CLEARANCE."""
        if not mark_dia or mark_dia <= 0:
            return 0.0
        if method == 'pin':
            return mark_extent(None, mark_dia) + BOARD_CLEARANCE
        return max(BOARD_CLEARANCE, (mark_dia / 2.0 + BOARD_CLEARANCE) / math.sqrt(2.0))

    @staticmethod
    def suggest(bounds, margin, method, direction, mark_dia=None):
        """Marks outside ``bounds`` at ``margin``. With ``mark_dia`` the margin is raised to
        ``min_margin(method, mark_dia)`` when smaller, so the suggested marks and crosshairs never
        touch the board (pin jig: ``max(margin, (D + 6) / 2 + 1)``)."""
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

    def validate(self, board_poly, mark_dia=0.0):
        """(severity, message) problems. With ``mark_dia`` > 0 the whole mark disc (radius
        D / 2), not only its centre, must stay off ``board_poly`` (error), and a crosshair that
        crosses the board is a warning."""
        problems = []
        if math.hypot(self.a.x - self.b.x, self.a.y - self.b.y) < MIN_MARK_DISTANCE:
            problems.append(('error', 'Marks must be at least %g mm apart.' % MIN_MARK_DISTANCE))
        r = float(mark_dia) / 2.0 if mark_dia and mark_dia > 0 else 0.0
        for name, m in (('A', self.a), ('B', self.b)):
            centre = Point(m.x, m.y)
            if board_poly.intersects(centre):
                problems.append(('error', 'Mark %s lies inside the board.' % name))
            elif r > 0 and board_poly.intersects(centre.buffer(r, 64)):
                problems.append(('error', 'Mark %s (diameter %g mm) overlaps the board.'
                                 % (name, mark_dia)))
            elif r > 0 and board_poly.intersects(mark_cross(m, mark_dia)):
                problems.append(('warning', 'The crosshair of mark %s crosses the board.' % name))
        if self.method == 'pin':
            coord = 0 if self.direction == 'lr' else 1
            if abs(self.a[coord] - self.b[coord]) > PIN_TOLERANCE:
                problems.append(('error', 'Pin marks must lie on a common flip axis.'))
        return problems
