import io

import numpy as np
import pytest
from PIL import Image


def photo(width=1200, height=800, seed=1):
    """A picture with gradients and noise, so it compresses like a real photo."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:width]
    base = np.stack([x * 255 / width, y * 255 / height, (x + y) * 255 / (width + height)], axis=2)
    noise = rng.normal(0, 12, base.shape)
    return Image.fromarray(np.clip(base + noise, 0, 255).astype("uint8"))


def to_bytes(img, fmt="PNG", **kw):
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


@pytest.fixture(scope="session")
def photo_png():
    return to_bytes(photo())


@pytest.fixture(scope="session")
def photo_jpg():
    return to_bytes(photo(), "JPEG", quality=92)


def make_pdf(pages=3, picture=None, text="Page {n} of the report"):
    import pymupdf

    doc = pymupdf.open()
    for n in range(1, pages + 1):
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 100), text.format(n=n), fontsize=14, fontname="helv")
        if picture:
            page.insert_image((72, 150, 523, 450), stream=picture)
    return doc.tobytes()


@pytest.fixture(scope="session")
def report_pdf():
    return make_pdf()


@pytest.fixture(scope="session")
def photo_pdf():
    return make_pdf(3, to_bytes(photo(1600, 1100, seed=5), "JPEG", quality=95))
