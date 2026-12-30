"""Open, resize and encode pictures, including hitting a target file size."""
import io
from dataclasses import dataclass

import pillow_heif
from PIL import Image, ImageChops, ImageCms, ImageDraw, ImageOps, ImageSequence

from .errors import UserError

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 60_000_000  # Pillow refuses pictures over twice this

MAX_SIDE = 12_000
MAX_FRAMES = 200
FORMATS = {
    "jpg": ("JPEG", "image/jpeg"),
    "png": ("PNG", "image/png"),
    "webp": ("WEBP", "image/webp"),
    "avif": ("AVIF", "image/avif"),
    "heic": ("HEIF", "image/heic"),
    "tiff": ("TIFF", "image/tiff"),
    "bmp": ("BMP", "image/bmp"),
    "gif": ("GIF", "image/gif"),
    "ico": ("ICO", "image/x-icon"),
}
LOSSY = {"jpg", "webp", "avif", "heic"}
NO_ALPHA = {"jpg", "bmp", "heic"}


@dataclass
class Encoded:
    data: bytes
    met: bool
    width: int
    height: int


def open_image(data: bytes, name: str = "file") -> list[Image.Image]:
    """Return every frame or page as an upright sRGB picture."""
    if name.lower().endswith(".svg"):
        return [_open_svg(data, name)]
    try:
        src = Image.open(io.BytesIO(data))
        frames = []
        for frame in ImageSequence.Iterator(src):
            if len(frames) >= MAX_FRAMES:
                raise UserError(f"{name} has more than {MAX_FRAMES} pages.")
            frames.append(_normalise(frame))
        return frames
    except UserError:
        raise
    except Image.DecompressionBombError:
        raise UserError(f"{name} has too many pixels to open safely.")
    except Exception:
        raise UserError(f"{name} can't be opened. It may be damaged, or not the type its name says.")


def _open_svg(data, name):
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="svg")
        page = doc[0]
        zoom = min(4.0, 4000 / max(page.rect.width, page.rect.height, 1))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=True)
        return Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGBA")
    except Exception:
        raise UserError(f"{name} can't be opened as an SVG.")


def _normalise(frame):
    dpi = frame.info.get("dpi")
    profile = frame.info.get("icc_profile")
    img = ImageOps.exif_transpose(frame)
    if img.mode.startswith("I;16") or img.mode in ("I", "F"):
        lo, hi = img.convert("F").getextrema()
        scale = 1 / 256 if hi > 255 else 1
        img = img.convert("F").point(lambda v: v * scale).convert("L")
    if profile and img.mode in ("RGB", "RGBA", "CMYK", "L"):
        img = _to_srgb(img, profile)
    if img.mode in ("LA", "PA") or "transparency" in img.info:
        img = img.convert("RGBA")
    elif img.mode not in ("RGB", "RGBA", "L"):
        img = img.convert("RGB")
    img = img.copy()
    img.info = {}
    try:
        if dpi and 30 <= float(dpi[0]) <= 2400:
            img.info["dpi"] = (float(dpi[0]), float(dpi[0]))
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    return img


def _to_srgb(img, profile):
    try:
        alpha = img.getchannel("A") if img.mode == "RGBA" else None
        base = img.convert("RGB") if alpha else img
        out = ImageCms.profileToProfile(
            base, ImageCms.ImageCmsProfile(io.BytesIO(profile)), ImageCms.createProfile("sRGB"), outputMode="RGB"
        )
        if alpha:
            out.putalpha(alpha)
        return out
    except Exception:
        return img  # An unreadable colour profile should not block the file


def flatten(img, colour=(255, 255, 255)):
    if img.mode != "RGBA":
        return img
    base = Image.new("RGB", img.size, colour)
    base.paste(img, mask=img.getchannel("A"))
    base.info = dict(img.info)
    return base


def resize(img, width=None, height=None, mode="fit"):
    """fit: stay inside the box. fill: cover the box and crop. stretch: exact, ignoring shape."""
    if not width and not height:
        return img
    if max(width or 1, height or 1) > MAX_SIDE:
        raise UserError(f"The longest side can be at most {MAX_SIDE} pixels.")
    info = dict(img.info)
    if width and height and mode == "stretch":
        out = img.resize((width, height), Image.LANCZOS)
    elif width and height and mode == "fill":
        out = ImageOps.fit(img, (width, height), Image.LANCZOS)
    else:
        ratio = min((width or 1e9) / img.width, (height or 1e9) / img.height)
        out = _scaled(img, ratio)
    if max(out.size) > MAX_SIDE:
        raise UserError(f"The longest side can be at most {MAX_SIDE} pixels.")
    out.info = info
    return out


def _scaled(img, ratio):
    if ratio == 1:
        return img
    size = (max(1, round(img.width * ratio)), max(1, round(img.height * ratio)))
    return img.resize(size, Image.LANCZOS)


def _save(img, fmt, quality=90, dpi=None, colours=None):
    kind = FORMATS[fmt][0]
    if fmt in NO_ALPHA:
        img = flatten(img)
    kw = {}
    dpi = dpi or (img.info.get("dpi") or (None,))[0]
    if dpi and fmt in ("jpg", "png", "tiff", "bmp"):
        kw["dpi"] = (dpi, dpi)
    if fmt == "jpg":
        kw.update(quality=quality, optimize=True, progressive=True)
        if quality >= 90:
            kw["subsampling"] = 0
    elif fmt == "webp":
        kw.update(quality=quality, method=4)
    elif fmt == "avif":
        kw.update(quality=quality, speed=8)
    elif fmt == "heic":
        kw.update(quality=quality)
        img = img.convert("RGB")
    elif fmt == "png":
        if colours:
            method = Image.Quantize.FASTOCTREE if img.mode == "RGBA" else Image.Quantize.MEDIANCUT
            img = img.quantize(colours, method=method)
        kw["optimize"] = True
    elif fmt == "tiff":
        kw["compression"] = "tiff_adobe_deflate"
    elif fmt == "ico":
        img = _scaled(img, min(1, 256 / max(img.size))).convert("RGBA")
        kw["sizes"] = [img.size]
    buf = io.BytesIO()
    img.save(buf, kind, **kw)
    return buf.getvalue(), img.size


def encode(img, fmt, target=None, quality=90, dpi=None, floor=None) -> Encoded:
    """Encode a picture. With a target in bytes, get as close as possible without going over.

    Quality is lowered first. Pixels are only removed when quality alone is not enough.
    With a floor in bytes, quality is raised to get there if it can. The result may still be smaller.
    """
    if fmt not in FORMATS:
        raise UserError(f"{fmt} isn't a format this tool can write.")

    def attempt(scale=1.0, **kw):
        data, size = _save(_scaled(img, scale), fmt, dpi=dpi, **kw)
        return Encoded(data, not target or len(data) <= target, *size)

    if not target:
        return climb(attempt(quality=quality), lambda q: attempt(quality=q), floor) if fmt in LOSSY else attempt()

    if fmt in LOSSY:
        first = attempt(quality=95)
        if first.met:
            return climb(first, lambda q: attempt(quality=q), floor)
        best = _search_int(lambda q: attempt(quality=q), 40, 94)
        if best.met:
            return best
        return _search_scale(lambda s: attempt(s, quality=60), img)
    first = attempt()
    if first.met:
        return first
    if fmt == "png":
        best = _search_int(lambda c: attempt(colours=c), 32, 256)
        if best.met:
            return best
        return _search_scale(lambda s: attempt(s, colours=64), img)
    return _search_scale(attempt, img)


def climb(best, run, floor):
    """Raise quality until the file is at least `floor` bytes, stopping before it breaks its upper limit."""
    for quality in (95, 97, 99, 100):
        if not floor or len(best.data) >= floor:
            break
        out = run(quality)
        if not out.met:
            break
        if len(out.data) > len(best.data):
            best = out
    return best


def _search_int(run, lo, hi):
    """Highest setting whose result fits, or the result at the lowest setting."""
    best = run(lo)
    if not best.met:
        return best
    while lo < hi:
        mid = (lo + hi + 1) // 2
        out = run(mid)
        if out.met:
            best, lo = out, mid
        else:
            hi = mid - 1
    return best


def _search_scale(run, img):
    lo = min(1.0, 16 / max(img.size))
    best = run(lo)
    if not best.met:
        return best
    hi = 1.0
    for _ in range(9):
        mid = (lo + hi) / 2
        out = run(mid)
        if out.met:
            best, lo = out, mid
        else:
            hi = mid
    return best


def drop_background(img, tolerance=28):
    """Make the plain colour around the edge see-through, leaving the same colour inside alone."""
    rgb = flatten(img).convert("RGB")
    w, h = rgb.size
    corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    marker = (255, 0, 254)
    work = rgb.copy()
    for xy in corners:
        if work.getpixel(xy) != marker:
            ImageDraw.floodfill(work, xy, marker, thresh=tolerance)
    diff = ImageChops.difference(work, Image.new("RGB", (w, h), marker)).convert("L", (1, 1, 1, 0))
    mask = diff.point(lambda v: 255 if v else 0)
    # A pixel that already was the marker colour must stay visible
    mask = ImageChops.lighter(
        mask, ImageChops.difference(rgb, Image.new("RGB", (w, h), marker)).convert("L", (1, 1, 1, 0)).point(lambda v: 0 if v else 255)
    )
    if img.mode == "RGBA":
        mask = ImageChops.darker(mask, img.getchannel("A"))
    out = rgb.convert("RGBA")
    out.putalpha(mask)
    out.info = dict(img.info)
    return out
