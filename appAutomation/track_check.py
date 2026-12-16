# ##########################################################
# FlatCAM Evo: copper too close / too thin for the tool    #
# Pure Python + Shapely. NO Qt. Unit-testable headlessly.  #
# MIT Licence                                              #
# ##########################################################
"""
Two checks of a copper layer against the tool that will isolate it:

* narrow gaps - two copper features closer than the bit or laser beam: the tool cannot pass
  between them, so the isolation joins them (a short) or skips the gap;
* thin tracks - copper narrower than a minimum width, which the cut or the laser kerf may
  eat away.

Each returns spots (x, y, width) in the layer's units, worst first.
"""
from shapely import STRtree, shortest_line, unary_union
from shapely.geometry import MultiPolygon, Polygon, GeometryCollection

# a feature counts as thin when what the check removes is at least this share of the width
_MIN_SPOT_SHARE = 0.25


def polygons(geom):
    """The polygons of a Gerber's solid_geometry (a geometry or a list of them)."""
    out = []
    stack = list(geom) if isinstance(geom, (list, tuple)) else [geom]
    while stack:
        g = stack.pop()
        if isinstance(g, (list, tuple)):
            stack.extend(g)
            continue
        if g is None or g.is_empty:
            continue
        if isinstance(g, Polygon):
            out.append(g)
        elif isinstance(g, (MultiPolygon, GeometryCollection)):
            stack.extend(g.geoms)
    return out


def copper_areas(geom):
    """Separate copper areas: overlapping pieces (pads, track segments) merged into one, so two
    pieces of the same net are never reported as a gap between each other."""
    return polygons(unary_union(polygons(geom)))


def narrow_gaps(polys, width, limit=500):
    """Pairs of separate copper features closer than ``width``: [(x, y, gap)], narrowest first.
    shortcut: a single feature folding back on itself (a U-shaped track) is not checked."""
    if width <= 0 or len(polys) < 2:
        return []
    tree = STRtree(polys)
    left, right = tree.query(polys, predicate='dwithin', distance=width)
    spots = []
    for i, j in zip(left.tolist(), right.tolist()):
        if i >= j:
            continue
        a, b = polys[i], polys[j]
        gap = a.distance(b)
        if gap >= width:
            continue
        if gap <= width * 1e-4:     # touching (or a hair apart: number noise) is one copper area
            continue
        line = shortest_line(a, b)
        (x0, y0), (x1, y1) = line.coords[0], line.coords[-1]
        spots.append(((x0 + x1) / 2, (y0 + y1) / 2, gap))
    spots.sort(key=lambda s: s[2])
    return _dedupe(spots, width, limit)


def thin_tracks(polys, min_width, limit=500):
    """Copper narrower than ``min_width``: [(x, y, min_width)], one spot per thin piece."""
    if min_width <= 0:
        return []
    r = min_width / 2.0 * (1 - 1e-3)       # a track exactly min_width wide is not "narrower"
    spots = []
    for p in polys:
        # an opening (shrink then grow) keeps everything at least min_width wide
        kept = p.buffer(-r, join_style='mitre').buffer(r, join_style='mitre')
        thin = p.difference(kept)
        for piece in polygons(thin):
            # corners of wide shapes leave slivers: a real thin track leaves a piece longer than wide
            if piece.area <= (min_width * _MIN_SPOT_SHARE) ** 2:
                continue
            minx, miny, maxx, maxy = piece.bounds
            if max(maxx - minx, maxy - miny) < min_width:
                continue
            c = piece.representative_point()
            spots.append((c.x, c.y, min_width))
    return _dedupe(spots, min_width, limit)


def _dedupe(spots, radius, limit):
    """Drop spots within ``radius`` of one already kept (one marker per place), at most ``limit``."""
    kept = []
    for s in spots:
        if all((s[0] - k[0]) ** 2 + (s[1] - k[1]) ** 2 >= radius * radius for k in kept):
            kept.append(s)
            if len(kept) >= limit:
                break
    return kept
