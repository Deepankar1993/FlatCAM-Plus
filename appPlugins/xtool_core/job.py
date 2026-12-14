"""Job assembly: board layers -> xTool Studio SVGs plus the human ``job.txt``.

All geometry is in millimetres, board coordinates (Y up). GUI-free.
"""
import datetime
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from shapely.geometry import MultiPolygon, Point, box
from shapely.ops import polygonize, unary_union

from .isolation import (MIN_SCORE_SPACING, classify_copper, drop_close_lines, edge_band,
                        pad_rings, split_pours, trace_lines)
from .marks import mark_burn, mark_outer_radius
from .registration import Mark, as_size, footprint_nogo
from .settings import (COL_DRILL_CENTRE, COL_LABEL, COL_LEGEND, COL_MARK_RING, COL_MASK_OPEN,
                       COL_OUTLINE, COL_PAD, COL_TRACE, MAX_ENGRAVE_SPEED, MAX_SCORE_SPEED)
from .svg_writer import SvgOp, write_svg

# Suffixes (after '<board>_') of every file this export can write. The SVGs are named by the
# KiCad layer they come from; the bottom (B_*) SVGs are mirrored.
SUFFIX_TOP_LASER = 'F_Cu_laser.svg'
SUFFIX_BOTTOM_LASER = 'B_Cu_laser.svg'
SUFFIX_TOP_LEGEND = 'F_Silkscreen_legend.svg'
SUFFIX_BOTTOM_LEGEND = 'B_Silkscreen_legend.svg'
# solder mask removal (after etching and applying solder mask): the pad openings, engraved
SUFFIX_TOP_MASK = 'F_Mask_mask_removal.svg'
SUFFIX_BOTTOM_MASK = 'B_Mask_mask_removal.svg'
SUFFIX_TOP_PASTE = 'F_Paste_mask_removal.svg'
SUFFIX_BOTTOM_PASTE = 'B_Paste_mask_removal.svg'
# engraved dot at every drill centre (top side up, as the board is drilled): a guide for
# the drill bit, burned through the coat / legend / mask
SUFFIX_DRILL_CENTRES = 'Drill_centres.svg'
DRILL_CENTRE_DIA = 0.4          # mm; never more than half the hole
# BoardInput attribute -> suffix, mirrored, of the mask-removal SVGs
MASK_LAYERS = (('top_mask', SUFFIX_TOP_MASK, False), ('bottom_mask', SUFFIX_BOTTOM_MASK, True),
               ('top_paste', SUFFIX_TOP_PASTE, False), ('bottom_paste', SUFFIX_BOTTOM_PASTE, True))
# suffix -> (KiCad layer, mirrored)
SVG_LAYERS = {SUFFIX_TOP_LASER: ('F_Cu', False), SUFFIX_BOTTOM_LASER: ('B_Cu', True),
              SUFFIX_TOP_LEGEND: ('F_Silkscreen', False),
              SUFFIX_BOTTOM_LEGEND: ('B_Silkscreen', True),
              SUFFIX_TOP_MASK: ('F_Mask', False), SUFFIX_BOTTOM_MASK: ('B_Mask', True),
              SUFFIX_TOP_PASTE: ('F_Paste', False), SUFFIX_BOTTOM_PASTE: ('B_Paste', True),
              SUFFIX_DRILL_CENTRES: ('Drills (top view)', False)}
# names written by earlier versions: still removed as stale files on re-export
LEGACY_SUFFIXES = ('top_laser.svg', 'bottom_laser.svg', 'top_legend.svg', 'bottom_legend.svg')
SUFFIX_JOB = 'job.txt'
SUFFIX_MARKS_DRILL = 'marks_drill.nc'
SUFFIX_DRILL = 'drill.nc'
SUFFIX_DRILL_DRL = 'drill.drl'
SUFFIX_OUTLINE = 'outline.nc'
# one-page-or-so PDF to keep beside the laser: colours, settings, mark positions, order of work
SUFFIX_SHEET = 'laser_sheet.pdf'
# SVG simplification tolerance (mm) for pad rings and trace lines: far below the laser spot,
# but it cuts the vertex count of large boards (xTool Studio import time scales with it).
SIMPLIFY_TOL = 0.002
KNOWN_SUFFIXES = (SUFFIX_TOP_LASER, SUFFIX_BOTTOM_LASER, SUFFIX_TOP_LEGEND,
                  SUFFIX_BOTTOM_LEGEND, SUFFIX_JOB, SUFFIX_MARKS_DRILL, SUFFIX_DRILL,
                  SUFFIX_DRILL_DRL, SUFFIX_OUTLINE, SUFFIX_TOP_MASK, SUFFIX_BOTTOM_MASK,
                  SUFFIX_TOP_PASTE, SUFFIX_BOTTOM_PASTE, SUFFIX_DRILL_CENTRES,
                  SUFFIX_SHEET) + LEGACY_SUFFIXES


@dataclass
class BoardInput:
    name: str
    top_copper: Optional[dict] = None       # GerberObject.tools shape
    bottom_copper: Optional[dict] = None
    top_legend: Any = None
    bottom_legend: Any = None
    top_mask: Any = None                    # solder mask openings (F_Mask), solid geometry
    bottom_mask: Any = None
    top_paste: Any = None                   # paste openings (F_Paste), solid geometry
    bottom_paste: Any = None
    mark_nogo: Any = None                   # courtyard / fab outlines: no-go for marks
    outline: Any = None                     # Edge_Cuts follow geometry
    drills: List[Any] = field(default_factory=list)   # [(dia, [Mark, ...]), ...]


@dataclass
class JobResult:
    files: Dict[str, str]
    warnings: List[str]
    stats: Dict[str, Any]


def resolve_out_dir(text, project_file=None):
    """Absolute output folder for the Output folder field ``text``.

    An absolute path (``~`` expanded) is used as is. A relative one, e.g. ``xtool-out``, is
    taken relative to the folder of the saved FlatCAM project ``project_file``. Raises
    ValueError when the field is empty, or relative while the project is not saved."""
    out = os.path.expanduser(str(text or '').strip())
    if not out:
        raise ValueError('Choose an output folder.')
    if os.path.isabs(out):
        return os.path.normpath(out)
    if not project_file:
        raise ValueError('"%s" is relative to the project folder: save the project first, '
                         'or enter a full path.' % out)
    base = os.path.dirname(os.path.abspath(project_file))
    return os.path.normpath(os.path.join(base, out))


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


def job_files_for(board, double_sided, has_top_legend, has_bottom_legend, mask_layers=(),
                  has_drills=False):
    """Every file name this export will write, G-code and Excellon included. ``mask_layers``
    are the MASK_LAYERS attribute names that have geometry (e.g. 'top_paste')."""
    sfx = [suffix for attr, suffix, _m in MASK_LAYERS if attr in mask_layers]
    if has_drills:
        sfx.append(SUFFIX_DRILL_CENTRES)
    sfx += [SUFFIX_TOP_LASER, SUFFIX_JOB, SUFFIX_MARKS_DRILL, SUFFIX_DRILL,
           SUFFIX_DRILL_DRL, SUFFIX_OUTLINE, SUFFIX_SHEET]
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
    """G-code (mark-A-origin coordinates) that checks the board over every mark."""
    lines = ['(xTool job: alignment check)', 'G0 Z{SAFE_Z}', 'G0 X0.0000 Y0.0000',
             'M0 (Check spindle over mark A)']
    for name, m in reg.named()[1:]:
        lines += ['G0 X%.4f Y%.4f' % (m.x - reg.a.x, m.y - reg.a.y),
                  'M0 (Check spindle over mark %s)' % name]
    lines.append('G0 X0.0000 Y0.0000')
    return '\n'.join(lines) + '\n'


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


def mark_size(s):
    """MarkSize of the settings."""
    return as_size((s.mark_dia, getattr(s, 'mark_ring', 0.3), getattr(s, 'mark_keepout', 0.5)))


def marks_burn(marks, s):
    """What the laser burns for the marks: each hole disc plus its keep-out annulus (the
    copper ring between them is kept)."""
    z = mark_size(s)
    return MultiPolygon([p for m in marks
                         for p in getattr(mark_burn(m, *z), 'geoms', [mark_burn(m, *z)])])


def frame_ops(outline, marks, s, mirror=None, mirror_pt=None):
    """Outline (if any) plus the marks (hole + keep-out burned, no crosshairs); mirror
    callables default to identity."""
    mirror = mirror or (lambda g: g)
    mirror_pt = mirror_pt or (lambda p: Mark(*p))
    ops = []
    if _nonempty(outline):
        ops.append(SvgOp('op-outline', COL_OUTLINE, mirror(outline), 'stroke', s.line_width))
    ms = [mirror_pt(m) for m in marks]
    ops.append(SvgOp('op-mark-ring', COL_MARK_RING, marks_burn(ms, s), 'fill'))
    return ops


def simplified_rings(parts, s):
    """Pad clearance rings simplified by SIMPLIFY_TOL (topology preserved)."""
    return pad_rings(parts, s).simplify(SIMPLIFY_TOL, preserve_topology=True)


def simplified_lines(parts, s):
    """Trace isolation lines simplified by SIMPLIFY_TOL; parts closer than MIN_SCORE_SPACING
    to another line are dropped."""
    return drop_close_lines(trace_lines(parts, s).simplify(SIMPLIFY_TOL, preserve_topology=False),
                            MIN_SCORE_SPACING)


def mark_keepout(marks, s):
    """Discs (mark + keep-out) that the edge band, pad rings and score lines leave alone:
    the mark draws its own burn, and its copper ring must stay whole."""
    r = mark_size(s).outer
    return unary_union([Point(m.x, m.y).buffer(r, 64) for m in marks])


def _side_ops(parts, outline, marks, s, mirror, mirror_pt, band=None, keep_out=None):
    """Laser-file ops for one side: pads, edge band, traces, outline, marks. Pad rings and
    score lines are clipped off ``keep_out`` (the marks), in unmirrored coordinates."""
    rings, lines = simplified_rings(parts, s), simplified_lines(parts, s)
    if _nonempty(keep_out):
        if _nonempty(rings) and rings.intersects(keep_out):
            rings = rings.difference(keep_out)
        if _nonempty(lines) and lines.intersects(keep_out):
            lines = lines.difference(keep_out)
    ops = [SvgOp('op-pad', COL_PAD, mirror(rings), 'fill')]
    if _nonempty(band):
        ops.append(SvgOp('op-edge-band', COL_PAD,
                         mirror(band.simplify(SIMPLIFY_TOL, preserve_topology=True)), 'fill'))
    ops.append(SvgOp('op-trace', COL_TRACE, mirror(lines), 'stroke', s.line_width))
    ops.extend(frame_ops(outline, marks, s, mirror, mirror_pt))
    return ops


def keepout_copper(top_tools, bottom_tools=None):
    """([(side, copper without pours)], [(side, pours)]) for the registration-mark checks."""
    copper, pours = [], []
    for side, tools in (('top', top_tools), ('bottom', bottom_tools)):
        if tools is None:
            continue
        pour, other = split_pours(tools)
        copper.append((side, other))
        if _nonempty(pour):
            pours.append((side, pour))
    return copper, pours


def drill_centre_dots(drills):
    """Union of a DRILL_CENTRE_DIA dot (at most half the hole) at every drill centre."""
    dots = [Point(p.x, p.y).buffer(min(DRILL_CENTRE_DIA, dia / 2.0) / 2.0, 32)
            for dia, pts in drills or [] for p in pts if dia > 0]
    return unary_union(dots) if dots else None


def drill_holes(drills):
    """Union of the drill-hole discs of ``[(dia, [Mark, ...]), ...]`` (None when no drills)."""
    discs = [Point(p.x, p.y).buffer(dia / 2.0, 32) for dia, pts in drills or () for p in pts]
    return unary_union(discs) if discs else None


def _fmt(v):
    return '%.4f' % v


def _marks_table(reg, frame, label, mirror_pt=None):
    board_col = 'mirrored board' if mirror_pt else 'board'
    lines = ['%s (SVG frame %s,%s .. %s,%s):' % (label, _fmt(frame[0]), _fmt(frame[1]),
                                                 _fmt(frame[2]), _fmt(frame[3]))]
    for name, m in reg.named():
        p = mirror_pt(m) if mirror_pt else m
        lines.append('  Mark %s: %s (%s, %s)  G-code (%s, %s)  SVG (%s, %s)' % (
            name, board_col, _fmt(p.x), _fmt(p.y),
            _fmt(m.x - reg.a.x), _fmt(m.y - reg.a.y),
            _fmt(p.x - frame[0]), _fmt(frame[3] - p.y)))
    return lines


def _power(lo, hi):
    return ('%g' % lo) if abs(hi - lo) < 1e-9 else '%g-%g' % (lo, hi)


def _notes(board, s, reg, version, top_frame, bottom_frame, double, stats, has_legend,
           has_outline=True, svg_names=(), mask_files=()):
    axis, val = reg.flip_axis()
    out = ['xTool job: %s' % board,
           'Date: %s' % datetime.date.today().isoformat(),
           'FlatCAM version: %s' % version, '',
           'Sides: %s' % ('double-sided' if double else 'single-sided (top)'),
           'Flip method: %s, direction %s' % (
               reg.method, 'left-right' if reg.direction == 'lr' else 'top-bottom'),
           'Flip line: %s = %s mm (board coordinates): the board outline centre line; '
           'the bottom files are mirrored about it' % (axis, _fmt(val)), '',
           'REGISTRATION MARKS',
           'Placement: %s' % {'outside': 'outside the board outline',
                              'inside': 'inside the board, automatic',
                              'manual': 'inside the board, manual'}.get(
               getattr(s, 'mark_place', 'inside'), getattr(s, 'mark_place', 'inside')),
           'Flip axis: %s' % ('vertical line (left-right flip)' if reg.direction == 'lr'
                              else 'horizontal line (top-bottom flip)'),
           'Mark size: drill %g mm, copper ring %g mm (%g mm across), keep-out %g mm '
           '(%g mm across in all)' % (
               mark_size(s).drill, mark_size(s).ring,
               mark_size(s).drill + 2 * mark_size(s).ring, mark_size(s).keepout,
               2 * mark_size(s).outer),
           'Marks: %d (%s); the laser burns the hole and the keep-out, the ring stays copper'
           % (len(reg.marks), ', '.join(n for n, _m in reg.named()))]
    sp = reg.min_spacing()
    if sp is not None:
        out.append('Smallest distance between marks: %.2f mm (marks %s and %s)' % sp)
    out += _marks_table(reg, top_frame, 'Top files')
    out.append('G-code and the Excellon copy (%s_%s) use mark-A coordinates: zero on mark A; '
               'the program pauses over every other mark to confirm rotation.'
               % (board, SUFFIX_DRILL_DRL))
    out += _marks_table(reg, bottom_frame if bottom_frame is not None
                        else tuple(reg.mirror_geom(box(*top_frame)).bounds),
                        'Bottom files (mirrored positions)', reg.mirror_point)
    out += ['', 'FILES (KiCad layer, mirror state)']
    for name in svg_names:
        layer, mirrored = SVG_LAYERS.get(name[len(board) + 1:], ('?', False))
        out.append('  %s: layer %s, %s' % (name, layer, 'MIRRORED' if mirrored else 'not mirrored'))
    engrave = 'speed %g mm/s, power %g %%' % (s.engrave_speed, s.engrave_power)
    edge = ', '.join('%s %s' % (side.capitalize(), 'yes' if stats.get(side, {}).get('edge_band')
                                else 'no (no copper pour)')
                     for side in ('top', 'bottom') if side in stats)
    out += ['', 'LASER SETTINGS',
            'Line width: %g mm  Step: %g mm  Gap: %g mm  Kerf offset: %g mm'
            % (s.line_width, s.step, s.gap, s.kerf),
            'Isolation: %d trace lines per trace edge, the first %g mm off the copper; round '
            'joins; a line closer than %g mm to another is dropped'
            % (s.n_trace_lines(), s.kerf + s.line_width / 2.0, MIN_SCORE_SPACING),
            'Bare-area clearing (pour edge to board outline and voids inside the pour, %s '
            'layer): %s' % (COL_PAD, edge),
            'SVG frame: %s' % ('the board outline (marks are inside the board)' if has_outline
                               else 'copper bounds plus the marks (no outline layer)'), '',
            'COLOURS (colour -> operation -> xTool Studio mode and starting settings)',
            '  %s  pad clearance + edge band -> Engrave (fill): %s' % (COL_PAD, engrave),
            '  %s  trace isolation -> Score (line): speed %g mm/s, power %s %%'
            % (COL_TRACE, s.score_speed, _power(s.score_power_min, s.score_power_max)),
            '  %s  mark rings -> Engrave (fill): %s' % (COL_MARK_RING, engrave),
            '  %s  outline -> ignore (switch the layer off), unless you want a cut guide'
            % COL_OUTLINE,
            '  %s  legend -> Print with the inkjet module (legend files)' % COL_LEGEND,
            '  %s  pad openings -> Engrave (fill) (mask removal files: burns the solder mask off '
            'the pads)' % COL_MASK_OPEN,
            '  %s  drill centre dots -> Engrave (fill) (drill centres file: %g mm dots, a guide '
            'for the drill bit)' % (COL_DRILL_CENTRE, DRILL_CENTRE_DIA),
            '  %s  test labels -> Engrave (test files)' % COL_LABEL,
            'Minimum power: test 40 / 50 / 60 % on the corner test pattern (Export tests, '
            'corner_test.svg); use the lowest that clears the corners without browning.', '',
            'PADS (watch for heat)']
    for side in ('top', 'bottom'):
        if side in stats:
            st = stats[side]
            out.append('  %s: %d pads detected as flashes (ringed), %d small filled regions '
                       '(teardrops, pads drawn as regions) merged into the copper and scored'
                       % (side.capitalize(), st['n_flash_pads'], st['n_region_pads']))
    out += ['', 'SEQUENCE']
    steps = [
        'Laser top (%s_%s, F_Cu; marks show as rings in the paint).' % (board, SUFFIX_TOP_LASER),
        'Drill marks only - CNC, top up: zero on mark A (centre of the ring), the program '
        'pauses over A and B to confirm, then drills the two mark holes (%s_%s).'
        % (board, SUFFIX_MARKS_DRILL),
    ]
    if double:
        steps += ['Flip, align the laser on the two drilled holes.',
                  'Laser bottom (%s_%s, B_Cu, mirrored).' % (board, SUFFIX_BOTTOM_LASER)]
    steps += ['Etch.',
              'Full drill - flip back to top up, zero on mark A, confirm at A and B, run '
              '%s_%s (the mark holes re-drill harmlessly).' % (board, SUFFIX_DRILL),
              ('Outline - laser outline (stage 3) and/or CNC %s_%s.' % (board, SUFFIX_OUTLINE))
              if has_outline else
              'Outline - no outline layer was selected: the outline G-code was not generated and '
              'the SVGs have no outline layer; cut the board out by other means.',
              '(Optional) Legend - print the legend SVG(s) with the inkjet module, aligned on '
              'the holes. Switch off the mark and outline layers in Studio first.']
    if any(n.endswith(SUFFIX_DRILL_CENTRES) for n in svg_names):
        steps.append('(Optional) Drill guides - before drilling, top side up, engrave %s_%s '
                     '(aligned on the marks): a small dot is burned through the coat / legend / '
                     'mask at every hole centre to start the drill bit on.'
                     % (board, SUFFIX_DRILL_CENTRES))
    if mask_files:
        steps.append('(Optional) Solder mask - apply and cure the mask, then burn it off the pads '
                     'with the mask removal SVG(s) (%s), aligned on the holes. F_Mask opens every '
                     'pad (through-hole too); F_Paste opens the SMD pads only. Switch off the mark '
                     'and outline layers first.' % ', '.join(mask_files))
    for i, t in enumerate(steps, 1):
        out.append('%d. %s' % (i, t))
    if not double:
        out.append('(Single-sided: the double-sided sequence without the flip and bottom-laser '
                   'steps; marks are still drilled before etching.)')
    out += ['', 'The board is always top side up on the CNC; drill and outline G-code are '
            'never mirrored.']
    if has_legend:
        out.append('Legend pass: marks and outline are on their own colour layers; switch off '
                   'those layers (%s, %s) before burning the legend.'
                   % (COL_OUTLINE, COL_MARK_RING))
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
    # bottom copper unmirrored: the mark hole goes straight through the board
    copper_by_side, pours_by_side = keepout_copper(inp.top_copper, inp.bottom_copper)
    has_outline_poly = _nonempty(outline_poly)
    bb = board_poly.bounds
    # the bottom side is mirrored about the board outline's centre line on the flip axis
    reg = reg.with_centre(((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0))
    reg_problems = reg.validate(board_poly, mark_size(s), copper=copper_by_side,
                                holes=drill_holes(inp.drills), pours=pours_by_side,
                                require_inside=(getattr(s, 'mark_place', 'inside') != 'outside'
                                                if has_outline_poly else None),
                                gap=s.gap,
                                nogo=footprint_nogo(inp.top_legend, inp.bottom_legend,
                                                    getattr(inp, 'mark_nogo', None)))
    for sev, msg in list(s.validate()) + list(reg_problems):
        if sev == 'error':
            raise ValueError(msg)
        warnings.append(msg)

    marks = tuple(reg.marks)
    # the SVG frame: the board (outline, else copper) bounds grown to take in the marks
    # (inside marks change nothing; outside marks widen it)
    minx, miny, maxx, maxy = bounds
    e = mark_size(s).outer
    for m in marks:
        minx, miny = min(minx, m.x - e), min(miny, m.y - e)
        maxx, maxy = max(maxx, m.x + e), max(maxy, m.y + e)
    top_frame = (minx, miny, maxx, maxy)
    keep_out = mark_keepout(marks, s)

    def band_for(side):
        pours = dict(pours_by_side).get(side)
        other = dict(copper_by_side).get(side)
        return edge_band(board_poly, pours, other, s, keep_out)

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

    band = band_for('top')
    ops = _side_ops(top_parts, inp.outline, marks, s, ident, ident_pt, band, keep_out)
    files['%s_%s' % (board, SUFFIX_TOP_LASER)] = write_svg(ops, top_frame)
    stats['top'] = {'n_flash_pads': top_parts.n_flash_pads,
                    'n_region_pads': top_parts.n_region_pads, 'edge_band': _nonempty(band)}

    has_top_legend = _nonempty(inp.top_legend)
    if has_top_legend:
        lops = [SvgOp('op-legend', COL_LEGEND, inp.top_legend, 'fill')]
        lops += frame_ops(inp.outline, marks, s, ident, ident_pt)
        files['%s_%s' % (board, SUFFIX_TOP_LEGEND)] = write_svg(lops, top_frame)

    double = inp.bottom_copper is not None
    has_bottom_legend = _nonempty(inp.bottom_legend)
    bottom_frame = None
    mask_geoms = {attr: getattr(inp, attr, None) for attr, _sfx, _m in MASK_LAYERS}
    has_bottom_mask = any(_nonempty(mask_geoms[a]) for a, _sfx, m in MASK_LAYERS if m)
    if double or has_bottom_legend or has_bottom_mask:
        bottom_frame = tuple(reg.mirror_geom(box(*top_frame)).bounds)
        stats['bottom_frame'] = bottom_frame
    if double:
        band = band_for('bottom')
        ops = _side_ops(bottom_parts, inp.outline, marks, s, reg.mirror_geom, reg.mirror_point,
                        band, keep_out)
        files['%s_%s' % (board, SUFFIX_BOTTOM_LASER)] = write_svg(ops, bottom_frame)
        stats['bottom'] = {'n_flash_pads': bottom_parts.n_flash_pads,
                           'n_region_pads': bottom_parts.n_region_pads,
                           'edge_band': _nonempty(band)}
    if has_bottom_legend:
        lops = [SvgOp('op-legend', COL_LEGEND, reg.mirror_geom(inp.bottom_legend), 'fill')]
        lops += frame_ops(inp.outline, marks, s, reg.mirror_geom, reg.mirror_point)
        files['%s_%s' % (board, SUFFIX_BOTTOM_LEGEND)] = write_svg(lops, bottom_frame)

    dots = drill_centre_dots(inp.drills)
    if _nonempty(dots):
        dops = [SvgOp('op-drill-centre', COL_DRILL_CENTRE, dots, 'fill')]
        dops += frame_ops(inp.outline, marks, s, ident, ident_pt)
        files['%s_%s' % (board, SUFFIX_DRILL_CENTRES)] = write_svg(dops, top_frame)

    mask_files = []
    for attr, suffix, mirrored in MASK_LAYERS:
        g = mask_geoms[attr]
        if not _nonempty(g):
            continue
        g = g.simplify(SIMPLIFY_TOL, preserve_topology=True)
        if mirrored:
            mops = [SvgOp('op-mask-open', COL_MASK_OPEN, reg.mirror_geom(g), 'fill')]
            mops += frame_ops(inp.outline, marks, s, reg.mirror_geom, reg.mirror_point)
            frame = bottom_frame
        else:
            mops = [SvgOp('op-mask-open', COL_MASK_OPEN, g, 'fill')]
            mops += frame_ops(inp.outline, marks, s, ident, ident_pt)
            frame = top_frame
        name = '%s_%s' % (board, suffix)
        files[name] = write_svg(mops, frame)
        mask_files.append(name)

    files['%s_%s' % (board, SUFFIX_JOB)] = _notes(
        board, s, reg, version, top_frame, bottom_frame, double, stats,
        has_top_legend or has_bottom_legend, _nonempty(inp.outline), sorted(files),
        mask_files)
    files['%s_%s' % (board, SUFFIX_SHEET)] = laser_sheet(
        board, s, reg, version, top_frame, bottom_frame
        if bottom_frame is not None else tuple(reg.mirror_geom(box(*top_frame)).bounds),
        double, sorted(files), _nonempty(inp.outline))
    return JobResult(files, warnings, stats)


def laser_sheet(board, s, reg, version, top_frame, bottom_frame, double, names, has_outline):
    """The PDF sheet to keep beside the laser: colours and settings for xTool Studio, the
    geometry settings, every mark position (top and mirrored bottom), the files and the
    order of work. Returns bytes."""
    from .pdf_sheet import Sheet
    eng = '%g mm/s, %g %%' % (s.engrave_speed, s.engrave_power)
    sco = '%g mm/s, %s %%' % (s.score_speed, _power(s.score_power_min, s.score_power_max))
    has = lambda sfx: any(n.endswith(sfx) for n in names)       # noqa: E731
    z = mark_size(s)
    axis, val = reg.flip_axis()
    doc = Sheet()
    doc.heading('%s - xTool M2 laser sheet' % board, 18)
    doc.para('%s  |  FlatCAM %s  |  %s  |  flip %s about %s = %s mm (board outline centre)'
             % (datetime.date.today().isoformat(), version,
                'double-sided' if double else 'single-sided (top)',
                'left-right' if reg.direction == 'lr' else 'top-bottom', axis, _fmt(val)))
    doc.para('Bottom files (B_*) are already mirrored: do not mirror them again in xTool '
             'Studio. Switch off the mark and outline layers for the legend and mask passes.',
             bold=True)

    doc.heading('Colours in xTool Studio')
    rows = [(('swatch', COL_TRACE, COL_TRACE), 'Trace isolation lines', 'Score (line)', sco,
             'F_Cu / B_Cu laser'),
            (('swatch', COL_PAD, COL_PAD), 'Pad clearance and bare areas (pour voids, pour '
             'edge to outline)', 'Engrave (fill)', eng, 'F_Cu / B_Cu laser'),
            (('swatch', COL_MARK_RING, COL_MARK_RING), 'Registration marks: centre and '
             'keep-out', 'Engrave (fill)', eng, 'every SVG'),
            (('swatch', COL_OUTLINE, COL_OUTLINE), 'Board outline', 'Ignore, or score as a '
             'cut guide', 'off', 'every SVG'),
            (('swatch', COL_LEGEND, COL_LEGEND), 'Legend (silkscreen)', 'Print (inkjet '
             'module)', 'inkjet print', 'F/B_Silkscreen legend'),
            (('swatch', COL_MASK_OPEN, COL_MASK_OPEN), 'Pad openings: burns solder mask off '
             'the pads', 'Engrave (fill)', 'test on your mask', 'F/B Mask, F/B Paste mask '
             'removal'),
            (('swatch', COL_DRILL_CENTRE, COL_DRILL_CENTRE), 'Drill guide dot at each hole '
             'centre', 'Engrave (fill)', eng, 'Drill_centres')]
    doc.table(('Colour', 'What it is', 'Mode', 'Starting setting', 'Files'), rows,
              (0.14, 0.29, 0.17, 0.19, 0.21))
    doc.para('Limits of the M2 10 W module: score up to %g mm/s, engrave up to %g mm/s. '
             'Minimum power: burn corner_test.svg (Export Test Patterns) at 40 / 50 / 60 %% and '
             'use the lowest that clears the corners without browning.'
             % (MAX_SCORE_SPEED, MAX_ENGRAVE_SPEED), size=8.5)

    doc.heading('Isolation geometry (as exported)')
    doc.table(('Setting', 'Value', 'Meaning'), [
        ('Line width', '%g mm' % s.line_width, 'width of one laser line'),
        ('Step', '%g mm' % s.step, 'spacing of the parallel lines'),
        ('Isolation gap', '%g mm' % s.gap, 'copper clearance burned around traces and pads'),
        ('Kerf offset', '%g mm' % s.kerf, 'extra distance of the score lines from the copper'),
        ('Lines per trace edge', '%d' % s.n_trace_lines(), 'score lines on each side of a '
         'trace')], (0.25, 0.18, 0.57))

    doc.heading('Registration marks')
    doc.para('Placement: %s.  Size: drill %g mm, copper ring %g mm (%g mm across), keep-out '
             '%g mm (%g mm across in all).  G-code zero: mark A.'
             % ({'outside': 'outside the board', 'inside': 'inside, automatic',
                 'manual': 'inside, manual'}.get(getattr(s, 'mark_place', 'inside'), '?'),
                z.drill, z.ring, z.drill + 2 * z.ring, z.keepout, 2 * z.outer))
    sp = reg.min_spacing()
    if sp is not None:
        doc.para('Smallest distance between marks: %.2f mm (%s-%s).' % sp)
    rows = []
    for name, m in reg.named():
        p = reg.mirror_point(m)
        rows.append((name, '%s, %s' % (_fmt(m.x), _fmt(m.y)),
                     '%s, %s' % (_fmt(m.x - top_frame[0]), _fmt(top_frame[3] - m.y)),
                     '%s, %s' % (_fmt(p.x - bottom_frame[0]), _fmt(bottom_frame[3] - p.y)),
                     '%s, %s' % (_fmt(m.x - reg.a.x), _fmt(m.y - reg.a.y))))
    doc.table(('Mark', 'Board (mm)', 'Top SVG (mm from top-left)',
               'Bottom SVG (mirrored)', 'G-code (from A)'), rows,
              (0.1, 0.22, 0.24, 0.24, 0.2), size=8.5)

    doc.heading('Order of work')
    steps = ['Paint the copper, burn %s_%s (top).' % (board, SUFFIX_TOP_LASER),
             'CNC, top up: zero on mark A, run %s_%s; confirm at every mark; it drills the '
             'mark holes only.' % (board, SUFFIX_MARKS_DRILL)]
    if double:
        steps += ['Turn the board over %s; line the laser up on the drilled holes.'
                  % ('left-right (like a book page)' if reg.direction == 'lr'
                     else 'top-bottom'),
                  'Check every mark sits on its hole, then burn %s_%s (mirrored).'
                  % (board, SUFFIX_BOTTOM_LASER)]
    steps += ['Etch.',
              'CNC, top up: zero on mark A, confirm the marks, run %s_%s.' % (board, SUFFIX_DRILL),
              ('Cut out: laser outline or CNC %s_%s.' % (board, SUFFIX_OUTLINE)) if has_outline
              else 'Cut out by other means (no outline layer).']
    if has(SUFFIX_TOP_MASK) or has(SUFFIX_TOP_PASTE) or has(SUFFIX_BOTTOM_MASK):
        steps.append('Solder mask (optional): apply and cure, then burn the mask removal '
                     'SVG(s) aligned on the holes.')
    if has(SUFFIX_TOP_LEGEND) or has(SUFFIX_BOTTOM_LEGEND):
        steps.append('Legend: print the silkscreen SVG(s) with the inkjet module, aligned on '
                     'the holes (bottom file already mirrored).')
    for i, t in enumerate(steps, 1):
        doc.para('%d.  %s' % (i, t))

    doc.heading('Files in this folder')
    doc.table(('File', 'KiCad layer', 'Mirrored'), [
        (n, SVG_LAYERS.get(n[len(board) + 1:], ('-', False))[0],
         'yes' if SVG_LAYERS.get(n[len(board) + 1:], ('-', False))[1] else 'no')
        for n in names if n.endswith('.svg')], (0.55, 0.3, 0.15), size=8.5)
    return doc.to_bytes()
