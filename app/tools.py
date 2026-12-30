"""Turn a tool name, some files and the user's options into finished files."""
import io
import re
import zipfile
from dataclasses import dataclass

from . import imaging, padding, pdfs
from .errors import UserError

PDF = "application/pdf"
WORD = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@dataclass
class Source:
    name: str
    data: bytes

    @property
    def is_pdf(self):
        return b"%PDF-" in self.data[:1024]

    @property
    def stem(self):
        return self.name.rpartition(".")[0] or self.name


@dataclass
class Output:
    name: str
    data: bytes
    mime: str
    note: str | None = None


def _num(opts, key, low, high, default=None, whole=False):
    value = opts.get(key)
    if value in (None, ""):
        return default
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise UserError(f"{key.replace('_', ' ').capitalize()} needs to be a number.")
    if not low <= value <= high:
        raise UserError(f"{key.replace('_', ' ').capitalize()} can be {low:g} to {high:g}.")
    return round(value) if whole else value


def _target(opts):
    kb = _num(opts, "target_kb", 1, 1024 * 1024)
    return int(kb * 1024) if kb else None


def _floor(opts, target):
    kb = _num(opts, "min_kb", 0, 1024 * 1024)
    if not kb:
        return None
    if kb > 100 * 1024:
        raise UserError("The min size can be at most 100 MB.")
    if target and kb * 1024 > target:
        raise UserError("The min size is bigger than the max size. Swap them or change one.")
    return int(kb * 1024)


@dataclass
class Part:
    """One finished file, before it has a name."""
    source: int  # which added file it came from
    data: bytes
    suffix: str = ""  # the page, when one file becomes several


def _fill(parts, fmt, floor):
    """Bring every finished file up to the min size. Returns a note if any needed it."""
    small = [p for p in parts if floor and len(p.data) < floor]
    if not small:
        return None
    size = len(small[0].data)
    for p in small:
        p.data = padding.pad(p.data, fmt, floor)
    if len(parts) == 1:
        return f"Best quality only needed {size_text(size)}, so blank data was added to reach {size_text(floor)}. It looks the same."
    return f"Blank data was added to {len(small)} of {len(parts)} files to reach {size_text(floor)} each. They look the same."


def _notes(*notes):
    return " ".join(n for n in notes if n) or None


def _paper(opts):
    return pdfs.Paper(
        size=opts.get("page_size") or "original", orientation=opts.get("orientation") or "auto",
        margin_mm=_num(opts, "margin_mm", 0, 200, 0), fit=opts.get("fit") or "contain",
        width_mm=_num(opts, "page_width_mm", 10, 2000), height_mm=_num(opts, "page_height_mm", 10, 2000))


def size_text(n):
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def _missed(sizes, target):
    if not sizes:
        return None
    return f"{size_text(target)} wasn't possible. This is the smallest it can go: {size_text(max(sizes))}."


def _bundle(name, items, mime, note=None):
    """One file as it is, several as a zip."""
    if len(items) == 1:
        return [Output(items[0][0], items[0][1], mime, note)]
    buf, seen = io.BytesIO(), {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for n, data in items:
            seen[n] = seen.get(n, 0) + 1
            if seen[n] > 1:
                stem, _, ext = n.rpartition(".")
                n = f"{stem} ({seen[n]}).{ext}"
            z.writestr(n, data)
    return [Output(f"{name}.zip", buf.getvalue(), "application/zip", note)]


def _typed(name) -> str:
    """A name the user typed, made safe and without its ending. Empty if they left it to us."""
    name = name.strip() if isinstance(name, str) else ""
    stem, _, ext = name.rpartition(".")
    if stem and ext.lower() in {*imaging.FORMATS, "jpeg", "tif", "pdf", "docx", "txt", "zip"}:
        name = stem  # the right ending is added later
    return re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]+', "_", name).strip(". ")[:100]


def _automatic(stem, data) -> str:
    """___HOLIDAY PHOTO___49KB___"""
    return f"___{stem.upper()[:100]}___{size_text(max(len(data), 1024)).replace(' ', '')}___"


def _finish(files, opts, parts, ext, mime, merged=False, note=None):
    """Name the finished files. Several files kept separate each get their own name, and go in one zip."""
    own = _typed(opts.get("name"))
    if merged or len(files) == 1:
        stem = own or ("merged" if merged else files[0].stem)
        return _bundle(stem, [(f"{stem}{p.suffix}.{ext}", p.data) for p in parts], mime, note)
    typed = opts.get("names") if isinstance(opts.get("names"), list) else []
    items = []
    for p in parts:
        name = _typed(typed[p.source]) if p.source < len(typed) else ""
        items.append((f"{name + p.suffix if name else _automatic(files[p.source].stem + p.suffix, p.data)}.{ext}", p.data))
    return _bundle(own or "converted", items, mime, note)


def convert(files, opts):
    fmt, target = opts.get("format"), _target(opts)
    floor = _floor(opts, target)
    merged = bool(opts.get("merge")) and len(files) > 1
    if fmt == "pdf":
        return _to_pdf(files, opts, target, floor, merged)
    if fmt in ("docx", "txt"):
        for f in files:
            if not f.is_pdf:
                raise UserError(f"{f.name} is a picture. Only PDFs can become Word or text.")
        sources = [f.data for f in files]
        if merged:
            for f in files:
                pdfs.open_pdf(f.data, f.name)
            sources = [pdfs.merge(sources)]
        parts = [Part(i, pdfs.to_docx(d) if fmt == "docx" else pdfs.to_text(d).encode("utf-8")) for i, d in enumerate(sources)]
        empty = fmt == "txt" and not any(p.data.strip() for p in parts)
        return _finish(files, opts, parts, fmt, WORD if fmt == "docx" else "text/plain; charset=utf-8", merged,
                       "No text was found. The pages are probably scans." if empty else None)
    if fmt not in imaging.FORMATS:
        raise UserError("Choose a format.")
    width, height = (_num(opts, k, 1, imaging.MAX_SIDE, whole=True) for k in ("width", "height"))
    mode = opts.get("resize") or "fit"
    quality, dpi = _num(opts, "quality", 1, 100, 90, True), _num(opts, "dpi", 18, 600, whole=True)
    parts, missed = [], []
    for at, f in enumerate(files):
        if f.is_pdf:
            made = [(f"-{n}", e) for n, e in pdfs.pdf_to_images(f.data, fmt, dpi or 150, opts.get("pages") or "", target, width, height, mode, f.name, floor)]
        else:
            frames = imaging.open_image(f.data, f.name)
            made = [("" if len(frames) == 1 else f"-{i}",
                     imaging.encode(imaging.resize(im, width, height, mode), fmt, target, quality, dpi, floor)) for i, im in enumerate(frames, 1)]
        for suffix, e in made:
            parts.append(Part(at, e.data, suffix))
            if not e.met:
                missed.append(len(e.data))
    filled = _fill(parts, fmt, floor)
    return _finish(files, opts, parts, fmt, imaging.FORMATS[fmt][1], note=_notes(_missed(missed, target), filled))


def _to_pdf(files, opts, target, floor, merged):
    paper = _paper(opts)
    parts, missed = [], []

    def add(at, out):
        parts.append(Part(at, out.data))
        if not out.met:
            missed.append(len(out.data))

    def resized(f):
        pdfs.open_pdf(f.data, f.name)
        return f.data if paper.size == "original" and not paper.margin_mm else pdfs.resize_pages(f.data, paper)

    def pictures(group):
        return [im for f in group for im in imaging.open_image(f.data, f.name)]

    if merged and not any(f.is_pdf for f in files):
        add(0, pdfs.images_to_pdf(pictures(files), paper, target, floor))
    elif merged:
        data = pdfs.merge([resized(f) if f.is_pdf else pdfs.images_to_pdf(pictures([f]), paper).data for f in files])
        add(0, pdfs.compress(data, target) if target else pdfs.Sized(data, True))
    else:
        for at, f in enumerate(files):
            if not f.is_pdf:
                add(at, pdfs.images_to_pdf(pictures([f]), paper, target, floor))
            else:
                data = resized(f)
                add(at, pdfs.compress(data, target) if target else pdfs.Sized(data, True))
    filled = _fill(parts, "pdf", floor)
    return _finish(files, opts, parts, "pdf", PDF, merged, _notes(_missed(missed, target), filled))


def merge(files, opts):
    if len(files) < 2:
        raise UserError("Add at least two files to merge.")
    parts = [f.data if f.is_pdf else pdfs.images_to_pdf(imaging.open_image(f.data, f.name), _paper(opts)).data for f in files]
    for f in files:
        if f.is_pdf:
            pdfs.open_pdf(f.data, f.name)
    return [Output("merged.pdf", pdfs.merge(parts), PDF)]


def _one_pdf(run):
    def tool(files, opts):
        if len(files) != 1 or not files[0].is_pdf:
            raise UserError("This tool works on one PDF at a time.")
        return run(files[0], opts)
    return tool


@_one_pdf
def split(f, opts):
    parts = pdfs.split(f.data, opts.get("groups") or "each")
    return _bundle(f"{f.stem}-split", [(f"{f.stem}-{label}.pdf", d) for label, d in parts], PDF)


@_one_pdf
def organise(f, opts):
    order = opts.get("order") or []
    try:
        order = [{"page": int(o["page"]), "rotate": int(o.get("rotate", 0)) // 90 * 90} for o in order][:5000]
    except (KeyError, TypeError, ValueError):
        raise UserError("The page order isn't valid.")
    return [Output(f"{f.stem}-pages.pdf", pdfs.organise(f.data, order), PDF)]


@_one_pdf
def compress(f, opts):
    target, level = _target(opts), opts.get("level") or "medium"
    if level not in ("low", "medium", "high"):
        raise UserError("Choose how much to compress.")
    out = pdfs.compress(f.data, target, level)
    note = None if out.met else _missed([len(out.data)], target)
    if out.met and len(out.data) >= len(f.data):
        note = "This PDF was already as small as this setting makes it."
    return [Output(f"{f.stem}-small.pdf", out.data, PDF, note)]


@_one_pdf
def resize(f, opts):
    return [Output(f"{f.stem}-resized.pdf", pdfs.resize_pages(f.data, _paper(opts)), PDF)]


@_one_pdf
def watermark(f, opts):
    data = pdfs.watermark(f.data, opts.get("text"), _num(opts, "opacity", 2, 100, 20) / 100, _num(opts, "angle", -180, 180, 45),
                          _num(opts, "size", 4, 400), opts.get("colour") or "#888888")
    return [Output(f"{f.stem}-watermark.pdf", data, PDF)]


@_one_pdf
def number(f, opts):
    data = pdfs.number_pages(f.data, _num(opts, "start", 0, 99999, 1, True), opts.get("style") or "{n}",
                             opts.get("position") or "bottom-center", _num(opts, "size", 4, 72, 10))
    return [Output(f"{f.stem}-numbered.pdf", data, PDF)]


@_one_pdf
def protect(f, opts):
    return [Output(f"{f.stem}-locked.pdf", pdfs.protect(f.data, opts.get("password")), PDF)]


@_one_pdf
def unlock(f, opts):
    return [Output(f"{f.stem}-unlocked.pdf", pdfs.unlock(f.data, opts.get("password")), PDF)]


TOOLS = {"convert": convert, "merge": merge, "split": split, "organise": organise, "compress": compress, "resize": resize,
         "watermark": watermark, "number": number, "protect": protect, "unlock": unlock}


NAMES = {"convert": "Convert", "merge": "Merge", "split": "Split", "organise": "Arrange pages", "compress": "Make smaller", "resize": "Change page size",
         "watermark": "Add watermark", "number": "Add page numbers", "protect": "Add password", "unlock": "Remove password"}


def run(tool, files, opts) -> list[Output]:
    if tool not in TOOLS:
        raise UserError("That tool isn't available.")
    if not files:
        raise UserError("Add a file first.")
    return TOOLS[tool](files, opts)
