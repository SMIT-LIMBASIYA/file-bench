"""Read what is on a PDF page, and change it in place.

A page's text is offered as pieces (a run of text on one line) and paragraphs
(pieces that flow together). A change removes only the letters concerned, leaves
everything behind them alone, and writes the new text in the same font.
"""
import io
import math
import statistics
from collections import Counter
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher

import pymupdf
from PIL import Image

from . import fonts, imaging
from .errors import UserError

KEEP_IMAGES = pymupdf.PDF_REDACT_IMAGE_NONE
KEEP_LINES = pymupdf.PDF_REDACT_LINE_ART_NONE
MAX_TEXT = 20_000


@dataclass(frozen=True)
class Style:
    font: str
    size: float
    color: int
    flags: int
    alpha: float = 1.0
    rise: float = 0.0  # superscripts sit above the line
    bold: bool | None = None  # None: as the font is
    italic: bool | None = None


@dataclass
class Char:
    c: str
    style: Style
    start: float  # along the line
    end: float
    kept: float | None = None  # distance to the next letter in the original, while both stay


@dataclass
class Piece:
    id: str
    chars: list
    origin: tuple  # start of the baseline
    dir: tuple
    block: int
    bbox: tuple = None
    para: str | None = None

    @property
    def text(self):
        return "".join(c.c for c in self.chars)

    @property
    def width(self):
        return self.chars[-1].end - self.chars[0].start

    @property
    def style(self):
        return Counter(c.style for c in self.chars if c.c != " ").most_common(1)[0][0]


@dataclass
class Para:
    id: str
    pieces: list
    align: str = "left"
    left: float = 0
    right: float = 0
    indent: float = 0
    leading: float = 0
    joins: list = field(default_factory=list)

    @property
    def chars(self):
        out = []
        for i, p in enumerate(self.pieces):
            out += p.chars
            if i < len(self.pieces) - 1 and self.joins[i]:
                out.append(Char(" ", p.chars[-1].style, 0, 0))
        return out

    @property
    def text(self):
        return "".join(c.c for c in self.chars)


# ---------- reading ----------

def _along(point, d):
    return point[0] * d[0] + point[1] * d[1]


def _hidden_origins(page):
    """Where invisible text sits, such as the search layer behind a scan."""
    return {
        (round(c[2][0]), round(c[2][1]))
        for span in page.get_texttrace() if span["type"] == 3 or span["opacity"] == 0
        for c in span["chars"]
    }


def pieces(page):
    hidden = _hidden_origins(page)
    out = []
    flags = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE
    for b, block in enumerate(page.get_text("rawdict", flags=flags)["blocks"]):
        for line in block.get("lines", []):
            d = tuple(round(v, 4) for v in line["dir"])
            if min(abs(d[0]), abs(d[1])) > 0.01 or line.get("wmode"):
                continue  # slanted text, such as a watermark
            row, base = [], None
            for span in line["spans"]:
                for ch in span["chars"]:
                    o = ch["origin"]
                    if (round(o[0]), round(o[1])) in hidden:
                        continue
                    n = (d[1], -d[0])  # points up from the baseline
                    height = o[0] * n[0] + o[1] * n[1]
                    base = (height, span["size"]) if base is None or span["size"] > base[1] * 1.15 else base
                    ends = sorted((_along(ch["bbox"][:2], d), _along(ch["bbox"][2:], d)))
                    style = Style(span["font"], round(span["size"], 3), span["color"], span["flags"] & 0b11110, span.get("alpha", 255) / 255)
                    row.append((" " if ch["c"] == "\u00a0" else ch["c"], style, ends[0], ends[1], o, height))
            for part in _split_gaps(row):
                chars = []
                for c, style, s, e, o, h in part:
                    rise = h - base[0]
                    chars.append(Char(c, replace(style, rise=round(rise, 2)) if abs(rise) > 0.5 else style, s, e))
                i = len(out)
                first = part[0]
                origin = (first[4][0] - (first[5] - base[0]) * d[1], first[4][1] + (first[5] - base[0]) * d[0])
                p = Piece(f"t{i}", chars, origin, d, b)
                p.bbox = tuple(_box(p))
                out.append(p)
    return out


def _split_gaps(row):
    parts, cur = [], []
    for item in row:
        size = item[1].size
        wide_space = item[0].isspace() and item[3] - item[2] > 1.3 * size
        jump = cur and abs(item[2] - cur[-1][3]) > 1.3 * size
        if wide_space or jump:
            parts.append(cur)
            cur = []
        if not wide_space:
            cur.append(item)
    parts.append(cur)
    for part in parts:
        while part and part[0][0].isspace():
            part.pop(0)
        while part and part[-1][0].isspace():
            part.pop()
        if part:
            yield part


def _band(piece, start, end, low, high):
    """A box along the line, from low to high above the baseline."""
    d, n = piece.dir, (piece.dir[1], -piece.dir[0])
    s0 = _along(piece.origin, d)
    pts = [
        (piece.origin[0] + (a - s0) * d[0] + h * n[0], piece.origin[1] + (a - s0) * d[1] + h * n[1])
        for a in (start, end) for h in (low, high)
    ]
    return pymupdf.Rect(min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def _box(piece):
    size = max(c.style.size for c in piece.chars)
    return _band(piece, piece.chars[0].start, piece.chars[-1].end, -0.25 * size, 0.85 * size)


def paragraphs(all_pieces):
    out = []
    blocks = {}
    for p in all_pieces:
        if p.dir == (1.0, 0.0):
            blocks.setdefault(p.block, []).append(p)
    for group in blocks.values():
        rows = Counter(round(p.origin[1]) for p in group)
        run = []
        for p in group:
            if rows[round(p.origin[1])] > 1:  # side by side, so a table or columns
                _finish(run, out)
                run = []
                continue
            if run and not _continues(run, p, max(q.chars[-1].end for q in group)):
                _finish(run, out)
                run = []
            run.append(p)
        _finish(run, out)
    return out


def _continues(run, p, right):
    last = run[-1]
    size = last.style.size
    gap = p.origin[1] - last.origin[1]
    if abs(p.style.size - size) > 0.15 * size or not 0.8 * size < gap < 2.3 * size:
        return False
    if len(run) > 1 and abs(gap - (last.origin[1] - run[-2].origin[1])) > 0.2 * size:
        return False
    centred = abs((p.bbox[0] + p.bbox[2]) - (last.bbox[0] + last.bbox[2])) < 3
    first_word = next(iter(p.text.split()), "")
    word = len(first_word) * 0.5 * size
    if not centred and last.chars[-1].end + word + 0.25 * size < right - 1.5 * size:
        return False  # the next word would have fitted, so the line ended on purpose
    if len(run) > 1 and not centred and abs(p.bbox[0] - last.bbox[0]) > 0.5 * size:
        return False
    return not first_word[:1] in {"•", "▪", "◦", "–", "‣", "●", "o" if first_word == "o" else "•"}


def _finish(run, out):
    if len(run) < 2:
        return
    para = Para(f"p{len(out)}", list(run))
    lefts, rights = [p.chars[0].start for p in run], [p.chars[-1].end for p in run]
    para.left = min(lefts[1:])
    para.right = max(rights)
    para.indent = lefts[0] - para.left
    para.leading = statistics.median(b.origin[1] - a.origin[1] for a, b in zip(run, run[1:]))
    mids = [(a + b) / 2 for a, b in zip(lefts, rights)]
    if len(run) > 2 and max(rights[:-1]) - min(rights[:-1]) < 1.5:
        para.align = "justify"
    elif max(mids) - min(mids) < 1.5 and max(lefts) - min(lefts) > 3:
        para.align, para.indent, para.left = "center", 0, min(lefts)
    elif max(rights) - min(rights) < 1.5 and max(lefts) - min(lefts) > 3:
        para.align, para.indent, para.left = "right", 0, min(lefts)
    for a in run[:-1]:
        para.joins.append(not a.text.endswith(("-", "\u00ad")))
    for p in run:
        p.para = para.id
    out.append(para)


def images(page):
    out = []
    names = {}
    for e in page.get_images(full=True):
        names.setdefault(e[0], e)
    for i, info in enumerate(page.get_image_info(xrefs=True)):
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if not info["xref"] or r.is_empty or info["xref"] not in names:
            continue
        out.append({"id": f"i{i}", "xref": info["xref"], "bbox": [round(v, 2) for v in info["bbox"]],
                    "full_page": abs(r) > 0.85 * abs(page.rect), "transform": info["transform"], "entry": names[info["xref"]]})
    return out


def read_page(doc, number):
    page = _page(doc, number)
    ps = pieces(page)
    paras = paragraphs(ps)
    imgs = images(page)

    def style_info(s):
        fam, bold, italic = fonts.describe(s.font, s.flags)
        look = "monospace" if s.flags & 8 else "serif" if s.flags & 4 else "sans-serif"
        shown = s.font.split("+")[-1]
        return {"font": s.font, "font_name": shown, "look": look, "size": round(s.size, 2),
                "color": f"#{s.color:06x}", "bold": bold, "italic": italic}

    return {
        "number": number, "width": page.rect.width, "height": page.rect.height,
        "pieces": [{"id": p.id, "text": p.text, "bbox": [round(v, 2) for v in p.bbox], "para": p.para,
                    "angle": round(math.degrees(math.atan2(p.dir[1], p.dir[0]))), "mixed": len({c.style for c in p.chars if c.c != " "}) > 1,
                    **style_info(p.style)} for p in ps],
        "paragraphs": [{"id": q.id, "text": q.text, "align": q.align, "lines": len(q.pieces), "leading": round(q.leading, 2),
                        "bbox": [round(min(p.bbox[0] for p in q.pieces), 2), round(q.pieces[0].bbox[1], 2),
                                 round(max(p.bbox[2] for p in q.pieces), 2), round(q.pieces[-1].bbox[3], 2)]} for q in paras],
        "images": [{k: m[k] for k in ("id", "bbox", "full_page")} for m in imgs],
        "scan": not ps and any(m["full_page"] for m in imgs),
    }


def _page(doc, number):
    if not isinstance(number, int) or not 1 <= number <= doc.page_count:
        raise UserError("That page doesn't exist.")
    return doc[number - 1]


# ---------- writing ----------

class Writer:
    """Measures and draws styled text, noting any letter its own font couldn't supply."""

    def __init__(self, doc, page):
        self.doc, self.page = doc, page
        self.found = {}
        self.missing = {}

    def _pick(self, style, ch):
        key = (style.font, style.flags, style.bold, style.italic)
        if key not in self.found:
            fam, was_bold, was_italic = fonts.describe(style.font, style.flags)
            bold = was_bold if style.bold is None else style.bold
            italic = was_italic if style.italic is None else style.italic
            name = style.font
            if (bold, italic) != (was_bold, was_italic):
                name = next((e[3] for e in self.page.get_fonts(full=True)
                             if fonts.describe(e[3]) == (fam, bold, italic)), None)
            own = fonts.embedded(self.doc, self.page, name) if name else None
            self.found[key] = (own, fonts.closest(style.font, style.flags, bold, italic))
        own, near = self.found[key]
        if own and own.has(ch):
            return own.font
        if own and ch != " " and not (near.has_glyph(ord(ch)) and fonts.is_same_family(style.font, near)):
            self.missing.setdefault(style.font.split("+")[-1], set()).add(ch)
        if near.has_glyph(ord(ch)):
            return near
        other = fonts.covering(ch)
        if other is None:
            raise UserError(f"No font here can draw “{ch}”.")
        return other

    def advance(self, char, extra=0.0):
        """How far the pen moves. extra widens spaces the user added."""
        if char.kept is not None:
            return char.kept
        font = self._pick(char.style, char.c)
        return font.glyph_advance(ord(char.c)) * char.style.size + (extra if char.c == " " else 0)

    def share_joined(self, chars):
        """Letters drawn as one shape, such as fi, report all their width on the first. Split it fairly."""
        i = 0
        while i < len(chars):
            j = i + 1
            while j < len(chars) and chars[j].c != " " and chars[j].kept is not None and chars[j].kept < 0.02 * chars[j].style.size:
                j += 1
            group = chars[i:j]
            if len(group) > 1 and group[0].kept is not None:
                total = sum(c.kept for c in group)
                own = [self._pick(c.style, c.c).glyph_advance(ord(c.c)) for c in group]
                for c, width in zip(group, own):
                    c.kept = total * width / (sum(own) or 1)
            i = j

    def width(self, chars, extra=0.0):
        return sum(self.advance(c, extra) for c in chars)

    def draw(self, origin, d, chars, extra=0.0):
        """Write one line from origin. extra is added to every space. Returns its length."""
        x, segments = 0.0, []
        natural = 0.0  # where the current segment's own letter widths have reached
        for c in chars:
            font = self._pick(c.style, c.c)
            if segments and segments[-1][0] is font and segments[-1][1] == c.style and abs(x - natural) < 0.004 * c.style.size:
                segments[-1][2] += c.c
            else:
                if segments and x > natural + 0.1 * c.style.size:
                    segments[-1][2] = segments[-1][2].rstrip(" ")  # the wide gap itself reads as a space
                segments.append([font, c.style, c.c, x])
                natural = x
            natural += font.glyph_advance(ord(c.c)) * c.style.size
            x += self.advance(c, extra)
        groups = {}
        for font, style, text, at in segments:
            groups.setdefault((style.color, style.alpha), []).append((font, style, text, at))
        start = pymupdf.Point(origin)
        for (color, alpha), parts in groups.items():
            tw = pymupdf.TextWriter(self.page.rect)
            for font, style, text, at in parts:
                if text.strip():
                    tw.append(start + (at, -style.rise), text, font=font, fontsize=style.size)
            if tw.text_rect.is_empty and not tw.used_fonts:
                continue
            rgb = tuple(((color >> s) & 255) / 255 for s in (16, 8, 0))
            morph = None if d == (1.0, 0.0) else (start, pymupdf.Matrix(d[0], -d[1], d[1], d[0], 0, 0))
            tw.write_text(self.page, color=rgb, opacity=alpha if alpha < 1 else -1, morph=morph)
        return x

    def notes(self):
        return [
            f"This PDF's copy of {name} doesn't include {' '.join(sorted(chars))}, so the closest matching font was used for {'it' if len(chars) == 1 else 'them'}."
            for name, chars in self.missing.items()
        ]


def _restyle(old, text, op):
    """Letters that didn't change keep their style. New ones take the style beside them."""
    before = "".join(c.c for c in old)
    out = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, before, text, autojunk=False).get_opcodes():
        if tag == "equal":
            out += [replace(c, kept=old[k + 1].start - c.start if k + 1 < i2 else None) for k, c in enumerate(old[i1:i2], i1)]
        elif tag in ("replace", "insert"):
            src = old[i1] if tag == "replace" else old[max(0, i1 - 1)]
            out += [Char(c, src.style, 0, 0) for c in text[j1:j2]]
    main = Counter(c.style.size for c in old).most_common(1)[0][0]
    changes = {}
    if op.get("color"):
        changes["color"] = _colour(op["color"])
    for key in ("bold", "italic"):
        if op.get(key) is not None:
            changes[key] = bool(op[key])
    scale = _size(op["size"]) / main if op.get("size") else 1
    if changes or scale != 1:
        for c in out:
            c.kept = None
            c.style = replace(c.style, size=c.style.size * scale, rise=c.style.rise * scale, **changes)
    return out


def _colour(value):
    try:
        return int(str(value).lstrip("#"), 16) & 0xFFFFFF
    except ValueError:
        raise UserError("Colours look like #1a2b3c.")


def _size(value):
    size = float(value)
    if not 1 <= size <= 500:
        raise UserError("Text size can be 1 to 500 points.")
    return size


def _clean(text, multiline=False):
    text = str(text).replace("\r", "").replace("\t", "    ").replace("\u00a0", " ")
    if len(text) > MAX_TEXT:
        raise UserError("That's too much text for one change.")
    if not multiline:
        text = " ".join(text.split("\n"))
    return "".join(c for c in text if c == "\n" or ord(c) >= 32)


def _remove(page, items):
    """Remove letters only. items are (piece, chars) with chars next to each other."""
    for piece, chars in items:
        size = min(c.style.size for c in chars)
        rise = chars[0].style.rise if len({c.style.rise for c in chars}) == 1 else 0
        a, b = chars[0], chars[-1]
        inset = lambda c: min(0.2 * abs(c.end - c.start), 1.0)
        box = _band(piece, a.start + inset(a), b.end - inset(b), rise + 0.15 * size, rise + 0.35 * size)
        page.add_redact_annot(box, fill=False, cross_out=False)
    if items:
        page.apply_redactions(images=KEEP_IMAGES, graphics=KEEP_LINES, text=pymupdf.PDF_REDACT_TEXT_REMOVE)


def _runs(piece):
    """Split a piece where the height changes, so each removal box crosses its letters."""
    out = []
    for c in piece.chars:
        if out and out[-1][1][-1].style.rise == c.style.rise:
            out[-1][1].append(c)
        else:
            out.append((piece, [c]))
    return out


def _spacing(writer, chars, width):
    """Extra room per space the original line had, as justified text does."""
    spaces = sum(c.c == " " for c in chars)
    if not spaces:
        return 0.0
    extra = (width - writer.width(chars)) / spaces
    return extra if abs(extra) < 0.6 * chars[0].style.size else 0.0


def edit_text(doc, page, op):
    all_pieces = pieces(page)
    paras = paragraphs(all_pieces)
    if op["id"].startswith("p"):
        para = next((p for p in paras if p.id == op["id"]), None)
        if not para:
            raise UserError("That paragraph has changed. Click it again.")
        return _edit_paragraph(doc, page, para, all_pieces, op)
    piece = next((p for p in all_pieces if p.id == op["id"]), None)
    if not piece:
        raise UserError("That text has changed. Click it again.")
    return _edit_piece(doc, page, piece, all_pieces, op)


def _edit_piece(doc, page, piece, everything, op):
    text = _clean(op["text"])
    w = Writer(doc, page)
    new = _restyle(piece.chars, text, op)
    if text.strip() and fonts.script_fonts(text):
        _remove(page, _runs(piece))
        return _draw_shaped(page, piece.origin, piece.dir, text, new[0].style, None)
    # Measure and load fonts first: removing the text can drop its font from the page
    extra = _spacing(w, piece.chars, piece.width) if new else 0
    w.share_joined(new)
    length = w.width(new, extra)
    align = op.get("align") or _guess_align(page, piece, everything)
    shift = {"left": 0, "center": (piece.width - length) / 2, "right": piece.width - length}[align]
    d = piece.dir
    origin = (piece.origin[0] + shift * d[0], piece.origin[1] + shift * d[1])
    _remove(page, _runs(piece))
    if new and text.strip():
        w.draw(origin, d, new, extra)
    notes = w.notes()
    if d == (1.0, 0.0) and length > piece.width:
        x0, x1 = origin[0], origin[0] + length
        beside = [p for p in everything if p is not piece and p.dir == d and abs(p.origin[1] - piece.origin[1]) < 0.6 * piece.style.size]
        if x1 > page.rect.width - 2 or x0 < 2:
            notes.append("This line now runs off the page. Shorten it, or edit it as a paragraph so it wraps.")
        elif any(p.bbox[0] < x1 and p.bbox[2] > x0 for p in beside):
            notes.append("This line now touches the text beside it.")
    return notes


def _guess_align(page, piece, everything):
    if piece.dir != (1.0, 0.0):
        return "left"
    mid = (piece.bbox[0] + piece.bbox[2]) / 2
    left = min((p.bbox[0] for p in everything if p.dir == piece.dir), default=0)
    return "center" if abs(mid - page.rect.width / 2) < 2 and piece.bbox[0] - left > 10 else "left"


def _wrap(w, chars, first, rest):
    """Break styled letters into lines no wider than allowed."""
    lines, line = [], []
    words, word = [], []
    for c in chars:
        if c.c == "\n":
            words += [word, "\n"]
            word = []
        elif c.c == " ":
            words.append(word)
            word = [c]  # a word carries the space before it
        else:
            word.append(c)
    words.append(word)
    used = 0.0
    for item in words:
        if item == "\n":
            lines.append((line, True))
            line, used = [], 0.0
            continue
        size = w.width(item)
        limit = first if not lines else rest
        if line and used + size > limit + 0.01:
            lines.append((line, False))
            line, used = [], 0.0
            if item and item[0].c == " ":
                item = item[1:]
                size = w.width(item)
        line = line + item
        used += size
    lines.append((line, True))
    return lines


def _edit_paragraph(doc, page, para, everything, op):
    text = _clean(op["text"], multiline=True)
    w = Writer(doc, page)
    old = para.chars
    new = [replace(c, kept=None) for c in _restyle(old, text, op)]
    first = para.pieces[0]
    doomed = [r for p in para.pieces for r in _runs(p)]
    scale = _size(op["size"]) / Counter(c.style.size for c in old).most_common(1)[0][0] if op.get("size") else 1
    leading = para.leading * scale
    align = op.get("align") or para.align
    full = para.right - para.left
    if text.strip() and fonts.script_fonts(text):
        _remove(page, doomed)
        return _draw_shaped(page, (para.left, first.origin[1]), (1.0, 0.0), text, new[0].style, full, leading)
    # Printed widths differ from ours by tiny amounts. Allow for that so untouched lines don't rewrap.
    widest = max(w.width(p.chars) for p in para.pieces)
    room = max(full, widest if align != "justify" else full) + 0.5
    if align == "justify":
        room = max(room, min(widest, full * 1.02))
    lines = _wrap(w, new, room - para.indent, room) if text.strip() else []
    _remove(page, doomed)
    y = first.origin[1]
    for i, (line, last) in enumerate(lines):
        if i:
            y = para.pieces[i].origin[1] if scale == 1 and i < len(para.pieces) else y + leading
        while line and line[-1].c == " ":
            line = line[:-1]
        if not line:
            continue
        x = para.left + (para.indent if i == 0 else 0)
        length, spaces, extra = w.width(line), sum(c.c == " " for c in line), 0.0
        if align == "justify" and not last and spaces:
            extra = (para.right - x - length) / spaces
        elif align == "center":
            x = (para.left + para.right - length) / 2
        elif align == "right":
            x = para.right - length
        w.draw((x, y), (1.0, 0.0), line, extra)
    notes = w.notes()
    grew = len(lines) - len(para.pieces)
    if grew > 0:
        old_bottom = para.pieces[-1].origin[1]
        below = [p for p in everything if p.para != para.id and old_bottom < p.bbox[1] + 0.6 * p.style.size < y + 0.3 * leading
                 and p.bbox[0] < para.right and p.bbox[2] > para.left]
        if y > page.rect.height - 4:
            notes.append("The paragraph now runs off the bottom of the page.")
        elif below or _touches_lines(page, pymupdf.Rect(para.left, old_bottom + 0.3 * leading, para.right, y + 0.3 * leading)):
            notes.append(f"The paragraph is {grew} line{'s' * (grew > 1)} longer and now overlaps what's below it. Use a smaller size or fewer words.")
    return notes


def _touches_lines(page, area):
    """Whether a table border or shape edge crosses an area. Backgrounds that hold all of it don't count."""
    for shape in page.get_drawings():
        r = shape["rect"] + (-0.5, -0.5, 0.5, 0.5)
        if r.intersects(area) and not r.contains(area):
            return True
    return False


def _draw_shaped(page, origin, d, text, style, width, leading=None):
    """Scripts such as Hindi, Gujarati and Arabic need their letters joined, so an HTML layout engine draws them."""
    if d != (1.0, 0.0):
        raise UserError("Sideways text in this script can't be edited.")
    families = fonts.script_fonts(text)
    fam, bold, italic = fonts.describe(style.font, style.flags)
    bold = bold if style.bold is None else style.bold
    path = fonts.system_path([fam] if fam in families else families, bold)
    css, archive = "", None
    if path:
        import os
        archive = pymupdf.Archive(os.path.dirname(path))
        css = f"@font-face {{font-family: own; src: url({os.path.basename(path)});}}"
    css += (f"* {{font-family: own, sans-serif; font-size: {style.size}px; color: #{style.color:06x}; margin: 0; padding: 0;"
            f"line-height: {leading / style.size if leading else 1.2};}}")
    esc = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
    html = f"<p{'' if width else ' style=\"white-space:nowrap\"'}>{esc}</p>"
    box_w = width + 1 if width else 5000
    # Draw once on a spare page to learn where the baseline lands
    trial = pymupdf.open()
    tp = trial.new_page(width=max(box_w, 100), height=5000)
    tp.insert_htmlbox((0, 0, box_w, 5000), html, css=css, archive=archive)
    first = tp.get_texttrace()
    if not first:
        raise UserError("No font here can draw that text.")
    base = first[0]["chars"][0][2][1]
    height = tp.get_text("dict")["blocks"][-1]["bbox"][3] + style.size
    r = pymupdf.Rect(origin[0], origin[1] - base, origin[0] + box_w, origin[1] - base + height)
    page.insert_htmlbox(r, html, css=css, archive=archive)
    return ["This script is drawn with a full matching font, so it may differ slightly from the original."]


def add_text(doc, page, op):
    text = _clean(op["text"], multiline=True).strip("\n")
    if not text.strip():
        raise UserError("Type some text first.")
    x, y = float(op["x"]), float(op["y"])
    all_pieces = [p for p in pieces(page) if p.dir == (1.0, 0.0)]
    if not fonts.script_fonts(text):  # a Hindi font, say, is a poor model for English text
        all_pieces = [p for p in all_pieces if not fonts.script_fonts(p.text)] or all_pieces
    like = next((p for p in all_pieces if p.id == op.get("like")), None) or min(
        all_pieces, key=lambda p: math.hypot(max(p.bbox[0] - x, 0, x - p.bbox[2]), 2 * max(p.bbox[1] - y, 0, y - p.bbox[3])), default=None)
    style = replace(like.style, rise=0.0) if like else Style("Helvetica", 12, 0, 0)
    chars = _restyle([Char("x", style, 0, 0)], text, op)
    style = chars[0].style
    if fonts.script_fonts(text):
        return _draw_shaped(page, (x, y), (1.0, 0.0), text, style, None)
    w = Writer(doc, page)
    line_no = 0
    for line in "".join(c.c for c in chars).split("\n"):
        w.draw((x, y + line_no * style.size * 1.2), (1.0, 0.0), [Char(c, style, 0, 0) for c in line])
        line_no += 1
    return w.notes()


# ---------- pictures ----------

def _picture(data, blend, name="That picture"):
    img = imaging.open_image(data, name)[0]
    if blend:
        img = imaging.drop_background(img)
    longest = max(img.size)
    if longest > 3000:
        img = imaging._scaled(img, 3000 / longest)
    return imaging.encode(img, "png" if img.mode == "RGBA" or img.getcolors(4096) else "jpg", quality=92).data


def _rect(page, values):
    r = pymupdf.Rect(*map(float, values)).normalize()
    if r.width < 2 or r.height < 2 or not r.intersects(page.rect):
        raise UserError("Draw a larger area on the page.")
    return r


def add_image(doc, page, op, data):
    page.insert_image(_rect(page, op["rect"]), stream=_picture(data, op.get("blend")), keep_proportion=not op.get("stretch"))
    return []


def _find_image(page, wanted):
    got = next((m for m in images(page) if m["id"] == wanted), None)
    if not got:
        raise UserError("That picture has changed. Click it again.")
    return got


def change_image(doc, page, op, data=None):
    """Move or resize a picture, or put another in its place."""
    old = _find_image(page, op["id"])
    rect = _rect(page, op.get("rect") or old["bbox"])
    if data:
        stream = _picture(data, op.get("blend"))
        _unlink_image(doc, page, old)
        page.insert_image(rect, stream=stream)
        return []
    a, b, c, d = old["transform"][:4]
    if abs(b) > 0.01 * abs(a or 1) or abs(c) > 0.01 * abs(d or 1):
        raise UserError("This picture is stored turned, so it can't be moved. You can replace or delete it.")
    if a > 0 and d > 0:
        _unlink_image(doc, page, old)
        page.insert_image(rect, xref=old["xref"], keep_proportion=False)
        return []
    pix = pymupdf.Pixmap(doc, old["xref"])
    smask = doc.extract_image(old["xref"]).get("smask", 0)
    if smask:
        pix = pymupdf.Pixmap(pymupdf.Pixmap(pix, 0) if pix.alpha else pix, pymupdf.Pixmap(doc, smask))
    if pix.colorspace and pix.colorspace.n > 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    if a < 0:
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
    if d < 0:
        img = img.transpose(Image.FLIP_TOP_BOTTOM)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    _unlink_image(doc, page, old)
    page.insert_image(rect, stream=buf.getvalue(), keep_proportion=False)
    return []


def delete_image(doc, page, op):
    _unlink_image(doc, page, _find_image(page, op["id"]))
    return []


def _unlink_image(doc, page, image):
    """Empty this page's use of a picture. Other pages may share it, so the picture itself stays."""
    entry = image["entry"]
    name, holder = entry[7], entry[9] or page.xref
    _own_dict(doc, holder, "Resources")
    _own_dict(doc, holder, "Resources/XObject")
    blank = doc.get_new_xref()
    doc.update_object(blank, "<</Type/XObject/Subtype/Form/BBox[0 0 0 0]>>")
    doc.update_stream(blank, b" ", new=True)
    doc.xref_set_key(holder, f"Resources/XObject/{name}", f"{blank} 0 R")


def _own_dict(doc, holder, key):
    """Give this object its own copy of a dictionary that other pages may share."""
    kind, value = doc.xref_get_key(holder, key)
    seen = holder
    while kind == "null" and key == "Resources":  # inherited from a parent
        pk, pv = doc.xref_get_key(seen, "Parent")
        if pk != "xref":
            raise UserError("This picture can't be changed separately.")
        seen = int(pv.split()[0])
        kind, value = doc.xref_get_key(seen, key)
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]), compressed=True)
    if kind == "xref" or seen != holder:
        doc.xref_set_key(holder, key, value)


# ---------- erasing ----------

def background(page, rect):
    """The commonest colour just around an area."""
    zoom = 2
    outer = pymupdf.Rect(rect.x0 - 4, rect.y0 - 4, rect.x1 + 4, rect.y1 + 4) & page.rect
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=outer, alpha=False)
    img = pix.pil_image().convert("RGB")
    ring = Counter()
    w, h = img.size
    px = img.load()
    for x in range(w):
        for y in (*range(min(6, h)), *range(max(0, h - 6), h)):
            ring[px[x, y]] += 1
    for y in range(h):
        for x in (*range(min(6, w)), *range(max(0, w - 6), w)):
            ring[px[x, y]] += 1
    top, count = ring.most_common(1)[0]
    if count > 0.4 * sum(ring.values()):
        return tuple(v / 255 for v in top)
    near = [(c, n) for c, n in ring.items() if all(abs(a - b) <= 12 for a, b in zip(c, top))]
    total = sum(n for _, n in near)
    return tuple(sum(c[i] * n for c, n in near) / total / 255 for i in range(3))


def _filter(doc, xref):
    return doc.xref_get_key(xref, "Filter")[1].strip("[] ")


def _shrink_photos(doc, page, photos):
    """Erasing stores a scan uncompressed, several times its size. Make it a JPEG of about its old size again.

    photos: size in bytes of each JPEG that was on the page, by (width, height).
    """
    # Read from the file, not images(page): right after erasing, that can miss the rewritten picture.
    # It has no filter at all until the file is saved.
    for xref, size in {(i[0], i[2:4]) for i in page.get_images(full=True)}:
        if size not in photos:
            continue
        if _filter(doc, xref) not in ("null", "/FlateDecode") or doc.xref_get_key(xref, "SMask")[0] == "xref":
            continue
        pix = pymupdf.Pixmap(doc, xref)
        if pix.alpha or not pix.colorspace or pix.colorspace.n not in (1, 3):
            continue
        for quality in (95, 90, 85, 80, 75):
            data = pix.tobytes("jpeg", jpg_quality=quality)
            if len(data) <= 1.15 * photos[size]:
                break
        # Written in place: page.replace_image would leave the page holding the picture twice
        doc.update_stream(xref, data, compress=False)
        doc.xref_set_key(xref, "Filter", "/DCTDecode")
        doc.xref_set_key(xref, "DecodeParms", "null")
        doc.xref_set_key(xref, "ColorSpace", "/DeviceGray" if pix.colorspace.n == 1 else "/DeviceRGB")
        doc.xref_set_key(xref, "BitsPerComponent", "8")


def erase(doc, page, op):
    """Take out everything in an area for good, then fill it to match its surroundings."""
    rect = _rect(page, op["rect"]) & page.rect
    colour = background(page, rect)
    doomed = []
    for p in pieces(page):
        run = []
        for c in p.chars:
            mid = _band(p, (c.start + c.end) / 2, (c.start + c.end) / 2 + 0.01, 0.25 * c.style.size, 0.26 * c.style.size)
            if rect.contains(pymupdf.Point(mid.x0, mid.y0)):
                if run and run[-1].style.rise != c.style.rise:
                    doomed.append((p, run))
                    run = []
                run.append(c)
            elif run:
                doomed.append((p, run))
                run = []
        if run:
            doomed.append((p, run))
    _remove(page, doomed)
    if any(pymupdf.Rect(m["bbox"]).intersects(rect) for m in images(page)):
        page.add_redact_annot(rect, fill=False, cross_out=False)
        photos = {i[2:4]: len(doc.xref_stream_raw(i[0])) for i in page.get_images(full=True) if _filter(doc, i[0]) == "/DCTDecode"}
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=KEEP_LINES, text=pymupdf.PDF_REDACT_TEXT_NONE)
        if photos:
            _shrink_photos(doc, page, photos)
    page.draw_rect(rect, color=None, fill=colour, width=0, overlay=True)
    return []


OPS = {"text": edit_text, "add_text": add_text, "add_image": add_image, "change_image": change_image,
       "delete_image": delete_image, "erase": erase}


def apply(doc, op, data=None):
    """Make one change to an open document. Returns notes to show the user."""
    kind = op.get("type")
    if kind not in OPS:
        raise UserError("That change isn't available.")
    page = _page(doc, op.get("page"))
    try:
        if kind in ("add_image", "change_image"):
            if kind == "add_image" and not data:
                raise UserError("Choose a picture first.")
            return OPS[kind](doc, page, op, data)
        return OPS[kind](doc, page, op)
    except (KeyError, TypeError, ValueError) as e:
        raise UserError("That change is missing something. Try it again.") from e
