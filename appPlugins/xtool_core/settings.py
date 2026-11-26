"""xTool job settings and the fixed output colour palette (GUI-free, mm units)."""
import math
from dataclasses import dataclass

COL_PAD = '#FF0000'
COL_TRACE = '#0000FF'
COL_OUTLINE = '#00FF00'
COL_MARK_RING = '#FF00FF'
COL_MARK_CROSS = '#FFFF00'
COL_LEGEND = '#000000'
COL_LABEL = '#00FFFF'

MARK_DIA_CHOICES = (0.8, 1.0, 1.2, 3.175)


@dataclass
class XToolSettings:
    line_width: float = 0.05
    step: float = 0.04
    gap: float = 0.25
    margin: float = 3.0
    mark_dia: float = 3.175
    flip_method: str = 'eye'
    flip_dir: str = 'lr'

    def n_trace_lines(self) -> int:
        """Number of parallel lines needed to cover the isolation gap."""
        if self.step <= 0:
            return 1
        # round() guards against float noise such as 5.000000000000001
        return int(math.ceil(round((self.gap - self.line_width) / self.step, 6))) + 1

    def validate(self):
        """Return a list of (severity, message); severity is 'error' or 'warning'."""
        problems = []
        if self.line_width <= 0:
            problems.append(('error', 'Line width must be greater than zero.'))
        if self.step <= 0:
            problems.append(('error', 'Step must be greater than zero.'))
        if self.gap < self.line_width:
            problems.append(('error', 'Gap must not be smaller than the line width.'))
        elif not (0.20 <= self.gap <= 0.30):
            problems.append(('warning', 'Gap is outside the recommended 0.20-0.30 mm range.'))
        return problems
