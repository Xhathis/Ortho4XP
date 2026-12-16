"""Winter blue (#204): a winter capture in low sun shows its snow in shade
blue (+47+011 22992_34832: median 60/88/109), which neither snow test
counts; such a texture joins a snow region only through a swapped
neighbour, since summer haze in Slovenia looks the same.
"""
import numpy
from PIL import Image

import O4_Imagery_Utils as IMG
from test_snow_regions import _fake_provider, tex

SHADE_BLUE = (60, 88, 115)


def picture(base, noise=15, field=None, field_share=0.0, seed=4):
    """1024 px image of base with pixel noise; field: a colour painted in
    stripes over field_share of every 64 px piece."""
    rng = numpy.random.default_rng(seed)
    # brightness noise with a little colour noise, as in a photo
    # (independent channels would paint 6% of the blue pixels green)
    a = (numpy.array(base, dtype=numpy.float32)
         + rng.normal(0, noise, (1024, 1024, 1))
         + rng.normal(0, 3, (1024, 1024, 3))).astype(numpy.float32)
    if field is not None:
        rows = int(round(64 * field_share))
        for y in range(0, 1024, 64):
            a[y:y + rows, :] = field
    return Image.fromarray(a.clip(0, 255).astype(numpy.uint8))


def test_shaded_winter_capture_is_blue():
    assert IMG.winter_blue(picture(SHADE_BLUE))


def test_haze_with_fields_is_not():
    # blue forest, green fields in every piece (the Bavarian foreland)
    assert not IMG.winter_blue(picture(SHADE_BLUE, field=(90, 140, 60),
                                       field_share=0.1))


def test_smooth_water_is_not():
    assert not IMG.winter_blue(picture((70, 95, 125), noise=2))


def test_small_blue_patch_is_not():
    a = numpy.asarray(picture((90, 120, 60)), dtype=numpy.uint8).copy()
    # 6 x 6 pieces of shade among green ground: under BLUE_PIECES_MIN
    a[:384, :384] = numpy.asarray(picture(SHADE_BLUE))[:384, :384]
    assert 6 * 6 < IMG.BLUE_PIECES_MIN
    assert not IMG.winter_blue(Image.fromarray(a))


def test_blue_joins_through_a_swap():
    textures = {"a": tex(0, 0), "b": tex(1, 0), "j": tex(2, 0),
                "k": tex(3, 0)}
    jobs = IMG.snow_regions(textures, {"a": "BI"}, ["Arc", "BI"],
                            joiners={"j", "k"})
    assert jobs == [("b", "BI"), ("j", "BI"), ("k", "BI")]


def test_blue_next_to_a_group_without_swap_stays():
    textures = {"a": tex(0, 0), "j": tex(1, 0)}
    assert IMG.snow_regions(textures, {}, ["BI"], joiners={"j"}) == []


def test_blue_alone_starts_nothing():
    textures = {"j": tex(0, 0), "k": tex(1, 0)}
    assert IMG.snow_regions(textures, {}, ["BI"], joiners={"j", "k"}) == []


def test_blue_does_not_bridge_two_groups():
    # a (BI) - j - c (Arc): two groups, each keeps its provider
    textures = {"a": tex(0, 0), "j": tex(1, 0), "c": tex(2, 0)}
    jobs = IMG.snow_regions(textures, {"a": "BI", "c": "Arc"},
                            ["Arc", "BI"], joiners={"j"})
    assert ("a", "Arc") not in jobs and ("c", "BI") not in jobs
    assert [n for (n, _) in jobs] == ["j"]


def test_blue_join_refuses_a_blue_alternative(monkeypatch, tmp_path):
    rec = {"dir": str(tmp_path), "attrs": tex(100, 200), "now": 0.01,
           "blue": True}
    _fake_provider(monkeypatch, picture(SHADE_BLUE))
    assert IMG._join_snow_region("+47+011", "n.jpg", rec, "A") == 0
    _fake_provider(monkeypatch, picture((90, 120, 60)))
    assert IMG._join_snow_region("+47+011", "n.jpg", rec, "A") == 1


def roofs(base, roof=(235, 235, 232), share=0.12, seed=5):
    """picture(base) with bright square roofs over share of it."""
    a = numpy.asarray(picture(base, seed=seed)).copy()
    rng = numpy.random.default_rng(seed)
    n = int(share * 1024 * 1024 / (24 * 24))
    for (y, x) in rng.integers(0, 1000, (n, 2)):
        a[y:y + 24, x:x + 24] = roof
    return Image.fromarray(a), a


def test_added_snow_leaves_out_what_both_show_bright():
    (own, a) = roofs(SHADE_BLUE)
    alt = numpy.asarray(picture((90, 120, 60), seed=6)).copy()
    roof = (a == (235, 235, 232)).all(axis=2)
    alt[roof] = a[roof]
    alt = Image.fromarray(alt)
    assert IMG.snow_share(alt) > 0.08
    assert IMG.added_snow(own, alt) < 0.01
    # snow on what was dark ground counts
    snowy = numpy.asarray(alt).copy()
    snowy[:512] = (240, 240, 240)
    assert IMG.added_snow(own, Image.fromarray(snowy)) > 0.4


def test_blue_join_takes_an_alternative_with_bright_roofs(monkeypatch,
                                                          tmp_path):
    (own, a) = roofs(SHADE_BLUE)
    own.save(tmp_path / "n.jpg")
    rec = {"dir": str(tmp_path), "attrs": tex(100, 200), "now": 0.01,
           "blue": True}
    alt = numpy.asarray(picture((90, 120, 60), seed=6)).copy()
    roof = (a == (235, 235, 232)).all(axis=2)
    alt[roof] = a[roof]
    _fake_provider(monkeypatch, Image.fromarray(alt))
    assert IMG._join_snow_region("+47+011", "n.jpg", rec, "A") == 1
    # a snowy texture (not blue) keeps the whole-share test
    own.save(tmp_path / "n.jpg")
    rec2 = dict(rec, blue=False)
    assert IMG._join_snow_region("+47+011", "n.jpg", rec2, "A") == 0
