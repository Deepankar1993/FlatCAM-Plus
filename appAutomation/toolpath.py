# ##########################################################
# FlatCAM Evo: G-code toolpath - run time and animation    #
# Pure Python. NO Qt. Unit-testable headlessly.            #
# MIT Licence                                              #
# ##########################################################
"""
Reads G-code (the text a CNC Job writes) into straight moves, estimates how long the machine
needs, and gives the tool position at any moment of the run (for the animated preview).

Understood: G0/G1/G2/G3 (arcs by I/J or R), G4 dwell (P seconds), G20/G21, G90/G91, F, comments.
Time = cut length / feed + rapid length / rapid rate + dwells; acceleration is ignored, so a
real machine is somewhat slower on short moves.
"""
import bisect
import math
import re

_WORD = re.compile(r'([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))')
_COMMENT = re.compile(r'\([^)]*\)|;.*$')
MM_PER_IN = 25.4
ARC_STEP = math.radians(10)


class Move:
    __slots__ = ("x0", "y0", "z0", "x1", "y1", "z1", "rapid", "feed", "length", "dwell")

    def __init__(self, a, b, rapid, feed, dwell=0.0):
        self.x0, self.y0, self.z0 = a
        self.x1, self.y1, self.z1 = b
        self.rapid, self.feed = rapid, feed
        self.length = math.dist(a, b)
        self.dwell = dwell          # a G4 pause: the tool stands still this many seconds


class Toolpath:
    """Moves in file units; ``inch`` tells which. A G4 pause is a Move of no length with ``dwell``."""

    def __init__(self):
        self.moves = []
        self.inch = False
        self.no_feed = 0        # cutting moves with no F seen yet (timed at the rapid rate)
        self._times = None
        self._rapid = None

    # ------------------------------------------------------------------ timing
    def timeline(self, rapid_mm_min):
        """Cumulative end time (s) of every move at the given rapid rate (mm/min)."""
        if self._times is not None and self._rapid == rapid_mm_min:
            return self._times
        rapid = rapid_mm_min / MM_PER_IN if self.inch else rapid_mm_min
        t, out = 0.0, []
        for m in self.moves:
            if m.dwell:
                t += m.dwell
            else:
                rate = rapid if (m.rapid or not m.feed) else m.feed
                t += 60.0 * m.length / rate if rate > 0 else 0.0
            out.append(t)
        self._times, self._rapid = out, rapid_mm_min
        return out

    def estimate(self, rapid_mm_min):
        """{'total_s', 'cut_s', 'rapid_s', 'dwell_s', 'cut_mm', 'rapid_mm', 'plunges'}."""
        rapid = rapid_mm_min / MM_PER_IN if self.inch else rapid_mm_min
        f = MM_PER_IN if self.inch else 1.0
        cut_s = rapid_s = cut_len = rapid_len = dwell_s = 0.0
        plunges = 0
        for m in self.moves:
            if m.dwell:
                dwell_s += m.dwell
            elif m.rapid or not m.feed:
                rapid_len += m.length
                rapid_s += 60.0 * m.length / rapid if rapid > 0 else 0.0
            else:
                cut_len += m.length
                cut_s += 60.0 * m.length / m.feed
                if m.z1 < m.z0 and m.x1 == m.x0 and m.y1 == m.y0:
                    plunges += 1
        return {'total_s': cut_s + rapid_s + dwell_s, 'cut_s': cut_s, 'rapid_s': rapid_s,
                'dwell_s': dwell_s, 'cut_mm': cut_len * f, 'rapid_mm': rapid_len * f, 'plunges': plunges}

    def position_at(self, t, rapid_mm_min):
        """(x, y, z, index of the move under way) at ``t`` seconds into the run."""
        times = self.timeline(rapid_mm_min)
        if not self.moves:
            return 0.0, 0.0, 0.0, -1
        i = min(bisect.bisect_left(times, t), len(self.moves) - 1)
        m = self.moves[i]
        start = times[i - 1] if i else 0.0
        dur = times[i] - start
        k = 1.0 if dur <= 0 else min(max((t - start) / dur, 0.0), 1.0)
        return m.x0 + (m.x1 - m.x0) * k, m.y0 + (m.y1 - m.y0) * k, m.z0 + (m.z1 - m.z0) * k, i

    def duration(self, rapid_mm_min):
        times = self.timeline(rapid_mm_min)
        return times[-1] if times else 0.0


def parse_gcode(text):
    tp = Toolpath()
    pos = [0.0, 0.0, 0.0]
    motion, feed, absolute = 0, None, True
    for raw in text.splitlines():
        line = _COMMENT.sub('', raw.upper()).strip()
        if not line or line.startswith('%'):
            continue
        words = _WORD.findall(line)
        gs = [float(v) for k, v in words if k == 'G']
        vals = {k: float(v) for k, v in words if k != 'G'}
        for g in gs:
            if g == 20:
                tp.inch = True
            elif g == 21:
                tp.inch = False
            elif g == 90:
                absolute = True
            elif g == 91:
                absolute = False
            elif g in (0, 1, 2, 3):
                motion = int(g)
        if 'F' in vals:
            feed = vals['F']
        if 4 in gs:
            tp.moves.append(Move(tuple(pos), tuple(pos), True, None, dwell=vals.get('P', 0.0)))
            continue
        full_circle = motion in (2, 3) and ('I' in vals or 'J' in vals)     # 'G2 I-5' alone: a whole circle
        if not any(a in vals for a in 'XYZ') and not full_circle:
            continue
        target = list(pos)
        for n, a in enumerate('XYZ'):
            if a in vals:
                target[n] = vals[a] if absolute else pos[n] + vals[a]
        if motion in (2, 3) and (('I' in vals or 'J' in vals) or 'R' in vals):
            pts = _arc(pos, target, vals, motion == 2)
        else:
            pts = [target]
        rapid = motion == 0
        if not rapid and not feed:
            tp.no_feed += 1
        a = tuple(pos)
        for p in pts:
            tp.moves.append(Move(a, tuple(p), rapid, feed))
            a = tuple(p)
        pos = target
    return tp


def _arc(start, end, vals, cw):
    """Points along an XY arc (Z interpolated); centre from I/J (incremental) or R."""
    x0, y0 = start[0], start[1]
    x1, y1 = end[0], end[1]
    if 'I' in vals or 'J' in vals:
        cx, cy = x0 + vals.get('I', 0.0), y0 + vals.get('J', 0.0)
    else:
        r = vals['R']
        dx, dy = x1 - x0, y1 - y0
        d = math.hypot(dx, dy)
        if d == 0 or abs(r) < d / 2:
            return [end]
        h = math.sqrt(max(r * r - d * d / 4, 0.0))
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        # R > 0: the shorter arc; the centre side follows the direction
        # R > 0: the short arc, its centre right of the chord for G2 (left for G3); R < 0: the long one
        sgn = -1 if (cw ^ (r < 0)) else 1
        cx, cy = mx - sgn * h * dy / d, my + sgn * h * dx / d
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    sweep = a1 - a0
    if cw and sweep >= 0:
        sweep -= 2 * math.pi
    elif not cw and sweep <= 0:
        sweep += 2 * math.pi
    radius = math.hypot(x0 - cx, y0 - cy)
    n = max(1, int(abs(sweep) / ARC_STEP))
    pts = []
    for k in range(1, n + 1):
        a = a0 + sweep * k / n
        z = start[2] + (end[2] - start[2]) * k / n
        pts.append([cx + radius * math.cos(a), cy + radius * math.sin(a), z])
    pts[-1] = list(end)
    return pts


def cut_runs(tp):
    """The cutting paths as separate polylines: [(first move, last move, [(x, y), ...])].
    pts[0] is the first move's start and pts[k + 1] the end of move first + k, so a run drawn
    up to move i is pts[:i - first + 1] plus the tool's position. Rapid moves split runs."""
    runs, cur = [], None
    for i, m in enumerate(tp.moves):
        if m.rapid or m.dwell:
            if cur is not None:
                runs.append(cur)
                cur = None
            continue
        if cur is None:
            cur = [i, i, [(m.x0, m.y0)]]
        cur[1] = i
        cur[2].append((m.x1, m.y1))
    if cur is not None:
        runs.append(cur)
    # plunges and lifts alone (drilling) draw nothing
    return [tuple(r) for r in runs if any(p != r[2][0] for p in r[2])]


def format_duration(seconds):
    s = int(round(seconds))
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return "%d h %02d min %02d s" % (h, m, s) if h else "%d min %02d s" % (m, s)
