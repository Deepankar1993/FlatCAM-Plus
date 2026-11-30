"""Registration mark geometry (millimetres, board coordinates).

A mark is a copper ring around a drilled hole, with a bare keep-out around the ring:

    hole      radius  D / 2                      (laser-burned: the etch leaves a bare centre
                                                  dot that starts the drill)
    ring      D / 2 .. D / 2 + R                 (copper, kept)
    keep-out  D / 2 + R .. D / 2 + R + K         (laser-burned bare)

D = mark drill, R = copper ring width, K = keep-out (defaults 0.8 / 0.3 / 0.5 mm).
"""
from shapely.geometry import Point, MultiLineString

DEFAULT_MARK_DRILL = 0.8
DEFAULT_MARK_RING = 0.3
DEFAULT_MARK_KEEPOUT = 0.5
# below these a warning is raised (still allowed)
MIN_SAFE_RING = 0.3      # etching may eat a thinner ring away
MIN_SAFE_DRILL = 0.8     # a thinner alignment pin can bend

_RES = 64


def ring_radius(dia, ring=DEFAULT_MARK_RING):
    """Outer radius of the copper ring."""
    return dia / 2.0 + ring


def mark_outer_radius(dia, ring=DEFAULT_MARK_RING, keepout=DEFAULT_MARK_KEEPOUT):
    """Outer radius of the whole mark, keep-out included: D / 2 + R + K."""
    return dia / 2.0 + ring + keepout


def mark_burn(m, dia, ring=DEFAULT_MARK_RING, keepout=DEFAULT_MARK_KEEPOUT):
    """What the laser burns for one mark: the hole disc plus the keep-out annulus."""
    c = Point(m.x, m.y)
    hole = c.buffer(dia / 2.0, _RES)
    keep = c.buffer(mark_outer_radius(dia, ring, keepout), _RES).difference(
        c.buffer(ring_radius(dia, ring), _RES))
    return hole.union(keep) if keepout > 0 else hole


def mark_ring(m, dia, ring=DEFAULT_MARK_RING):
    """The copper ring left around the hole."""
    c = Point(m.x, m.y)
    return c.buffer(ring_radius(dia, ring), _RES).difference(c.buffer(dia / 2.0, _RES))


def mark_extent(m, dia, ring=DEFAULT_MARK_RING, keepout=DEFAULT_MARK_KEEPOUT):
    """Half-size of what the files draw for a mark."""
    return mark_outer_radius(dia, ring, keepout)


def mark_cross(m, dia, ring=DEFAULT_MARK_RING, keepout=DEFAULT_MARK_KEEPOUT):
    """Crosshair through the mark, removed inside the mark. Only drawn on the FlatCAM canvas
    as a visual aid; never written to the laser files."""
    r = mark_outer_radius(dia, ring, keepout)
    h = r + 2.0
    cross = MultiLineString([[(m.x - h, m.y), (m.x + h, m.y)],
                             [(m.x, m.y - h), (m.x, m.y + h)]])
    return cross.difference(Point(m.x, m.y).buffer(r, _RES))
