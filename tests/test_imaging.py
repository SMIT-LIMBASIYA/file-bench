import pytest
from PIL import Image

from app import imaging
from app.errors import UserError
from tests.conftest import photo, to_bytes


@pytest.mark.parametrize("fmt", ["jpg", "png", "webp", "avif", "heic", "tiff", "bmp", "gif", "ico"])
def test_every_format_round_trips(fmt):
    out = imaging.encode(photo(200, 100), fmt)
    back = imaging.open_image(out.data, f"x.{fmt}")[0]
    assert back.size == (200, 100) if fmt != "ico" else max(back.size) <= 256


@pytest.mark.parametrize("fmt", ["jpg", "webp", "png", "avif", "heic", "tiff"])
def test_target_size_is_an_upper_limit(fmt):
    target = 60 * 1024
    out = imaging.encode(photo(700, 500), fmt, target=target)
    assert out.met
    assert len(out.data) <= target


@pytest.mark.parametrize("kb", [40, 150, 300])
def test_jpg_gets_close_to_target(kb):
    out = imaging.encode(photo(1600, 1200), "jpg", target=kb * 1024)
    assert kb * 1024 * 0.8 <= len(out.data) <= kb * 1024


def test_impossible_target_is_reported():
    out = imaging.encode(photo(300, 200), "png", target=60)
    assert not out.met
    assert out.data


def test_small_picture_is_not_padded():
    out = imaging.encode(photo(50, 50), "jpg", target=5 * 1024 * 1024)
    assert out.met and (out.width, out.height) == (50, 50)


def test_phone_rotation_is_applied():
    img = photo(200, 100)
    exif = Image.Exif()
    exif[0x0112] = 6
    assert imaging.open_image(to_bytes(img, "JPEG", exif=exif), "a.jpg")[0].size == (100, 200)


def test_transparent_becomes_white_in_jpg():
    img = Image.new("RGBA", (20, 20), (255, 0, 0, 0))
    back = imaging.open_image(imaging.encode(img, "jpg").data, "a.jpg")[0]
    assert min(back.convert("RGB").getpixel((10, 10))) > 250


@pytest.mark.parametrize("mode,size", [("fit", (300, 200)), ("fill", (300, 300)), ("stretch", (300, 300))])
def test_resize_modes(mode, size):
    assert imaging.resize(photo(600, 400), 300, 300, mode).size == size


def test_resize_one_side_keeps_shape():
    assert imaging.resize(photo(600, 400), 300, None).size == (300, 200)


def test_multi_page_tiff_opens_all_pages():
    data = to_bytes(photo(50, 40), "TIFF", save_all=True, append_images=[photo(60, 40)])
    assert [i.size for i in imaging.open_image(data, "a.tif")] == [(50, 40), (60, 40)]


@pytest.mark.parametrize("data", [b"", b"not a picture", b"\x89PNG\r\n\x1a\nbroken"])
def test_bad_files_give_a_plain_message(data):
    with pytest.raises(UserError):
        imaging.open_image(data, "a.png")


def test_background_removal_keeps_inner_white():
    img = Image.new("RGB", (100, 100), "white")
    img.paste((200, 0, 0), (20, 20, 80, 80))
    img.paste((255, 255, 255), (40, 40, 60, 60))
    out = imaging.drop_background(img)
    assert out.getpixel((2, 2))[3] == 0
    assert out.getpixel((50, 50)) == (255, 255, 255, 255)
    assert out.getpixel((30, 30))[3] == 255
