"""GUI-free core for the xTool job export plugin (stdlib + shapely only)."""
from .settings import (COL_PAD, COL_TRACE, COL_OUTLINE, COL_MARK_RING,
                       COL_LEGEND, COL_LABEL, MARK_DIA_CHOICES, XToolSettings)
from .registration import Mark, Registration, MarkSize, MARK_NAMES
from .isolation import CopperParts, classify_copper, pad_rings, trace_lines

__all__ = ['COL_PAD', 'COL_TRACE', 'COL_OUTLINE', 'COL_MARK_RING',
           'COL_LEGEND', 'COL_LABEL', 'MARK_DIA_CHOICES', 'XToolSettings',
           'Mark', 'Registration', 'CopperParts', 'classify_copper', 'pad_rings',
           'trace_lines', 'MarkSize', 'MARK_NAMES']
from .marks import (mark_ring, mark_burn, mark_cross, mark_extent, mark_outer_radius,
                    DEFAULT_MARK_DRILL, DEFAULT_MARK_RING, DEFAULT_MARK_KEEPOUT)
from .svg_writer import SvgOp, write_svg
from .stroke_font import text_to_polygons

__all__ += ['mark_ring', 'mark_burn', 'mark_cross', 'mark_extent', 'mark_outer_radius',
            'DEFAULT_MARK_DRILL', 'DEFAULT_MARK_RING', 'DEFAULT_MARK_KEEPOUT', 'SvgOp', 'write_svg',
            'text_to_polygons']

from .job import (BoardInput, JobResult, build_job, alignment_preamble, sanitise_name,
                  board_bounds, job_files_for, stale_files)

__all__ += ['BoardInput', 'JobResult', 'build_job', 'alignment_preamble', 'sanitise_name',
            'board_bounds', 'job_files_for', 'stale_files']

from .test_patterns import build_test_patterns

__all__ += ['build_test_patterns']

from .adapter import (mark_draw_shapes, mark_label_shapes, NONE_LABEL, guess_layers,
                      geom_to_mm, tools_to_mm, kicad_layer_files)

__all__ += ['mark_draw_shapes', 'NONE_LABEL', 'guess_layers', 'geom_to_mm', 'tools_to_mm',
            'kicad_layer_files']

from .job import outline_polygon, drill_holes, keepout_copper

__all__ += ['outline_polygon', 'drill_holes', 'keepout_copper']

from .cnc import (to_mm_factor, scale_tools_dict, marks_excellon_tools, pp_pause_kind,
                  pause_preamble, outline_cut_path)

__all__ += ['to_mm_factor', 'scale_tools_dict', 'marks_excellon_tools', 'pp_pause_kind',
            'pause_preamble', 'outline_cut_path']
