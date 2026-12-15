"""xTool job settings and the fixed output colour palette (GUI-free, mm units)."""
import math
from dataclasses import dataclass

from .marks import MIN_SAFE_DRILL, MIN_SAFE_RING

COL_PAD = '#FF0000'
COL_TRACE = '#0000FF'
COL_OUTLINE = '#00FF00'
COL_MARK_RING = '#FF00FF'
COL_LEGEND = '#000000'
COL_LABEL = '#00FFFF'
COL_MASK_OPEN = '#FF8000'
COL_DRILL_CENTRE = '#8000FF'

MARK_DIA_CHOICES = (0.8, 1.0, 1.2, 3.175)
# xTool M2 10 W module speed limits, mm/s
MAX_SCORE_SPEED = 300.0
MAX_ENGRAVE_SPEED = 600.0


@dataclass
class XToolSettings:
    line_width: float = 0.05
    step: float = 0.04
    gap: float = 0.25
    margin: float = 3.0
    mark_dia: float = 0.8          # mark drill diameter, mm
    mark_ring: float = 0.3         # copper ring width around the mark hole, mm
    mark_keepout: float = 0.5      # bare keep-out beyond the ring, mm
    mark_place: str = 'inside'     # 'outside' | 'inside' (automatic) | 'manual'
    flip_method: str = 'eye'
    flip_dir: str = 'lr'
    # score (trace) lines are moved this much further from the copper (laser kerf), mm
    kerf: float = 0.02
    # laser starting settings written into job.txt (xTool Studio)
    engrave_speed: float = 600.0       # mm/s: pad rings, edge band, mark rings
    engrave_power: float = 90.0        # %
    score_speed: float = 300.0         # mm/s: trace lines (the M2's score maximum)
    score_power_min: float = 85.0      # %
    score_power_max: float = 90.0      # %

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
        if self.kerf < 0:
            problems.append(('error', 'Kerf offset must not be negative.'))
        elif self.kerf >= self.gap:
            problems.append(('error', 'Kerf offset must be smaller than the gap.'))
        if self.gap < self.line_width:
            problems.append(('error', 'Gap must not be smaller than the line width.'))
        elif not (0.20 <= self.gap <= 0.30):
            problems.append(('warning', 'Gap is outside the recommended 0.20-0.30 mm range.'))
        problems += self.mark_size_problems()
        if self.score_speed > MAX_SCORE_SPEED:
            problems.append(('warning', 'Score speed %g mm/s is above the M2 maximum of %g mm/s.'
                             % (self.score_speed, MAX_SCORE_SPEED)))
        if self.engrave_speed > MAX_ENGRAVE_SPEED:
            problems.append(('warning', 'Engrave speed %g mm/s is above the M2 maximum of %g mm/s.'
                             % (self.engrave_speed, MAX_ENGRAVE_SPEED)))
        return problems

    def mark_size_problems(self):
        """(severity, message) problems of the registration mark size alone."""
        out = []
        if self.mark_dia <= 0:
            out.append(('error', 'Mark drill must be greater than zero.'))
        elif self.mark_dia < MIN_SAFE_DRILL:
            out.append(('warning', 'Mark drill %g mm is under %g mm: fine as a visual mark, but '
                        'alignment pins that thin can bend.' % (self.mark_dia, MIN_SAFE_DRILL)))
        if self.mark_ring <= 0:
            out.append(('error', 'Mark copper ring must be greater than zero.'))
        elif self.mark_ring < MIN_SAFE_RING:
            out.append(('warning', 'Mark copper ring %g mm is under %g mm: etching may eat it '
                        'away.' % (self.mark_ring, MIN_SAFE_RING)))
        if self.mark_keepout < 0:
            out.append(('error', 'Mark keep-out must not be negative.'))
        return out
