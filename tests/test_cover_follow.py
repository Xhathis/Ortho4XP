"""Covers follow (#205): the ZL18 airport cover at Innsbruck stayed a
patchwork of GO2's winter, autumn and summer captures over the ZL16
texture #204 took from Arc; a higher level's texture now follows the
provider of the texture it lies in when that provider has the same
capture there.
"""
from types import SimpleNamespace

import numpy
from PIL import Image

import O4_Imagery_Utils as IMG
from test_imagery_fallback import provider


def test_child_follows_its_parent():
    textures = {"p": (400, 800, 16, "GO2"), "c": (1616, 3216, 18, "GO2"),
                "o": (1680, 3216, 18, "GO2")}
    # p covers ZL18 columns 1600-1663: c lies in it, o in the next one
    assert IMG.cover_follow(textures, {"p": "Arc"}) == [("c", "Arc", "p")]


def test_child_already_on_the_code_stays():
    textures = {"p": (400, 800, 16, "GO2"), "c": (1616, 3216, 18, "Arc")}
    assert IMG.cover_follow(textures, {"p": "Arc"}) == []
    textures["c"] = (1616, 3216, 18, "GO2")
    assert IMG.cover_follow(textures, {"p": "Arc", "c": "Arc"}) == []


def test_child_with_another_swap_follows():
    textures = {"p": (400, 800, 16, "GO2"), "c": (1616, 3216, 18, "GO2")}
    assert IMG.cover_follow(textures, {"p": "Arc", "c": "BI"}) == [
        ("c", "Arc", "p")]


def test_parent_not_swapped_gives_nothing():
    textures = {"p": (400, 800, 16, "GO2"), "c": (1616, 3216, 18, "GO2")}
    assert IMG.cover_follow(textures, {}) == []


def test_nearest_level_decides():
    # c (ZL18) lies in z (ZL17, own provider) in p (ZL16, Arc): z first
    textures = {"p": (400, 800, 16, "GO2"), "z": (800, 1600, 17, "GO2"),
                "c": (1616, 3216, 18, "GO2")}
    assert IMG.cover_follow(textures, {"p": "Arc"}) == [("z", "Arc", "p")]
    assert IMG.cover_follow(textures, {"p": "Arc", "z": "Arc"}) == [
        ("c", "Arc", "z")]


def world(tilbox, zoomlevel, px=64):
    """An image of one made-up world at that place and level: a broad
    colour gradient (the same at every level) and fine noise (detail)."""
    (x0, y0, x1, y1) = tilbox
    n = (x1 - x0) * px
    u = (x0 + (numpy.arange(n) + 0.5) / px) / 2 ** zoomlevel
    v = (y0 + (numpy.arange(n) + 0.5) / px) / 2 ** zoomlevel
    (uu, vv) = numpy.meshgrid((u * 4000) % 1, (v * 4000) % 1)
    rng = numpy.random.default_rng(x0 * 7 + y0)
    noise = rng.normal(0, 10, (n, n))
    a = numpy.stack([60 + 140 * uu, 60 + 140 * vv,
                     numpy.full((n, n), 90.0)], axis=2)
    a += noise[..., None]
    return Image.fromarray(a.clip(0, 255).astype(numpy.uint8))


def test_same_capture_measures_the_part():
    outer = world((400, 800, 416, 816), 16)
    inner = world((1616, 3216, 1632, 3232), 18)
    d = IMG.same_capture(inner, outer, (400, 800, 16, "A"),
                         (1616, 3216, 18, "A"))
    assert d < IMG.COVER_SAME
    other = world((1648, 3248, 1664, 3264), 18)
    assert IMG.same_capture(other, outer, (400, 800, 16, "A"),
                            (1616, 3216, 18, "A")) > IMG.COVER_SAME


def _fake_world(monkeypatch, shift=0):
    built = []

    def build(tilbox, zoomlevel, prov, progress=None, report=None):
        built.append((prov["code"], zoomlevel, tuple(tilbox)))
        (x0, y0, x1, y1) = tilbox
        return (1, world((x0 + shift, y0, x1 + shift, y1), zoomlevel))

    monkeypatch.setattr(IMG, "build_texture_from_tilbox", build)
    monkeypatch.setattr(IMG, "providers_dict", {"A": provider("A")})
    return built


def _parent_jpg(tmp_path, name="p.jpg"):
    world((400, 800, 416, 816), 16).save(tmp_path / name, quality=95)
    return {"dir": str(tmp_path), "attrs": (400, 800, 16, "GO2"),
            "now": 0.0}


def test_follow_takes_the_same_capture(monkeypatch, tmp_path):
    _fake_world(monkeypatch)
    monkeypatch.setattr(IMG, "snow_free_imgs", {"+47+011": {}})
    monkeypatch.setattr(IMG, "sharper_imgs",
                        {"+47+011": {"c.jpg": "B"}})
    outer = _parent_jpg(tmp_path)
    rec = {"dir": str(tmp_path), "attrs": (1616, 3216, 18, "GO2"),
           "now": 0.0}
    assert IMG._follow_cover("+47+011", "c.jpg", rec, "A", "p.jpg",
                             outer) == 1
    assert (tmp_path / "c.jpg").is_file()
    assert IMG.snow_free_imgs["+47+011"]["c.jpg"] == "A"
    assert "c.jpg" not in IMG.sharper_imgs["+47+011"]


def test_follow_refuses_another_capture(monkeypatch, tmp_path):
    # the provider's level 18 shows another place than its level 16
    _fake_world(monkeypatch, shift=32)
    outer = _parent_jpg(tmp_path)
    rec = {"dir": str(tmp_path), "attrs": (1616, 3216, 18, "GO2"),
           "now": 0.0}
    assert IMG._follow_cover("+47+011", "c.jpg", rec, "A", "p.jpg",
                             outer) == 0
    assert not (tmp_path / "c.jpg").exists()


def test_pass_follows_then_spreads(monkeypatch, tmp_path):
    built = _fake_world(monkeypatch)
    monkeypatch.setattr(IMG, "imagery_fallback", ["A"])
    monkeypatch.setattr(IMG, "snow_free_imgs", {"+47+011": {"p.jpg": "A"}})
    monkeypatch.setattr(IMG, "sharper_imgs", {"+47+011": {}})
    monkeypatch.setattr(IMG, "winter_blue", lambda image: False)
    outer = _parent_jpg(tmp_path)
    d = str(tmp_path)

    def rec(x, y, snowy=False, blue=False):
        return {"dir": d, "attrs": (x, y, 18, "GO2"), "now": 0.5,
                "snowy": snowy, "blue": blue}

    monkeypatch.setattr(IMG, "snow_seen", {"+47+011": {
        "p.jpg": dict(outer, snowy=True, blue=False),
        # c in p; w (winter blue) east of c but outside p; s (summer)
        # east of w: it stays
        "c.jpg": rec(1648, 3216),
        "w.jpg": rec(1664, 3216, blue=True),
        "s.jpg": rec(1680, 3216)}})
    tile = SimpleNamespace(lat=47, lon=11)
    assert IMG.snow_free_regions(tile, 2) == 2
    assert IMG.snow_free_imgs["+47+011"] == {
        "p.jpg": "A", "c.jpg": "A", "w.jpg": "A"}
    assert {b[2][:2] for b in built} == {(1648, 3216), (1664, 3216)}
    assert "+47+011" not in IMG.snow_seen
