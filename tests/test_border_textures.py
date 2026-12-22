"""#236: a texture across a tile border gets one picture in both tiles: the
tile built second takes the JPG the first finished, under the same rules."""
import json
import os
import time
import types

from PIL import Image

import O4_File_Names as FNAMES
import O4_Imagery_Utils as IMG
import O4_Tile_Utils as TILE

# 16544_35488 at ZL16: south of the ENRA reservoir, across 15.0 E
BORDER = (35488, 16544, 16)
NAME = "16544_35488_T23616.jpg"
KEY = "16544_35488_T23616"
PROV = {"code": "T236", "grid_type": "webmercator", "imagery_dir": "normal"}


def test_texture_tiles_across_and_inside():
    assert IMG.texture_tiles(*BORDER) == [(66, 14), (66, 15)]
    # one texture west of it lies in +66+014 only
    assert IMG.texture_tiles(35472, 16544, 16) == [(66, 14)]


def test_merge_rules():
    old = {"a": "old", "b": "old", "c": "old"}
    assert TILE.merge_rules(old, ["a.jpg"], "new", True) == {
        "a": "new", "b": "old", "c": "old"}
    # a stopped run: its JPGs may still change, so none of them is shared
    assert TILE.merge_rules(old, ["a.jpg"], "new", False) == {
        "b": "old", "c": "old"}
    # partly white: not final either
    assert TILE.merge_rules(old, ["a.jpg", "b.jpg"], "new", True,
                            white=["b.jpg"]) == {"a": "new", "c": "old"}


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "Imagery_dir", str(tmp_path / "Orthophotos"))
    monkeypatch.setattr(FNAMES, "Tile_dir", str(tmp_path / "Tiles"))
    monkeypatch.setitem(IMG.providers_dict, "T236", PROV)
    for d in (IMG.shared_imgs, IMG.downloaded_imgs, IMG.snow_free_imgs,
              IMG.fallback_imgs, IMG.snow_free_pieces):
        for c in ("+66+014", "+66+015"):
            monkeypatch.setitem(d, c, {} if d is not IMG.downloaded_imgs
                                else set())


def _neighbour_built(tag=None, entry=None, jpg_after=False):
    """+66+014 finished the border texture: its JPG and its record."""
    n_dir = FNAMES.jpeg_file_dir_from_attributes(66, 14, 16, PROV)
    os.makedirs(n_dir)
    jpg = os.path.join(n_dir, NAME)
    build_dir = FNAMES.build_dir(66, 14, "")
    os.makedirs(build_dir)
    record = FNAMES.imagery_record_file(build_dir, 66, 14)

    def write_jpg():
        Image.new("RGB", (64, 64), (90, 120, 60)).save(jpg)

    def write_record():
        with open(record, "w", encoding="utf-8") as f:
            json.dump({"version": 1,
                       "textures": {KEY: entry} if entry else {},
                       "rules": {KEY: tag or IMG.rules_tag()}}, f)

    (first, second) = ((write_record, write_jpg) if jpg_after
                       else (write_jpg, write_record))
    first()
    t = time.time()
    os.utime(record if jpg_after else jpg, (t - 10, t - 10))
    second()
    return jpg


def _tile15():
    return types.SimpleNamespace(lat=66, lon=15, custom_build_dir="")


def test_takes_the_neighbours_finished_jpg(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    src = _neighbour_built(entry={"snow_free": "Arc"})
    own_dir = FNAMES.jpeg_file_dir_from_attributes(66, 15, 16, PROV)
    attrs = (35488, 16544, 16, "T236")
    assert IMG.shared_from_neighbour(_tile15(), own_dir, NAME,
                                     attrs) == "+66+014"
    with open(src, "rb") as a, open(os.path.join(own_dir, NAME), "rb") as b:
        assert a.read() == b.read()
    # its choice is this tile's too: the record and the snow regions see it
    assert IMG.snow_free_imgs["+66+015"] == {NAME: "Arc"}
    assert IMG.shared_imgs["+66+015"] == {NAME: ("+66+014", attrs)}
    assert NAME in IMG.downloaded_imgs["+66+015"]


def test_other_rules_or_unfinished_jpg_are_not_taken(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    _neighbour_built(tag="older rules")
    own_dir = FNAMES.jpeg_file_dir_from_attributes(66, 15, 16, PROV)
    attrs = (35488, 16544, 16, "T236")
    assert IMG.shared_from_neighbour(_tile15(), own_dir, NAME, attrs) is None
    assert not os.path.exists(os.path.join(own_dir, NAME))


def test_jpg_newer_than_record_is_not_taken(tmp_path, monkeypatch):
    """A run still going (or stopped) wrote the JPG after the record."""
    _setup(tmp_path, monkeypatch)
    _neighbour_built(jpg_after=True)
    own_dir = FNAMES.jpeg_file_dir_from_attributes(66, 15, 16, PROV)
    assert IMG.shared_from_neighbour(_tile15(), own_dir, NAME,
                                     (35488, 16544, 16, "T236")) is None


def test_build_jpeg_ortho_copies_instead_of_downloading(tmp_path,
                                                         monkeypatch):
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(IMG, "local_combined_providers_dict", {})
    _neighbour_built()

    def no_download(*a, **k):
        raise AssertionError("downloaded")
    monkeypatch.setattr(IMG, "download_jpeg_ortho", no_download)
    assert IMG.build_jpeg_ortho(_tile15(), 35488, 16544, 16, "T236") == 1
    own_dir = FNAMES.jpeg_file_dir_from_attributes(66, 15, 16, PROV)
    assert os.path.isfile(os.path.join(own_dir, NAME))


def test_record_holds_the_rules(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    tile = types.SimpleNamespace(build_dir=str(tmp_path), lat=66, lon=15)
    IMG.downloaded_imgs["+66+015"] = {NAME}
    TILE.record_imagery(tile, "+66+015")
    path = FNAMES.imagery_record_file(str(tmp_path), 66, 15)
    with open(path, encoding="utf-8") as f:
        assert json.load(f)["rules"] == {KEY: IMG.rules_tag()}
    TILE.record_imagery(tile, "+66+015", final=False)
    with open(path, encoding="utf-8") as f:
        assert json.load(f)["rules"] == {}


def test_rules_tag_follows_the_download_settings(monkeypatch):
    a = IMG.rules_tag()
    monkeypatch.setattr(IMG, "snow_free_imagery", not IMG.snow_free_imagery)
    assert IMG.rules_tag() != a


def test_fixed_texture_leads_its_group_and_is_not_fetched():
    """+66+015's snowy textures beside the shared Arc texture take Arc."""
    t = {"S": (35488, 16544, 16, "GO2"),     # shared, Arc whole
         "E": (35504, 16544, 16, "GO2"),     # snowy, east of it
         "EE": (35520, 16544, 16, "GO2")}    # snowy, further east
    jobs = IMG.snow_regions(t, {"S": "Arc"}, order=["Arc", "BI"],
                            fixed={"S"})
    assert sorted(jobs) == [("E", "Arc"), ("EE", "Arc")]
    # the neighbour's part decided: its code wins over this tile's swaps
    # (BI twice), which would only move the seam one texture east
    jobs = IMG.snow_regions(t | {"F": (35536, 16544, 16, "GO2")},
                            {"S": "Arc", "EE": "BI", "F": "BI"},
                            order=["Arc", "BI"], fixed={"S"})
    assert sorted(jobs) == [("E", "Arc"), ("EE", "Arc"), ("F", "Arc")]
    # without a fixed texture the most common swap still wins
    jobs = IMG.snow_regions(t | {"F": (35536, 16544, 16, "GO2")},
                            {"S": "Arc", "EE": "BI", "F": "BI"},
                            order=["Arc", "BI"])
    assert ("S", "BI") in jobs


def test_neighbours_never_run_step3_together():
    gate = TILE._NeighbourGate({(66, 14)})
    assert not gate.can_start(66, 15)
    assert not gate.can_start(67, 15)
    assert gate.can_start(66, 16)
    assert gate.can_start(66, 14 + 2)
