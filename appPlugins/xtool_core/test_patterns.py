"""Laser calibration patterns: a 100 mm scale check and a trace-width x spacing grid.

All geometry is in millimetres, board coordinates (Y up). GUI-free.
"""
from shapely.geometry import LineString, MultiLineString, Point, box
from shapely.ops import unary_union

from .isolation import classify_copper, pad_rings, trace_lines
from .job import _frame_ops
from .marks import mark_extent
from .registration import Registration
from .settings import COL_LABEL, COL_OUTLINE, COL_PAD, COL_TRACE
from .stroke_font import text_to_polygons
from .svg_writer import SvgOp, write_svg

WIDTHS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40)
SPACINGS = WIDTHS
PAD_DIAS = (1.0, 1.5, 2.0)
CELL_LEN = 20.0
COL_PITCH = 24.0
ROW_PITCH = 4.0
LABEL_H = 1.5

SCALE_NAME = 'scale_check_100mm.svg'
GRID_NAME = 'trace_gap_test.svg'
NOTES_NAME = 'test_notes.txt'


def _ident(g):
    return g


def _ident_pt(p):
    return p


def _bounds(geoms):
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    return tuple(unary_union(geoms).bounds)


def _finish(ops, content, s):
    """Add the two eye-mode marks and write the SVG. Returns (svg, registration)."""
    reg = Registration.suggest(content, s.margin, 'eye', 'lr')
    ops = list(ops) + _frame_ops(None, (reg.a, reg.b), s, _ident, _ident_pt)
    minx, miny, maxx, maxy = content
    e = mark_extent(reg.a, s.mark_dia)
    for m in (reg.a, reg.b):
        minx, miny = min(minx, m.x - e), min(miny, m.y - e)
        maxx, maxy = max(maxx, m.x + e), max(maxy, m.y + e)
    return write_svg(ops, (minx, miny, maxx, maxy)), reg


def _scale_svg(s):
    size = 100.0
    lines = [LineString([(0, 0), (size, 0)]), LineString([(0, 0), (0, size)]),
             box(0, 0, size, size).exterior]
    for i in range(1, 10):
        t = i * 10.0
        lines.append(LineString([(t, 0), (t, 2.0)]))
        lines.append(LineString([(0, t), (2.0, t)]))
    scale = MultiLineString([g for g in lines])
    label = text_to_polygons('100mm', 3.0, (size / 2 - 7.5, -6.0))
    ops = [SvgOp('op-scale', COL_OUTLINE, scale, 'stroke', s.line_width),
           SvgOp('op-label', COL_LABEL, label, 'fill')]
    content = _bounds([scale.buffer(s.line_width / 2), label])
    return _finish(ops, content, s)


def _fmt(v):
    return '%.2f' % v


def _grid_svg(s):
    tools = {'10': {'type': 'C', 'geometry': []}, '11': {'type': 'C', 'geometry': []}}
    labels = []
    n = len(WIDTHS)
    top = (n - 1) * ROW_PITCH
    for i, w in enumerate(WIDTHS):
        y = top - i * ROW_PITCH
        labels.append(text_to_polygons('W' + _fmt(w), LABEL_H, (-9.0, y - LABEL_H / 2)))
        for j, sp in enumerate(SPACINGS):
            x0 = j * COL_PITCH
            off = (w + sp) / 2.0           # centre-line offset: copper gap = sp
            for dy in (-off, off):
                line = LineString([(x0, y + dy), (x0 + CELL_LEN, y + dy)])
                solid = line.buffer(w / 2.0, cap_style='flat')
                tools['10']['geometry'].append({'solid': solid, 'follow': line})
    for j, sp in enumerate(SPACINGS):
        labels.append(text_to_polygons('S' + _fmt(sp), LABEL_H,
                                       (j * COL_PITCH, top + 2.5)))
    pad_y = -5.0
    x = 0.0
    for d in PAD_DIAS:
        c = Point(x + d / 2.0, pad_y)
        tools['11']['geometry'].append({'solid': c.buffer(d / 2.0, 32), 'follow': c})
        labels.append(text_to_polygons('D%.1f' % d, LABEL_H, (x, pad_y - d / 2.0 - 2.5)))
        x += d + 6.0
    parts = classify_copper(tools)
    pads = pad_rings(parts, s)
    traces = trace_lines(parts, s)
    label = unary_union(labels)
    ops = [SvgOp('op-pad', COL_PAD, pads, 'fill'),
           SvgOp('op-trace', COL_TRACE, traces, 'stroke', s.line_width),
           SvgOp('op-label', COL_LABEL, label, 'fill')]
    content = _bounds([pads, traces.buffer(s.line_width / 2), label])
    return _finish(ops, content, s)


def _notes(s, reg_scale, reg_grid):
    out = ['xTool laser test patterns', '',
           'Files',
           '  %s: 100 mm square with 10 mm ticks; measure it to check scale.' % SCALE_NAME,
           '  %s: trace width x copper spacing grid plus flashed pads.' % GRID_NAME, '',
           'Grid layout',
           '  Rows (top to bottom) = trace width W: ' + ', '.join(_fmt(v) for v in WIDTHS)
           + ' mm.',
           '  Columns (left to right) = copper-to-copper spacing S between the two traces '
           'of a pair: ' + ', '.join(_fmt(v) for v in SPACINGS) + ' mm.',
           '  Each cell is two parallel %g mm traces; isolation lines use the current '
           'settings (line %g mm, step %g mm, gap %g mm).' % (CELL_LEN, s.line_width,
                                                              s.step, s.gap),
           '  Pad row: flashed round pads, diameters %s mm.'
           % ', '.join('%.1f' % d for d in PAD_DIAS), '',
           'Colours: %s pad clearance (engrave), %s trace isolation (score), %s scale '
           '(score), %s labels (engrave).' % (COL_PAD, COL_TRACE, COL_OUTLINE, COL_LABEL), '',
           'Registration marks (diameter %g mm, eye mode) in each SVG:' % s.mark_dia]
    for name, reg in ((SCALE_NAME, reg_scale), (GRID_NAME, reg_grid)):
        out.append('  %s: A (%.4f, %.4f)  B (%.4f, %.4f)' % (
            name, reg.a.x, reg.a.y, reg.b.x, reg.b.y))
    out += ['', 'Read the smallest W/S cell where the copper is cleanly separated and use it '
            'to pick the gap and line width for real boards.']
    return '\n'.join(out) + '\n'


def build_test_patterns(s):
    """Return {file name: content} for the calibration SVGs and notes."""
    scale_svg, reg_scale = _scale_svg(s)
    grid_svg, reg_grid = _grid_svg(s)
    return {SCALE_NAME: scale_svg, GRID_NAME: grid_svg,
            NOTES_NAME: _notes(s, reg_scale, reg_grid)}
