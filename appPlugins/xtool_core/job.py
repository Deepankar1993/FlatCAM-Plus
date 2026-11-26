"""Job assembly: board layers -> xTool Studio SVGs plus the human ``job.txt``.

All geometry is in millimetres, board coordinates (Y up). GUI-free.
"""
import datetime
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from shapely.geometry import MultiPolygon, Point, box
from shapely.ops import polygonize, unary_union

from .isolation import classify_copper, pad_rings, trace_lines
from .marks import mark_cross, mark_extent, mark_ring
from .registration import Mark
from .settings import (COL_LABEL, COL_LEGEND, COL_MARK_CROSS, COL_MARK_RING, COL_OUTLINE,
                       COL_PAD, COL_TRACE)
from .svg_writer import SvgOp, write_svg

# Suffixes (after '<board>_') of every file this export can write.
SUFFIX_TOP_LASER = 'top_laser.svg'
SUFFIX_BOTTOM_LASER = 'bottom_laser.svg'
SUFFIX_TOP_LEGEND = 'top_legend.svg'
SUFFIX_BOTTOM_LEGEND = 'bottom_legend.svg'
SUFFIX_JOB = 'job.txt'
SUFFIX_MARKS_DRILL = 'marks_drill.nc'
SUFFIX_DRILL = 'drill.nc'
SUFFIX_DRILL_DRL = 'drill.drl'
SUFFIX_OUTLINE = 'outline.nc'
# SVG simplification tolerance (mm) for pad rings and trace lines: far below the laser spot,
# but it cuts the vertex count of large boards (xTool Studio import time scales with it).
SIMPLIFY_TOL = 0.002
# A mark (disc) closer than this to copper, or a crosshair crossing copper, is warned about.
MARK_COPPER_CLEARANCE = 1.0
KNOWN_SUFFIXES = (SUFFIX_TOP_LASER, SUFFIX_BOTTOM_LASER, SUFFIX_TOP_LEGEND,
                  SUFFIX_BOTTOM_LEGEND, SUFFIX_JOB, SUFFIX_MARKS_DRILL, SUFFIX_DRILL,
                  SUFFIX_DRILL_DRL, SUFFIX_OUTLINE)


@dataclass
class BoardInput:
    name: str
    top_copper: Optional[dict] = None       # GerberObject.tools shape
    bottom_copper: Optional[dict] = None
    top_legend: Any = None
    bottom_legend: Any = None
    outline: Any = None                     # Edge_Cuts follow geometry
    drills: List[Any] = field(default_factory=list)   # [(dia, [Mark, ...]), ...]


@dataclass
class JobResult:
    files: Dict[str, str]
    warnings: List[str]
    stats: Dict[str, Any]


def sanitise_name(name):
    """File/folder-safe board name; never empty, never '.', '..' or a hidden (dot) name."""
    out = re.sub(r'[^A-Za-z0-9_.-]', '_', name or '').lstrip('.')
    return out or 'board'


def _nonempty(g):
    return g is not None and not g.is_empty


def _copper_geom(tools):
    return classify_copper(tools).copper if tools else None


def board_bounds(inp):
    """Outline bounds, else the union of copper bounds."""
    if _nonempty(inp.outline):
        return tuple(inp.outline.bounds)
    parts = [g for g in (_copper_geom(inp.top_copper), _copper_geom(inp.bottom_copper))
             if _nonempty(g)]
    if not parts:
        raise ValueError('empty board')
    return tuple(unary_union(parts).bounds)


def job_files_for(board, double_sided, has_top_legend, has_bottom_legend):
    """Every file name this export will write, G-code and Excellon included."""
    sfx = [SUFFIX_TOP_LASER, SUFFIX_JOB, SUFFIX_MARKS_DRILL, SUFFIX_DRILL,
           SUFFIX_DRILL_DRL, SUFFIX_OUTLINE]
    if double_sided:
        sfx.append(SUFFIX_BOTTOM_LASER)
    if has_top_legend:
        sfx.append(SUFFIX_TOP_LEGEND)
    if has_bottom_legend:
        sfx.append(SUFFIX_BOTTOM_LEGEND)
    return {'%s_%s' % (board, s) for s in sfx}


def stale_files(existing, board, expected):
    prefix = board + '_'
    return [f for f in existing
            if f.startswith(prefix) and f[len(prefix):] in KNOWN_SUFFIXES and f not in expected]


def alignment_preamble(reg):
    """G-code (mark-A-origin coordinates) that checks the board over marks A and B."""
    bx, by = reg.b.x - reg.a.x, reg.b.y - reg.a.y
    return '\n'.join([
        '(xTool job: alignment check)',
        'G0 Z{SAFE_Z}',
        'G0 X0.0000 Y0.0000',
        'M0 (Check spindle over mark A)',
        'G0 X%.4f Y%.4f' % (bx, by),
        'M0 (Check spindle over mark B)',
        'G0 X0.0000 Y0.0000',
    ]) + '\n'


def _outline_polygon(outline):
    """Closed area of the outline geometry, or None."""
    if not _nonempty(outline):
        return None
    geoms = list(getattr(outline, 'geoms', [outline]))
    polys = [g for g in geoms if g.geom_type == 'Polygon']
    if polys:
        return unary_union(polys)
    lines = [g for g in geoms if g.geom_type in ('LineString', 'LinearRing')]
    if not lines:
        return None
    found = list(polygonize(unary_union(lines)))
    return unary_union(found) if found else None


outline_polygon = _outline_polygon     # public name for the plugin UI


def frame_ops(outline, marks, s, mirror=None, mirror_pt=None):
    """Outline (if any) plus mark ring/cross ops; mirror callables default to identity."""
    mirror = mirror or (lambda g: g)
    mirror_pt = mirror_pt or (lambda p: Mark(*p))
    ops = []
    if _nonempty(outline):
        ops.append(SvgOp('op-outline', COL_OUTLINE, mirror(outline), 'stroke', s.line_width))
    ms = [mirror_pt(m) for m in marks]
    ops.append(SvgOp('op-mark-ring', COL_MARK_RING,
                     MultiPolygon([mark_ring(m, s.mark_dia) for m in ms]), 'fill'))
    ops.append(SvgOp('op-mark-cross', COL_MARK_CROSS,
                     unary_union([mark_cross(m, s.mark_dia) for m in ms]), 'stroke',
                     s.line_width))
    return ops


def simplified_rings(parts, s):
    """Pad clearance rings simplified by SIMPLIFY_TOL (topology preserved)."""
    return pad_rings(parts, s).simplify(SIMPLIFY_TOL, preserve_topology=True)


def simplified_lines(parts, s):
    """Trace isolation lines simplified by SIMPLIFY_TOL."""
    return trace_lines(parts, s).simplify(SIMPLIFY_TOL, preserve_topology=False)


def _side_ops(parts, outline, marks, s, mirror, mirror_pt):
    """Laser-file ops for one side: pads, traces, outline, marks."""
    ops = [SvgOp('op-pad', COL_PAD, mirror(simplified_rings(parts, s)), 'fill'),
           SvgOp('op-trace', COL_TRACE, mirror(simplified_lines(parts, s)), 'stroke',
                 s.line_width)]
    ops.extend(frame_ops(outline, marks, s, mirror, mirror_pt))
    return ops


def mark_copper_warnings(reg, mark_dia, copper_by_side):
    """Warnings for marks whose disc grown by MARK_COPPER_CLEARANCE, or whose crosshair,
    touches copper. ``copper_by_side``: [(side name, copper geometry in board coordinates)].
    The bottom copper is passed unmirrored: the mark hole goes straight through the board."""
    out = []
    for name, m in (('A', reg.a), ('B', reg.b)):
        disc = Point(m.x, m.y).buffer(mark_dia / 2.0 + MARK_COPPER_CLEARANCE, 64)
        cross = mark_cross(m, mark_dia)
        for side, copper in copper_by_side:
            if not _nonempty(copper):
                continue
            if disc.intersects(copper):
                out.append('Mark %s is within %g mm of the %s copper.'
                           % (name, MARK_COPPER_CLEARANCE, side))
            elif cross.intersects(copper):
                out.append('The crosshair of mark %s crosses the %s copper.' % (name, side))
    return out


def _fmt(v):
    return '%.4f' % v


def _marks_table(reg, frame, label, mirror_pt=None):
    board_col = 'mirrored board' if mirror_pt else 'board'
    lines = ['%s (SVG frame %s,%s .. %s,%s):' % (label, _fmt(frame[0]), _fmt(frame[1]),
                                                 _fmt(frame[2]), _fmt(frame[3]))]
    for name, m in (('A', reg.a), ('B', reg.b)):
        p = mirror_pt(m) if mirror_pt else m
        lines.append('  Mark %s: %s (%s, %s)  G-code (%s, %s)  SVG (%s, %s)' % (
            name, board_col, _fmt(p.x), _fmt(p.y),
            _fmt(m.x - reg.a.x), _fmt(m.y - reg.a.y),
            _fmt(p.x - frame[0]), _fmt(frame[3] - p.y)))
    return lines


def _notes(board, s, reg, version, top_frame, bottom_frame, double, stats, has_legend,
           has_outline=True):
    axis, val = reg.flip_axis()
    out = ['xTool job: %s' % board,
           'Date: %s' % datetime.date.today().isoformat(),
           'FlatCAM version: %s' % version, '',
           'Sides: %s' % ('double-sided' if double else 'single-sided (top)'),
           'Flip method: %s, direction %s' % (
               reg.method, 'left-right' if reg.direction == 'lr' else 'top-bottom'),
           'Flip line: %s = %s mm (board coordinates)' % (axis, _fmt(val)), '',
           'REGISTRATION MARKS (diameter %g mm)' % s.mark_dia]
    out += _marks_table(reg, top_frame, 'Top files')
    out.append('G-code and the Excellon copy (%s_%s) use mark-A coordinates: zero on mark A; '
               'jog to Mark B to confirm rotation.' % (board, SUFFIX_DRILL_DRL))
    if bottom_frame is not None:
        label = ('Bottom files (mirrored positions)' if double else
                 'Bottom legend file (mirrored positions)')
        out += _marks_table(reg, bottom_frame, label, reg.mirror_point)
    out += ['', 'LASER SETTINGS',
            'Line width: %g mm  Step: %g mm  Gap: %g mm' % (s.line_width, s.step, s.gap),
            'Isolation: %d trace lines per trace edge' % s.n_trace_lines(), '',
            'COLOURS (colour -> operation -> suggested xTool Studio mode)',
            '  %s  pad clearance -> Engrave (fill)' % COL_PAD,
            '  %s  trace isolation -> Score (line)' % COL_TRACE,
            '  %s  outline -> Score / cut' % COL_OUTLINE,
            '  %s  mark rings -> Engrave' % COL_MARK_RING,
            '  %s  mark crosshairs -> Score' % COL_MARK_CROSS,
            '  %s  legend -> Engrave (legend files)' % COL_LEGEND,
            '  %s  test labels -> Engrave (test files)' % COL_LABEL, '',
            'Starting power/speed (fill in from test results):',
            '  Pad clearance (engrave): power ____ %  speed ____ mm/s',
            '  Trace isolation (score): power ____ %  speed ____ mm/s',
            '  Outline: power ____ %  speed ____ mm/s', '',
            'PADS (watch for heat)']
    for side in ('top', 'bottom'):
        if side in stats:
            st = stats[side]
            out.append('  %s: %d pads detected as flashes (ringed), %d region pads '
                       'scored instead of ringed' % (side.capitalize(), st['n_flash_pads'],
                                                      st['n_region_pads']))
    out += ['', 'SEQUENCE']
    steps = [
        'Laser top (copper SVG; marks show as bare-copper rings in the paint).',
        'Drill marks only - CNC, top up: zero on mark A (centre of the ring), the program '
        'pauses over A and B to confirm, then drills the two mark holes (%s_%s).'
        % (board, SUFFIX_MARKS_DRILL),
    ]
    if double:
        steps += ['Flip, align the laser on the two drilled holes.',
                  'Laser bottom (mirrored copper SVG).']
    steps += ['Etch.',
              'Full drill - flip back to top up, zero on mark A, confirm at A and B, run '
              '%s_%s (the mark holes re-drill harmlessly).' % (board, SUFFIX_DRILL),
              ('Outline - laser outline (stage 3) and/or CNC %s_%s.' % (board, SUFFIX_OUTLINE))
              if has_outline else
              'Outline - no outline layer was selected: the outline G-code was not generated and '
              'the SVGs have no outline layer; cut the board out by other means.',
              '(Optional) Fresh coat, then legend SVG(s), aligned on the holes. Switch off the '
              'mark and outline layers in Studio before burning.']
    for i, t in enumerate(steps, 1):
        out.append('%d. %s' % (i, t))
    if not double:
        out.append('(Single-sided: the double-sided sequence without the flip and bottom-laser '
                   'steps; marks are still drilled before etching.)')
    out += ['', 'The board is always top side up on the CNC; drill and outline G-code are '
            'never mirrored.']
    if has_legend:
        out.append('Legend pass: marks and outline are on their own colour layers; switch off '
                   'those layers (%s, %s, %s) before burning the legend.'
                   % (COL_OUTLINE, COL_MARK_RING, COL_MARK_CROSS))
    return '\n'.join(out) + '\n'


def build_job(inp, s, reg, version):
    """Assemble SVG files and notes. G-code is not produced here.

    Raises ValueError for an empty board, missing top copper, or blocking settings /
    registration errors; non-blocking problems go to ``JobResult.warnings``.
    """
    bounds = board_bounds(inp)                      # raises ValueError('empty board')
    if inp.top_copper is None:
        raise ValueError('top copper required')
    top_parts = classify_copper(inp.top_copper)
    if not _nonempty(top_parts.copper):
        raise ValueError('top copper is empty')
    bottom_parts = None
    if inp.bottom_copper is not None:
        bottom_parts = classify_copper(inp.bottom_copper)
        if not _nonempty(bottom_parts.copper):
            raise ValueError('bottom copper is empty')
    board = sanitise_name(inp.name)
    warnings = []

    outline_poly = _outline_polygon(inp.outline)
    board_poly = outline_poly if _nonempty(outline_poly) else box(*bounds)
    for sev, msg in list(s.validate()) + list(reg.validate(board_poly, s.mark_dia)):
        if sev == 'error':
            raise ValueError(msg)
        warnings.append(msg)
    copper_by_side = [('top', top_parts.copper)]
    if bottom_parts is not None:
        copper_by_side.append(('bottom', bottom_parts.copper))
    warnings += mark_copper_warnings(reg, s.mark_dia, copper_by_side)

    marks = (reg.a, reg.b)
    minx, miny, maxx, maxy = bounds
    for m in marks:
        e = mark_extent(m, s.mark_dia)
        minx, miny = min(minx, m.x - e), min(miny, m.y - e)
        maxx, maxy = max(maxx, m.x + e), max(maxy, m.y + e)
    top_frame = (minx, miny, maxx, maxy)

    def ident(g):
        return g

    def ident_pt(p):
        return Mark(*p)

    if outline_poly is not None:
        zone = outline_poly.buffer(0.01)
        for dia, pts in inp.drills:
            for p in pts:
                if not zone.intersects(Point(p.x, p.y)):
                    warnings.append('Drill %g mm at (%s, %s) is outside the board outline.'
                                    % (dia, _fmt(p.x), _fmt(p.y)))

    files = {}
    stats = {'top_frame': top_frame, 'bottom_frame': None, 'n_trace_lines': s.n_trace_lines()}

    ops = _side_ops(top_parts, inp.outline, marks, s, ident, ident_pt)
    files['%s_%s' % (board, SUFFIX_TOP_LASER)] = write_svg(ops, top_frame)
    stats['top'] = {'n_flash_pads': top_parts.n_flash_pads,
                    'n_region_pads': top_parts.n_region_pads}

    has_top_legend = _nonempty(inp.top_legend)
    if has_top_legend:
        lops = [SvgOp('op-legend', COL_LEGEND, inp.top_legend, 'fill')]
        lops += frame_ops(inp.outline, marks, s, ident, ident_pt)
        files['%s_%s' % (board, SUFFIX_TOP_LEGEND)] = write_svg(lops, top_frame)

    double = inp.bottom_copper is not None
    has_bottom_legend = _nonempty(inp.bottom_legend)
    bottom_frame = None
    if double or has_bottom_legend:
        bottom_frame = tuple(reg.mirror_geom(box(*top_frame)).bounds)
        stats['bottom_frame'] = bottom_frame
    if double:
        ops = _side_ops(bottom_parts, inp.outline, marks, s, reg.mirror_geom, reg.mirror_point)
        files['%s_%s' % (board, SUFFIX_BOTTOM_LASER)] = write_svg(ops, bottom_frame)
        stats['bottom'] = {'n_flash_pads': bottom_parts.n_flash_pads,
                           'n_region_pads': bottom_parts.n_region_pads}
    if has_bottom_legend:
        lops = [SvgOp('op-legend', COL_LEGEND, reg.mirror_geom(inp.bottom_legend), 'fill')]
        lops += frame_ops(inp.outline, marks, s, reg.mirror_geom, reg.mirror_point)
        files['%s_%s' % (board, SUFFIX_BOTTOM_LEGEND)] = write_svg(lops, bottom_frame)

    files['%s_%s' % (board, SUFFIX_JOB)] = _notes(
        board, s, reg, version, top_frame, bottom_frame, double, stats,
        has_top_legend or has_bottom_legend, _nonempty(inp.outline))
    return JobResult(files, warnings, stats)
