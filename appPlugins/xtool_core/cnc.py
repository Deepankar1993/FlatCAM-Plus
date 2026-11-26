"""Pure helpers for the xTool CNC export (drill / outline G-code). No Qt.

Everything here works in millimetres with mark A as the G-code origin.
"""
from shapely.affinity import translate
from shapely.geometry import LineString, Point

from .job import alignment_preamble, outline_polygon

# Preprocessors known to have no M0 (program pause): the pause becomes a long dwell.
_DWELL_PP = ('roland', 'hpgl')
# Preprocessors where M0 may not pause the machine: keep M0 but warn.
_WARN_PP = ('laser', 'marlin')
DWELL_SECONDS = 30


def to_mm_factor(units):
    """Multiply app units by this to get millimetres."""
    return 25.4 if str(units).upper() == 'IN' else 1.0


def scale_tools_dict(tools, f):
    """Copy of an Excellon ``tools`` dict with tool diameters and drill points scaled by ``f``."""
    out = {}
    for key, t in tools.items():
        new_t = dict(t)
        new_t['tooldia'] = float(t['tooldia']) * f
        new_t['drills'] = [Point(p.x * f, p.y * f) for p in t.get('drills', [])]
        new_t['slots'] = list(t.get('slots', []))
        new_t['solid_geometry'] = list(t.get('solid_geometry', []))
        out[key] = new_t
    return out


def _tool(dia, pts, ox, oy):
    return {'tooldia': float(dia), 'drills': [Point(p.x + ox, p.y + oy) for p in pts],
            'slots': [], 'solid_geometry': []}


def marks_excellon_tools(reg, dia, board_drills, offset, marks_only=False):
    """Excellon ``tools`` dict: tool 1 = the two marks at ``dia``, then the board drills
    (``[(dia, [Mark, ...]), ...]``). Every point is translated by ``offset``
    (normally ``(-a.x, -a.y)`` so mark A lands on the origin)."""
    ox, oy = offset
    tools = {1: _tool(dia, (reg.a, reg.b), ox, oy)}
    if not marks_only:
        n = 2
        for d, pts in board_drills:
            if pts:
                tools[n] = _tool(d, pts, ox, oy)
                n += 1
    return tools


def pp_pause_kind(pp_name):
    """'dwell' (no M0: use G4), 'warn' (M0 may not pause) or 'm0'."""
    low = str(pp_name or '').lower()
    if any(k in low for k in _DWELL_PP):
        return 'dwell'
    if any(k in low for k in _WARN_PP):
        return 'warn'
    return 'm0'


def pause_preamble(reg, safe_z, pp_name):
    """Alignment preamble with the safe Z filled in, a mark comment header and, for
    preprocessors without M0, each pause replaced by a comment plus a long dwell."""
    ax, ay = reg.a.x, reg.a.y
    bx, by = reg.b.x - ax, reg.b.y - ay
    header = [
        '(xTool job: zero X/Y on mark A; all coordinates are relative to mark A, in mm)',
        '(Mark A: board %.4f, %.4f -> G-code 0.0000, 0.0000)' % (ax, ay),
        '(Mark B: board %.4f, %.4f -> G-code %.4f, %.4f)' % (reg.b.x, reg.b.y, bx, by),
    ]
    body = alignment_preamble(reg).replace('{SAFE_Z}', '%.4f' % float(safe_z))
    if pp_pause_kind(pp_name) == 'dwell':
        lines = []
        for ln in body.splitlines():
            if ln.startswith('M0'):
                comment = ln[2:].strip() or '(pause)'
                lines.append('%s (no M0 in this preprocessor: %d s dwell)' % (comment, DWELL_SECONDS))
                lines.append('G4 P%d' % DWELL_SECONDS)
            else:
                lines.append(ln)
        body = '\n'.join(lines) + '\n'
    return '\n'.join(header) + '\n' + body


def outline_cut_path(outline, tooldia, offset):
    """Outline score path for the CNC: the closed outline area offset outward by the tool
    radius (holes shrink by it), translated by ``offset``. Returns ``(lines, warning)``;
    ``warning`` is set when the outline does not close and the raw lines are used instead."""
    if outline is None or outline.is_empty:
        return [], None
    ox, oy = offset
    poly = outline_polygon(outline)
    warning = None
    rings = []
    if poly is not None and not poly.is_empty:
        grown = poly.buffer(float(tooldia) / 2.0, join_style=1)
        for p in getattr(grown, 'geoms', [grown]):
            rings.append(p.exterior)
            rings.extend(p.interiors)
    else:
        warning = 'outline is not closed: the CNC follows the outline lines without tool offset'
        for g in getattr(outline, 'geoms', [outline]):
            if g.geom_type in ('LineString', 'LinearRing'):
                rings.append(g)
    return [translate(LineString(r.coords), ox, oy) for r in rings], warning
