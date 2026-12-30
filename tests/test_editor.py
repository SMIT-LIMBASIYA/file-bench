import io
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PIL import Image

from app import editor, fonts, pdfs
from app.errors import UserError
from tests.conftest import photo, to_bytes

SAMPLES = Path(__file__).parent / "samples"


def load(name):
    return pymupdf.open(stream=(SAMPLES / f"{name}.pdf").read_bytes())


def reload(doc):
    return pymupdf.open(stream=pdfs.save(doc))


def find(doc, start, page=1):
    return next(p for p in editor.read_page(doc, page)["pieces"] if p["text"].startswith(start))


def pixels(doc, page=0, dpi=100):
    return np.asarray(doc[page].get_pixmap(dpi=dpi).pil_image().convert("RGB")).astype(int)


def changed_rows(a, b, dpi=100):
    """Top and bottom of the changed area, in points."""
    rows = np.where(np.abs(a - b).max(axis=(1, 2)) > 24)[0]
    return rows.min() * 72 / dpi, rows.max() * 72 / dpi


@pytest.mark.parametrize("name,start,new", [
    ("word", "Total amount", "Total amount: 21,500"),
    ("word", "Experience", "Experience certificate"),
    ("chrome", "Invoice", "Invoice for design services"),
    ("chrome", "Signed", "Signed by the manager in the garden"),
    ("cff", "Office", "Office report from the main desk, 2042"),
])
def test_line_keeps_font_size_colour_and_place(name, start, new):
    doc = load(name)
    old = find(doc, start)
    before = pixels(doc)
    notes = editor.apply(doc, {"type": "text", "page": 1, "id": old["id"], "text": new})
    doc = reload(doc)
    got = find(doc, new)
    assert notes == []
    assert fonts.describe(got["font"]) == fonts.describe(old["font"])
    assert got["size"] == pytest.approx(old["size"], abs=0.02) and got["color"] == old["color"]
    assert got["bbox"][:2] == pytest.approx(old["bbox"][:2], abs=0.3)
    if new != old["text"]:
        top, bottom = changed_rows(before, pixels(doc))
        assert top >= old["bbox"][1] - 1 and bottom <= old["bbox"][3] + 1


@pytest.mark.parametrize("name,start", [("word", "Total"), ("word", "January"), ("chrome", "Dear"), ("chrome", "Signed")])
def test_untouched_letters_do_not_move(name, start):
    def places(doc):
        return [(c.c, c.start) for p in editor.pieces(doc[0]) if p.text.startswith(start) for c in p.chars]

    doc = load(name)
    before, piece = places(doc), find(doc, start)
    editor.apply(doc, {"type": "text", "page": 1, "id": piece["id"], "text": piece["text"]})
    after = places(reload(doc))
    assert [c for c, _ in after] == [c for c, _ in before]
    drift = sorted(abs(a[1] - b[1]) for a, b in zip(after, before) if a[0] != " ")
    assert drift[int(len(drift) * 0.9)] < 0.5  # points, about 0.2 mm; joined letters such as fi may differ more


def test_middle_line_edit_leaves_neighbours():
    doc = load("word")
    others = [p["text"] for p in editor.read_page(doc, 1)["pieces"]]
    line = find(doc, "January")
    before = pixels(doc)
    editor.apply(doc, {"type": "text", "page": 1, "id": line["id"], "text": line["text"].replace("care", "pride")})
    after = [p["text"] for p in editor.read_page(reload(doc), 1)["pieces"]]
    assert sorted(t for t in after if "pride" not in t) == sorted(t for t in others if "care" not in t)
    top, bottom = changed_rows(before, pixels(doc))
    assert top >= line["bbox"][1] - 1 and bottom <= line["bbox"][3] + 1


def test_many_edits_in_a_row():
    doc = load("chrome")
    for word in ("Invoice for garden services", "Invoice for silver services", "Invoice for services"):
        editor.apply(doc, {"type": "text", "page": 1, "id": find(doc, "Invoice")["id"], "text": word})
        doc = reload(doc)
        assert find(doc, "Invoice")["text"] == word


def test_bold_words_stay_bold():
    doc = load("chrome")
    line = find(doc, "Dear")
    editor.apply(doc, {"type": "text", "page": 1, "id": line["id"], "text": line["text"].replace("first", "third")})
    chars = [c for p in editor.pieces(reload(doc)[0]) if p.text.startswith("Dear") for c in p.chars]
    bold = "".join(c.c for c in chars if "Bold" in c.style.font)
    assert bold.strip() == "bold words"


def test_paragraph_wraps_inside_its_own_width():
    doc = load("word")
    para = editor.read_page(doc, 1)["paragraphs"][0]
    text = para["text"].replace("with care,", "with care, with patience and with great attention to every small detail,")
    editor.apply(doc, {"type": "text", "page": 1, "id": para["id"], "text": text})
    got = editor.read_page(reload(doc), 1)["paragraphs"][0]
    assert got["text"] == text
    assert got["bbox"][2] <= para["bbox"][2] + 1 and got["bbox"][0] == pytest.approx(para["bbox"][0], abs=0.5)


def test_paragraph_growth_warns_about_overlap():
    doc = load("word")
    para = editor.read_page(doc, 1)["paragraphs"][0]
    notes = editor.apply(doc, {"type": "text", "page": 1, "id": para["id"], "text": para["text"] + " " + para["text"]})
    assert any("overlaps" in n for n in notes)


def test_paragraph_growth_warns_about_a_table():
    doc = load("chrome")
    para = editor.read_page(doc, 1)["paragraphs"][0]
    assert editor.apply(load("chrome"), {"type": "text", "page": 1, "id": para["id"], "text": para["text"][:-1] + ","}) == []
    notes = editor.apply(doc, {"type": "text", "page": 1, "id": para["id"], "text": para["text"] + " A new sentence."})
    assert any("overlaps" in n for n in notes)


def test_english_text_does_not_copy_a_hindi_font():
    doc = load("chrome")
    editor.apply(doc, {"type": "add_text", "page": 1, "x": 60, "y": 290, "text": "Signed again"})
    assert "Georgia" in find(reload(doc), "Signed again")["font"]


def test_missing_letter_is_named(monkeypatch):
    monkeypatch.setattr(fonts, "installed", lambda: {})
    doc = load("word")
    notes = editor.apply(doc, {"type": "text", "page": 1, "id": find(doc, "Total")["id"], "text": "Total amount: 98,500"})
    assert len(notes) == 1 and "8 9" in notes[0] and "Calibri" in notes[0]
    assert find(reload(doc), "Total")["text"] == "Total amount: 98,500"


def test_rupee_sign_is_drawn():
    doc = load("cff")
    editor.apply(doc, {"type": "text", "page": 1, "id": "t0", "text": "Office ₹ 2024"})
    assert "₹" in reload(doc)[0].get_text()


def test_size_colour_and_bold_can_be_changed():
    doc = load("chrome")
    editor.apply(doc, {"type": "text", "page": 1, "id": find(doc, "Item")["id"], "text": "Item", "size": 14, "color": "#ff0000", "bold": True})
    got = find(reload(doc), "Item")
    assert (round(got["size"]), got["color"], got["bold"]) == (14, "#ff0000", True)


def test_empty_text_deletes_and_keeps_table_lines():
    doc = load("chrome")
    lines = len(doc[0].get_drawings())
    editor.apply(doc, {"type": "text", "page": 1, "id": find(doc, "4500")["id"], "text": ""})
    doc = reload(doc)
    assert "4500" not in doc[0].get_text() and "Design" in doc[0].get_text()
    assert len(doc[0].get_drawings()) == lines


def test_line_too_long_is_reported():
    doc = load("cff")
    notes = editor.apply(doc, {"type": "text", "page": 1, "id": "t0", "text": "Office report " * 12})
    assert any("runs off the page" in n for n in notes)


def test_sideways_text():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((300, 500), "Sideways label", fontsize=14, rotate=90)
    old = editor.read_page(doc, 1)["pieces"][0]
    editor.apply(doc, {"type": "text", "page": 1, "id": old["id"], "text": "Sideways tag"})
    got = editor.read_page(reload(doc), 1)["pieces"][0]
    assert got["text"] == "Sideways tag" and got["angle"] == old["angle"]
    assert got["bbox"][3] == pytest.approx(old["bbox"][3], abs=0.5) and got["bbox"][0] == pytest.approx(old["bbox"][0], abs=0.5)


@pytest.mark.skipif(not fonts.system_path(["nirmalaui", "notosansdevanagari"]), reason="no Hindi font here")
def test_hindi_text():
    doc = load("cff")
    editor.apply(doc, {"type": "text", "page": 1, "id": "t0", "text": "नमस्ते दुनिया"})
    spans = [s for s in doc[0].get_texttrace() if any(0x900 <= c[0] <= 0x97F for c in s["chars"])]
    assert spans and abs(spans[0]["chars"][0][2][1] - 100) < 1


def test_added_text_matches_nearby_text():
    doc = load("word")
    near = find(doc, "Total")
    editor.apply(doc, {"type": "add_text", "page": 1, "x": 90, "y": 200, "text": "Total paid: 500\nThanks"})
    doc = reload(doc)
    got = find(doc, "Total paid")
    assert got["size"] == near["size"] and "Calibri" in got["font"] and got["color"] == near["color"]
    assert find(doc, "Thanks")


def test_add_text_to_a_blank_page():
    doc = pymupdf.open()
    doc.new_page()
    editor.apply(doc, {"type": "add_text", "page": 1, "x": 50, "y": 50, "text": "Hello"})
    assert find(reload(doc), "Hello")


def test_blended_picture_shows_the_page_behind():
    doc = load("chrome")
    stamp = Image.new("RGB", (200, 200), "white")
    stamp.paste((200, 0, 0), (60, 60, 140, 140))
    editor.apply(doc, {"type": "add_image", "page": 1, "rect": [400, 300, 500, 400], "blend": True}, to_bytes(stamp))
    px = doc[0].get_pixmap(dpi=72)
    assert px.pixel(405, 305) == px.pixel(500, 500)
    assert px.pixel(450, 350) == (200, 0, 0)


def shared_logo():
    doc = pymupdf.open()
    xref = 0
    for _ in range(3):
        page = doc.new_page()
        xref = page.insert_image((50, 50, 150, 150), stream=to_bytes(Image.new("RGB", (50, 50), "blue")), xref=xref) if not xref else page.insert_image((50, 50, 150, 150), xref=xref)
    return reload(doc)


@pytest.mark.parametrize("op,data", [("change_image", True), ("delete_image", False)])
def test_changing_a_logo_leaves_other_pages(op, data):
    doc = shared_logo()
    img = editor.read_page(doc, 2)["images"][0]
    editor.apply(doc, {"type": op, "page": 2, "id": img["id"]}, to_bytes(Image.new("RGB", (50, 50), "red")) if data else None)
    doc = reload(doc)
    seen = [p.get_pixmap(dpi=72).pixel(100, 100) for p in doc]
    assert seen == [(0, 0, 255), (255, 0, 0) if data else (255, 255, 255), (0, 0, 255)]


def test_move_picture():
    doc = shared_logo()
    img = editor.read_page(doc, 1)["images"][0]
    editor.apply(doc, {"type": "change_image", "page": 1, "id": img["id"], "rect": [200, 200, 260, 260]})
    doc = reload(doc)
    px = doc[0].get_pixmap(dpi=72)
    assert px.pixel(100, 100) == (255, 255, 255) and px.pixel(230, 230) == (0, 0, 255)
    assert [m["bbox"] for m in editor.read_page(doc, 1)["images"]] == [[200, 200, 260, 260]]


def test_erase_removes_text_for_good_and_matches_background():
    doc = load("chrome")
    editor.apply(doc, {"type": "erase", "page": 1, "rect": [50, 55, 260, 92]})
    doc = reload(doc)
    text = doc[0].get_text()
    assert "Invoice" not in text and "Dear customer" in text
    px = doc[0].get_pixmap(dpi=72)
    assert px.pixel(100, 75) == px.pixel(500, 500)


def test_erase_on_a_scan():
    scan = Image.new("RGB", (850, 1100), (245, 238, 220))
    scan.paste((20, 20, 20), (100, 100, 400, 130))
    doc = pymupdf.open(stream=pdfs.images_to_pdf([scan], pdfs.Paper("letter")).data)
    assert editor.read_page(doc, 1)["scan"]
    editor.apply(doc, {"type": "erase", "page": 1, "rect": [60, 60, 300, 110]})
    px = reload(doc)[0].get_pixmap(dpi=72)
    assert all(abs(a - b) <= 3 for a, b in zip(px.pixel(150, 82), (245, 238, 220)))


def test_erase_does_not_bloat_a_scan():
    data = pdfs.images_to_pdf([photo(1240, 1754)], pdfs.Paper("a4")).data
    doc = pymupdf.open(stream=data)
    editor.apply(doc, {"type": "erase", "page": 1, "rect": [100, 100, 300, 200]})
    out = pdfs.save(doc)
    assert len(out) < 1.3 * len(data)
    # The old picture must be gone from the file, not just covered
    after = pymupdf.open(stream=out)
    stored = [pymupdf.Pixmap(after, x) for x in range(1, after.xref_length()) if after.xref_get_key(x, "Subtype")[1] == "/Image"]
    assert len(stored) == 1 and stored[0].pixel(420, 320) == (255, 255, 255)


def test_hidden_scan_text_is_not_offered():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "search layer", render_mode=3)
    page.insert_text((50, 200), "visible")
    assert [p["text"] for p in editor.read_page(doc, 1)["pieces"]] == ["visible"]


@pytest.mark.parametrize("op", [
    {"type": "nope", "page": 1}, {"type": "text", "page": 1, "id": "t99", "text": "x"}, {"type": "text", "page": 9, "id": "t0", "text": "x"},
    {"type": "text", "page": 1}, {"type": "erase", "page": 1, "rect": [1, 1, 1, 1]}, {"type": "add_image", "page": 1, "rect": [1, 1, 50, 50]},
    {"type": "text", "page": 1, "id": "t0", "text": "x", "size": 9999}, {"type": "text", "page": 1, "id": "t0", "text": "x", "color": "red"},
])
def test_bad_changes_give_a_plain_message(op):
    with pytest.raises(UserError):
        editor.apply(load("word"), op)
