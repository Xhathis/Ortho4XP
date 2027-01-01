"""Small rectangles of a winter capture in a summer photo (#304)."""
import numpy
import pytest
from PIL import Image, ImageDraw

import O4_Imagery_Utils as IMG
from test_imagery_fallback import provider
from test_snow_free_imagery import GROUND, textured

WHITE = (248, 250, 252)
BLUE = (60, 100, 190)


def dark():
    return Image.new("RGB", (256, 256), (60, 50, 35))


def photo(*boxes, colour=WHITE):
    im = textured(GROUND, 1024)
    for box in boxes:
        im.paste(colour, box)
    return im


def test_a_rectangle_is_found_with_the_pieces_it_touches():
    im = photo((100, 100, 150, 140))
    assert IMG.white_bits(im, dark) == [{(1, 1), (1, 2), (2, 1), (2, 2)}]


@pytest.mark.parametrize("d", range(0, 8))
def test_wherever_it_lies_on_the_grid(d):
    box = (200 + d, 300 + d // 2, 248 + d, 340 + d // 2)
    assert len(IMG.white_bits(photo(box), dark)) == 1


def test_one_crossed_by_a_drift_is_found():
    im = photo((100, 100, 150, 140))
    ImageDraw.Draw(im).line([(150, 120), (330, 250), (420, 230)],
                            fill=WHITE, width=9)
    (bit,) = IMG.white_bits(im, dark)
    assert {(1, 1), (1, 2), (2, 1), (2, 2)} <= bit
    assert not any(c > 2 for (_, c) in bit)


@pytest.mark.parametrize("reference", [
    lambda: Image.new("RGB", (256, 256), (190, 185, 180)),   # a pale roof
    lambda: None])
def test_not_without_dark_ground_in_the_reference(reference):
    assert IMG.white_bits(photo((100, 100, 150, 140)), reference) == []


def test_no_cloud_no_lake_no_mountain_snow():
    im = photo()
    draw = ImageDraw.Draw(im)
    for (x, y, r) in ((300, 300, 40), (340, 320, 30), (270, 330, 25)):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=WHITE)
    assert IMG.white_bits(im, dark) == []

    def never():
        raise AssertionError("no reference needed")

    assert IMG.white_bits(photo((100, 100, 200, 180), colour=BLUE),
                          never) == []
    assert IMG.white_bits(photo(), never) == []
    # among other snow the whole-texture choice decides
    im = photo((100, 100, 150, 140))
    draw = ImageDraw.Draw(im)
    for k in range(0, 1024, 60):
        draw.line([(k, 600), (k + 90, 1000)], fill=WHITE, width=14)
    assert IMG.white_bits(im, dark) == []


def test_straight_run():
    square = [(r, c) for r in range(6) for c in range(6)]
    assert IMG.straight_run(square) == 6
    # a hole does not count
    assert IMG.straight_run([q for q in square if q != (2, 2)]) == 6
    assert IMG.straight_run([(k, k + d) for k in range(9) for d in (0, 1)]
                            ) < 1.5


@pytest.mark.parametrize("alt, taken", [(GROUND, True), (WHITE, False)])
def test_its_pieces_are_replaced_unless_as_white(monkeypatch, alt, taken):
    size = 64
    im = photo((100, 100, 150, 140))
    own = dict(provider("T"), tile_size=size, max_zl=19)
    other = dict(provider("A"), tile_size=size, max_zl=19)
    monkeypatch.setattr(IMG, "_alt_providers", lambda *a, **k: [other])
    monkeypatch.setattr(
        IMG, "_choice_piece",
        lambda *a, **k: (1, textured(alt, size, seed=4, noise=30)))
    bits = IMG.white_bits(im, dark)
    used = IMG._snow_free_pieces(im, (0, 0, 16, 16), 16, own, True, bits)
    assert used == ({"A": 4} if taken else {})
    now = numpy.asarray(im)[105:135, 105:145].min(axis=2).mean()
    assert (now < 150) == taken
