"""Work on whole PDFs. Everything takes and returns bytes."""
import os
import re
import tempfile
from dataclasses import dataclass

import pymupdf

from . import imaging
from .errors import UserError

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

MM = 72 / 25.4
PAPER_MM = {
    "a3": (297, 420),
    "a4": (210, 297),
    "a5": (148, 210),
    "letter": (215.9, 279.4),
    "legal": (215.9, 355.6),
}
LONGEST_ORIGINAL = 1191  # points; stops a phone photo becoming a metre-wide page


@dataclass
class Paper:
    size: str = "original"
    orientation: str = "auto"  # auto, portrait, landscape
    margin_mm: float = 0
    fit: str = "contain"  # contain, cover, stretch
    width_mm: float | None = None
    height_mm: float | None = None

    def box(self, width, height):
        """Page width and height in points for content of the given shape."""
        if self.size == "original":
            return width, height
        if self.size == "custom":
            if not self.width_mm or not self.height_mm:
                raise UserError("Enter a width and height for the custom page.")
            if not all(10 <= v <= 2000 for v in (self.width_mm, self.height_mm)):
                raise UserError("Custom pages can be 10 to 2000 mm on each side.")
            w, h = self.width_mm * MM, self.height_mm * MM
            if self.orientation == "auto":
                return w, h
        elif self.size in PAPER_MM:
            w, h = (v * MM for v in PAPER_MM[self.size])
        else:
            raise UserError("That page size isn't available.")
        landscape = width > height if self.orientation == "auto" else self.orientation == "landscape"
        return (max(w, h), min(w, h)) if landscape else (min(w, h), max(w, h))

    def inner(self, w, h):
        m = max(0, self.margin_mm) * MM
        if m * 2 >= min(w, h) - 10:
            raise UserError("The margin leaves no room on the page.")
        return pymupdf.Rect(m, m, w - m, h - m)


@dataclass
class Sized:
    data: bytes
    met: bool


def open_pdf(data: bytes, name: str = "This PDF"):
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
        locked, count = doc.needs_pass, 0 if doc.needs_pass else doc.page_count
    except Exception:
        raise UserError(f"{name} can't be opened. It may be damaged or not really a PDF.")
    if locked:
        raise UserError(f"{name} is locked. Use Remove password first.")
    if not count:
        raise UserError(f"{name} has no readable pages.")
    return doc


def save(doc, **kw):
    return doc.tobytes(garbage=4, deflate=True, use_objstms=1, **kw)


def parse_pages(spec, count):
    """'1-3, 5' to page numbers, starting at 1. Blank means every page."""
    if not (spec or "").strip():
        return list(range(1, count + 1))
    out = []
    for part in re.split(r"[,\s]+", spec.replace("–", "-").strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d*)(-?)(\d*)", part)
        if not m or not (m[1] or m[3]):
            raise UserError(f"“{part}” isn't a page range. Try 1-3, 5.")
        first = int(m[1] or 1)
        last = int(m[3] or count) if m[2] else first
        if first < 1 or last > count or first > last:
            raise UserError(f"“{part}” doesn't fit. This PDF has {count} page{'s' * (count != 1)}.")
        out.extend(range(first, last + 1))
    return out


# ---------- pictures and PDFs ----------

def images_to_pdf(images, paper: Paper, target=None, floor=None) -> Sized:
    def build(quality=92, scale=1.0, exact=False):
        doc = pymupdf.open()
        for img in images:
            w, h = _natural_points(img)
            pw, ph = paper.box(w, h)
            page = doc.new_page(width=pw, height=ph)
            box = paper.inner(pw, ph)
            pic = imaging._scaled(img, scale) if scale != 1 else img
            if paper.fit == "cover":
                pic = _crop_to(pic, box.width / box.height)
            if exact and pic.getcolors(4096) is not None:
                data = imaging.encode(pic, "png").data
            else:
                data = imaging.encode(pic, "jpg", quality=quality).data
            page.insert_image(box, stream=data, keep_proportion=paper.fit == "contain")
        data = save(doc)
        return Sized(data, not target or len(data) <= target)

    if not images:
        raise UserError("Add at least one picture.")
    first = build(exact=True)
    if first.met:
        return imaging.climb(first, lambda q: build(q, exact=True), floor)
    best = imaging._search_int(lambda q: build(q), 40, 92)
    if best.met:
        return best
    biggest = max(images, key=lambda i: max(i.size))
    return imaging._search_scale(lambda s: build(60, s), biggest)


def _natural_points(img):
    dpi = (img.info.get("dpi") or (96,))[0]
    w, h = img.width * 72 / dpi, img.height * 72 / dpi
    shrink = min(1, LONGEST_ORIGINAL / max(w, h))
    grow = max(1, 72 / max(w, h))
    return w * shrink * grow, h * shrink * grow


def _crop_to(img, ratio):
    w, h = img.size
    if w / h > ratio:
        nw = max(1, round(h * ratio))
        return img.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    nh = max(1, round(w / ratio))
    return img.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))


def pdf_to_images(data, fmt, dpi=150, pages="", target=None, width=None, height=None, mode="fit", name="This PDF", floor=None):
    doc = open_pdf(data, name)
    out = []
    for n in parse_pages(pages, doc.page_count):
        page = doc[n - 1]
        # Keep any one page to a size that a small server can hold in memory
        use = min(dpi, 72 * 8000 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(dpi=max(18, int(use)), alpha=False)
        img = pix.pil_image().convert("RGB")
        img = imaging.resize(img, width, height, mode)
        out.append((n, imaging.encode(img, fmt, target=target, dpi=dpi, floor=floor)))
    return out


def page_png(data_or_doc, number, width):
    doc = data_or_doc if isinstance(data_or_doc, pymupdf.Document) else open_pdf(data_or_doc)
    if not 1 <= number <= doc.page_count:
        raise UserError("That page doesn't exist.")
    page = doc[number - 1]
    zoom = min(width / page.rect.width, 6000 / max(page.rect.width, page.rect.height))
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")


# ---------- pages ----------

def merge(files):
    out = pymupdf.open()
    for data in files:
        out.insert_pdf(open_pdf(data))
    return save(out)


def split(data, spec):
    """spec is 'each' for one file per page, or groups separated by ';' such as '1-3; 4-6'."""
    doc = open_pdf(data)
    if spec == "each":
        groups = [(str(n), [n]) for n in range(1, doc.page_count + 1)]
    else:
        parts = [p.strip() for p in re.split(r"[;\n]", spec) if p.strip()]
        if not parts:
            raise UserError("Say which pages go in each file, such as 1-3; 4-6.")
        groups = [(p.replace(" ", ""), parse_pages(p, doc.page_count)) for p in parts]
    out = []
    for label, pages in groups:
        part = open_pdf(data)
        part.select([p - 1 for p in pages])
        out.append((label, save(part)))
    return out


def organise(data, order):
    doc = open_pdf(data)
    if not order:
        raise UserError("Keep at least one page.")
    if any(not 1 <= int(o["page"]) <= doc.page_count for o in order):
        raise UserError("That page doesn't exist.")
    if len({o["page"] for o in order}) == len(order):
        doc.select([int(o["page"]) - 1 for o in order])
    else:  # select() makes repeated pages share one object, so rotation would leak between copies
        src, doc = doc, pymupdf.open()
        for o in order:
            doc.insert_pdf(src, from_page=int(o["page"]) - 1, to_page=int(o["page"]) - 1)
    for page, o in zip(doc, order):
        page.set_rotation((page.rotation + int(o.get("rotate", 0))) % 360)
    return save(doc)


def resize_pages(data, paper: Paper):
    src = open_pdf(data)
    src.bake()
    _flatten_rotation(src)
    out = pymupdf.open()
    for page in src:
        pw, ph = paper.box(page.rect.width, page.rect.height)
        box = paper.inner(pw, ph)
        new = out.new_page(width=pw, height=ph)
        clip = None
        if paper.fit == "cover":
            r, want = page.rect, box.width / box.height
            w, h = (r.height * want, r.height) if r.width / r.height > want else (r.width, r.width / want)
            clip = pymupdf.Rect((r.width - w) / 2, (r.height - h) / 2, (r.width + w) / 2, (r.height + h) / 2)
        try:
            new.show_pdf_page(box, src, page.number, keep_proportion=paper.fit != "stretch", clip=clip)
        except ValueError:
            pass  # An empty source page stays an empty page
    return save(out)


def _flatten_rotation(doc):
    for page in doc:
        if page.rotation:
            page.remove_rotation()


# ---------- size ----------

def compress(data, target=None, level="medium") -> Sized:
    """Shrink pictures inside the PDF. Text stays text."""
    def build(dpi=None, quality=None):
        doc = open_pdf(data)
        if dpi:
            doc.rewrite_images(dpi_threshold=dpi + 1, dpi_target=dpi, quality=quality)
        try:
            doc.scrub(attached_files=False, clean_pages=False, embedded_files=False, hidden_text=False,
                      javascript=False, metadata=False, redactions=False, remove_links=False,
                      reset_fields=False, reset_responses=False, thumbnails=True, xml_metadata=True)
        except Exception:
            pass
        out = save(doc)
        return Sized(out, not target or len(out) <= target)

    if not target:
        dpi, quality = {"low": (200, 85), "medium": (150, 70), "high": (96, 50)}[level]
        small = build(dpi, quality)
        return Sized(min(small.data, build().data, data, key=len), True)
    if len(data) <= target:
        return Sized(data, True)
    first = build()
    if first.met:
        return first
    # One dial from worst (0) to best (40) moves resolution and quality together
    return imaging._search_int(lambda t: build(24 + t * 7, 18 + int(t * 1.8)), 0, 40)


# ---------- marks ----------

def _rgb(colour):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", colour or "")
    if not m:
        raise UserError("Colours look like #1a2b3c.")
    return tuple(int(m[1][i:i + 2], 16) / 255 for i in (0, 2, 4))


def watermark(data, text, opacity=0.2, angle=45, size=None, colour="#888888"):
    text = (text or "").strip()
    if not text:
        raise UserError("Type the watermark text.")
    doc = open_pdf(data)
    _flatten_rotation(doc)
    font = pymupdf.Font("hebo")
    for page in doc:
        r = page.rect
        fs = size or min(160, 0.7 * min(r.width, r.height) / max(font.text_length(text, 1), 0.1))
        width = font.text_length(text, fs)
        centre = pymupdf.Point(r.width / 2, r.height / 2)
        tw = pymupdf.TextWriter(r)
        tw.append(centre + (-width / 2, fs * 0.35), text, font=font, fontsize=fs)
        tw.write_text(page, color=_rgb(colour), opacity=max(0.02, min(1, opacity)), morph=(centre, pymupdf.Matrix(angle)))
    return save(doc)


def number_pages(data, start=1, style="{n}", position="bottom-center", size=10, margin_mm=10):
    doc = open_pdf(data)
    _flatten_rotation(doc)
    font = pymupdf.Font("helv")
    total = doc.page_count + start - 1
    side = position.split("-")[-1]
    for i, page in enumerate(doc):
        text = style.replace("{n}", str(start + i)).replace("{total}", str(total))
        r, m, w = page.rect, margin_mm * MM, font.text_length(text, size)
        x = {"left": m, "center": (r.width - w) / 2, "right": r.width - m - w}.get(side, m)
        y = m + size if position.startswith("top") else r.height - m
        tw = pymupdf.TextWriter(r)
        tw.append((x, y), text, font=font, fontsize=size)
        tw.write_text(page, color=(0, 0, 0))
    return save(doc)


# ---------- passwords ----------

def protect(data, password):
    if not password:
        raise UserError("Type a password.")
    if len(password.encode()) > 40:
        raise UserError("PDF passwords can be at most 40 characters.")
    doc = open_pdf(data)
    return save(doc, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password)


def unlock(data, password):
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        raise UserError("This PDF can't be opened. It may be damaged.")
    if doc.needs_pass and not doc.authenticate(password or ""):
        raise UserError("That password doesn't open this PDF.")
    return save(doc, encryption=pymupdf.PDF_ENCRYPT_NONE)


# ---------- text ----------

def to_text(data):
    return "\n\n".join(p.get_text(sort=True).rstrip() for p in open_pdf(data)) + "\n"


def to_docx(data):
    from pdf2docx import Converter

    open_pdf(data)
    fd, path = tempfile.mkstemp(suffix=".docx")
    os.close(fd)
    try:
        conv = Converter(stream=data)
        conv.convert(path)
        conv.close()
        with open(path, "rb") as f:
            return f.read()
    except Exception:
        raise UserError("This PDF's layout couldn't be turned into Word. Try plain text instead.")
    finally:
        os.unlink(path)
