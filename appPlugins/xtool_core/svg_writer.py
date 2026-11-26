"""Plain, true-millimetre SVG writer (no transform/text/rect/style)."""
from dataclasses import dataclass
from typing import Any
from xml.sax.saxutils import quoteattr


@dataclass
class SvgOp:
    id: str
    colour: str
    geom: Any
    mode: str                      # 'fill' | 'stroke'
    stroke_width: float = 0.0


def _n(v):
    s = '%.4f' % v
    return '0.0000' if s == '-0.0000' else s


def _parts(geom):
    """Flatten any geometry into (polygons, lines)."""
    polys, lines = [], []
    stack = [geom]
    while stack:
        g = stack.pop()
        if g is None or g.is_empty:
            continue
        t = g.geom_type
        if t == 'Polygon':
            polys.append(g)
        elif t in ('LineString', 'LinearRing'):
            lines.append(g)
        elif hasattr(g, 'geoms'):
            stack.extend(g.geoms)
    return polys, lines


def write_svg(ops, frame):
    minx, miny, maxx, maxy = frame
    w, h = maxx - minx, maxy - miny

    def pt(c):
        return '%s %s' % (_n(c[0] - minx), _n(maxy - c[1]))

    def path(coords, close):
        c = list(coords)
        if close and len(c) > 1 and c[0] == c[-1]:
            c = c[:-1]
        d = 'M' + pt(c[0]) + ''.join('L' + pt(p) for p in c[1:])
        return d + ('Z' if close else '')

    groups = []
    for op in ops:
        polys, lines = _parts(op.geom)
        if op.mode == 'fill':
            segs = []
            for p in polys:
                segs.append(path(p.exterior.coords, True))
                segs.extend(path(r.coords, True) for r in p.interiors)
            attrs = 'fill="%s" stroke="none"' % op.colour
            pa = ' fill-rule="evenodd"'
        else:
            segs = [path(p.exterior.coords, True) for p in polys]
            segs += [path(p.coords, p.coords[0] == p.coords[-1]) for p in lines]
            segs += [path(r.coords, True) for p in polys for r in p.interiors]
            attrs = 'fill="none" stroke="%s" stroke-width="%s"' % (op.colour, _n(op.stroke_width))
            pa = ''
        if not segs:
            continue
        groups.append('<g id=%s %s><path%s d="%s"/></g>'
                      % (quoteattr(op.id), attrs, pa, ''.join(segs)))

    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
            'width="%smm" height="%smm" viewBox="0 0 %s %s">\n%s\n</svg>\n'
            % (_n(w), _n(h), _n(w), _n(h), '\n'.join(groups)))
