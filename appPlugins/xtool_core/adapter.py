"""Pure helpers between FlatCAM objects and the xTool core (no Qt): layer-name guessing
and unit conversion at the plugin boundary."""
import os
import re

from shapely.affinity import scale

from .marks import mark_burn, mark_cross, mark_ring

NONE_LABEL = '(none)'

# role -> list of case-insensitive regexes, tried in order (KiCad names first, then
# Protel/Gerber-X2 file extensions and generic words)
_PATTERNS = {
    'top_copper': [r'f[._]cu', r'\.gtl$', r'top.*copper', r'copper.*top', r'\.cmp$'],
    'bottom_copper': [r'b[._]cu', r'\.gbl$', r'bottom.*copper', r'copper.*bottom', r'\.sol$'],
    'top_legend': [r'f[._]silk', r'\.gto$', r'top.*(silk|legend)', r'\.plc$'],
    'bottom_legend': [r'b[._]silk', r'\.gbo$', r'bottom.*(silk|legend)', r'\.pls$'],
    'outline': [r'edge[._]cuts', r'\.gm1$', r'\.gko$', r'outline', r'profile'],
    'top_mask': [r'f[._]mask', r'\.gts$', r'top.*(mask|stop)'],
    'bottom_mask': [r'b[._]mask', r'\.gbs$', r'bottom.*(mask|stop)'],
    'top_paste': [r'f[._]paste', r'\.gtp$', r'top.*paste'],
    'bottom_paste': [r'b[._]paste', r'\.gbp$', r'bottom.*paste'],
    # plated holes first: 'pth' must not pick the NPTH file
    'drills': [r'(?<![a-z])pth', r'(?<!n)pth', r'\.drl$', r'\.xln$', r'drill'],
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


GERBER_EXTS = ('.gbr', '.gtl', '.gbl', '.gto', '.gbo', '.gts', '.gbs', '.gtp', '.gbp', '.gm1',
               '.gko', '.ger', '.pho', '.art')
DRILL_EXTS = ('.drl', '.xln', '.exc')
# a Gerber with at least one draw / move / flash operation (KiCad writes empty B_Cu / B_Paste
# files for one-sided boards: header only)
_GERBER_OP = re.compile(r'D0?[123]\*')
# an Excellon hit: a coordinate line
_DRILL_XY = re.compile(r'^\s*X[-+]?[\d.]+|^\s*Y[-+]?[\d.]+', re.MULTILINE)


def _read_text(path, limit=4 * 1024 * 1024):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as fh:
            return fh.read(limit)
    except OSError:
        return ''


def gerber_has_features(path):
    """True when the Gerber file draws or flashes something."""
    return bool(_GERBER_OP.search(_read_text(path)))


def drill_has_hits(path):
    """True when the Excellon file has at least one coordinate (hole or slot)."""
    return bool(_DRILL_XY.search(_read_text(path)))


def kicad_layer_files(folder):
    """([gerber paths], [drill paths]) of a fabrication-output folder (KiCad 'Plot' output),
    sorted by name; empty layers are left out (they would not load)."""
    gerbers, drills = [], []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return gerbers, drills
    for n in names:
        p = os.path.join(folder, n)
        if not os.path.isfile(p):
            continue
        ext = os.path.splitext(n)[1].lower()
        if ext in GERBER_EXTS and gerber_has_features(p):
            gerbers.append(p)
        elif ext in DRILL_EXTS and drill_has_hits(p):
            drills.append(p)
    return gerbers, drills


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


def mark_label_shapes(name, mark, outer_mm, centre, factor):
    """[Polygons] of the letter ``name`` drawn beside a mark for the canvas, in app units
    (``factor`` = mm per app unit): on the side away from the board ``centre``, clear of the
    mark (radius ``outer_mm``), its height scaled with the mark (at least 1.6 mm)."""
    from .stroke_font import text_to_polygons
    h = max(1.6, 1.4 * outer_mm)
    w = h * 4.0 / 6.0
    gap = outer_mm + 0.4 * h
    x = mark.x + gap if mark.x >= centre[0] else mark.x - gap - w
    y = mark.y - h / 2.0
    g = geom_to_mm(text_to_polygons(name, h, (x, y)), 1.0 / factor)
    return [p for p in getattr(g, 'geoms', [g]) if p.geom_type == 'Polygon']


def mark_draw_shapes(mark, size_mm, factor):
    """([burned Polygons], [cross segments]) for canvas drawing, built in mm then scaled to
    app units (``factor`` = mm per app unit). ``size_mm``: (drill, ring, keep-out) or a bare
    drill diameter. The burn is the hole disc plus the keep-out annulus, returned as separate
    Polygons and the cross as separate LineStrings: neither canvas backend draws Shapely
    multi-geometries (VisPy skips them, matplotlib cannot iterate them)."""
    if not isinstance(size_mm, (tuple, list)):
        size_mm = (size_mm, 0.3, 0.5)
    burn = geom_to_mm(mark_burn(mark, *size_mm), 1.0 / factor)
    cross = geom_to_mm(mark_cross(mark, *size_mm), 1.0 / factor)
    polys = [p for p in getattr(burn, 'geoms', [burn]) if p.geom_type == 'Polygon']
    return polys, list(getattr(cross, 'geoms', [cross]))
