"""Registration mark geometry (millimetres, board coordinates)."""
from shapely.geometry import Point, MultiLineString

# Width of the laser-opened ring around the (unburned) mark dot, mm.
MARK_RING_WIDTH = 0.5


def mark_outer_radius(dia):
    """Outer radius of the mark ring: D / 2 + MARK_RING_WIDTH."""
    return dia / 2.0 + MARK_RING_WIDTH


def mark_ring(m, dia):
    """Annulus from diameter D to D + 2 * MARK_RING_WIDTH centred on the mark."""
    return Point(m.x, m.y).buffer(mark_outer_radius(dia), 64).difference(
        Point(m.x, m.y).buffer(dia / 2.0, 64))


def mark_extent(m, dia):
    """Half-size of what the files draw for a mark: the ring (no crosshair is written)."""
    return mark_outer_radius(dia)


def mark_cross(m, dia):
    """Two lines of length D + 6, removed inside the D + 1 circle. Only drawn on the FlatCAM
    canvas as a visual aid; never written to the laser files."""
    h = (dia + 6.0) / 2.0
    cross = MultiLineString([[(m.x - h, m.y), (m.x + h, m.y)],
                             [(m.x, m.y - h), (m.x, m.y + h)]])
    return cross.difference(Point(m.x, m.y).buffer((dia + 1.0) / 2.0, 64))
