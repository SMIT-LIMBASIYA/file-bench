import io

import docx
import pymupdf
import pytest

from app import pdfs
from app.errors import UserError
from tests.conftest import make_pdf, photo


def texts(data):
    return [p.get_text().strip() for p in pymupdf.open(stream=data)]


def sizes(data):
    return [(round(p.rect.width), round(p.rect.height)) for p in pymupdf.open(stream=data)]


@pytest.mark.parametrize("size,points", [("a3", (842, 1191)), ("a4", (595, 842)), ("a5", (420, 595)), ("letter", (612, 792)), ("legal", (612, 1008))])
def test_paper_sizes(size, points):
    out = pdfs.images_to_pdf([photo(300, 400)], pdfs.Paper(size))
    assert sizes(out.data) == [points]


def test_orientation_follows_picture_unless_told():
    wide = [photo(400, 300)]
    assert sizes(pdfs.images_to_pdf(wide, pdfs.Paper("a4")).data) == [(842, 595)]
    assert sizes(pdfs.images_to_pdf(wide, pdfs.Paper("a4", orientation="portrait")).data) == [(595, 842)]


def test_custom_paper_in_millimetres():
    out = pdfs.images_to_pdf([photo(300, 400)], pdfs.Paper("custom", width_mm=100, height_mm=200))
    assert sizes(out.data) == [(283, 567)]


@pytest.mark.parametrize("fit,box", [("contain", (28, 28, 567, 432)), ("stretch", (28, 28, 567, 814)), ("cover", (28, 28, 567, 814))])
def test_margin_and_fit(fit, box):
    out = pdfs.images_to_pdf([photo(400, 300)], pdfs.Paper("a4", orientation="portrait", margin_mm=10, fit=fit))
    got = pymupdf.Rect(pymupdf.open(stream=out.data)[0].get_image_info()[0]["bbox"])
    assert round(got.x0) == box[0] and round(got.x1) == box[2]
    if fit == "contain":
        assert abs(got.width / got.height - 4 / 3) < 0.02
    else:
        assert round(got.y1) == box[3]


def test_images_to_pdf_target_size():
    out = pdfs.images_to_pdf([photo(1500, 1000, 1), photo(1500, 1000, 2)], pdfs.Paper("a4"), target=200 * 1024)
    assert out.met and 140 * 1024 < len(out.data) <= 200 * 1024


def test_images_to_pdf_impossible_target():
    assert not pdfs.images_to_pdf([photo(300, 300)], pdfs.Paper("a4"), target=200).met


def test_pdf_to_images(photo_pdf):
    out = pdfs.pdf_to_images(photo_pdf, "png", dpi=72, pages="2-3")
    assert [n for n, _ in out] == [2, 3]
    assert (out[0][1].width, out[0][1].height) == (595, 842)


def test_pdf_to_images_target(photo_pdf):
    for _, e in pdfs.pdf_to_images(photo_pdf, "jpg", dpi=150, target=50 * 1024):
        assert e.met and len(e.data) <= 50 * 1024


@pytest.mark.parametrize("spec,want", [("", [1, 2, 3, 4, 5]), ("1-2, 5", [1, 2, 5]), ("4-", [4, 5]), ("-2", [1, 2]), ("3,1", [3, 1])])
def test_page_ranges(spec, want):
    assert pdfs.parse_pages(spec, 5) == want


@pytest.mark.parametrize("spec", ["9", "0", "abc", "3-1", "1-99"])
def test_bad_page_ranges(spec):
    with pytest.raises(UserError):
        pdfs.parse_pages(spec, 5)


def test_merge_keeps_order(report_pdf):
    other = make_pdf(1, text="Second file {n}")
    assert texts(pdfs.merge([other, report_pdf]))[:2] == ["Second file 1", "Page 1 of the report"]


def test_split_each_and_ranges(report_pdf):
    assert len(pdfs.split(report_pdf, "each")) == 3
    parts = pdfs.split(report_pdf, "1-2; 3")
    assert [len(texts(d)) for _, d in parts] == [2, 1]


def test_organise_order_rotation_and_delete(report_pdf):
    out = pdfs.organise(report_pdf, [{"page": 3, "rotate": 90}, {"page": 1}])
    assert [t[:6] for t in texts(out)] == ["Page 3", "Page 1"]
    assert pymupdf.open(stream=out)[0].rotation == 90


def test_organise_needs_a_page(report_pdf):
    with pytest.raises(UserError):
        pdfs.organise(report_pdf, [])


@pytest.mark.parametrize("kb", [100, 300])
def test_compress_to_target_keeps_text(photo_pdf, kb):
    out = pdfs.compress(photo_pdf, target=kb * 1024)
    assert out.met and len(out.data) <= kb * 1024
    assert "Page 2" in texts(out.data)[1]


def test_compress_impossible(photo_pdf):
    out = pdfs.compress(photo_pdf, target=300)
    assert not out.met and len(out.data) < len(photo_pdf)


def test_resize_pages(report_pdf):
    out = pdfs.resize_pages(report_pdf, pdfs.Paper("a5"))
    assert sizes(out) == [(420, 595)] * 3 and "Page 1" in texts(out)[0]


def test_watermark_and_numbers(report_pdf):
    marked = texts(pdfs.watermark(report_pdf, "DRAFT", opacity=0.2, angle=0))
    assert all("DRAFT" in t for t in marked)
    numbered = texts(pdfs.number_pages(report_pdf, start=5, style="{n} / {total}"))
    assert "5 / 7" in numbered[0] and "7 / 7" in numbered[2]


def test_password_round_trip(report_pdf):
    locked = pdfs.protect(report_pdf, "s3cret")
    with pytest.raises(UserError, match="locked"):
        pdfs.open_pdf(locked)
    with pytest.raises(UserError, match="password"):
        pdfs.unlock(locked, "wrong")
    assert "Page 1" in texts(pdfs.unlock(locked, "s3cret"))[0]


def test_word_and_text(report_pdf):
    words = docx.Document(io.BytesIO(pdfs.to_docx(report_pdf)))
    assert any("Page 2 of the report" in p.text for p in words.paragraphs)
    assert "Page 3" in pdfs.to_text(report_pdf)


@pytest.mark.parametrize("data", [b"", b"hello", b"%PDF-1.7 broken"])
def test_bad_pdf(data):
    with pytest.raises(UserError):
        pdfs.open_pdf(data)
