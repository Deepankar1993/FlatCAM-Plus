"""Pure helpers between FlatCAM objects and the xTool core (no Qt): layer-name guessing
and unit conversion at the plugin boundary."""
import re

from shapely.affinity import scale

from .marks import mark_cross, mark_ring

NONE_LABEL = '(none)'

# role -> list of case-insensitive regexes, tried in order (KiCad names first, then
# Protel/Gerber-X2 file extensions and generic words)
_PATTERNS = {
    'top_copper': [r'f[._]cu', r'\.gtl$', r'top.*copper', r'copper.*top', r'\.cmp$'],
    'bottom_copper': [r'b[._]cu', r'\.gbl$', r'bottom.*copper', r'copper.*bottom', r'\.sol$'],
    'top_legend': [r'f[._]silk', r'\.gto$', r'top.*(silk|legend)', r'\.plc$'],
    'bottom_legend': [r'b[._]silk', r'\.gbo$', r'bottom.*(silk|legend)', r'\.pls$'],
    'outline': [r'edge[._]cuts', r'\.gm1$', r'\.gko$', r'outline', r'profile'],
    'drills': [r'pth', r'\.drl$', r'\.xln$', r'drill'],
}


def guess_layers(gerber_names, excellon_names):
    """Return {role: name or None} guessed from file/object names."""
    out = {}
    for role, pats in _PATTERNS.items():
        pool = excellon_names if role == 'drills' else gerber_names
        found = None
        for pat in pats:
            for n in pool:
                if re.search(pat, n, re.IGNORECASE):
                    found = n
                    break
            if found:
                break
        out[role] = found
    return out


def geom_to_mm(geom, factor):
    """Scale a shapely geometry about the origin by ``factor`` (1.0 returns it as is)."""
    if geom is None or factor == 1.0:
        return geom
    return scale(geom, factor, factor, origin=(0, 0))


def tools_to_mm(tools, factor):
    """Copy of a GerberObject.tools dict with every solid/follow geometry scaled."""
    if not tools or factor == 1.0:
        return tools
    out = {}
    for key, ap in tools.items():
        new_ap = {k: v for k, v in ap.items() if k != 'geometry'}
        new_ap['geometry'] = []
        for el in ap.get('geometry', []):
            new_el = dict(el)
            for k in ('solid', 'follow'):
                if new_el.get(k) is not None:
                    new_el[k] = scale(new_el[k], factor, factor, origin=(0, 0))
            new_ap['geometry'].append(new_el)
        out[key] = new_ap
    return out


def mark_draw_shapes(mark, dia_mm, factor):
    """(ring, [cross segments]) for canvas drawing, built in mm then scaled to app units
    (``factor`` = mm per app unit). Segments are separate LineStrings because the legacy
    matplotlib collection cannot iterate Shapely 2 multi-geometries."""
    ring = geom_to_mm(mark_ring(mark, dia_mm), 1.0 / factor)
    cross = geom_to_mm(mark_cross(mark, dia_mm), 1.0 / factor)
    return ring, list(getattr(cross, 'geoms', [cross]))
