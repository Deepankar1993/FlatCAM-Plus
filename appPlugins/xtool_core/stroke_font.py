"""Tiny stroke font on a 4x6 grid, turned into polygons for laser engraving."""
from shapely.geometry import LineString, MultiPolygon
from shapely.ops import unary_union

_G = {
    '0': [[(0, 0), (4, 0), (4, 6), (0, 6), (0, 0)], [(0, 0), (4, 6)]],
    '1': [[(1, 5), (2, 6), (2, 0)], [(1, 0), (3, 0)]],
    '2': [[(0, 6), (4, 6), (4, 3), (0, 3), (0, 0), (4, 0)]],
    '3': [[(0, 6), (4, 6), (4, 0), (0, 0)], [(1, 3), (4, 3)]],
    '4': [[(0, 6), (0, 3), (4, 3)], [(4, 6), (4, 0)]],
    '5': [[(4, 6), (0, 6), (0, 3), (4, 3), (4, 0), (0, 0)]],
    '6': [[(4, 6), (0, 6), (0, 0), (4, 0), (4, 3), (0, 3)]],
    '7': [[(0, 6), (4, 6), (1, 0)]],
    '8': [[(0, 0), (4, 0), (4, 6), (0, 6), (0, 0)], [(0, 3), (4, 3)]],
    '9': [[(4, 3), (0, 3), (0, 6), (4, 6), (4, 0), (0, 0)]],
    '.': [[(1.5, 0), (2.5, 0)]],
    '-': [[(0, 3), (4, 3)]],
    ':': [[(2, 1), (2, 1.2)], [(2, 4.8), (2, 5)]],
    '/': [[(0, 0), (4, 6)]],
    'x': [[(0, 0), (4, 4)], [(0, 4), (4, 0)]],
    'm': [[(0, 0), (0, 4), (2, 3), (2, 0)], [(2, 3), (4, 4), (4, 0)]],
    'W': [[(0, 6), (1, 0), (2, 3), (3, 0), (4, 6)]],
    'G': [[(4, 6), (0, 6), (0, 0), (4, 0), (4, 3), (2, 3)]],
    'S': [[(4, 6), (0, 6), (0, 3), (4, 3), (4, 0), (0, 0)]],
    'D': [[(0, 0), (0, 6), (3, 6), (4, 5), (4, 1), (3, 0), (0, 0)]],
    ' ': [],
}
_ADVANCE = 5.0


def text_to_polygons(text, height, origin):
    """Glyph strokes buffered by height*0.06; returns a MultiPolygon."""
    s = height / 6.0
    r = height * 0.06
    ox, oy = origin
    shapes = []
    for i, ch in enumerate(text):
        for stroke in _G.get(ch, []):
            pts = [(ox + (i * _ADVANCE + x) * s, oy + y * s) for x, y in stroke]
            if pts[0] == pts[-1] and len(pts) == 2:
                pts[-1] = (pts[-1][0] + 1e-6, pts[-1][1])
            shapes.append(LineString(pts).buffer(r, 8))
    u = unary_union(shapes) if shapes else MultiPolygon()
    if u.geom_type == 'Polygon':
        return MultiPolygon([u])
    return u
