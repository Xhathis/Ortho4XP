"""GO2's white blocks (#214): streaky blown-out white over part of some
pieces (Anegada's north reef and green salt pond at z16, in GO2's own
image), smaller than a piece and too smooth for the grain test. Cells
grey-white where GO2's image four levels lower is neither grey-white nor
as bright take the pieces they lie in, from a fallback with detail that is
not white there; only where no snow falls.
"""
import numpy
from PIL import Image

import O4_Grey_Pieces as GREY
import O4_Imagery_Utils as IMG
from test_grey_pieces import BOX, DRY, N, SEA, WET, arr, other_sea, pieces, sea
from test_snow_free_imagery import textured

assert pieces  # the fixture, used by name below

WHITE = (226, 229, 231)
POND = (120, 160, 80)
CELL = 16 * N // GREY.WHITE_CELLS  # px of a cell in these tests


def white(w, h, seed=0):
    return textured(WHITE, max(w, h), seed=seed, noise=4).crop((0, 0, w, h))


def texture(box=(5 * N + 8, 5 * N, 6 * N + 40, 6 * N), ground=SEA):
    """ground with a white block across pieces (5, 5) and (5, 6)."""
    im = sea(16 * N, rgb=ground)
    (x0, y0, x1, y1) = box
    im.paste(white(x1 - x0, y1 - y0), (x0, y0))
    return im


def ref_of(rgb=SEA):
    return arr(textured(rgb, 256, noise=3))


def test_white_block_takes_the_pieces_it_lies_in():
    got = GREY.white_pieces(arr(texture()), ref_of())
    assert sorted(zip(*numpy.where(got))) == [(5, 5), (5, 6)]


def test_one_cell_tall_strip_is_found():
    # the reef strip along Anegada's north beach is one cell tall
    a = arr(texture((3 * N, 9 * N, 5 * N, 9 * N + CELL)))
    assert GREY.white_pieces(a, ref_of()).any()


def test_white_below_too_is_real():
    # a salt pan or a beach white at the lower level too stays
    assert not GREY.white_pieces(arr(texture()), ref_of(WHITE)).any()


def test_a_few_white_cells_are_real():
    # a roof, a boat: fewer than WHITE_MIN cells
    a = arr(texture((5 * N, 5 * N, 5 * N + 3 * CELL, 5 * N + CELL)))
    assert not GREY.white_pieces(a, ref_of()).any()


def test_no_reference_takes_nothing():
    assert not GREY.white_pieces(arr(texture()), None).any()


def test_white_gone():
    cells = numpy.ones((4, 4), dtype=bool)
    assert GREY.white_gone(arr(other_sea(0, 0)), cells)
    assert not GREY.white_gone(arr(white(N, N)), cells)
    assert not GREY.white_gone(arr(other_sea(0, 0)), ~cells)


def test_maybe_white():
    assert GREY.maybe_white(arr(texture()))
    assert not GREY.maybe_white(arr(sea(16 * N)))


def test_white_block_taken_where_no_snow_falls(pieces):
    (alt, _, ref) = pieces
    alt["A"] = other_sea
    im = texture(ground=POND)
    ref["im"] = textured(POND, N, noise=3)
    used = IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], DRY,
                            land_too=True)
    assert used == {"A": 2}
    block = arr(im)[5 * N + 8:6 * N - 8, 5 * N + 16:6 * N + 32]
    assert GREY.grey_blocks(block).mean() < 0.05


def test_white_block_left_where_snow_may_fall(pieces):
    (alt, asked, ref) = pieces
    alt["A"] = other_sea
    ref["im"] = textured(POND, N, noise=3)
    im = texture(ground=POND)
    before = arr(im)
    assert IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], DRY) == {}
    assert (arr(im) == before).all()
    assert asked == []


def test_white_fallback_refused(pieces):
    (alt, _, ref) = pieces
    alt["A"] = lambda x, y: white(N, N, seed=x + y)
    ref["im"] = textured(POND, N, noise=3)
    im = texture(ground=POND)
    assert IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], DRY,
                            land_too=True) == {}


def test_flat_fallback_refused(pieces):
    (alt, _, ref) = pieces
    alt["A"] = lambda x, y: Image.new("RGB", (N, N), POND)
    ref["im"] = textured(POND, N, noise=3)
    assert IMG._grey_pieces(texture(ground=POND), BOX, 16,
                            IMG.providers_dict["T"], WET,
                            land_too=True) == {}
