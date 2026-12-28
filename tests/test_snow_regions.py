"""Snow regions (#203): textures swapped one by one for less snow made a
patchwork of providers on an ice cap (+64-018, lab199); after a tile's
downloads each group of adjacent snowy textures takes one provider.
"""
from types import SimpleNamespace

from PIL import Image

import O4_Imagery_Utils as IMG
from test_imagery_fallback import provider
from test_snow_free_imagery import GROUND, SNOW, patchy, textured


def tex(x, y, zl=16, prov="GO2"):
    return (x * 16, y * 16, zl, prov)


def test_one_provider_per_group():
    # a row of four snowy textures: BI, own, Arc, BI
    textures = {"a": tex(0, 0), "b": tex(1, 0), "c": tex(2, 0),
                "d": tex(3, 0)}
    swapped = {"a": "BI", "c": "Arc", "d": "BI"}
    assert IMG.snow_regions(textures, swapped, ["Arc", "BI"]) == [
        ("b", "BI"), ("c", "BI")]


def test_group_without_swap_stays():
    textures = {"a": tex(0, 0), "b": tex(1, 0)}
    assert IMG.snow_regions(textures, {}, ["Arc"]) == []


def test_groups_are_separate():
    # c is not next to a or b (a gap), its own swap decides for it
    textures = {"a": tex(0, 0), "b": tex(1, 0), "c": tex(3, 0),
                "e": tex(4, 0)}
    swapped = {"a": "BI", "c": "Arc"}
    assert IMG.snow_regions(textures, swapped, ["Arc", "BI"]) == [
        ("b", "BI"), ("e", "Arc")]


def test_diagonal_is_not_a_neighbour():
    textures = {"a": tex(0, 0), "b": tex(1, 1)}
    assert IMG.snow_regions(textures, {"a": "BI"}, ["BI"]) == []


def test_other_zoom_level_is_not_a_neighbour():
    textures = {"a": tex(0, 0), "b": tex(1, 0, zl=17)}
    assert IMG.snow_regions(textures, {"a": "BI"}, ["BI"]) == []


def test_tie_takes_fallback_order():
    textures = {"a": tex(0, 0), "b": tex(1, 0), "c": tex(2, 0)}
    swapped = {"a": "BI", "c": "Arc"}
    assert IMG.snow_regions(textures, swapped, ["Arc", "BI"]) == [
        ("a", "Arc"), ("b", "Arc")]


def test_join_accepts_and_records(monkeypatch, tmp_path):
    built = _fake_provider(monkeypatch, patchy(0.3, 2))
    monkeypatch.setattr(IMG, "snow_free_imgs", {"+64-018": {"x": "BI"}})
    monkeypatch.setattr(IMG, "snow_free_pieces",
                        {"+64-018": {"n.jpg": {"Arc": 3}}})
    monkeypatch.setattr(IMG, "fallback_imgs", {"+64-018": {"n.jpg": ["BI"]}})
    monkeypatch.setattr(IMG, "incomplete_imgs", {"+64-018": ["n.jpg"]})
    rec = {"dir": str(tmp_path), "attrs": tex(100, 200), "now": 0.9}
    assert IMG._join_snow_region("+64-018", "n.jpg", rec, "A") == 1
    assert built == [("A", 16)]
    assert (tmp_path / "n.jpg").is_file()
    assert IMG.snow_free_imgs["+64-018"]["n.jpg"] == "A"
    assert "n.jpg" not in IMG.snow_free_pieces["+64-018"]
    assert "n.jpg" not in IMG.fallback_imgs["+64-018"]
    assert IMG.incomplete_imgs["+64-018"] == []


def test_join_refuses_more_snow(monkeypatch, tmp_path):
    _fake_provider(monkeypatch, textured(SNOW))
    rec = {"dir": str(tmp_path), "attrs": tex(100, 200), "now": 0.2}
    assert IMG._join_snow_region("+64-018", "n.jpg", rec, "A") == 0
    assert not (tmp_path / "n.jpg").exists()


def test_join_refuses_enlarged_or_smooth(monkeypatch, tmp_path):
    rec = {"dir": str(tmp_path), "attrs": tex(100, 200), "now": 0.9}
    _fake_provider(monkeypatch, patchy(0.1, 2), down=1)
    assert IMG._join_snow_region("+64-018", "n.jpg", rec, "A") == 0
    _fake_provider(monkeypatch, Image.new("RGB", (256, 256), GROUND))
    assert IMG._join_snow_region("+64-018", "n.jpg", rec, "A") == 0
    assert not (tmp_path / "n.jpg").exists()


def test_regions_pass(monkeypatch, tmp_path):
    _fake_provider(monkeypatch, patchy(0.3, 2))
    monkeypatch.setattr(IMG, "imagery_fallback", ["A"])
    monkeypatch.setattr(IMG, "snow_free_imgs", {"+64-018": {"a": "A"}})
    monkeypatch.setattr(IMG, "sharper_imgs", {"+64-018": {"c": "A"}})
    monkeypatch.setattr(IMG, "snow_seen", {"+64-018": {
        n: {"dir": str(tmp_path), "attrs": tex(i, 0), "now": 0.9}
        for (i, n) in enumerate(("a", "b", "c"))}})
    tile = SimpleNamespace(lat=64, lon=-18)
    # c was made sharper (#189): it stays, and so cuts b off from nothing
    assert IMG.snow_free_regions(tile, 2) == 1
    assert IMG.snow_free_imgs["+64-018"] == {"a": "A", "b": "A"}
    assert "+64-018" not in IMG.snow_seen


def _fake_provider(monkeypatch, image, down=0):
    built = []

    def build(tilbox, zoomlevel, prov, progress=None, report=None):
        built.append((prov["code"], zoomlevel))
        if report is not None:
            report.down_sample = down
        n = tilbox[2] - tilbox[0]
        return (1, image.resize((64 * n, 64 * n)))

    monkeypatch.setattr(IMG, "build_texture_from_tilbox", build)
    monkeypatch.setattr(IMG, "providers_dict", {"A": provider("A")})
    return built


def test_light_snow_beside_a_region_joins_it():
    # ENRA (#235): a 6% texture between swapped ones took GO2's spring
    # capture between Arc's summer
    textures = {"a": tex(0, 0), "b": tex(1, 0), "l": tex(2, 0),
                "m": tex(0, 1)}
    swapped = {"a": "Arc", "b": "Arc"}
    assert IMG.snow_regions(textures, swapped, ["Arc", "BI"],
                            light={"l", "m"}) == [("l", "Arc"), ("m", "Arc")]


def test_light_snow_reaches_no_further():
    # l2 is beside l only: light textures link nothing
    textures = {"a": tex(0, 0), "l": tex(1, 0), "l2": tex(2, 0),
                "c": tex(3, 0)}
    swapped = {"a": "Arc", "c": "BI"}
    assert IMG.snow_regions(textures, swapped, ["Arc", "BI"],
                            light={"l", "l2"}) == [("l", "Arc"), ("l2", "BI")]
    # without a swapped region beside it nothing moves
    assert IMG.snow_regions({"l": tex(0, 0), "l2": tex(1, 0)}, {}, ["Arc"],
                            light={"l", "l2"}) == []
    # nor through a group without a swap
    textures = {"s": tex(0, 0), "l": tex(1, 0)}
    assert IMG.snow_regions(textures, {}, ["Arc"], light={"l"}) == []


def test_light_snow_does_not_bridge_two_groups():
    # a light texture between two groups belongs to the first that reaches
    # it and keeps them apart
    textures = {"a": tex(0, 0), "l": tex(1, 0), "c": tex(2, 0)}
    swapped = {"a": "Arc", "c": "BI"}
    jobs = IMG.snow_regions(textures, swapped, ["Arc", "BI"], light={"l"})
    assert jobs == [("l", "Arc")]


def test_regions_pass_takes_light_snow_beside_a_swap(monkeypatch, tmp_path):
    _fake_provider(monkeypatch, textured(GROUND))
    monkeypatch.setattr(IMG, "imagery_fallback", ["A"])
    monkeypatch.setattr(IMG, "snow_free_imgs", {"+66+014": {"a": "A"}})
    monkeypatch.setattr(IMG, "sharper_imgs", {})

    def rec(i, now, **kind):
        return {"dir": str(tmp_path), "attrs": tex(i, 0), "now": now,
                "snowy": False, "blue": False, "light": False} | kind

    monkeypatch.setattr(IMG, "snow_seen", {"+66+014": {
        "a": rec(0, 0.0, snowy=True),
        "l": rec(1, 0.064, light=True),     # ENRA's 16496_35472
        "l2": rec(2, 0.05, light=True),     # beside l only
        "s": rec(3, 0.01)}})
    tile = SimpleNamespace(lat=66, lon=14)
    assert IMG.snow_free_regions(tile, 1) == 1
    assert IMG.snow_free_imgs["+66+014"] == {"a": "A", "l": "A"}


def test_retry_sees_the_swaps_of_earlier_runs(monkeypatch, tmp_path):
    # #252: three adjacent snowy textures swapped to A in the first run;
    # the retry downloads the fourth alone and must still join A
    import json
    import O4_File_Names as FNAMES
    _fake_provider(monkeypatch, patchy(0.3, 2))
    monkeypatch.setattr(IMG, "imagery_fallback", ["A"])
    monkeypatch.setattr(IMG, "snow_free_imgs", {"+64-018": {}})
    monkeypatch.setattr(IMG, "sharper_imgs", {})
    monkeypatch.setattr(IMG, "shared_imgs", {})
    names = [FNAMES.jpeg_file_name_from_attributes(*tex(i, 0))
             for i in range(4)]
    tile = SimpleNamespace(lat=64, lon=-18, build_dir=str(tmp_path))
    with open(FNAMES.imagery_record_file(str(tmp_path), 64, -18), "w",
              encoding="utf-8") as f:
        json.dump({"version": 1, "rules": {}, "textures": {
            n[:-4]: {"snow_free": "A"} for n in names[:3]}}, f)
    monkeypatch.setattr(IMG, "downloaded_imgs", {"+64-018": {names[3]}})
    (tmp_path / "textures").mkdir()
    for n in names[:3]:
        (tmp_path / "textures" / (n[:-4] + ".dds")).write_bytes(b"x")

    def seen():
        return {"+64-018": {names[3]: {
            "dir": str(tmp_path), "attrs": tex(3, 0), "now": 0.9}}}

    monkeypatch.setattr(IMG, "snow_seen", seen())
    assert IMG.snow_free_regions(tile, 1) == 1
    assert IMG.snow_free_imgs["+64-018"] == {names[3]: "A"}

    # #291: names[2] was copied from a neighbour in this run and is the
    # provider's own now: the old record's swap says nothing about it
    monkeypatch.setattr(IMG, "snow_free_imgs", {"+64-018": {}})
    monkeypatch.setattr(IMG, "downloaded_imgs",
                        {"+64-018": {names[2], names[3]}})
    monkeypatch.setattr(IMG, "shared_imgs",
                        {"+64-018": {names[2]: ("+63-018", tex(2, 0))}})
    monkeypatch.setattr(IMG, "snow_seen", seen())
    assert IMG.snow_free_regions(tile, 1) == 0
    assert IMG.snow_free_imgs["+64-018"] == {}

    # nor about one deleted since and not used any more
    monkeypatch.setattr(IMG, "downloaded_imgs", {"+64-018": {names[3]}})
    monkeypatch.setattr(IMG, "shared_imgs", {})
    (tmp_path / "textures" / (names[2][:-4] + ".dds")).unlink()
    monkeypatch.setattr(IMG, "snow_seen", seen())
    assert IMG.snow_free_regions(tile, 1) == 0


def test_attrs_from_name():
    assert IMG.attrs_from_name("21008_44720_GO216.jpg") == (44720, 21008, 16, "GO2")
    assert IMG.attrs_from_name("21008_44720_WB201516") == (44720, 21008, 16, "WB2015")
    assert IMG.attrs_from_name("x.jpg") is None
