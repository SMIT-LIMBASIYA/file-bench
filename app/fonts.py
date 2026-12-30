"""Reuse the fonts inside a PDF, and find the closest match for letters they lack.

PDFs usually embed only part of a font, often without the table that says which
shape is which letter. The PDF's own text tells us that, so the table is rebuilt.
"""
import hashlib
import io
import os
import re
from functools import lru_cache
from pathlib import Path

import pymupdf
from fontTools.cffLib import CFFFontSet
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTCollection, TTFont, newTable
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

# Names keep their subset prefix, so two partial copies of one font stay distinct
pymupdf.TOOLS.set_subset_fontnames(True)

FONT_DIRS = [
    "/usr/share/fonts", "/usr/local/share/fonts", str(Path.home() / ".fonts"),
    "C:/Windows/Fonts", str(Path.home() / "AppData/Local/Microsoft/Windows/Fonts"),
    "/System/Library/Fonts", "/Library/Fonts",
]
SAME_WIDTH = {  # free fonts drawn to the same letter widths
    "calibri": ["carlito"], "cambria": ["caladea"],
    "arial": ["liberationsans", "arimo"], "helvetica": ["arial", "liberationsans"],
    "helveticaneue": ["arial", "liberationsans"], "nimbussans": ["arial", "liberationsans"],
    "times": ["timesnewroman", "liberationserif"], "timesnewroman": ["liberationserif", "tinos"],
    "timesnewromanps": ["timesnewroman", "liberationserif"], "nimbusroman": ["timesnewroman", "liberationserif"],
    "courier": ["couriernew", "liberationmono"], "couriernew": ["liberationmono", "cousine"],
    "couriernewps": ["couriernew", "liberationmono"], "verdana": ["dejavusans"], "tahoma": ["dejavusans"],
    "segoeui": ["opensans", "notosans"], "georgia": ["gelasio", "dejavuserif"],
}
COVERAGE = ["notosans", "dejavusans", "segoeui", "arial", "segoeuisymbol", "notosanssymbols"]
SCRIPTS = [  # scripts whose letters join or reorder
    (0x0600, 0x06FF, ["notonaskharabic", "notosansarabic", "segoeui", "arial"]),
    (0x0900, 0x097F, ["notosansdevanagari", "nirmalaui", "mangal"]),
    (0x0980, 0x09FF, ["notosansbengali", "nirmalaui"]), (0x0A00, 0x0A7F, ["notosansgurmukhi", "nirmalaui"]),
    (0x0A80, 0x0AFF, ["notosansgujarati", "nirmalaui", "shruti"]), (0x0B00, 0x0B7F, ["notosansoriya", "nirmalaui"]),
    (0x0B80, 0x0BFF, ["notosanstamil", "nirmalaui"]), (0x0C00, 0x0C7F, ["notosanstelugu", "nirmalaui"]),
    (0x0C80, 0x0CFF, ["notosanskannada", "nirmalaui"]), (0x0D00, 0x0D7F, ["notosansmalayalam", "nirmalaui"]),
    (0x0E00, 0x0E7F, ["notosansthai", "leelawadeeui", "tahoma"]),
]
STYLE_WORDS = r"(bold|italic|oblique|regular|roman|medium|semibold|demi|black|heavy|book|normal|light)"


def script_fonts(text):
    """Font families for text whose letters need shaping, or None for simple text."""
    for ch in text:
        for lo, hi, names in SCRIPTS:
            if lo <= ord(ch) <= hi:
                return names
    return None


def describe(name, flags=0):
    """(family, bold, italic) from a PDF font name such as ABCDEF+Calibri-BoldItalic."""
    base = re.sub(r"^[A-Z]{6}\+", "", name)
    low = base.lower()
    bold = bool(flags & 16) or bool(re.search(r"bold|black|heavy|demi", low))
    italic = bool(flags & 2) or bool(re.search(r"italic|oblique", low))
    if re.search(r"roman$", low) and "times" not in low and "new" not in low:
        low = low[:-5]
    fam = re.sub(r"[-,\s_]", "", low)
    fam = re.sub(r"(ps)?mt$", "", re.sub(STYLE_WORDS, "", fam.replace("timesnewroman", "timesnewr").replace("nimbusroman", "nimbusr")))
    fam = re.sub(r"(ps)?mt$", "", fam).replace("timesnewr", "timesnewroman").replace("nimbusr", "nimbusroman")
    return fam or low, bold, italic


# ---------- fonts installed on this machine ----------

@lru_cache(1)
def installed():
    """{family: {(bold, italic): path}}"""
    out = {}
    for root in FONT_DIRS:
        for folder, _, names in os.walk(root):
            for n in sorted(names):
                if not n.lower().endswith((".ttf", ".otf", ".ttc")):
                    continue
                path = os.path.join(folder, n)
                try:
                    f = TTCollection(path, lazy=True).fonts[0] if n.lower().endswith("c") else TTFont(path, lazy=True)
                    table = f["name"]
                    fam = table.getDebugName(16) or table.getDebugName(1) or ""
                    style = (table.getDebugName(17) or table.getDebugName(2) or "").lower()
                    f.close()
                except Exception:
                    continue
                if re.search(r"light|thin|condensed|medium|semi|black|narrow", style):
                    continue
                key = re.sub(r"[^a-z0-9]", "", fam.lower())
                out.setdefault(key, {}).setdefault(("bold" in style, "italic" in style or "oblique" in style), path)
    return out


def system_path(families, bold=False, italic=False):
    for fam in families:
        styles = installed().get(fam)
        if styles:
            for want in ((bold, italic), (bold, False), (False, italic), (False, False)):
                if want in styles:
                    return styles[want]
    return None


@lru_cache(64)
def _file_font(path):
    """Load a font file. Its non-breaking space is dropped: it shares a shape with the plain
    space, and PDF readers would then report every space as the non-breaking one."""
    try:
        font = TTFont(path, fontNumber=0)
        for table in font["cmap"].tables:
            table.cmap.pop(0xA0, None)
        buf = io.BytesIO()
        font.save(buf, reorderTables=False)
        return pymupdf.Font(fontbuffer=buf.getvalue())
    except Exception:
        return pymupdf.Font(fontfile=path)


@lru_cache(16)
def _builtin(code):
    return pymupdf.Font(code)


def closest(name, flags=0, bold=None, italic=None):
    """Closest full font on this machine: the same one, then same widths, then same general look."""
    fam, b, i = describe(name, flags)
    b, i = b if bold is None else bold, i if italic is None else italic
    path = system_path([fam, *SAME_WIDTH.get(fam, [])], b, i)
    if path:
        return _file_font(path)
    kind = "co" if flags & 8 or "mono" in fam or "courier" in fam else "ti" if flags & 4 else "he"
    code = {"he": ("helv", "hebo", "heit", "hebi"), "ti": ("tiro", "tibo", "tiit", "tibi"), "co": ("cour", "cobo", "coit", "cobi")}
    return _builtin(code[kind][int(b) + 2 * int(i)])


def is_same_family(name, font):
    """Whether a full font from this machine is the very font the PDF names."""
    fam = describe(name)[0]
    return bool(fam) and re.sub(r"[^a-z0-9]", "", font.name.lower()).startswith(fam)


def covering(ch):
    """Any installed font that can draw this character."""
    for fam in COVERAGE:
        path = system_path([fam])
        if path and _file_font(path).has_glyph(ord(ch)):
            return _file_font(path)
    font = _builtin("helv")
    return font if font.has_glyph(ord(ch), fallback=True) else None


# ---------- fonts inside the PDF ----------

class Embedded:
    """A font taken out of a PDF, with its letter table rebuilt."""

    def __init__(self, name, data, letters):
        self.name = name
        self.data = data
        self.font = pymupdf.Font(fontbuffer=data)
        self.letters = letters

    def has(self, ch):
        return ch in self.letters and bool(self.font.has_glyph(ord(ch)))


def used_glyphs(doc, name, near, pages=12):
    """{letter: glyph number} for a font, as used by the document's own text."""
    order = sorted(range(doc.page_count), key=lambda n: abs(n - near))[:pages]
    out = {}
    for n in order:
        for span in doc[n].get_texttrace():
            if span["font"] != name:
                continue
            chars = span["chars"]
            for i, (code, gid, origin, box) in enumerate(chars):
                joined = i + 1 < len(chars) and chars[i + 1][1] < 0  # part of a ligature
                if gid > 0 and code > 32 and code not in (0xA0, 0xFFFD) and not joined:
                    out.setdefault(chr(code), (gid, (box[2] - box[0]) / span["size"] if span["dir"][0] == 1 else None))
    return out


_cache = {}


def embedded(doc, page, name):
    """The best copy of the named font on this page, or None when it can't be reused."""
    used = None
    best = None
    for entry in page.get_fonts(full=True):
        xref, ext, base = entry[0], entry[1], entry[3]
        if base != name or ext in ("n/a", ""):
            continue
        data = doc.extract_font(xref)[3]
        if not data:
            continue
        used = used_glyphs(doc, name, page.number) if used is None else used
        key = hashlib.sha1(data + repr(sorted(used.items())).encode()).hexdigest()
        if key not in _cache:
            if len(_cache) > 60:
                _cache.clear()
            try:
                _cache[key] = _rebuild(name, data, used)
            except Exception:
                _cache[key] = _as_is(name, data, used)
        got = _cache[key]
        if got and (best is None or len(got.letters) > len(best.letters)):
            best = got
    return best


def _as_is(name, data, used):
    try:
        font = pymupdf.Font(fontbuffer=data)
    except Exception:
        return None
    letters = {c for c, (gid, _) in used.items() if font.has_glyph(ord(c)) == gid}
    return Embedded(name, data, letters | {" "}) if letters and font.has_glyph(32) else None


def _rebuild(name, data, used):
    if data[:4] in (b"\0\1\0\0", b"true", b"OTTO"):
        font = TTFont(io.BytesIO(data))
    else:
        font = _wrap_cff(data)
    order = font.getGlyphOrder()
    glyphs = font.getGlyphSet()
    upem = font["head"].unitsPerEm

    def drawn(glyph):
        pen = BoundsPen(glyphs)
        glyphs[glyph].draw(pen)
        return pen.bounds is not None

    table = {}
    if "cmap" in font:
        for code, glyph in (font.getBestCmap() or {}).items():
            if glyph in glyphs.keys() and (code in (32, 160) or drawn(glyph)):
                table[code] = glyph
    for ch, (gid, width) in used.items():
        if ord(ch) in table or gid >= len(order):
            continue
        glyph = order[gid]
        # Two fonts can share a name. A different width means this shape belongs to the other one.
        if width is not None and abs(glyphs[glyph].width / upem - width) > 0.03:
            continue
        if drawn(glyph):
            table[ord(ch)] = glyph
    if not table:
        return None
    # One letter per shape, or copied text can come back as a look-alike character
    keep = {}
    for code in sorted(table, key=lambda c: (chr(c) not in used and c != 32, c)):
        keep.setdefault(table[code], code)
    table = {code: glyph for glyph, code in keep.items()}
    if 32 not in table:
        table[32] = _add_space(font, order, upem)
    _set_cmap(font, table)
    _complete(font, name)
    buf = io.BytesIO()
    font.save(buf)
    return Embedded(name, buf.getvalue(), {chr(c) for c in table})


def _add_space(font, order, upem):
    """Some PDFs move the pen instead of storing a space. Borrow an empty glyph, or fail."""
    glyphs = font.getGlyphSet()
    for glyph in order[1:]:
        pen = BoundsPen(glyphs)
        glyphs[glyph].draw(pen)
        if pen.bounds is None:
            adv, lsb = font["hmtx"][glyph]
            if not 0.15 * upem < adv < 0.4 * upem:
                font["hmtx"][glyph] = (int(0.25 * upem), 0)
                if "CFF " in font:
                    continue  # CFF keeps widths in the outline as well
            return glyph
    raise ValueError("no spare glyph for a space")


def _set_cmap(font, table):
    cmap = newTable("cmap")
    cmap.tableVersion = 0
    cmap.tables = []
    for fmt, plat, enc, codes in ((4, 3, 1, {c: g for c, g in table.items() if c < 0xFFFF}), (12, 3, 10, table)):
        sub = CmapSubtable.newSubtable(fmt)
        sub.platformID, sub.platEncID, sub.language, sub.cmap = plat, enc, 0, codes
        cmap.tables.append(sub)
    font["cmap"] = cmap


def _complete(font, name):
    """Add the tables a browser insists on, so the editor can show the same font while typing."""
    fam = re.sub(r"^[A-Z]{6}\+", "", name)
    fb = FontBuilder(font=font)
    if "name" not in font:
        fb.setupNameTable({"familyName": fam, "styleName": "Regular", "psName": re.sub(r"[^A-Za-z0-9-]", "", fam)[:60]})
    if "OS/2" not in font:
        hhea = font["hhea"]
        fb.setupOS2(sTypoAscender=hhea.ascent, sTypoDescender=hhea.descent, usWinAscent=max(0, hhea.ascent), usWinDescent=abs(hhea.descent))
    if "post" not in font:
        fb.setupPost(keepGlyphNames=False)
    for tag in ("DSIG", "GSUB", "GPOS", "GDEF", "kern", "morx", "BASE", "JSTF", "MATH", "meta"):
        if tag in font:  # may point at shapes that were stripped out
            del font[tag]


def _wrap_cff(data):
    fonts = CFFFontSet()
    fonts.decompile(io.BytesIO(data), None)
    top = fonts[fonts.fontNames[0]]
    shapes, order = top.CharStrings, top.getGlyphOrder()
    matrix = getattr(top, "FontMatrix", None) or [0.001]
    upem = round(1 / matrix[0]) if matrix[0] else 1000
    fb = FontBuilder(unitsPerEm=upem, isTTF=False)
    fb.font.sfntVersion = "OTTO"
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({})
    table = newTable("CFF ")
    table.cff = fonts
    fb.font["CFF "] = table
    widths = {}
    for g in order:
        pen = BoundsPen(None)
        shapes[g].draw(pen)
        widths[g] = (int(shapes[g].width), int(pen.bounds[0]) if pen.bounds else 0)
    fb.setupHorizontalMetrics(widths)
    box = getattr(top, "FontBBox", [0, -200, 1000, 800])
    asc, desc = max(1, int(box[3])), min(0, int(box[1]))
    fb.setupHorizontalHeader(ascent=asc, descent=desc)
    fb.setupOS2(sTypoAscender=asc, sTypoDescender=desc, usWinAscent=asc, usWinDescent=-desc)
    fb.setupPost(keepGlyphNames=False)
    return fb.font
