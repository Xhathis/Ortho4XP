"""Snow-free imagery (#178): a texture GO2 shows under late-winter snow is
taken whole from an imagery_fallback provider that has the same ground
with clearly less snow at the same zoom level; glaciers (white in every
provider), placeholders and blurred images are not taken.
"""
import numpy
from PIL import Image
import pytest

import O4_Cfg_Vars as CFGV
import O4_Imagery_Utils as IMG
import O4_Tile_Utils as TILE
from test_imagery_fallback import provider


def textured(rgb, size=256, seed=0, noise=12):
    """An image of colour rgb with pixel noise (real detail)."""
    rnd = numpy.random.default_rng(seed)
    a = numpy.array(rgb, dtype=numpy.float32) + rnd.normal(0, noise, (size, size, 3))
    return Image.fromarray(a.clip(0, 255).astype(numpy.uint8))


SNOW = (228, 230, 236)
GROUND = (90, 110, 70)


def half(top, bottom, size=256):
    im = textured(top, size)
    im.paste(textured(bottom, size, seed=1).crop((0, size // 2, size, size)),
             (0, size // 2))
    return im


def test_snow_share():
    assert IMG.snow_share(textured(SNOW)) > 0.85  # noise tints some pixels
    assert IMG.snow_share(textured(GROUND)) == 0
    assert 0.4 < IMG.snow_share(half(SNOW, GROUND)) < 0.6
    # bright but coloured (sand, yellow grass) is no snow
    assert IMG.snow_share(textured((235, 210, 150))) < 0.01


@pytest.mark.parametrize("own,alt,want", [
    (0.8, 0.0, True),
    (0.5, 0.3, True),
    (0.5, 0.45, False),    # not clearly less
    (0.05, 0.0, False),    # own not snowy enough to look
])
def test_less_snow(own, alt, want):
    assert IMG.less_snow(own, alt) is want


def test_failed_alternative_refused(alts):
    (images, asked) = alts
    # pieces that could not be had come back white and not ok
    images["A"] = (textured(GROUND, seed=2, noise=30), 0, 0)
    images["B"] = (textured(GROUND, seed=3, noise=30), 0, 0)
    assert IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"],
                                  textured(SNOW)) is None


@pytest.fixture
def alts(monkeypatch):
    """Fallback providers A, B; images[code] = what a texture of it is;
    asked = (code, zoomlevel) of each texture or preview built."""
    images = {}
    asked = []

    def build(tilbox, zoomlevel, prov, progress=None, report=None):
        asked.append((prov["code"], zoomlevel))
        # a provider not set fails (white, not ok)
        (im, ok, down) = images.get(prov["code"], (Image.new(
            "RGB", (256, 256), "white"), 0, 0))
        if report is not None:
            report.down_sample = down
        n = tilbox[2] - tilbox[0]
        return (ok, im.resize((64 * n, 64 * n)))

    monkeypatch.setattr(IMG, "build_texture_from_tilbox", build)
    monkeypatch.setattr(IMG, "providers_dict",
                        {c: provider(c) for c in ("T", "A", "B")})
    monkeypatch.setattr(IMG, "imagery_fallback", ["A", "B"])
    return (images, asked)


BOX = (100 * 16, 200 * 16, 100 * 16 + 16, 200 * 16 + 16)


def test_takes_first_snow_free(alts):
    (images, asked) = alts
    images["A"] = (textured(GROUND, seed=2, noise=30), 1, 0)
    images["B"] = (textured(GROUND, seed=3, noise=30), 1, 0)
    got = IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"],
                                 textured(SNOW).resize((1024, 1024)))
    assert got and got[0] == "A"   # as white as B: the first one
    # the previews, then the texture
    assert asked == [("A", 14), ("B", 14), ("A", 16)]


def test_least_white_taken(alts):
    # A passes but has a cloud over a fifth of it; B is clear
    (images, asked) = alts
    cloudy = textured(GROUND, seed=2, noise=30)
    cloudy.paste(textured(SNOW, 115, seed=4), (0, 0))
    images["A"] = (cloudy, 1, 0)
    images["B"] = (textured(GROUND, seed=3, noise=30), 1, 0)
    own = textured(SNOW).resize((1024, 1024))
    assert IMG.less_snow(IMG.snow_share(own), IMG.snow_share(cloudy))
    got = IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"], own)
    assert got and got[0] == "B"
    assert asked == [("A", 14), ("B", 14), ("B", 16)]


def patchy(share, seed):
    """Ground with a snow patch over share of it."""
    im = textured(GROUND, seed=seed, noise=30)
    side = int(round(256 * share ** 0.5))
    if side:
        im.paste(textured(SNOW, side, seed=seed + 10), (0, 0))
    return im


def test_near_tie_keeps_fallback_order(alts):
    # +47+011 (2026-12-14): BI's preview 2% white, Arc's 5.5%; BI was
    # taken and its shaded snow, teal, showed as cyan streaks. Snow this
    # close is no reason to pass over the provider listed first (#202).
    (images, asked) = alts
    images["A"] = (patchy(0.05, 2), 1, 0)
    images["B"] = (patchy(0.02, 3), 1, 0)
    got = IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"],
                                 textured(SNOW).resize((1024, 1024)))
    assert got and got[0] == "A"
    assert asked == [("A", 14), ("B", 14), ("A", 16)]


def test_clearly_less_white_still_first(alts):
    (images, asked) = alts
    images["A"] = (patchy(0.12, 2), 1, 0)
    images["B"] = (patchy(0.02, 3), 1, 0)
    got = IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"],
                                 textured(SNOW).resize((1024, 1024)))
    assert got and got[0] == "B"


def test_glacier_stays(alts):
    (images, asked) = alts
    images["A"] = (textured(SNOW, seed=2), 1, 0)
    images["B"] = (textured(SNOW, seed=3), 1, 0)
    assert IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"],
                                  textured(SNOW)) is None
    # only the cheap previews were fetched
    assert asked == [("A", 14), ("B", 14)]


def test_not_snowy_not_compared(alts):
    (images, asked) = alts
    assert IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"],
                                  textured(GROUND)) is None
    assert asked == []


def test_coarse_or_blurred_alternative_refused(alts):
    (images, asked) = alts
    # A: a lower level enlarged; B: smooth (no detail at the asked level)
    images["A"] = (textured(GROUND, seed=2, noise=30), 1, 2)
    images["B"] = (Image.new("RGB", (256, 256), GROUND), 1, 0)
    assert IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"],
                                  textured(SNOW)) is None


def test_second_fallback_when_first_snowy(alts):
    (images, asked) = alts
    images["A"] = (textured(SNOW, seed=2), 1, 0)
    images["B"] = (textured(GROUND, seed=3, noise=30), 1, 0)
    got = IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"],
                                 textured(SNOW))
    assert got and got[0] == "B"


def test_own_provider_not_its_own_alternative(alts):
    (images, asked) = alts
    images["B"] = (textured(GROUND, seed=3, noise=30), 1, 0)
    got = IMG._snow_free_texture(BOX, 16, IMG.providers_dict["A"],
                                 textured(SNOW))
    assert got and got[0] == "B" and all(c != "A" for (c, _) in asked)


def test_download_takes_it_and_notes(alts, tmp_path, monkeypatch):
    (images, asked) = alts
    images["T"] = (textured(SNOW, seed=1), 1, 0)
    images["A"] = (textured(GROUND, seed=2, noise=30), 1, 0)
    monkeypatch.setattr(IMG, "snow_free_imagery", True)
    monkeypatch.setattr(IMG, "snow_free_imgs", {})
    d = tmp_path / "+60+010" / "+64-052" / "GO2_16"
    assert IMG.download_jpeg_ortho(str(d), "x.jpg", 1600, 3200, 16, "T")
    im = Image.open(d / "x.jpg")
    assert IMG.snow_share(im) < 0.05
    assert IMG.snow_free_imgs == {"+64-052": {"x.jpg": "A"}}


def test_off_by_default(alts, tmp_path, monkeypatch):
    (images, asked) = alts
    images["T"] = (textured(SNOW, seed=1), 1, 0)
    images["A"] = (textured(GROUND, seed=2, noise=30), 1, 0)
    monkeypatch.setattr(IMG, "snow_free_imgs", {})
    d = tmp_path / "+60+010" / "+64-052" / "GO2_16"
    assert IMG.download_jpeg_ortho(str(d), "x.jpg", 1600, 3200, 16, "T")
    assert asked == [("T", 16)] and IMG.snow_free_imgs == {}
    assert IMG.snow_share(Image.open(d / "x.jpg")) > 0.9


def test_setting():
    var = CFGV.cfg_vars["snow_free_imagery"]
    assert var["default"] is False is IMG.snow_free_imagery
    assert var["module"] == "IMG" and "snow_free_imagery" in CFGV.list_app_vars


def test_note(monkeypatch):
    lines = []
    monkeypatch.setattr(TILE.UI, "lvprint", lambda *a: lines.append(a))

    class T:
        lat, lon = 64, -52
    TILE._note_snow_free_imagery(T, {})
    assert lines == []
    TILE._note_snow_free_imagery(T, {"b.jpg": "BI", "a.jpg": "Arc"})
    text = " ".join(map(str, lines[0]))
    assert "2 texture(s)" in text and "Arc, BI" in text and "a.jpg" in text


def test_no_snow_on_low_tropical_tiles(monkeypatch):
    """#191: white at 26 N near sea level is sand or surf."""
    import O4_Colour_Field as CF
    monkeypatch.setattr(CF, "max_altitude", {"+26-078": 34.0, "+19-156": 4200.0})
    assert not IMG.snow_possible("+26-078")
    assert IMG.snow_possible("+19-156")      # Hawaii's summits
    assert IMG.snow_possible("+66+014")      # north of SNOW_LAT
    assert IMG.snow_possible("-31-070")      # the Andes, south of it
    monkeypatch.setitem(CF.max_altitude, "-30-070", 1200.0)
    assert not IMG.snow_possible("-30-070")  # -30..-29: inside the band, low
    assert IMG.snow_possible("+10+010")      # no mesh known: as before


def test_set_inland_water_keeps_max_altitude(monkeypatch):
    import O4_Colour_Field as CF
    monkeypatch.setattr(CF, "max_altitude", {})
    nc = numpy.zeros(5 * 3)
    nc[2::5] = [1.0, 34.0, -2.0]
    CF.set_inland_water("k", nc, [0, 1, 2], [0])
    assert CF.max_altitude["k"] == 34.0


@pytest.mark.parametrize("no_data,noted", [(False, True), (True, False)])
def test_failed_candidate_download_is_noted(monkeypatch, no_data, noted):
    """#241: as in sharpest_imagery, a failed download (not a 404) of a
    candidate is told from "no candidate with less snow"."""
    def texture(tilbox, zl, provider, progress=None, report=None):
        if report is not None:
            report.missed(no_data)
        return (0, Image.new("RGB", (256, 256), "white"))
    monkeypatch.setattr(IMG, "build_texture_from_tilbox", texture)
    monkeypatch.setattr(IMG, "providers_dict", {
        c: {"code": c, "grid_type": "webmercator"} for c in ("T", "A")})
    monkeypatch.setattr(IMG, "imagery_fallback", ["A"])
    fails = set()
    assert IMG._snow_free_texture(BOX, 16, IMG.providers_dict["T"],
                                  textured(SNOW), fails) is None
    assert (fails == {"snow_free"}) is noted
