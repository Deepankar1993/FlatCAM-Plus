"""Minimal PDF writer for the xTool laser sheet (stdlib only, GUI-free).

A4 pages, the built-in Helvetica fonts (WinAnsi text), filled rectangles and lines, and a
flowing layout: headings, paragraphs and tables whose cells wrap. Coordinates are points
from the top-left corner of the page.
"""
import zlib

PAGE_W, PAGE_H = 595.0, 842.0          # A4 portrait, points
MARGIN = 36.0

# Helvetica / Helvetica-Bold advance widths (1/1000 em) for ASCII 32..126 (Adobe AFM)
_W = {
    False: [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556,
            556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667,
            667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722,
            667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500,
            556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278,
            556, 500, 722, 500, 500, 500, 334, 260, 334, 584],
    True: [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556,
           556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722,
           722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722,
           667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556,
           611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333,
           611, 556, 778, 556, 556, 500, 389, 280, 389, 584]}


def text_width(s, size, bold=False):
    w = _W[bold]
    return sum(w[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in s) * size / 1000.0


def wrap(s, width, size, bold=False):
    """Lines of ``s`` no wider than ``width`` (words longer than a line are cut)."""
    out = []
    for para in str(s).split('\n'):
        line = ''
        for word in para.split(' '):
            trial = word if not line else line + ' ' + word
            if text_width(trial, size, bold) <= width:
                line = trial
                continue
            if line:
                out.append(line)
            while text_width(word, size, bold) > width and len(word) > 1:
                cut = len(word)
                while cut > 1 and text_width(word[:cut], size, bold) > width:
                    cut -= 1
                out.append(word[:cut])
                word = word[cut:]
            line = word
        out.append(line)
    return out


def _esc(s):
    b = str(s).encode('cp1252', 'replace')
    return b.replace(b'\\', b'\\\\').replace(b'(', b'\\(').replace(b')', b'\\)')


def hex_rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


class Sheet:
    """Flowing A4 document. Call heading / para / table, then ``to_bytes()``."""

    def __init__(self):
        self.pages = []
        self.y = 0.0
        self._new_page()

    # ---------------------------------------------------------------- drawing
    def _new_page(self):
        self.pages.append([])
        self.y = MARGIN

    def _ops(self):
        return self.pages[-1]

    def text(self, x, y, s, size=10, bold=False, rgb=(0, 0, 0)):
        """``y`` is the baseline, from the top of the page."""
        self._ops().append(b'BT /%s %g Tf %g %g %g rg %g %g Td (%s) Tj ET' % (
            b'F2' if bold else b'F1', size, rgb[0], rgb[1], rgb[2], x, PAGE_H - y, _esc(s)))

    def rect(self, x, y, w, h, fill=None, stroke=None, lw=0.5):
        if fill is not None:
            self._ops().append(b'%g %g %g rg %g %g %g %g re f' % (
                fill[0], fill[1], fill[2], x, PAGE_H - y - h, w, h))
        if stroke is not None:
            self._ops().append(b'%g w %g %g %g RG %g %g %g %g re S' % (
                lw, stroke[0], stroke[1], stroke[2], x, PAGE_H - y - h, w, h))

    def hline(self, x0, x1, y, rgb=(0.8, 0.8, 0.8), lw=0.5):
        self._ops().append(b'%g w %g %g %g RG %g %g m %g %g l S' % (
            lw, rgb[0], rgb[1], rgb[2], x0, PAGE_H - y, x1, PAGE_H - y))

    def need(self, h):
        """Start a new page unless ``h`` points still fit."""
        if self.y + h > PAGE_H - MARGIN:
            self._new_page()

    # ---------------------------------------------------------------- flow
    def heading(self, s, size=14):
        self.need(size * 2.6)
        self.y += size * 1.3
        self.text(MARGIN, self.y, s, size, True)
        self.y += size * 0.6

    def para(self, s, size=9.5, bold=False, rgb=(0.15, 0.15, 0.15), indent=0.0):
        lines = wrap(s, PAGE_W - 2 * MARGIN - indent, size, bold)
        for ln in lines:
            self.need(size * 1.35)
            self.y += size * 1.35
            self.text(MARGIN + indent, self.y, ln, size, bold, rgb)
        self.y += size * 0.35

    def table(self, header, rows, widths, size=9.0):
        """Rows of cells; a cell may be ('swatch', '#RRGGBB', text). ``widths`` are fractions
        of the text width."""
        total = PAGE_W - 2 * MARGIN
        ws = [f * total for f in widths]
        lead, pad = size * 1.3, 4.0

        def cell_lines(c, w, bold):
            if isinstance(c, tuple) and c and c[0] == 'swatch':
                return wrap(c[2], w - 2 * pad - 14, size, bold)
            return wrap(c, w - 2 * pad, size, bold)

        def draw_row(cells, bold):
            lines = [cell_lines(c, w, bold) for c, w in zip(cells, ws)]
            h = max(len(ls) for ls in lines) * lead + 2 * pad
            self.need(h)
            if bold:
                self.rect(MARGIN, self.y, total, h, fill=(0.93, 0.92, 0.9))
            x = MARGIN
            for c, w, ls in zip(cells, ws, lines):
                tx = x + pad
                if isinstance(c, tuple) and c and c[0] == 'swatch':
                    self.rect(tx, self.y + pad + 1, 10, 10, fill=hex_rgb(c[1]),
                              stroke=(0.4, 0.4, 0.4))
                    tx += 14
                for i, ln in enumerate(ls):
                    self.text(tx, self.y + pad + (i + 1) * lead - size * 0.28, ln, size, bold)
                x += w
            self.y += h
            self.hline(MARGIN, MARGIN + total, self.y)

        self.need(lead * 3)
        self.hline(MARGIN, MARGIN + total, self.y)
        draw_row(header, True)
        for r in rows:
            draw_row(r, False)
        self.y += 6

    # ---------------------------------------------------------------- output
    def to_bytes(self):
        objs = []

        def add(b):
            objs.append(b)
            return len(objs)

        f1 = add(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>')
        f2 = add(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold '
                 b'/Encoding /WinAnsiEncoding >>')
        pages_id = len(objs) + 1 + 2 * len(self.pages)      # placeholder number, fixed below
        kids = []
        for i, ops in enumerate(self.pages):
            body = b'\n'.join(ops)
            # page number in the footer
            body += b'\nBT /F1 8 Tf 0.45 0.45 0.45 rg %g %g Td (Page %d of %d) Tj ET' % (
                PAGE_W - MARGIN - 50, MARGIN / 2, i + 1, len(self.pages))
            data = zlib.compress(body)
            c = add(b'<< /Length %d /Filter /FlateDecode >>\nstream\n' % len(data) + data
                    + b'\nendstream')
            kids.append(add(b'<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %g %g] '
                            b'/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> /Contents %d 0 R >>'
                            % (pages_id, PAGE_W, PAGE_H, f1, f2, c)))
        assert add(b'<< /Type /Pages /Kids [%s] /Count %d >>' % (
            b' '.join(b'%d 0 R' % k for k in kids), len(kids))) == pages_id
        cat = add(b'<< /Type /Catalog /Pages %d 0 R >>' % pages_id)
        out = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
        offs = []
        for i, o in enumerate(objs, 1):
            offs.append(len(out))
            out += b'%d 0 obj\n' % i + o + b'\nendobj\n'
        xref = len(out)
        out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1)
        for o in offs:
            out += b'%010d 00000 n \n' % o
        out += b'trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (
            len(objs) + 1, cat, xref)
        return bytes(out)
