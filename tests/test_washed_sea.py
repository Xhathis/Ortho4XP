"""Washed-out sea pieces (#211): GO2's smooth pale grey-blue pieces on water,
far paler and greyer than its own image four levels lower, are taken from
an imagery_fallback piece with real detail that is much closer in colour to
that image; real pale water, land, blank references, washed or enlarged
fallbacks change nothing.
"""
import numpy
from PIL import Image

import O4_Grey_Pieces as GREY
import O4_Imagery_Utils as IMG
from test_grey_pieces import (BLOCK, BOX, DRY, N, SEA, WET, arr, enlarged,
                              other_sea, pieces, sea, take_of)
from test_snow_free_imagery import textured

assert pieces  # the fixture, used by name below

WASHED = (165, 180, 190)  # Anegada's block at z16: smooth, pale, greyish


def washed(size, seed=0):
    return textured(WASHED, size, seed=seed, noise=3)


def texture(block=BLOCK):
    im = sea(16 * N)
    for (r, c) in block:
        im.paste(washed(N, seed=r * 16 + c), (c * N, r * N))
    return im


def test_washed_on_water_found_and_no_grain():
    a = arr(texture())
    assert (GREY.washed_pieces(a, WET, arr(sea(256))) == take_of(BLOCK)).all()
    # too smooth for #207's grain test
    assert not GREY.placeholder_pieces(a, WET, arr(sea(256))).any()


def test_washed_only_on_water_and_with_a_reference():
    a = arr(texture())
    assert not GREY.washed_pieces(a, DRY, arr(sea(256))).any()
    assert not GREY.washed_pieces(a, None, arr(sea(256))).any()
    assert not GREY.washed_pieces(a, WET, None).any()


def test_pale_water_pale_below_too_is_real():
    # the lower image is as pale: a real hazy capture, sand flats
    ref = arr(textured(WASHED, 256, noise=3))
    assert not GREY.washed_pieces(arr(texture()), WET, ref).any()


def test_closer_to():
    ref = numpy.array(SEA, dtype=numpy.float32)
    own = numpy.array(WASHED, dtype=numpy.float32)
    assert GREY.closer_to(arr(other_sea(0, 0)), ref, own)
    assert not GREY.closer_to(arr(washed(N)), ref, own)


def test_washed_taken_from_a_detailed_fallback(pieces):
    (alt, _, _) = pieces
    alt["A"] = other_sea
    im = texture()
    before = arr(im)
    used = IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], WET)
    assert used == {"A": 6}
    after = arr(im)
    block = after[5 * N:8 * N, 5 * N:7 * N].reshape(-1, 3).mean(axis=0)
    assert numpy.abs(block - numpy.array(SEA)).max() < 8
    assert (after[:3 * N, :3 * N] == before[:3 * N, :3 * N]).all()


def test_washed_fallback_refused(pieces):
    # a fallback as washed out, or only enlarged: no better, left
    (alt, _, _) = pieces
    alt["A"] = lambda x, y: washed(N, seed=x + y)
    alt["B"] = enlarged
    im = texture()
    before = arr(im)
    assert IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], WET) == {}
    assert (arr(im) == before).all()


def test_flat_calm_fallback_refused_for_washed(pieces):
    # Arc@'s calm sea without detail made blotches of the open sea
    (alt, _, _) = pieces
    alt["A"] = lambda x, y: Image.new("RGB", (N, N), (50, 150, 175))
    assert IMG._grey_pieces(texture(), BOX, 16, IMG.providers_dict["T"],
                            WET) == {}


def test_blank_reference_changes_nothing(pieces):
    (alt, _, ref) = pieces
    alt["A"] = other_sea
    ref["im"] = Image.new("RGB", (N, N), "white")
    im = texture()
    before = arr(im)
    assert IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], WET) == {}
    assert (arr(im) == before).all()


def test_sea_without_pale_pieces_asks_nothing(pieces):
    (alt, asked, _) = pieces
    alt["A"] = other_sea
    assert IMG._grey_pieces(sea(16 * N), BOX, 16, IMG.providers_dict["T"],
                            WET) == {}
    assert asked == []


def test_paste_mask_takes_the_washed_edge_beside():
    own = sea(3 * N)
    own.paste(washed(N), (N, N))
    # the washed picture reaches 16 px into the piece on its right
    own.paste(washed(N).crop((0, 0, 16, N)), (2 * N, N))
    block = numpy.zeros((3, 3), dtype=bool)
    block[1, 1] = True
    have = numpy.ones((3, 3), dtype=bool)
    m = GREY.paste_mask(arr(own), block, have)
    assert m[N + 8:2 * N - 8, 2 * N + 8:2 * N + 12].max() < 0.5
    blocks = (3 * N) // GREY.BLOCK
    w = numpy.zeros((blocks, blocks), dtype=bool)
    k = N // GREY.BLOCK
    w[k:2 * k, k:2 * k + 2] = True
    m = GREY.paste_mask(arr(own), block, have, w)
    assert m[N + 8:2 * N - 8, 2 * N:2 * N + 12].min() > 0.9
    assert m[:8, :8].max() == 0


# 66 N at ENRA (+66+014): spring captures of lakes in break-up
BOX_ICE = (35488, 16544, 35504, 16560)


def test_washes_only_where_water_does_not_freeze():
    assert GREY.washes_at(18.4) and GREY.washes_at(-39.9)
    assert not GREY.washes_at(66.2) and not GREY.washes_at(-54.8)


def test_lake_ice_far_north_is_left(pieces):
    # pale pieces on water, the lower image dark: ice floes in a lake's
    # break-up, not a washed-out capture; Arc@'s open water made black
    # squares in the ice (#234)
    (alt, asked, _) = pieces
    alt["A"] = other_sea
    im = texture()
    before = arr(im)
    assert IMG._grey_pieces(im, BOX_ICE, 16, IMG.providers_dict["T"],
                            WET) == {}
    assert (arr(im) == before).all()
    assert asked == []
