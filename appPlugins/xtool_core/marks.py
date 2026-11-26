"""Registration mark geometry (millimetres, board coordinates)."""
from shapely.geometry import Point, LineString, MultiLineString


def mark_ring(m, dia):
    """Annulus from diameter D to D + 1.0 centred on the mark."""
    return Point(m.x, m.y).buffer((dia + 1.0) / 2.0, 64).difference(
        Point(m.x, m.y).buffer(dia / 2.0, 64))


def mark_extent(m, dia):
    """Half-size of the crosshair (used for frame bounds)."""
    return (dia + 6.0) / 2.0


def mark_cross(m, dia):
    """Two lines of length D + 6, removed inside the D + 1 circle."""
    h = mark_extent(m, dia)
    cross = MultiLineString([[(m.x - h, m.y), (m.x + h, m.y)],
                             [(m.x, m.y - h), (m.x, m.y + h)]])
    return cross.difference(Point(m.x, m.y).buffer((dia + 1.0) / 2.0, 64))
