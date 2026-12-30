import io
import re
import zipfile

import pymupdf
import pytest

from app import tools
from app.errors import UserError
from tests.conftest import make_pdf, photo, to_bytes

A = tools.Source("a.png", to_bytes(photo(60, 40)))
B = tools.Source("Holiday photo.PNG", to_bytes(photo(300, 200, 2)))
PDF = tools.Source("report.pdf", make_pdf(5))


def out(files=(A,), **o):
    return tools.run("convert", list(files), {"format": "jpg", **o})[0]


def inside(o):
    z = zipfile.ZipFile(io.BytesIO(o.data))
    return {n: z.read(n) for n in z.namelist()}


@pytest.mark.parametrize("typed, want", [
    ("My passport photo", "My passport photo.jpg"), ("photo.JPG", "photo.jpg"), ("photo.png", "photo.jpg"), ("v1.2", "v1.2.jpg"),
    ("  ", "a.jpg"), ("", "a.jpg"), (None, "a.jpg"), (5, "a.jpg"), ("...", "a.jpg"), ("../../etc/x", "_.._etc_x.jpg"),
    ("मेरी फोटो", "मेरी फोटो.jpg"), ("a<b>:c", "a_b_c.jpg")])
def test_typed_name(typed, want):
    assert out(name=typed).name == want


def test_one_pdf_keeps_its_page_numbers():
    o = out([PDF], name="scan", pages="2, 5", dpi=40)
    assert o.name == "scan.zip" and list(inside(o)) == ["scan-2.jpg", "scan-5.jpg"]
    assert out([PDF], name="notes", format="txt").name == "notes.txt"


@pytest.mark.parametrize("fmt", ["pdf", "jpg", "png"])
def test_separate_files_are_named_in_capitals_with_their_finished_size(fmt):
    o = out([A, B], format=fmt, min_kb=40)
    files = inside(o)
    assert o.name == "converted.zip" and len(files) == 2
    for (name, data), stem in zip(files.items(), ("A", "HOLIDAY PHOTO")):
        assert name == f"___{stem}___{len(data) / 1024:.0f}KB___.{fmt}"


def test_sizes_in_names_are_readable():
    assert tools._automatic("x", b"0" * 90) == "___X___1KB___"
    assert tools._automatic("x", b"0" * 1572864) == "___X___1.5MB___"


def test_each_file_can_have_its_own_name():
    files = list(inside(out([A, B, A], names=["Front.jpg", "", "Front"], name="trip")))
    assert files[0] == "Front.jpg" and re.fullmatch(r"___HOLIDAY PHOTO___\d+KB___\.jpg", files[1]) and files[2] == "Front (2).jpg"
    assert out([A, B], name="trip").name == "trip.zip"
    pages = list(inside(out([PDF, A], names=["../scan"], pages="1-2", dpi=40)))
    assert pages[:2] == ["_scan-1.jpg", "_scan-2.jpg"] and pages[2].startswith("___A___")
    for odd in ("text", [None, 5], [["x"]], {}):
        assert len(inside(out([A, B], names=odd))) == 2


def count(data):
    return pymupdf.open(stream=data, filetype="pdf").page_count


def test_merge_or_keep_separate():
    assert [count(d) for d in inside(out([A, PDF, B], format="pdf")).values()] == [1, 5, 1]
    o = out([A, PDF, B], format="pdf", merge=True)
    assert o.name == "merged.pdf" and count(o.data) == 7
    assert out([A, B], format="pdf", merge=True, name="album").name == "album.pdf"
    o = out([PDF, PDF], format="txt", merge=True)
    assert o.name == "merged.txt" and len(o.data) > 1.9 * len(out([PDF], format="txt").data)
    assert out([PDF, PDF], format="docx", merge=True).name == "merged.docx"
    assert len(inside(out([A, B], merge=True))) == 2  # pictures can't be merged into one picture


def test_merged_pdf_respects_page_and_file_size():
    big = tools.Source("big.png", to_bytes(photo(1200, 900, 3)))
    o = out([PDF, big], format="pdf", merge=True, page_size="a5", target_kb=90, min_kb=60)
    assert 60 * 1024 <= len(o.data) <= 90 * 1024
    assert all(round(min(p.rect.width, p.rect.height)) == 420 for p in pymupdf.open(stream=o.data, filetype="pdf"))


def test_bad_file_in_a_group_is_named():
    with pytest.raises(UserError, match="bad.pdf"):
        out([PDF, tools.Source("bad.pdf", b"%PDF-1.4 nope")], format="pdf", merge=True)
