import io

import pymupdf
import pytest
from PIL import Image, ImageChops

from app import tools
from app.errors import UserError
from app.padding import pad
from tests.conftest import make_pdf, photo, to_bytes

PICTURES = ["jpg", "png", "webp", "avif", "heic", "tiff", "bmp", "gif", "ico"]
SMALL = tools.Source("small.png", to_bytes(photo(200, 150)))


def convert(fmt, files=(SMALL,), **opts):
    return tools.run("convert", list(files), {"format": fmt, **opts})[0]


def look(data):
    img = Image.open(io.BytesIO(data))
    img.load()
    return img.convert("RGB")


@pytest.mark.parametrize("fmt", PICTURES)
@pytest.mark.parametrize("extra", [1, 3, 5, 9, 12, 13, 257, 258, 259, 70_001, 131_075])
def test_padding_is_exact_and_invisible(fmt, extra):
    data = convert(fmt).data
    out = pad(data, fmt, len(data) + extra)
    assert len(out) == len(data) + extra or (fmt in ("avif", "heic") and extra < 8 and out == data)
    assert ImageChops.difference(look(data), look(out)).getbbox() is None


@pytest.mark.parametrize("extra", [1, 20, 40, 99, 100, 101, 50_000])
def test_padded_pdf_opens_without_repair(extra):
    data = make_pdf(2)
    out = pad(data, "pdf", len(data) + extra)
    doc = pymupdf.open(stream=out)
    assert len(out) == len(data) + extra and not doc.is_repaired
    assert "Page 2" in doc[1].get_text()


@pytest.mark.parametrize("fmt", PICTURES + ["pdf"])
def test_result_lands_between_min_and_max(fmt):
    out = convert(fmt, min_kb=300, target_kb=310)
    assert 300 * 1024 <= len(out.data) <= 310 * 1024
    big = tools.Source("big.png", to_bytes(photo(1200, 900)))
    out = convert(fmt, [big], min_kb=40, target_kb=50)
    assert 40 * 1024 <= len(out.data) <= 50 * 1024


def test_quality_is_raised_before_blank_data_is_added():
    plain = convert("jpg")
    out = convert("jpg", min_kb=len(plain.data) / 1024 + 2)
    assert out.note is None and len(out.data) >= len(plain.data) + 2048
    assert "blank data" in convert("jpg", min_kb=500).note


def test_pdf_to_pdf_and_several_files():
    src = tools.Source("r.pdf", make_pdf(2))
    out = convert("pdf", [src], min_kb=100)
    assert len(out.data) == 100 * 1024 and "Page 1" in pymupdf.open(stream=out.data)[0].get_text()
    assert "2 of 2 files" in convert("bmp", [SMALL, SMALL], min_kb=200).note


def test_min_over_max_and_too_big():
    with pytest.raises(UserError, match="bigger than the max"):
        convert("jpg", min_kb=60, target_kb=50)
    with pytest.raises(UserError, match="100 MB"):
        convert("jpg", min_kb=200 * 1024)
    assert convert("jpg", min_kb=50, target_kb=50).data.__len__() == 50 * 1024
