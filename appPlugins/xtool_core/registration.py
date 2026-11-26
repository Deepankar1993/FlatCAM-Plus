"""Registration marks A/B and the flip (mirror) geometry for two-sided xTool jobs."""
import math
from collections import namedtuple

from shapely.affinity import scale
from shapely.geometry import Point

Mark = namedtuple('Mark', 'x y')

MIN_MARK_DISTANCE = 20.0   # mm
PIN_TOLERANCE = 0.01       # mm


class Registration:
    def __init__(self, a, b, method, direction):
        self.a = Mark(*a)
        self.b = Mark(*b)
        self.method = method
        self.direction = direction

    def __repr__(self):
        return 'Registration(%r, %r, %r, %r)' % (self.a, self.b, self.method, self.direction)

    @staticmethod
    def suggest(bounds, margin, method, direction):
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

    def validate(self, board_poly):
        problems = []
        if math.hypot(self.a.x - self.b.x, self.a.y - self.b.y) < MIN_MARK_DISTANCE:
            problems.append(('error', 'Marks must be at least %g mm apart.' % MIN_MARK_DISTANCE))
        for name, m in (('A', self.a), ('B', self.b)):
            if board_poly.intersects(Point(m.x, m.y)):
                problems.append(('error', 'Mark %s lies inside the board.' % name))
        if self.method == 'pin':
            coord = 0 if self.direction == 'lr' else 1
            if abs(self.a[coord] - self.b[coord]) > PIN_TOLERANCE:
                problems.append(('error', 'Pin marks must lie on a common flip axis.'))
        return problems
