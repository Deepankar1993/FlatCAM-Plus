"""Hybrid isolation: filled clearance rings around pads, parallel lines along traces.

All geometry is in millimetres.
"""
from collections import namedtuple

from shapely.geometry import (Point, Polygon, LinearRing, MultiPolygon, MultiLineString,
                              LineString, box)
from shapely.ops import unary_union, linemerge
from shapely.strtree import STRtree

CopperParts = namedtuple('CopperParts', ['pads', 'copper', 'n_flash_pads', 'n_region_pads'])

# v1 heuristic: a region smaller than this (mm^2) is "pad-like"
REGION_PAD_MAX_AREA = 25.0
# Every offset pass uses round joins: a mitred corner would push the laser into the copper.
JOIN = 'round'
# A score line closer than this (mm) to another one is dropped (double burn, browning).
MIN_SCORE_SPACING = 0.02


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


def split_pours(tools):
    """(pours, other copper) of Gerber ``tools``: pours are filled regions of at least
    REGION_PAD_MAX_AREA mm^2 (ground fills); everything else (pads, traces, small regions)
    is "other". Each is a geometry, empty Polygon when there is none."""
    pours, other = [], []
    for ap in (tools or {}).values():
        is_reg = ap.get('type') == 'REG'
        for el in ap.get('geometry', []):
            solid = el.get('solid')
            if solid is None or solid.is_empty:
                continue
            (pours if is_reg and solid.area >= REGION_PAD_MAX_AREA else other).append(solid)
    return (unary_union(pours) if pours else Polygon(),
            unary_union(other) if other else Polygon())


def pad_rings(parts, s):
    """Clearance rings: each pad grown by ``gap`` minus all copper, unioned."""
    if parts.pads.is_empty:
        return MultiPolygon()
    pieces = []
    for pad in getattr(parts.pads, 'geoms', [parts.pads]):
        zone = pad.buffer(s.gap, join_style=JOIN)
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
    """n concentric boundaries of copper grown by kerf + width/2 + i*step (round joins),
    outside the pad zone."""
    if parts.copper.is_empty:
        return MultiLineString()
    zone = parts.pads.buffer(s.gap, join_style=JOIN) if not parts.pads.is_empty else None
    kerf = getattr(s, 'kerf', 0.0) or 0.0
    lines = []
    for i in range(s.n_trace_lines()):
        grown = parts.copper.buffer(kerf + s.line_width / 2 + i * s.step, join_style=JOIN)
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


def _line_parts(geom):
    return [g for g in getattr(geom, 'geoms', [geom])
            if g is not None and not g.is_empty and g.geom_type in ('LineString', 'LinearRing')]


def drop_close_lines(geom, min_dist=MIN_SCORE_SPACING):
    """Score lines of ``geom`` with every part closer than ``min_dist`` to an earlier line
    removed (earlier lines are kept; leftover fragments shorter than ``min_dist`` go too)."""
    lines = [LineString(g.coords) for g in _line_parts(geom)]
    if len(lines) < 2:
        return MultiLineString(lines)
    tree = STRtree(lines)
    kept = [None] * len(lines)
    for i, ln in enumerate(lines):
        cur = ln
        for j in sorted(int(k) for k in tree.query(ln, predicate='dwithin', distance=min_dist)):
            if j >= i or kept[j] is None or cur.is_empty:
                continue
            if cur.distance(kept[j]) < min_dist:
                cur = cur.difference(kept[j].buffer(min_dist, join_style=JOIN))
        pieces = [g for g in _line_parts(cur) if g.length >= min_dist]
        kept[i] = MultiLineString(pieces) if len(pieces) > 1 else (pieces[0] if pieces else None)
    out = []
    for g in kept:
        if g is not None:
            out.extend(_line_parts(g))
    return MultiLineString(out)


def edge_band(board_poly, pours, other, s, keep_out=None):
    """Bare (no copper) board area to be cleared completely when the layer has a copper pour:
    the band between the pour and the board outline AND every void inside the pour (e.g. a
    gap between traces too narrow for the fill), so no floating copper is left where the
    Gerber has none. It starts half a line inside the reach of the trace isolation lines
    (kerf + gap) around the pours and around all other copper, and leaves out ``keep_out``
    (e.g. the registration marks). Empty when there is no board polygon or no pour (a board
    without a pour would be engraved almost entirely)."""
    if board_poly is None or board_poly.is_empty or pours is None or pours.is_empty:
        return MultiPolygon()
    d = max(getattr(s, 'kerf', 0.0) + s.gap - s.line_width / 2.0, 0.0)
    solid = pours
    if other is not None and not other.is_empty:
        solid = unary_union([solid, other])
    band = board_poly.difference(solid.buffer(d, join_style=JOIN))
    if keep_out is not None and not keep_out.is_empty:
        band = band.difference(keep_out)
    polys = [g for g in getattr(band, 'geoms', [band])
             if g.geom_type == 'Polygon' and g.area > 1e-6]
    return MultiPolygon(polys)
