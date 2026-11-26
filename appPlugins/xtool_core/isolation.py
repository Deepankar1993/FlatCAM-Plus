"""Hybrid isolation: filled clearance rings around pads, parallel lines along traces.

All geometry is in millimetres.
"""
from collections import namedtuple

from shapely.geometry import (Point, Polygon, LinearRing, MultiPolygon, MultiLineString,
                              LineString, box)
from shapely.ops import unary_union, linemerge

CopperParts = namedtuple('CopperParts', ['pads', 'copper', 'n_flash_pads', 'n_region_pads'])

# v1 heuristic: a region smaller than this (mm^2) is "pad-like"
REGION_PAD_MAX_AREA = 25.0


def classify_copper(tools):
    """Split Gerber ``tools`` (GerberObject.tools shape) into pads and total copper."""
    solids = []
    pad_solids = []
    n_flash = 0
    n_region = 0
    for ap in tools.values():
        is_reg = ap.get('type') == 'REG'
        for el in ap.get('geometry', []):
            solid = el.get('solid')
            if solid is None or solid.is_empty:
                continue
            solids.append(solid)
            follow = el.get('follow')
            if isinstance(follow, Point):
                n_flash += 1
                pad_solids.append(solid)
            elif is_reg and isinstance(follow, (Polygon, LinearRing)) \
                    and solid.area < REGION_PAD_MAX_AREA:
                n_region += 1
    copper = unary_union(solids) if solids else Polygon()
    pads = unary_union(pad_solids) if pad_solids else Polygon()
    return CopperParts(pads, copper, n_flash, n_region)


def pad_rings(parts, s):
    """Clearance rings: each pad grown by ``gap`` minus all copper, unioned."""
    if parts.pads.is_empty:
        return MultiPolygon()
    pieces = []
    for pad in getattr(parts.pads, 'geoms', [parts.pads]):
        zone = pad.buffer(s.gap)
        ring = zone.difference(parts.copper.intersection(box(*zone.bounds)))
        if not ring.is_empty:
            pieces.append(ring)
    out = unary_union(pieces) if pieces else MultiPolygon()
    polys = [g for g in getattr(out, 'geoms', [out])
             if g.geom_type == 'Polygon' and not g.is_empty]
    return MultiPolygon(polys)


def _boundary_lines(geom):
    for poly in getattr(geom, 'geoms', [geom]):
        if poly.is_empty or poly.geom_type != 'Polygon':
            continue
        yield LineString(poly.exterior.coords)
        for inter in poly.interiors:
            yield LineString(inter.coords)


def trace_lines(parts, s):
    """n concentric boundaries of copper grown by width/2 + i*step, outside the pad zone."""
    if parts.copper.is_empty:
        return MultiLineString()
    zone = parts.pads.buffer(s.gap) if not parts.pads.is_empty else None
    lines = []
    for i in range(s.n_trace_lines()):
        grown = parts.copper.buffer(s.line_width / 2 + i * s.step)
        for ln in _boundary_lines(grown):
            if zone is not None:
                ln = ln.difference(zone)
            if ln.is_empty:
                continue
            pieces = [g for g in getattr(ln, 'geoms', [ln])
                      if g.geom_type == 'LineString' and g.length > 0]
            if len(pieces) > 1:
                merged = linemerge(pieces)
                pieces = [g for g in getattr(merged, 'geoms', [merged])
                          if g.geom_type == 'LineString']
            lines.extend(pieces)
    return MultiLineString(lines)
