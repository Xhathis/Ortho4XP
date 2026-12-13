"""#185: the tile's imagery record names the textures whose JPG holds
pieces from other providers or lower levels."""
import json
import os
import types

import O4_File_Names as FNAMES
import O4_Imagery_Utils as IMG
import O4_Tile_Utils as TILE


def _tile(tmp_path):
    return types.SimpleNamespace(build_dir=str(tmp_path), lat=66, lon=14)


def _run(coords, downloaded, fallback=None, coarse=None, snow=None,
         pieces=None):
    IMG.downloaded_imgs[coords] = set(downloaded)
    IMG.fallback_imgs[coords] = fallback or {}
    IMG.coarse_imgs[coords] = coarse or {}
    IMG.snow_free_imgs[coords] = snow or {}
    IMG.snow_free_pieces[coords] = pieces or {}


def _clear(coords):
    for d in (IMG.downloaded_imgs, IMG.fallback_imgs, IMG.coarse_imgs,
              IMG.snow_free_imgs, IMG.snow_free_pieces):
        d.pop(coords, None)


def _read(tile):
    path = FNAMES.imagery_record_file(tile.build_dir, tile.lat, tile.lon)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def test_record_names_textures_and_what_they_hold(tmp_path):
    tile = _tile(tmp_path)
    c = "+66+014"
    try:
        _run(c, ["1_2_GO216.jpg", "3_4_GO216.jpg", "5_6_GO216.jpg"],
             fallback={"1_2_GO216.jpg": ["Arc@"]},
             coarse={"1_2_GO216.jpg": 12},
             snow={"3_4_GO216.jpg": "BI"},
             pieces={"5_6_GO216.jpg": {"Arc@": 7}})
        TILE.record_imagery(tile, c)
        rec = _read(tile)
        assert rec["version"] == 1
        assert rec["textures"] == {
            "1_2_GO216": {"fallback": ["Arc@"], "coarse": 12},
            "3_4_GO216": {"snow_free": "BI"},
            "5_6_GO216": {"snow_pieces": {"Arc@": 7}},
        }
    finally:
        _clear(c)


def test_rerun_replaces_downloaded_and_keeps_reused(tmp_path):
    tile = _tile(tmp_path)
    c = "+66+014"
    try:
        _run(c, ["1_2_GO216.jpg", "3_4_GO216.jpg"],
             fallback={"1_2_GO216.jpg": ["Arc"], "3_4_GO216.jpg": ["BI"]})
        TILE.record_imagery(tile, c)
        # 1_2 downloaded again, now all GO2's own; 3_4's JPG reused
        _run(c, ["1_2_GO216.jpg", "7_8_GO216.jpg"],
             fallback={"7_8_GO216.jpg": ["USGS"]})
        TILE.record_imagery(tile, c)
        assert _read(tile)["textures"] == {
            "3_4_GO216": {"fallback": ["BI"]},
            "7_8_GO216": {"fallback": ["USGS"]},
        }
    finally:
        _clear(c)


def test_nothing_downloaded_writes_nothing(tmp_path):
    tile = _tile(tmp_path)
    TILE.record_imagery(tile, "+66+014")
    path = FNAMES.imagery_record_file(tile.build_dir, tile.lat, tile.lon)
    assert not os.path.exists(path)


def test_unreadable_record_is_written_again(tmp_path):
    tile = _tile(tmp_path)
    c = "+66+014"
    path = FNAMES.imagery_record_file(tile.build_dir, tile.lat, tile.lon)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{cut")
    try:
        _run(c, ["1_2_GO216.jpg"], fallback={"1_2_GO216.jpg": ["Arc@"]})
        TILE.record_imagery(tile, c)
        assert _read(tile)["textures"] == {"1_2_GO216": {"fallback": ["Arc@"]}}
        assert not [n for n in os.listdir(tmp_path) if "tmp" in n.lower()
                    and n != os.path.basename(path)]
    finally:
        _clear(c)


def test_download_records_its_texture(tmp_path, monkeypatch):
    """download_jpeg_ortho adds the texture to downloaded_imgs once the
    JPG is on disk, under the tile named by its folder."""
    from PIL import Image
    monkeypatch.setitem(IMG.providers_dict, "T185",
                        {"grid_type": "webmercator", "code": "T185"})
    monkeypatch.setattr(
        IMG, "build_texture_from_tilbox",
        lambda *a, **k: (1, Image.new("RGB", (4096, 4096), (20, 40, 60))))
    file_dir = tmp_path / "+60+010" / "+66+014" / "T185_16"
    try:
        assert IMG.download_jpeg_ortho(str(file_dir), "1_2_T18516.jpg",
                                       1, 2, 16, "T185") == 1
        assert IMG.downloaded_imgs["+66+014"] == {"1_2_T18516.jpg"}
    finally:
        IMG.downloaded_imgs.pop("+66+014", None)


def test_grouped_provider_records_go_to_the_tile(tmp_path, monkeypatch):
    """A "grouped" provider's JPGs lie in the 10 x 10 block's folder: the
    record must still go to the tile build_jpeg_ortho was asked for."""
    import O4_File_Names as FNAMES
    from PIL import Image

    class Tile:
        lat, lon = 66, 14
    monkeypatch.setattr(IMG, "providers_dict", {"T": {
        "code": "T", "grid_type": "webmercator", "imagery_dir": "grouped"}})
    monkeypatch.setattr(IMG, "local_combined_providers_dict", {})
    monkeypatch.setattr(IMG, "build_texture_from_tilbox", lambda *a, **k: (
        1, Image.new("RGB", (64, 64), (40, 90, 40))))
    monkeypatch.setattr(FNAMES, "Imagery_dir", str(tmp_path))
    monkeypatch.setattr(IMG, "downloaded_imgs", {})
    assert IMG.build_jpeg_ortho(Tile(), 1600, 3200, 16, "T")
    assert list(IMG.downloaded_imgs) == ["+66+014"]
